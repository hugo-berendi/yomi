# Flake checks: every host's toplevel plus the scenario tests under tests/.
{
  self,
  pkgs,
  myPkgs,
  dnsPackages,
  optionsDoc,
}: let
  hosts = builtins.attrNames self.nixosConfigurations;
  testSource = paths:
    pkgs.lib.fileset.toSource {
      root = ../.;
      fileset = pkgs.lib.fileset.unions paths;
    };
  pythonSource = testSource [
    ../AGENTS.md
    ../justfile
    ../.forgejo/workflows/check-nixos-flake.yml
    ../scripts/ops/ai-audit.py
    ../tests/test_ai_audit.py
    ../scripts/ops/ai-context.py
    ../tests/test_ai_context.py
    ../scripts/ops/ai-environment.py
    ../tests/test_ai_environment.py
    ../scripts/ops/ai-feedback.py
    ../tests/test_ai_feedback.py
    ../scripts/ops/ai-insights.py
    ../tests/test_ai_insights.py
    ../scripts/ops/ai-route.py
    ../tests/test_ai_route.py
    ../scripts/ops/ai-task.py
    ../tests/test_ai_task.py
    ../scripts/ops/ai-verify.py
    ../tests/test_ai_verify.py
    ../scripts/ops/ai-visual.py
    ../tests/test_ai_visual.py
    ../scripts/ops/ai-idle-update.py
    ../tests/test_ai_idle_update.py
    ../scripts/ops/t3-upgrade-check.py
    ../tests/test_t3_upgrade_check.py
    ../tests/test_package_repair_request.py
    ../tests/test_t3code_package_repair.py
    ../scripts/ci/request-package-repair.py
    ../hosts/nixos/inari/services/t3code/repair/launch.py
  ];
  jobsSource = testSource [
    ../tests/test_service_jobs.py
    ../hosts/nixos/inari/services/daily-report/agenda.py
    ../hosts/nixos/inari/services/daily-report/report.py
    ../hosts/nixos/inari/services/daily-report/todoist.py
    ../hosts/nixos/inari/services/media/jellyfin-port.sh
    ../hosts/nixos/inari/services/media/spotify-sync/sync.sh
    ../hosts/nixos/inari/services/media/spotify-sync/tag.sh
    ../hosts/nixos/inari/services/nextcloud/paperless-handoff.sh
  ];
  # Scenario tests must be able to select network and unlock options
  # even when the recovery wizard's machine-specific overrides exist.
  inariTestConfiguration = self.nixosConfigurations.inari.extendModules {
    modules = [{disabledModules = [../hosts/nixos/inari/recovery-local.nix];}];
  };
