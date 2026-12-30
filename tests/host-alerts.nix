# The PromQL behind Grafana's host alerts, run against made-up samples.
{
  pkgs,
  rules,
}: let
  inherit (pkgs) lib;
  alerts = lib.concatMap (group: group.rules) rules.groups;
  query = uid: (lib.head (lib.findFirst (rule: rule.uid == uid) (throw "no rule ${uid}") alerts).data).model.expr;
  series = name: values: {
    series = name;
    inherit values;
  };
  sample = labels: value: {inherit labels value;};
  # name, samples a minute apart, rule, and what it returns at each time
  case = name: input_series: uid: expected: {
    inherit name input_series;
    interval = "1m";
    promql_expr_test =
      lib.mapAttrsToList (eval_time: exp_samples: {
        inherit eval_time exp_samples;
        expr = query uid;
      })
      expected;
  };
  unit = name: values: series ''systemd_unit_state{name="${name}",state="failed"}'' values;
  restarts = name: values: series ''systemd_service_restart_total{name="${name}"}'' values;
  space = device: mountpoint: values: series ''node_filesystem_avail_bytes{device="${device}",mountpoint="${mountpoint}",fstype="zfs"}'' values;
  testFile = pkgs.writeText "host-alert-tests.json" (builtins.toJSON {
    evaluation_interval = "1m";
    tests = [
      (case "An OOM kill cAdvisor did not see" [
          (series "node_vmstat_oom_kill" "2x10 3x30")
          (series ''container_oom_events_total{id="/a"}'' "0x40")
        ] "inari-node-oom" {
          "10m" = [(sample "{}" 0)];
          "13m" = [(sample "{}" 1)];
          "30m" = [(sample "{}" 0)];
        })
      (case "An OOM kill cAdvisor reports is not reported twice" [
        (series "node_vmstat_oom_kill" "2x10 3x30")
        (series ''container_oom_events_total{id="/a"}'' "0x10 1x30")
      ] "inari-node-oom" {"13m" = [];})
      (case "Stalled for 6 s and for 12 s a minute" [
          (series "node_pressure_memory_stalled_seconds_total" "0+3x20 72+12x20")
        ] "inari-memory-pressure" {
          "15m" = [(sample "{}" 0)];
          "35m" = [(sample "{}" 1)];
        })
      (case "Backup load, then a saturated disk" [
          (series "node_pressure_io_stalled_seconds_total" "0+24x20 516+36x20")
        ] "inari-io-pressure" {
          "15m" = [(sample "{}" 0)];
          "35m" = [(sample "{}" 1)];
        })
      (case "Many mounts of one pool are one alert, and /root does not count" [
          (space "zroot/a/state" "/persist/state" "9e9x5")
          (space "zroot/a/state" "/var/lib/loki" "9e9x5")
          (space "zroot/a/root" "/root" "1e9x5")
          (space "raid5pool" "/raid5pool" "5e12x5")
        ] "inari-pool-space-critical" {
          "2m" = [(sample ''{pool="zroot"}'' 1) (sample ''{pool="raid5pool"}'' 0)];
        })
      (case "A retry on a timer does not interrupt a failure; healthy units are absent" [
          (unit "vpn-egress-check.service" "1x20 0 1x20")
          (unit "nixos-upgrade.service" "0x5 1x40")
          (unit "nginx.service" "0x41")
        ] "inari-unit-failed" {
          "21m" = [(sample ''{name="vpn-egress-check.service"}'' 1) (sample ''{name="nixos-upgrade.service"}'' 1)];
        })
      (case "A recovered unit clears" [(unit "wg.service" "1x10 0x20")] "inari-unit-failed" {
        "15m" = [(sample ''{name="wg.service"}'' 1)];
        "25m" = [];
      })
      (case "Crash loops, but not a few restarts, a manual restart or a unit that gave up" [
        (restarts "few.service" "0x10 3x30")
        (restarts "manual.service" "9x10 0x30")
        (restarts "gave-up.service" "0+1x40")
        (unit "gave-up.service" "0x30 1x10")
      ] "inari-unit-restart-loop" {"40m" = [];})
      {
        name = "A crash loop is found";
        interval = "1m";
        input_series = [(restarts "hakari.service" "0+1x40")];
        promql_expr_test = [
          {
            expr = "(${query "inari-unit-restart-loop"}) > bool 0";
            eval_time = "40m";
            exp_samples = [(sample ''{name="hakari.service"}'' 1)];
          }
        ];
      }
      (case "Discards are summed over their reasons" [
          (series ''loki_discarded_samples_total{reason="stream_limit"}'' "0x10 0+60x10 600x30")
          (series ''loki_discarded_samples_total{reason="rate_limited"}'' "5x50")
        ] "inari-loki-discards" {
          "9m" = [(sample "{}" 0)];
          "20m" = [(sample "{}" 1)];
          "40m" = [(sample "{}" 0)];
        })
    ];
  });
in
  pkgs.runCommand "host-alert-tests" {nativeBuildInputs = [pkgs.prometheus.cli];} ''
    promtool test rules ${testFile}
    touch "$out"
  ''
