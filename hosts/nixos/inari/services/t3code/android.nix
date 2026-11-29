# An Android emulator for T3 Code's device hub: agents boot it, install an
# APK and take real screenshots (device_open / device_screenshot).
#
# T3 Code finds the SDK through ANDROID_HOME and lists AVDs with
# `emulator -list-avds`. The SDK is read-only in the store; the AVD lives in
# ~/.android, which the root rollback clears on every boot, so a oneshot
# recreates it before T3 Code starts.
{
  config,
  inputs,
  pkgs,
  ...
}: let
  pilot = config.users.users.${config.yomi.pilot.name};
  # androidenv refuses to build without the SDK licence accepted, and our
  # pkgs instance carries no android_sdk config.
  androidPkgs = import inputs.nixpkgs {
    inherit (pkgs.stdenv.hostPlatform) system;
    config = {
      allowUnfree = true;
      android_sdk.accept_license = true;
    };
  };
  android = androidPkgs.androidenv.composeAndroidPackages {
    platformVersions = ["36"];
    includeEmulator = true;
    includeSystemImages = true;
    systemImageTypes = ["google_apis"];
    abiVersions = ["x86_64"];
  };
  sdk = "${android.androidsdk}/libexec/android-sdk";
  env = {
    ANDROID_HOME = sdk;
    ANDROID_SDK_ROOT = sdk;
    # avdmanager follows XDG_CONFIG_HOME when set, the emulator does not;
    # one fixed place keeps them agreeing.
    ANDROID_USER_HOME = "${pilot.home}/.android";
  };
in {
  services.t3code = {
    environment = env;
    # The Device panel streams the emulator as H.264, which needs libx264.
    extraPackages = [android.androidsdk pkgs.ffmpeg-headless];
  };

  systemd.services.t3code-android-avd = {
    description = "Android virtual device for T3 Code";
    wantedBy = ["t3code.service"];
    before = ["t3code.service"];
    environment = env // {HOME = pilot.home;};
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      User = pilot.name;
    };
    script = ''
      if [ ! -e "$HOME/.android/avd/pixel-36.ini" ]; then
        echo no | ${android.androidsdk}/bin/avdmanager create avd \
          --name pixel-36 --device pixel_7 \
          --package "system-images;android-36;google_apis;x86_64"
      fi
    '';
  };
}
