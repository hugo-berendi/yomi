# Seed personal routines once. Hermes owns subsequent edits and pauses.
# Imported from default.nix.
{
  config,
  lib,
  ...
}: let
  cfg = config.services.hermes-agent;
in {
  # Run as the gateway user after the home is populated. A broken job store
  # must not lock Hugo out of the gateway.
  systemd.services.hermes-agent.serviceConfig.ExecStartPre = lib.mkAfter [
    "-${cfg.package.hermesVenv}/bin/python3 -I ${./proactive/routines.py}"
  ];

  # The mail watch reads the Bridge login straight from these files instead
  # of the environment, which Hermes scrubs before running a cron script.
  sops.secrets =
    lib.genAttrs ["hermes_proton_bridge_username" "hermes_proton_bridge_password"] (_: {
      owner = cfg.user;
    })
    // {
      # The Radicale owner's password that vdirsyncer uses, as a file the
      # cross-check can read; caldav-mcp gets it through hermes.env.
      hermes_radicale_password = {
        key = "vdirsyncer_radicale_password";
        sopsFile = ../../secrets.yaml;
        owner = cfg.user;
      };
    };

  services.hermes-agent.hermesHomeFiles = {
    "scripts/task_reports.py" = ./proactive/task_reports.py;
    "scripts/checkpoint.py" = ./proactive/checkpoint.py;
    "scripts/crosscheck.py" = ./proactive/crosscheck.py;
    "scripts/crosscheck_rules.py" = ./proactive/crosscheck_rules.py;
    "scripts/crosscheck.json" = builtins.toJSON {
      imap_port = config.yomi.ports.protonmail-bridge-imap;
      cert = "${builtins.path {
        path = ./../protonmail-bridge/bridge-cert.pem;
        name = "proton-bridge-cert.pem";
      }}";
      username_file = config.sops.secrets.hermes_proton_bridge_username.path;
      password_file = config.sops.secrets.hermes_proton_bridge_password.path;
      # Folders the Proton sorter fills with mail that may carry appointments
      # or need an answer; Sent shows which mail was answered.
      folders = ["INBOX" "Labels/Action" "Folders/Schule" "Folders/Pfadfinder" "Folders/Termine"];
      reply_folders = ["INBOX" "Labels/Action"];
      sent_folder = "Sent";
      caldav_url = "http://127.0.0.1:${toString config.yomi.ports.radicale}/";
      # radicaleUser in radicale/default.nix: calendars are owner_only.
      caldav_user = config.yomi.pilot.name;
      caldav_password_file = config.sops.secrets.hermes_radicale_password.path;
      timezone = config.time.timeZone;
      horizon_days = 14;
      reply_after_days = 3;
    };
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
