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
  # The test transport on its own is all the test VM receives; the whole
  # bundle with T3 and the agents was 3.8 GB per update there.
  testTools = pkgs.runCommand "t3code-test-tools" {} ''
    mkdir -p "$out/bin" "$out/lib"
    cp -r ${../scripts/ops/t3code_workspace} "$out/lib/t3code_workspace"
    cp ${../scripts/ops/t3code-test-workspace.py} "$out/lib/t3code-test-workspace.py"
    cp ${../scripts/ops/t3code-test.py} "$out/lib/t3code-test.py"
    for tool in t3code-test-workspace t3code-test; do
      printf '#!${pkgs.runtimeShell}\nexport PATH=%s/bin:${pkgs.lib.makeBinPath [pkgs.git pkgs.openssh pkgs.coreutils]}:$PATH\nexec ${pkgs.python3}/bin/python3 %s/lib/%s.py "$@"\n' "$out" "$out" "$tool" > "$out/bin/$tool"
      chmod +x "$out/bin/$tool"
    done
  '';
in
  pkgs.buildEnv {
    name = "t3code-tools";
    paths = [t3 testTools pkgs.nodejs] ++ providers;
    meta.mainProgram = "t3";
    passthru = {inherit providers testTools;};
  }
