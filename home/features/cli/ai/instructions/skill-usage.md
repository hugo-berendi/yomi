Match the task to installed skill descriptions, including on follow-ups.
If the catalog is incomplete, check the active harness’s skills directory
for matching frontmatter. Give workers readable paths for required skills.
Read the narrowest relevant SKILL.md once per context, references on demand.
Respect explicit triggers and harness limits. Report missing relevant skills.
Use `skill-authoring` for reusable skills. Skills grant no extra permissions.

Apply these defaults directly. Load the full guides when the task needs them.
- `i-have-adhd` and `unslop`: lead with the result, write plainly in the user's
  language, keep updates brief and give one next action only if needed.
- `ponytail`: reuse existing mechanisms and make the smallest complete change.
- `verification-before-completion`: inspect current evidence for every claimed
  outcome. Repeat checks only when inputs or the relevant risk changed.

For an unfamiliar checkout, if installed, use
`python3 ~/projects/yomi/scripts/ops/ai-context.py . --scope PATH --task TOPIC`
to find applicable guides, skills and check commands. Inspect commands before
running them. A truncated excerpt never overrides the applicable instructions.

When only names are visible, use the task to narrow the search.
- Yomi service failures → `nixos-service-diagnosis`
- Website Astro UI → `ui-deslop` for cleanup, `webapp-testing` for browser checks
- T3 Code React performance → `react-best-practices`
- W-Seminar source checks → `research`, within the project's writing limits

Use `implement` for issue work, `recall` for status or takeover,
`finishing-a-development-branch` for PR
updates, watching or merge, `sol-review` for independent rechecks and `arena`
for multiple opinions. Load only the workflow needed at the current step.
