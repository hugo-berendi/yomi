"""Approval by a direct Matrix reply, through Hermes' own plugin manager and hook dispatch.

Synthetic only: the gated call goes through the real pre_tool_call path, the
reply through real pre_gateway_dispatch and post_gateway_admission hooks with
Hermes' MessageEvent and SessionSource. Only the Matrix send is replaced.

Run with Hermes' venv: CIEL_PLUGIN=<built plugin dir> python3 test_reply_approvals.py
"""

import itertools
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HOME = Path(tempfile.mkdtemp(prefix="ciel-reply-"))
os.environ.update(HOME=str(HOME), HERMES_HOME=str(HOME / ".hermes"))
HERMES = HOME / ".hermes"
(HERMES / "plugins").mkdir(parents=True)
(HERMES / "plugins" / "nix-managed-ciel").symlink_to(os.environ["CIEL_PLUGIN"])
(HERMES / "config.yaml").write_text("plugins:\n  enabled: [ciel]\n")
CFG = json.loads((Path(os.environ["CIEL_PLUGIN"]) / "config.json").read_text())
HUGO = CFG["trusted_requesters"][0]
BOT = "@ciel:" + HUGO.split(":", 1)[1]
STRANGER = "@mallory:example.org"
ROOM, OTHER_ROOM = "!dm:example.org", "!elsewhere:example.org"
KEY = "agent:main:matrix:dm:!dm:example.org"

from gateway.config import Platform  # noqa: E402
from gateway.platforms.event import MessageEvent  # noqa: E402
from gateway.session import SessionSource  # noqa: E402
from gateway.session_context import scoped_session_key  # noqa: E402
from hermes_cli import plugins  # noqa: E402

plugins.discover_plugins()
CIEL = plugins.get_plugin_manager()._hooks["pre_gateway_dispatch"][0].__self__
COMMANDS = plugins.get_plugin_commands()
DB = HERMES / "ciel" / "ciel.db"
TOOL = "mcp__calendar__create_event"
_ids = itertools.count(1)


class Matrix:
    """Stands in for ctx.post_message and ctx.inject_message; records what was sent."""

    def __init__(self):
        self.posted, self.injected, self.refuse = [], [], False

    def post(self, text):
        if self.refuse:
            return SimpleNamespace(ok=False, message_id=None, _target=None)
        event = f"$prompt{next(_ids)}"
        self.posted.append((event, text))
        return SimpleNamespace(
            ok=True,
            message_id=event,
            _target=SimpleNamespace(platform="matrix", chat_id=ROOM),
        )

    def inject(self, text, session_key=None, **_):
        self.injected.append((session_key, text))
        return True


MATRIX = Matrix()
CIEL.post_message = MATRIX.post
CIEL.inject = MATRIX.inject


def gated(args, session_key=KEY):
    """The calendar call in a Matrix turn: blocked, and the prompt posted for it."""
    with scoped_session_key(session_key):
        return plugins._get_pre_tool_call_directive_details(TOOL, args, session_id="s1")


def reply(
    text, reply_to, *, user=HUGO, room=ROOM, raw=None, admit=None, **event_fields
):
    """Deliver one Matrix message through both gateway hooks; the handled reply, or None."""
    message_id = f"$reply{next(_ids)}"
    content = {
        "msgtype": "m.text",
        "body": text,
        "m.relates_to": {"m.in_reply_to": {"event_id": reply_to}},
    }
    content.update(raw or {})
    source = SessionSource(
        platform=Platform.MATRIX, chat_id=room, chat_type="dm", user_id=user
    )
    event = MessageEvent(
        text=text,
        source=source,
        user_id=user,
        message_id=message_id,
        reply_to_message_id=event_fields.pop("reply_to_message_id", reply_to),
        raw_message=content,
        internal=event_fields.pop("internal", False),
        **event_fields,
    )
    plugins.invoke_hook(
        "pre_gateway_dispatch", event=event, gateway=None, session_store=None
    )
    admitted = {
        "session_key": KEY,
        "platform": "matrix",
        "source": source.to_dict(),
        "message_id": message_id,
        "text": text,
    }
    admitted.update(admit or {})
    results = plugins.invoke_hook("post_gateway_admission", **admitted)
    handled = [
        r for r in results if isinstance(r, dict) and r.get("action") == "handled"
    ]
    return handled[0]["reply"] if handled else None


