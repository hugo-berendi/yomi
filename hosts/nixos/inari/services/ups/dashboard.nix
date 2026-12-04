# The UPS at a glance: whether inari runs on mains, how full the battery is,
# how long it would last and what everything on the UPS draws. Grafana stacks
# the panels full width on a phone.
{pkgs}: let
  datasource = {
    type = "prometheus";
    uid = "prometheus";
  };
  pos = x: y: w: h: {inherit x y w h;};
  # ups.load is a percentage of ups.realpower.nominal (400 W on the BE650G2).
  watts = "network_ups_tools_ups_load / 100 * network_ups_tools_ups_realpower_nominal";
  stat = title: expr: defaults: gridPos: {
    inherit title datasource gridPos;
    type = "stat";
    targets = [
      {
        inherit datasource expr;
        refId = "A";
        instant = true;
        range = false;
      }
    ];
    fieldConfig.defaults = {noValue = "Keine Daten";} // defaults;
    options = {
      colorMode = "background";
      graphMode = "none";
      reduceOptions.calcs = ["lastNotNull"];
    };
  };
  timeseries = title: expr: defaults: gridPos: {
    inherit title datasource gridPos;
    type = "timeseries";
    targets = [
      {
        inherit datasource expr;
        refId = "A";
        legendFormat = title;
      }
    ];
    fieldConfig.defaults =
      {
        custom = {
          fillOpacity = 10;
          showPoints = "never";
        };
      }
      // defaults;
    options.legend.showLegend = false;
  };
  thresholds = steps: {
    mode = "absolute";
    steps =
      map (s: {
        color = builtins.elemAt s 0;
        value = builtins.elemAt s 1;
      })
      steps;
  };
  panels = [
    (stat "Stromversorgung" ''max(network_ups_tools_ups_status{flag="OB"})'' {
        mappings = [
          {
            type = "value";
            options = {
              "0" = {
                text = "Netz";
                color = "green";
              };
              "1" = {
                text = "Akku";
                color = "red";
              };
            };
          }
        ];
      }
      (pos 0 0 6 4))
    (stat "Akku" "network_ups_tools_battery_charge" {
      unit = "percent";
      thresholds = thresholds [["red" null] ["orange" 30] ["green" 80]];
    } (pos 6 0 6 4))
    (stat "Restlaufzeit" "network_ups_tools_battery_runtime" {
      unit = "s";
      thresholds = thresholds [["red" null] ["orange" 300] ["green" 900]];
    } (pos 12 0 6 4))
    (stat "Leistung" watts {
      unit = "watt";
      decimals = 0;
      thresholds = thresholds [["green" null] ["orange" 240] ["red" 320]];
    } (pos 18 0 6 4))
    (timeseries "Leistung" watts {
      unit = "watt";
      min = 0;
    } (pos 0 4 12 8))
    (timeseries "Netzspannung" "network_ups_tools_input_voltage" {unit = "volt";} (pos 12 4 12 8))
    (timeseries "Akku" "network_ups_tools_battery_charge" {
      unit = "percent";
      min = 0;
      max = 100;
    } (pos 0 12 12 8))
    (timeseries "Restlaufzeit" "network_ups_tools_battery_runtime" {
      unit = "s";
      min = 0;
    } (pos 12 12 12 8))
  ];
in
  (pkgs.formats.json {}).generate "ups.json" {
    uid = "yomi-ups";
    title = "USV · APC BE650G2";
    tags = ["USV"];
    schemaVersion = 39;
    refresh = "1m";
    time = {
      from = "now-24h";
      to = "now";
    };
    panels = pkgs.lib.imap1 (id: p: p // {inherit id;}) panels;
  }
