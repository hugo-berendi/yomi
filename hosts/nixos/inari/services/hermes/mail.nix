# Ciel's read-only view of the pilot's Proton mailbox, through the local
# Proton Mail Bridge (protonmail-bridge/default.nix). The server can only read:
# it opens folders with EXAMINE and fetches with BODY.PEEK, so mail stays unread.
{
  config,
  lib,
  pkgs,
  ...
}: let
  mail-mcp = pkgs.callPackage ../assistant-mcp/mail-mcp/package.nix {};
in {
  sops.secrets = lib.genAttrs ["hermes_proton_bridge_username" "hermes_proton_bridge_password"] (_: {
    sopsFile = ../../secrets.yaml;
  });
  sops.templates."hermes.env".content = ''
    PROTON_BRIDGE_USERNAME=${config.sops.placeholder.hermes_proton_bridge_username}
    PROTON_BRIDGE_PASSWORD=${config.sops.placeholder.hermes_proton_bridge_password}
  '';

  services.hermes-agent.mcpServers.mail = {
    command = lib.getExe mail-mcp;
    env = {
      BRIDGE_PORT = toString config.yomi.ports.protonmail-bridge-imap;
      # The Bridge's pinned self-signed cert; the server refuses any other.
      BRIDGE_CERT_FILE = "${builtins.path {
        path = ../protonmail-bridge/bridge-cert.pem;
        name = "proton-bridge-cert.pem";
      }}";
      PROTON_BRIDGE_USERNAME = "\${PROTON_BRIDGE_USERNAME}";
      PROTON_BRIDGE_PASSWORD = "\${PROTON_BRIDGE_PASSWORD}";
    };
  };
}
