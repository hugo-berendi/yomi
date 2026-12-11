{
  config,
  lib,
  ...
}: let
  cfg = config.yomi.externalHeartbeat;
  domain = config.yomi.dns.domain;
  host = "heartbeat.${domain}";
  # /var/lib/yomi is root-only and cannot be traversed by Healthchecks.
  state = "/var/lib/yomi-heartbeat";
  service = "yomi-heartbeat";
  port = 8524;
in {
  options.yomi.externalHeartbeat.enable = lib.mkEnableOption ''
    an independent Healthchecks instance for off-site heartbeat monitoring.
    Provision `secret-key` under ${state}, readable
    by the healthchecks group, before enabling it
  '';

  config = lib.mkIf cfg.enable {
    services.healthchecks = {
      enable = true;
      inherit port;
      listenAddress = "127.0.0.1";
      settings = {
        ALLOWED_HOSTS = [host];
        SITE_NAME = "Yomi Heartbeat";
        SITE_ROOT = "https://${host}";
        SECURE_PROXY_SSL_HEADER = "HTTP_X_FORWARDED_PROTO,https";
        REGISTRATION_OPEN = false;
        SECRET_KEY_FILE = "${state}/secret-key";
      };
    };

    # Keep both Python workers and migrations within one memory budget.
    systemd.slices.yomi-heartbeat.sliceConfig = {
      MemoryHigh = "320M";
      MemoryMax = "512M";
    };
    systemd.services =
      lib.genAttrs ["healthchecks" "healthchecks-migration" "healthchecks-sendalerts"] (_: {
        serviceConfig.Slice = "yomi-heartbeat.slice";
      })
      // {healthchecks-sendreports.enable = false;};

    systemd.tmpfiles.rules = [
      "d ${state} 0750 root healthchecks -"
      "z ${state}/secret-key 0640 root healthchecks -"
    ];

    services.traefik.dynamicConfigOptions.http = {
      routers.${service} = {
        entryPoints = ["websecure"];
        rule = "Host(`${host}`)";
        inherit service;
        tls.certResolver = "letsencrypt";
      };
      services.${service}.loadBalancer.servers = [
        {url = "http://127.0.0.1:${toString port}";}
      ];
    };

    yomi.dns.records = [
      {
        at = "heartbeat";
        type = "CNAME";
        value = "${config.yomi.expose.publicHost}.";
      }
    ];
  };
}
