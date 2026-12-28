import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

FEEDBACK_PATH = Path(
    os.environ.get(
        "AI_FEEDBACK", Path(__file__).parents[1] / "scripts/ops/ai-feedback.py"
    )
)
SPEC = importlib.util.spec_from_file_location("ai_feedback", FEEDBACK_PATH)
feedback = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(feedback)


class FeedbackTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "history.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_threads (
                thread_id TEXT PRIMARY KEY, deleted_at TEXT, payload_json TEXT
            );
            CREATE TABLE orchestration_v2_projection_turn_items (
                thread_id TEXT, ordinal INTEGER, type TEXT, status TEXT,
                payload_json TEXT, updated_at TEXT, provider_turn_id TEXT, run_id TEXT
            );
            CREATE TABLE orchestration_v2_projection_provider_turns (
                provider_turn_id TEXT, thread_id TEXT, status TEXT,
                started_at TEXT, completed_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_runtime_requests (
                runtime_request_id TEXT, thread_id TEXT, provider_turn_id TEXT,
                kind TEXT, status TEXT, created_at TEXT, resolved_at TEXT
            );
            INSERT INTO orchestration_v2_projection_threads (thread_id, deleted_at) VALUES
                ('private-thread-current', NULL), ('private-thread-prior', NULL),
                ('deleted-thread', '2026-12-25');
        """)
        self.ordinal = 0

    def item(
        self,
        thread,
        kind,
        payload,
        status="completed",
        day="2026-12-22",
        turn=None,
        run=None,
    ):
        self.ordinal += 1
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_turn_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (thread, self.ordinal, kind, status, json.dumps(payload), day, turn, run),
        )

    def assistant(self, thread, text="Done.", day="2026-12-22", turn=None):
        self.item(thread, "assistant_message", {"text": text}, day=day, turn=turn)

    def candidate(self, thread, text, day="2026-12-22"):
        self.item(thread, "user_message", {"createdBy": "user", "text": text}, day=day)

    def build(self):
        self.db.commit()
        return feedback.build_report(
            self.db,
            days=7,
            until=datetime(2026, 12, 26, tzinfo=timezone.utc),
        )

    def test_correction_categories_use_preceding_evidence_and_never_export_it(self):
        self.assistant("private-thread-current")
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {
                "toolName": "mcp__filesystem__read_file",
                "input": {"path": "/private/project.nix"},
            },
        )
        self.candidate("private-thread-current", "Wrong repo; use the other project")

        self.assistant("private-thread-current")
        self.item(
            "private-thread-current",
            "command_execution",
            {"input": "pytest tests/test_private.py"},
            "failed",
        )
        self.candidate("private-thread-current", "This still fails")

        self.assistant("private-thread-current")
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {"toolName": "mcp__t3_code__t3_memory_list"},
        )
        self.candidate(
            "private-thread-current", "I asked you to review the saved memory"
        )

        self.assistant("private-thread-current")
        self.candidate("private-thread-current", "continue")

        report = self.build()
        self.assertEqual(
            {item["category"]: item["count"] for item in report["corrections"]},
            {
                "project knowledge": 1,
                "regression test": 1,
                "verification/workflow": 1,
                "memory review": 1,
            },
        )
        serialized = json.dumps(report)
        for secret in (
            "private-thread",
            "/private/project.nix",
            "private.py",
            "mcp__filesystem",
        ):
            self.assertNotIn(secret, serialized)
        self.assertEqual(set(report), {"metrics", "corrections", "history", "outcomes"})
        self.assertIsNone(report["outcomes"])
        self.assertEqual(report["history"], {"current": None, "prior": None})
        for metric in report["metrics"]:
            self.assertEqual(set(metric), {"label", "value", "unit", "note"})

    def test_metrics_compare_windows_and_report_retries_reads_approvals_and_proxy(self):
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {"toolName": "mcp__filesystem__read_file", "input": {"path": "x"}},
            "failed",
            "2026-12-22T10:00:00.000Z",
        )
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {"toolName": "mcp__filesystem__read_file", "input": {"path": "x"}},
            "completed",
            "2026-12-22T10:01:00.000Z",
        )
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {"toolName": "mcp__filesystem__read_file", "input": {"path": "x"}},
            "completed",
            "2026-12-22T10:02:00.000Z",
        )
        self.item(
            "private-thread-current",
            "approval_request",
            {
                "startedAt": "2026-12-22T10:00:00.000Z",
                "completedAt": "2026-12-22T10:00:30.000Z",
            },
            day="2026-12-22T10:00:30.000Z",
        )
        self.item(
            "private-thread-prior",
            "command_execution",
            {"input": "make test"},
            "failed",
            "2026-12-15T10:00:00.000Z",
        )
        self.item(
            "private-thread-prior",
            "approval_request",
            {
                "startedAt": "2026-12-15T10:00:00.000Z",
                "completedAt": "2026-12-15T10:01:00.000Z",
            },
            day="2026-12-15T10:01:00.000Z",
        )
        self.db.executemany(
            "INSERT INTO orchestration_v2_projection_provider_turns VALUES (?, ?, ?, ?, ?)",
            [
                (
                    "turn-clean",
                    "private-thread-current",
                    "completed",
                    "2026-12-22T11:00:00Z",
                    "2026-12-22T11:01:00Z",
                ),
                (
                    "turn-intervened",
                    "private-thread-current",
                    "completed",
                    "2026-12-22T11:02:00Z",
                    "2026-12-22T11:03:00Z",
                ),
                (
                    "turn-old",
                    "private-thread-prior",
                    "completed",
                    "2026-12-15T11:00:00Z",
                    "2026-12-15T11:01:00Z",
                ),
            ],
        )
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_runtime_requests VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "private-request",
                "private-thread-current",
                "turn-intervened",
                "user_input",
                "resolved",
                "2026-12-22T11:02:30Z",
                "2026-12-22T11:03:00Z",
            ),
        )

        report = self.build()
        metrics = {entry["label"]: entry for entry in report["metrics"]}
        self.assertEqual(metrics["Tool failures"]["value"], 1)
        self.assertEqual(metrics["Tool failures vs prior period"]["value"], 0)
        self.assertEqual(metrics["Tool retries"]["value"], 1)
        self.assertEqual(metrics["Repeated reads"]["value"], 1)
        self.assertEqual(metrics["Average approval duration"]["value"], 30)
        self.assertEqual(
            metrics["Average approval duration vs prior period"]["value"], -30
        )
        self.assertEqual(metrics["Intervention-free completion proxy"]["value"], 1)
        self.assertEqual(
            metrics["Intervention-free completion proxy vs prior period"]["value"], 0
        )

    def test_report_reads_the_item_table_once_and_copies_no_payloads(self):
        self.outcome_tables()
        # The indexes T3 has. None of them covers updated_at.
        self.db.executescript("""
            CREATE INDEX items_thread ON orchestration_v2_projection_turn_items
                (thread_id, ordinal);
            CREATE INDEX items_run ON orchestration_v2_projection_turn_items
                (run_id, ordinal);
            CREATE INDEX items_user ON orchestration_v2_projection_turn_items
                (thread_id, ordinal) WHERE type = 'user_message';
        """)
        self.request("private-thread-current", "Build it")
        self.request("private-thread-current", "continue")
        self.db.commit()

        statements = []
        self.db.set_trace_callback(statements.append)
        self.build()
        self.db.set_trace_callback(None)
        create = "CREATE TEMP TABLE feedback_window AS"
        queries = [sql.replace(create, "").strip() for sql in statements]
        scans = [
            sql
            for sql in queries
            if sql.startswith("SELECT")
            and any(
                row[3] == "SCAN i"
                for row in self.db.execute(f"EXPLAIN QUERY PLAN {sql}")
            )
        ]
        self.assertEqual(len(scans), 1, scans)
        columns = self.db.execute("SELECT * FROM temp.feedback_window").description
        self.assertEqual(
            {column[0] for column in columns},
            {"item", "thread_id", "ordinal", "type", "status", "updated_at"},
        )

        for sql in statements:
            if "ORDER BY w.thread_id" in sql:
                plan = self.db.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
                self.assertFalse(any("TEMP B-TREE" in row[3] for row in plan), plan)

    def test_audit_reads_one_snapshot_while_items_change(self):
        self.db.commit()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.item("private-thread-current", "dynamic_tool", {"input": "original"})
        self.db.commit()
        index = feedback.index_window

        def concurrent_write(reader, start, end):
            index(reader, start, end)
            self.db.execute("DELETE FROM orchestration_v2_projection_turn_items")
            self.item("deleted-thread", "dynamic_tool", {"input": "replacement"})
            self.db.commit()
            rows = list(feedback.tool_calls(reader, start, end))
            self.assertEqual([row[-1] for row in rows], ["original"])

        with patch.object(feedback, "index_window", concurrent_write):
            feedback.audit(self.path, 7, datetime(2026, 12, 26, tzinfo=timezone.utc))

    def test_window_bounds_deleted_threads_and_later_reports(self):
        def fail(thread, day):
            self.item(thread, "command_execution", {"input": "x"}, "failed", day)

        def failures():
            metrics = {m["label"]: m["value"] for m in self.build()["metrics"]}
            current = metrics["Tool failures"]
            return current, current - metrics["Tool failures vs prior period"]

        fail("private-thread-current", "2026-12-19T00:00:00.000Z")  # current start
        fail("private-thread-current", "2026-12-26T00:00:00.000Z")  # end, excluded
        fail("private-thread-current", "2026-12-12T00:00:00.000Z")  # prior start
        fail("private-thread-current", "2026-12-11T23:59:59.999Z")  # too old
        fail("deleted-thread", "2026-12-22T00:00:00.000Z")
        self.assertEqual(failures(), (1, 1))
        # A second report on the same connection must not reuse the first window.
        fail("private-thread-current", "2026-12-22T00:00:00.000Z")
        self.assertEqual(failures(), (2, 1))

    def test_worker_metrics_aggregate_delegations_without_exporting_briefs(self):
        private_brief = "Review private project implementation at /secret/path"
        for _ in range(3):
            self.item(
                "private-thread-current",
                "dynamic_tool",
                {
                    "toolName": "mcp__t3_code_direct__delegate_task",
                    "input": {"task": private_brief},
                },
            )
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {
                "toolName": "mcp__t3_code_direct__delegate_task",
                "input": {"task": "Inspect unrelated worker implementation"},
            },
        )
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {
                "toolName": "mcp__filesystem__read_file",
                "input": {"task": private_brief},
            },
        )
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {
                "toolName": "mcp__t3_code_direct__delegate_task",
                "input": {"task": "Review secret follow-up"},
            },
            "failed",
        )

        report = self.build()
        metrics = {entry["label"]: entry for entry in report["metrics"]}
        self.assertEqual(metrics["Repeated worker briefs"]["value"], 1)
        self.assertEqual(metrics["Review rounds beyond two"]["value"], 1)
        self.assertIsNone(metrics["Unresolved checks"]["value"])
        self.assertIsNone(metrics["Premature completion candidates"]["value"])
        serialized = json.dumps(report)
        for secret in (private_brief, "/secret/path", "Review secret follow-up"):
            self.assertNotIn(secret, serialized)
        for label in (
            "Unresolved checks",
            "Repeated worker briefs",
            "Review rounds beyond two",
            "Premature completion candidates",
        ):
            self.assertTrue(metrics[label]["note"])

    def test_worker_metrics_are_null_when_delegation_input_is_unavailable(self):
        self.item(
            "private-thread-current",
            "dynamic_tool",
            {"toolName": "mcp__t3_code_direct__delegate_task", "input": {}},
        )

        report = self.build()
        metrics = {entry["label"]: entry for entry in report["metrics"]}
        self.assertIsNone(metrics["Repeated worker briefs"]["value"])
        self.assertIsNone(metrics["Review rounds beyond two"]["value"])

    def test_historical_outcomes_use_run_links_and_selected_model(self):
        lead = "private-thread-current"
        worker = "private-worker"
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_runs (
                run_id TEXT, thread_id TEXT, status TEXT, completed_at TEXT,
                payload_json TEXT, ordinal INTEGER
            );
            CREATE TABLE orchestration_v2_projection_subagents (
                run_id TEXT, thread_id TEXT, child_thread_id TEXT, started_at TEXT
            );
            INSERT INTO orchestration_v2_projection_threads VALUES
                ('private-worker', NULL, NULL);
            INSERT INTO orchestration_v2_projection_subagents VALUES
                ('swarm', 'private-thread-current', 'private-worker', '2026-12-22');
        """)
        for run, thread, status, day, model in (
            ("solo", lead, "failed", "2026-12-22", "gpt-6.2-sol"),
            ("swarm", lead, "completed", "2026-12-22", "claude-opus-5-6"),
            ("worker", worker, "interrupted", "2026-12-23", "claude-haiku-5-5"),
            ("open", lead, "running", None, "claude-opus-5-6"),
            ("prior", lead, "cancelled", "2026-12-15", "gpt-6.2-sol"),
            ("deleted", "deleted-thread", "failed", "2026-12-22", "gpt-6.2-sol"),
            ("unknown", lead, "completed", "2026-12-22", "/private/model"),
        ):
            self.db.execute(
                "INSERT INTO orchestration_v2_projection_runs "
                "(run_id, thread_id, status, completed_at, payload_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    run,
                    thread,
                    status,
                    day,
                    json.dumps({"modelSelection": {"model": model}}),
                ),
            )
        self.item(lead, "assistant_message", {"text": "Private response"}, run="solo")
        self.candidate(lead, "Bitte bearbeite noch das andere Problem.")
        self.candidate(lead, "continue")
        self.item(lead, "assistant_message", {"text": "Private response"}, run=None)
        self.candidate(lead, "mach weiter")
        self.item(
            lead,
            "command_execution",
            {"input": "private command"},
            "failed",
            run="solo",
        )
        for run, category in (
            ("solo", "usage_limit"),
            ("solo", "usage_limit"),
            ("swarm", "usage_limit"),
            ("swarm", "private error class"),
            (None, "transport_error"),
        ):
            self.item(
                lead,
                "error",
                {"failure": {"class": category, "message": "private failure"}},
                "failed",
                run=run,
            )
        report = self.build()
        current = report["history"]["current"]
        prior = report["history"]["prior"]
        self.assertEqual(current["continuationNudges"], 2)
        self.assertEqual(current["attributedNudges"], 1)
        self.assertEqual(current["errors"]["usage_limit"], {"events": 3, "runs": 2})
        self.assertEqual(current["errors"]["transport_error"], {"events": 1, "runs": 0})
        self.assertEqual(current["errors"]["unknown"], {"events": 1, "runs": 1})
        self.assertEqual(prior["byMode"]["solo"]["cancelled"], 1)
        self.assertEqual(current["byMode"]["solo"]["runs"], 2)
        self.assertEqual(current["byMode"]["swarm"]["completed"], 1)
        self.assertEqual(current["byMode"]["worker"]["interrupted"], 1)
        by_model = {row["model"]: row for row in current["byModel"]}
        self.assertEqual(by_model["gpt-6.2-sol"]["toolFailures"], 1)
        self.assertEqual(by_model["gpt-6.2-sol"]["continuationNudges"], 1)
        self.assertEqual(by_model["claude-opus-5-6"]["mode"], "swarm")
        self.assertIn("unknown", by_model)
        self.assertNotIn("private", json.dumps(report).lower())

    def outcome_tables(self):
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_runs (
                run_id TEXT, thread_id TEXT, ordinal INTEGER, status TEXT,
                payload_json TEXT, completed_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_subagents (
                thread_id TEXT, run_id TEXT, child_thread_id TEXT, started_at TEXT
            );
        """)

    def request(self, thread, text, status="completed", reply="Fertig.", **extra):
        """A user message, its run and the agent's answer."""
        run = f"run-{self.ordinal}"
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?)",
            (
                run,
                thread,
                self.ordinal,
                status,
                json.dumps({"modelSelection": {"model": "claude-opus-5-6"}}),
                "2026-12-22",
            ),
        )
        payload = {"createdBy": "user", "text": text, **extra}
        self.item(thread, "user_message", payload, run=run)
        self.item(thread, "assistant_message", {"text": reply}, run=run)
        return run

    def test_outcomes_follow_the_next_user_message(self):
        self.outcome_tables()
        thread = "private-thread-current"
        first = self.request(thread, "Add the secret widget")
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, 'c', '')",
            (thread, first),
        )
        self.request(thread, "Das geht immer noch nicht")  # reopened the first
        self.request(thread, "Nein, falsch. Nimm das andere", reply="Ich schaue.")
        self.request(thread, "continue")  # nudged
        self.request(thread, "danke, passt")  # accepted the previous one
        self.item(thread, "user_message", {"createdBy": "agent", "text": "wrong"})
        self.item(thread, "user_message", {"createdBy": "user", "text": "/compact"})
        self.request("private-thread-prior", "Build it", status="failed")

        report = self.build()
        outcomes = report["outcomes"]
        expected = {
            "requests": 6,
            "accepted": 1,
            "corrected": 1,
            "nudged": 1,
            "reopened": 1,
            "failed": 1,
            "unknown": 1,
        }
        self.assertEqual({key: outcomes[key] for key in expected}, expected)
        self.assertEqual(outcomes["unknownWithoutFollowUp"], 1)
        self.assertEqual(outcomes["byMode"]["swarm"]["reopened"], 1)
        self.assertEqual(outcomes["byMode"]["solo"]["requests"], 5)
        self.assertEqual(
            {row["model"] for row in outcomes["byModel"]}, {"claude-opus-5-6"}
        )
        serialized = json.dumps(report)
        for secret in ("secret widget", "private-thread", "falsch"):
            self.assertNotIn(secret, serialized)
        self.assertNotIn("candidates", report)

    def test_follow_up_judgement_claims_no_more_than_the_words(self):
        for text, outcome in (
            ("Still broken", "reopened"),
            ("Es funktioniert immer noch nicht", "reopened"),
            ("Why did you close it?", "corrected"),
            ("Du sollst das selber machen", "corrected"),
            ("Warum hörst du immer auf?", "nudged"),
            ("?", "nudged"),
            ("![shot](t3-context://x) Weiter", "nudged"),
            ("Looks good, merge it", "accepted"),
            ("Also setup a backup", "accepted"),
            ("Make sure it still updates automatically", "unknown"),
            ("Also nur zur Info: maximal 1200", "unknown"),
            ("Läuft alles?", "unknown"),
            ("Where is the config?", "unknown"),
            ("Still thinking about the carpool app, add a map", "unknown"),
            ("Still?", "reopened"),
        ):
            with self.subTest(text=text):
                self.assertEqual(feedback.judge(text, claimed=True)[0], outcome)
        self.assertEqual(feedback.judge("Still broken", False)[0], "corrected")

    def test_failed_run_that_was_resumed_is_judged_by_the_follow_up(self):
        self.outcome_tables()
        self.request("private-thread-current", "Build it", status="failed")
        self.request("private-thread-current", "thanks")
        outcomes = self.build()["outcomes"]
        self.assertEqual((outcomes["failed"], outcomes["accepted"]), (0, 1))

    def test_candidates_point_at_recurring_corrections_without_text(self):
        self.outcome_tables()
        for text in ("Build the secret", "wrong file", "that is wrong too"):
            self.request("private-thread-current", text)
        self.db.commit()
        report = feedback.build_report(
            self.db,
            days=7,
            until=datetime(2026, 12, 26, tzinfo=timezone.utc),
            candidates=True,
        )
        (found,) = report["candidates"]
        self.assertEqual((found["category"], found["count"]), ("rejected", 2))
        self.assertEqual(set(found["occurrences"][0]), {"threadId", "runOrdinal"})
        self.assertNotIn("secret", json.dumps(report["candidates"]))


if __name__ == "__main__":
    unittest.main()
