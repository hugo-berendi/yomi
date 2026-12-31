# Every morning a push with today's calendar, the tasks due and the last 24
# hours of inari: the Lagebild's lights, the open alerts, then a few lines in
# which a small model connects what the metrics and logs show (report.py). It
# goes to the alert topic at low priority, so it does not ring; the alerts stay
# the urgent channel.
#
# It runs as its own service rather than as a Hermes job: Hermes cannot read
# Prometheus or Loki, and its scheduled jobs are runtime state, not
# configuration.
{
  config,
  lib,
  pkgs,
  ...
}: let
  ports = config.yomi.ports;
  source = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [./report.py ./agenda.py ./todoist.py];
  };
  hasNtfyToken = import ../../lib/has-secret.nix "n8n_ntfy_token";
in {
  systemd.services.daily-report = {
    description = "Send the morning report on inari to ntfy";
    after = ["prometheus.service" "loki.service"];
    environment = {
      inherit (config.services.n8n.environment) NTFY_URL NTFY_TOPIC;
      PROMETHEUS_URL = "http://127.0.0.1:${toString ports.prometheus}";
      LOKI_URL = "http://127.0.0.1:${toString ports.loki}";
      PROXY_URL = "http://127.0.0.1:${toString ports.cliproxyapi}";
      # The cheapest model; one report takes a few thousand tokens.
      MODEL = "gpt-6-luna";
      PROXY_KEY_FILE = "%d/proxy-key";
      CALDAV_URL = "http://127.0.0.1:${toString ports.radicale}";
      CALDAV_USER = config.yomi.pilot.name;
      CALDAV_PASSWORD_FILE = "%d/caldav-password";
      TODOIST_TOKEN_FILE = "%d/todoist-token";
    };
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${lib.getExe pkgs.python3} ${source}/report.py";
      DynamicUser = true;
      LoadCredential = [
        "proxy-key:${config.sops.secrets.cliproxyapi_api_key.path}"
        "caldav-password:${config.sops.secrets.vdirsyncer_radicale_password.path}"
        "todoist-token:${config.sops.secrets.hermes_todoist_token.path}"
      ];
      # NTFY_TOKEN, shared with the alert router and the watchdog.
      EnvironmentFile = lib.optional hasNtfyToken config.sops.templates."n8n-alert-router.env".path;
      TimeoutStartSec = "5m";
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      PrivateDevices = true;
      NoNewPrivileges = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectControlGroups = true;
      RestrictSUIDSGID = true;
      RestrictNamespaces = true;
      CapabilityBoundingSet = "";
      SystemCallArchitectures = "native";
      RestrictAddressFamilies = ["AF_INET" "AF_INET6"];
      # Loopback and Todoist on the internet; nothing on the private networks.
      IPAddressAllow = "localhost";
      IPAddressDeny = ["10.0.0.0/8" "100.64.0.0/10" "169.254.0.0/16" "172.16.0.0/12" "192.168.0.0/16" "fc00::/7" "fe80::/10"];
    };
  };
  systemd.timers.daily-report = {
    wantedBy = ["timers.target"];
    timerConfig.OnCalendar = "*-*-* 07:30:00";
  };
}
