{
  pkgs,
  config,
  lib,
  ...
}: {
  imports = [./capacity.nix];
  options.yomi.inari.tpmUnlock = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = "Unlock the encryption root with a key sealed to this machine's TPM.";
  };
  config = {
    # {{{ ZFS config
    services.zfs = {
      trim = {
        # Temporarily disabled while investigating kernel panics observed during
        # ZFS I/O. Re-enable after the system is stable without rescue settings.
        # Remove this override once a manual `zpool trim zroot` completes without a panic.
        enable = false;
      };
      autoScrub = {
        enable = true;
        interval = "weekly";
      };
      zed = {
        settings = {
          ZED_DEBUG_LOG = "/tmp/zed.debug.log";
          ZED_EMAIL_ADDR = ["alert@hugo-berendi.de"];
          ZED_EMAIL_PROG = "${pkgs.msmtp}/bin/msmtp";
          ZED_EMAIL_OPTS = "@ADDRESS@";

          ZED_NOTIFY_INTERVAL_SECS = 3600;
          # Mail about faults only, not about every clean scrub.
          ZED_NOTIFY_VERBOSE = false;

          ZED_USE_ENCLOSURE_LEDS = true;
          ZED_SCRUB_AFTER_RESILVER = true;
        };
      };
    };
    # }}}
    # {{{ Remote SSH unlocking
    boot.kernelParams = ["ip=dhcp"];
    boot.initrd = {
      availableKernelModules = ["r8169"];
      # Unlock the encrypted root pool using a random key sealed to Inari's TPM.
      # The blob lives on the ESP rather than in this repository: it is key
      # material, and the repository is mirrored to a public forge. It is read
      # at install time and baked into the initrd. An Age-encrypted copy of the
      # same key sits next to it as /boot/zroot-recovery-key.age.
      clevis = {
        enable = config.yomi.inari.tpmUnlock;
        devices = lib.mkIf config.yomi.inari.tpmUnlock {
          ${config.yomi.inari.rootDataset}.secretFile = "/boot/zroot-key.jwe";
        };
      };
      # Clevis 24 needs both commands for PCR-bound TPM sessions.
      systemd.storePaths = lib.mkIf config.yomi.inari.tpmUnlock [
        "${pkgs.tpm2-tools}/bin/tpm2_startauthsession"
        "${pkgs.tpm2-tools}/bin/tpm2_policypcr"
      ];
      network = {
        enable = true;
        ssh = {
          enable = true;
          port = 2222;
          authorizedKeys = lib.map toString config.users.users.${config.yomi.pilot.name}.openssh.authorizedKeys.keyFiles;
          hostKeys = ["/etc/secrets/initrd/ssh_host_rsa_key"];
        };
      };
    };
    # Keep the normal credential request enabled as a recovery fallback if TPM
    # unlocking fails. Recovery then means booting rescue media, decrypting
    # /boot/zroot-recovery-key.age with an Age key from .sops.yaml and running
    # zfs load-key -L file://<decrypted> zroot.
    boot.zfs.requestEncryptionCredentials = true;
    yomi.persistence.at.state.apps.zfs-initrd.directories = [{directory = "/etc/secrets/initrd";}];
    # }}}
    # {{{ Sanoid
    services.sanoid = {
      enable = true;

      # Snapshot actual data on raid5pool
      datasets."raid5pool" = {
        autosnap = true;
        autoprune = true;
        recursive = true;
        yearly = 0;
        monthly = 12;
        weekly = 4;
        daily = 7;
        hourly = 24;
      };

      # Irreplaceable user data: calendars, contacts and game server worlds.
      # This dataset was silently unsnapshotted between 2025-11 and 2026-09
      # because only state was listed here. One monthly: restic keeps twelve
      # locally and off-site, and on the NVMe the monthlies held 25 GB.
      datasets."${config.yomi.inari.rootDataset}/root/persist/data" = {
        autosnap = true;
        autoprune = true;
        recursive = true;
        yearly = 0;
        monthly = 1;
        weekly = 4;
        daily = 7;
        hourly = 24;
      };

      # Snapshots for system state on zroot (includes databases like Immich).
      # Short-term rollback only: restic keeps three daily, one weekly and one
      # monthly copy on raid5pool. On 2026-12-29 state grew by 45 GB in a day,
      # 31 GB of it one agent's scratch directory, and the pool filled up.
      # Snapshots keep such data allocated after it is deleted, so this is how
      # many days a cleanup takes to free anything.
      datasets."${config.yomi.inari.rootDataset}/root/persist/state" = {
        autosnap = true;
        autoprune = true;
        recursive = true;
        yearly = 0;
        monthly = 0;
        weekly = 0;
        daily = 3;
        hourly = 24;
      };
    };
    # }}}
  };
}
