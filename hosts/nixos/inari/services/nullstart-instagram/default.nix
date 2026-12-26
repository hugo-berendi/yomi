# Posts the films that nullstart-publish put on YouTube to Instagram as reels, one a
# day (instagram.py). Its own unit, so that trouble with Meta never holds up YouTube.
#
#   stop:   touch /var/lib/nullstart-outbox/STOP   (stops YouTube as well)
#   result: /var/lib/nullstart-instagram/published.json, journalctl -u nullstart-instagram
{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.yomi.nullstart-instagram;
  publisher = config.yomi.nullstart-publish;
  outbox = "/var/lib/nullstart-outbox";
  state = "/var/lib/nullstart-instagram";
  user = "nullstart-instagram";
  # instagram.py shares helpers with the YouTube publisher.
  scripts = pkgs.runCommand "nullstart-instagram" {} ''
    install -Dm644 ${../nullstart-publish/publish.py} "$out/publish.py"
    install -Dm644 ${./instagram.py} "$out/instagram.py"
  '';
  settings = pkgs.writeText "nullstart-instagram.json" (builtins.toJSON {
    inherit (publisher) startDate;
    inherit outbox state;
    youtube = "/var/lib/nullstart-publish/published.json";
  });
in {
  options.yomi.nullstart-instagram = {
    enable = lib.mkEnableOption "posting Nullstart films to Instagram after YouTube";
    time = lib.mkOption {
      type = lib.types.strMatching "[0-2][0-9]:[0-5][0-9]";
      default = "18:30";
      description = "Local time of the daily post, after the YouTube upload.";
    };
  };

  config = lib.mkMerge [
    {
      system.build.nullstart-instagram-tests = pkgs.runCommand "nullstart-instagram-tests" {} ''
        cp ${scripts}/*.py .
        cp ${./test_instagram.py} test_instagram.py
        ${pkgs.python3}/bin/python3 -B -m unittest test_instagram
        touch "$out"
      '';
    }
    (lib.mkIf cfg.enable {
      assertions = [
        {
          assertion = publisher.enable;
          message = "yomi.nullstart-instagram posts what yomi.nullstart-publish published; enable that too.";
        }
      ];

      # {"token": …, "account_id": …}: a system-user token without an end date. This
      # repository is public, so it must not name the account.
      sops.secrets.nullstart_instagram.sopsFile = ./secrets.yaml;

      users.users.${user} = {
        isSystemUser = true;
        group = user;
        home = state;
      };
      users.groups.${user} = {};

      systemd.services.nullstart-instagram = {
        description = "Post the next Nullstart film to Instagram";
        after = ["network-online.target" "nullstart-publish.service"];
        wants = ["network-online.target"];
        environment.TZ = "Europe/Berlin";
        serviceConfig = {
          Type = "oneshot";
          User = user;
          Group = user;
          # The outbox is readable for the YouTube publisher's group.
          SupplementaryGroups = ["nullstart-publish"];
          LoadCredential = "instagram:${config.sops.secrets.nullstart_instagram.path}";
          ExecStart = "${pkgs.python3}/bin/python3 -B ${scripts}/instagram.py --config ${settings} --credentials %d/instagram";
          TimeoutStartSec = "1h";
          StateDirectory = "nullstart-instagram";
          StateDirectoryMode = "0755";
          UMask = "0077";
          MemoryMax = "256M";
          CapabilityBoundingSet = "";
          LockPersonality = true;
          MemoryDenyWriteExecute = true;
          NoNewPrivileges = true;
          PrivateDevices = true;
          PrivateTmp = true;
          PrivateUsers = true;
          ProcSubset = "pid";
          ProtectClock = true;
          ProtectControlGroups = true;
          ProtectHome = true;
          ProtectHostname = true;
          ProtectKernelLogs = true;
          ProtectKernelModules = true;
          ProtectKernelTunables = true;
          ProtectProc = "invisible";
          ProtectSystem = "strict";
          RestrictAddressFamilies = ["AF_UNIX" "AF_INET" "AF_INET6"];
          RestrictNamespaces = true;
          RestrictRealtime = true;
          RestrictSUIDSGID = true;
          SystemCallArchitectures = "native";
          SystemCallFilter = ["@system-service" "~@privileged @resources"];
        };
      };
      systemd.timers.nullstart-instagram = {
        wantedBy = ["timers.target"];
        timerConfig = {
          OnCalendar = "*-*-* ${cfg.time}";
          # instagram.py posts at most once a day, so a catch-up run is safe.
          Persistent = true;
        };
      };

      yomi.persistence.at.state.apps.nullstart-instagram.directories = [
        {
          directory = state;
          inherit user;
          group = user;
          mode = "0755";
        }
      ];
    })
  ];
}
