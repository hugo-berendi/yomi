# This setups a SSH server.
{
  outputs,
  config,
  lib,
  ...
}: let
  # The live recovery ISO generates a fresh host key on each boot.
  # Only the names: attrNames does not evaluate any sibling configuration.
  hostnames = builtins.attrNames (removeAttrs outputs.nixosConfigurations ["iso"]);
  inventory = import ../inventory.nix;

  # Name of the current hostname
  hostname = config.networking.hostName;
  stateRoot =
    if config.yomi.persistence.enable
    then "/persist/state"
    else "";

  # Function from hostname to relative path to public ssh key
  pubKey = host: ../../hosts/nixos/${host}/keys/ssh_host_ed25519_key.pub;

  # Names a host answers to besides its hostname, so every machine pins the
  # same set. Without this, git traffic to ssh.git.<domain> -- which is a CNAME
  # to inari and served by inari's own sshd -- is unpinned even though inari
  # itself is pinned. Read from the inventory; each host's own
  # yomi.ssh.extraHostNames is checked against it below.
  aliasesOf = host: inventory.${host}.sshAliases or [];
in {
  options.yomi.ssh.extraHostNames = lib.mkOption {
    type = lib.types.listOf lib.types.str;
    default = [];
    example = ["ssh.git.example.com"];
    description = ''
      Additional hostnames that resolve to this machine and are served by its
      sshd. Other hosts pin the names listed for this host in
      profiles/inventory.nix; this must match that entry.
    '';
  };

  config = {
    services.openssh = {
      enable = true;

      settings = {
        PermitRootLogin = lib.mkForce "no"; # Forbid root login through SSH.
        # Keys only. This said "Use keys only" next to a value of `true` for as
        # long as it has existed.
        #
        # Turning off PasswordAuthentication on its own does not achieve that:
        # sshd still offers keyboard-interactive, UsePAM backs it with pam_unix,
        # and a password prompt comes straight back. Both have to go.
        PasswordAuthentication = lib.mkDefault false;
        KbdInteractiveAuthentication = lib.mkDefault false;
      };

      # Automatically remove stale sockets
      extraConfig = ''
        StreamLocalBindUnlink yes
      '';

      # Generate ssh key
      hostKeys = let
        mkKey = type: path: extra:
          {inherit type path;} // extra;
      in [
        (mkKey "ed25519" "${stateRoot}/etc/ssh/ssh_host_ed25519_key" {})
        (mkKey "rsa" "${stateRoot}/etc/ssh/ssh_host_rsa_key" {bits = 4096;})
      ];
    };

    # A host with no committed public key is dropped from knownHosts below rather
    # than breaking the build, so the pin can go missing without anything saying
    # so. Both desktops spent two years pinned to a copy of the pilot's *user*
    # key, which no sshd will ever present, and the resulting mismatch is only
    # visible at connect time.
    warnings = let
      unpinned = lib.filter (name: !builtins.pathExists (pubKey name)) hostnames;
    in
      lib.optional (unpinned != []) ''
        No ssh host key is pinned for: ${lib.concatStringsSep ", " unpinned}.
        Connections to these hosts fall back to trust-on-first-use.
        Capture the real key once the host is reachable: `just import-host-key <host>`.
      '';

    # Every other host pins the inventory's aliases, so one declared only here
    # would fall back to trust-on-first-use everywhere else.
    assertions = [
      {
        assertion = lib.naturalSort config.yomi.ssh.extraHostNames == lib.naturalSort (aliasesOf hostname);
        message = ''
          yomi.ssh.extraHostNames on ${hostname} (${toString config.yomi.ssh.extraHostNames})
          differs from its sshAliases in profiles/inventory.nix
          (${toString (aliasesOf hostname)}). Other hosts pin the inventory; update it alongside.
        '';
      }
    ];

    # Add each host in this repo to the knownHosts list
    programs.ssh = {
      knownHosts = lib.pipe hostnames [
        # string[] -> attrsetof { ... }
        (
          lib.flip lib.genAttrs
          # string -> { ... }
          (
            name: {
              publicKeyFile = pubKey name;
              extraHostNames = lib.optional (name == hostname) "localhost" ++ aliasesOf name;
            }
          )
        )

        # attrsetof { ... } -> attrsetof { ... }
        (
          lib.attrsets.filterAttrs
          # string -> { ... } -> bool
          (_: {publicKeyFile, ...}: builtins.pathExists publicKeyFile)
        )
      ];
    };

    # By default, this will ban failed ssh attempts
    services.fail2ban.enable = true;

    # Correct ownership as well as mode on restored keys. The Ed25519 key
    # also decrypts system secrets. Home Manager uses its own age identity.
    systemd.tmpfiles.rules =
      (map (path: "d ${path} 0755 root root -") (lib.unique (map (key: dirOf key.path) config.services.openssh.hostKeys)))
      ++ (lib.lists.forEach config.services.openssh.hostKeys (key: "z ${key.path} 0600 root root -"));
  };
}
