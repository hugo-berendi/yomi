# Claude Code from llm-agents, which the daily update-flake-inputs run moves.
{
  inputs,
  pkgs,
}:
inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.claude-code
