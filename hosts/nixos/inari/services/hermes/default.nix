# Ciel: Hermes Agent for the pilot, used through the hermes CLI and the
# dashboard. Ciel thinks on the pilot's ChatGPT subscription and hands real
# work to T3 Code threads, so Claude only ever runs inside Claude Code there.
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
  caldav-mcp = pkgs.callPackage ./caldav-mcp.nix {};

  # Upstream patches `patchelf` with NixOS/patchelf#672, written for 0.19.2,
  # but its pinned nixpkgs ships 0.15.2 there, where the patch fails to apply
  # (hermes-agent c13419ca, nix/pm-packages.nix). patchelfUnstable already
  # contains #672, so it goes in with the extra patch skipped. Drop this once
  # upstream builds again.
  hermesPkgs = inputs.hermes-agent.inputs.nixpkgs.legacyPackages.${pkgs.stdenv.hostPlatform.system};
  patchelfWithFix = hermesPkgs.patchelfUnstable // {overrideAttrs = _: hermesPkgs.patchelfUnstable;};
  pmPackages = lib.filterAttrs (_: lib.isDerivation) (
    hermesPkgs.callPackage "${inputs.hermes-agent}/nix/pm-packages.nix" {patchelf = patchelfWithFix;}
  );
in {
  imports = [inputs.hermes-agent.nixosModules.default];

  # {{{ Ports and reachability
  yomi.ports.hermes = 8404;
  yomi.web.at.hermes = {
    transport = "nginx";
    # The dashboard injects its session token into the page and serves a
    # terminal at /api/pty, so Pocket ID is the only thing in front of it.
    authentication = "proxy";
    homepage = {
      group = "Tooling";
      name = "Ciel";
      icon = "mdi-robot-happy-outline";
      description = "Hermes assistant";
    };
  };
  # The dashboard stays on loopback, where Hermes needs no login of its own,
  # and refuses a Host or Origin that is not the address it bound
  # (hermes_cli/web_server_boundary.py, a DNS-rebinding guard). nginx presents
  # the loopback address for both; any other Origin passes through and is
  # refused.
  services.nginx.appendHttpConfig = ''
    map $http_origin $hermes_origin {
      default $http_origin;
      "${config.yomi.web.at.hermes.url}" "http://127.0.0.1:${toString port}";
    }
  '';
  services.nginx.virtualHosts.${config.yomi.web.at.hermes.host}.locations."/" = {
    recommendedProxySettings = false;
    extraConfig = ''
      proxy_set_header Host 127.0.0.1:${toString port};
      proxy_set_header Origin $hermes_origin;
    '';
  };

  # The gateway's OpenAI-compatible API server, for API clients such as the
  # Hermes Android app (hugo-berendi/hermes-android). Hermes checks
  # API_SERVER_KEY on every request, and a native app cannot pass the Pocket ID
  # sign-in, so nothing sits in front of it; as an nginx endpoint it is only
  # reachable from the LAN and NetBird.
  yomi.ports.hermes-api = 8407;
  yomi.web.at.hermes-api = {
    transport = "nginx";
    authentication = "none";
  };
  # Replies stream as server-sent events, and a turn can run for minutes.
  services.nginx.virtualHosts.${config.yomi.web.at.hermes-api.host}.locations."/".extraConfig = ''
    proxy_buffering off;
    proxy_read_timeout 1h;
  '';
  # }}}

  # {{{ Secrets
  # Ciel signs in to Radicale as the calendars' owner: caldav-mcp finds
  # calendars through the signed-in principal, so another account would see
  # only its own empty home.
  sops.secrets.hermes_n8n_mcp_token.sopsFile = ../../secrets.yaml;
  # Created on inari from the public recipients, hence its own file.
  sops.secrets.hermes_api_server_key.sopsFile = ./secrets.yaml;
  sops.templates."hermes.env" = {
    owner = cfg.user;
    content = ''
      CALDAV_PASSWORD=${config.sops.placeholder.vdirsyncer_radicale_password}
      N8N_MCP_TOKEN=${config.sops.placeholder.hermes_n8n_mcp_token}
      API_SERVER_ENABLED=true
      API_SERVER_HOST=127.0.0.1
      API_SERVER_PORT=${toString config.yomi.ports.hermes-api}
      API_SERVER_KEY=${config.sops.placeholder.hermes_api_server_key}
    '';
  };
  # }}}

  # {{{ Service
  services.hermes-agent = {
    enable = true;
    package = inputs.hermes-agent.packages.${pkgs.stdenv.hostPlatform.system}.default.override {inherit pmPackages;};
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
      # The CLI refuses to save its model choice on a NixOS-managed install
      # ("Cannot save configuration"), so the default lives here: the one
      # `hermes model` offered for the ChatGPT subscription. `/model`
      # still switches per session.
      model = {
        provider = "openai-codex";
        default = "gpt-6.2-sol";
      };
      agent.reasoning_effort = "medium";
      # Everything that runs code on inari. Real work goes to T3. The file
      # tools stay: systemd confines writes to /var/lib/hermes, and Hermes
      # itself refuses writes to config.yaml and reads of .env, auth.json and
      # mcp-tokens/ (tools/file_tools_write_guards.py, agent/file_safety.py),
      # so Ciel can edit her own files but not lift these settings.
      agent.disabled_toolsets = ["terminal" "code_execution" "browser" "computer_use"];
      # Without this, every write to SOUL.md waits for Hugo's approval.
      security.protected_instruction_files = false;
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
  # The first version of Ciel's SOUL.md; after that the file is hers.
  system.activationScripts.hermes-soul-seed = lib.stringAfter ["hermes-agent-setup"] ''
    if [ ! -e ${cfg.stateDir}/.hermes/SOUL.md ]; then
      install -o ${cfg.user} -g ${cfg.group} -m 0660 ${./SOUL.md} ${cfg.stateDir}/.hermes/SOUL.md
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
