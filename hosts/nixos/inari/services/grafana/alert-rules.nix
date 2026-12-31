# Grafana's alert rules for backups, exporters and drives. Contact points,
# policies and the rest of Grafana are in ./default.nix.
{lib, ...}: let
  alert = import ../../lib/grafana-alert.nix;

  backupAlert = {
    host,
    backup,
    maxAge,
  }: let
    selector = ''yomi_restic_last_success_timestamp_seconds{host="${host}",backup="${backup}"}'';
    lookback =
      if host == "amaterasu"
      then "8d"
      else "1h";
  in
    alert {
      uid = "${host}-${backup}-stale";
      title = "${host}: ${backup} overdue";
      # Retain laptop successes through sleep; absent series must alert too.
      expr = "((time() - max(last_over_time(${selector}[${lookback}]))) > bool ${toString maxAge}) or absent_over_time(${selector}[${lookback}])";
      noDataState = "Alerting";
      for = "15m";
      severity = "warning";
      service = "restic";
      inherit host;
      summary = "No successful ${backup} run on ${host} within ${toString (maxAge / 3600)} hours.";
    };

  # {{{ Drives
  # SMART's own verdict says PASSED until the drive fails; these move first.
  # Spinning disks report a rotation rate, solid state ones do not.
  spinning = "on (device) group by (device) (smartctl_device_rotation_rate > 0)";
  temperature = ''max by (device) (smartctl_device_temperature{temperature_type="current"})'';
  attribute = name: ''max by (device, attribute_name) (smartctl_device_attribute{attribute_value_type="raw",attribute_name=~"${name}"})'';
  wear = "max by (device) (smartctl_device_percentage_used)";
  driveAlert = rule:
    alert ({
        for = "15m";
        severity = "critical";
        service = "drives";
      }
      // rule);
  driveAlerts = map driveAlert [
    {
      uid = "inari-smart-failure";
      title = "Disk SMART health check failing";
      expr = "min by (device) (smartctl_device_smart_status) < bool 1";
      for = "1m";
      summary = "SMART health check is failing for {{ $labels.device }}. Replace it now.";
    }
    {
      uid = "inari-smart-unreadable";
      title = "Disk without SMART data";
      expr = "(max by (device) (smartctl_device_smartctl_exit_status) > bool 0) or absent(smartctl_device_smart_status)";
      for = "1h";
      severity = "warning";
      summary = "smartctl cannot read {{ $labels.device }}, so it is unmonitored, not healthy.";
    }
    {
      uid = "inari-drive-nvme-warning";
      title = "NVMe critical warning";
      expr = "max by (device) (smartctl_device_critical_warning) > bool 0";
      summary = "{{ $labels.device }} raised its critical_warning: low spare, temperature, reliability, read-only media or failed power-loss protection.";
    }
    {
      uid = "inari-drive-spare";
      title = "NVMe out of spare blocks";
      expr = "min by (device) (smartctl_device_available_spare) <= bool max by (device) (smartctl_device_available_spare_threshold)";
      summary = "{{ $labels.device }} has used up its spare blocks. From here on bad flash shows up as read errors.";
    }
    {
      uid = "inari-drive-surface";
      title = "Disk has unreadable sectors";
      expr = "${attribute "Current_Pending_Sector|Offline_Uncorrectable"} > bool 0";
      summary = "{{ $labels.device }}: {{ $labels.attribute_name }} is above zero, so it holds data it cannot read. Check zpool status and order a replacement.";
    }
    {
      uid = "inari-drive-errors";
      title = "Disk error count above zero";
      expr = "(${attribute "Reallocated_Sector_Ct|UDMA_CRC_Error_Count"} > bool 0) or (max by (device) (smartctl_device_media_errors) > bool 0)";
      severity = "warning";
      summary = "{{ $labels.device }} counted errors {{ $labels.attribute_name }}. UDMA_CRC points at the cable; the others at a drive on its way out if the count keeps growing.";
    }
    {
      uid = "inari-drive-hot";
      title = "Disk too hot";
      expr = "((${temperature} and ${spinning}) >= bool 55) or ((${temperature} unless ${spinning}) >= bool 70)";
      keepFiringFor = "1h";
      severity = "warning";
      summary = "{{ $labels.device }} is above 55 °C (spinning) or 70 °C (solid state). Check the airflow.";
    }
    {
      uid = "inari-drive-wear";
      title = "SSD close to its rated wear";
      # At last month's rate: a week of heavy writes is not a trend.
      expr = "(${wear} >= 90) or (${wear} + 90 * 86400 * max by (device) (deriv(smartctl_device_percentage_used[30d])) >= 100)";
      for = "6h";
      severity = "warning";
      summary = "{{ $labels.device }} has used 90% of its rated write endurance, or will reach 100% within 90 days. Order a replacement.";
    }
  ];
  # }}}
in {
  services.grafana.provision.alerting.rules.settings = {
    apiVersion = 1;
    groups = [
      {
        orgId = 1;
        name = "inari-infrastructure";
        folder = "Alerts";
        interval = "5m";
        rules =
          (map backupAlert (
            lib.mapAttrsToList (backup: maxAge: {
              host = "inari";
              inherit backup maxAge;
            }) {
              data = 30 * 3600;
              state = 30 * 3600;
              offsite = 30 * 3600;
              offsite-check = 8 * 86400;
              offsite-restore = 35 * 86400;
            }
            ++ map (backup: {
              host = "amaterasu";
              inherit backup;
              maxAge = 7 * 86400;
            }) ["data" "state"]
          ))
          ++ driveAlerts
          ++ map alert [
            {
              # A backup of an empty or half-mounted path still succeeds,
              # so the age alerts above stay green. Compare each set's
              # latest snapshot with its own largest in eight days. A set
              # without history compares with itself and stays quiet, so
              # a new set or a fresh metric raises no false alarm.
              uid = "backup-shrunk";
              title = "Backup covers far less than last week";
              expr = "(last_over_time(yomi_restic_last_snapshot_bytes[8d]) / max_over_time(yomi_restic_last_snapshot_bytes[8d])) < bool 0.5";
              for = "15m";
              severity = "warning";
              service = "restic";
              summary = "The latest {{ $labels.backup }} snapshot on {{ $labels.host }} covers less than half the bytes of its largest in eight days. Check that its paths were mounted.";
            }
            {
              uid = "inari-target-down";
              title = "Prometheus target down";
              expr = "up == bool 0";
              for = "15m";
              severity = "warning";
              # "$$" is Grafana's escape for "$" in provisioned labels.
              service = "{{ $$labels.job }}";
              summary = "{{ $labels.job }}/{{ $labels.instance }} has been down for 15 minutes.";
            }
            {
              # ZFS is left out: ../zfs/capacity.nix warns at the same level
              # once per pool. Here each of its mounts sent its own alert, 52
              # on 2026-12-29, and ntfy refused the burst with 429.
              uid = "inari-disk-space-low";
              title = "Disk space low";
              expr = ''min by (instance, mountpoint) (node_filesystem_avail_bytes{fstype!~"tmpfs|ramfs|overlay|zfs"} / node_filesystem_size_bytes{fstype!~"tmpfs|ramfs|overlay|zfs"}) < bool 0.2'';
              for = "10m";
              severity = "warning";
              service = "storage";
              summary = "{{ $labels.mountpoint }} on {{ $labels.instance }} has less than 20% free space.";
            }
            {
              uid = "inari-zfs-pool-degraded";
              title = "ZFS pool degraded";
              expr = "max by (pool) (zfs_pool_health)";
              for = "1m";
              severity = "critical";
              service = "zfs";
              summary = "ZFS pool {{ $labels.pool }} is not ONLINE.";
            }
          ];
      }
    ];
  };
}
