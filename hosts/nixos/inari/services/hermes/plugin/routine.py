"""Routine T3 coding work that Ciel may do on her own, inside a fixed boundary.

Exempt, and nothing else:
- reading and waiting on any thread, and listing or reading pending questions;
- starting a thread or a delegated child that runs in a new worktree (or a
  scratch folder) on this machine, with a restricted runtime mode and a
  provider whose mapping of that mode was checked in T3's source;
- follow-ups (send, interrupt, cancel, answer a question, switch model within
  the same limits) to threads and tasks started that way;
- settling such a thread once its last recorded status is completed.

The boundary is what T3 enforces for the child, not what the prompt says:
the prompt is untrusted and may carry injected instructions. In T3 0.1.x
(orchestration-v2/Adapters), "auto-accept-edits" runs Codex in its
workspaceWrite sandbox with escalations (network, writes outside the
worktree) asked of the user, and Claude in acceptEdits with every command
asked of the user; "approval-required" is stricter for both. "auto" is not
exempt: Codex lets a model reviewer approve escalations, and Claude runs its
classifier mode. Ciel cannot answer a child's permission request
(t3_pending_request refuses to), so pushes, switches, deletions outside the
worktree and network access reach Hugo in T3.

Anything not recognised here is refused, with no approval step: an unknown
argument, an inherited mode, another machine, an existing checkout, a thread
Ciel did not start this way (including older ones started with full access).
"""

import re

# Arguments a routine launch may carry. Anything else (attachments,
# delegatedFrom, workflowRun, environmentId, ...) is refused.
LAUNCH_KEYS = {
    "title",
    "message",
    "projectId",
    "scratch",
    "workspaceStrategy",
    "runtimeMode",
    "interactionMode",
    "modelSelection",
    "generateTitle",
    "notifyOnCompletion",
    "outputSchema",
    "clientRequestId",
}
WORKTREE_KEYS = {"type", "baseRef", "branch", "startFromOrigin", "repositories"}
DELEGATE_KEYS = {
    "task",
    "title",
    "role",
    "mode",
    "timeoutMs",
    "isolation",
    "runtimeMode",
    "interactionMode",
    "target",
    "clientRequestId",
}
TARGET_KEYS = {"providerInstanceId", "model", "projectId"}
SEND_KEYS = {
    "threadId",
    "message",
    "mode",
    "freshContext",
    "outputSchema",
    "clientRequestId",
}

READS = {"t3_thread_wait"}
PENDING_READS = {"list", "read"}


def _mine(scoped, ref) -> bool:
    return isinstance(ref, str) and bool(ref) and scoped(ref)


def _only(args: dict, allowed: set) -> bool:
    return isinstance(args, dict) and set(args) <= allowed


def _mode_ok(args: dict, cfg: dict) -> bool:
    return args.get("runtimeMode") in cfg["runtime_modes"]


def _model_ok(selection, cfg: dict, required: bool) -> bool:
    if selection is None:
        return not required
    return (
        isinstance(selection, dict)
        and set(selection) <= {"instanceId", "model", "options"}
        and selection.get("instanceId") in cfg["providers"]
        # Provider options are not interpreted here, so none are accepted.
        and not selection.get("options")
    )


def launch_ok(args: dict, cfg: dict) -> str | None:
    """None when the launch stays inside the boundary, else why not."""
    if not _only(args, LAUNCH_KEYS):
        return f"unexpected arguments {sorted(set(args) - LAUNCH_KEYS)}"
    if not _mode_ok(args, cfg):
        return f"runtimeMode must be one of {cfg['runtime_modes']}"
    if not _model_ok(args.get("modelSelection"), cfg, required=True):
        return f"modelSelection must name one of {cfg['providers']} without options"
    strategy = args.get("workspaceStrategy")
    if args.get("scratch") is True:
        if "projectId" in args or strategy is not None:
            return "scratch takes no project or workspace"
        return None
    if not isinstance(args.get("projectId"), str) or not args["projectId"]:
        return "projectId is required"
    if not (
        isinstance(strategy, dict)
        and strategy.get("type") == "worktree"
        and set(strategy) <= WORKTREE_KEYS
    ):
        return "workspaceStrategy must be a new worktree"
    return None


