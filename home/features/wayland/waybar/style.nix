{
  config,
  desktopStyle,
  ...
}: let
  shell = config.yomi.shellTheme;
  inherit (desktopStyle) vertical theme;
  radius = toString config.yomi.theming.rounding.radius;
  clockFont = config.stylix.fonts.${desktopStyle.clockFont};
  edge =
    if vertical
    then "left"
    else "bottom";
in {
  programs.waybar.style = ''
    * {
      min-height: 0;
      border: none;
      border-radius: 0;
      font-family: "${config.stylix.fonts.sansSerif.name}", "Symbols Nerd Font Mono";
      font-size: ${toString config.stylix.fonts.sizes.desktop}pt;
    }
    window#waybar {
      color: ${shell.palette.text};
      background: ${shell.rgba "background" shell.opacity.panel};
      border-radius: ${
      if desktopStyle.floating
      then radius
      else "0"
    }px;
    }
    #custom-launcher, #window, #clock, #mpris, #tray, #network, #bluetooth,
    #pulseaudio, #power-profiles-daemon, #battery, #custom-notifications, #custom-power {
      padding: ${
      if vertical
      then "9px 0"
      else "0 9px"
    };
    }
    #custom-launcher, #custom-power { color: ${shell.palette.accent}; }
    #workspaces button {
      min-width: 28px;
      padding: ${
      if vertical
      then "8px 0"
      else "0 2px"
    };
      border-${edge}: 2px solid transparent;
      color: ${shell.palette.text};
      background: transparent;
      box-shadow: none;
      text-shadow: none;
    }
    #workspaces button.active {
      font-weight: bold;
      ${
      if theme == "cloudcore"
      then ''
        background: ${shell.palette.accent};
        color: ${shell.palette.background};
      ''
      else ''
        border-${edge}-color: ${shell.palette.accent};
        color: ${
          if theme == "rosepine-dawn"
          then shell.palette.text
          else shell.palette.accent
        };
        background: ${
          if theme == "catppuccin-mocha"
          then shell.palette.surface
          else "transparent"
        };
      ''
    }
    }
    #clock { font-family: "${clockFont.name}"; font-weight: 600; }
    #mpris { color: ${shell.palette.info}; }
    #battery.warning { color: ${shell.palette.attention}; }
    #workspaces button.urgent, #battery.critical { color: ${shell.palette.critical}; }
    #custom-launcher:hover, #workspaces button:hover, #clock:hover, #mpris:hover,
    #network:hover, #bluetooth:hover, #pulseaudio:hover, #power-profiles-daemon:hover,
    #custom-notifications:hover, #custom-power:hover {
      color: ${shell.palette.text};
      background: ${shell.palette.surfaceRaised};
    }
    tooltip {
      color: ${shell.palette.text};
      background: ${shell.rgba "background" shell.opacity.elevated};
      border: 1px solid ${shell.palette.surfaceRaised};
      border-radius: ${radius}px;
    }
    tooltip label { padding: 8px; }
  '';
}