in
  (builtins.listToAttrs (
    map (
      hostname: {
        name = "nixos-${hostname}";
        value = self.nixosConfigurations.${hostname}.config.system.build.toplevel;
      }
    )
    hosts
  ))
  // (builtins.listToAttrs (map (hostname: {
    name = "boot-space-${hostname}";
    value = import ../tests/boot-space.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.${hostname};
    };
  }) ["amaterasu" "inari"]))
  // {
    docker-networks = import ../tests/docker-networks.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    claude-settings = import ../tests/claude-settings.nix {inherit pkgs;};
    sandboxed-test = import ../tests/sandboxed-test.nix {inherit pkgs;};
    sops-recipients =
      pkgs.runCommand "sops-recipient-migration" {
        nativeBuildInputs = [pkgs.age (pkgs.python3.withPackages (ps: [ps.pyyaml]))];
        SOPS_POLICY = ../.sops.yaml;
        SOPS_POLICY_TOOL = ../scripts/ops/sops-recipients.py;
      } ''
        cp ${../tests/test_sops_recipients.py} test_sops_recipients.py
        python3 -m unittest test_sops_recipients
        touch "$out"
      '';
    firewall-reload = import ../tests/firewall-reload.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    web-endpoints = import ../tests/web-endpoints.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.inari;
    };
    deployment-health = pkgs.runCommand "deployment-health-tests" {nativeBuildInputs = [pkgs.python3];} ''
      mkdir -p tests scripts/ops
      cp ${../tests/test_deployment_health.py} tests/test_deployment_health.py
      cp ${../scripts/ops/deployment-health.py} scripts/ops/deployment-health.py
      python3 -m unittest discover -s tests -p test_deployment_health.py
      touch "$out"
    '';
    release-upgrade =
      pkgs.runCommand "release-upgrade-tests" {
        nativeBuildInputs = [pkgs.python3 pkgs.openssh pkgs.bash];
      } ''
        mkdir -p tests scripts/ops pkgs/yomi-recover
        cp ${../tests/test_release_upgrade.py} tests/test_release_upgrade.py
        cp ${../scripts/ops/release-upgrade.py} scripts/ops/release-upgrade.py
        cp ${../pkgs/yomi-recover/recover.py} pkgs/yomi-recover/recover.py
        python3 -m unittest discover -s tests -p test_release_upgrade.py
        touch "$out"
      '';
    # Unit tests that load their script from the repository by path.
    python-units = pkgs.runCommand "python-unit-tests" {nativeBuildInputs = [pkgs.python3 pkgs.gitMinimal pkgs.imagemagick];} ''
      cd ${pythonSource}
      PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
      touch "$out"
    '';
    game-servers = pkgs.runCommand "game-server-tests" {nativeBuildInputs = [pkgs.python3];} ''
      cd ${testSource [
        ../tests/test_game_servers.py
        ../hosts/nixos/inari/services/game-servers
      ]}
      PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_game_servers
      touch "$out"
    '';
    service-jobs =
      pkgs.runCommand "inari-service-jobs" {
        nativeBuildInputs = with pkgs; [python3 bash coreutils findutils gnugrep gnused jq util-linux];
      } ''
        cd ${jobsSource}
        PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_service_jobs
        touch "$out"
      '';
    expose = import ../tests/expose.nix {inherit pkgs self;};
    expose-backup =
      pkgs.runCommand "expose-backup-tests" {
        nativeBuildInputs = [pkgs.python3];
        EXPOSE_BACKUP_HELPER = ../modules/nixos/expose/backup.py;
      } ''
        python ${../tests/expose-backup.py}
        touch "$out"
      '';
    installer = import ../tests/installer.nix {inherit pkgs;};
    recover-tool = import ../tests/recover-tool.nix {inherit pkgs;};
    recover-disks = import ../tests/recover-disks.nix {
      inherit pkgs;
      package = myPkgs.yomi-recover;
    };
    recovery-options = import ../tests/recovery-options.nix {
      inherit pkgs;
      configuration = inariTestConfiguration;
    };
    calendar-sync = import ../tests/calendar-sync.nix {
      inherit pkgs;
      package = self.nixosConfigurations.inari.config.services.vdirsyncer.package;
    };
    persistence = import ../tests/persistence.nix {
      inherit pkgs;
      configurations = self.nixosConfigurations;
    };
    n8n-import = import ../tests/n8n-import.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.inari;
    };
    n8n-notifications = import ../tests/n8n-notifications.nix {inherit pkgs;};
    custom-options = import ../tests/options.nix {
      inherit pkgs;
      configurations = self.nixosConfigurations;
    };
    zfs-capacity = pkgs.runCommand "zfs-capacity-tests" {nativeBuildInputs = [pkgs.python3];} ''
      mkdir -p tests hosts/nixos/inari/services/zfs
      cp ${../tests/test_zfs_capacity.py} tests/test_zfs_capacity.py
      cp ${../hosts/nixos/inari/services/zfs/capacity.py} hosts/nixos/inari/services/zfs/capacity.py
      cp ${../hosts/nixos/inari/services/zfs/reserve.sh} hosts/nixos/inari/services/zfs/reserve.sh
      cp ${../tests/zfs-reserve.sh} tests/zfs-reserve.sh
      bash tests/zfs-reserve.sh
      python3 tests/test_zfs_capacity.py
      touch $out
    '';
    hako-run = pkgs.runCommand "hako-run-tests" {} ''
      mkdir -p tests hosts/nixos/inari/services
      cp ${../hosts/nixos/inari/services/_hako-run.sh} hosts/nixos/inari/services/_hako-run.sh
      cp ${../tests/hako-run.sh} tests/hako-run.sh
      bash tests/hako-run.sh
      touch $out
    '';
    agent-report = pkgs.runCommand "agent-report-tests" {nativeBuildInputs = [pkgs.nodejs];} ''
      cp ${../evals/agent-behaviour/report.mjs} report.mjs
      cp ${../evals/agent-behaviour/report.test.mjs} report.test.mjs
      cp ${../evals/agent-behaviour/regression.mjs} regression.mjs
      cp ${../evals/agent-behaviour/regression.test.mjs} regression.test.mjs
      node --test report.test.mjs regression.test.mjs
      touch "$out"
    '';
    agent-instructions =
      pkgs.runCommand "agent-instructions-tests" {
        nativeBuildInputs = [pkgs.python3];
        AI_SKILLS = let
          inari = self.nixosConfigurations.inari.config;
        in
          builtins.toJSON inari.home-manager.users.${inari.yomi.pilot.name}.skills.resolved;
        AI_BLOCKS = ../home/features/cli/ai/instructions;
        AI_GUIDE = ../AGENTS.md;
        AI_EXPLAIN = ../scripts/ops/ai-explain.py;
        AGENT_INSTRUCTIONS_INSTALLER = ../home/features/cli/ai/install-instructions.py;
      } ''
        python3 ${../tests/test_agent_instructions.py}
        touch $out
      '';
    # Glooko's login and export against intercepted pages in real Chromium,
    # and the n8n workflows run by the installed n8n against local fakes.
    # The scripts find the workflows and the diabetes app beside them in the
    # repository. Keep those relative paths without depending on every host.
  }
  // (let
    inherit (myPkgs.diabetes-app) python;
    n8n = self.nixosConfigurations.inari.config.services.n8n.package;
    script = name: argument: let
      source = testSource (
        [(../tests + "/${name}.py")]
        ++ pkgs.lib.optional (name != "n8n-webuntis") ../hosts/nixos/inari/services/diabetes
        ++ pkgs.lib.optional (name == "n8n-diabetes") ../hosts/nixos/inari/services/n8n/workflows/diabetes-weekly.json
        ++ pkgs.lib.optional (name == "n8n-webuntis") ../hosts/nixos/inari/services/n8n/workflows/webuntis-radicale.json
      );
    in
      pkgs.runCommand name {
        # Without a font, text has no size and Playwright calls it invisible.
        FONTCONFIG_FILE = pkgs.makeFontsConf {fontDirectories = [pkgs.dejavu_fonts];};
      } ''
        export HOME=$TMPDIR PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=$TMPDIR/matplotlib
        ${python}/bin/python ${source}/tests/${name}.py ${argument}
        touch $out
      '';
  in {
    glooko-browser = script "glooko-browser" "${pkgs.chromium}/bin/chromium";
    glooko-download = script "glooko-download" "${pkgs.chromium}/bin/chromium";
    n8n-diabetes = script "n8n-diabetes" "${n8n}/bin/n8n";
    n8n-webuntis = script "n8n-webuntis" "${n8n}/bin/n8n";
  })
  // {
    backup-monitoring = import ../tests/backup-monitoring.nix {
      inherit pkgs;
      rules = self.nixosConfigurations.inari.config.services.grafana.provision.alerting.rules.settings;
    };
    host-alerts = import ../tests/host-alerts.nix {
      inherit pkgs;
      rules = self.nixosConfigurations.inari.config.services.grafana.provision.alerting.rules.settings;
    };
    actual-bridge = import ../tests/actual-bridge.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    recovery = import ../tests/recovery.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    app-state-zfs = import ../tests/app-state-zfs.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    # Service unit tests live beside their modules and are exposed through
    # system.build so they build against the same python the service runs.
    news-briefing = self.nixosConfigurations.inari.config.system.build.news-briefing-tests;
    diabetes = myPkgs.diabetes-app.tests.unit;
    proton-mail-sorter = self.nixosConfigurations.inari.config.system.build.proton-mail-sorter-tests;
    nullstart-publish = self.nixosConfigurations.inari.config.system.build.nullstart-publish-tests;
    nullstart-instagram = self.nixosConfigurations.inari.config.system.build.nullstart-instagram-tests;
    dns-zones = dnsPackages.octodns-zones;
    # docs/options.md is generated by `just docs`; fail when it is stale.
    options-doc = pkgs.runCommand "options-doc-current" {} ''
      if ! diff -u ${../docs/options.md} ${optionsDoc} > diff; then
        echo "docs/options.md is out of date; run 'just docs'" >&2
        head -40 diff >&2
        exit 1
      fi
      touch $out
    '';
    dns-sync = dnsPackages.octodns-sync;
  }
