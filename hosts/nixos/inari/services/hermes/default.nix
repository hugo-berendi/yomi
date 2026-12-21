# Ciel: Hermes Agent for the pilot, used through the hermes CLI and the
# dashboard. Subscription models run through CLIProxyAPI; Claude uses the
# official Claude Code CLI. Real work is handed to T3 Code threads.
{
  config,
  lib,
  pkgs,
  inputs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  port = config.yomi.ports.hermes;
  cfg = config.services.hermes-agent;
  caldav-mcp = pkgs.callPackage ../assistant-mcp/caldav-mcp.nix {};

  # Upstream patches `patchelf` with NixOS/patchelf#672, written for 0.19.2,
  # but its pinned nixpkgs ships 0.15.2 there, where the patch fails to apply
  # (hermes-agent c13419ca, nix/pm-packages.nix). patchelfUnstable already
  # contains #672, so it goes in with the extra patch skipped. Drop this once
  # upstream builds again.
  hermesPkgs = inputs.hermes-agent.inputs.nixpkgs.legacyPackages.${pkgs.stdenv.hostPlatform.system};
  patchelfWithFix = hermesPkgs.patchelfUnstable // {overrideAttrs = _: hermesPkgs.patchelfUnstable;};
  hermesCallPackage = path: args:
    if toString path == "${inputs.hermes-agent}/nix/webapp.nix"
    then
      (hermesPkgs.callPackage path args).overrideAttrs (old: {
        patches = (old.patches or []) ++ [./ciel-face.patch];
        patchFlags = ["-p1" "--fuzz=0"];
        postPatch =
          (old.postPatch or "")
          + ''
            cp ${./ciel-face.tsx} apps/desktop/src/plugins/hermes-bots/ciel-face.tsx
          '';
      })
    else
      hermesPkgs.callPackage path (
        # Gemini may return WAV with a C2PA chunk; upstream treats the whole file as PCM.
        if toString path == "${inputs.hermes-agent}/nix/python.nix"
        then
          args
          // {
            pythonSrc = hermesPkgs.applyPatches {
              name = "hermes-python-source";
              src = args.pythonSrc;
              patches = [./gemini-wav.patch ./matrix-declutter.patch ./cron-script-id.patch];
            };
          }
        else args
      );
  # Gateway discovery rejects the upstream group-writable home.
  upstreamModule = builtins.readFile "${inputs.hermes-agent}/nix/nixosModules.nix";
  upstreamPatterns = [
    "import ./moduleCommon.nix"
    ''"d ''${hermesHome}                  2770 ''${cfg.user} ''${cfg.group} - -"''
    ''chmod 2770 ''${cfg.stateDir} ''${hermesHome} ''${cfg.workingDirectory}''
  ];
  patchedModule = assert lib.all (pattern: lib.hasInfix pattern upstreamModule) upstreamPatterns;
    builtins.toFile "hermes-nixos-module.nix" (lib.replaceStrings
      upstreamPatterns
      [
        "import ${inputs.hermes-agent}/nix/moduleCommon.nix"
        ''"d ''${hermesHome}                  2750 ''${cfg.user} ''${cfg.group} - -"''
        ''          chmod 2770 ''${cfg.stateDir} ''${cfg.workingDirectory}
                            chmod 2750 ''${hermesHome}''
      ]
      upstreamModule);
  pmPackages = lib.filterAttrs (_: lib.isDerivation) (
    hermesPkgs.callPackage "${inputs.hermes-agent}/nix/pm-packages.nix" {patchelf = patchelfWithFix;}
  );
