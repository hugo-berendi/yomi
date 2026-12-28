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

    def test_start_rejects_duplicate_active_investigation(self):
        self.call(
            "start",
            "duplicate",
            "--request",
            "  Original   request ",
            error="duplicate active investigation: task",
        )

    def test_recovery_releases_only_with_evidence_and_preserves_partial_work(self):
        partial = self.repo / "src"
        partial.write_text("partial work\n")
        self.call("worker", "task", "interrupted", "--scope", "src")
        self.call("record", "task", "done", "Completed partial implementation")
        self.call(
            "recover",
            "task",
            "interrupted",
            error="--evidence is required",
        )
        recovered = self.call(
            "recover",
            "task",
            "interrupted",
            "--evidence",
            "Worker session confirmed stopped; retained its partial diff",
        )
        self.assertEqual(recovered["workers"], {})
        self.assertIn(
            "Completed partial implementation",
            [event["text"] for event in recovered["events"]],
        )
        self.assertEqual(recovered["events"][-1]["kind"], "worker-recovered")
        self.assertEqual(partial.read_text(), "partial work\n")

    def test_delayed_recovery_cannot_release_a_replacement_worker(self):
        claim = ("worker", "task", "sol", "--scope", "src")
        previous = self.call(*claim)["workers"]["sol"]
        self.call("release", "task", "sol")
        current = self.call(*claim)["workers"]["sol"]
        recover = ("recover", "task", "sol", "--evidence", "Session confirmed stopped")
        self.call(*recover, error="--reservation")
        self.call("release", "task", "sol", error="--reservation")
        self.assertNotEqual(previous["id"], current["id"])
        self.call(
            *recover, "--reservation", previous["id"], error="reservation changed"
        )
        self.assertEqual(self.call("resume", "task")["workers"]["sol"], current)
        recovered = self.call(*recover, "--reservation", current["id"])
        self.assertEqual(recovered["workers"], {})
        self.assertEqual(recovered["events"][-1]["reservation"], current)

    def test_removed_worktree_cannot_take_more_worker_reservations(self):
        worktree = self.repo.parent / "worktree"
        self.git("worktree", "add", "--quiet", "--detach", str(worktree), "HEAD")
        self.call(
            "start",
            "worktree-task",
            "--repo",
            str(worktree),
            "--request",
            "Temporary worktree investigation",
        )
        self.call("worker", "worktree-task", "sol", "--scope", "src")
        self.git("worktree", "remove", str(worktree))
        self.call(
            "worker",
            "worktree-task",
            "luna",
            "--scope",
            "tests",
            error="current checkout unavailable",
        )
        self.git("init", "--quiet", str(worktree))
        self.call(
            "worker",
            "worktree-task",
            "luna",
            "--scope",
            "tests",
            error="current checkout unavailable",
        )
        recovered = self.call(
            "recover", "worktree-task", "sol", "--evidence", "Session confirmed stopped"
        )
        self.assertEqual(recovered["workers"], {})

    def test_preflight_checks_live_model_scope_duplicate_and_review_budget(self):
        self.call("worker", "task", "other", "--scope", "src")
        self.call("start", "second", "--request", "Different investigation")
        args = (
            "preflight",
            "second",
            "--scope",
            "src/components",
            "--provider",
            "openai",
            "--model",
            "gpt-6.2-sol",
            "--compatible-model",
            "openai/gpt-6.2-sol",
            "--catalog-checked-at",
            "2026-12-27T00:00:00Z",
        )
        self.assertIn("overlaps task/other", self.call(*args)["issues"])
        self.call("release", "task", "other")
        result = self.call(*args)
        self.assertTrue(result["ready"], result["issues"])
        self.assertIn(str(self.repo), result["free_mib"])
        self.assertFalse(self.call(*args, "--min-free-mib", str(2**62))["ready"])
        self.call(
            "verdict",
            "second",
            "sol",
            "accepted",
            "--base",
            "HEAD",
            "--head",
            "HEAD",
            "--evidence",
            "Review complete",
        )
        self.assertIn("already reviewed", self.call(*args, "--review")["issues"])

        incompatible = list(args)
        incompatible[incompatible.index("gpt-6.2-sol")] = "claude-sonnet-5-6"
        self.assertIn(
            "not present in the supplied live catalog",
            self.call(*incompatible)["issues"],
        )

    def test_preflight_detects_overlapping_scopes_across_worktrees(self):
        (self.repo / "src").mkdir()
        (self.repo / "src" / "file.py").write_text("pass\n")
        self.git("add", "src/file.py")
        self.git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "-c",
            "commit.gpgSign=false",
            "commit",
            "-m",
            "Add source",
        )
        worktree = self.repo.parent / "worktree"
        self.git("worktree", "add", "--quiet", "--detach", str(worktree), "HEAD")
        ledger = self.state / "yomi" / "ai-tasks" / "tasks.json"
        tasks = json.loads(ledger.read_text())
        del tasks["task"]["git_common_dir"]
        ledger.write_text(json.dumps(tasks))
        self.call(
            "start",
            "worktree-duplicate",
            "--repo",
            str(worktree),
            "--request",
            "Original request",
            error="duplicate active investigation: task",
        )
        self.call(
            "start",
            "worktree-task",
            "--repo",
            str(worktree),
            "--request",
            "Independent investigation",
        )
        self.call("worker", "task", "main-worker", "--scope", "src")
        self.call(
            "worker",
            "worktree-task",
            "other-worker",
            "--scope",
            "src/file.py",
            error="overlaps task/main-worker",
        )

    def test_safe_retry_is_bounded_and_ambiguous_or_quota_failures_stop(self):
        first = self.call(
            "retry",
            "task",
            "job-1",
            "--failure",
            "timeout",
            "--effect",
            "no-effect",
        )
        self.assertEqual(first["decision"], "retry")
        self.assertEqual(first["attempt"], 1)
        self.call(
            "retry",
            "task",
            "job-1",
            "--failure",
            "timeout",
            "--effect",
            "no-effect",
            error="pending safe retry",
        )
        self.call(
            "retry-result",
            "task",
            "job-1",
            "1",
            "transient-no-effect",
            "--evidence",
            "Request failed before dispatch",
        )
        second = self.call(
            "retry",
            "task",
            "job-1",
            "--failure",
            "rate-limit",
            "--effect",
            "no-effect",
        )
        self.assertEqual(second["attempt"], 2)
        self.call(
            "retry-result",
            "task",
            "job-1",
            "2",
            "transient-no-effect",
            "--evidence",
            "Provider confirmed throttling before dispatch",
        )
        third = self.call(
            "retry",
            "task",
            "job-1",
            "--failure",
            "connection",
            "--effect",
            "no-effect",
        )
        self.assertEqual(third["attempt"], 3)
        self.call(
            "retry-result",
            "task",
            "job-1",
            "3",
            "transient-no-effect",
            "--evidence",
            "Provider confirmed no request was accepted",
        )
        self.call(
            "retry",
            "task",
            "job-1",
            "--failure",
            "timeout",
            "--effect",
            "no-effect",
            error="safe retry limit reached",
        )
        ambiguous = self.call(
            "retry",
            "task",
            "job-2",
            "--failure",
            "timeout",
            "--effect",
            "unknown",
        )
        self.assertEqual(ambiguous["decision"], "readback-required")
        quota = self.call(
            "retry",
            "task",
            "job-3",
            "--failure",
            "quota",
            "--effect",
            "no-effect",
        )
        self.assertEqual(quota["decision"], "quota-stop")

    def test_interrupted_retry_requires_a_result_and_unknown_effect_stays_blocked(self):
        retry = (
            "retry",
            "task",
            "job",
            "--failure",
            "connection",
            "--effect",
            "no-effect",
        )
        self.call(*retry)
        self.call("finish", "task", error="record retry results for: retry-job-1")
        self.call(
            "retry-result",
            "task",
            "job",
            "1",
            "unknown",
            "--evidence",
            "Worker stopped during dispatch",
        )
        self.assertIn("readback-job", self.call("resume", "task")["outstanding"])
        self.call(
            "resolve",
            "task",
            "readback-job",
            "requirement-1",
            "--evidence",
            "Found the expected changes in the existing checkout",
        )
        self.call(*retry, error="retry stopped for job")
        self.call("finish", "task")


if __name__ == "__main__":
    unittest.main()
