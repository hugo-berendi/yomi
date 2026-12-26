import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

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
                thread_id TEXT PRIMARY KEY, deleted_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_turn_items (
                thread_id TEXT, ordinal INTEGER, type TEXT, status TEXT,
                payload_json TEXT, updated_at TEXT, provider_turn_id TEXT
            );
            CREATE TABLE orchestration_v2_projection_provider_turns (
                provider_turn_id TEXT, thread_id TEXT, status TEXT,
                started_at TEXT, completed_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_runtime_requests (
                runtime_request_id TEXT, thread_id TEXT, provider_turn_id TEXT,
                kind TEXT, status TEXT, created_at TEXT, resolved_at TEXT
            );
            INSERT INTO orchestration_v2_projection_threads VALUES
                ('private-thread-current', NULL), ('private-thread-prior', NULL),
                ('deleted-thread', '2026-12-25');
        """)
        self.ordinal = 0

    def item(
        self, thread, kind, payload, status="completed", day="2026-12-22", turn=None
    ):
        self.ordinal += 1
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_turn_items VALUES (?, ?, ?, ?, ?, ?, ?)",
            (thread, self.ordinal, kind, status, json.dumps(payload), day, turn),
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
        self.assertEqual(set(report), {"metrics", "corrections"})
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
        self.assertEqual(
            metrics["Repeated worker briefs"]["value"], 1
        )
        self.assertEqual(
            metrics["Review rounds beyond two"]["value"], 1
        )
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


if __name__ == "__main__":
    unittest.main()
