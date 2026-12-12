# Amaterasu: rosepine-moon, rosepine-dawn, cloudcore or catppuccin-mocha.
let
  theme = "rosepine-moon";
  barPosition =
    if theme == "catppuccin-mocha"
    then "left"
    else "top";
  profiles = {
    rosepine-moon = {
      accent = "base0D";
      height = 40;
      floating = true;
    };
    rosepine-dawn = {
      accent = "base08";
      height = 44;
      floating = true;
    };
    cloudcore = {
      accent = "base0B";
      height = 34;
      floating = false;
    };
    catppuccin-mocha = {
      accent = "base0C";
      height = 36;
      floating = false;
    };
  };
in
  assert builtins.elem barPosition ["top" "left"];
    profiles.${theme}
    // {
      inherit theme barPosition;
      railWidth = 48;
      clockFont =
        if theme == "rosepine-dawn"
        then "serif"
        else if theme == "catppuccin-mocha"
        then "monospace"
        else "sansSerif";
      vertical = barPosition == "left";
    }
