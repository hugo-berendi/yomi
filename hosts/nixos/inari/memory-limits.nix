{lib, ...}: {
  # T3 resets the child agents slice to host RAM minus 4 GiB. Limit its
  # parent so concurrent agents and their Hako VMs share one budget.
  # Two QEMU processes died on a day with a 29.6 GiB peak on 2026-12-29.
  systemd.user.slices.app-t3code.sliceConfig = {
    MemoryHigh = "20G";
    MemoryMax = "26G";
    MemorySwapMax = "4G";
    CPUWeight = 50;
    IOWeight = 25;
  };

  # {{{ Memory limits for heavy services
  systemd.services =
    lib.mapAttrs (_: sc: {
      serviceConfig = lib.mapAttrs (_: lib.mkForce) sc;
    }) {
      immich-server = {
        MemoryMax = "4G";
        MemoryHigh = "3G";
      };

      immich-machine-learning = {
        # SigLIP2 needs room alongside face recognition and OCR models.
        MemoryMax = "6G";
        MemoryHigh = "5G";
      };

      jellyfin = {
        MemoryMax = "4G";
        MemoryHigh = "3G";
      };

      paperless-scheduler = {
        MemoryMax = "2G";
        MemoryHigh = "1536M";
      };

      paperless-consumer = {
        MemoryMax = "2G";
        MemoryHigh = "1536M";
      };

      paperless-web = {
        MemoryMax = "2G";
        MemoryHigh = "1536M";
      };

      paperless-task-queue = {
        MemoryMax = "2G";
        MemoryHigh = "1536M";
      };

      loki = {
        MemoryMax = "2G";
        MemoryHigh = "1536M";
      };

      grafana = {
        MemoryMax = "1G";
        MemoryHigh = "768M";
      };

      forgejo = {
        MemoryMax = "1G";
        MemoryHigh = "768M";
      };

      postgresql = {
        MemoryMax = "4G";
        MemoryHigh = "3G";
      };
    };
  # }}}

  # {{{ Higher swappiness for servers with many services
  boot.kernel.sysctl."vm.swappiness" = lib.mkForce 30;
  # }}}
}
