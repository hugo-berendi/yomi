# The MCP servers behind the T3 Code scheduled tasks (briefing, reviews,
# pulse). T3 runs as the pilot and starts a stdio server by command, so each
# server is a wrapper on the pilot's PATH that reads its secret from a file
# only the pilot can read and then execs the server. Without the secret file
# (before the first switch) a wrapper exits with an error.
{
  config,
  lib,
  pkgs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  caldav-mcp = pkgs.callPackage ./caldav-mcp.nix {};
  mail-mcp = pkgs.callPackage ./mail-mcp/package.nix {};
  todoist-mcp = pkgs.callPackage ./todoist-mcp.nix {};
  secretsFile = ../../secrets.yaml;
in {
  sops.secrets = lib.genAttrs ["hermes_proton_bridge_username" "hermes_proton_bridge_password" "hermes_todoist_token"] (_: {
    sopsFile = secretsFile;
  });
  # One pilot-owned file per value. Other users own the secrets themselves
  # (the sync job owns vdirsyncer_radicale_password), so the pilot reads
  # rendered copies.
  sops.templates =
    lib.mapAttrs (_: content: {
      owner = pilot;
      inherit content;
    }) {
      assistant-caldav-password = config.sops.placeholder.vdirsyncer_radicale_password;
      assistant-proton-username = config.sops.placeholder.hermes_proton_bridge_username;
      assistant-proton-password = config.sops.placeholder.hermes_proton_bridge_password;
      assistant-todoist-token = config.sops.placeholder.hermes_todoist_token;
    };

  environment.systemPackages = [
    (pkgs.writeShellApplication {
      name = "assistant-calendar-mcp";
      text = ''
        # The pilot is the calendars' owner: caldav-mcp finds calendars through
        # the signed-in principal, so another account would see an empty home.
        export CALDAV_URL=http://127.0.0.1:${toString config.yomi.ports.radicale}/
        export CALDAV_USERNAME=${pilot}
        export CALDAV_TIMEZONE=${config.time.timeZone}
        CALDAV_PASSWORD="$(< ${config.sops.templates.assistant-caldav-password.path})"
        export CALDAV_PASSWORD
        exec ${lib.getExe caldav-mcp} "$@"
      '';
    })
    (pkgs.writeShellApplication {
      name = "assistant-mail-mcp";
      text = ''
        export BRIDGE_PORT=${toString config.yomi.ports.protonmail-bridge-imap}
        # The Bridge's pinned self-signed cert; the server refuses any other.
        export BRIDGE_CERT_FILE=${builtins.path {
          path = ../protonmail-bridge/bridge-cert.pem;
          name = "proton-bridge-cert.pem";
        }}
        PROTON_BRIDGE_USERNAME="$(< ${config.sops.templates.assistant-proton-username.path})"
        PROTON_BRIDGE_PASSWORD="$(< ${config.sops.templates.assistant-proton-password.path})"
        export PROTON_BRIDGE_USERNAME PROTON_BRIDGE_PASSWORD
        exec ${lib.getExe mail-mcp} "$@"
      '';
    })
    (pkgs.writeShellApplication {
      name = "assistant-todoist-mcp";
      text = ''
        TODOIST_API_KEY="$(< ${config.sops.templates.assistant-todoist-token.path})"
        export TODOIST_API_KEY
        exec ${lib.getExe todoist-mcp} "$@"
      '';
    })
  ];
}
