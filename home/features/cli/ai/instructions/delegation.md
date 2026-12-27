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
to reserve distinct paths and track pending checks. Use preflight before
fan-out. After interruption, check partial work and live jobs before recovery.
Retry only known transient failures with no effect. For advice on model and
split, run ai-route.py --role ROLE --parts N with one --available per live
model ID. It reads current quota. Explicit choices take priority.

Give workers a scope and acceptance check. Preserve permissions and omit secrets.
Avoid nested or duplicate work. Give reviewers the original
request, constraints and a pinned diff, without your explanation or verdict.
Verify findings and stop when no concrete risk remains. Separate access and
quota failures from capability gaps. The lead verifies the integrated result.
