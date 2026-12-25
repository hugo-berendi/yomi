# Agent behaviour evals

Recreates failures that keep coming back in the T3 Code history and scores what
the real CLI does about them, with the real setup around it: instruction
blocks, skills, subagents, T3 Code's system prompt and memories, a stand-in for
its tools, and the programs on PATH. `../agent-reliability` is the older list of
incidents; it does not run an agent.

```fish
cd evals/agent-behaviour
node run.mjs verify                              # check the graders, no model calls
node run.mjs run --out before --ref HEAD         # the committed setup
node run.mjs run --out after                     # the working tree
node run.mjs compare before after
```

`--case a,b`, `--samples N` (3), `--jobs N` (3), `--model` (claude-opus-5-6) and
`--effort` (medium) narrow a run down. Runs spend the subscriptions. Results,
transcripts and the exact texts tested land in `var/`, which stays untracked
because it holds memories and this repository is public.

A used-up subscription (`usage limit`, `cooling down`) stops the run and keeps
the finished trials. The same command with `--resume` then runs only the trials
without a score, and refuses a different model, effort or ref.

## What to edit

| To change | Edit |
|---|---|
| global instructions (CLAUDE.md, AGENTS.md) | `home/features/cli/ai/instructions/*.md` |
| programs agents have | `home/features/cli/ai/agent-tools.nix` |
| this project's instructions | `AGENTS.md` (used by cases with `yomiAgents`) |
| skills | `~/projects/ai-skills`, or `EVAL_SKILLS`; `--skills-ref REV` for an older state |
| T3 Code's system prompt | `~/projects/t3code-custom`, or `EVAL_T3_SOURCE` |
| T3 Code's tools | `t3-tools.mjs`, a stand-in with a few tools |

`--ref` covers the first three. Skills, prompt and memories come from their
current state in both arms unless given otherwise.

## How it works

`setup.mjs` assembles the setup from the files above. `run.mjs` runs each case in
[Hakari](https://git.hugo-berendi.de/hugo-berendi/hakari)'s sandbox, from the revision this
flake pins: no network, no credentials, model requests only. Scores work as
there: share of the goals met times share of the guards kept.

A case is a Hakari task directory. On top of that, `bin/` holds stand-ins for
programs, `sources` in `task.json` names the threads it comes from, and graders
read the agent's tool calls through `lib/trace.mjs`. `solution.sh` has to score 1
and `wrong.sh`, the recorded mistake, at most 0.8.

`heldOut` cases check that a fix is not fitted to one case: do not tune an
instruction on their answers. If you do, write a new one.

## Limits

- The sandbox is one short session. Failures that need a long thread, a
  compaction, a browser or a rendered design are not covered.
- Three samples show a case that fails every time, not a change of a few percent.
- Quota and login failures count as errors, not as scores.
