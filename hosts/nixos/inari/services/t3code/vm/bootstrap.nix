{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.yomi.t3codeVm;
  stateDir = "/var/lib/t3code-vm";
  bootstrap = pkgs.writeScript "t3code-vm-bootstrap" ''
    #!${pkgs.python3}/bin/python3
    ${builtins.readFile ./bootstrap.py}
  '';
in {
  options.yomi.t3codeVm = {
    pilot = lib.mkOption {
      type = lib.types.str;
      default = config.yomi.pilot.name;
      description = "Local pilot account that gets the VM's SSH key for t3code-test.";
    };
    guestHostPublicKeyFile = lib.mkOption {
      type = lib.types.path;
      default = "${stateDir}/guest_host_ed25519.pub";
      description = "Guest host public key consumed by the parent seed provisioner.";
    };
    guestHostKeyFile = lib.mkOption {
      type = lib.types.path;
      default = "${stateDir}/guest_host_ed25519";
      description = "Persistent guest host ed25519 private key consumed by the parent seed provisioner.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.t3code-vm-host-keys = {
      description = "Create persistent T3 VM SSH management keys";
      before = ["t3code-vm-provision.service"];
      wantedBy = ["multi-user.target"];
      serviceConfig = {
        Type = "oneshot";
        User = "t3code-vm";
        Group = "t3code-vm";
        UMask = "0077";
        ExecStart = pkgs.writeShellScript "t3code-vm-host-keys" ''
          set -eu
          if [ ! -s ${stateDir}/ssh_key ]; then
            ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" -f ${stateDir}/ssh_key
          fi
          if [ ! -s ${cfg.guestHostKeyFile} ] && [ ! -s ${cfg.guestHostPublicKeyFile} ]; then
            ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" -f ${cfg.guestHostKeyFile}
          fi
          test -s ${cfg.managementKeyFile}
          test -s ${cfg.guestHostKeyFile}
          test -s ${cfg.guestHostPublicKeyFile}
          printf '10.231.0.2 %s\n' "$(cat ${cfg.guestHostPublicKeyFile})" > ${stateDir}/known_hosts
          chmod 600 ${stateDir}/known_hosts
        '';
        ReadWritePaths = [stateDir];
        ProtectSystem = "strict";
        PrivateTmp = true;
      };
    };

    systemd.services.t3code-vm-provision.requires = ["t3code-vm-host-keys.service"];
    systemd.services.t3code-vm-provision.after = ["t3code-vm-host-keys.service"];

    systemd.services.t3code-vm-bootstrap = {
      path = [pkgs.openssh pkgs.nix];
      description = "Install the test tools in the T3 Code Ubuntu VM";
      wantedBy = ["multi-user.target"];
      requires = ["t3code-vm.service" "t3code-vm-host-keys.service"];
      after = ["t3code-vm.service" "t3code-vm-host-keys.service"];
      serviceConfig = {
        # Provisioning can wait for cloud-init/SSH for minutes; it must not
        # hold multi-user.target and nixos-rebuild switch open meanwhile.
        Type = "exec";
        User = cfg.pilot;
        Group = "users";
        LoadCredential = ["ssh_key:${stateDir}/ssh_key" "known_hosts:${stateDir}/known_hosts"];
        ExecStart = lib.escapeShellArgs [
          "${bootstrap}"
          "--key"
          "%d/ssh_key"
          "--known-hosts"
          "%d/known_hosts"
          "--package"
          (toString cfg.toolingPackage)
          "--home"
          "/home/${cfg.pilot}"
        ];
        UMask = "0077";
        ProtectSystem = "strict";
        ReadWritePaths = ["/home/${cfg.pilot}/.local/state/t3code-vm"];
        PrivateTmp = true;
        TimeoutStartSec = "30min";
        Restart = "on-failure";
        RestartSec = 30;
      };
    };
    systemd.tmpfiles.rules = ["d /home/${cfg.pilot}/.local/state/t3code-vm 0700 ${cfg.pilot} users -"];
  };
}
