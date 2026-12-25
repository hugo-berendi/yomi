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
  # Everything beyond the Fritzbox is as bad as the way to it, so the internet
  # rules stay quiet while the LAN rule below reports the fault.
  unlessLanFault = ''unless on() (max(max_over_time(yomi:network_loss_ratio{target="fritzbox"}[1h])) > 0.05)'';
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
  services.prometheus.ruleFiles = [
    ((pkgs.formats.json {}).generate "network-quality-rules.json" {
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
  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-network";
      folder = "Alerts";
      interval = "1m";
      rules = map (rule: import ../../lib/grafana-alert.nix (rule // {service = "network";})) [
        {
          uid = "inari-lan-loss";
          title = "Packet loss to the Fritzbox";
          expr = ''yomi:network_loss_ratio{target="fritzbox"} > bool 0.05'';
          for = "5m";
          keepFiringFor = "1h";
          severity = "critical";
          summary = "More than 5% of pings to the Fritzbox get no answer. The problem is in the LAN: cable, switch or the Fritzbox itself.";
        }
        {
          uid = "inari-internet-down";
          title = "Internet unreachable";
          expr = ''min(yomi:network_loss_ratio{target=~"quad9|cloudflare"}) > bool 0.5'';
          for = "5m";
          severity = "critical";
          summary = "Quad9 and Cloudflare both stopped answering. This alert reaches the phone only once the internet is back.";
        }
        {
          uid = "inari-ebisu-unreachable";
          title = "ebisu HTTPS port unreachable";
          expr = ''gatus_results_endpoint_success{group="Infrastructure",name="ebisu"} == bool 0'';
          for = "5m";
          severity = "critical";
          summary = "Inari cannot open a TCP connection to port 443 on ebisu.";
        }
        {
          uid = "inari-internet-loss";
          title = "Packet loss to the internet";
          # The least affected target: a single one can lose every ping for
          # hours while the others answer.
          expr = ''min(yomi:network_loss_ratio{target!="fritzbox"}) > bool 0.02 ${unlessLanFault}'';
          for = "15m";
          keepFiringFor = "1h";
          severity = "warning";
          summary = "More than 2% packet loss to the internet for 15 minutes while the LAN is fine.";
        }
        {
          uid = "inari-internet-latency";
          title = "Internet latency high";
          expr = ''max(yomi:network_latency_seconds{target=~"quad9|cloudflare"}) > bool 0.1 ${unlessLanFault}'';
          for = "15m";
          keepFiringFor = "1h";
          severity = "warning";
          summary = "Round trips to Quad9 or Cloudflare took over 100 ms for 15 minutes.";
        }
        {
          uid = "inari-dns-slow";
          title = "DNS answers slow";
          expr = "yomi_adguard_processing_seconds > bool 0.2";
          for = "15m";
          severity = "warning";
          summary = "AdGuard's average answer time is above 200 ms.";
        }
        {
          uid = "inari-dns-metrics-stale";
          title = "DNS statistics stale";
          expr = "(time() - yomi_adguard_last_success_timestamp_seconds) > bool 600";
          for = "5m";
          severity = "warning";
          summary = "adguard-metrics.service has not read AdGuard's statistics for 10 minutes.";
        }
      ];
    }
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
