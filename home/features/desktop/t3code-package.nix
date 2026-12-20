# T3 Code from t3code-nix, the same patched release that inari serves.
{
  inputs,
  pkgs,
  providerPackages,
}:
inputs.t3code-nix.packages.${pkgs.stdenv.hostPlatform.system}.default.override {
  inherit providerPackages;
}
