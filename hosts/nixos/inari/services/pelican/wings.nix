{
  pkgs,
  config,
  ...
}: let
  dockerNetwork = import ../../lib/docker-network.nix;
  # Wings reads its whole configuration from one YAML file, node credentials
  # included. Rendering it through sops keeps the node token out of a
  # repository that is mirrored to a public forge, and produces a real file
  # rather than a store symlink.
  configFile = config.sops.templates."pelican-wings.yml".path;
  panelOrigin = config.virtualisation.oci-containers.containers.pelican-panel.environment.APP_URL;
  nodeSecret = {
    sopsFile = ../../secrets.yaml;
    restartUnits = ["wings.service"];
  };
in {
  # {{{ Ports and reachability
  yomi.ports = {
    pelican-node1 = 8448;
  };
  yomi.network.exposure.pelican-node1 = {
    interface = "br0";
    service = "wings";
  };
  # }}}
  sops.secrets = {
    pelican_wings_uuid = nodeSecret;
    pelican_wings_token_id = nodeSecret;
    pelican_wings_token = nodeSecret;
  };

  sops.templates."pelican-wings.yml".content = ''
    debug: false
    uuid: ${config.sops.placeholder.pelican_wings_uuid}
    token_id: ${config.sops.placeholder.pelican_wings_token_id}
    token: ${config.sops.placeholder.pelican_wings_token}
    api:
      host: 0.0.0.0
      port: ${toString config.yomi.ports.pelican-node1}
      ssl:
        enabled: false
      upload_limit: 256
    system:
      data: /var/lib/pelican/volumes
      sftp:
        bind_port: 2022
    docker:
      network:
        name: pelican_nw
        network_mode: pelican_nw
    allowed_mounts: []
    # The panel runs on this machine. Going out through the public hostname
    # meant resolving it against the local AdGuard, which has no record for it
    # -- wings died with "no such host" on every start.
    remote: 'http://127.0.0.1:${toString config.yomi.ports.pelican-panel}'
    # Browser uploads and console connections originate at the public panel.
    allowed_origins:
      - ${builtins.toJSON panelOrigin}
  '';

  systemd.services.wings-network = {
    description = "Create Pelican Wings Docker Network";
    after = ["docker.service"];
    requires = ["docker.service"];
    before = ["wings.service"];
    path = [pkgs.docker];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      ${dockerNetwork {
        name = "pelican_nw";
        options = ["--subnet 172.21.0.0/16" "--driver bridge"];
      }}
    '';
    preStop = ''
      docker network rm pelican_nw || true
    '';
    wantedBy = ["multi-user.target"];
  };

  systemd.services.wings = {
    description = "Pelican Wings Daemon";
    # Wings rewrites the rendered YAML on startup. Track the template input
    # so an unrelated system activation does not restart the daemon.
    restartTriggers = [config.sops.templates."pelican-wings.yml".file];
    after = ["docker.service" "network.target" "wings-network.service"];
    requires = ["docker.service" "wings-network.service"];
    serviceConfig = {
      User = "root";
      WorkingDirectory = "/var/lib/pelican";
      ExecStart = "${pkgs.pelican-wings}/bin/wings --config ${configFile}";
      Restart = "on-failure";
      RestartSec = "5s";
      LimitNOFILE = 4096;
      RuntimeDirectory = "wings";

      # Wings is root and drives docker, so a compromise is root either way;
      # this only narrows what the process itself can touch. ProtectSystem is
      # "full", not "strict": wings writes install scripts to /tmp/pelican for
      # dockerd to bind into installer containers, and logs to
      # /var/log/pelican, so /tmp and /var stay writable and PrivateTmp stays
      # off. Connecting to /run/docker.sock is unaffected. Unverified at
      # runtime until the next switch.
      ProtectSystem = "full";
      ReadWritePaths = ["/etc/pelican"];
      ProtectHome = true;
      NoNewPrivileges = true;
      ProtectKernelTunables = true;
      ProtectKernelModules = true;
      ProtectKernelLogs = true;
      ProtectClock = true;
      ProtectHostname = true;
      RestrictRealtime = true;
      RestrictSUIDSGID = true;
      LockPersonality = true;
      SystemCallArchitectures = "native";
      RestrictAddressFamilies = ["AF_UNIX" "AF_INET" "AF_INET6" "AF_NETLINK"];
    };

    wantedBy = ["multi-user.target"];
  };

  yomi.web.at.wings = {
    port = config.yomi.ports.pelican-node1;
    transport = "pangolin";
    authentication = "application";
  };

  # The panel reaches wings over the LAN; wings checks its node token.
  yomi.web.at.wings-local = {
    port = config.yomi.ports.pelican-node1;
    transport = "nginx";
    authentication = "application";
  };
  # Let's Encrypt rejects ARI replacement orders for this expired certificate.
  systemd.services."acme-order-renew-${config.yomi.web.at.wings-local.host}".environment.LEGO_ARI_DISABLE = "true";

  # networking.firewall is disabled on this host; see ../../networking/nftables.nix
  # for what is actually reachable.

  # /etc/pelican is back, but this time nothing writes a NixOS-managed file
  # into it: wings keeps its machine-id and passwd file there and needs them to
  # survive the rollback. The config itself lives in /run/secrets/rendered.
  # Bind-mounting this path while environment.etc also targeted it was what
  # broke wings before.
  systemd.tmpfiles.rules = [
    "d /etc/pelican 0700 root root -"
    "d /var/lib/pelican/volumes 0700 root root -"
  ];
  yomi.persistence.at.state.apps.pelican.directories = [
    {directory = "/etc/pelican";}
    {directory = "/var/lib/pelican";}
  ];

  environment.systemPackages = [pkgs.pelican-wings];
}