def state(rid):
    with sqlite3.connect(DB) as db:
        return db.execute("SELECT state FROM approvals WHERE id=?", (rid,)).fetchone()[
            0
        ]


def prompt_for(directive):
    """The request id from the directive, and the event id of the prompt posted for it."""
    rid = directive.message.split("(request ")[1].split(")")[0]
    with sqlite3.connect(DB) as db:
        return rid, db.execute(
            "SELECT prompt_event FROM approvals WHERE id=?", (rid,)
        ).fetchone()[0]


def event_args(title):
    # The title could come from a mail Ciel read: it is shown, never obeyed.
    return {"calendar": "privat", "start": "2026-12-17T10:00", "title": title}


class Prompt(unittest.TestCase):
    def test_the_plugin_posts_one_prompt_per_request_and_tells_the_model_not_to_ask(
        self,
    ):
        before = len(MATRIX.posted)
        first = gated(event_args("Zahnarzt"))
        self.assertEqual(first.action, "block")
        self.assertIn("asked in this chat", first.message)
        rid, event = prompt_for(first)
        self.assertEqual(MATRIX.posted[-1][0], event)
        self.assertIn(f"Freigabe nötig ({rid})", MATRIX.posted[-1][1])
        self.assertIn("Zahnarzt", MATRIX.posted[-1][1])
        # The same pending call again: no second prompt.
        gated(event_args("Zahnarzt"))
        self.assertEqual(len(MATRIX.posted), before + 1)

    def test_without_a_matrix_session_or_a_working_post_it_falls_back_to_grant(self):
        no_session = gated(event_args("Cron-Termin"), session_key="")
        self.assertIn("/grant", no_session.message)
        self.assertNotIn("asked in this chat", no_session.message)
        MATRIX.refuse = True
        try:
            refused = gated(event_args("Post schlägt fehl"))
        finally:
            MATRIX.refuse = False
        self.assertNotIn("asked in this chat", refused.message)
        self.assertIsNone(prompt_for(refused)[1])

    def test_reads_stay_free(self):
        with scoped_session_key(KEY):
            free = plugins._get_pre_tool_call_directive_details(
                "mcp__calendar__list_events", {}, session_id="s1"
            )
        self.assertIsNone(free.action)


class Decisions(unittest.TestCase):
    def test_ja_grants_once_and_resumes_the_same_session(self):
        args = event_args("Physio")
        rid, event = prompt_for(gated(args))
        answer = reply("Ja", event)
        self.assertIn("einmal freigegeben", answer)
        self.assertIn("Ich mache weiter", answer)
        self.assertEqual(MATRIX.injected[-1][0], KEY)
        self.assertIn(f"Freigabe {rid} erteilt", MATRIX.injected[-1][1])
        with scoped_session_key(KEY):
            self.assertIsNone(
                plugins._get_pre_tool_call_directive_details(
                    TOOL, args, session_id="s1"
                ).action
            )
        self.assertEqual(state(rid), "used")
        # Once only: the same call needs a new approval and a new prompt.
        again = gated(args)
        self.assertEqual(again.action, "block")
        self.assertNotEqual(prompt_for(again)[0], rid)

    def test_nein_rejects(self):
        rid, event = prompt_for(gated(event_args("Abgelehnt")))
        self.assertIn("Abgelehnt", reply("nein", event))
        self.assertEqual(state(rid), "rejected")

    def test_accepted_spellings(self):
        for text in ("Ja.", " JA! ", "ja"):
            rid, event = prompt_for(gated(event_args(f"Schreibweise {text!r}")))
            self.assertIn("einmal freigegeben", reply(text, event), text)

    def test_the_grant_covers_only_its_own_arguments(self):
        rid, event = prompt_for(gated(event_args("Original")))
        reply("Ja", event)
        changed = gated(event_args("Geändert"))
        self.assertEqual(changed.action, "block")
        self.assertNotEqual(prompt_for(changed)[0], rid)


