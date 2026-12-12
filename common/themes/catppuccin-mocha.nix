{
  transparency,
  base16,
  ...
}: {
  stylix = {
    image = ./wallpapers/breaking_phos.jpg;
    base16Scheme = base16 "catppuccin-mocha";
    opacity = (transparency 0.97) // {applications = 1.0;};
    polarity = "dark";
  };
  yomi = {
    gaps = {
      outer = 8;
      inner = 5;
    };
    rounding = {
      radius = 8;
      size = 2;
    };
    blur = {
      passes = 2;
      size = 7;
    };
  };
}
