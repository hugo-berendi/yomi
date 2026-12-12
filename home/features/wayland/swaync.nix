{
  config,
  desktopStyle,
  lib,
  pkgs,
  ...
}: let
  inherit (desktopStyle) vertical;
  gap = config.yomi.theming.gaps.outer;
  inset =
    if desktopStyle.floating
    then gap
    else 0;
  action = label: command: {
    inherit label;
    command = "${lib.getExe' config.services.swaync.package "swaync-client"} --close-panel; exec ${command}";
  };
  shell = config.yomi.shellTheme;
  radius = toString config.yomi.theming.rounding.radius;
in {
  # The AMD backlight index can change between boots. SwayNC needs the
  # actual sysfs name, not a glob, for logind's SetBrightness call.
  systemd.user.services.swaync.Service.ExecStart = lib.mkForce (toString (pkgs.writeShellScript "start-swaync" ''
    set -eu
    config="$XDG_RUNTIME_DIR/swaync.json"
    for panel in /sys/class/backlight/*; do
      if [[ -r "$panel/brightness" ]]; then
        device="''${panel##*/}"
        break
      fi
    done
    ${lib.getExe pkgs.jq} --arg device "''${device:-}" '
      if $device == "" then .widgets -= ["backlight"]
      else .["widget-config"].backlight.device = $device end
    ' ${config.xdg.configFile."swaync/config.json".source} > "$config"
    exec ${lib.getExe' config.services.swaync.package "swaync"} --config "$config"
  ''));

  services.swaync = {
    enable = true;

    settings = {
      positionX =
        if vertical
        then "left"
        else "right";
      control-center-positionY =
        if vertical
        then "bottom"
        else "top";
      positionY = "top";
      layer = "overlay";
      control-center-layer = "top";
      layer-shell = true;
      cssPriority = "user";
      control-center-width = 420;
      control-center-height = 720;
      control-center-margin-top =
        gap
        + (
          if vertical
          then 0
          else desktopStyle.height + inset
        );
      control-center-margin-right = config.yomi.theming.gaps.outer;
      control-center-margin-bottom = config.yomi.theming.gaps.outer;
      control-center-margin-left =
        gap
        + (
          if vertical
          then desktopStyle.railWidth + inset
          else 0
        );
      notification-window-width = 420;
      notification-icon-size = 48;
      notification-body-image-height = 120;
      notification-body-image-width = 220;
      notification-inline-replies = true;
      timeout = 6;
      timeout-low = 3;
      timeout-critical = 0;
      fit-to-screen = true;
      hide-on-clear = true;
      hide-on-action = true;
      widgets = [
        "buttons-grid"
        "volume"
        "backlight"
        "dnd"
        "title"
        "notifications"
      ];
      widget-config = {
        buttons-grid = {
          buttons-per-row = 2;
          actions = [
            (action "   Wi-Fi" (lib.getExe pkgs.nmgui))
            (action "   Bluetooth" (lib.getExe pkgs.overskride))
            (action "   Audio devices" (lib.getExe pkgs.pwvucontrol))
            (action "   Activity" "pypr toggle activity")
          ];
        };
        volume = {
          label = "";
          show-per-app = true;
        };
        backlight = {
          label = "";
          min = 5;
        };
        title = {
          text = "Notifications";
          clear-all-button = true;
          button-text = "Clear";
        };
        dnd.text = "Do not disturb";
      };
    };

    style = ''
      * {
        font-family: "${config.stylix.fonts.sansSerif.name}", "Symbols Nerd Font Mono";
        font-size: ${toString config.stylix.fonts.sizes.applications}pt;
        color: ${shell.palette.text};
      }

      .control-center {
        padding: 12px;
        border: ${toString config.yomi.theming.rounding.size}px solid ${shell.rgba "accent" 0.56};
        border-radius: ${radius}px;
        background: ${shell.rgba "background" shell.opacity.elevated};
      }

      .widget-buttons-grid button {
        padding: 10px;
        margin: 3px;
        background: ${shell.palette.surface};
        border-radius: ${radius}px;
      }
      .widget-buttons-grid button:hover { background: ${shell.palette.surfaceRaised}; }
      .widget-volume, .widget-backlight { margin: 6px 12px; }
      scale highlight { background: ${shell.palette.accent}; }

      .control-center-list {
        background: transparent;
      }

      .notification-row {
        outline: none;
      }

      .notification-row:focus,
      .notification-row:hover {
        background: transparent;
      }

      .notification {
        margin: 6px;
        padding: 0;
        border: 1px solid transparent;
        border-radius: ${radius}px;
        background: ${shell.rgba "surface" 0.96};
      }

      .notification-content {
        padding: 12px;
      }

      .summary {
        color: ${shell.palette.textStrong};
        font-weight: 700;
      }

      .body,
      .time {
        color: ${shell.palette.muted};
      }

      .critical {
        border-color: ${shell.palette.critical};
      }

      .close-button,
      .control-center-clear-all,
      .widget-dnd > switch {
        border-radius: ${radius}px;
        color: ${shell.palette.text};
        background: ${shell.rgba "surfaceRaised" 0.8};
      }

      .close-button:hover,
      .control-center-clear-all:hover {
        color: ${shell.palette.textStrong};
        background: ${shell.rgba "accent" 0.32};
      }

      .widget-title,
      .widget-dnd {
        margin: 6px;
        padding: 8px;
      }

      .widget-title > label {
        font-size: 1.15em;
        font-weight: 700;
      }

      .widget-dnd > switch:checked {
        background: ${shell.palette.accent};
      }

      .blank-window {
        background: transparent;
      }
    '';
  };
}
