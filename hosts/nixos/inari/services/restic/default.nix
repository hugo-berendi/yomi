{
  config,
  lib,
  pkgs,
  ...
}: let
  # The parent can be mounted without the child. Never initialize a second
  # repository there or let the laptop write into the hidden directory.
  checkMount = pkgs.writeShellScript "check-backup-dataset" ''
    set -eu
    source=$(${pkgs.util-linux}/bin/findmnt -rn -o SOURCE --mountpoint /raid5pool/backups)
    if [[ $source != raid5pool/backups ]]; then
      echo "Expected raid5pool/backups on /raid5pool/backups" >&2
      exit 1
    fi
  '';
  laptopKey = pkgs.writeShellScript "amaterasu-backup-key" ''
    ${checkMount} || exit 1
    echo "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPmbgq2wcHr/P1rGAnQh3Q6c/5WGbpRUJbTB39eDXfdF restic-amaterasu@inari"
  '';
in {
  imports = [./amaterasu-metrics.nix ./app-state.nix ./restore.nix];
  # Backups of /persist/data and /persist/state. The repository lives on the
  # redundant raid5pool rather than on the NVMe the data itself sits on, so it
  # survives losing zroot.
  #
  # It does not survive losing raid5pool, and that pool is a raidz1 whose third
  # member is a USB-attached disk. Everything irreplaceable that lives only on
  # that pool -- the immich library above all -- therefore also goes off-site.
  yomi.restic = {
    enable = true;
    repository = "/raid5pool/backups/restic";

    # {{{ Off-site
    # Requires b2_bucket, b2_account_id and b2_account_key in
    # hosts/nixos/inari/secrets.yaml; activation fails without them.
    offsite = {
      enable = true;
      sopsFile = ../../secrets.yaml;

      # Roughly 96 GiB as of 2026-09. Everything else on raid5pool is
      # reacquirable: media/movies, media/tv and the 222 GiB of media/comics
      # can all be fetched again.
      paths = [
        "/raid5pool/media/photos" # immich library, 83 GiB, the whole point
        "/raid5pool/media/documents" # paperless documents
        "/raid5pool/data" # paperless index
        "/raid5pool/cloud" # nextcloud files (database is in the postgres dump below)
        "/persist/data" # calendars, contacts, game server worlds
        # amaterasu's own restic repository (received over sftp, below). The
        # laptop's only other copy is itself, so a lost raid5pool would take
        # its whole history. Already encrypted, so it barely deduplicates.
        "/raid5pool/backups/restic-amaterasu"

        # Immich and Nextcloud keep albums, users and file metadata in PostgreSQL. Paperless uses SQLite,
        # covered by the app-state staging job alongside other critical state.
        # postgresqlBackup must complete before this unit may start.
        "/persist/state/var/backup/postgresql"
      ];

      exclude = [
        # immich regenerates all of these from the originals
        "/raid5pool/media/photos/thumbs"
        "/raid5pool/media/photos/encoded-video"
      ];
    };
    # }}}
  };

  # Downloads of the custom-ai experiment (llama.cpp, the upstream Gemma GGUF)
  # and the venv its install-env.sh recreates. Its training runs stay in.
  yomi.restic.sets.state.exclude = map (path: "/persist/state/t3code/home/*/.t3/scratch/custom-ai/${path}") ["dl" "env/v"];

  # {{{ Receiving amaterasu's own backups over sftp
  # amaterasu is a single-disk laptop, so it has no equivalent of a second
  # pool to be "local but redundant" against. This user stands in for that:
  # a dedicated, passphrase-less key (unlike the pilot's own, which amaterasu's
  # unattended restic timer could never unlock) restricted to sftp and
  # chrooted so a compromised laptop can, at worst, read or clobber its own
  # backup set -- not walk the rest of the filesystem.
  users.groups.restic-amaterasu = {};
  users.users.restic-amaterasu = {
    isSystemUser = true;
    group = "restic-amaterasu";
    home = "/raid5pool/backups/restic-amaterasu";
    createHome = false;
  };

  # sshd checks every parent for group write access. Copy the executable
  # rather than resolving a symlink through the nixbld-writable store.
  environment.etc."ssh/amaterasu-backup-key" = {
    source = laptopKey;
    mode = "0555";
  };
  # sshd requires the chroot itself, and everything above it, to be
  # root-owned and not group/other-writable -- the actual backup data lives
  # one level down, in a directory this user does own.
  services.openssh.extraConfig = ''
    Match User restic-amaterasu
      AuthorizedKeysFile none
      AuthorizedKeysCommand /etc/ssh/amaterasu-backup-key
      AuthorizedKeysCommandUser nobody
      ChrootDirectory /raid5pool/backups/restic-amaterasu
      ForceCommand internal-sftp
      AllowTcpForwarding no
      X11Forwarding no
    Match all
  '';
  # }}}

  # The restic repository used to sit directly in the raid5pool root dataset,
  # which sanoid snapshots hourly. Every pack file restic pruned stayed pinned
  # by those snapshots, so the repository could only ever grow. It now has its
  # own dataset with snapshots turned off.
  services.sanoid.datasets."raid5pool/backups" = {
    autosnap = false;
    autoprune = false;
  };

  # Native ZFS mounts have no fileSystems entry. Check each run, including
  # the off-site copy of the laptop repository and the freshness collector.
  services.restic.backups =
    lib.genAttrs
    (lib.filter (name: config.yomi.restic.sets.${name}.enable or false) ["state" "data" "offsite"])
    (_: {
      backupPrepareCommand = ''
        #!${pkgs.runtimeShell}
        exec ${checkMount}
      '';
    });

  systemd.services.amaterasu-backup-metrics.serviceConfig.ExecStartPre = checkMount;
  systemd.services.restic-repository-directories = {
    wantedBy = ["multi-user.target"];
    after = ["zfs-mount.service"];
    before = ["restic-backups-state.service" "restic-backups-data.service"];
    serviceConfig.Type = "oneshot";
    script = ''
      ${checkMount}
      install -d -m 0700 /raid5pool/backups/restic
      install -d -m 0755 /raid5pool/backups/restic-amaterasu
      install -d -m 0700 -o restic-amaterasu -g restic-amaterasu /raid5pool/backups/restic-amaterasu/data
    '';
  };
}
