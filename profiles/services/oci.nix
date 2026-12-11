{
  config,
  lib,
  ...
}: let
  cfg = config.yomi.containers;
in {
  options.yomi.containers = {
    enable = lib.mkEnableOption "yomi's OCI containers integration";
  };

  config = lib.mkIf cfg.enable {
    virtualisation.oci-containers.backend = "docker";

    virtualisation.docker = {
      enable = true;
      autoPrune = {
        enable = true;
        # Without --all only dangling images go. Digest bumps leave the old
        # tagged image behind: on inari 12 of 22 images (15.5 GB) were unused.
        flags = ["--all"];
      };

      # Per-container stop timeouts are useless if the daemon stops waiting
      # first. Game servers need this long to write their world out.
      daemon.settings.shutdown-timeout = 120;
    };

    environment.persistence = {
      "/persist/state".directories = ["/var/lib/containers/storage"];
      "/persist/local/cache".directories = [
        # The backend above is docker, which keeps its image and layer store
        # here. Without persistence every boot re-pulled every image. Cache,
        # not state: containers keep their data in bind mounts, and on inari
        # image pulls and prunes made up much of the churn that state's
        # snapshots and restic set had to hold (33 GB store, 15.6 GB pruned).
        "/var/lib/docker"
        "/var/lib/containers/cache"
      ];
    };

    # Hosts that serve their own DNS cannot resolve a registry during early
    # boot. The default start limit turned that transient failure into a unit
    # that stayed dead until it was restarted by hand.
    systemd.services =
      lib.mapAttrs' (
        name: _:
          lib.nameValuePair "${config.virtualisation.oci-containers.backend}-${name}" {
            startLimitIntervalSec = 0;
            serviceConfig.RestartSec = lib.mkForce "30s";
          }
      )
      config.virtualisation.oci-containers.containers;
  };
}
