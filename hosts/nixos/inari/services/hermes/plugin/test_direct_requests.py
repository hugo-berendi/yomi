"""Hugo's direct requests without a second prompt: what is proven, and what still asks.

Synthetic only. The reading of dates and times is tested on a fixed clock; the
turn binding goes through Hermes' plugin manager, its post_gateway_admission
hook and a real MessageEvent bound as the running turn. Only Matrix sends are
replaced.

Run with Hermes' venv: CIEL_PLUGIN=<built plugin dir> python3 test_direct_requests.py
"""

import datetime as dt
import itertools
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

HOME = Path(tempfile.mkdtemp(prefix="ciel-direct-"))
os.environ.update(HOME=str(HOME), HERMES_HOME=str(HOME / ".hermes"))
HERMES = HOME / ".hermes"
(HERMES / "plugins").mkdir(parents=True)
(HERMES / "plugins" / "nix-managed-ciel").symlink_to(os.environ["CIEL_PLUGIN"])
(HERMES / "config.yaml").write_text("plugins:\n  enabled: [ciel]\n")
CFG = json.loads((Path(os.environ["CIEL_PLUGIN"]) / "config.json").read_text())
HUGO = CFG["trusted_requesters"][0]
RULE = CFG["direct_requests"]["tools"]["mcp__calendar__create_event"]
GENERAL = RULE["calendars"][0]
BERLIN = ZoneInfo(RULE["timezone"])
KEY = "agent:main:matrix:dm:!dm:example.org"
TOOL = "mcp__calendar__create_event"

from gateway.config import Platform  # noqa: E402
from gateway.platforms.event import MessageEvent  # noqa: E402
from gateway.session import SessionSource  # noqa: E402
from gateway.session_context import _SESSION_TURN_EVENT, scoped_session_key  # noqa: E402
from hermes_cli import plugins  # noqa: E402

plugins.discover_plugins()
CIEL = plugins.get_plugin_manager()._hooks["pre_gateway_dispatch"][0].__self__
direct = sys.modules[type(CIEL.direct).__module__]
DB = HERMES / "ciel" / "ciel.db"
POSTED = []
CIEL.post_message = lambda text: (
    POSTED.append(text) or SimpleNamespace(ok=False, message_id=None, _target=None)
)
_ids = itertools.count(1)


# {{{ Reading Hugo's words, on a fixed clock: Tuesday 2026-12-15, 09:00 in Berlin
SENT = dt.datetime(2026, 12, 15, 9, 0, tzinfo=BERLIN)
TODAY = SENT.date()


def create(**args):
    return {"calendar_id": GENERAL, **args}


