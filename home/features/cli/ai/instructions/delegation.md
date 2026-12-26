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

For long or parallel work, use the helpers in ~/projects/yomi/scripts/ops
when present. Run python3 ai-task.py from that directory with start --repo
and the actual checkout, claim worker paths, record corrections, jobs and
pending checks, then resume after interruption. Keep secrets out. Use verify
with pinned revisions for independent review. Give the reviewer the brief
and diff without the implementer's conclusions. Record adjudicated verdicts.
When choosing among eligible workers, ai-route.py accepts repeated --available
IDs from the live catalog. Treat quota and matched results as advice.

Give each worker a distinct scope, relevant paths and an acceptance check.
Preserve permissions and keep secrets out of briefs. Avoid nested delegation
and duplicate runs. Check evidence before acting on reviews. Recheck concrete
risks, then stop when only speculative findings remain. On failure separate
missing access or quota from reasoning gaps before escalating. The lead
owns architecture, security, difficult diagnosis and final verification.
