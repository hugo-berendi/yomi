# Nullstart's publisher: one finished film a day from the outbox to YouTube
# (publish.py). Off by default; the films are made elsewhere, by hand or by agents.
#
#   queue:  publish.py queue SLUG FILM POST.json --outbox /var/lib/nullstart-outbox
#   stop:   touch /var/lib/nullstart-outbox/STOP   (no root needed)
#   result: /var/lib/nullstart-publish/published.json, journalctl -u nullstart-publish
#
# A refused or failed run leaves the unit failed, which the host's alerting reports.
{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.yomi.nullstart-publish;
  outbox = "/var/lib/nullstart-outbox";
  state = "/var/lib/nullstart-publish";
  user = "nullstart-publish";
  script = builtins.path {
    path = ./publish.py;
    name = "nullstart-publish.py";
  };
  settings = pkgs.writeText "nullstart-publish.json" (builtins.toJSON {
    inherit (cfg) startDate visibility;
    inherit outbox state;
  });
in {
  options.yomi.nullstart-publish = {
    enable = lib.mkEnableOption "the daily upload of queued Nullstart films to YouTube";
    startDate = lib.mkOption {
      type = lib.types.strMatching "[0-9]{4}-[0-9]{2}-[0-9]{2}";
      example = "2026-12-24";
      description = "Day 1 of the experiment. Nothing is posted after 90 days.";
    };
    visibility = lib.mkOption {
      type = lib.types.enum ["private" "unlisted" "public"];
      default = "private";
      description = "Visibility of new uploads.";
    };
    time = lib.mkOption {
      type = lib.types.strMatching "[0-2][0-9]:[0-5][0-9]";
      default = "18:00";
      description = "Local time of the daily upload.";
    };
  };

  config = lib.mkMerge [
    {
      system.build.nullstart-publish-tests = pkgs.runCommand "nullstart-publish-tests" {} ''
        cp ${./publish.py} publish.py
        cp ${./test_publish.py} test_publish.py
        ${pkgs.python3}/bin/python3 -B -m unittest test_publish
        touch "$out"
      '';
    }
    (lib.mkIf cfg.enable {
      # One JSON text: what publish.py login-finish prints plus "channel_id", the only channel
      # that may receive films. This repository is public, so it must not name the channel.
      sops.secrets.nullstart_youtube.sopsFile = ./secrets.yaml;

      users.users.${user} = {
        isSystemUser = true;
        group = user;
        home = state;
      };
      users.groups.${user} = {};

      systemd.services.nullstart-publish = {
        description = "Upload the next queued Nullstart film to YouTube";
        after = ["network-online.target"];
        wants = ["network-online.target"];
        environment.TZ = "Europe/Berlin";
        serviceConfig = {
          Type = "oneshot";
          User = user;
          Group = user;
          LoadCredential = "youtube:${config.sops.secrets.nullstart_youtube.path}";
          ExecStart = "${pkgs.python3}/bin/python3 ${script} run --config ${settings} --credentials %d/youtube";
          TimeoutStartSec = "1h";
          # published.json is readable for everyone, the ledger beside it is not.
          StateDirectory = "nullstart-publish";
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
      systemd.timers.nullstart-publish = {
        wantedBy = ["timers.target"];
        timerConfig = {
          OnCalendar = "*-*-* ${cfg.time}";
          # publish.py posts at most once a day, so a catch-up run after downtime is safe.
          Persistent = true;
        };
      };

      # The pilot's agents fill the outbox without root; the publisher can only read it.
      yomi.persistence.at.state.apps.nullstart-publish.directories = [
        {
          directory = state;
          inherit user;
          group = user;
          mode = "0755";
        }
        {
          directory = outbox;
          user = config.yomi.pilot.name;
          group = user;
          mode = "2750";
        }
      ];
    })
  ];
}
