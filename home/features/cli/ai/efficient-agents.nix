{
  config,
  lib,
  pkgs,
  osConfig ? null,
  ...
}: let
  enabled = osConfig != null && osConfig.networking.hostName == "inari";
  models = config.yomi.ai.models;
  worker = "Stay within the assignment. Do not delegate. Return compact evidence, changed paths and unresolved issues.";
  python = pkgs.python3.withPackages (p: [p.tomlkit]);
  toml = pkgs.formats.toml {};
  codexRole = toml.generate "codex-fast-task.toml" {
    model = models.codex.cheap;
    model_reasoning_effort = models.codex.cheapEffort;
    developer_instructions = worker;
  };
in
  lib.mkIf enabled {
    yomi.ai.instructions.delegation.enable = true;
    home.file.".claude/agents/fast-task.md".text = ''
      ---
      name: fast-task
      description: Read-only lookup, extraction and log triage.
      model: ${models.claude.cheap}
      ---
      ${worker}
      Do not edit files.
    '';
    home.file.".claude/agents/small-edit.md".text = ''
      ---
      name: small-edit
      description: Bounded implementation with focused tests.
      model: ${models.claude.review}
      ---
      ${worker}
      Preserve concurrent edits. Check the requested behavior.
    '';
    home.file.".claude/agents/quick-review.md".text = ''
      ---
      name: quick-review
      description: A bounded independent review needing more reasoning than the fast worker.
      model: ${models.claude.review}
      ---
      ${worker}
      Review only the supplied scope. Report concrete findings and evidence.
    '';
    home.activation.efficientAgentRouting = lib.hm.dag.entryAfter ["linkGeneration"] ''
      run ${python}/bin/python3 ${./install-codex-agents.py} ${lib.escapeShellArg config.home.homeDirectory} ${codexRole} ${lib.escapeShellArg models.codex.cheap} ${lib.escapeShellArg models.codex.cheapEffort}
    '';
  }
