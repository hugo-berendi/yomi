# cAdvisor reports CPU, memory, disk I/O, network and pressure per cgroup:
# every systemd service and every Docker container, which node-exporter only
# sees as the host total. This is what shows which service draws the power or
# grows its memory.
{config, ...}: {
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
    ];
  };
  # Upstream runs it as root without a sandbox. It needs root to read every
  # cgroup and the Docker socket, but writes nothing and talks only to
  # loopback and that socket.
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
  services.prometheus.scrapeConfigs = [
    {
      job_name = "cadvisor";
      scrape_interval = "30s";
      static_configs = [{targets = ["127.0.0.1:${toString config.yomi.ports.cadvisor}"];}];
    }
  ];
}
