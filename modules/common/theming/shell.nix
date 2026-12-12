{
  config,
  desktopStyle,
  lib,
  ...
}: let
  colors = config.lib.stylix.colors.withHashtag;
  theme = config.yomi.shellTheme;
  semanticToBase16 = {
    background = "base00";
    surface = "base01";
    surfaceRaised = "base02";
    overlay = "base03";
    muted = "base04";
    text = "base05";
    textStrong = "base06";
    bright = "base07";
    critical = "base08";
    warning = "base09";
    attention = "base0A";
    success = "base0B";
    info = "base0C";
    accent =
      if desktopStyle == null
      then "base0D"
      else desktopStyle.accent;
    secondary = "base0E";
    special = "base0F";
  };
in {
  options.yomi.shellTheme = {
    palette = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      description = "Semantic shell colors derived from the active Stylix scheme";
    };

    opacity = {
      panel = lib.mkOption {
        type = lib.types.float;
        description = "Opacity used by shell panels";
      };

      elevated = lib.mkOption {
        type = lib.types.float;
        description = "Opacity used by elevated shell surfaces";
      };

      muted = lib.mkOption {
        type = lib.types.float;
        description = "Opacity used by subdued shell elements";
      };
    };

    css = lib.mkOption {
      type = lib.types.functionTo lib.types.str;
      description = "Returns a shell palette color suitable for CSS";
    };

    rgba = lib.mkOption {
      type = lib.types.functionTo (lib.types.functionTo lib.types.str);
      description = "Returns a shell palette color with the requested CSS alpha value";
    };
  };

  config.yomi.shellTheme = {
    palette = lib.mapAttrs (_: key: colors.${key}) semanticToBase16;

    opacity = {
      panel = config.stylix.opacity.desktop;
      elevated = config.stylix.opacity.popups;
      muted = 0.64;
    };

    css = name: theme.palette.${name};
    rgba = name: alpha: "rgba(${config.yomi.theming.colors.rgb semanticToBase16.${name}}, ${toString alpha})";
  };
}
