{config, ...}: {
  # {{{ Imports
  imports = [
    ./vpn.nix
    ./bazarr.nix
    ./sonarr.nix
    ./radarr.nix
    ./qbittorrent.nix
    ./navidrome.nix
    ./spotify-sync
    ./kodama.nix
    ./audiomuse.nix
    ./jellyseerr.nix
    ./jellyfin.nix
    ./prowlarr.nix
    ./flaresolverr.nix
  ];
  # }}}
  # {{{ Nixarr
  nixarr = {
    enable = true;
    stateDir = "/var/lib/media";
    mediaDir = "/raid5pool/media";
    mediaUsers = ["jellyfin" "sonarr" "radarr" "bazarr"];
  };
  # }}}
  # {{{ Persistence
  yomi.persistence.at.state.apps.nixarr.directories = [
    {
      directory = config.nixarr.stateDir;
      # Services own their subdirectories. Only root may replace them.
      mode = "u=rwx,g=rx,o=rx";
    }
  ];
  # }}}
}
