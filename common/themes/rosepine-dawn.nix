{
  transparency,
  base16,
  pkgs,
  ...
}: {
  stylix = {
    image = ./wallpapers/rosepine_light_field.png;
    base16Scheme = base16 "rose-pine-dawn";
    opacity = (transparency 0.98) // {applications = 1.0;};
    polarity = "light";
    cursor = {
      package = pkgs.rose-pine-cursor;
      name = "BreezeX-RosePineDawn-Linux";
      size = 24;
    };
  };
  yomi = {
    gaps = {
      outer = 16;
      inner = 5;
    };
    rounding = {
      radius = 18;
      size = 2;
    };
    blur = {
      passes = 2;
      size = 10;
    };
  };
}
