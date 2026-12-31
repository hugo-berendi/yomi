{pkgs, ...}: let
  alert = rule:
    import ../../lib/grafana-alert.nix ({
        for = "5m";
        severity = "warning";
        service = "storage";
      }
      // rule);
in {
  systemd.tmpfiles.rules = ["d /var/lib/restic-metrics 0755 root root -"];
  # Keep the capacity exporter read-only even when the reserve needs a write.
  systemd.services.zfs-emergency-reserve = {
    description = "Release zroot emergency space before writes fail";
    path = [pkgs.zfs];
    script = builtins.readFile ./reserve.sh;
    serviceConfig = {
      Type = "oneshot";
      TimeoutStartSec = "30s";
      ProtectSystem = "strict";
      ProtectHome = true;
      NoNewPrivileges = true;
    };
  };
  systemd.timers.zfs-emergency-reserve = {
    wantedBy = ["timers.target"];
    timerConfig = {
      OnBootSec = "90s";
      OnUnitInactiveSec = "1min";
      AccuracySec = "10s";
    };
  };

  systemd.services.zfs-capacity = {
    description = "Export ZFS capacity and forgotten migration snapshots (read-only)";
    path = [pkgs.zfs];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${pkgs.python3}/bin/python3 ${./capacity.py}";
      TimeoutStartSec = "2m";
      ProtectSystem = "strict";
      ReadWritePaths = ["/var/lib/restic-metrics"];
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
  systemd.timers.zfs-capacity = {
    wantedBy = ["timers.target"];
    timerConfig = {
      OnBootSec = "2m";
      OnUnitActiveSec = "5m";
    };
  };
  services.prometheus.ruleFiles = [
    ((pkgs.formats.json {}).generate "zfs-capacity-rules.json" {
      groups = [
        {
          name = "zfs-capacity";
          rules = [
            {
              # Days until 100% at last week's rate. A pool that is not
              # growing has no series; capped at ten years. The Lagebild and
              # the morning report show it; an alert on it fired whenever zroot
              # was on the rising side of its usual swings.
              record = "yomi:zfs_pool_days_until_full";
              expr = "((100 - yomi_zfs_pool_capacity_percent) / (deriv(yomi_zfs_pool_capacity_percent[7d]) * 86400)) > 0 < 3650";
            }
          ];
        }
      ];
    })
  ];
  # Grafana keeps a rule that disappears from its files and goes on alerting.
  services.grafana.provision.alerting.rules.settings.deleteRules =
    map (uid: {
      orgId = 1;
      inherit uid;
    }) [
      "inari-zfs-full-soon"
      "inari-dataset-space-critical"
    ];
  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-zfs-capacity";
      folder = "Alerts";
      interval = "1m";
      rules = map alert [
        {
          uid = "inari-zfs-capacity-warning";
          title = "ZFS pool above 80%";
          expr = "yomi_zfs_pool_capacity_percent >= bool 80";
          noDataState = "Alerting";
          for = "1h";
          # zroot moved between 59% and 95% in December 2026, across 80% every
          # few days. Until it stays below for a day, that is one incident.
          keepFiringFor = "1d";
          summary = "{{ $labels.pool }} is at least 80% full. Check snapshot retention as well as live data; Nix GC cannot release blocks held by snapshots.";
        }
        {
          uid = "inari-zfs-capacity-critical";
          title = "ZFS pool above 90%";
          expr = "yomi_zfs_pool_capacity_percent >= bool 90";
          noDataState = "Alerting";
          keepFiringFor = "6h";
          severity = "critical";
          summary = "{{ $labels.pool }} is at least 90% full. Review snapshots now, before ZFS slop space blocks writes.";
        }
        {
          uid = "inari-zfs-migration-snapshot-old";
          title = "Migration snapshot needs review";
          expr = "yomi_zfs_migration_snapshot_age_seconds > bool (14 * 86400)";
          # A pool without migration snapshots is the desired state.
          summary = "{{ $labels.snapshot }} is older than 14 days. Verify recovery and explicitly retire the migration snapshot; it can pin garbage-collected Nix paths.";
        }
        {
          uid = "inari-zfs-capacity-stale";
          title = "ZFS capacity collector overdue";
          expr = "(time() - yomi_zfs_capacity_last_success_timestamp_seconds > bool 900) or absent(yomi_zfs_capacity_last_success_timestamp_seconds)";
          noDataState = "Alerting";
          summary = "ZFS capacity collection has not succeeded for 15 minutes.";
        }
      ];
    }
  ];
}
