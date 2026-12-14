import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(
    os.environ.get(
        "N8N_EXECUTION_MONITOR",
        Path(__file__).parents[1]
        / "hosts/nixos/inari/services/n8n/execution-monitor.py",
    )
)
spec = importlib.util.spec_from_file_location("execution_monitor", SCRIPT)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class ExecutionMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "db.sqlite"
        db = sqlite3.connect(self.path)
        db.executescript("""
          CREATE TABLE workflow_entity (
            id TEXT PRIMARY KEY, name TEXT, active BOOLEAN, settings TEXT
          );
          CREATE TABLE execution_entity (
            id INTEGER PRIMARY KEY, workflowId TEXT, finished BOOLEAN, mode TEXT,
            status TEXT, createdAt TEXT, stoppedAt TEXT, deletedAt TEXT
          );
        """)
        self.db = db

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def workflow(self, ident, name, active=1, settings=None):
        self.db.execute(
            "INSERT INTO workflow_entity VALUES (?, ?, ?, ?)",
            (ident, name, active, settings and json.dumps(settings)),
        )

    def execution(
        self,
        ident,
        workflow,
        status,
        *,
        finished=1,
        mode="trigger",
        deleted=None,
        stopped=None,
    ):
        self.db.execute(
            "INSERT INTO execution_entity VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ident,
                workflow,
                finished,
                mode,
                status,
                str(ident),
                stopped or (str(ident) if status != "running" else None),
                deleted,
            ),
        )

    def events(self):
        self.db.commit()
        return monitor.collect_events(str(self.path), "https://n8n.example/")

    def test_only_latest_active_scheduled_terminal_failure_emits_generic_event(self):
        self.workflow("broken", "Payment workflow")
        self.workflow("inactive", "Inactive", active=0)
        self.workflow("manual", "Manual only")
        self.execution(1, "broken", "error", finished=0)
        self.execution(2, "broken", "success")
        self.execution(3, "broken", "error")
        self.execution(4, "inactive", "error")
        self.execution(5, "manual", "error", mode="manual")
        events = self.events()
        self.assertEqual(len(events), 2)
        deactivated = next(e for e in events if e["fingerprint"] == "workflow:inactive")
        self.assertTrue(
            deactivated["resolved"], "a deactivated workflow closes its alert"
        )
        events = [e for e in events if e is not deactivated]
        self.assertEqual(events[0]["fingerprint"], "workflow:broken")
        self.assertEqual(events[0]["severity"], "warning")
        self.assertFalse(events[0]["resolved"])
        self.assertIn("Payment workflow", events[0]["title"] + events[0]["message"])
        self.assertNotIn("error", json.dumps(events[0]).lower())

    NOW = datetime(2026, 10, 26, 10, tzinfo=timezone.utc)
    NO_SUCCESS = {"saveDataSuccessExecution": "none"}

    def unsaved_events(self):
        self.db.commit()
        return monitor.collect_events(
            str(self.path), "https://n8n.example/", now=self.NOW
        )

    def test_failure_of_workflow_without_saved_successes_is_an_event(self):
        # n8n stores no successful runs for these, so the last error stays
        # the newest execution forever and says nothing about the present.
        self.workflow("mail", "Mail sorter", settings=self.NO_SUCCESS)
        self.execution(1, "mail", "error", stopped="2026-10-26 09:00:00.000")
        self.execution(2, "mail", "error", stopped="2026-10-26 09:55:00.000")
        clear, failure = self.unsaved_events()
        self.assertEqual(clear["fingerprint"], "workflow:mail")
        self.assertTrue(clear["resolved"], "any earlier stateful alert closes")
        self.assertEqual(failure["fingerprint"], "workflow:mail:execution:2")
        self.assertTrue(failure["event"], "one notice per failed run, no reminders")
        self.assertFalse(failure["resolved"])
        self.assertIn("Mail sorter", failure["title"])
        self.assertNotIn("error", json.dumps(failure).lower())
        self.assertEqual(
            self.unsaved_events(), [clear, failure], "same fingerprint every run"
        )

    def test_old_failure_of_workflow_without_saved_successes_is_not_repeated(self):
        self.workflow("weekly", "Weekly report", settings=self.NO_SUCCESS)
        self.execution(1, "weekly", "error", stopped="2026-10-24 09:00:00.000")
        (event,) = self.unsaved_events()
        self.assertEqual(event["fingerprint"], "workflow:weekly")
        self.assertTrue(event["resolved"])

    def test_deactivated_workflow_without_saved_successes_still_closes(self):
        self.workflow("off", "Paused sorter", active=0, settings=self.NO_SUCCESS)
        self.execution(1, "off", "error", stopped="2026-10-26 09:55:00.000")
        (event,) = self.unsaved_events()
        self.assertEqual(event["fingerprint"], "workflow:off")
        self.assertTrue(event["resolved"])

    def test_workflow_saving_successes_keeps_state_alert(self):
        self.workflow("kept", "Backup check", settings={"timezone": "Europe/Berlin"})
        self.execution(1, "kept", "error", stopped="2026-10-20 09:00:00.000")
        (event,) = self.unsaved_events()
        self.assertEqual(event["fingerprint"], "workflow:kept")
        self.assertFalse(event["resolved"])
        self.assertNotIn("event", event)

    def test_inactive_workflow_without_failure_emits_nothing(self):
        self.workflow("paused", "Paused", active=0)
        self.execution(1, "paused", "success")
        self.assertEqual(self.events(), [])

    def test_success_after_failure_emits_recovery(self):
        self.workflow("recover", "Scheduled job")
        self.execution(1, "recover", "error", finished=0)
        self.execution(2, "recover", "success")
        (event,) = self.events()
        self.assertTrue(event["resolved"])
        self.assertEqual(event["fingerprint"], "workflow:recover")

    def test_newer_running_execution_does_not_hide_failure(self):
        self.workflow("running", "Slow job")
        self.execution(1, "running", "error", finished=0)
        self.execution(2, "running", "running", finished=0)
        (event,) = self.events()
        self.assertFalse(event["resolved"])

    def test_cli_posts_heartbeat_when_there_are_no_executions(self):
        self.db.commit()
        sent = []
        monitor.post_event = lambda url, event: sent.append((url, event))
        args = [
            "--database",
            str(self.path),
            "--webhook",
            "http://router",
            "--editor-url",
            "https://n8n.example/",
            "--state",
            str(self.path.with_name("receipt.json")),
        ]
        self.assertEqual(monitor.main(args), 0)
        self.assertEqual(
            [event["fingerprint"] for _, event in sent], ["monitor:heartbeat"]
        )
        self.assertTrue(sent[0][1]["resolved"])

    def test_cli_posts_generic_event_and_returns_failure_for_router_error(self):
        self.workflow("posted", "Safe title")
        self.execution(1, "posted", "error", finished=0)
        self.db.commit()
        sent = []
        monitor.post_event = lambda url, event: sent.append((url, event))
        args = [
            "--database",
            str(self.path),
            "--webhook",
            "http://router",
            "--editor-url",
            "https://n8n.example/",
            "--state",
            str(self.path.with_name("receipt.json")),
        ]
        self.assertEqual(monitor.main(args), 0)
        self.assertEqual(sent[0][0], "http://router")
        self.assertEqual(sent[0][1]["fingerprint"], "monitor:heartbeat")
        self.assertEqual(sent[1][1]["fingerprint"], "workflow:posted")
        self.assertNotIn("stack", json.dumps(sent[1][1]))
        monitor.post_event = lambda _url, _event: (_ for _ in ()).throw(
            OSError("private detail")
        )
        self.assertEqual(monitor.main(args), 1)

    def failing_args(self, state):
        return [
            "--database",
            str(self.path.with_name("missing.db")),
            "--webhook",
            "http://router",
            "--editor-url",
            "https://n8n.example/",
            "--state",
            str(state),
        ]

    NTFY_ENV = {
        "NTFY_URL": "https://ntfy.example",
        "NTFY_TOPIC": "ops",
        "NTFY_TOKEN": "secret-token",
    }

    def test_router_failure_alerts_on_third_consecutive_failure_once_per_24_hours(
        self,
    ):
        state = self.path.with_name("receipt.json")
        sent = []
        monitor.post_ntfy = lambda *args: sent.append(args)
        args = self.failing_args(state)
        with (
            patch.dict("os.environ", self.NTFY_ENV),
            patch.object(
                monitor,
                "utcnow",
                return_value=datetime(2026, 10, 26, 10, tzinfo=timezone.utc),
            ),
        ):
            self.assertEqual(monitor.main(args), 1)
            self.assertEqual(monitor.main(args), 1)
            self.assertEqual(
                sent, [], "one or two failures (an n8n restart) stay quiet"
            )
            self.assertEqual(monitor.main(args), 1)
            self.assertEqual(len(sent), 1)
            self.assertEqual(monitor.main(args), 1)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][3], "[CRIT] n8n monitoring unavailable")
        self.assertEqual(sent[0][5], 5)
        self.assertEqual(sent[0][2], "secret-token")
        self.assertTrue(state.exists())

    def test_retired_fallback_leaves_router_outages_to_the_watchdog(self):
        state = self.path.with_name("receipt.json")
        sent = []
        monitor.post_ntfy = lambda *args: sent.append(args)
        args = self.failing_args(state)
        with patch.dict(
            "os.environ", {**self.NTFY_ENV, "DIRECT_NTFY_FALLBACK": "false"}
        ):
            for _ in range(4):
                self.assertEqual(monitor.main(args), 1)
        self.assertEqual(sent, [], "the watchdog owns the direct push")
        self.assertEqual(
            json.loads(state.read_text())["failures"], 4, "streak still counted"
        )

    def test_retired_fallback_reports_database_failure_to_the_router(self):
        state = self.path.with_name("receipt.json")
        posted = []
        monitor.post_event = lambda _url, event: posted.append(event)
        monitor.post_ntfy = lambda *args: self.fail("no direct push")
        with patch.dict(
            "os.environ", {**self.NTFY_ENV, "DIRECT_NTFY_FALLBACK": "false"}
        ):
            for _ in range(3):
                self.assertEqual(monitor.main(self.failing_args(state)), 1)
            self.db.commit()
            good = self.failing_args(state)
            good[1] = str(self.path)
            self.assertEqual(monitor.main(good), 0)
        outages = [e for e in posted if e["fingerprint"] == "monitor:unavailable"]
        self.assertEqual([e["resolved"] for e in outages], [False, True])
        self.assertEqual(
            sum(e["fingerprint"] == "monitor:heartbeat" for e in posted), 1
        )

    def test_recovery_after_unnotified_outage_sends_nothing_and_resets_count(self):
        state = self.path.with_name("receipt.json")
        self.workflow("healthy", "Healthy workflow")
        self.execution(1, "healthy", "success")
        self.db.commit()
        sent = []
        monitor.post_event = lambda *_args: None
        monitor.post_ntfy = lambda *args: sent.append(args)
        now = patch.object(
            monitor,
            "utcnow",
            return_value=datetime(2026, 10, 26, 10, tzinfo=timezone.utc),
        )
        good = [
            "--database",
            str(self.path),
            "--webhook",
            "http://router",
            "--editor-url",
            "https://n8n.example/",
            "--state",
            str(state),
        ]
        with patch.dict("os.environ", self.NTFY_ENV), now:
            for _ in range(2):
                self.assertEqual(monitor.main(self.failing_args(state)), 1)
            self.assertEqual(monitor.main(good), 0)
            self.assertFalse(state.exists())
            self.assertEqual(monitor.main(self.failing_args(state)), 1)
            self.assertEqual(monitor.main(self.failing_args(state)), 1)
        self.assertEqual(
            sent, [], "a recovered blip never notifies, and the streak restarts"
        )

    def test_recovery_is_held_at_night_then_sent_and_receipt_cleared(self):
        state = self.path.with_name("receipt.json")
        state.write_text(json.dumps({"unavailable": True, "last_failure_sent": 0}))
        self.workflow("healthy", "Healthy workflow")
        self.execution(1, "healthy", "success")
        self.db.commit()
        sent = []
        monitor.post_event = lambda *_args: None
        monitor.post_ntfy = lambda *args: sent.append(args)
        args = [
            "--database",
            str(self.path),
            "--webhook",
            "http://router",
            "--editor-url",
            "https://n8n.example/",
            "--state",
            str(state),
        ]
        env = {
            "NTFY_URL": "https://ntfy.example",
            "NTFY_TOPIC": "ops",
            "NTFY_TOKEN": "secret-token",
        }
        with (
            patch.dict("os.environ", env),
            patch.object(
                monitor,
                "utcnow",
                return_value=datetime(2026, 10, 26, 2, tzinfo=timezone.utc),
            ),
        ):
            self.assertEqual(monitor.main(args), 0)
        self.assertEqual(sent, [])
        with (
            patch.dict("os.environ", env),
            patch.object(
                monitor,
                "utcnow",
                return_value=datetime(2026, 10, 26, 10, tzinfo=timezone.utc),
            ),
        ):
            self.assertEqual(monitor.main(args), 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][3], "n8n monitoring recovered")
        self.assertEqual(sent[0][5], 3)
        self.assertFalse(state.exists())

    def test_query_is_read_only(self):
        self.workflow("ro", "Readonly")
        self.execution(1, "ro", "error")
        self.db.commit()
        self.events()
        with self.assertRaises(sqlite3.OperationalError):
            sqlite3.connect(f"file:{self.path}?mode=ro", uri=True).execute(
                "INSERT INTO workflow_entity VALUES ('x', 'x', 1)"
            )


if __name__ == "__main__":
    unittest.main()
