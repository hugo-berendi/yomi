import runpy
import sqlite3
import unittest
from pathlib import Path

api = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ops/ai-idle-update.py"))


class IdleTest(unittest.TestCase):
    def test_waits_for_quiet_period_and_fails_closed(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(
            "CREATE TABLE orchestration_v2_projection_runs (status, completed_at)"
        )
        for status in ("running", None, "pending", "unknown"):
            db.execute(
                "INSERT INTO orchestration_v2_projection_runs VALUES (?, NULL)",
                (status,),
            )
            self.assertFalse(api["idle"](db))
            db.execute("DELETE FROM orchestration_v2_projection_runs")
        db.execute(
            "INSERT INTO orchestration_v2_projection_runs VALUES ('completed', datetime('now'))"
        )
        self.assertFalse(api["idle"](db))
        db.execute(
            "UPDATE orchestration_v2_projection_runs SET completed_at=datetime('now','-5 minutes')"
        )
        self.assertTrue(api["idle"](db))
