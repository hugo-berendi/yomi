{
  config,
  inputs,
  pkgs,
  lib,
  ...
}: let
  cfg = config.programs.hako;
  pilot = config.yomi.pilot.name;
  cache = "/persist/local/cache/agents";
  hako = inputs.hako.packages.${pkgs.stdenv.hostPlatform.system}.default;
  endpoint = config.yomi.web.at.hako;
  upstream = "127.0.0.1:${toString config.yomi.ports.hako}";
in
  lib.mkIf cfg.enable {
    # QEMU writes throwaway disk changes under Hako's XDG state root.
    # Keeping these on cache avoids both state snapshots and Restic.
    systemd.tmpfiles.rules = ["d ${cache} 0700 ${pilot} users -"];
    programs.hako.package = pkgs.symlinkJoin {
      name = "hako-inari";
      paths = [hako];
      postBuild = ''
        rm "$out/bin/hako"
        ln -s ${pkgs.writeShellScript "hako" ''
          pilot=${lib.escapeShellArg pilot}
          cache=${lib.escapeShellArg cache}
          hako=${hako}/bin/hako
          ${builtins.readFile ./_hako-run.sh}
        ''} "$out/bin/hako"
      '';
    };

    yomi.ports.hako = 8538;

    # Register https://hako.hugo-berendi.de/oauth2/callback on Pocket ID's LAN sign-in client.
    yomi.web.at.hako = {
      transport = "nginx";
      authentication = "proxy";
      proxyAddress = "127.0.0.1";
      monitor.enable = false;
      homepage = {
        group = "Tooling";
        name = "Hako";
        icon = "mdi-desktop-tower-monitor";
        description = "Agent VMs";
      };
    };

    # Hako accepts only loopback Host and Origin. Translate just this site's
    # origin, leaving missing and foreign origins rejected on POST.
    services.nginx.appendHttpConfig = ''
      map $http_origin $hako_origin {
        default "invalid";
        "${endpoint.url}" "http://${upstream}";
      }
    '';
    services.nginx.virtualHosts.${endpoint.host}.locations."/" = {
      recommendedProxySettings = false;
      extraConfig = ''
        proxy_set_header Host ${upstream};
        proxy_set_header Origin $hako_origin;
        proxy_set_header Cookie "";
        proxy_set_header Authorization "";
      '';
    };

    systemd.services.hako-dash = {
      description = "Hako VM dashboard";
      wantedBy = ["multi-user.target"];
      unitConfig.RequiresMountsFor = ["${config.users.users.${pilot}.home}/.local/state/hako"];
      serviceConfig = {
        User = pilot;
        ExecStart = "${cfg.package}/bin/hako-dash --port ${toString endpoint.port}";
        Restart = "on-failure";
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = "read-only";
        PrivateTmp = true;
        RestrictAddressFamilies = ["AF_INET" "AF_INET6" "AF_UNIX"];
      };
    };
  }
