{
  config,
  pkgs,
  ...
}: let
  app = pkgs.callPackage ./package.nix {};
  state = "/var/lib/news-briefing";
  command = "${app}/bin/yomi-news";
  sandbox = {
    User = "news-briefing";
    Group = "news-briefing";
    StateDirectory = "news-briefing";
    StateDirectoryMode = "0700";
    UMask = "0077";
    NoNewPrivileges = true;
    PrivateTmp = true;
    PrivateDevices = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectControlGroups = true;
    RestrictSUIDSGID = true;
    RestrictAddressFamilies = ["AF_UNIX" "AF_INET" "AF_INET6"];
    MemoryMax = "256M";
    CPUQuota = "50%";
  };
in {
  yomi.ports = {
    miniflux = 8525;
    news-briefing = 8526;
  };
  yomi.web.at.miniflux = {
    transport = "nginx";
    authentication = "application";
    proxyAddress = "127.0.0.1";
    homepage = {
      group = "Tooling";
      name = "Miniflux";
      icon = "miniflux.svg";
      description = "RSS und tägliches Nachrichtenbriefing";
    };
  };
  services.miniflux = {
    enable = true;
    adminCredentialsFile = config.sops.secrets.miniflux_admin.path;
    config = {
      LISTEN_ADDR = "127.0.0.1:${toString config.yomi.ports.miniflux}";
      BASE_URL = config.yomi.web.at.miniflux.url;
      # Only authenticated Miniflux users can add feeds; this permits our loopback feed.
      FETCHER_ALLOW_PRIVATE_NETWORKS = "1";
      POLLING_FREQUENCY = 30;
    };
  };
  sops.secrets.miniflux_admin.sopsFile = ../../secrets.yaml;
  systemd.services.miniflux = {
    after = ["sops-nix.service"];
    serviceConfig = {
      ProtectSystem = "strict";
      PrivateTmp = true;
      MemoryMax = "256M";
    };
  };

  users.groups.news-briefing = {};
  users.users.news-briefing = {
    isSystemUser = true;
    group = "news-briefing";
  };
  yomi.persistence.at.state.apps.news-briefing.directories = [
    {
      directory = state;
      user = "news-briefing";
      group = "news-briefing";
      mode = "0700";
    }
  ];
  # PostgreSQL state and all databases already use the shared persistence/backup module.
  systemd.services.news-briefing-rss = {
    description = "Loopback RSS for the Miniflux daily briefing";
    wantedBy = ["multi-user.target"];
    serviceConfig =
      sandbox
      // {
        ExecStart = "${command} serve --port ${toString config.yomi.ports.news-briefing}";
        ReadOnlyPaths = [state];
        IPAddressDeny = "any";
        IPAddressAllow = "localhost";
        Restart = "on-failure";
      };
  };
  systemd.services.news-briefing = {
    description = "Publish one German news edition per Berlin day";
    after = ["network-online.target"];
    wants = ["network-online.target"];
    # Deliberately no dependency on llama.cpp: never start or download a model here.
    environment = {
      NEWS_AI_URL = "http://127.0.0.1:${toString config.yomi.ports.llama-cpp-classifier}/v1/chat/completions";
      # Enabling this scheduled workload authorizes waking the existing local model.
      # Ad-hoc CLI probes default to refusing a sleeping model.
      NEWS_ALLOW_MODEL_WAKE = "1";
    };
    serviceConfig =
      sandbox
      // {
        Type = "oneshot";
        ExecStart = "${command} publish";
        TimeoutStartSec = "20min";
        Nice = 15;
      };
  };
  systemd.timers.news-briefing = {
    wantedBy = ["timers.target"];
    timerConfig = {
      # Hourly retries after breakfast; a successful day does no further fetching.
      OnCalendar = "*-*-* 07..23:00:00 Europe/Berlin";
      Persistent = true;
      RandomizedDelaySec = 60;
    };
  };
  system.build.news-briefing = app;
  system.build.news-briefing-tests = app.tests;
}
