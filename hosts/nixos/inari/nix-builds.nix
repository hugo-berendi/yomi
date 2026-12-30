{lib, ...}: {
  # Nix unpacks, compiles and links inside `build-dir`, which defaults to
  # TMPDIR and therefore to /tmp. On this host /tmp is not a tmpfs -- nothing
  # sets boot.tmp.useTmpfs -- so it is the ZFS root, on the NVMe.
  #
  # The NVMe saw 3.6 TB of writes in the week to 2026-12-30. Build
  # scratch is disposable and competes with the databases on that drive.
  #
  # Scratch first moved to /raid5pool, which saved the NVMe but made the
  # node builds unusable. n8n (unfree, so never in cache.nixos.org) and the
  # OIDC seerr fork build here, and pnpmConfigHook's patchShebangs reads the
  # head of every executable in node_modules. On raidz1 spinning disks that
  # random-read load sat at ~120 IOPS per disk with IO pressure 40% "full";
  # the flake-update check took 162 minutes against a 180 minute CI timeout,
  # with 7 minutes of CPU time.
  #
  # So scratch lives in RAM. The cap turns a runaway build into ENOSPC rather
  # than an OOM: swap is zram, already holding ~13 GB, and the ARC takes up
  # to 8 GiB. The largest local build, n8n, unpacks 2.1 GB of pnpm deps, so
  # 16G leaves room for two heavy builds side by side.
  #
  # If the mount fails, /nix/build is a plain directory on zroot and scratch
  # lands on the NVMe again -- slower wear, not a broken nix-daemon.
  fileSystems."/nix/build" = {
    device = "tmpfs";
    fsType = "tmpfs";
    options = ["size=16G" "mode=0755" "noatime"];
  };

  nix.settings = {
    # At 50 GiB available, concurrent Lix clients repeatedly waited on
    # auto-GC. Allow the 8 GiB emergency reservation and 6 GiB of churn
    # before collecting. Aim above the reserve's 48 GiB rearm threshold.
    min-free = lib.mkForce (36 * 1024 * 1024 * 1024);
    max-free = lib.mkForce (64 * 1024 * 1024 * 1024);
    build-dir = "/nix/build";
    max-jobs = 2;
    cores = 2;
  };
  # The floor above is the emergency brake; this keeps the pool near half
  # full by not letting a week of CI leftovers pile up between collections.
  programs.nh.clean.dates = lib.mkForce "daily";

  # Runner limits do not cover work sent to the daemon. Bound both together,
  # including the daemon's build children, so CI cannot consume the memory
  # reserved for applications. This is resource isolation, not a VM boundary.
  systemd.slices.nix-builds.sliceConfig = {
    CPUWeight = 20;
    IOWeight = 10;
    MemoryHigh = "20G";
    MemoryMax = "28G";
    MemorySwapMax = "2G";
  };
  # Lix with Accept=yes runs one instance per connection. The singleton
  # alone left 19.8 GiB of measured working set outside the build budget.
  systemd.services."nix-daemon@".serviceConfig.Slice = "nix-builds.slice";
  systemd.services.nix-daemon.serviceConfig.Slice = "nix-builds.slice";

  # /raid5pool itself is 1777 on disk -- world-writable with a sticky bit,
  # like /tmp -- leftover state from however the pool was first made. Nothing
  # needs that, and every directory under it is created by an explicit rule
  # with its own owner and mode. Group-writable trees like /raid5pool/media
  # (2775 root:media) keep their own modes.
  systemd.tmpfiles.rules = [
    "d /raid5pool 0755 root root -"
  ];
}
