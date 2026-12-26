import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "scripts/ops/ai-environment.py"
SPEC = importlib.util.spec_from_file_location("ai_environment", CLI)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class AiEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "src").mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *args],
            check=False,
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )

    def test_discover_reports_lockfile_package_manager_and_nix_devshell(self):
        (self.root / "package.json").write_text(
            json.dumps({"packageManager": "pnpm@10.2.0"}), encoding="utf-8"
        )
        (self.root / "pnpm-lock.yaml").write_text(
            "lockfileVersion: '9'\n", encoding="utf-8"
        )
        (self.root / "flake.nix").write_text(
            "{ outputs = { self, ... }: { devShells.x86_64-linux.default = {}; }; }\n",
            encoding="utf-8",
        )
        (self.root / "flake.lock").write_text("{}\n", encoding="utf-8")
        result = self.run_cli("discover", str(self.root), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["javascript"]["package_managers"], ["pnpm"])
        self.assertEqual(report["javascript"]["lockfiles"], ["pnpm-lock.yaml"])
        self.assertTrue(report["nix"]["flake"])
        self.assertTrue(report["nix"]["lockfile"])
        self.assertTrue(report["nix"]["devshell_declared"])
        self.assertEqual(report["nix"]["command"], "nix develop")

    def test_discovery_scope_rejects_escape_and_does_not_follow_symlinks(self):
        outside = self.root.parent / f"{self.root.name}-outside"
        outside.mkdir()
        (outside / "package.json").write_text("{}", encoding="utf-8")
        (self.root / "linked").symlink_to(outside, target_is_directory=True)
        result = self.run_cli("discover", str(self.root), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["javascript"]["detected"])
        escaped = self.run_cli(
            "discover", str(self.root), "--scope", "linked", "--json"
        )
        self.assertNotEqual(escaped.returncode, 0)
        self.assertIn("scope leaves project", escaped.stderr)

    def test_scoped_discovery_only_reports_scoped_lockfiles(self):
        (self.root / "package-lock.json").write_text("{}", encoding="utf-8")
        (self.root / "src/package.json").write_text("{}", encoding="utf-8")
        (self.root / "src/yarn.lock").write_text("", encoding="utf-8")
        result = self.run_cli("discover", str(self.root), "--scope", "src", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(
            report["javascript"]["lockfiles"], ["package-lock.json", "yarn.lock"]
        )
        self.assertEqual(report["javascript"]["package_managers"], ["npm", "yarn"])

    def test_scoped_discovery_includes_only_ancestor_environment_files(self):
        (self.root / "package.json").write_text(
            json.dumps({"packageManager": "pnpm@10.2.0"}), encoding="utf-8"
        )
        (self.root / "pnpm-lock.yaml").write_text("", encoding="utf-8")
        sibling = self.root / "apps/other"
        sibling.mkdir(parents=True)
        (sibling / "package-lock.json").write_text("{}", encoding="utf-8")
        web = self.root / "apps/web"
        web.mkdir()
        (web / "index.ts").write_text("", encoding="utf-8")
        result = self.run_cli(
            "discover", str(self.root), "--scope", "apps/web", "--json"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["javascript"]["lockfiles"], ["pnpm-lock.yaml"])
        self.assertEqual(report["javascript"]["package_managers"], ["pnpm"])
        self.assertEqual(report["javascript"]["package_files"], ["package.json"])

    def test_prepare_calls_only_managed_wrapper_for_javascript(self):
        (self.root / "src/package.json").write_text("{}", encoding="utf-8")
        report = MODULE.discover(self.root, ["src"])
        wrapper_result = subprocess.CompletedProcess(
            ["t3code-test"], 0, '{"run_id":"case-123","guest_path":"/tmp/case"}\n', ""
        )
        with patch.object(MODULE.subprocess, "run") as run:
            run.return_value = wrapper_result
            result = MODULE.prepare(report, "case-123")
        self.assertEqual(result, {"run_id": "case-123", "guest_path": "/tmp/case"})
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["t3code-test", "prepare"])
        self.assertEqual(command[command.index("--run-id") + 1], "case-123")
        self.assertNotIn("--include-path", command)
        self.assertTrue(run.call_args.kwargs["capture_output"])

    def test_prepare_rejects_invalid_runner_json(self):
        report = MODULE.discover(self.root, [])
        report["javascript"]["detected"] = True
        with patch.object(MODULE.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess(
                ["t3code-test"], 0, "not json", ""
            )
            with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
                MODULE.prepare(report, "case-123")
        run.assert_called_once()

    def test_prepare_refuses_non_javascript_without_invoking_wrapper(self):
        report = MODULE.discover(self.root, [])
        with (
            patch.object(MODULE.subprocess, "run") as run,
            self.assertRaisesRegex(ValueError, "only for JavaScript projects"),
        ):
            MODULE.prepare(report, "case-123")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
