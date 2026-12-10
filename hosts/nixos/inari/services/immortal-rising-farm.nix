{
  config,
  inputs,
  ...
}: {
  # Immortal Rising farms online in an Android emulator and logs back in two
  # hours after the pilot played on another device; see the
  # immortal-rising-farm repository.
  imports = [inputs.immortal-rising-farm.nixosModules.default];

  # The emulator listens on localhost: its console on consolePort, its adb
  # endpoint on the port after it, and gRPC for T3 Code's device panel.
  yomi.ports = {
    immortal-rising-console = 5554;
    immortal-rising-adb = 5555;
    immortal-rising-grpc = 8554;
    immortal-rising-dashboard = 8425;
  };

  # The dashboard has buttons that spend game currency and no login of its
  # own, so it listens on localhost only and nginx serves it at
  # farm.hugo-berendi.de (LAN and NetBird) behind Pocket ID. Pocket ID's
  # "LAN sign-in" client needs https://farm.hugo-berendi.de/oauth2/callback.
  yomi.web.at.immortal-rising-dashboard = {
    subdomain = "farm";
    transport = "nginx";
    authentication = "proxy";
    proxyAddress = "127.0.0.1";
    # Every path needs the sign-in, so a health check would only see the
    # redirect to Pocket ID.
    monitor.enable = false;
  };
  # The live view is one endless response; nginx's buffering would hold the
  # frames back.
  services.nginx.virtualHosts.${config.yomi.web.at.immortal-rising-dashboard.host}.locations."/stream" = {
    proxyPass = "http://127.0.0.1:${toString config.yomi.ports.immortal-rising-dashboard}";
    extraConfig = ''
      proxy_buffering off;
      proxy_read_timeout 1h;
    '';
  };

  services.immortal-rising-farm = {
    enable = true;
    # The pilot, so T3 Code's device panel (which runs as the pilot) can show
    # and drive the emulator.
    user = config.yomi.pilot.name;
    # The device grows to about 8 GiB of disk images. /raid5pool is not wiped
    # on boot and has room, unlike zroot (88 % full); the T3 Code test VM keeps
    # its disk there too. The Google and game logins live in it; losing it
    # means signing in again, not losing game progress, so no backup.
    stateDir = "/raid5pool/immortal-rising-farm";
    # The pilot's runtime directory (uid 1001, lingering), where the device
    # panel looks for the emulator's gRPC endpoint.
    discoveryDir = "/run/user/1001";
    consolePort = config.yomi.ports.immortal-rising-console;
    grpcPort = config.yomi.ports.immortal-rising-grpc;
    dashboard = {
      enable = true;
      host = "127.0.0.1";
      port = config.yomi.ports.immortal-rising-dashboard;
    };
  };

  # The emulator advertises itself in discoveryDir once, at start. Without
  # this ordering it can start at boot before logind creates the directory,
  # run fine, and stay invisible to the device panel.
  systemd.services.immortal-rising-emulator = {
    after = ["user-runtime-dir@1001.service"];
    wants = ["user-runtime-dir@1001.service"];
  };
}
