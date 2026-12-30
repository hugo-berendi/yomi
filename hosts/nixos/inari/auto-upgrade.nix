{
  config,
  lib,
  pkgs,
  ...
}: let
  # {{{ T3 Code
  # A user unit of the pilot's, so the upgrade's own success says nothing about it.
  t3Unit = config.systemd.user.services.t3code-web;
  t3Url = "http://127.0.0.1:${toString config.yomi.ports.t3code}";
  t3Check = name: feature: arguments: {
    name = "T3 Code ${name}";
    command = ["${pkgs.python3}/bin/python3" "${../../../scripts/ops/t3-upgrade-check.py}" feature] ++ arguments;
    report = true;
  };
  t3Checks = lib.optionals config.services.t3code.enable [
    {
      name = "T3 Code HTTP";
      url = "${t3Url}/";
    }
    (t3Check "packaged version" "version" ["--url" t3Url "--version" config.services.t3code.package.version])
    (t3Check "running build" "build" ["--exec-start" t3Unit.serviceConfig.ExecStart])
    (t3Check "memory tools" "memory" [])
    (t3Check "agent performance route" "dashboard" ["--url" t3Url])
    (t3Check "patched web client" "client" ["--url" t3Url])
    (t3Check "local unit override" "override" ["--home" config.users.users.${config.yomi.pilot.name}.home])
  ];
  # }}}
  hostChecks = [
    {
      name = "nginx service";
      command = ["${config.systemd.package}/bin/systemctl" "is-active" "nginx.service"];
    }
    {
      name = "Pangolin site connector";
      command = ["${config.systemd.package}/bin/systemctl" "is-active" "newt.service"];
    }
    {
      name = "PostgreSQL query";
      command = ["${pkgs.util-linux}/bin/runuser" "-u" "postgres" "--" "${config.services.postgresql.finalPackage}/bin/psql" "-X" "-v" "ON_ERROR_STOP=1" "-d" "postgres" "-c" "SELECT 1"];
    }
    {
      name = "Grafana database";
      url = "http://127.0.0.1:${toString config.yomi.ports.grafana}/api/health";
      json.database = "ok";
    }
    {
      name = "n8n readiness";
      url = "http://127.0.0.1:${toString config.yomi.ports.n8n}/healthz/readiness";
      json.status = "ok";
    }
    {
      name = "Forgejo database and cache";
      url = "http://127.0.0.1:${toString config.yomi.ports.forgejo}/api/healthz";
      json.status = "pass";
    }
    {
      name = "AudioMuse API";
      url = "http://127.0.0.1:${toString config.yomi.ports.audiomuse}/api/health";
      json.status = "ok";
    }
    {
      name = "AudioMuse worker";
      command = ["${config.systemd.package}/bin/systemctl" "is-active" "docker-audiomuse-worker.service"];
    }
    {
      name = "Jellyfin readiness";
      url = "http://127.0.0.1:${toString config.yomi.ports.jellyfin}/health";
    }
    {
      name = "nginx HTTPS route";
      command = ["${lib.getExe pkgs.curl}" "--silent" "--show-error" "--fail" "--noproxy" "*" "--max-time" "5" "--resolve" "${config.yomi.web.at.grafana.host}:443:127.0.0.1" "${config.yomi.web.at.grafana.url}/api/health"];
    }
  ];
  checks = pkgs.writeText "inari-deployment-checks.json" (builtins.toJSON (hostChecks ++ t3Checks));
  readiness = pkgs.writeShellScript "inari-deployment-health" ''
    exec ${pkgs.python3}/bin/python3 ${../../../scripts/ops/deployment-health.py} ${checks}
  '';

  coreutils = "${pkgs.coreutils}/bin";
  awk = "${lib.getExe pkgs.gawk}";
  preflight = pkgs.writeShellScript "inari-upgrade-preflight" ''
    set -euo pipefail
    export LC_ALL=C
    failed=0

    reject() {
      echo "Upgrade preflight: $*" >&2
      failed=1
    }

    check_space() {
      local path="$1" minimum="$2" available
      if ! available=$(${coreutils}/df --block-size=1M --output=avail -- "$path" | ${awk} 'NR == 2 { print $1 }') ||
        [[ ! "$available" =~ ^[0-9]+$ ]]; then
        reject "cannot measure free space on $path"
      elif (( available < minimum )); then
        reject "$path has $available MiB free, requires $minimum MiB"
      fi
    }

    # Leave room to write to zroot while Nix's own 50 GiB GC threshold
    # remains reachable. The largest observed T3 build used 6 GiB of scratch.
    check_space ${lib.escapeShellArg builtins.storeDir} 20480
    check_space /var 10240
    check_space ${lib.escapeShellArg config.nix.settings.build-dir} 8192
    check_space ${lib.escapeShellArg config.boot.loader.efi.efiSysMountPoint} 128

    # The 30 Dec upgrade job alone peaked at 5 GiB. Keep space for tmpfs
    # build scratch and the running services without counting swap as RAM.
    available_kib=$(${awk} '$1 == "MemAvailable:" { print $2 }' /proc/meminfo)
    if [[ ! "$available_kib" =~ ^[0-9]+$ ]]; then
      reject "cannot read MemAvailable"
    elif (( available_kib < 12 * 1024 * 1024 )); then
      reject "$((available_kib / 1024)) MiB RAM available, requires 12288 MiB"
    fi

    # The persisted Restic marker records completion after the backup checks.
    # Require a state snapshot within two daily backup windows.
    now=$(${coreutils}/date +%s)
    if ! backup_at=$(${awk} '/^yomi_restic_last_success_timestamp_seconds\{/ { print $2 }' /var/lib/restic-metrics/state.prom) ||
      [[ ! "$backup_at" =~ ^[1-9][0-9]{0,10}$ ]] ||
      (( backup_at > now || now - backup_at > 48 * 3600 )); then
      reject "no confirmed state backup in the last 48 hours"
    fi

    # A logged-in shell can be idle and T3 turns can run without one.
    # Report sessions for diagnosis; switch-to-configuration honors inhibitors.
    if interactive=$(${config.systemd.package}/bin/loginctl list-sessions --json=short |
      ${lib.getExe pkgs.jq} '[.[] | select(.class == "user")] | length'); then
      echo "Upgrade preflight: $interactive interactive login session(s)"
    else
      echo "Upgrade preflight: could not list login sessions" >&2
    fi
    exit "$failed"
  '';

  # Install the handler in the running script. A daemon reload during switch
  # can replace the unit definition, and ExecStartPost skips failed rebuilds.
  checkAfterRebuild = ''
    system_before=$(${coreutils}/readlink -f /run/current-system || true)
    check_running_system() {
      local rebuild_status="$?" system_after health_status=0
      system_after=$(${coreutils}/readlink -f /run/current-system || true)
      if (( rebuild_status != 0 )); then
        if [[ -n "$system_after" && "$system_before" != "$system_after" ]]; then
          echo "Rebuild exited $rebuild_status after the running generation changed to $system_after" >&2
        else
          echo "Rebuild exited $rebuild_status; checking the running system" >&2
        fi
      fi

      local health=/run/current-system/sw/bin/yomi-deployment-health
      if [[ ! -x "$health" ]]; then
        health=${readiness}
      fi
      ${coreutils}/timeout --kill-after=5s 150s "$health" || health_status=$?
      if (( health_status != 0 )); then
        echo "Running system health check exited $health_status" >&2
      fi
      if (( rebuild_status != 0 )); then
        exit "$rebuild_status"
      fi
      exit "$health_status"
    }
    trap check_running_system EXIT
  '';

  # {{{ Signed release consumption
  cfg = config.yomi.inari.releaseUpgrade;
  stateDir = "/var/lib/yomi-release";
  releaseConfig = pkgs.writeText "yomi-release.json" (builtins.toJSON {
    host = config.networking.hostName;
    inherit (cfg) manifestUrl substituter;
    signatureUrl = "${cfg.manifestUrl}.sig";
    allowedSigners = pkgs.writeText "yomi-release-allowed-signers" cfg.allowedSigners;
    inherit stateDir;
    inherit (builtins) storeDir;
    profile = "/nix/var/nix/profiles/system";
    currentSystem = "/run/current-system";
    readiness = "${readiness}";
  });
  release = pkgs.writeShellScriptBin "yomi-release" ''
    export PATH=${lib.makeBinPath [config.nix.package pkgs.openssh pkgs.coreutils]}:$PATH
    exec ${pkgs.python3}/bin/python3 ${../../../scripts/ops/release-upgrade.py} --config ${releaseConfig} "$@"
  '';
  hasSigner = lib.any (lib.hasPrefix ''yomi-release namespaces="yomi-release" '') (lib.splitString "\n" cfg.allowedSigners);
  # }}}
