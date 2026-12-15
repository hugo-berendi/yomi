"""One-off approvals for actions with effects outside Hermes.

A gated tool call is refused with a request id instead of blocking the turn, so
other work goes on. The trusted requester grants or rejects that id with a slash
command from the DM, or by replying "Ja" or "Nein" to the prompt the plugin
itself posted for it; only then does the *identical* call (same tool, same
arguments) pass, once, before the grant expires. A changed argument is a new
request. Nothing here grants anything in bulk.

A reply counts only when it is a Matrix reply (m.in_reply_to, not quoted text)
to the exact event the plugin posted, in the room it was posted to, from the
requester, and its whole text is "Ja" or "Nein". The model never sees the
prompt's event id and cannot post as Hugo, so it cannot answer it.
"""

import fnmatch
import hashlib
import json
import re
import secrets
import time

from . import routine
from .store import Store

STATES = {
    "pending": "offen",
    "granted": "freigegeben",
    "rejected": "abgelehnt",
    "used": "verwendet",
    "expired": "abgelaufen",
}


def approval_state(row, now):
    if row["state"] in ("pending", "granted") and row["expires_at"] <= now:
        return "expired"
    return row["state"]


def digest(tool: str, args: dict) -> str:
    canonical = json.dumps(
        args or {}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(f"{tool}\0{canonical}".encode()).hexdigest()


def is_gated(tool: str, cfg: dict) -> bool:
    match = lambda patterns: any(fnmatch.fnmatchcase(tool, p) for p in patterns)  # noqa: E731
    return match(cfg.get("gated_tools", [])) and not match(cfg.get("ungated_tools", []))


ROUTINE_HINT = {"mcp__t3__t3_thread_launch", "mcp__t3__delegate_task"}


# The whole reply, nothing else: "Ja.", "nein", "JA!" but not "ja, aber" or "> Ja".
REPLY = re.compile(r"(ja|nein)[.!]?", re.IGNORECASE)


def describe(tool: str, args: dict, limit: int = 300) -> str:
    text = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)
    return f"{tool} {text[:limit]}{'…' if len(text) > limit else ''}"


