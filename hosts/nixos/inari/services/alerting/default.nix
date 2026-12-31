# How a problem reaches the phone, end to end:
#
#   Gatus, exporters, Beszel, Loki   measure and never notify
#   Grafana rules, n8n, watchdog     decide that something is wrong
#   the alert router (../n8n)        the only sender; merges and mutes
#   ntfy                             critical rings, the rest stays quiet
#
# What is open is on the Lagebild (Grafana's start page) and in the morning
# report. The watchdog below checks this chain, and an outside heartbeat checks
# the watchdog.
{
  config,
  lib,
  pkgs,
  ...
}: let
  ports = config.yomi.ports;
  n8nEnv = config.services.n8n.environment;

  # The heartbeat wires itself up once its ping URL is in secrets.yaml.
  hasSecret = import ../../lib/has-secret.nix;
  hasHeartbeat = hasSecret "alert_heartbeat_url";
  hasNtfyToken = hasSecret "n8n_ntfy_token";

  systemTargets =
    lib.concatMap (job: lib.concatMap (static: static.targets) job.static_configs)
    (lib.filter (job: job.job_name == "inari-system") config.services.prometheus.scrapeConfigs);
in {
  config = {
    warnings = lib.optional (!hasHeartbeat) "Inari has no external monitoring heartbeat. Configure alert_heartbeat_url with an independently hosted check and notification channel; local monitoring cannot report a host or uplink outage.";

    # {{{ Outside heartbeat
    sops.secrets.alert_heartbeat_url = lib.mkIf hasHeartbeat {sopsFile = ../../secrets.yaml;};
    # }}}

    # {{{ Watchdog
    # Shares nothing with the router but the loopback endpoints it checks, so
    # it still reports when the router or n8n is what failed.
    systemd.services.monitoring-watchdog = {
      description = "Check the monitoring chain and send the outside heartbeat";
      after = ["n8n-alert-router.service" "network-online.target"];
      wants = ["network-online.target"];
      environment = {
        inherit (n8nEnv) ALERT_ROUTER_URL NTFY_URL NTFY_TOPIC;
        PROMETHEUS_URL = "http://127.0.0.1:${toString ports.prometheus}";
        GRAFANA_URL = "http://127.0.0.1:${toString ports.grafana}";
        LOKI_URL = "http://127.0.0.1:${toString ports.loki}";
        GATUS_URL = "http://127.0.0.1:${toString ports.gatus}";
        N8N_URL = "http://127.0.0.1:${toString ports.n8n}";
        EXPECTED_SYSTEM_TARGETS = toString (builtins.length systemTargets);
        HEARTBEAT_URL_FILE = lib.optionalString hasHeartbeat "%d/heartbeat-url";
      };
      serviceConfig = {
        Type = "oneshot";
        DynamicUser = true;
        StateDirectory = "monitoring-watchdog";
        StateDirectoryMode = "0700";
        # Keeps the failure streaks between runs while the disk is full.
        RuntimeDirectory = "monitoring-watchdog";
        RuntimeDirectoryMode = "0700";
        RuntimeDirectoryPreserve = true;
        EnvironmentFile = lib.optional hasNtfyToken config.sops.templates."n8n-alert-router.env".path;
        LoadCredential = lib.optional hasHeartbeat "heartbeat-url:${config.sops.secrets.alert_heartbeat_url.path}";
        ExecStart = "${pkgs.python3}/bin/python3 ${./watchdog.py} --state /var/lib/monitoring-watchdog/state.json --runtime-state /run/monitoring-watchdog/state.json";
        TimeoutStartSec = "2m";
        ProtectSystem = "strict";
        ProtectHome = true;
        # A tmpfs, so starting needs no space on the disk.
        PrivateTmp = "disconnected";
        PrivateDevices = true;
        NoNewPrivileges = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictSUIDSGID = true;
        RestrictNamespaces = true;
        CapabilityBoundingSet = "";
        SystemCallArchitectures = "native";
        RestrictAddressFamilies = ["AF_UNIX" "AF_INET" "AF_INET6"];
      };
    };
    systemd.timers.monitoring-watchdog = {
      wantedBy = ["timers.target"];
      timerConfig = {
        OnBootSec = "3m";
        OnUnitActiveSec = "2m";
        AccuracySec = "15s";
      };
    };
    # }}}
  };
}
