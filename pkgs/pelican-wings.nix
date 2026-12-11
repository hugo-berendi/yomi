{pkgs}: let
  arch =
    if pkgs.stdenv.hostPlatform.isx86_64
    then "amd64"
    else if pkgs.stdenv.isAarch64
    then "arm64"
    else throw "Unsupported architecture for Pelican Wings: ${pkgs.stdenv.hostPlatform.system}";

  pelican-wings = pkgs.stdenv.mkDerivation rec {
    pname = "pelican-wings";
    version = "1.0.0-rc.4";

    src = pkgs.fetchurl {
      # The project moved from pelican-dev/wings to pelican/wings.
      # nix-update normalizes versions without the release tag's v prefix.
      url = "https://github.com/pelican/wings/releases/download/v${version}/wings_linux_${arch}";
      hash = "sha256-8cbNgw7LSdjF8wJh+4SV9aGETVTxPPyfAvS83BATzMw=";
    };

    dontUnpack = true;

    installPhase = ''
      runHook preInstall
      mkdir -p $out/bin
      cp $src $out/bin/wings
      chmod +x $out/bin/wings
      runHook postInstall
    '';
  };
in
  pelican-wings
