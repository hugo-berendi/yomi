## Delegation on Inari

Keep the selected lead. Delegate independent work when it saves time or
isolates a review. Handle small or dependent steps directly. In T3 check
the live catalog and follow its orchestration rules. Elsewhere use native
roles. Honor requested models and effort. Report unavailable choices.

- Lookups and logs → @claude.cheap@ low, medium for synthesis.
- Bounded edits and tests → @claude.review@ or @codex.cheap@ low to medium.
  Prefer Sol for shell work and Sol medium for independent review.
- Independent investigation → @codex.investigator@ medium. For difficult
  independent design work use @claude.main@ low to medium.
- Use Copilot Auto only on explicit request, for read-only work.

For long tasks that need a checkpoint, use ~/projects/yomi/scripts/ops/ai-task.py
with start --repo, claim distinct paths, record pending checks and jobs, then
resume and resolve them with evidence. For worker advice, pass ai-route.py
live --available IDs and matching --case IDs. Explicit choices take priority.

Give workers a scope and acceptance check. Preserve permissions and omit secrets.
Avoid nested or duplicate work. Review pinned diffs independently against the brief.
Verify findings and stop when no concrete risk remains. Separate access and
quota failures from capability gaps. The lead verifies the integrated result.
