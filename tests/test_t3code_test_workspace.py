import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts/ops"))
import t3code_workspace as workspace
from t3code_workspace import core


def git(directory, *args):
    return subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class WorkspaceTests(unittest.TestCase):
    def make_repo(self, root):
        repo = root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.invalid")
        (repo / "tracked.txt").write_text("base\n")
        executable = repo / "run.sh"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "base")
        return repo

    def test_prepare_receive_restores_dirty_snapshot_and_git_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            (repo / "tracked.txt").write_text("unstaged\n")
            git(repo, "add", "tracked.txt")
            (repo / "tracked.txt").write_text("staged-then-unstaged\n")
            (repo / "run.sh").unlink()
            (repo / "untracked.txt").write_text("untracked\n")
            (repo / "link").symlink_to("untracked.txt")
            archive = root / "snapshot.tar"
            workspace.prepare(repo, "run-1", archive)

            target = root / "workspaces"
            workspace.receive(archive, target, "run-1")
            restored = target / "run-1"
            self.assertEqual(
                (restored / "tracked.txt").read_text(), "staged-then-unstaged\n"
            )
            self.assertFalse((restored / "run.sh").exists())
            self.assertEqual((restored / "untracked.txt").read_text(), "untracked\n")
            self.assertTrue((restored / "link").is_symlink())
            self.assertEqual(
                git(restored, "log", "-1", "--format=%an").stdout.strip(), "Test User"
            )
            manifest = json.loads((restored / ".git/t3-test/manifest.json").read_text())
            self.assertEqual(
                manifest["commit"], git(repo, "rev-parse", "HEAD").stdout.strip()
            )

    def test_transfer_omits_old_history_and_preserves_tracked_status(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            secret = repo / ".env"
            secret.write_text("TOKEN=historical-only\n")
            git(repo, "add", ".env")
            git(repo, "commit", "-qm", "temporary secret")
            old_secret_blob = git(repo, "rev-parse", "HEAD:.env").stdout.strip()
            git(repo, "rm", ".env")
            git(repo, "commit", "-qm", "remove temporary secret")
            (repo / "staged-new.txt").write_text("staged\n")
            git(repo, "add", "staged-new.txt")
            (repo / "untracked.txt").write_text("untracked\n")
            # Committed, then dropped from the index but kept on disk.
            (repo / "id_ed25519").write_text("committed key\n")
            git(repo, "add", "id_ed25519")
            git(repo, "commit", "-qm", "commit a key")
            key_blob = git(repo, "rev-parse", "HEAD:id_ed25519").stdout.strip()
            git(repo, "rm", "-q", "--cached", "id_ed25519")
            git(repo, "rm", "-q", "run.sh")
            git(repo, "rm", "-q", "--cached", "tracked.txt")

            archive = root / "snapshot.tar"
            workspace.prepare(repo, "run-1", archive)
            target = root / "workspaces"
            workspace.receive(archive, target, "run-1")
            restored = target / "run-1"

            self.assertNotEqual(
                git(restored, "rev-parse", "HEAD").stdout.strip(),
                git(repo, "rev-parse", "HEAD").stdout.strip(),
            )
            self.assertEqual(git(restored, "log", "-1", "--format=%P").stdout, "\n")
            for blob in (old_secret_blob, key_blob):
                self.assertNotEqual(
                    subprocess.run(
                        ["git", "-C", str(restored), "cat-file", "-e", blob],
                        check=False,
                        capture_output=True,
                    ).returncode,
                    0,
                )
            self.assertFalse((restored / "id_ed25519").exists())
            self.assertEqual((restored / "tracked.txt").read_text(), "base\n")
            self.assertEqual(
                json.loads((restored / ".git/t3-test/manifest.json").read_text())[
                    "commit"
                ],
                git(repo, "rev-parse", "HEAD").stdout.strip(),
            )
            # Same index as the source: staged new file only, no untracked file.
            self.assertEqual(git(restored, "ls-files").stdout, "staged-new.txt\n")
            self.assertEqual(git(repo, "ls-files").stdout, "staged-new.txt\n")

    def test_prepare_rejects_tracked_secret_without_explicit_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = self.make_repo(Path(directory))
            secret = repo / ".env"
            secret.write_text("TOKEN=secret\n")
            git(repo, "add", secret.name)
            with self.assertRaises(workspace.WorkspaceError):
                workspace.prepare(repo, "run-1", Path(directory) / "snapshot.tar")
            workspace.prepare(
                repo,
                "run-1",
                Path(directory) / "selected.tar",
                include_paths=[".env"],
            )

    def test_prepare_sends_ciphertext_and_certificates_but_not_keys(self):
        certificate = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            (repo / "secrets.yaml").write_text(
                "token: ENC[AES256_GCM,data:abc,type:str]\n"
                "sops:\n    age:\n        - recipient: age1example\n"
                "    mac: ENC[AES256_GCM,data:def,type:str]\n"
            )
            (repo / "cert.pem").write_text(certificate)
            git(repo, "add", "secrets.yaml", "cert.pem")
            workspace.prepare(repo, "run-1", root / "snapshot.tar")
            workspace.receive(root / "snapshot.tar", root / "workspaces", "run-1")
            restored = root / "workspaces/run-1"
            self.assertTrue((restored / "secrets.yaml").is_file())
            self.assertTrue((restored / "cert.pem").is_file())
            (repo / "plain").mkdir()
            for name, text in (
                ("plain/secrets.yaml", "token: hunter2\n"),
                (
                    "key.pem",
                    certificate
                    + "-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----\n",
                ),
            ):
                (repo / name).write_text(text)
                git(repo, "add", name)
                with self.assertRaises(workspace.WorkspaceError):
                    workspace.prepare(repo, "run-2", root / "refused.tar")
                git(repo, "rm", "-q", "--cached", name)
                (repo / name).unlink()

    def test_prepare_rejects_symlink_chain_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            (repo / "folder").mkdir()
            (repo / "inside").mkdir()
            (repo / "folder/link").symlink_to("../inside")
            # Lexically stays inside the root, but resolving link before '..'
            # walks above it. Checking each link's spelling misses this case.
            (repo / "escape").symlink_to("folder/link/../..")
            with self.assertRaises(workspace.WorkspaceError):
                workspace.prepare(repo, "run-1", root / "snapshot.tar")

    def test_receive_rejects_traversal_and_unsafe_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "bad.tar"
            with tarfile.open(archive, "w") as tar:
                for name, content in (
                    ("manifest.json", b"{}"),
                    ("git.bundle", b"not a bundle"),
                    ("tree/../../escape", b"bad"),
                ):
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    tar.addfile(info, __import__("io").BytesIO(content))
            with self.assertRaises(workspace.WorkspaceError):
                workspace.receive(archive, Path(directory) / "root", "run-1")

    def test_runs_queue_while_receive_and_cleanup_go_ahead(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            archive = root / "snapshot.tar"
            workspace.prepare(repo, "run-1", archive)
            work_root = root / "workspaces"
            for run_id in ("run-1", "run-2"):
                workspace.receive(archive, work_root, run_id)
            done = root / "first-done"
            slow = f"import pathlib, time; time.sleep(2); pathlib.Path({str(done)!r}).touch()"
            first = threading.Thread(
                target=workspace.run,
                args=(work_root, "run-1", 10, [sys.executable, "-c", slow]),
            )
            first.start()
            for _ in range(200):
                if core._busy(work_root / "run-1"):
                    break
                time.sleep(0.01)
            # Neither waits for the running test.
            workspace.receive(archive, work_root, "run-3")
            workspace.cleanup(work_root, "run-2")
            self.assertFalse(done.exists())
            with self.assertRaises(workspace.WorkspaceError):
                workspace.cleanup(work_root, "run-1")
            self.assertTrue(workspace.status(work_root)[0]["active"])
            # A second test starts only after the first has finished.
            check = f"import pathlib, sys; sys.exit(0 if pathlib.Path({str(done)!r}).exists() else 1)"
            result = workspace.run(
                work_root, "run-3", 10, [sys.executable, "-c", check]
            )
            first.join()
            self.assertEqual(result["exit_code"], 0)
            self.assertFalse(workspace.status(work_root)[0]["active"])

    def test_run_records_timeout_and_cleanup_stays_inside_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            archive = root / "snapshot.tar"
            workspace.prepare(repo, "run-1", archive)
            work_root = root / "workspaces"
            workspace.receive(archive, work_root, "run-1")
            result = workspace.run(
                work_root,
                "run-1",
                0.1,
                [sys.executable, "-c", "import time; time.sleep(10)"],
            )
            self.assertTrue(result["timed_out"])
            self.assertNotEqual(result["exit_code"], 0)
            self.assertTrue((work_root / "run-1" / ".git/t3-test/run.json").exists())
            with self.assertRaises(workspace.WorkspaceError):
                workspace.cleanup(work_root, "../run-1")
            workspace.cleanup(work_root, "run-1")
            self.assertFalse((work_root / "run-1").exists())

    def test_receive_prunes_workspaces_idle_for_a_week(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = self.make_repo(root)
            archive = root / "snapshot.tar"
            workspace.prepare(repo, "run-1", archive)
            work_root = root / "workspaces"
            workspace.receive(archive, work_root, "old")
            workspace.receive(archive, work_root, "recent")
            stale = time.time() - 8 * 86400
            metadata = work_root / "old/.git/t3-test"
            for path in [metadata, *metadata.iterdir()]:
                os.utime(path, (stale, stale))
            workspace.receive(archive, work_root, "new")
            self.assertEqual(
                sorted(p.name for p in work_root.iterdir() if p.name[0] != "."),
                ["new", "recent"],
            )

    def test_cleanup_falls_back_to_sudo_for_root_owned_files(self):
        with (
            mock.patch.object(core.shutil, "rmtree", side_effect=PermissionError),
            mock.patch.object(core.subprocess, "run") as run,
        ):
            core._remove(Path("/home/agent/test-workspaces/run-1"))
        self.assertEqual(
            run.call_args.args[0],
            ["sudo", "-n", "rm", "-rf", "--", "/home/agent/test-workspaces/run-1"],
        )
        self.assertTrue(run.call_args.kwargs["check"])


if __name__ == "__main__":
    unittest.main()
