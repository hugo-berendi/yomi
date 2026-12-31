# The start page: one light per area, worked out from many metrics at once,
# what the alert router holds open, and below them the combined
# views (power against CPU, cost, forecasts, network, services). Grafana
# stacks the panels full width on a phone.
#
# The derived yomi:* series are recording rules in the files of the services
# they read (ups, zfs/capacity, network-quality, cadvisor); the lights are
# recorded from situation-checks.nix.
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
  # One per area of situation-checks.nix, from its recorded status.
  light = i: a: {
    inherit (a) title description;
    gridPos = pos (i * 4) 0 4 4;
    datasource = prometheus;
    type = "stat";
    targets = [(instant ''yomi:area_status{area="${a.area}"}'')];
    fieldConfig.defaults = {
      noValue = "Keine Daten";
      # Grafana's default base color is green, which made a light without data
      # look fine. The mapped values below bring their own color.
      thresholds = {
        mode = "absolute";
        steps = [
          {
            color = "#6e6a86";
            value = null;
          }
        ];
      };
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
  lights = lib.imap0 light (import ./situation-checks.nix lib).areas;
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
        title = "Was gerade offen ist";
        description = "Alles, was der Alarmrouter als offen führt: Grafana-Regeln, n8n und der Watchdog. Nur Kritisches klingelt; Warnungen kommen einmal leise und stehen dann hier und im Morgenbericht.";
        type = "table";
        datasource = prometheus;
        gridPos = pos 0 4 18 7;
        targets = [
          (instant "sort(time() - yomi_alert_open_since_seconds)"
            // {format = "table";})
        ];
        transformations = [
          {
            id = "organize";
            options = {
              excludeByName = {
                Time = true;
                instance = true;
                job = true;
                host = true;
              };
              indexByName = {
                severity = 0;
                service = 1;
                title = 2;
                Value = 3;
              };
              renameByName = {
                severity = "Stufe";
                service = "Dienst";
                title = "Meldung";
                Value = "Offen seit";
              };
            };
          }
        ];
        fieldConfig = {
          defaults.noValue = "Nichts offen";
          overrides = [
            {
              matcher = {
                id = "byName";
                options = "Offen seit";
              };
              properties = [
                {
                  id = "unit";
                  value = "dtdurations";
                }
                {
                  id = "decimals";
                  value = 0;
                }
              ];
            }
            {
              matcher = {
                id = "byName";
                options = "Stufe";
              };
              properties = [
                {
                  id = "mappings";
                  value = [
                    {
                      type = "value";
                      options = {
                        critical = {
                          text = "Kritisch";
                          color = "red";
                        };
                        warning = {
                          text = "Warnung";
                          color = "orange";
                        };
                        info = {
                          text = "Info";
                          color = "blue";
                        };
                      };
                    }
                  ];
                }
                {
                  id = "custom.cellOptions";
                  value.type = "color-text";
                }
                {
                  id = "custom.width";
                  value = 110;
                }
              ];
            }
          ];
        };
      }
      (stat "Pushes aufs Handy · 7 Tage" "sum(increase(yomi_alert_pushes_total[7d]))" {decimals = 0;} (pos 18 4 6 7))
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
        expr = ''{unit="nixos-rebuild-switch-to-configuration.service"} |= "finished switching to system configuration"'';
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
