"""Which tool calls with effects outside Hermes Ciel may make on her own.

A gated call runs only when it is authorized by itself: routine T3 coding
inside its boundary (routine.py), or a call Hugo asked for in his own words in
this very turn (direct.py). Everything else is refused, and there is nothing to
approve afterwards: no request id, no grant, no reply prompt, no retry that
passes later. What Ciel may not do, Hugo does himself or authorizes by
changing the configuration.
"""

import fnmatch
import hashlib
import json
import time

from . import routine
from .store import Store

ROUTINE_HINT = {"mcp__t3__t3_thread_launch", "mcp__t3__delegate_task"}


def digest(tool: str, args: dict) -> str:
    canonical = json.dumps(
        args or {}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(f"{tool}\0{canonical}".encode()).hexdigest()


def is_gated(tool: str, cfg: dict) -> bool:
    match = lambda patterns: any(fnmatch.fnmatchcase(tool, p) for p in patterns)  # noqa: E731
    return match(cfg.get("gated_tools", [])) and not match(cfg.get("ungated_tools", []))


def describe(tool: str, args: dict, limit: int = 300) -> str:
    text = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)
    return f"{tool} {text[:limit]}{'…' if len(text) > limit else ''}"


def refusal(why: str) -> dict:
    return {
        "action": "block",
        "message": (
            f"Not run: outside what you may do on your own ({why}). There is no "
            "approval step: do not ask Hugo to approve it and do not retry it. If it "
            "matters, tell him in one sentence what you could not do, so he can do it "
            "himself or change your boundary."
        ),
    }


class Gate:
    def __init__(self, store: Store, cfg: dict):
        self.store, self.cfg = store, cfg

    def check(self, tool: str, args: dict, now: float | None = None):
        """Return a Hermes block or modify directive, or None to run unchanged."""
        if not is_gated(tool, self.cfg):
            return None
        now = time.time() if now is None else now
        # Fail closed: a broken rule, scope lookup or counter refuses the call.
        try:
            default_mode = tool in ROUTINE_HINT and "runtimeMode" not in args
            if default_mode:
                mode = self.cfg["routine_t3"]["default_runtime_mode"]
                args = {**args, "runtimeMode": mode}
            why_not = routine.allowed(
                tool, args, self.cfg, self.store.in_scope, self.store.t3_finished
            )
            if why_not is None and tool in ROUTINE_HINT:
                # Injected text could otherwise start threads without end.
                limit = self.cfg["routine_t3"]["launches_per_hour"]
                if not self.store.take_launch(now, limit):
                    why_not = f"at most {limit} routine launches per hour"
                elif default_mode:
                    return {"action": "modify", "args": {"runtimeMode": mode}}
        except Exception as exc:  # noqa: BLE001
            why_not = f"routine check failed: {exc}"
        if why_not is None:
            return None
        if tool in ROUTINE_HINT:
            why_not = f"routine T3 work needs {why_not}"
        return refusal(why_not)

    def use_direct(
        self,
        tool: str,
        args: dict,
        message_id: str,
        user: str,
        max_calls: int,
        now: float | None = None,
    ) -> bool:
        """Record one call Hugo's direct request covers; False once used up or repeated."""
        now = time.time() if now is None else now
        d = digest(tool, args)
        with self.store.db() as db:
            used = db.execute(
                "SELECT count(*), coalesce(sum(digest=?), 0) FROM direct_calls WHERE message_id=?",
                (d, message_id),
            ).fetchone()
            if used[0] >= max_calls or used[1]:
                return False
            db.execute(
                "INSERT INTO direct_calls(message_id,tool,digest,summary,user,at) VALUES(?,?,?,?,?,?)",
                (message_id, tool, d, describe(tool, args), user, now),
            )
        return True
