{
  config,
  inputs,
  lib,
  ...
}: let
  cfg = config.services.hermes-agent;
  pilot = config.yomi.pilot.name;
  checkout = config.home-manager.users.${pilot}.yomi.ai.skillsCheckout;
  sharedSkills = "${cfg.stateDir}/shared-skills";
  vault = "/raid5pool/data/obsidian/wiki";
in {
  services.hermes-agent = {
    environment = {
      OBSIDIAN_VAULT_PATH = vault;
      WIKI_PATH = vault;
    };
    settings = {
      skills.external_dirs = [
        (
          if checkout != null
          then sharedSkills
          else "${inputs.skills}/skills"
        )
        "${cfg.package}/share/hermes-agent/skills/note-taking/obsidian"
        "${cfg.package}/share/hermes-agent/optional-skills/research/llm-wiki"
      ];
      agent.system_prompt = ''
        Hugo's and Ciel's shared Obsidian wiki is at ${vault}.
        Use the obsidian and llm-wiki skills and native file tools to maintain it.
        Before editing, read SCHEMA.md and index.md in that directory. Preserve
        Hugo's writing, cite sources for factual additions, and mark uncertainties.
        Keep useful knowledge and project context there; never store credentials.
        Use the shared skills collection as T3 Code does: read the matching SKILL.md
        before a relevant task. Delegate shell and repository work to T3 Code when
        a skill needs tools you do not have; do not treat unavailable tools as access.
        Claude model inference runs through the official DirectSDK Claude Code
        provider and CLIProxyAPI. Codex inference uses CLIProxyAPI directly.
      '';
    };
  };
  # Expose only the live skill tree, without opening the pilot's private home.
  systemd.tmpfiles.rules = lib.optional (checkout != null) "d ${sharedSkills} 0755 root root -";
  systemd.services = lib.genAttrs ["hermes-agent" "hermes-backend"] (_: {
    serviceConfig.BindReadOnlyPaths = lib.optional (checkout != null) "${checkout}/skills:${sharedSkills}";
  });
}
