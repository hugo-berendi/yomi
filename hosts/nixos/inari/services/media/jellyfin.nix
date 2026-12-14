{
  config,
  lib,
  pkgs,
  ...
}: {
  # {{{ Ports
  yomi.ports = {
    jellyfin = 8422;
  };
  # }}}
  # {{{ Reverse proxy
  yomi.web.at.media = {
    port = config.yomi.ports.jellyfin;
    transport = "pangolin";
    authentication = "application";
    monitor = {
      enable = true;
      name = "jellyfin";
    };
    pangolin = {
      labels = ["media"];
      healthCheck = {
        enable = true;
        path = "/health";
      };
    };
    homepage = {
      group = "Media";
      name = "Jellyfin";
      icon = "jellyfin.svg";
      description = "Media server";
      widget = {
        type = "jellyfin";
        url = "http://127.0.0.1:${toString config.yomi.ports.jellyfin}";
        key = "{{HOMEPAGE_VAR_JELLYFIN_API_KEY}}";
        enableBlocks = true;
        enableNowPlaying = true;
      };
    };
  };
  # }}}
  # {{{ Secrets
  sops.secrets.jellyfin_oidc_secret = {
    sopsFile = ../../secrets.yaml;
    owner = config.services.jellyfin.user;
    group = config.services.jellyfin.group;
  };

  # }}}
  # {{{ Jellyfin service
  services.jellyfin = {
    enable = true;
    openFirewall = false;
  };
  systemd.services.jellyfin = lib.mkIf config.services.jellyfin.enable {
    preStart = let
      setPort = pkgs.writeShellApplication {
        name = "jellyfin-port";
        runtimeInputs = [pkgs.coreutils pkgs.gnugrep pkgs.gnused];
        text = builtins.readFile ./jellyfin-port.sh;
      };
    in ''
      ${lib.getExe setPort} ${config.services.jellyfin.configDir}/network.xml ${toString config.yomi.ports.jellyfin}
    '';
  };
  # }}}
  # {{{ Persistence
  yomi.persistence.at.state.apps.jellyfin.directories = [
    {
      directory = config.services.jellyfin.dataDir;
      mode = "u=rwx,g=rx,o=";
      user = config.services.jellyfin.user;
      group = config.services.jellyfin.group;
    }
    {
      directory = config.services.jellyfin.cacheDir;
      mode = "u=rwx,g=rx,o=";
      user = config.services.jellyfin.user;
      group = config.services.jellyfin.group;
    }
  ];
  # }}}
}
