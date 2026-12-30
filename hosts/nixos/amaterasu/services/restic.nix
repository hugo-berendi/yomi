{
  config,
  lib,
  pkgs,
  ...
}: let
  inherit (import ../../../../profiles/inventory.nix) inari;
  sets = ["data" "state"];
in {
  # Backups of /persist/data and /persist/state, pushed over sftp to a
  # dedicated, chrooted account on inari (see hosts/nixos/inari/services/restic/default.nix).
  #
  # Unlike inari's own local set, this is real redundancy: a different disk in
  # a different box, not another dataset on the same one. It is also only
  # reachable while amaterasu is on the home network, so a failed run is
  # retried until it succeeds. Inari's off-site set includes the received
  # repository.
  sops.secrets.amaterasu_restic_ssh_key.sopsFile = ../secrets.yaml;

  # The backup must use the LAN without relying on MagicDNS. Keep checking
  # Inari's pinned host key even when connecting directly to its IPv4 address.
  programs.ssh.extraConfig = ''
    Host inari-restic
      HostName ${inari.ipv4}
      HostKeyAlias inari
      IdentityFile ${config.sops.secrets.amaterasu_restic_ssh_key.path}
      # A connection that died in suspend would otherwise hang the oneshot,
      # and a running unit swallows every later timer.
      ServerAliveInterval 60
      ServerAliveCountMax 5
  '';

  yomi.restic = {
    enable = true;
    repository = "sftp:restic-amaterasu@inari-restic:/data";
  };

  # An interrupted prune leaves an exclusive lock, and the next backup fails on
  # it before the module reaches its own unlock. Only stale locks are removed.
  # Failure is ignored: the repository may not exist yet.
  services.restic.backups = lib.genAttrs sets (name: {
    backupPrepareCommand = ''
      #!${pkgs.runtimeShell}
      ${lib.getExe config.services.restic.backups.${name}.package} unlock || true
    '';
  });

  systemd.services = lib.genAttrs (map (name: "restic-backups-${name}") sets) (_: {
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = "30min";
    };
  });
}