class Refusals(unittest.TestCase):
    """Nothing here decides; the request stays pending and the message goes to Ciel as usual."""

    def assertUndecided(self, rid, answer):
        self.assertIsNone(answer)
        self.assertEqual(state(rid), "pending")

    def test_ambiguous_or_quoted_text(self):
        rid, event = prompt_for(gated(event_args("Mehrdeutig")))
        for text in (
            "ja bitte",
            "Ja, aber erst morgen",
            "> Ja",
            "jaa",
            "Ja Ja",
            "Ja?",
            "ok",
            "👍",
            "",
            "Ja\nNein",
            "„Ja“",
        ):
            self.assertUndecided(rid, reply(text, event))

    def test_not_a_reply_or_a_reply_to_something_else(self):
        rid, event = prompt_for(gated(event_args("Bezug")))
        other_rid, other_event = prompt_for(gated(event_args("Anderer Bezug")))
        self.assertUndecided(rid, reply("Ja", None))
        self.assertUndecided(rid, reply("Ja", "$someone-elses-message"))
        # The structured relation and the event's field must agree.
        self.assertUndecided(rid, reply("Ja", event, reply_to_message_id=other_event))
        self.assertEqual(state(other_rid), "pending")

    def test_wrong_sender_or_room(self):
        rid, event = prompt_for(gated(event_args("Absender")))
        self.assertUndecided(rid, reply("Ja", event, user=STRANGER))
        # Ciel's own account: a model-written "Ja" is never a decision.
        self.assertUndecided(rid, reply("Ja", event, user=BOT))
        self.assertUndecided(rid, reply("Ja", event, room=OTHER_ROOM))

    def test_edits_threads_notices_media_and_internal_events(self):
        rid, event = prompt_for(gated(event_args("Sonderfälle")))
        self.assertUndecided(
            rid, reply("Ja", event, raw={"m.new_content": {"body": "Ja"}})
        )
        self.assertUndecided(
            rid,
            reply(
                "Ja",
                event,
                raw={
                    "m.relates_to": {
                        "rel_type": "m.replace",
                        "event_id": "$x",
                        "m.in_reply_to": {"event_id": event},
                    }
                },
            ),
        )
        self.assertUndecided(
            rid,
            reply(
                "Ja",
                event,
                raw={
                    "m.relates_to": {
                        "rel_type": "m.thread",
                        "is_falling_back": True,
                        "m.in_reply_to": {"event_id": event},
                    }
                },
            ),
        )
        self.assertUndecided(rid, reply("Ja", event, raw={"msgtype": "m.notice"}))
        self.assertUndecided(rid, reply("Ja", event, media_urls=["mxc://x/y"]))
        self.assertUndecided(rid, reply("Ja", event, internal=True))

    def test_admission_must_match_what_was_seen(self):
        rid, event = prompt_for(gated(event_args("Zulassung")))
        self.assertUndecided(
            rid,
            reply(
                "Ja", event, admit={"source": {"user_id": STRANGER, "chat_id": ROOM}}
            ),
        )
        self.assertUndecided(
            rid,
            reply(
                "Ja", event, admit={"source": {"user_id": HUGO, "chat_id": OTHER_ROOM}}
            ),
        )
        self.assertUndecided(rid, reply("Ja", event, admit={"text": "Ja, aber"}))
        self.assertUndecided(rid, reply("Ja", event, admit={"platform": "telegram"}))
        self.assertUndecided(
            rid, reply("Ja", event, admit={"message_id": "$never-seen"})
        )

    def test_a_message_hermes_never_admits_decides_nothing(self):
        rid, event = prompt_for(gated(event_args("Nicht zugelassen")))
        source = SessionSource(
            platform=Platform.MATRIX, chat_id=ROOM, chat_type="dm", user_id=HUGO
        )
        plugins.invoke_hook(
            "pre_gateway_dispatch",
            event=MessageEvent(
                text="Ja",
                source=source,
                user_id=HUGO,
                message_id="$unadmitted",
                reply_to_message_id=event,
                raw_message={
                    "msgtype": "m.text",
                    "body": "Ja",
                    "m.relates_to": {"m.in_reply_to": {"event_id": event}},
                },
            ),
            gateway=None,
            session_store=None,
        )
        self.assertEqual(state(rid), "pending")

    def test_expired_replayed_and_duplicate(self):
        rid, event = prompt_for(gated(event_args("Abgelaufen")))
        with sqlite3.connect(DB) as db:
            db.execute(
                "UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, rid)
            )
        self.assertIn("abgelaufen", reply("Ja", event))
        self.assertEqual(gated(event_args("Abgelaufen")).action, "block")

        rid, event = prompt_for(gated(event_args("Doppelt")))
        self.assertIn("einmal freigegeben", reply("Ja", event))
        self.assertIn("bereits", reply("Ja", event))
        self.assertIn("bereits", reply("Nein", event))
        # The same event delivered twice is decided once.
        rid, event = prompt_for(gated(event_args("Zweimal zugestellt")))
        source = SessionSource(
            platform=Platform.MATRIX, chat_id=ROOM, chat_type="dm", user_id=HUGO
        )
        message = MessageEvent(
            text="Ja",
            source=source,
            user_id=HUGO,
            message_id="$dup",
            reply_to_message_id=event,
            raw_message={
                "msgtype": "m.text",
                "body": "Ja",
                "m.relates_to": {"m.in_reply_to": {"event_id": event}},
            },
        )
        plugins.invoke_hook(
            "pre_gateway_dispatch", event=message, gateway=None, session_store=None
        )
        admitted = {
            "session_key": KEY,
            "platform": "matrix",
            "source": source.to_dict(),
            "message_id": "$dup",
            "text": "Ja",
        }
        first = plugins.invoke_hook("post_gateway_admission", **admitted)
        second = plugins.invoke_hook("post_gateway_admission", **admitted)
        self.assertTrue(
            any(isinstance(r, dict) and r.get("action") == "handled" for r in first)
        )
        self.assertFalse(
            any(isinstance(r, dict) and r.get("action") == "handled" for r in second)
        )

    def test_no_resume_into_another_session(self):
        rid, event = prompt_for(gated(event_args("Andere Sitzung")))
        before = len(MATRIX.injected)
        answer = reply(
            "Ja", event, admit={"session_key": "agent:main:matrix:dm:!other"}
        )
        self.assertIn("Noch nicht ausgeführt", answer)
        self.assertEqual(len(MATRIX.injected), before)


