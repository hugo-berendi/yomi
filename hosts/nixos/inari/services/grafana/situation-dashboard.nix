# The start page: one light per area, worked out from many metrics at once,
# the alerts that explain a yellow or red light, and below them the combined
# views (power against CPU, cost, forecasts, network, services). Grafana
# stacks the panels full width on a phone.
#
# The derived yomi:* series are recording rules in the files of the services
# they read (ups, zfs/capacity, network-quality, cadvisor).
{pkgs}: let
  inherit (pkgs) lib;
  prometheus = {
    type = "prometheus";
    uid = "prometheus";
  };
  loki = {
    type = "loki";
    uid = "loki";
  };
  pos = x: y: w: h: {inherit x y w h;};
  target = expr: legendFormat: {
    inherit expr legendFormat;
    datasource = prometheus;
    refId = "A";
  };
  instant = expr: (target expr "") // {instant = true;};

  # {{{ Lights
  # Each check yields 0 (fine), 1 (attention) or 2 (fault), or nothing when
  # it has no data. The light shows the worst; the distinct "check" label
  # keeps "or" from dropping checks with equal (empty) label sets.
  worst = checks: "max(${lib.concatStringsSep " or " (lib.imap0 (i: check: ''label_replace(${check}, "check", "${toString i}", "", "")'') checks)})";
  light = title: description: checks: gridPos: {
    inherit title description gridPos;
    datasource = prometheus;
    type = "stat";
    targets = [(instant (worst checks))];
    fieldConfig.defaults = {
      noValue = "Keine Daten";
      mappings = [
        {
          type = "value";
          options = {
            "0" = {
              text = "Gut";
              color = "green";
            };
            "1" = {
              text = "Achtung";
              color = "orange";
            };
            "2" = {
              text = "Störung";
              color = "red";
            };
          };
        }
      ];
    };
    options = {
      colorMode = "background";
      graphMode = "none";
      textMode = "value";
      reduceOptions.calcs = ["lastNotNull"];
    };
  };
  lights = [
    (light "Strom" "Störung: läuft auf Akku oder die USV meldet nichts. Achtung: Akku tauschen oder Restlaufzeit unter 5 Minuten." [
      ''max(network_ups_tools_ups_status{flag="OB"}) * 2''
      ''(absent(network_ups_tools_ups_status{flag="OL"}) * 2)''
      ''max(network_ups_tools_ups_status{flag="RB"})''
      "max(network_ups_tools_battery_runtime < bool 300)"
    ] (pos 0 0 4 4))
    (light "Speicher" "Störung: Pool nicht ONLINE, Pool über 90 % oder SMART-Fehler. Achtung: Pool über 80 %, voll in unter 30 Tagen oder Platte über 55 °C." [
      "(max(zfs_pool_health) > bool 0) * 2"
      "(max(yomi_zfs_pool_capacity_percent) >= bool 90) * 2"
      "(min(smartctl_device_smart_status) < bool 1) * 2"
      "max(yomi_zfs_pool_capacity_percent) >= bool 80"
      "min(yomi:zfs_pool_days_until_full) < bool 30"
      ''max(smartctl_device_temperature{temperature_type="current"}) > bool 55''
    ] (pos 4 0 4 4))
    (light "Backups" "Störung: eine Sicherung von inari (data, state, offsite) ist älter als 30 Stunden. Achtung: amaterasu seit über 7 Tagen nicht gesichert." [
      ''(max(time() - yomi_restic_last_success_timestamp_seconds{host="inari", backup=~"data|state|offsite"}) > bool 108000) * 2''
      ''max(time() - max by (backup) (last_over_time(yomi_restic_last_success_timestamp_seconds{host="amaterasu"}[8d]))) > bool 604800''
    ] (pos 8 0 4 4))
    (light "Dienste" "Störung: drei oder mehr Endpunkte in Gatus nicht erreichbar. Achtung: ein Endpunkt aus, eine systemd-Unit fehlgeschlagen oder ein Exporter nicht erreichbar." [
      "(count(gatus_results_endpoint_success == 0) >= bool 3) * 2"
      "count(gatus_results_endpoint_success == 0) >= bool 1"
      ''count(systemd_unit_state{state="failed"} == 1) >= bool 1''
      "max(up == bool 0)"
    ] (pos 12 0 4 4))
    (light "Netz" "Störung: Fritzbox verliert Pakete (LAN) oder Quad9 und Cloudflare sind beide weg (Internet). Achtung: Paketverlust ins Internet, Latenz über 100 ms, DNS langsam oder DNS-Statistik veraltet." [
      ''(max(yomi:network_loss_ratio{target="fritzbox"}) > bool 0.05) * 2''
      ''(min(yomi:network_loss_ratio{target=~"quad9|cloudflare"}) > bool 0.5) * 2''
      ''max(yomi:network_loss_ratio{target!="fritzbox"}) > bool 0.02''
      ''max(yomi:network_latency_seconds{target=~"quad9|cloudflare"}) > bool 0.1''
      "max(yomi_adguard_processing_seconds) > bool 0.2"
      "(time() - max(yomi_adguard_last_success_timestamp_seconds)) > bool 600"
    ] (pos 16 0 4 4))
    (light "Hosts" "Störung: inari unter 5 % freiem RAM oder ebisu nicht erreichbar. Achtung: unter 10 % freiem RAM, Prozesse warten auf Speicher oder ein Sensor über 85 °C." [
      "(min(node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) < bool 0.05) * 2"
      ''(max(yomi:network_loss_ratio{target="ebisu"}) > bool 0.5) * 2''
      "min(node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) < bool 0.1"
      "max(rate(node_pressure_memory_waiting_seconds_total[5m])) > bool 0.1"
      "max(node_hwmon_temp_celsius) > bool 85"
    ] (pos 20 0 4 4))
  ];
  # }}}

  # {{{ Panel helpers
  stat = title: expr: defaults: gridPos: {
    inherit title gridPos;
    datasource = prometheus;
    type = "stat";
    targets = [(instant expr)];
    fieldConfig.defaults = {noValue = "Keine Daten";} // defaults;
    options = {
      colorMode = "none";
      graphMode = "none";
      reduceOptions.calcs = ["lastNotNull"];
    };
  };
  series = title: targets: defaults: gridPos:
    {
      inherit title gridPos;
      datasource = prometheus;
      type = "timeseries";
      targets = lib.imap0 (i: t: t // {refId = builtins.elemAt ["A" "B" "C"] i;}) targets;
      fieldConfig = {
        defaults =
          {
            custom = {
              fillOpacity = 10;
              showPoints = "never";
            };
          }
          // removeAttrs defaults ["timeFrom"];
        overrides = [];
      };
      options.tooltip.mode = "multi";
    }
    // lib.optionalAttrs (defaults ? timeFrom) {inherit (defaults) timeFrom;};
  bars = title: expr: legendFormat: unit: gridPos: {
    inherit title gridPos;
    datasource = prometheus;
    type = "bargauge";
    targets = [((target expr legendFormat) // {instant = true;})];
    fieldConfig.defaults = {
      inherit unit;
      min = 0;
      noValue = "Keine Daten";
    };
    options = {
      orientation = "horizontal";
      displayMode = "basic";
      namePlacement = "top";
      valueMode = "color";
      reduceOptions.calcs = ["lastNotNull"];
    };
  };
  row = title: y: {
    inherit title;
    type = "row";
    collapsed = false;
    panels = [];
    gridPos = pos 0 y 24 1;
  };
  # }}}

  panels =
    lights
    ++ [
      {
        title = "Was gerade los ist";
        description = "Aktive und anstehende Alerts. Sie nennen den Grund für eine gelbe oder rote Ampel.";
        type = "alertlist";
        gridPos = pos 0 4 24 7;
        options = {
          viewMode = "list";
          groupMode = "default";
          groupBy = [];
          maxItems = 20;
          sortOrder = 1;
          dashboardAlerts = false;
          alertName = "";
          alertInstanceLabelFilter = "";
          showInstances = true;
          stateFilter = {
            firing = true;
            pending = true;
            error = true;
            noData = false;
            normal = false;
          };
        };
      }
      (row "Energie und Kosten · 39 ct/kWh" 11)
      (stat "Leistung" "yomi:ups_power_watts" {
        unit = "watt";
        decimals = 0;
      } (pos 0 12 6 4))
      (stat "Energie pro Tag" "yomi:ups_energy_kwh_per_day" {
        unit = "kwatth";
        decimals = 2;
      } (pos 6 12 6 4))
      (stat "Kosten pro Monat" "yomi:ups_cost_eur_per_month" {
        unit = "currencyEUR";
        decimals = 2;
      } (pos 12 12 6 4))
      (stat "Kosten pro Jahr" "yomi:ups_cost_eur_per_month * 12" {
        unit = "currencyEUR";
        decimals = 0;
      } (pos 18 12 6 4))
      (lib.recursiveUpdate (series "Leistung und CPU-Last" [
            (target "yomi:ups_power_watts" "Leistung (W)")
            (target ''sum(rate(node_cpu_seconds_total{mode!~"idle|iowait|steal"}[5m]))'' "CPU-Kerne ausgelastet")
          ] {
            min = 0;
          } (pos 0 16 12 8))
        {
          # Watts on the left, busy cores on the right.
          fieldConfig.overrides = [
            {
              matcher = {
                id = "byName";
                options = "CPU-Kerne ausgelastet";
              };
              properties = [
                {
                  id = "custom.axisPlacement";
                  value = "right";
                }
                {
                  id = "unit";
                  value = "short";
                }
              ];
            }
            {
              matcher = {
                id = "byName";
                options = "Leistung (W)";
              };
              properties = [
                {
                  id = "unit";
                  value = "watt";
                }
              ];
            }
          ];
        })
      (bars "Geschätzter Verbrauch je Dienst" "topk(10, yomi:service_power_watts_estimate)" "{{service}}" "watt" (pos 12 16 12 8))
      (row "Prognosen" 24)
      (stat "Pool voll in" "yomi:zfs_pool_days_until_full" {
        unit = "d";
        decimals = 0;
        noValue = "Wächst nicht";
      } (pos 0 25 8 6))
      (series "Akku-Restlaufzeit bei voller Ladung · 90 Tage" [
          (target "yomi:ups_full_runtime_seconds" "Restlaufzeit")
          (target "yomi:ups_power_watts" "Last (W)")
        ] {
          unit = "s";
          timeFrom = "90d";
        } (pos 8 25 8 6))
      (bars "RAM-Zuwachs je Dienst · pro Tag" "topk(5, deriv(yomi:service_memory_bytes[6h]) * 86400 > 0)" "{{service}}" "bytes" (pos 16 25 8 6))
      (row "Netz" 31)
      (series "Latenz" [(target "yomi:network_latency_seconds" "{{target}}")] {
        unit = "s";
        min = 0;
      } (pos 0 32 12 8))
      (series "Paketverlust" [(target "yomi:network_loss_ratio" "{{target}}")] {
        unit = "percentunit";
        min = 0;
      } (pos 12 32 12 8))
      (stat "DNS-Anfragen · 24 h" "yomi_adguard_dns_queries" {decimals = 0;} (pos 0 40 8 4))
      (stat "Davon blockiert" "yomi:dns_blocked_ratio" {
        unit = "percentunit";
        decimals = 1;
      } (pos 8 40 8 4))
      (stat "DNS-Antwortzeit" "yomi_adguard_processing_seconds" {
        unit = "s";
        decimals = 3;
      } (pos 16 40 8 4))
      (row "Dienste" 44)
      (bars "CPU je Dienst" "topk(10, yomi:service_cpu_cores)" "{{service}}" "short" (pos 0 45 12 9))
      (bars "RAM je Dienst" "topk(10, yomi:service_memory_bytes)" "{{service}}" "bytes" (pos 12 45 12 9))
      {
        title = "Alle Ansichten";
        type = "text";
        gridPos = pos 0 54 24 3;
        options = {
          mode = "markdown";
          content = "[Übersicht mit allen Dashboards](/d/yomi-home) · [USV](/d/yomi-ups) · [Infrastruktur](/d/yomi-infrastructure) · [Alerts](/alerting/list)";
        };
      }
    ];

  # Marks on every time series here: what changed, when it changed.
  annotations.list = [
    {
      name = "Switch";
      datasource = loki;
      enable = true;
      iconColor = "blue";
      target = {
        refId = "Anno";
        expr = ''{unit=~".+"} |= "finished switching to system configuration"'';
      };
    }
    {
      name = "Neustart";
      datasource = prometheus;
      enable = true;
      iconColor = "purple";
      titleFormat = "inari neu gestartet";
      target = {
        refId = "Anno";
        expr = "changes(node_boot_time_seconds[2m]) > 0";
        interval = "1m";
      };
    }
    {
      name = "Stromausfall";
      datasource = prometheus;
      enable = true;
      iconColor = "red";
      titleFormat = "Auf Akku";
      target = {
        refId = "Anno";
        expr = ''network_ups_tools_ups_status{flag="OB"} == 1'';
        interval = "1m";
      };
    }
  ];
in
  (pkgs.formats.json {}).generate "yomi-situation.json" {
    inherit annotations;
    uid = "yomi-situation";
    title = "Yomi · Lagebild";
    tags = ["Yomi"];
    schemaVersion = 39;
    refresh = "1m";
    time = {
      from = "now-24h";
      to = "now";
    };
    panels = lib.imap1 (id: p: p // {inherit id;}) panels;
  }
