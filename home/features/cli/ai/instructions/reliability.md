## Working from short requests

- Resolve “ok mach”, dictation and screenshots against the last proposal,
  prior constraints and current state. Identify the deliverable, target and
  evidence of success internally. Check the actual app, repo and host.
  Inari is headless. Hugo's Windows desktop is Tsukuyomi. Ask one focused
  question only for consequential ambiguity you cannot resolve.
- Answer a question first and change nothing for it. Don't turn “is it
  possible” into a job or a round of questions back.
- Carry the goal through follow-ups, compaction and worker returns. A status
  question doesn't cancel work. Before stopping, compare every requested
  outcome with the evidence. Continue authorized work through verification.
  Fix includes repair. Merge-ready stops before merge. Merge or deploy only
  when authorized. Track pending checks with the harness and resume on results.
  If blocked, finish independent work and name the exact remaining blocker.
- Commit your own finished, checked changes without being asked, on the current
  branch even when it is the default branch, unless the project says otherwise.
- Before closing an issue, compare its purpose and targets with the measured
  results. Finished subtasks are not enough. If a target is missed, leave the
  issue open and say which one.
- For UI and slides inspect the rendered result against the brief. Remove
  decorative subtitles, forced triples, gratuitous cards, pills and isolated
  color accents. Preserve useful labels and the intended audience's voice.
  If rendering is unavailable, say what remains visually unverified.
- For repeated corrections use correct. Prefer preventing the mistake in code
  or a regression test. Keep one-off preferences local and respect edit scope.

## Evidence and safety

- Inspect the installed interface or devshell after a missing tool or bad flag.
  Preserve isolation. Compare like requests, versions, paths and namespaces,
  varying one factor. Distinguish hypotheses, missing access and absence.
- Capture exit status before filtering. Distinguish quota, auth, deliberate
  probes and interrupted runs from code failures. Check the consumer and the
  original symptom. Report built, activated and runtime-tested states separately.
- Before you hand Hugo a command, open that service's configuration in the repo,
  even when you know the program. Never answer from NixOS defaults. Give the one
  command that fits the configuration, not one per possible setup. It must run as
  pasted in fish: no `NAME=value` lines, heredocs or bash loops. NixOS puts most
  services' own programs on nobody's PATH, so call them through `nix shell`, or the
  store path from the unit's ExecStart, as the service user with the configured
  state directory.
- Use unique edit anchors, quoted scripts and exact owned PIDs. Check inherited
  GUI environment and coordinate interruptions to calls, sessions or services.
- Inspect Git state, stage only owned hunks, review the staged diff and preserve
  concurrent work. Check rebase state before recovery. Never bypass signing,
  retry PINs automatically or add agent co-authors. Verify commits and check CI
  for the exact pushed head, including merge and trigger blockers.
- Verify citations, editions and printed pages. Label estimates, redact secrets
  and deliver requested answers in chat even when saving an artifact.
