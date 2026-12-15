"""Unit tests for the pure cross-check rules (python3 test_crosscheck_rules.py)."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import crosscheck_rules as r  # noqa: E402

TZ = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)


def ics(uid, start, end, method="REQUEST", seq=0, status="", tzid="Europe/Berlin"):
    return (
        f"BEGIN:VCALENDAR\r\nMETHOD:{method}\r\nBEGIN:VEVENT\r\nUID:{uid}\r\n"
        f"SUMMARY:Elternabend Klasse\r\n 10b\r\nSEQUENCE:{seq}\r\n"
        f"DTSTART;TZID={tzid}:{start}\r\nDTEND;TZID={tzid}:{end}\r\n"
        + (f"STATUS:{status}\r\n" if status else "")
        + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def cal(uid, start, end, calendar="general", summary="Elternabend Klasse 10b", **kw):
    return r.Event(
        uid,
        summary,
        start,
        end,
        source=f"cal:{calendar}/{uid}",
        calendar=calendar,
        **kw,
    )


def berlin(*args):
    return datetime(*args, tzinfo=TZ)


class Ics(unittest.TestCase):
    def test_folding_and_tz(self):
        (ev,) = r.parse_events(ics("a", "20261217T190000", "20261217T200000"), TZ, "m")
        self.assertEqual(ev.summary, "Elternabend Klasse10b")
        self.assertEqual(ev.start, berlin(2026, 12, 17, 19))
        self.assertEqual(ev.method, "REQUEST")

    def test_windows_tzid_is_flagged(self):
        (ev,) = r.parse_events(
            ics(
                "a",
                "20261217T190000",
                "20261217T200000",
                tzid="W. Europe Standard Time",
            ),
            TZ,
        )
        self.assertTrue(ev.tz_uncertain)
        self.assertEqual(ev.start.utcoffset(), timedelta(hours=1))

    def test_utc_and_all_day(self):
        text = (
            "BEGIN:VEVENT\nUID:x\nDTSTART:20261217T180000Z\nDTEND:20261217T190000Z\n"
            "END:VEVENT\nBEGIN:VEVENT\nUID:y\nDTSTART;VALUE=DATE:20261218\nEND:VEVENT\n"
        )
        x, y = r.parse_events(text, TZ)
        self.assertEqual(x.start.astimezone(TZ).hour, 19)
        self.assertTrue(y.all_day)
        self.assertEqual(y.end - y.start, timedelta(days=1))


class Invites(unittest.TestCase):
    def test_moved_appointment(self):
        inv = r.parse_events(
            ics("a", "20261218T190000", "20261218T200000", seq=2),
            TZ,
            "mail:INBOX#uid=7",
        )
        calendar = [
            cal("a", berlin(2026, 12, 17, 19), berlin(2026, 12, 17, 20), sequence=1)
        ]
        (f,) = r.check_invites(inv, calendar, TZ, NOW)
        self.assertEqual((f.kind, f.confidence), ("appointment-changed", "high"))
        self.assertIn("Fri 2026-12-18 19:00 CET", f.summary)
        self.assertEqual(f.refs, ["mail:INBOX#uid=7", "cal:general/a"])

    def test_older_invite_is_ignored(self):
        inv = r.parse_events(ics("a", "20261218T190000", "20261218T200000", seq=0), TZ)
        calendar = [
            cal("a", berlin(2026, 12, 17, 19), berlin(2026, 12, 17, 20), sequence=3)
        ]
        self.assertEqual(r.check_invites(inv, calendar, TZ, NOW), [])

    def test_cancel_still_present(self):
        inv = r.parse_events(
            ics("a", "20261217T190000", "20261217T200000", method="CANCEL"), TZ, "m"
        )
        calendar = [cal("a", berlin(2026, 12, 17, 19), berlin(2026, 12, 17, 20))]
        (f,) = r.check_invites(inv, calendar, TZ, NOW)
        self.assertEqual(f.kind, "cancelled-still-in-calendar")

    def test_matching_and_past_invites_are_silent(self):
        ok = r.parse_events(ics("a", "20261217T190000", "20261217T200000"), TZ)
        past = r.parse_events(ics("b", "20261201T190000", "20261201T200000"), TZ)
        calendar = [cal("a", berlin(2026, 12, 17, 19), berlin(2026, 12, 17, 20))]
        self.assertEqual(r.check_invites(ok + past, calendar, TZ, NOW), [])

    def test_unknown_invite(self):
        inv = r.parse_events(ics("n", "20261217T190000", "20261217T200000"), TZ, "m")
        (f,) = r.check_invites(inv, [], TZ, NOW)
        self.assertEqual(f.kind, "invite-not-in-calendar")


class Conflicts(unittest.TestCase):
    def test_school_vs_scouts(self):
        events = [
            cal(
                "l1",
                berlin(2026, 12, 16, 13),
                berlin(2026, 12, 16, 14, 30),
                "school",
                "Mathe",
            ),
            cal(
                "s1",
                berlin(2026, 12, 16, 14),
                berlin(2026, 12, 16, 16),
                "scouts",
                "Gruppenstunde",
            ),
        ]
        (f,) = r.check_conflicts(events, TZ, NOW)
        self.assertEqual((f.kind, f.confidence), ("conflict", "high"))
        self.assertIn("30 min", f.summary)

    def test_ignores_back_to_back_cancelled_and_timetable_blocks(self):
        events = [
            cal(
                "l1",
                berlin(2026, 12, 16, 8),
                berlin(2026, 12, 16, 9),
                "school",
                "Mathe",
            ),
            cal(
                "l2",
                berlin(2026, 12, 16, 8, 30),
                berlin(2026, 12, 16, 9, 30),
                "school",
                "Bio",
            ),
            cal("x", berlin(2026, 12, 16, 9, 30), berlin(2026, 12, 16, 10), "general"),
            cal(
                "c",
                berlin(2026, 12, 16, 9),
                berlin(2026, 12, 16, 10),
                "work",
                status="CANCELLED",
            ),
            cal(
                "t",
                berlin(2026, 12, 16, 9),
                berlin(2026, 12, 16, 10),
                "work",
                transparent=True,
            ),
        ]
        self.assertEqual(r.check_conflicts(events, TZ, NOW), [])


class Mentions(unittest.TestCase):
    def test_keyword_and_date_on_event_day(self):
        mails = [
            {
                "ref": "mail:Folders/Schule#uid=3",
                "subject": "Mathe Klausur verschoben",
                "text": "Die Klausur am 17.12. wird verschoben.",
            }
        ]
        events = [
            cal(
                "k",
                berlin(2026, 12, 17, 8),
                berlin(2026, 12, 17, 9),
                "school",
                "Mathe Klausur",
            )
        ]
        (f,) = r.check_change_mentions(mails, events, TZ, NOW, timedelta(days=14))
        self.assertEqual((f.kind, f.confidence), ("possible-change", "medium"))
        self.assertTrue(f.notes)

    def test_no_keyword_or_no_event_is_silent(self):
        events = [cal("k", berlin(2026, 12, 17, 8), berlin(2026, 12, 17, 9))]
        mails = [
            {"ref": "m1", "subject": "Hallo", "text": "Treffen am 17.12."},
            {"ref": "m2", "subject": "abgesagt", "text": "am 19.12."},
        ]
        self.assertEqual(
            r.check_change_mentions(mails, events, TZ, NOW, timedelta(days=14)), []
        )


class Replies(unittest.TestCase):
    def mail(self, **kw):
        base = {
            "ref": "mail:Labels/Action#uid=9",
            "from": "Frau Muster <muster@schule.example>",
            "subject": "Rückmeldung Praktikum",
            "date": NOW - timedelta(days=5),
            "message_id": "<abc@schule.example>",
        }
        return base | kw

    def test_outstanding(self):
        (f,) = r.check_replies([self.mail()], set(), NOW, timedelta(days=3))
        self.assertEqual(f.kind, "reply-outstanding")

    def test_answered_recent_or_automated(self):
        mails = [
            self.mail(answered=True),
            self.mail(message_id="<x>"),
            self.mail(date=NOW - timedelta(days=1)),
            self.mail(**{"from": "noreply@shop.example"}),
            self.mail(list=True),
        ]
        self.assertEqual(r.check_replies(mails, {"<x>"}, NOW, timedelta(days=3)), [])


class Commitments(unittest.TestCase):
    def test_due_and_overdue(self):
        items = [
            {
                "ref": "kanban:t_1",
                "title": "Formular abgeben",
                "due": NOW + timedelta(hours=5),
            },
            {
                "ref": "kanban:t_2",
                "title": "Antwort an Stamm",
                "due": NOW - timedelta(hours=2),
            },
            {"ref": "kanban:t_3", "title": "Später", "due": NOW + timedelta(days=9)},
            {"ref": "kanban:t_4", "title": "Erledigt", "due": NOW, "done": True},
        ]
        kinds = [
            f.kind for f in r.check_commitments(items, TZ, NOW, timedelta(hours=48))
        ]
        self.assertEqual(kinds, ["commitment-due", "commitment-overdue"])


if __name__ == "__main__":
    unittest.main()