in {
  # {{{ Options
  options.yomi.inari.releaseUpgrade = {
    enable = lib.mkEnableOption ''
      applying CI-signed release manifests instead of building main locally.
      It replaces system.autoUpgrade; cut over only after a manual
      `yomi-release run` succeeded on this host'';
    manifestUrl = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = "HTTPS URL of this host's release.json; the signature is fetched from `<url>.sig`.";
    };
    allowedSigners = lib.mkOption {
      type = lib.types.lines;
      default = "";
      description = ''
        ssh-keygen allowed_signers line(s) for principal `yomi-release`, restricted
        with `namespaces="yomi-release"`. This key is the whole trust root.
      '';
    };
    substituter = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "Extra binary cache holding release closures; its key must already be in nix.settings.trusted-public-keys.";
    };
    dates = lib.mkOption {
      type = lib.types.str;
      default = "04:00";
      description = "systemd OnCalendar expression for release checks.";
    };
  };
  # }}}

  config = {
    # Pulls main over anonymous HTTPS so root needs no ssh key. main only
    # receives the update PRs after `just lint`/`just check` and the update gate pass,
    # and a failed build leaves the running generation untouched.
    # `switch` rather than `boot`: t3code and its providers only change when the
    # new generation is live. A switch restarts t3code-web, which ends running turns.
    # A successful rebuild does not establish that the activated applications
    # work. Fail the upgrade job after a bounded warm-up if critical consumers
    # fail; reverting migrations automatically could destroy application data.
    systemd.services.nixos-upgrade = lib.mkIf config.system.autoUpgrade.enable {
      # Recovered hardware must not take main's generation: main lacks the
      # recovery-local.nix and generated.nix that yomi-recover wrote on this
      # disk. yomi-recover places the hold and a human clears it.
      serviceConfig.ExecStartPre = ["${release}/bin/yomi-release check-hold" preflight];
      script = lib.mkBefore checkAfterRebuild;
    };
    environment.systemPackages = [
      (pkgs.writeShellScriptBin "yomi-deployment-health" ''
        exec ${readiness}
      '')
      release
    ];
    # Holds this host's accepted release sequence (replay protection) and the
    # recovery hold; both must survive the root rollback.
    environment.persistence."/persist/state".directories = lib.mkIf config.yomi.persistence.enable [
      {
        directory = stateDir;
        mode = "0700";
      }
    ];

    system.autoUpgrade = {
      enable = !cfg.enable;
      flake = "git+https://git.hugo-berendi.de/hugo-berendi/yomi.git?ref=main#inari";
      operation = "switch";
      dates = "04:00";
      randomizedDelaySec = "0";
      persistent = true;
      allowReboot = false;
    };

    # {{{ Release path (opt-in)
    assertions = lib.mkIf cfg.enable [
      {
        assertion = !config.system.autoUpgrade.enable;
        message = "yomi.inari.releaseUpgrade replaces system.autoUpgrade; both would switch inari.";
      }
      {
        assertion = lib.hasPrefix "https://" cfg.manifestUrl;
        message = "yomi.inari.releaseUpgrade.manifestUrl must be an HTTPS URL.";
      }
      {
        assertion = hasSigner;
        message = ''yomi.inari.releaseUpgrade.allowedSigners needs a `yomi-release namespaces="yomi-release" <key>` line.'';
      }
    ];
    systemd.services.yomi-release-upgrade = lib.mkIf cfg.enable {
      description = "Apply the newest signed Yomi release";
      # Switching restarts changed units; this one must survive its own activation.
      restartIfChanged = false;
      unitConfig.X-StopOnRemoval = false;
      wants = ["network-online.target"];
      after = ["network-online.target"];
      environment = config.nix.envVars // {HOME = "/root";} // config.networking.proxy.envVars;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${release}/bin/yomi-release run";
        # Backstop above the script's per-step limits (about 1.7 h in total).
        TimeoutStartSec = "2h";
      };
    };
    systemd.timers.yomi-release-upgrade = lib.mkIf cfg.enable {
      wantedBy = ["timers.target"];
      timerConfig = {
        OnCalendar = cfg.dates;
        Persistent = true;
      };
    };
    # }}}
  };
}
