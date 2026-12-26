import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

PATH = Path(__file__).parents[1] / "hosts/nixos/inari/services/t3code/repair/launch.py"
SPEC = importlib.util.spec_from_file_location("repair", PATH)
repair = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(repair)


def pull(assignees=()):
    return {
        "base": {"ref": "main"},
        "head": {
            "ref": "update-packages",
            "sha": "a" * 40,
            "repo": {"full_name": "hugo-berendi/yomi"},
        },
        "assignees": [{"login": a} for a in assignees],
        "html_url": "https://git.example/hugo-berendi/yomi/pulls/1",
    }


class RepairTest(unittest.TestCase):
    def test_welles_prevents_any_checkout_or_launch(self):
        with self.assertRaisesRegex(ValueError, "welles"):
            repair.eligible_pr([pull(["welles"])], "hugo-berendi/yomi")

    def test_capability_probe_does_not_require_a_workflow_or_launch_data(self):
        self.assertEqual(
            repair.request_json(io.StringIO('{"action":"capabilities"}')),
            {"action": "capabilities"},
        )

    def test_routes_only_configured_repositories_and_separates_run_ids(self):
        args = SimpleNamespace(
            repository="hugo-berendi/yomi",
            remote="yomi-remote",
            t3code_remote="t3code-remote",
            state_dir="/state",
        )
        repair.select_repository(args, {"repository": "hugo-berendi/t3code-nix"})
        self.assertEqual(args.repository, "hugo-berendi/t3code-nix")
        self.assertEqual(args.remote, "t3code-remote")
        self.assertEqual(args.state_dir, "/state/t3code-nix")

    def test_unknown_repository_cannot_choose_a_checkout_remote(self):
        args = SimpleNamespace(
            repository="hugo-berendi/yomi",
            remote="yomi-remote",
            t3code_remote="t3code-remote",
            state_dir="/state",
        )
        with self.assertRaisesRegex(ValueError, "repository"):
            repair.select_repository(args, {"repository": "attacker/repository"})

    def test_invalid_run_id_cannot_escape_state_directory(self):
        with self.assertRaises(ValueError):
            repair.request_json(
                io.StringIO(json.dumps({"run_id": "../escape", "reason": "failed"}))
            )

    def test_launch_uses_exact_provider_effort_and_reuses_completed_request(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
                model="configured-worker",
                effort="low",
                t3_base_dir="/home/pilot/.t3",
                forgejo="https://git.example",
            )
            calls = []

            def run(*argv):
                calls.append(argv)
                if "rev-parse" in argv:
                    return "a" * 40
                if "start" in argv:
                    return '{"threadId":"repair-thread","link":"t3-thread://repair"}'
                return ""

            request = {"run_id": "123", "reason": "patch conflict"}
            result = repair.launch(args, request, [pull()], run=run)
            launch = next(c for c in calls if "start" in c)
            for flag, value in [
                ("--provider", "codex"),
                ("--model", "configured-worker"),
                ("--reasoning-effort", "low"),
                ("--runtime-mode", "full-access"),
            ]:
                self.assertEqual(launch[launch.index(flag) + 1], value)
            self.assertIn("never force push", launch[4])
            count = len(calls)
            self.assertEqual(repair.launch(args, request, [pull()], run=run), result)
            self.assertEqual(len(calls), count)

    def test_a_new_failure_on_the_same_head_launches_again(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
                model="configured-worker",
                effort="low",
                t3_base_dir="/home/pilot/.t3",
                forgejo="https://git.example",
            )
            starts = []

            def run(*argv):
                if "rev-parse" in argv:
                    return "a" * 40
                if "start" in argv:
                    starts.append(argv)
                    return json.dumps({"threadId": f"repair-{len(starts)}"})
                return ""

            def request(run_id, warning, noise):
                reason = (
                    f"log {noise}\n::warning::{warning}; left at 0.1.16\nmore {noise}"
                )
                return {"run_id": run_id, "reason": reason}

            repair.launch(
                args, request("1", "t3code 0.1.16: build", "a"), [pull()], run=run
            )
            # Same failure with a different log tail: no second agent.
            repair.launch(
                args, request("2", "t3code 0.1.16: build", "b"), [pull()], run=run
            )
            self.assertEqual(len(starts), 1)
            # A new failure on the unchanged head gets its own repair.
            repair.launch(
                args, request("3", "t3code 0.1.17: patch", "c"), [pull()], run=run
            )
            self.assertEqual(len(starts), 2)

    def test_moved_pr_head_stops_before_starting_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
            )
            calls = []

            def run(*argv):
                calls.append(argv)
                return "b" * 40 if "rev-parse" in argv else ""

            with self.assertRaisesRegex(ValueError, "head changed"):
                repair.launch(
                    args, {"run_id": "124", "reason": "failed"}, [pull()], run=run
                )
            self.assertFalse(any("start" in call for call in calls))

    def test_retries_a_transient_project_startup_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
                model="configured-worker",
                effort="low",
                t3_base_dir="/home/pilot/.t3",
                forgejo="https://git.example",
            )
            offline = True
            starts = []

            def run(*argv):
                if "clone" in argv:
                    Path(argv[-1]).mkdir()
                if "rev-parse" in argv:
                    return "a" * 40
                if argv[0] == "t3" and offline:
                    raise RuntimeError("server is not ready")
                if "start" in argv:
                    starts.append(argv)
                    return '{"threadId":"repair-thread"}'
                return "[]" if "list" in argv else ""

            request = {"run_id": "125", "reason": "failed"}
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                repair.launch(args, request, [pull()], run=run)
            offline = False
            self.assertEqual(
                repair.launch(args, request, [pull()], run=run)["threadId"],
                "repair-thread",
            )
            self.assertEqual(len(starts), 1)

    def test_recovers_the_accepted_thread_after_losing_its_launch_response(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
                model="configured-worker",
                effort="low",
                t3_base_dir="/home/pilot/.t3",
                forgejo="https://git.example",
            )
            starts = []

            def run(*argv):
                if "clone" in argv:
                    Path(argv[-1]).mkdir()
                if "rev-parse" in argv:
                    return "a" * 40
                if "start" in argv:
                    starts.append(argv)
                    raise RuntimeError("response lost")
                if "list" in argv:
                    return '[{"threadId":"accepted-thread","title":"Repair package update 126"}]'
                return ""

            request = {"run_id": "126", "reason": "failed"}
            with self.assertRaisesRegex(RuntimeError, "response lost"):
                repair.launch(args, request, [pull()], run=run)
            self.assertEqual(
                repair.launch(args, request, [pull()], run=run)["threadId"],
                "accepted-thread",
            )
            self.assertEqual(len(starts), 1)

    def test_all_failed_updates_prepare_the_pr_branch_when_no_pr_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(
                state_dir=directory,
                repository="hugo-berendi/yomi",
                remote="fixed-remote",
                model="configured-worker",
                effort="low",
                t3_base_dir="/home/pilot/.t3",
                forgejo="https://git.example",
            )
            calls = []

            def run(*argv):
                calls.append(argv)
                if "rev-parse" in argv:
                    return "a" * 40
                return '{"threadId":"repair"}' if "start" in argv else ""

            repair.launch(
                args, {"run_id": "127", "reason": "every update failed"}, [], run=run
            )
            switch = next(i for i, call in enumerate(calls) if "switch" in call)
            start = next(i for i, call in enumerate(calls) if "start" in call)
            self.assertLess(switch, start)
            self.assertEqual(calls[switch][-2:], ("-c", "update-packages"))
            self.assertIn("Create the rolling update-packages PR", calls[start][4])
