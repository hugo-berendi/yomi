import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT = Path(
    os.environ.get("AI_TASK", Path(__file__).parents[1] / "scripts/ops/ai-task.py")
)


class TaskLedgerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.state = root / "state"
        self.env = os.environ | {"XDG_STATE_HOME": str(self.state)}
        self.git("init", "--quiet")
        self.git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "--allow-empty",
            "-m",
            "Base",
        )
        self.call(
            "start",
            "task",
            "--request",
            "Original request",
            "--constraint",
            "No deployment",
            "--requirement",
            "Evidence required",
        )

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], text=True
        ).strip()

    def call(self, *args, error=None):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            check=False,
            text=True,
        )
        if error is not None:
            self.assertEqual(result.returncode, 1)
            self.assertIn(error, result.stderr)
            return None
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_failed_checks_need_resolution_even_after_other_evidence(self):
        self.call("record", "task", "failed-check", "test suite")
        self.call("record", "task", "evidence", "lint passed")
        self.call("resolve", "task", "requirement-1", "--evidence", "checked")
        self.call("finish", "task", error="event-1")
        self.call(
            "resolve",
            "task",
            "event-1",
            "--evidence",
            " ",
            error="expected outstanding",
        )
        self.call(
            "resolve", "task", "event-1", "--evidence", "suite passed on new head"
        )
        self.call("finish", "task")

    def test_verifier_omits_internal_notes_and_pins_revisions(self):
        self.call("record", "task", "done", "Implementer rationale")
        self.call("record", "task", "correction", "Updated behavior")
        self.call("record", "task", "job", "Background run 123")
        self.call("record", "task", "blocker", "Waiting for artifacts")
        self.call("record", "task", "next", "Check existing artifacts")
        self.call("record", "task", "evidence", "Internal test output")
        resume = self.call("resume", "task")
        self.assertEqual(resume["checkout"]["head"], self.git("rev-parse", "HEAD"))
        self.assertEqual(len(resume["events"]), 6)
        brief = self.call("verify", "task", "--base", "HEAD", "--head", "HEAD")
        self.assertEqual(brief["corrections"], ["Updated behavior"])
        self.assertEqual(brief["constraints"], ["No deployment"])
        self.assertEqual(brief["requirements"], ["Evidence required"])
        self.assertEqual(brief["head"], resume["checkout"]["head"])
        for secret in (
            "Implementer rationale",
            "Internal test output",
            "Background run 123",
        ):
            self.assertNotIn(secret, json.dumps(brief))

        self.assertEqual(
            set(resume["outstanding"]), {"requirement-1", "event-3", "event-4"}
        )
        self.call("finish", "task", error="resolve outstanding")
        self.call(
            "resolve",
            "task",
            "requirement-1",
            "event-3",
            "event-4",
            "--evidence",
            "Checked artifact",
        )
        self.call("finish", "task")
        outcomes = self.call(
            "verdict",
            "task",
            "sol",
            "false-positive",
            "--base",
            "HEAD",
            "--head",
            "HEAD",
            "--evidence",
            "Reproduced current behavior",
        )
        self.assertEqual(outcomes["reviews"][0]["outcome"], "false-positive")
        self.assertEqual(self.call("list")[0]["status"], "finished")

    def test_overlapping_scopes_and_symlink_escape(self):
        self.call("start", "second", "--request", "Another task")
        self.call("worker", "task", "sol", "--scope", "src")
        self.call(
            "worker",
            "second",
            "luna",
            "--scope",
            "src/components",
            error="overlaps task/sol",
        )
        self.call("worker", "second", "luna", "--scope", "src-other")
        self.call("finish", "task", error="release finished workers")
        self.call("release", "task", "sol")
        self.call("release", "second", "luna")
        self.call("worker", "second", "luna", "--scope", "src/components")
        (self.repo / "outside").symlink_to(self.repo.parent)
        self.call(
            "worker", "task", "sol", "--scope", "outside", error="scope leaves checkout"
        )

    def test_worker_retry_is_idempotent_and_reservations_cannot_change(self):
        args = ("worker", "task", "sol", "--scope", "src", "--link", "first")
        first = self.call(*args)
        self.assertEqual(self.call(*args), first)
        self.call(
            "worker",
            "task",
            "sol",
            "--scope",
            "test",
            "--link",
            "first",
            error="release active worker",
        )
        self.call(
            "worker",
            "task",
            "sol",
            "--scope",
            "src",
            "--link",
            "other",
            error="release active worker",
        )
        self.call("worker", "task", "luna", "--scope", "src", error="overlaps task/sol")
        self.call("release", "task", "sol")
        new = self.call("worker", "task", "sol", "--scope", "test", "--link", "other")
        self.assertEqual(new["workers"]["sol"]["link"], "other")

    def test_concurrent_writes_preserve_every_checkpoint_and_stay_private(self):
        def append(n):
            self.call("record", "task", "pending", str(n))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(append, range(16)))
        task = self.call("resume", "task")
        self.assertEqual(
            sorted(int(e["text"]) for e in task["events"]), list(range(16))
        )
        directory = self.state / "yomi" / "ai-tasks"
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((directory / "tasks.json").stat().st_mode), 0o600)
        self.assertEqual(self.git("status", "--short"), "")

    def test_refuses_state_inside_repository(self):
        self.env["XDG_STATE_HOME"] = str(self.repo / "private")
        self.call("start", "other", "--request", "Trial", error="outside Git")
        self.assertFalse((self.repo / "private").exists())


if __name__ == "__main__":
    unittest.main()
