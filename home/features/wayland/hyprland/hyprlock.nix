{
  config,
  desktopStyle,
  lib,
  osConfig,
  ...
}: let
  shell = config.yomi.shellTheme;
  hyprColor = config.yomi.theming.colors.hexToRgb;
  fingerprintEnabled = osConfig.services.fprintd.enable;
  inherit (desktopStyle) theme;
  centered = builtins.elem theme ["rosepine-moon" "rosepine-dawn"];
  alignment =
    if centered
    then "center"
    else if theme == "cloudcore"
    then "right"
    else "left";
  horizontalOffset =
    if centered
    then 0
    else if alignment == "right"
    then -96
    else 96;
  at = y: "${toString horizontalOffset}, ${toString y}";
  foreground =
    if theme == "rosepine-dawn"
    then shell.palette.surface
    else shell.palette.text;
  textLabel = text: color: size: y: {
    inherit text;
    color = hyprColor color;
    font_family = config.stylix.fonts.sansSerif.name;
    font_size = size;
    zindex = 1;
    position = at y;
    halign = alignment;
    valign = "center";
  };
in {
  programs.hyprlock = {
    enable = true;
    importantPrefixes = [];
    settings = {
      general = {
        disable_loading_bar = true;
        grace = 1;
        hide_cursor = true;
      };
      background = {
        path = toString config.stylix.image;
        blur_passes = config.yomi.theming.blur.passes;
        blur_size = config.yomi.theming.blur.size;
        noise = 0.006;
        contrast = 1.05;
        brightness = 0.54;
        vibrancy = 0.24;
        vibrancy_darkness = 0.12;
      };
      input-field = {
        size = "340, 58";
        outline_thickness = 2;
        dots_size = 0.18;
        dots_spacing = 0.32;
        dots_center = true;
        dots_rounding = -1;
        dots_text_format = "●";
        outer_color = shell.rgba "accent" 0.72;
        inner_color = shell.rgba "surfaceRaised" 0.88;
        font_color = hyprColor shell.palette.textStrong;
        font_family = config.stylix.fonts.sansSerif.name;
        fade_on_empty = fingerprintEnabled;
        fade_timeout =
          if fingerprintEnabled
          then 0
          else 1000;
        placeholder_text = "󰌾  Passwort";
        rounding = config.yomi.theming.rounding.radius;
        check_color = hyprColor shell.palette.success;
        fail_color = hyprColor shell.palette.critical;
        capslock_color = hyprColor shell.palette.attention;
        fail_text = "$FAIL · Versuch $ATTEMPTS";
        fail_timeout = 2000;
        shadow_passes = 3;
        shadow_size = 8;
        shadow_color = shell.rgba "background" 0.5;
        zindex = 1;
        position = at (-132);
        halign = alignment;
        valign = "center";
      };
      label =
        lib.optional fingerprintEnabled (textLabel "Finger auf den Einschaltknopf legen" foreground 14 (-194))
        ++ [
          ((textLabel "$TIME" foreground 82 150)
            // {
              font_family = config.stylix.fonts.${desktopStyle.clockFont}.name;
            })
          (textLabel "cmd[update:60000] date +'%A · %d. %B'" foreground 16 76)
          (textLabel "$USER" foreground 24 (-30))
          (textLabel
            (
              if fingerprintEnabled
              then "Alternativ: Passwort tippen und Enter drücken"
              else "Passwort eingeben, um fortzufahren"
            )
            foreground
            12
            (-76))
        ];
    };
    extraConfig = "";
  };
}
