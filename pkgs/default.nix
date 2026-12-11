# Custom packages, that can be defined similarly to ones from nixpkgs
# You can build them using 'nix build .#example' or (legacy) 'nix-build -A example'
{
  pkgs ? (import ../nixpkgs.nix) {},
  upkgs ? pkgs,
  disko ? pkgs.disko,
  # llm-agents.packages.<system>; the overlay goes without, so no claude-code there.
  llm-agents ? null,
  ...
}:
{
  yomi-recover = pkgs.callPackage ./yomi-recover {inherit disko;};
  diabetes-app = pkgs.callPackage ../hosts/nixos/inari/services/diabetes/package.nix {};
  vimclip = pkgs.callPackage ./vimclip.nix {};
  pelican-wings = pkgs.callPackage ./pelican-wings.nix {};
  chatgpt = pkgs.callPackage ./chatgpt.nix {};
  helium = pkgs.callPackage ./helium.nix {};
  suwayomi-server = pkgs.callPackage ./suwayomi-server.nix {};
  sockseek = pkgs.callPackage ./sockseek.nix {};
  audiomuse-navidrome-plugin = pkgs.pkgsCross.wasi32.callPackage ./audiomuse-navidrome-plugin.nix {};
  cliproxyapi-copilot-plugin = upkgs.callPackage ./cliproxyapi-copilot-plugin.nix {};
  codex = pkgs.callPackage ./codex.nix {};
}
// (
  # Plain `if`: the overlay must know its attribute names without pkgs.
  if llm-agents == null
  then {}
  else {
    claude-code = pkgs.callPackage ./claude-code.nix {inherit (llm-agents) claude-code;};
  }
)
