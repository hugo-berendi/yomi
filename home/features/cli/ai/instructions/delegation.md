## Delegation on Inari

Keep the selected lead model. Handle trivial or dependent steps directly.
Offload independent work, especially long reads. In T3 use its live catalog
and orchestration rules. Use delegate_task across providers.

- Lookups, logs and extraction → @claude.cheap@ low, medium for synthesis.
- Bounded edits and tests → @claude.review@ or @codex.cheap@ low to medium.
  Prefer Sol for shell-heavy work. Independent code review → Sol medium.
- Architecture, security, hard diagnosis and final verification stay with
  the lead. Use @claude.main@ medium to high for substantial independent work.

Outside T3 use the matching native role when available. Respect explicit
model and effort requests. Report unavailable choices without silently
substituting. Never use Copilot Auto. Give each worker only the relevant
context, skills, scope and acceptance check. Preserve permissions, keep
secrets out of briefs and avoid nested or duplicate work. Ask for concise
evidence and unresolved issues. Verify consequential claims yourself.
