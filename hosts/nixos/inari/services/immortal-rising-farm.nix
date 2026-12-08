{
  config,
  inputs,
  ...
}: {
  # Immortal Rising farms online in an Android emulator and logs back in two
  # hours after the pilot played on another device; see the
  # immortal-rising-farm repository.
  imports = [inputs.immortal-rising-farm.nixosModules.default];

  services.immortal-rising-farm = {
    enable = true;
    # The pilot, so T3 Code's device panel (which runs as the pilot) can show
    # and drive the emulator.
    user = config.yomi.pilot.name;
    # The device grows to about 8 GiB of disk images. /raid5pool is not wiped
    # on boot and has room, unlike zroot (88 % full); the T3 Code test VM keeps
    # its disk there too. The Google and game logins live in it; losing it
    # means signing in again, not losing game progress, so no backup.
    stateDir = "/raid5pool/immortal-rising-farm";
    # The pilot's runtime directory (uid 1001, lingering), where the device
    # panel looks for the emulator's gRPC endpoint.
    discoveryDir = "/run/user/1001";
  };
}