class Commands(unittest.TestCase):
    def test_grant_still_works_for_a_prompted_request(self):
        rid, _ = prompt_for(gated(event_args("Per Befehl")))
        from hermes_cli.plugin_command_dispatch import invoke_plugin_command

        answer = invoke_plugin_command(
            COMMANDS["grant"]["handler"],
            rid,
            source=SimpleNamespace(user_id=HUGO),
            session_id="s1",
            session_key=KEY,
            platform="matrix",
        )
        self.assertIn("einmal freigegeben", str(answer))


class Migration(unittest.TestCase):
    def test_an_existing_database_gains_the_prompt_columns(self):
        old = HOME / "old.db"
        with sqlite3.connect(old) as db:
            db.execute(
                """CREATE TABLE approvals (id TEXT PRIMARY KEY, tool TEXT NOT NULL, digest TEXT NOT NULL,
                   summary TEXT NOT NULL, requester TEXT NOT NULL, session_id TEXT, state TEXT NOT NULL,
                   created_at REAL NOT NULL, expires_at REAL NOT NULL, decided_by TEXT, decided_at REAL,
                   consumed_at REAL)"""
            )
            db.execute(
                "INSERT INTO approvals VALUES('abc123','t','d','s','u','',  'pending',0,9e9,NULL,NULL,NULL)"
            )
        store_type = type(CIEL.store)
        store_type(old)
        with sqlite3.connect(old) as db:
            columns = {r[1] for r in db.execute("PRAGMA table_info(approvals)")}
            self.assertLessEqual(
                {"prompt_event", "prompt_room", "prompt_session"}, columns
            )
            self.assertEqual(
                db.execute("SELECT state FROM approvals").fetchone()[0], "pending"
            )


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    sys.exit(not result.wasSuccessful())
