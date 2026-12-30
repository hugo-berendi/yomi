{
  config,
  lib,
  ...
}: {
  # {{{ Imports
  imports =
    [
      ../../../profiles/server.nix
      ../../../profiles/services/anubis.nix

      ./networking
      ./filesystems
      ./hardware
      ./memory-limits.nix
      ./nix-builds.nix
      ./auto-upgrade.nix
    ]
    # Every service in ./services, one file or directory each.
    ++ import ../../../lib/import-dir.nix ./services
    # The wizard saves hardware choices alongside the restored checkout.
    ++ lib.optional (builtins.pathExists ./recovery-local.nix) ./recovery-local.nix;
  home-manager.users.${config.yomi.pilot.name}.imports = [./home.nix];
  # }}}

  system.stateVersion = "24.05";

  yomi.pilot.name = "hugob";
  programs.hako.enable = true;
  yomi.diabetes.enable = true;
  # The imported weeks were checked against Glooko's CGM web summary.
  yomi.diabetes.weeklyEmailEnable = true;
  yomi.nullstart-publish = {
    enable = true;
    startDate = "2026-12-25";
    visibility = "public";
  };
  yomi.nullstart-instagram.enable = true;
  yomi.machine.interactible = true;
  yomi.containers.enable = true;
  yomi.postgres.enable = true;
  yomi.wireless.enable = false;
  yomi.anubis.enable = true;
  yomi.meilisearch.sopsFile = ./secrets.yaml;
  yomi.meilisearch.environment = "production";

  # Keep systemd-oomd out of the memory-reclaim path while diagnosing the
  # recurring corruption. EFI-pstore later showed that oomd was merely the
  # current task in some crashes, not their common cause.
  # Remove once the recurring corruption is resolved, and re-test after the
  # hardware migration (docs/inari-migration.md), which may remove its cause.
  systemd.oomd.enable = lib.mkForce false;

  # Inari logs about 150 MB a day, so the shared 256M cap kept under two days
  # (2026-12-11: 260 MB since 12-09 23:31) and a crash found later had already
  # lost its logs. 2G keeps about two weeks.
  services.journald.settings.Journal.SystemMaxUse = "2G";

  # The configured root dataset is rolled back to @blank on every boot. Ensure the
  # home mountpoint itself follows the pilot user's current dynamically
  # allocated UID before Home Manager starts; persisted contents are separate
  # mounts below this directory.
  systemd.tmpfiles.rules = let
    pilot = config.users.users.${config.yomi.pilot.name};
  in [
    "d ${pilot.home} ${pilot.homeMode} ${pilot.name} ${pilot.group} -"
    # /tmp is on the root dataset of the nearly full zroot, not a tmpfs, and
    # agents leave whole checkouts there. On 2026-12-29 it held 32 GB, 13 GB
    # of it unused for five days or more, inside systemd's default of 10d.
    # This file sorts before systemd's tmp.conf, so this line replaces its one.
    "q /tmp 1777 root root 5d"
  ];

  # {{{ Machine ids
  networking.hostName = "inari";
  networking.hostId = "14725dd3";
  # }}}
  # {{{ Bootloader
  boot.loader.systemd-boot.enable = true;
  # }}}
  # {{{ DNS records
  # LAN clients reach nginx and SSH directly. Pangolin provides the same
  # hostnames as private aliases when away from home.
  yomi.dns.records = [
    {
      at = config.networking.hostName;
      type = "A";
      value = config.yomi.inari.lanIPv4;
    }
  ];
  # }}}
}
