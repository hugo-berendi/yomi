# NUT watches the APC Back-UPS BE650G2-GR on USB and shuts inari down cleanly
# when the UPS reports a low battery during an outage.
#
# The BE650G2 is a Back-UPS ES model, which NUT drives with usbhid-ups
# (share/driver.list of the pinned nut). upsd and upsmon run on this host only
# and upsd listens on loopback, so nothing here is exposed to the LAN.
#
# On the way down the ups-killpower unit tells the UPS to cut its
# outlets, so inari comes back by itself when mains power returns, provided the
# firmware is set to power on after AC loss.
{
  config,
  pkgs,
  ...
}: let
  # Electricity price in euro per kWh, as the pilot pays it (December 2026).
  pricePerKwh = 0.39;
  # Every rule fires when its query returns a value above zero.
  alert = {
    uid,
    title,
    expr,
    for,
    severity,
    summary,
  }: {
    inherit uid title for;
    condition = "C";
    data = [
      {
        refId = "A";
        relativeTimeRange = {
          from = 600;
          to = 0;
        };
        datasourceUid = "prometheus";
        model = {
          inherit expr;
          instant = true;
          refId = "A";
        };
      }
      {
        refId = "C";
        datasourceUid = "__expr__";
        model = {
          type = "threshold";
          expression = "A";
          conditions = [
            {
              evaluator = {
                type = "gt";
                params = [0];
              };
            }
          ];
          refId = "C";
        };
      }
    ];
    noDataState = "OK";
    execErrState = "Alerting";
    # service lets the alert router merge reports of one outage.
    labels = {
      inherit severity;
      service = "ups";
    };
    annotations.summary = summary;
  };
in {
  sops.secrets.nut_upsmon_password.sopsFile = ./secrets.yaml;

  power.ups = {
    enable = true;
    mode = "standalone";
    ups.apc = {
      driver = "usbhid-ups";
      port = "auto";
      description = "APC Back-UPS BE650G2-GR";
      # APC's USB vendor ID; keeps the driver off any other HID device.
      directives = ["vendorid = 051d"];
    };
    users.upsmon = {
      passwordFile = config.sops.secrets.nut_upsmon_password.path;
      upsmon = "primary";
    };
    upsmon.monitor.apc = {
      user = "upsmon";
      type = "primary";
    };
  };

  # {{{ Monitoring
  yomi.ports.prometheus-nut-exporter = 8464;
  services.prometheus.exporters.nut = {
    enable = true;
    port = config.yomi.ports.prometheus-nut-exporter;
    # upsd lets anyone on loopback read variables. Without this list the
    # exporter leaves out battery.runtime.
    nutVariables = [
      "battery.charge"
      "battery.charge.low"
      "battery.runtime"
      "battery.runtime.low"
      "battery.voltage"
      "input.voltage"
      "ups.load"
      "ups.realpower.nominal"
      "ups.status"
    ];
  };
  services.prometheus.scrapeConfigs = [
    {
      job_name = "ups";
      metrics_path = "/ups_metrics";
      params.ups = ["apc"];
      static_configs = [{targets = ["127.0.0.1:${toString config.yomi.ports.prometheus-nut-exporter}"];}];
    }
  ];
  # Everything on the UPS: inari, the RAID enclosure and whatever else is
  # plugged in.
  services.prometheus.rules = [
    (builtins.toJSON {
      groups = [
        {
          name = "ups";
          rules = [
            {
              record = "yomi:ups_power_watts";
              # ups.load is a percentage of ups.realpower.nominal.
              expr = "network_ups_tools_ups_load / 100 * network_ups_tools_ups_realpower_nominal";
            }
            {
              record = "yomi:ups_energy_kwh_per_day";
              expr = "avg_over_time(yomi:ups_power_watts[1d]) * 24 / 1000";
            }
            {
              record = "yomi:ups_cost_eur_per_month";
              expr = "yomi:ups_energy_kwh_per_day * 30 * ${toString pricePerKwh}";
            }
            {
              # The UPS's own runtime estimate with a full battery. Against
              # the load at the time, a falling trend over months is the
              # battery ageing; the estimate is not linear in load.
              record = "yomi:ups_full_runtime_seconds";
              expr = "network_ups_tools_battery_runtime and network_ups_tools_battery_charge >= 100";
            }
          ];
        }
      ];
    })
  ];
  services.grafana.provision.dashboards.settings.providers = [
    {
      name = "ups";
      type = "file";
      options.path = pkgs.linkFarm "ups-dashboards" [
        {
          name = "ups.json";
          path = import ./dashboard.nix {inherit pkgs;};
        }
      ];
    }
  ];
  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-ups";
      folder = "Alerts";
      # On battery the runtime is about half an hour; check every minute.
      interval = "1m";
      rules = map alert [
        {
          uid = "inari-ups-on-battery";
          title = "UPS on battery";
          expr = ''max(network_ups_tools_ups_status{flag="OB"})'';
          for = "1m";
          severity = "critical";
          summary = "inari has been running on the UPS battery for a minute. upsmon shuts it down when the battery runs low.";
        }
        {
          uid = "inari-ups-unreachable";
          title = "UPS not reporting";
          # The exporter answers without UPS data when the USB link or the
          # driver is gone; target down alone would miss that.
          expr = ''absent(network_ups_tools_ups_status{flag="OL"})'';
          for = "5m";
          severity = "critical";
          summary = "No status from the UPS for 5 minutes. Without it upsmon cannot shut inari down in an outage. Check the USB cable and upsdrv.service.";
        }
        {
          uid = "inari-ups-replace-battery";
          title = "UPS battery needs replacing";
          expr = ''max(network_ups_tools_ups_status{flag="RB"})'';
          for = "10m";
          severity = "warning";
          summary = "The UPS reports that its battery needs replacing.";
        }
        {
          uid = "inari-ups-runtime-low";
          title = "UPS runtime under 5 minutes";
          # On mains this means the load has grown too large for the battery.
          expr = "network_ups_tools_battery_runtime < bool 300";
          for = "5m";
          severity = "warning";
          summary = "The UPS would last less than 5 minutes. Check the load on the UPS or the battery.";
        }
      ];
    }
  ];
  # }}}
}
