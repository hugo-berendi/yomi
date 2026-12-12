{
  transparency,
  base16,
  pkgs,
  ...
}: {
  stylix = {
    image = ./wallpapers/rosepine_creepy_moon.jpg;
    base16Scheme = base16 "rose-pine-moon";
    opacity = (transparency 0.95) // {applications = 1.0;};
    polarity = "dark";
    cursor = {
      package = pkgs.rose-pine-cursor;
      name = "BreezeX-RosePine-Linux";
      size = 24;
    };
  };
  yomi = {
    gaps = {
      outer = 12;
      inner = 5;
    };
    rounding = {
      radius = 14;
      size = 2;
    };
    blur = {
      passes = 2;
      size = 7;
    };
  };
}
