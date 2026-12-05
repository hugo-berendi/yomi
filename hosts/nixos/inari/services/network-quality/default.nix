# How good the connection is, measured from inari: latency and loss to the
# Fritzbox, to public resolvers and to ebisu, and how AdGuard answers DNS.
# Comparing the Fritzbox with the targets behind it tells a LAN problem from
# an internet one.
{
  config,
  lib,
  pkgs,
  ...
}: let
  inventory = import ../../../../../profiles/inventory.nix;
  # Name shown in Grafana -> address. Each is pinged once a second.
  targets = {
    fritzbox = config.systemd.network.networks."40-br0".networkConfig.Gateway;
    # AdGuard's upstream (adguard-home.nix).
    quad9 = "9.9.9.9";
    cloudflare = "1.1.1.1";
    ebisu = inventory.ebisu.ipv4;
  };
  metricsDir = "/var/lib/restic-metrics";
in {
  # {{{ Latency and loss
  yomi.ports.prometheus-smokeping-exporter = 8466;
  services.prometheus.exporters.smokeping = {
    enable = true;
    port = config.yomi.ports.prometheus-smokeping-exporter;
    hosts = lib.attrValues targets;
  };
  services.prometheus.scrapeConfigs = [
    {
      job_name = "network-quality";
      static_configs = [{targets = ["127.0.0.1:${toString config.yomi.ports.prometheus-smokeping-exporter}"];}];
      # smokeping labels by address; add the name.
      metric_relabel_configs =
        lib.mapAttrsToList (name: ip: {
          source_labels = ["host"];
          regex = lib.escapeRegex ip;
          target_label = "target";
          replacement = name;
        })
        targets;
    }
  ];
  services.prometheus.rules = [
    (builtins.toJSON {
      groups = [
        {
          name = "network-quality";
          rules = [
            {
              record = "yomi:network_latency_seconds";
              expr = "rate(smokeping_response_duration_seconds_sum[5m]) / rate(smokeping_response_duration_seconds_count[5m])";
            }
            {
              # Pings sent without an answer.
              record = "yomi:network_loss_ratio";
              expr = "1 - rate(smokeping_response_duration_seconds_count[5m]) / rate(smokeping_requests_total[5m])";
            }
            {
              record = "yomi:dns_blocked_ratio";
              expr = "yomi_adguard_dns_blocked / yomi_adguard_dns_queries";
            }
          ];
        }
      ];
    })
  ];
  # }}}

  # {{{ DNS statistics
  # AdGuard keeps its statistics behind its own API and has no Prometheus
  # endpoint. Its web UI and API need no login on loopback (adguard-home.nix).
  systemd.services.adguard-metrics = {
    description = "Export AdGuard Home DNS statistics for Prometheus";
    after = ["adguardhome.service"];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${lib.getExe pkgs.python3} ${./adguard-metrics.py} http://127.0.0.1:${toString config.yomi.ports.adguard} ${metricsDir}/adguard.prom";
      # Writes into node-exporter's textfile directory, which is root's.
      ProtectSystem = "strict";
      ReadWritePaths = [metricsDir];
      ProtectHome = true;
      PrivateTmp = true;
      PrivateDevices = true;
      NoNewPrivileges = true;
      IPAddressAllow = "localhost";
      IPAddressDeny = "any";
    };
  };
  systemd.timers.adguard-metrics = {
    wantedBy = ["timers.target"];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "1m";
    };
  };
  # }}}
}