def delegate_ok(args: dict, cfg: dict) -> str | None:
    if not _only(args, DELEGATE_KEYS):
        return f"unexpected arguments {sorted(set(args) - DELEGATE_KEYS)}"
    if not _mode_ok(args, cfg):
        return f"runtimeMode must be one of {cfg['runtime_modes']} (not inherit)"
    if args.get("isolation") != "worktree":
        return "isolation must be worktree"
    target = args.get("target")
    if not (
        _only(target, TARGET_KEYS)
        and target.get("providerInstanceId") in cfg["providers"]
    ):
        return f"target.providerInstanceId must be one of {cfg['providers']}, on this machine"
    return None


def allowed(
    tool: str, args: dict, cfg: dict, scoped, finished=lambda _ref: False
) -> str | None:
    """None when `tool` may run as routine; otherwise the reason it may not.

    `scoped(ref)` says whether Ciel started that thread or task within the boundary;
    `finished(ref)` whether its last recorded status is completed.
    """
    rules = cfg.get("routine_t3")
    if not rules or not tool.startswith("mcp__t3__"):
        return "not routine"
    name = tool.removeprefix("mcp__t3__")
    args = args if isinstance(args, dict) else {}
    if name in READS:
        return None
    if name == "t3_pending_request":
        if args.get("action") in PENDING_READS:
            return None
        if (
            args.get("action") == "respond"
            and _mine(scoped, args.get("threadId"))
            and "environmentId" not in args
        ):
            return None
        return "answers only go to Ciel's own routine threads"
    if name == "t3_thread_launch":
        return launch_ok(args, rules)
    if name == "delegate_task":
        return delegate_ok(args, rules)
    if name == "t3_thread_send":
        if _only(args, SEND_KEYS) and _mine(scoped, args.get("threadId")):
            return None
        return "follow-ups only go to threads Ciel started within the boundary"
    if name == "t3_thread_interrupt":
        if _only(args, {"threadId"}) and _mine(scoped, args.get("threadId")):
            return None
        return "only Ciel's own routine threads"
    if name == "task_cancel":
        if _only(args, {"taskId"}) and _mine(scoped, args.get("taskId")):
            return None
        return "only Ciel's own routine tasks"
    if name == "t3_thread_configure":
        if (
            _only(args, {"threadId", "modelSelection"})
            and _mine(scoped, args.get("threadId"))
            and _model_ok(args.get("modelSelection"), rules, required=False)
        ):
            return None
        return "only Ciel's own routine threads, and only to an allowed provider"
    if name == "t3_thread_organize":
        # Settling only files a finished thread away; every other organize
        # action, another machine or the calling thread (no threadId) is not routine.
        if (
            _only(args, {"action", "threadId"})
            and args.get("action") == "settle"
            and _mine(scoped, args.get("threadId"))
            and finished(args["threadId"])
        ):
            return None
        return "only settling Ciel's own completed routine threads"
    return "not routine"


def launched_refs(
    tool: str, args: dict, cfg: dict, result_text: str, scoped
) -> list[str]:
    """Thread and task ids from a routine launch's result, to scope follow-ups."""
    name = tool.removeprefix("mcp__t3__")
    rules = cfg.get("routine_t3")
    if not rules or not tool.startswith("mcp__t3__"):
        return []
    if name == "t3_thread_launch" and launch_ok(args or {}, rules) is None:
        keys = ("threadId",)
    elif name == "delegate_task" and delegate_ok(args or {}, rules) is None:
        keys = ("taskId", "childThreadId", "threadId")
    elif name == "t3_thread_send" and args and _mine(scoped, args.get("threadId")):
        # A send to a finished routine child starts a new task in it.
        keys = ("taskId",)
    else:
        return []
    refs = []
    for key in keys:
        refs += re.findall(rf'"{key}"\s*:\s*"([\w.:-]{{4,80}})"', result_text)
    return list(dict.fromkeys(refs))
