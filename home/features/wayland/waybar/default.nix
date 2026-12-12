{
  config,
  desktopStyle,
  lib,
  pkgs,
  ...
}: let
  vicinae = lib.getExe config.programs.vicinae.package;
  inherit (desktopStyle) vertical;
  inset =
    if desktopStyle.floating
    then config.yomi.theming.gaps.outer
    else 0;
  horizontal = lib.optionalString (!vertical);
in {
  imports = [./style.nix];

  home.packages = [pkgs.nerd-fonts.symbols-only];
  yomi.persistence.at.state.apps.diabetes.directories = ["${config.xdg.configHome}/yomi-diabetes"];

  programs.waybar = {
    enable = true;
    package = pkgs.waybar;
    systemd = {
      enable = true;
      targets = ["graphical-session.target"];
    };

    settings.mainBar =
      {
        position = desktopStyle.barPosition;
        layer = "top";
        margin-top = inset;
        margin-left = inset;
        margin-right =
          if vertical
          then 0
          else inset;
        margin-bottom =
          if vertical
          then inset
          else 0;
        spacing = 0;
        fixed-center = !vertical;

        modules-left = ["custom/launcher" "hyprland/workspaces"] ++ lib.optional (!vertical) "hyprland/window";
        modules-center = lib.optional (!vertical) "clock";
        modules-right =
          [
            "mpris"
            "tray"
            "network"
            "bluetooth"
            "pulseaudio"
            "power-profiles-daemon"
            "battery"
            "custom/notifications"
          ]
          ++ lib.optional vertical "clock" ++ ["custom/power"];

        "custom/launcher" = {
          format = "" + horizontal "   Search";
          tooltip-format = "Super + Space";
          on-click = "${vicinae} toggle";
        };

        "hyprland/workspaces" = {
          format = "{icon}";
          format-icons = builtins.listToAttrs (builtins.genList (i: lib.nameValuePair (toString (i + 1)) (toString (lib.mod (i + 1) 10))) 10);
          all-outputs = false;
          disable-scroll = true;
          sort-by-number = true;
        };

        "hyprland/window" = {
          format = "{title}";
          icon = true;
          icon-size = 16;
          max-length = 22;
          separate-outputs = true;
          rewrite = {
            "(.*) — Mozilla Firefox" = "$1";
            "(.*) - Visual Studio Code" = "$1";
          };
        };

        clock = {
          format =
            if vertical
            then "{:%H\n%M}"
            else "{:%a  %d %b   %H:%M}";
          format-alt =
            if vertical
            then "{:%d}"
            else "{:%H:%M}";
          tooltip-format = "<big>{:%B %Y}</big>\n<tt>{calendar}</tt>";
          calendar = {
            mode = "month";
            weeks-pos = "right";
            on-scroll = 1;
            format = {
              months = "<b>{}</b>";
              days = "{}";
              weeks = "<span color='#${config.lib.stylix.colors.base0D}'>W{}</span>";
              weekdays = "<b>{}</b>";
              today = "<b><u>{}</u></b>";
            };
          };
        };

        mpris = {
          format = "{player_icon}";
          format-paused = "{status_icon}";
          player-icons.default = "󰎈";
          status-icons.paused = "";
          tooltip-format = "{player}: {artist} — {title}";
          on-click = "${lib.getExe pkgs.playerctl} play-pause";
          on-click-right = "${lib.getExe pkgs.playerctl} next";
        };

        tray = {
          icon-size = 16;
          spacing = 8;
        };

        network = {
          interval = 3;
          format-wifi = "";
          format-ethernet = "󰈀";
          format-linked = "󰈀";
          format-disconnected = "󰤮";
          tooltip-format-wifi = "{essid}\n{ipaddr}\n{bandwidthDownBytes} ↓  {bandwidthUpBytes} ↑";
          tooltip-format-ethernet = "{ifname}\n{ipaddr}";
          on-click = lib.getExe pkgs.nmgui;
          on-click-right = "${lib.getExe' pkgs.networkmanagerapplet "nm-connection-editor"}";
        };

        bluetooth = {
          format = "";
          format-disabled = "󰂲";
          format-connected = "󰂱";
          tooltip-format = "{controller_alias}";
          tooltip-format-connected = "{device_enumerate}";
          tooltip-format-enumerate-connected = "{device_alias}";
          on-click = lib.getExe pkgs.overskride;
          on-click-right = "pypr toggle bluetooth";
        };

        pulseaudio = {
          format = "{icon}" + horizontal "  {volume}%";
          format-bluetooth = "" + horizontal "  {volume}%";
          format-muted = "󰖁";
          format-icons.default = [
            ""
            ""
            ""
          ];
          on-click = lib.getExe pkgs.pwvucontrol;
          on-click-middle = "pypr toggle audio";
          on-click-right = "${lib.getExe' pkgs.pulseaudio "pactl"} set-sink-mute @DEFAULT_SINK@ toggle";
        };

        power-profiles-daemon = {
          format = "{icon}";
          format-icons = {
            default = "";
            performance = "";
            balanced = "";
            power-saver = "";
          };
          tooltip-format = "Power profile: {profile}";
        };

        battery = {
          interval = 10;
          states = {
            warning = 30;
            critical = 15;
          };
          format = "{icon}" + horizontal "  {capacity}%";
          format-charging = "󰂄" + horizontal "  {capacity}%";
          format-plugged = "" + horizontal "  {capacity}%";
          format-icons = [
            "󰁺"
            "󰁻"
            "󰁼"
            "󰁽"
            "󰁾"
            "󰁿"
            "󰂀"
            "󰂁"
            "󰂂"
            "󰁹"
          ];
          tooltip-format = "{capacity}% · {timeTo}";
        };

        "custom/notifications" = {
          exec = "${lib.getExe' config.services.swaync.package "swaync-client"} -swb";
          return-type = "json";
          format = "{icon}";
          format-icons = {
            notification = "󱅫";
            none = "󰂚";
            dnd-notification = "󰂛";
            dnd-none = "󰂛";
            inhibited-notification = "󰂛";
            inhibited-none = "󰂛";
            dnd-inhibited-notification = "󰂛";
            dnd-inhibited-none = "󰂛";
          };
          tooltip-format = "Quick settings · Super + N";
          on-click = "${lib.getExe' config.services.swaync.package "swaync-client"} -t -sw";
          on-click-right = "${lib.getExe' config.services.swaync.package "swaync-client"} -d -sw";
        };

        "custom/power" = {
          format = "󰐥";
          tooltip-format = "Session · Super + Esc";
          on-click = config.yomi.sessionMenu;
        };
      }
      // (
        if vertical
        then {width = desktopStyle.railWidth;}
        else {inherit (desktopStyle) height;}
      );
  };
}
