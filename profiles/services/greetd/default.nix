{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.yomi.machine.graphical;
  colors = config.lib.stylix.colors.withHashtag;
  rgb = config.yomi.theming.colors.rgb;
  greeterConfig = pkgs.writeText "nwg-hello.json" (builtins.toJSON {
    session_dirs = [
      "${config.services.displayManager.sessionData.desktops}/share/wayland-sessions"
      "${config.services.displayManager.sessionData.desktops}/share/xsessions"
    ];
    custom_sessions = [];
    monitor_nums = [];
    form_on_monitors = [];
    delay_secs = 1;
    cmd-sleep = "systemctl suspend";
    cmd-reboot = "systemctl reboot";
    cmd-poweroff = "systemctl poweroff";
    gtk-theme = "Adwaita";
    gtk-icon-theme = "Papirus-Dark";
    gtk-cursor-theme = config.stylix.cursor.name;
    prefer-dark-theme = true;
    template-name = "";
    time-format = "%H:%M";
    date-format = "%A, %d. %B";
    layer = "overlay";
    keyboard-mode = "on_demand";
    lang = "de_DE.UTF-8";
    avatar-show = true;
    avatar-size = 104;
    avatar-border-width = 2;
    avatar-border-color = colors.base0D;
    avatar-corner-radius = 52;
    avatar-circle = true;
    env-vars = ["XCURSOR_SIZE=${toString config.stylix.cursor.size}"];
  });
  greeterStyle = pkgs.replaceVars ./nwg-hello.css {
    font = config.stylix.fonts.sansSerif.name;
    image = config.stylix.image;
    inherit (colors) base00 base04 base05 base06 base0D;
    base00Rgb = rgb "base00";
    base01Rgb = rgb "base01";
    base02Rgb = rgb "base02";
    base0DRgb = rgb "base0D";
  };
  greeterCommand = lib.escapeShellArgs [
    (lib.getExe pkgs.nwg-hello)
    "--config"
    greeterConfig
    "--stylesheet"
    greeterStyle
  ];
  # The greeter user has no home profile, so without these Hyprland falls back
  # to its built-in cursor. The theme ships only in hyprcursor format.
  cursorTheme = "rose-pine-hyprcursor";
  cursorSize = toString config.stylix.cursor.size;
  greeterHyprlandConfig = pkgs.replaceVars ./nwg-hello-hyprland.conf {
    inherit cursorTheme cursorSize greeterCommand;
  };
  # greetd connects every session's stdio to its VT, so Hyprland's log lands
  # on tty1 and shows through whenever the VT drops back to text mode.
  greeterSession = lib.escapeShellArgs [
    (lib.getExe' config.systemd.package "systemd-cat")
    "--identifier=greeter-hyprland"
    (lib.getExe' pkgs.hyprland "start-hyprland")
    "--"
    "--config"
    greeterHyprlandConfig
  ];
in {
  config = lib.mkIf cfg {
    services.greetd = {
      enable = true;
      useTextGreeter = false;
      settings.default_session = {
        command = lib.mkIf (!config.services.displayManager.regreet.enable) greeterSession;
        user = "greeter";
      };
    };

    # Upstream orders greetd after plymouth-quit-wait, so the splash is gone
    # and the text console is bare for the second or two Hyprland needs to
    # draw. Hand over the way GDM does instead: greetd quits plymouth itself
    # with --retain-splash, which leaves the last frame on screen, and wipes
    # tty1 so nothing written there earlier is left to show through.
    services.greetd.greeterManagesPlymouth = config.boot.plymouth.enable;
    systemd.services = lib.mkIf config.boot.plymouth.enable {
      greetd = {
        after = ["plymouth-start.service"];
        conflicts = ["plymouth-quit.service"];
        onFailure = ["plymouth-quit.service"];
        serviceConfig.ExecStartPre = [
          "-${lib.getExe' config.boot.plymouth.package "plymouth"} quit --retain-splash"
          "-${pkgs.writeShellScript "greetd-clear-tty" "printf '\\033[H\\033[2J\\033[3J' > /dev/tty1"}"
        ];
      };
      # Otherwise multi-user.target pulls plymouth-quit back in on every
      # switch, and its conflict with greetd stops the running session.
      plymouth-quit.wantedBy = lib.mkForce [];
    };

    services.accounts-daemon.enable = true;
    environment.systemPackages =
      [config.stylix.cursor.package]
      ++ lib.optional (!config.services.displayManager.regreet.enable) pkgs.nwg-hello;
  };
}
