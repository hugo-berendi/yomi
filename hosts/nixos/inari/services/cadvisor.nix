# cAdvisor reports CPU, memory, disk I/O, network and pressure per cgroup:
# every systemd service and every Docker container, which node-exporter only
# sees as the host total. This is what shows which service draws the power or
# grows its memory.
#
# Its disk I/O does not show SSD writes per service: ZFS writes from kernel
# threads, so they land in the root cgroup. On 2026-12-30 all .service cgroups
# together had 6 MB of the NVMe's 451 GB of the last day. Writes are therefore
# recorded per disk and per ZFS dataset below.
{
  config,
  pkgs,
  ...
}: {
  yomi.ports.cadvisor = 8469;
  services.cadvisor = {
    enable = true;
    port = config.yomi.ports.cadvisor;
    extraOptions = [
      # Everything else (per-CPU, TCP tables, processes) multiplies series
      # without answering a question asked here.
      "-enable_metrics=cpu,memory,diskIO,network,pressure,oom_event"
      # The default is every second.
      "-housekeeping_interval=30s"
      # Container labels and environment would become metric labels.
      "-store_container_labels=false"
      # Docker here uses the containerd image store (overlayfs snapshotter),
      # for which cAdvisor's Docker support asks containerd for each
      # container (container/docker/factory.go, namespace "moby"). That is
      # the containerd dockerd starts, not /run/containerd; without this,
      # containers appear only as unnamed docker-<id>.scope cgroups.
      "-containerd=/run/docker/containerd/containerd.sock"
    ];
  };
  # Upstream runs it as root without a sandbox. It needs root to read every
  # cgroup and the Docker and containerd sockets, but writes nothing and
  # talks only to loopback and those sockets.
  systemd.services.cadvisor.serviceConfig = {
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    NoNewPrivileges = true;
    ProtectKernelModules = true;
    RestrictSUIDSGID = true;
    IPAddressAllow = "localhost";
    IPAddressDeny = "any";
  };
  # One "service" label for systemd units (system and user, by unit name) and
  # Docker containers (by container name). user@<uid>.service contains the
  # user units and would count them twice.
  services.prometheus.ruleFiles = let
    perService = query: ''
      label_replace(${query ''{id=~".+\\.service", id!~".*/user@[0-9]+\\.service"}''}, "service", "$1", "id", ".*/([^/]+)\\.service")
      or label_replace(${query ''{name!=""}''}, "service", "$1", "name", "(.+)")'';
  in [
    ((pkgs.formats.json {}).generate "cadvisor-rules.json" {
      groups = [
        {
          name = "cadvisor";
          rules = [
            {
              record = "yomi:service_cpu_cores";
              expr = "sum by (service) (${perService (sel: "rate(container_cpu_usage_seconds_total${sel}[5m])")})";
            }
            {
              record = "yomi:service_memory_bytes";
              expr = "sum by (service) (${perService (sel: "container_memory_working_set_bytes${sel}")})";
            }
            {
              # Share of the CPU time the host spends busy, times the draw
              # above the week's lowest. An estimate: disks, fans and the
              # RAID enclosure are in the baseline and stay unattributed.
              record = "yomi:service_power_watts_estimate";
              expr = ''
                yomi:service_cpu_cores
                / scalar(sum(rate(node_cpu_seconds_total{mode!~"idle|iowait|steal"}[5m])))
                * scalar(yomi:ups_power_watts - min_over_time(yomi:ups_power_watts[7d]))'';
            }
          ];
        }
        {
          name = "disk-writes";
          interval = "5m";
          rules = [
            {
              # What reached each disk in the last day; graph it for the trend.
              record = "yomi:disk_written_bytes:increase1d";
              expr = ''sum by (device) (increase(node_disk_written_bytes_total{device=~"nvme.+|sd.+"}[1d]))'';
            }
            {
              # Logical bytes before compression and RAIDZ parity, so these do
              # not add up to the disk totals. Shows which dataset to look at.
              record = "yomi:zfs_dataset_written_bytes:increase1d";
              expr = "sum by (dataset) (increase(node_zfs_zpool_dataset_nwritten[1d]))";
            }
            {
              # The drive's own wear counter, averaged over a week.
              record = "yomi:ssd_written_bytes_per_day:avg7d";
              expr = "sum by (device) (increase(smartctl_device_bytes_written[7d])) / 7";
            }
          ];
        }
      ];
    })
  ];
  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-resources";
      folder = "Alerts";
      interval = "5m";
      rules = map (rule: import ../lib/grafana-alert.nix (rule // {service = "resources";})) [
        {
          uid = "inari-service-memory-growth";
          title = "Service memory keeps growing";
          # Above 1 GiB and on course for half of the host's memory within a
          # week at the last day's rate: a leak, not a cache settling.
          expr = ''
            (predict_linear(yomi:service_memory_bytes[1d], 604800) > bool scalar(0.5 * node_memory_MemTotal_bytes))
            and yomi:service_memory_bytes > 1073741824'';
          for = "1h";
          severity = "warning";
          summary = "{{ $labels.service }} would use half of inari's memory within a week at the last day's growth.";
        }
        {
          uid = "inari-service-oom";
          title = "Service killed for lack of memory";
          expr = "sum by (id, name) (increase(container_oom_events_total[10m])) > bool 0";
          for = "0s";
          severity = "warning";
          summary = "The kernel's OOM killer hit {{ $labels.name }}{{ $labels.id }}.";
        }
      ];
    }
  ];
  services.prometheus.scrapeConfigs = [
    {
      job_name = "cadvisor";
      scrape_interval = "30s";
      static_configs = [{targets = ["127.0.0.1:${toString config.yomi.ports.cadvisor}"];}];
    }
  ];
}
