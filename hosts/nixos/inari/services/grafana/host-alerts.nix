# Alerts on the host itself: memory, pressure, free space, units and lost logs.
# Pool percentages and datasets are in ../zfs/capacity.nix, OOM kills cAdvisor
# can attribute to a service in ../cadvisor.nix. Thresholds were checked
# against 30 days of samples up to 2026-12-30.
_: let
  # The watchdog reports Prometheus itself; without this, each rule here would
  # add its own alert to that outage.
  alert = rule: import ../../lib/grafana-alert.nix rule // {execErrState = "KeepLast";};
  # The unit without ".service" is what Gatus and the watchdog call a service,
  # so the alert router merges their reports. "$$" is Grafana's escape for "$"
  # in provisioned labels. "with" because an evaluation error has no name.
  unitService = ''{{ with $$labels.name }}{{ reReplaceAll "\\.service$$" "" . }}{{ end }}'';
  failed = ''systemd_unit_state{state="failed"}'';
in {
  # systemd_service_restart_total counts only restarts by Restart=, so timers
  # and nixos-rebuild do not look like a crash loop.
  services.prometheus.exporters.systemd.extraFlags = ["--systemd.collector.enable-restart-count"];

  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-host";
      folder = "Alerts";
      interval = "1m";
      rules = map alert [
        {
          uid = "inari-node-oom";
          title = "Kernel killed a process for lack of memory";
          # Only kills cAdvisor missed; it names the service for the others.
          expr = ''
            (increase(node_vmstat_oom_kill[10m]) > bool 0)
            unless on () (sum(increase(container_oom_events_total[10m])) > 0)'';
          # cAdvisor and the node exporter are scraped up to a minute apart.
          for = "2m";
          severity = "warning";
          service = "resources";
          summary = "The OOM killer ran on inari and no service was identified. Find the process with: journalctl -k --grep 'Out of memory|oom-kill'";
        }
        {
          uid = "inari-memory-pressure";
          title = "Memory pressure";
          expr = "rate(node_pressure_memory_stalled_seconds_total[5m]) > bool 0.1";
          for = "10m";
          keepFiringFor = "30m";
          severity = "warning";
          service = "resources";
          summary = "Every process on inari has been waiting for memory more than 10% of the time for 10 minutes. Find the largest service with systemd-cgtop -m and stop or limit it before the OOM killer picks one.";
        }
        {
          uid = "inari-io-pressure";
          title = "Disk pressure";
          # Backups and scrubs reach 0.4.
          expr = "rate(node_pressure_io_stalled_seconds_total[5m]) > bool 0.5";
          for = "15m";
          keepFiringFor = "30m";
          severity = "warning";
          service = "resources";
          summary = "Every process on inari has been waiting for the disks more than half of the time for 15 minutes. Find the cause with systemd-cgtop -i and zpool iostat -v 5.";
        }
        {
          uid = "inari-pool-space-critical";
          title = "Less than 10 GiB free";
          # One alert per pool: its datasets share the free space and are
          # mounted in some 60 places. /root is the exporter's own ProtectHome
          # tmpfs.
          expr = ''
            min by (pool) (label_replace(node_filesystem_avail_bytes{fstype="zfs",mountpoint!="/root"}, "pool", "$1", "device", "([^/]+).*"))
            < bool 10737418240'';
          for = "2m";
          keepFiringFor = "30m";
          severity = "critical";
          service = "storage";
          summary = "{{ $labels.pool }} has less than 10 GiB left; at 0 every service fails its writes. Delete large recent data first, then the snapshots that still hold it: zfs list -t snapshot -s used";
        }
        {
          uid = "inari-unit-failed";
          title = "Unit failed";
          # The 10-minute window bridges the retries of units on a timer, such
          # as vpn-egress-check. With "for", a failure has to last 5 minutes.
          # Only failed units are returned: some 700 zeros would each be an
          # alert instance.
          expr = "max by (name) (max_over_time(${failed}[10m])) == 1";
          for = "15m";
          severity = "warning";
          service = unitService;
          summary = "{{ $labels.name }} has failed. See: journalctl -u {{ $labels.name }} -n 50";
        }
        {
          uid = "inari-unit-restart-loop";
          title = "Unit keeps restarting";
          # A loop that systemd gave up on is a failed unit, reported above.
          expr = ''
            (sum by (name) (increase(systemd_service_restart_total[30m])) > 4)
            unless on (name) (max by (name) (max_over_time(${failed}[10m])) == 1)'';
          for = "5m";
          severity = "warning";
          service = unitService;
          summary = "systemd restarted {{ $labels.name }} more than 4 times in 30 minutes. See: journalctl -u {{ $labels.name }} -n 100";
        }
        {
          uid = "inari-loki-discards";
          title = "Loki discards logs";
          # Loki answers these pushes with an error while /ready and the
          # watchdog's query for recent lines stay fine.
          expr = "sum(increase(loki_discarded_samples_total[10m])) > bool 100";
          for = "0s";
          keepFiringFor = "1h";
          severity = "warning";
          service = "loki";
          summary = "Loki refused more than 100 log lines in 10 minutes. The limit that was hit is the reason label of loki_discarded_samples_total: stream_limit means a label with too many values in alloy.nix, rate_limited a unit that logs too much.";
        }
      ];
    }
  ];
}
