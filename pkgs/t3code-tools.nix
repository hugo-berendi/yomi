{
  pkgs,
  inputs,
}: let
  agents = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system};
  # Wrapped so T3 Code's sessions spend the subscriptions through CLIProxyAPI
  # like the terminal does.
  proxy = (import ../home/features/cli/ai/subscription-proxy.nix).wrap pkgs;
  codex = proxy.codex (import ../home/features/cli/ai/codex-package.nix {inherit inputs pkgs;});
  claudeCode = proxy.claude (import ../home/features/cli/ai/claude-code-package.nix {inherit inputs pkgs;});
  providers = [codex claudeCode agents.opencode2 agents.copilot-cli];
  t3 = inputs.t3code-nix.packages.${pkgs.stdenv.hostPlatform.system}.default.override {
    providerPackages = providers;
  };
in
  pkgs.buildEnv {
    name = "t3code-tools";
    paths = [t3 pkgs.nodejs] ++ providers;
    meta.mainProgram = "t3";
    passthru = {inherit providers;};
  }
