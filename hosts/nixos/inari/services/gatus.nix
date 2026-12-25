{
  config,
  lib,
  ...
}: let
  port = config.yomi.ports.gatus;
  exposed = lib.optionals config.yomi.expose.enable (lib.attrValues config.yomi.expose.at);
  endpoints =
    (
      if config.yomi.nginx.enable
      then lib.attrValues config.yomi.nginx.at
      else []
    )
    ++ exposed;
  monitored = lib.filter (e: e.enable && e.monitor.enable) endpoints;
  # Gatus mails every outage itself, and the service-status workflow pushes
  # the same outage through the alert router. Once the router path has been
  # checked (yomi.alerting.retireLegacyChannels), the mail goes.
  mail = !config.yomi.alerting.retireLegacyChannels;
  mailAlert = name:
    lib.optional mail {
      type = "email";
      failure-threshold = 3;
      success-threshold = 2;
      send-on-resolved = true;
      description = "${name} is down";
    };
  mkEndpoint = e: {
    inherit (e.monitor) name group interval conditions;
    url = e.url + e.monitor.path;
    alerts = mailAlert e.monitor.name;
  };
  mkInternalHttp = name: realPort: path: {
    inherit name;
    group = "Infrastructure";
    url = "http://127.0.0.1:${toString realPort}${path}";
    interval = "30s";
    conditions = ["[STATUS] == 200"];
    alerts = mailAlert name;
  };
in {
  # {{{ Ports
  yomi.ports = {
    gatus = 8494;
  };
  # }}}
  # {{{ Reverse proxy
  # Which endpoints Gatus checks is decided by each service, with
  # monitor.enable on its yomi.web.at entry.
  yomi.web.at.status = {
    inherit port;
    transport = "nginx";
    authentication = "none";
  };
  # }}}
  # The probes that leave the house. While the way to the Fritzbox is bad they
  # fail together, and the service-status workflow holds them back.
  services.n8n.environment.GATUS_REMOTE_ENDPOINTS =
    lib.concatStringsSep "," (["Infrastructure/ebisu"]
      ++ map (e: "${e.monitor.group}/${e.monitor.name}") (lib.filter (e: e.enable && e.monitor.enable) exposed));
  services.nginx.virtualHosts.${config.yomi.web.at.status.host}.locations."= /metrics".return = "404";
  services.prometheus.scrapeConfigs = [
    {
      job_name = "gatus";
      static_configs = [{targets = ["127.0.0.1:${toString port}"];}];
    }
  ];
  # {{{ Secrets
  sops.secrets.gatus_env = {
    sopsFile = ../secrets.yaml;
    owner = "gatus";
    group = "gatus";
  };
  # }}}
  # {{{ User/Group - upstream uses DynamicUser; we want a stable UID for persistence + sops chown
  users.groups.gatus = {};
  users.users.gatus = {
    isSystemUser = true;
    group = "gatus";
    home = "/var/lib/gatus";
  };
  # {{{ Service
  services.gatus = {
    enable = true;
    environmentFile = config.sops.secrets.gatus_env.path;
    settings = {
      web.port = port;
      metrics = true;

      storage = {
        type = "sqlite";
        path = "/var/lib/gatus/data.db";
      };

      ui = {
        title = "Yomi Status";
        headerStyle = "clean";
      };

      # {{{ Email alerting via no-reply migadu SMTP
      alerting.email = lib.mkIf mail {
        from = "no-reply@tengu.hugo-berendi.de";
        username = "no-reply@tengu.hugo-berendi.de";
        host = "smtp.migadu.com";
        port = 465;
        to = "status@hugo-berendi.de";
        client-type = "ssl";
        password = "\${GATUS_SMTP_PASSWORD}";
        default-alert = {
          enabled = true;
          failure-threshold = 3;
          success-threshold = 2;
          send-on-resolved = true;
        };
      };
      # }}}

      endpoints =
        (map mkEndpoint monitored)
        ++ [
          {
            name = "ebisu";
            group = "Infrastructure";
            url = "tcp://${(import ../../../../profiles/inventory.nix).ebisu.ipv4}:443";
            interval = "30s";
            conditions = ["[CONNECTED] == true"];
          }
          # {{{ Local-only services (probe via 127.0.0.1 for tight SLA)
          (mkInternalHttp "loki" config.yomi.ports.loki "/ready")
          (mkInternalHttp "forgejo" config.yomi.ports.forgejo "")
          (mkInternalHttp "beszel" config.yomi.ports.beszel "")
          (mkInternalHttp "pocket-id" config.yomi.ports.pocket-id "")
          # }}}
        ];
    };
  };
  # }}}
  # {{{ Storage
  yomi.persistence.at.state.apps.gatus.directories = [
    {
      directory = "/var/lib/gatus";
      mode = "u=rwx,g=,o=";
      user = "gatus";
      group = "gatus";
    }
  ];

  systemd.services.gatus.serviceConfig = lib.mkMerge [
    {
      PrivateTmp = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateDevices = true;
      PrivateMounts = true;
      ProtectClock = true;
      ProtectControlGroups = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      RestrictNamespaces = true;
      RestrictSUIDSGID = true;
      SystemCallArchitectures = "native";
    }
    {
      PrivateNetwork = lib.mkForce false;
      RestrictAddressFamilies = lib.mkForce ["AF_INET" "AF_INET6" "AF_UNIX" "AF_NETLINK"];
    }
    {
      DynamicUser = lib.mkForce false;
      User = "gatus";
      Group = "gatus";
      AmbientCapabilities = ["CAP_NET_RAW"];
      CapabilityBoundingSet = ["CAP_NET_RAW"];
      ReadWritePaths = ["/var/lib/gatus"];
    }
  ];
  # }}}
}
