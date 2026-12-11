# Claude Code at the upstream release pinned in pkgs/claude-code.nix.
{
  inputs,
  pkgs,
}:
pkgs.callPackage ../../../../pkgs/claude-code.nix {
  inherit (inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}) claude-code;
}
