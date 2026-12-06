import importlib.util
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "incident_summary", Path(__file__).with_name("incident_summary.py")
)
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class IncidentSummaryTest(unittest.TestCase):
    def test_exact_failures_group_distinct_jobs_and_keep_runs_and_recoveries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "executions.db"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, finished_at TEXT, error TEXT)"
            )
            sig = "GatewayUnavailableError: Gateway inaccessible: unsafe_control_permissions (redacted)"
            db.executemany(
                "INSERT INTO executions VALUES (?,?,?,?,?)",
                [
                    ("a1", "a", "failed", "2026-01-01T21:00:00+00:00", sig),
                    ("a0", "a", "completed", "2026-01-01T21:00:30+00:00", None),
                    ("a2", "a", "failed", "2026-01-01T21:01:00+00:00", sig),
                    ("b1", "b", "failed", "2026-01-01T21:02:00+00:00", sig),
                    ("c1", "c", "failed", "2026-01-01T21:02:00+00:00", sig + "_extra"),
                    ("a3", "a", "completed", "2026-01-01T21:03:00+00:00", None),
                    ("b2", "b", "completed", "2026-01-01T21:04:00+00:00", None),
                ],
            )
            db.commit()
            db.close()
            result = summary.read_incidents(path, "INARI")
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["host"], "inari")
            self.assertEqual({j["job_id"] for j in result[0]["jobs"]}, {"a", "b"})
            self.assertEqual(sum(len(j["failures"]) for j in result[0]["jobs"]), 3)
            self.assertEqual(sum(len(j["recoveries"]) for j in result[0]["jobs"]), 3)
            self.assertEqual(result, summary.read_incidents(path, "inari"))
            self.assertNotIn("redacted", str(result))
            cli = subprocess.run(
                [sys.executable, str(Path(summary.__file__)), "--database", str(path)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                json.loads(cli.stdout),
                summary.read_incidents(path, socket.gethostname()),
            )

    def test_unrelated_failures_and_single_job_are_not_grouped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "executions.db"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, finished_at TEXT, error TEXT)"
            )
            sig = "GatewayUnavailableError: Gateway inaccessible: unsafe_control_permissions"
            db.executemany(
                "INSERT INTO executions VALUES (?,?,?,?,?)",
                [
                    ("one", "a", "failed", "2026-01-01T21:00:00+00:00", sig),
                    ("two", "a", "failed", "2026-01-01T21:01:00+00:00", sig),
                    (
                        "near",
                        "b",
                        "failed",
                        "2026-01-01T21:02:00+00:00",
                        sig + "_other",
                    ),
                    ("late", "c", "failed", "2026-01-01T21:06:00+00:00", sig),
                ],
            )
            db.commit()
            db.close()
            self.assertEqual(summary.read_incidents(path, "inari"), [])
            result = subprocess.run(
                [sys.executable, str(Path(summary.__file__)), "--database", str(path)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(json.loads(result.stdout), [])

    def test_intervening_other_failure_is_not_reported_as_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "executions.db"
            db = sqlite3.connect(path)
            db.execute(
                "CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, finished_at TEXT, error TEXT)"
            )
            sig = "GatewayUnavailableError: Gateway inaccessible: unsafe_control_permissions"
            db.executemany(
                "INSERT INTO executions VALUES (?,?,?,?,?)",
                [
                    ("a1", "a", "failed", "2026-01-01T21:00:00+00:00", sig),
                    ("b1", "b", "failed", "2026-01-01T21:01:00+00:00", sig),
                    ("a2", "a", "failed", "2026-01-01T21:02:00+00:00", "unrelated"),
                    ("a3", "a", "completed", "2026-01-01T21:03:00+00:00", None),
                ],
            )
            db.commit()
            db.close()
            groups = summary.read_incidents(path, "inari")
            self.assertEqual(groups[0]["jobs"][0]["recoveries"], [])


if __name__ == "__main__":
    unittest.main()
