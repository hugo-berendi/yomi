import importlib.util
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tomllib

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

    def init_fixture(self):
        def git(*args):
            return MODULE.git(self.root, *args, isolated=True)

        git("init", "--quiet", "--template=")
        (self.root / ".gitignore").write_text("ignored.txt\n")
        (self.root / "src/package.json").write_text("{}")
        (self.root / "deleted.txt").write_text("committed")
        (self.root / "hako.toml").write_text("# original configuration")
        git("add", ".")
        git(
            "-c",
            "user.name=Test Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--quiet",
            "--message=fixture",
        )
        return git("rev-parse", "HEAD").decode().strip()

    def test_prepare_only_shares_disposable_snapshot(self):
        commit = self.init_fixture()
        (self.root / "deleted.txt").unlink()
        (self.root / "src/package.json").write_text("staged version")
        MODULE.git(self.root, "add", "src/package.json", isolated=True)
        (self.root / "src/package.json").write_text("latest working-tree version")
        (self.root / "src/new.js").write_text("new file")
        (self.root / "src/new.js").chmod(0o751)
        (self.root / "src/alias").symlink_to("new.js")
        (self.root / "ignored.txt").write_text("ignored")
        (self.root / ".env").write_text("secret")
        (self.root / "fixture.txt").write_text(
            "-----BEGIN PRIVATE KEY-----\n" + "A" * 24 + "\n-----END PRIVATE KEY-----"
        )
        report = MODULE.discover(self.root, ["src"])

        def hako_run(staging, timeout):
            self.assertNotEqual(staging, self.root)
            config = tomllib.loads((staging / "hako.toml").read_text())["vm"]["check"]
            self.assertEqual(config["project"], "copy")
            self.assertEqual(config["net"], ["none"])
            self.assertTrue(config["run"])
            with tarfile.open(staging / "source.tar") as archive:
                self.assertEqual(
                    sorted(archive.getnames()),
                    [
                        ".gitignore",
                        "hako.toml",
                        "src/alias",
                        "src/new.js",
                        "src/package.json",
                    ],
                )
                self.assertEqual(archive.getmember("src/alias").linkname, "new.js")
                self.assertEqual(archive.getmember("src/new.js").mode, 0o751)
                with archive.extractfile("src/package.json") as entry:
                    self.assertEqual(entry.read(), b"latest working-tree version")
            return subprocess.CompletedProcess([], 0, "/work/source\n", "")

        before = MODULE.git(self.root, "status", "--porcelain")
        with patch.object(MODULE, "hako_run", side_effect=hako_run) as run:
            result = MODULE.prepare(report, "case-123")
        self.assertEqual(result["source"]["commit"], commit)
        self.assertEqual(
            result["source"]["omitted_likely_secrets"], [".env", "fixture.txt"]
        )
        self.assertEqual(result["cleanup"], "removed")
        self.assertFalse(run.call_args.args[0].exists())
        self.assertEqual(MODULE.git(self.root, "status", "--porcelain"), before)

    def test_prepare_refuses_tracked_likely_secret_and_escaping_symlink(self):
        self.init_fixture()
        env_file = self.root / ".env"
        env_file.write_text("secret")
        MODULE.git(self.root, "add", ".env", isolated=True)
        report = MODULE.discover(self.root, [])
        with patch.object(MODULE, "hako_run") as run:
            with self.assertRaisesRegex(ValueError, "tracked likely-secret"):
                MODULE.prepare(report, "case-123")
            MODULE.git(self.root, "rm", "--cached", ".env", isolated=True)
            (self.root / "escape").symlink_to("../outside")
            with self.assertRaisesRegex(ValueError, "symlink escapes"):
                MODULE.prepare(report, "case-123")
        run.assert_not_called()

    def test_prepare_reports_hako_failure(self):
        self.init_fixture()
        report = MODULE.discover(self.root, [])
        with (
            patch.object(
                MODULE,
                "hako_run",
                return_value=subprocess.CompletedProcess(
                    [], 1, "", "hako: unavailable"
                ),
            ),
            self.assertRaisesRegex(RuntimeError, "hako: unavailable"),
        ):
            MODULE.prepare(report, "case-123")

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