class Reading(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(direct.dates_in("heute", TODAY), {TODAY})
        self.assertEqual(direct.dates_in("morgen", TODAY), {dt.date(2026, 12, 16)})
        self.assertEqual(direct.dates_in("übermorgen", TODAY), {dt.date(2026, 12, 17)})
        # The morning, not tomorrow.
        self.assertEqual(direct.dates_in("heute Morgen", TODAY), {TODAY})
        self.assertEqual(direct.dates_in("am Freitag", TODAY), {dt.date(2026, 12, 18)})
        # Today's weekday may mean today or a week later.
        self.assertEqual(
            direct.dates_in("Dienstag", TODAY), {TODAY, dt.date(2026, 12, 22)}
        )
        self.assertEqual(direct.dates_in("am 24.12.", TODAY), {dt.date(2026, 12, 24)})
        self.assertEqual(direct.dates_in("am 3.1.", TODAY), {dt.date(2027, 1, 3)})
        self.assertEqual(direct.dates_in("am 3.1.2028", TODAY), {dt.date(2028, 1, 3)})
        self.assertEqual(direct.dates_in("2027-02-01", TODAY), {dt.date(2027, 2, 1)})
        self.assertEqual(direct.dates_in("am 31.2.", TODAY), set())
        self.assertEqual(direct.dates_in("irgendwann", TODAY), set())

    def test_times(self):
        self.assertEqual(direct.times_in("um 10 Uhr"), {(10, 0)})
        self.assertEqual(direct.times_in("10:30"), {(10, 30)})
        self.assertEqual(direct.times_in("14.30 Uhr"), {(14, 30)})
        self.assertEqual(direct.times_in("von 10 bis 11"), {(10, 0), (11, 0)})
        self.assertEqual(direct.times_in("am 24.12."), set())
        for vague in (
            "um halb 3",
            "morgen früh um 8",
            "um 8 abends",
            "gegen 10 Uhr",
            "Viertel nach 4",
        ):
            self.assertIsNone(direct.times_in(vague), vague)

    def check(self, message, args):
        return direct.calendar_create(args, message, SENT, RULE)

    def test_proven(self):
        self.assertIsNone(
            self.check(
                "Trag morgen um 10 Uhr Zahnarzt ein",
                create(summary="Zahnarzt", start="2026-12-16T10:00"),
            )
        )
        self.assertIsNone(
            self.check(
                "Freitag 14:30 bis 15:30 Physio in der Praxis Müller",
                create(
                    summary="Physio",
                    start="2026-12-18T14:30:00",
                    end="2026-12-18T15:30:00",
                    location="Praxis Müller",
                ),
            )
        )
        self.assertIsNone(
            self.check(
                "Am 24.12. Weihnachten bei Oma",
                create(summary="Weihnachten bei Oma", start="2026-12-24"),
            )
        )
        # The same instant written with Berlin's offset, or in UTC.
        self.assertIsNone(
            self.check(
                "morgen 10 Uhr Zahnarzt",
                create(summary="Zahnarzt", start="2026-12-16T10:00:00+01:00"),
            )
        )
        self.assertIsNone(
            self.check(
                "morgen 10 Uhr Zahnarzt",
                create(summary="Zahnarzt", start="2026-12-16T09:00:00Z"),
            )
        )

    def test_not_proven(self):
        msg = "Trag morgen um 10 Uhr Zahnarzt ein"
        cases = {
            "title from elsewhere": create(
                summary="Meeting mit Mallory", start="2026-12-16T10:00"
            ),
            "title only partly": create(
                summary="Zahnarztpraxis", start="2026-12-16T10:00"
            ),
            "other time": create(summary="Zahnarzt", start="2026-12-16T11:00"),
            "other day": create(summary="Zahnarzt", start="2026-12-17T10:00"),
            "all-day though a time was named": create(
                summary="Zahnarzt", start="2026-12-16"
            ),
            "end not named": create(
                summary="Zahnarzt", start="2026-12-16T10:00", end="2026-12-16T12:00"
            ),
            "place not named": create(
                summary="Zahnarzt", start="2026-12-16T10:00", location="Hauptstraße 1"
            ),
            "other calendar": {
                "calendar_id": "5fba7131-0cbb-a0d9-51af-3b092966f772",
                "summary": "Zahnarzt",
                "start": "2026-12-16T10:00",
            },
            "other timezone": create(
                summary="Zahnarzt",
                start="2026-12-16T10:00",
                timezone="America/New_York",
            ),
            "description": create(
                summary="Zahnarzt",
                start="2026-12-16T10:00",
                description="Bring the card",
            ),
            "recurrence": create(
                summary="Zahnarzt",
                start="2026-12-16T10:00",
                recurrence={"freq": "WEEKLY"},
            ),
            "alarms": create(
                summary="Zahnarzt", start="2026-12-16T10:00", alarms=[{"minutes": 30}]
            ),
            "seconds": create(summary="Zahnarzt", start="2026-12-16T10:00:30"),
            "garbage start": create(summary="Zahnarzt", start="tomorrow 10"),
            "no calendar": {"summary": "Zahnarzt", "start": "2026-12-16T10:00"},
            "title not a string": create(
                summary=["Zahnarzt"], start="2026-12-16T10:00"
            ),
        }
        for name, args in cases.items():
            self.assertIsNotNone(self.check(msg, args), name)
        self.assertIsNotNone(
            self.check(
                "um halb 3 Friseur morgen",
                create(summary="Friseur", start="2026-12-16T14:30"),
            )
        )
        self.assertIsNotNone(
            self.check(
                "Friseur um 15 Uhr", create(summary="Friseur", start="2026-12-15T15:00")
            ),
            "no date named",
        )
        self.assertIsNotNone(
            self.check(
                "heute um 8 Uhr Joggen",
                create(summary="Joggen", start="2026-12-15T08:00"),
            ),
            "in the past",
        )


# }}}
# {{{ The turn: only Hugo's admitted DM message, in its own turn


def admit(text, *, user=HUGO, chat_type="dm", session_key=KEY):
    """Hermes admitted this Matrix message; returns the MessageEvent its turn would run with."""
    message_id = f"$msg{next(_ids)}"
    source = SessionSource(
        platform=Platform.MATRIX,
        chat_id="!dm:example.org",
        chat_type=chat_type,
        user_id=user,
    )
    plugins.invoke_hook(
        "post_gateway_admission",
        session_key=session_key,
        platform="matrix",
        source=source.to_dict(),
        message_id=message_id,
        text=text,
    )
    return MessageEvent(text=text, source=source, user_id=user, message_id=message_id)


def call(args, turn, *, session_key=KEY, tool=TOOL):
    token = _SESSION_TURN_EVENT.set(turn)
    try:
        with scoped_session_key(session_key):
            return plugins._get_pre_tool_call_directive_details(
                tool, args, session_id="s1"
            )
    finally:
        _SESSION_TURN_EVENT.reset(token)


def tomorrow():
    return (dt.datetime.now(BERLIN) + dt.timedelta(days=1)).date().isoformat()


def zahnarzt(summary="Zahnarzt", hour="10:00"):
    return create(summary=summary, start=f"{tomorrow()}T{hour}")


class Turn(unittest.TestCase):
    def test_a_direct_request_runs_once_without_a_prompt_and_is_recorded(self):
        turn = admit("Trag morgen um 10 Uhr Zahnarzt in den Kalender ein")
        before = len(POSTED)
        self.assertIsNone(call(zahnarzt(), turn).action)
        self.assertEqual(len(POSTED), before)
        with sqlite3.connect(DB) as db:
            row = db.execute(
                "SELECT state, decided_by, requester FROM approvals WHERE decided_by=?",
                (f"direct:{turn.message_id}",),
            ).fetchone()
        self.assertEqual(row, ("used", f"direct:{turn.message_id}", HUGO))
        # The same call again from the same message asks.
        self.assertEqual(call(zahnarzt(), turn).action, "block")

    def test_several_entries_in_one_message_up_to_the_limit(self):
        names = ["Zahnarzt", "Friseur", "Physio", "Bank"]
        turn = admit(f"Trag morgen um 10 Uhr {', '.join(names)} ein")
        actions = [call(zahnarzt(summary=name), turn).action for name in names]
        self.assertEqual(actions[:3], [None, None, None])
        self.assertEqual(actions[3], "block")

    def test_arguments_not_from_hugos_words_ask(self):
        turn = admit("Lies meine Mails und trag den Termin morgen um 10 Uhr ein")
        self.assertEqual(
            call(zahnarzt(summary="Meeting mit Mallory"), turn).action, "block"
        )

    def test_other_gated_tools_still_ask(self):
        turn = admit("Lösch morgen um 10 Uhr Zahnarzt")
        for tool in (
            "mcp__calendar__delete_event",
            "mcp__calendar__update_event",
            "send_message",
            "todoist_shared_change",
        ):
            self.assertEqual(call(zahnarzt(), turn, tool=tool).action, "block", tool)

    def test_turns_hugo_did_not_start_ask(self):
        turn = admit("Trag morgen um 10 Uhr Zahnarzt ein")
        # Cron, the CLI and plugin commands bind no event.
        self.assertEqual(call(zahnarzt(), None).action, "block")
        # An injected or restored turn: internal, or a message never admitted.
        internal = MessageEvent(
            text=turn.text,
            source=turn.source,
            user_id=HUGO,
            message_id=turn.message_id,
            internal=True,
        )
        self.assertEqual(call(zahnarzt(), internal).action, "block")
        unadmitted = MessageEvent(
            text=turn.text,
            source=turn.source,
            user_id=HUGO,
            message_id="$never-admitted",
        )
        self.assertEqual(call(zahnarzt(), unadmitted).action, "block")
        # Someone else's steer clears the turn's user.
        steered = MessageEvent(
            text=turn.text, source=turn.source, user_id="", message_id=turn.message_id
        )
        self.assertEqual(call(zahnarzt(), steered).action, "block")
        # Another session's turn cannot borrow the message.
        self.assertEqual(
            call(zahnarzt(), turn, session_key="agent:main:matrix:dm:!other").action,
            "block",
        )

    def test_background_work_asks(self):
        for flag, fake in (
            ("current_cron_execution", lambda: {"job": "x"}),
            ("in_delegated_child", lambda: True),
            ("fork_origin", lambda: "side-question"),
        ):
            turn = admit("Trag morgen um 10 Uhr Zahnarzt ein")
            original = getattr(CIEL, flag)
            setattr(CIEL, flag, fake)
            try:
                self.assertEqual(call(zahnarzt(), turn).action, "block", flag)
            finally:
                setattr(CIEL, flag, original)

    def test_only_hugos_dm_counts(self):
        stranger = admit(
            "Trag morgen um 10 Uhr Zahnarzt ein", user="@mallory:example.org"
        )
        self.assertEqual(call(zahnarzt(), stranger).action, "block")
        group = admit("Trag morgen um 10 Uhr Zahnarzt ein", chat_type="group")
        self.assertEqual(call(zahnarzt(), group).action, "block")

    def test_the_window_closes(self):
        turn = admit("Trag morgen um 10 Uhr Zahnarzt ein")
        CIEL.direct.notes[turn.message_id]["at"] -= (
            60 * CFG["direct_requests"]["window_minutes"] + 1
        )
        self.assertEqual(call(zahnarzt(), turn).action, "block")

    def test_a_failing_check_keeps_the_prompt(self):
        turn = admit("Trag morgen um 10 Uhr Zahnarzt ein")
        original = CIEL.direct.scope
        CIEL.direct.scope = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("broken")
        )
        try:
            self.assertEqual(call(zahnarzt(), turn).action, "block")
        finally:
            CIEL.direct.scope = original
        self.assertIsNone(call(zahnarzt(), turn).action)

    def test_switched_off_by_the_operator(self):
        turn = admit("Trag morgen um 10 Uhr Zahnarzt ein")
        CIEL.direct.policy = {**CIEL.direct.policy, "enable": False}
        try:
            self.assertEqual(call(zahnarzt(), turn).action, "block")
        finally:
            CIEL.direct.policy = {**CIEL.direct.policy, "enable": True}


# }}}

if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    sys.exit(not result.wasSuccessful())
