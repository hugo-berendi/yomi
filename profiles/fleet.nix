# What every home-fleet host (amaterasu, inari, iso and the WSL hosts) shares
# on top of ./base.nix: theming, the pilot's user and the 1Password CLI.
# Only enrolled machines activate fleet credentials and monitoring;
# a VPS takes ./base.nix alone.
{
  inputs,
  lib,
  config,
  ...
}: {
  # {{{ Imports
  imports = [
    # ../common/themes sets stylix options.
    inputs.stylix.nixosModules.stylix
    ../common

    ../home/features/cli/1password/system.nix
    ./users/pilot.nix
    ./services/beszel-agent.nix
  ];
  # }}}

  options.yomi.fleetSecrets.enable = lib.mkEnableOption ''
    fleet passwords, Beszel and the pilot's managed CLI credentials.
    Enable only after provisioning the host and user SOPS identities.
    On fresh WSL, set a local password from a Windows root session
    (`wsl -u root -- passwd hugob`) until enrollment
  '';

  config.stylix.targets.console.enable = lib.mkIf config.yomi.machine.interactible true;
}