class Approvals:
    def __init__(self, store: Store, cfg: dict, prompt=None):
        # prompt(text) posts into the calling Matrix session and returns
        # {"event_id", "room", "session_key"}, or None where it cannot.
        self.store, self.cfg, self.prompt = store, cfg, prompt

    @property
    def requester(self) -> str:
        return self.cfg["trusted_requesters"][0]

    def check(
        self, tool: str, args: dict, session_id: str = "", now: float | None = None
    ):
        """None lets the call run; a dict is the pre_tool_call block directive."""
        if not is_gated(tool, self.cfg):
            return None
        now = time.time() if now is None else now
        # Fail closed: a broken rule, scope lookup or counter means the approval stays.
        try:
            why_not = routine.allowed(tool, args, self.cfg, self.store.in_scope)
            if why_not is None and tool in ROUTINE_HINT:
                # Injected text could otherwise start threads without end.
                limit = self.cfg["routine_t3"]["launches_per_hour"]
                if not self.store.take_launch(now, limit):
                    why_not = f"at most {limit} routine launches per hour"
        except Exception as exc:  # noqa: BLE001
            why_not = f"routine check failed: {exc}"
        if why_not is None:
            return None
        d = digest(tool, args)
        with self.store.db() as db:
            db.execute(
                "UPDATE approvals SET state='expired' WHERE state IN ('pending','granted') AND expires_at<=?",
                (now,),
            )
            granted = db.execute(
                "SELECT id FROM approvals WHERE digest=? AND state='granted' LIMIT 1",
                (d,),
            ).fetchone()
            if granted:
                db.execute(
                    "UPDATE approvals SET state='used', consumed_at=? WHERE id=?",
                    (now, granted["id"]),
                )
                return None
            pending = db.execute(
                "SELECT id, expires_at, prompt_event FROM approvals WHERE digest=? AND state='pending' LIMIT 1",
                (d,),
            ).fetchone()
            if pending:
                rid, expires = pending["id"], pending["expires_at"]
                prompted = pending["prompt_event"] is not None
            else:
                prompted = False
                rid = secrets.token_hex(3)
                expires = now + 60 * self.cfg.get("approval_minutes", 60)
                db.execute(
                    """INSERT INTO approvals(id,tool,digest,summary,requester,session_id,state,created_at,expires_at)
                       VALUES(?,?,?,?,?,?,'pending',?,?)""",
                    (
                        rid,
                        tool,
                        d,
                        describe(tool, args),
                        self.requester,
                        session_id,
                        now,
                        expires,
                    ),
                )
        minutes = max(1, int((expires - now) // 60))
        if not prompted:
            prompted = self._post_prompt(rid, describe(tool, args), minutes)
        if prompted:
            return {
                "action": "block",
                "message": (
                    f"Not run: Hugo was asked in this chat to approve exactly this call "
                    f"(request {rid}). He answers by replying Ja or Nein to that prompt, or "
                    f"with /grant {rid}. Do not ask him again or repeat the prompt; carry on "
                    "with other work. After a grant you are told to continue: then repeat "
                    "exactly the same call once; any change needs a new approval."
                    + (
                        f" Routine without approval needs: {why_not}."
                        if tool in ROUTINE_HINT
                        else ""
                    )
                ),
            }
        return {
            "action": "block",
            "message": (
                f"Not run: this action needs Hugo's one-off approval (request {rid}). "
                f"Tell him what it does and why; he answers /grant {rid} or /reject {rid} "
                f"within {minutes} min. After a grant, repeat exactly the same call once; "
                "any change needs a new approval. Carry on with other work meanwhile."
                + (
                    f" Routine without approval needs: {why_not}."
                    if tool in ROUTINE_HINT
                    else ""
                )
            ),
        }

    def use_direct(
        self,
        tool: str,
        args: dict,
        message_id: str,
        user: str,
        max_calls: int,
        now: float | None = None,
    ) -> bool:
        """Record one call exempted by Hugo's direct request; False once used up or repeated."""
        now = time.time() if now is None else now
        d, by = digest(tool, args), f"direct:{message_id}"
        with self.store.db() as db:
            used = db.execute(
                "SELECT count(*), coalesce(sum(digest=?), 0) FROM approvals WHERE decided_by=?",
                (d, by),
            ).fetchone()
            if used[0] >= max_calls or used[1]:
                return False
            db.execute(
                """INSERT INTO approvals(id,tool,digest,summary,requester,session_id,state,
                       created_at,expires_at,decided_by,decided_at,consumed_at)
                   VALUES(?,?,?,?,?,'','used',?,?,?,?,?)""",
                (
                    secrets.token_hex(3),
                    tool,
                    d,
                    describe(tool, args),
                    user,
                    now,
                    now,
                    by,
                    now,
                    now,
                ),
            )
        return True

    def _post_prompt(self, rid: str, summary: str, minutes: int) -> bool:
        """Post the reply prompt and bind it to this request; False where none was posted."""
        if self.prompt is None:
            return False
        try:
            posted = self.prompt(
                f"Freigabe nötig ({rid}): {summary}\n"
                f"Antworte direkt auf diese Nachricht nur mit „Ja“ oder „Nein“ "
                f"(gilt {minutes} Min). /grant {rid} geht weiterhin."
            )
        except Exception:  # noqa: BLE001 - no prompt, /grant still works
            return False
        if not (
            isinstance(posted, dict)
            and all(
                isinstance(posted.get(k), str) and posted[k]
                for k in ("event_id", "room", "session_key")
            )
        ):
            return False
        with self.store.db() as db:
            return (
                db.execute(
                    """UPDATE approvals SET prompt_event=?, prompt_room=?, prompt_session=?
                       WHERE id=? AND state='pending' AND prompt_event IS NULL""",
                    (posted["event_id"], posted["room"], posted["session_key"], rid),
                ).rowcount
                == 1
            )

    def reply_decision(self, *, reply_to, user, room, text) -> tuple[str, bool] | None:
        """(request id, grant) when this message answers a posted prompt, else None.

        Only binding is checked here; state, expiry and one-shot use stay in decide().
        """
        match = REPLY.fullmatch(text.strip()) if isinstance(text, str) else None
        if not (match and isinstance(reply_to, str) and reply_to):
            return None
        if user not in set(self.cfg["trusted_requesters"]):
            return None
        with self.store.db() as db:
            row = db.execute(
                "SELECT id, requester, prompt_room FROM approvals WHERE prompt_event=?",
                (reply_to,),
            ).fetchone()
        if row is None or row["requester"] != user or row["prompt_room"] != room:
            return None
        return row["id"], match.group(1).lower() == "ja"

    def decide(
        self,
        rid: str,
        user: str | None,
        grant: bool,
        now: float | None = None,
        *,
        session_id="",
        session_key="",
        resume=None,
    ) -> str:
        now = time.time() if now is None else now
        trusted = set(self.cfg["trusted_requesters"])
        if not user or user not in trusted:
            return "Nur Hugo kann das entscheiden."
        if not re.fullmatch("[0-9a-f]{6}", rid):
            return "/grant <id>" if grant else "/reject <id>"
        with self.store.db() as db:
            row = db.execute("SELECT * FROM approvals WHERE id=?", (rid,)).fetchone()
            if row is None or row["requester"] != user:
                return f"Anfrage {rid} nicht gefunden."
            state = approval_state(row, now)
            if state == "expired":
                db.execute("UPDATE approvals SET state='expired' WHERE id=?", (rid,))
                return f"Anfrage {rid} ist abgelaufen. Dafür brauche ich eine neue Freigabe."
            if state != "pending":
                return f"Anfrage {rid} ist bereits {STATES[state]}."
            db.execute(
                "UPDATE approvals SET state=?, decided_by=?, decided_at=? WHERE id=?",
                ("granted" if grant else "rejected", user, now, rid),
            )
        if not grant:
            return f"Abgelehnt. Ich führe Anfrage {rid} nicht aus."
        # Commit before scheduling. A fast gateway can immediately check the grant.
        notice = f"Anfrage {rid} einmal freigegeben."
        same_session = (session_id and session_id == row["session_id"]) or (
            session_key and session_key == row["prompt_session"]
        )
        if resume and same_session and resume(rid):
            return notice + " Ich mache weiter."
        return (
            notice
            + " Noch nicht ausgeführt. Sag mir im ursprünglichen Chat kurz „weiter“."
        )
