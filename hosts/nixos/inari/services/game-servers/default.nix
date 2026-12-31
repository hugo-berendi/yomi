{
  config,
  lib,
  pkgs,
  ...
}: let
  ports = config.yomi.ports;
  play = config.yomi.web.at.play;
  systemctl = "${config.systemd.package}/bin/systemctl";
  programs = builtins.path {
    path = ./.;
    name = "game-servers";
    filter = path: type: type == "regular" && lib.hasSuffix ".py" path;
  };
  games = {
    valheim = "docker-valheim.service";
    vrising = "vrising.service";
    windrose = "docker-windrose.service";
  };
  settings = pkgs.writeText "game-servers.json" (builtins.toJSON {
    inherit games;
    inherit (play) port url;
    journalctl = "${config.systemd.package}/bin/journalctl";
    inherit systemctl;
    control_socket = "/run/game-server-control.sock";
    vrising_game_port = ports.vrising;
    vrising_query_port = ports.vrising-query;
    vrising_backend = config.services.vrising.gamePort;
    vrising_query_backend = config.services.vrising.queryPort;
    vrising_log = "/persist/data/vrising/data/VRisingServer.log";
    windrose_status = "/persist/data/windrose/server/windrose_plus_data/server_status.json";
  });
  hardening = {
    NoNewPrivileges = true;
    CapabilityBoundingSet = "";
    PrivateTmp = true;
    PrivateDevices = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    ProtectClock = true;
    ProtectControlGroups = true;
    ProtectKernelLogs = true;
    ProtectKernelModules = true;
    ProtectKernelTunables = true;
    RestrictSUIDSGID = true;
    UMask = "0077";
  };
in {
  yomi.ports.play = 8598;
  yomi.web.at.play = {
    transport = "pangolin";
    proxyAddress = "127.0.0.1";
    # Friends get a Pangolin account with this role and nothing else. Pangolin
    # creates the role from the blueprint; the Admin role is always let in.
    authentication = "gateway";
    pangolin.roles = ["Spielserver"];
    homepage = {
      group = "Entertainment";
      name = "Spielserver";
      icon = "mdi-gamepad-variant";
      description = "Valheim, V Rising und Windrose starten";
    };
  };

  users.groups.game-servers = {};
  users.users.game-servers = {
    isSystemUser = true;
    group = "game-servers";
    extraGroups = ["systemd-journal"];
  };

  # Only the local, dedicated account can request the six allowed operations.
  # The root process is spawned per connection and has no access to IP sockets.
  systemd.sockets.game-server-control = {
    wantedBy = ["sockets.target"];
    listenStreams = ["/run/game-server-control.sock"];
    socketConfig = {
      Accept = true;
      SocketGroup = "game-servers";
      SocketMode = "0660";
      RemoveOnStop = true;
    };
  };
  systemd.services."game-server-control@" = {
    description = "Start or stop a game server";
    serviceConfig =
      hardening
      // {
        ExecStart = "${pkgs.python3}/bin/python ${programs}/control.py ${settings}";
        StandardInput = "socket";
        StandardOutput = "socket";
        StandardError = "journal";
        RuntimeMaxSec = 10;
        RestrictAddressFamilies = ["AF_UNIX"];
      };
  };

  systemd.services.game-servers = {
    description = "On-demand game servers";
    wantedBy = ["multi-user.target"];
    requires = ["game-server-control.socket"];
    after = ["game-server-control.socket" "sops-nix.service"];
    environment = {
      inherit (config.services.n8n.environment) NTFY_URL NTFY_TOPIC;
    };
    serviceConfig =
      hardening
      // {
        User = "game-servers";
        Group = "game-servers";
        ExecStart = "${pkgs.python3}/bin/python ${programs}/daemon.py ${settings}";
        EnvironmentFile = config.sops.templates."n8n-alert-router.env".path;
        Restart = "on-failure";
        RestartSec = 3;
        RestrictAddressFamilies = ["AF_UNIX" "AF_INET"];
      };
  };
}
