# Files Ciel's cron jobs run. The jobs themselves (morning briefing, mail
# watch, weekly review, pulse) are Hermes state, created with `hermes cron`
# so Ciel can adjust them herself; this module only supplies the scripts.
# Imported from default.nix.
{
  config,
  lib,
  ...
}: let
  cfg = config.services.hermes-agent;
in {
  # The mail watch reads the Bridge login straight from these files instead
  # of the environment, which Hermes scrubs before running a cron script.
  sops.secrets = lib.genAttrs ["hermes_proton_bridge_username" "hermes_proton_bridge_password"] (_: {
    owner = cfg.user;
  });

  services.hermes-agent.hermesHomeFiles = {
    "scripts/mail_watch.py" = ./proactive/mail_watch.py;
    "scripts/mail_watch.json" = builtins.toJSON {
      port = config.yomi.ports.protonmail-bridge-imap;
      cert = "${builtins.path {
        path = ./../protonmail-bridge/bridge-cert.pem;
        name = "proton-bridge-cert.pem";
      }}";
      username_file = config.sops.secrets.hermes_proton_bridge_username.path;
      password_file = config.sops.secrets.hermes_proton_bridge_password.path;
    };
  };
}
