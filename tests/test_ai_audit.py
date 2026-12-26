import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

AUDIT_PATH = Path(
    os.environ.get("AI_AUDIT", Path(__file__).parents[1] / "scripts/ops/ai-audit.py")
)
SPEC = importlib.util.spec_from_file_location("ai_audit", AUDIT_PATH)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)

SINCE = "2026-12-12T00:00:00.000Z"
INSIDE = "2026-12-20T00:00:00.000Z"
UNTIL = "2026-12-26T00:00:00.000Z"


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "history.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_threads (
                thread_id TEXT PRIMARY KEY, deleted_at TEXT, default_provider TEXT
            );
            CREATE TABLE orchestration_v2_projection_turn_items (
                thread_id TEXT, ordinal INTEGER, type TEXT, status TEXT,
                payload_json TEXT, updated_at TEXT
            );
            INSERT INTO orchestration_v2_projection_threads VALUES
                ('private-thread-a', NULL, 'codex'),
                ('private-thread-b', NULL, 'opencode'),
                ('private-thread-c', '2026-12-25', 'codex');
        """)

    def event(
        self, kind, ordinal, payload, *, day=INSIDE, status="completed", thread="a"
    ):
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_turn_items VALUES (?, ?, ?, ?, ?, ?)",
            (
                f"private-thread-{thread}",
                ordinal,
                kind,
                status,
                json.dumps(payload),
                day,
            ),
        )

    def read_report(self):
        self.db.commit()
        return audit.audit(self.path, SINCE, UNTIL)

    def test_followups_exclude_new_prompts_automation_deleted_threads_and_out_of_window(
        self,
    ):
        self.event(
            "user_message", 1, {"createdBy": "user", "text": "weiter"}, day=SINCE
        )
        self.event("assistant_message", 2, {}, day="2026-12-14T00:00:00.000Z")
        self.event(
            "user_message",
            3,
            {"createdBy": "user", "text": "Continue where you left off.\nPRIVATE-TEXT"},
        )
        self.event("user_message", 4, {"createdBy": "agent", "text": "weiter"})
        self.event(
            "user_message", 5, {"createdBy": "user", "text": "continue"}, day=UNTIL
        )
        self.event(
            "user_message",
            6,
            {"createdBy": "user", "text": "ich hab dir gesagt, dass der Test fehlt"},
        )
        self.event(
            "user_message", 7, {"createdBy": "user", "text": "weiter"}, thread="c"
        )

        report = self.read_report()
        self.assertEqual(report["coverage"]["human_messages"], 3)
        self.assertEqual(report["coverage"]["human_followups"], 2)
        self.assertEqual(report["coverage"]["threads_with_correction_candidates"], 1)
        self.assertEqual(report["correction_candidates"]["continue_work"], 0)
        self.assertEqual(
            report["correction_candidates"]["resume_after_interruption"], 1
        )
        self.assertEqual(report["correction_candidates"]["requested_action_missed"], 1)
        self.assertNotIn("PRIVATE-TEXT", json.dumps(report))
        self.assertNotIn("private-thread", json.dumps(report))

    def test_dynamic_tools_export_fixed_names_and_observed_terminal_counts(self):
        self.event(
            "dynamic_tool", 1, {"toolName": "mcp__filesystem__read_file"}, thread="b"
        )
        self.event(
            "dynamic_tool",
            2,
            {"toolName": "context7.lookup"},
            status="failed",
            thread="b",
        )
        self.event(
            "dynamic_tool",
            3,
            {"toolName": "github.read"},
            status="running",
            thread="b",
        )
        self.event("dynamic_tool", 4, {"toolName": "mcp__private-name__other"})
        self.event("dynamic_tool", 5, {"toolName": "Read"})
        self.event("command_execution", 6, {}, status="failed")

        report = self.read_report()
        self.assertEqual(report["coverage"]["terminal_dynamic_tools"], 4)
        self.assertEqual(
            report["coverage"]["opencode_default_terminal_dynamic_tools"], 2
        )
        self.assertEqual(report["coverage"]["failed_commands"], 1)
        observed = report["dynamic_tools_by_namespace"]
        self.assertEqual(observed["unattributed"], 1)
        self.assertEqual(observed["other_explicit_mcp"], 1)
        self.assertEqual(observed["github"], 0)
        self.assertEqual(
            report["opencode_default_dynamic_tools_by_namespace"]["context7"], 1
        )
        self.assertNotIn("private-name", json.dumps(report))

    def test_native_opencode_uses_legacy_tool_metadata_and_reports_v2_coverage(self):
        self.db.executescript("""
            CREATE TABLE part (time_updated INTEGER, data TEXT);
            CREATE TABLE session_part (time_updated INTEGER);
            INSERT INTO part VALUES (1000, '{"type":"tool","tool":"filesystem_read"}');
            INSERT INTO part VALUES (1250, '{"type":"tool","tool":"private-tool"}');
            INSERT INTO part VALUES (1250, '{"type":"text","tool":"filesystem_read"}');
            INSERT INTO part VALUES (1500, '{"type":"tool","tool":"filesystem_read"}');
            INSERT INTO session_part VALUES (1200);
        """)

        report = audit.native_opencode_usage(self.path, 1000, 1500)
        self.assertEqual(report["legacy_tool_parts_in_window"], 2)
        self.assertEqual(report["filesystem"], 1)
        self.assertEqual(report["unattributed"], 1)
        self.assertEqual(report["v2_parts_in_window_unclassified"], 1)
        self.assertNotIn("private-tool", json.dumps(report))

    def test_read_only_open_does_not_create_missing_database(self):
        absent = self.path.with_name("missing.sqlite")
        with self.assertRaises(sqlite3.OperationalError):
            audit.audit(absent, SINCE, UNTIL)
        self.assertFalse(absent.exists())


if __name__ == "__main__":
    unittest.main()
