## Delegation on Inari

Keep the selected lead model. Handle trivial or dependent steps directly.
Offload independent work, especially long reads. In T3 use its live catalog
and orchestration rules. Use delegate_task across providers.

- Lookups, logs and extraction → @claude.cheap@ low, medium for synthesis.
- Bounded edits and tests → @claude.review@ or @codex.cheap@ low to medium.
  Prefer Sol for shell-heavy work. Independent code review → Sol medium.
- Architecture, security, hard diagnosis and final verification stay with
  the lead. Use @claude.main@ medium to high for substantial independent work.

Additional T3 options on Inari, when available. Avoid duplicate runs.
- Antigravity (@antigravity.worker@) → thought_level low for simple lookups,
  medium for focused tests, small edits with clear checks or a second opinion.
  Verify source locations before citing them.
- Copilot Auto (acpRegistry_copilot, @copilot.router@) → read-only lookups
  or a focused second opinion when the underlying model may vary.
  Skip for edits or a required model.

Outside T3 use the matching native role when available. Respect explicit
model and effort requests. Report unavailable choices without silently
substituting. Give each worker only the relevant context, skills, scope
and acceptance check. Preserve permissions, keep secrets out of briefs
and avoid nested work. Ask for concise
evidence and unresolved issues. Verify consequential claims yourself.
