"""The five-minute timer must not load the web application while idle."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from app import database, init_db, put_state
from glooko_schedule import idle_status, stored_idle_status
from glooko_sync import save_credentials

SCRIPT = Path(__file__).with_name("glooko_schedule.py")


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def configure(self, state=None):
        init_db(self.root)
        save_credentials(self.root, "synthetic@example.invalid", "synthetic", "UTC")
        if state is not None:
            with database(self.root) as db:
                put_state(db, "glooko", state)

    def run_script(self, *flags):
        return subprocess.run(
            [sys.executable, *flags, str(SCRIPT)],
            env=os.environ | {"STATE_DIRECTORY": str(self.root)},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_idle_run_does_not_import_flask(self):
        self.configure({"next_attempt": int(time.time()) + 3600})
        result = self.run_script("-X", "importtime")
        self.assertEqual((result.returncode, result.stdout), (0, "not due\n"))
        imported = {
            line.rsplit("|", 1)[-1].strip() for line in result.stderr.splitlines()
        }
        self.assertIn("sqlite3", imported)
        self.assertTrue(imported.isdisjoint({"flask", "matplotlib", "app"}))

    def test_due_run_hands_over_to_the_full_sync(self):
        self.configure({"next_attempt": 0})
        # Unreadable credentials stop the full sync before it opens a browser.
        (self.root / "glooko-credentials.json").write_text("synthetic-marker")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("stage=configuration", result.stdout)
        self.assertNotIn("synthetic-marker", result.stdout + result.stderr)

    def test_schedule_boundaries(self):
        self.assertEqual(idle_status({"next_attempt": 100}, 99), "not due")
        self.assertIsNone(idle_status({"next_attempt": 100}, 100))
        paused = {"next_attempt": 100, "error_code": "authentication_required"}
        self.assertEqual(idle_status(paused, 100), "authentication required")
        synced = {"next_attempt": 100, "success": 5, "attempt": 5}
        self.assertEqual(idle_status(synced, 50), "not due")
        self.assertIsNone(idle_status(synced, 50, refresh=True))
        self.assertEqual(
            idle_status(synced | {"error": "x"}, 50, refresh=True), "not due"
        )

    def test_missing_or_corrupt_state_is_left_to_the_full_sync(self):
        self.assertEqual(stored_idle_status(self.root, 1), "not configured")
        (self.root / "glooko-credentials.json").write_text(json.dumps({}))
        self.assertIsNone(stored_idle_status(self.root, 1))
        self.assertFalse((self.root / "journal.sqlite").exists())
        self.configure()
        self.assertIsNone(stored_idle_status(self.root, 1))
        with database(self.root) as db:
            db.execute("INSERT OR REPLACE INTO state VALUES ('glooko', '{broken')")
        self.assertIsNone(stored_idle_status(self.root, 1))


if __name__ == "__main__":
    unittest.main()
