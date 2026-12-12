{
  pkgs,
  specialArgs,
  ...
}: let
  desktop = (specialArgs.hostname or "") == "amaterasu";
  maple = {
    name = "Maple Mono NF";
    package = pkgs.maple-mono.NF;
  };
in {
  stylix.fonts = {
    monospace = maple;
    sansSerif =
      if desktop
      then {
        name = "Inter";
        package = pkgs.inter;
      }
      else maple;
    serif =
      if desktop
      then {
        name = "Noto Serif";
        package = pkgs.noto-fonts;
      }
      else maple;

    sizes = {
      terminal = 12;
      desktop =
        if desktop
        then 10
        else 14;
      applications =
        if desktop
        then 11
        else 14;
    };
  };

  stylix.targets = {
    fontconfig.enable = true;
    font-packages.enable = true;
  };
}