in {
  imports = [(import patchedModule {inputs.self = inputs.hermes-agent;}).flake.nixosModules.default ./models.nix ./knowledge.nix ./assistant.nix ./mail.nix ./proactive.nix ./memory.nix ./workflows.nix ./openai.nix ./direct-requests.nix ./mobile.nix];

  # {{{ Ports and reachability
  yomi.ports.hermes = 8404;
  yomi.web.at.hermes = {
    transport = "nginx";
    # Hermes owns the Pocket ID session so native clients can use bearer tokens.
    authentication = "application";
    homepage = {
      group = "Tooling";
      name = "Ciel";
      icon = "mdi-robot-happy-outline";
      description = "Hermes assistant";
    };
  };
  # }}}

  # {{{ Secrets
  # Ciel signs in to Radicale as the calendars' owner: caldav-mcp finds
  # calendars through the signed-in principal, so another account would see
  # only its own empty home.
  sops.secrets = lib.genAttrs ["hermes_n8n_mcp_token" "hermes_matrix_access_token" "hermes_matrix_recovery_key"] (_: {
    sopsFile = ../../secrets.yaml;
  });
  sops.templates."hermes.env" = {
    owner = cfg.user;
    # Matrix: @ciel is the account the retired dispatcher registered; its
    # DM with Hugo (@kamachi) and the other rooms are encrypted, so E2EE is
    # required rather than optional, which would answer in plaintext or not
    # at all. The token belongs to the device CIEL_GATEWAY; its keys live in
    # $HERMES_HOME/platforms/matrix/store, and losing that store needs a new
    # token for a new device. The recovery key cross-signs the device.
    content = ''
      CALDAV_PASSWORD=${config.sops.placeholder.vdirsyncer_radicale_password}
      N8N_MCP_TOKEN=${config.sops.placeholder.hermes_n8n_mcp_token}
      MATRIX_HOMESERVER=http://127.0.0.1:${toString config.yomi.ports.matrix-tuwunel}
      MATRIX_USER_ID=@ciel:${config.yomi.web.at.matrix.host}
      MATRIX_DEVICE_ID=CIEL_GATEWAY
      MATRIX_ACCESS_TOKEN=${config.sops.placeholder.hermes_matrix_access_token}
      MATRIX_RECOVERY_KEY=${config.sops.placeholder.hermes_matrix_recovery_key}
      MATRIX_E2EE_MODE=required
      MATRIX_ALLOWED_USERS=@kamachi:${config.yomi.web.at.matrix.host}
      MATRIX_HOME_ROOM=!uow6JQ76XLUZ8J8ibumxXowaxyj0fCaWCUbZarnXlSQ
    '';
  };
  # }}}

  # {{{ Service
  services.hermes-agent = {
    enable = true;
    package = inputs.hermes-agent.packages.${pkgs.stdenv.hostPlatform.system}.default.override {
      inherit pmPackages;
      # Upstream defaults to 0.0.0 even for release archives without Git metadata.
      version = lib.removePrefix "v" (builtins.fromJSON (builtins.readFile ../../../../../flake.lock)).nodes.hermes-agent.original.ref;
      callPackage = hermesCallPackage;
    };
    # mautrix with olm for the Matrix gateway. The default package leaves it
    # to a lazy install, which cannot write to the store.
    extraDependencyGroups = ["matrix"];
    # The CLI on PATH shares the service's state; the pilot joins the group.
    addToSystemPackages = true;
    environmentFiles = [config.sops.templates."hermes.env".path];
    # SOUL.md is Ciel's to edit, so it is seeded below rather than declared
    # in hermesHomeFiles, which reinstalls it on every activation.
    backend = {
      mode = "dashboard";
      inherit port;
    };
    settings = {
      # public_url engages Hermes' auth gate even on a loopback listener.
      dashboard = {
        public_url = config.yomi.web.at.hermes.url;
        oauth = {
          provider = "self-hosted";
          # Pocket ID restricts this public PKCE client to lan_sign_in (the pilot).
          self_hosted = {
            issuer = config.yomi.web.at.pocket-id.url;
            client_id = "75202749-43e2-4cb4-9e97-deac613cc6b9";
            scopes = "openid profile email offline_access";
          };
        };
      };
      agent.reasoning_effort = "low";
      # Everything that runs code on inari. Real work goes to T3. The file
      # tools stay: systemd confines writes to state and the shared wiki, and Hermes
      # itself refuses writes to config.yaml and reads of .env, auth.json and
      # mcp-tokens/ (tools/file_tools_write_guards.py, agent/file_safety.py),
      # so Ciel can edit her own files but not lift these settings.
      # The browser stays: it runs on the Bot Screen (workflows.nix), where
      # Hugo can watch and take over, and never with one of his profiles.
      agent.disabled_toolsets = ["terminal" "code_execution" "computer_use"];
      # Without this, every write to SOUL.md waits for Hugo's approval.
      security.protected_instruction_files = false;
      # The store is read-only; a lazy install could only fail or fetch
      # unpinned code. Packages come from extraDependencyGroups.
      security.allow_lazy_installs = false;
      # Matrix federates, so anyone could DM @ciel. The default ("pair")
      # answers strangers with a pairing code; stay silent instead.
      unauthorized_dm_behavior = "ignore";
      # A reply to a cron delivery in the DM continues from what was sent.
      cron.mirror_delivery = true;
    };
    mcpServers = {
      t3 = {
        url = "${config.yomi.web.at.t3code.url}/mcp";
        auth = "oauth";
      };
      calendar = {
        command = lib.getExe caldav-mcp;
        env = {
          CALDAV_URL = "http://127.0.0.1:${toString config.yomi.ports.radicale}/";
          # radicaleUser in radicale/default.nix.
          CALDAV_USERNAME = pilot;
          CALDAV_PASSWORD = "\${CALDAV_PASSWORD}";
          CALDAV_TIMEZONE = config.time.timeZone;
        };
      };
      # n8n's instance-level MCP server (Settings → Instance-level MCP). It
      # shows only the workflows enabled for MCP there.
      n8n = {
        url = "http://127.0.0.1:${toString config.yomi.web.at.n8n.port}/mcp-server/http";
        headers.Authorization = "Bearer \${N8N_MCP_TOKEN}";
      };
    };
  };
  users.users.${pilot}.extraGroups = [cfg.group];
  # The first versions of Ciel's SOUL.md and of what she knows about Hugo
  # (USER.md, the built-in user profile); after that both files are hers.
  system.activationScripts.hermes-soul-seed = lib.stringAfter ["hermes-agent-setup"] ''
    if [ ! -e ${cfg.stateDir}/.hermes/SOUL.md ]; then
      install -o ${cfg.user} -g ${cfg.group} -m 0660 ${./SOUL.md} ${cfg.stateDir}/.hermes/SOUL.md
    fi
    if [ ! -e ${cfg.stateDir}/.hermes/memories/USER.md ]; then
      install -D -o ${cfg.user} -g ${cfg.group} -m 0660 ${./USER.md} ${cfg.stateDir}/.hermes/memories/USER.md
    fi
  '';
  # }}}

  # {{{ Hardening
  # Upstream sets NoNewPrivileges, ProtectSystem=strict and PrivateTmp, and
  # leaves /run/user reachable for the cron scopes (systemd-run --user).
  systemd.services = lib.genAttrs ["hermes-agent" "hermes-backend"] (_: {
    # Both read config.yaml only at start, and activation rewrites that file
    # without touching the units, so a settings change alone restarted
    # nothing (the model pin stayed unseen until a manual restart).
    # The same goes for hermes.env, which activation copies to $HERMES_HOME/.env
    # (its content here holds only sops placeholders, not the secrets).
    restartTriggers = [(builtins.toJSON cfg.settings) config.sops.templates."hermes.env".content];
    serviceConfig = {
      # The module makes HERMES_HOME 2770 so the pilot's CLI can write, but
      # the gateway refuses its control socket in a home another group member
      # can write (unsafe_control_permissions, hermes_cli/
      # gateway_runtime_discovery.py), which failed every cron run. Drop
      # group write on the home itself after tmpfiles and activation reset
      # it; the subdirectories (cron, sessions, memories, logs) stay 2770.
      ExecStartPre = ["+${pkgs.coreutils}/bin/chmod g-w ${cfg.stateDir}/.hermes"];
      PrivateDevices = true;
      ProtectClock = true;
      ProtectControlGroups = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallArchitectures = "native";
    };
  });
  # }}}

  # {{{ State
  # Sessions, memory, the ChatGPT login and MCP tokens.
  # Mode as the module's tmpfiles rule sets it: setgid, so the pilot's CLI
  # writes files the service can read.
  yomi.persistence.at.state.apps.hermes.directories = [
    {
      directory = cfg.stateDir;
      inherit (cfg) user group;
      mode = "2770";
    }
  ];
  # }}}
}
