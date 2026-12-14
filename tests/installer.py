"""Exercise the recovery installer without disks, keys or privileged commands."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INSTALLER = Path(sys.argv.pop(1)).read_text()
STUB = r"""
import json
import os
from pathlib import Path
import sys

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with Path(os.environ["COMMAND_LOG"]).open("a") as log:
    log.write(json.dumps([tool, *args]) + "\n")
operation = tool + (":" + args[0] if args else "")
if os.environ.get("FAIL_TOOL") in (tool, operation):
    sys.exit(int(os.environ["FAIL_STATUS"]))
if tool == "mountpoint":
    sys.exit(0 if os.environ.get("KEYS_ALREADY_OPEN") == "1" else 1)
if tool == "nixos-generate-config" and not os.environ.get("EMPTY_HARDWARE"):
    print("# generated fixture\n{}")
if operation == "nix:eval":
    print(os.environ.get("PILOT_KEYS", "hugob\nid_ed25519"), end="")
if operation == "nix:build":
    print("/nix/store/fixture-system")
"""


def ssh_key(path, passphrase=""):
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", path],
        check=True,
    )


def operation(call):
    return call[0] + (":" + call[1] if len(call) > 1 else "")


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.repo = self.root / "repo"
        # live.sh finds the repository root two levels up, from scripts/recovery.
        scripts = self.repo / "scripts/recovery"
        scripts.mkdir(parents=True)
        self.hardware = self.repo / "hosts/nixos/fixture/hardware/generated.nix"
        self.hardware.parent.mkdir(parents=True)
        self.hardware.write_text("# previous hardware\n{}\n")
        keys = self.root / "keys"
        self.keys = keys / "fixture"
        self.keys.mkdir(parents=True)
        partitions = self.repo / "hosts/nixos/fixture/filesystems/partitions.nix"
        partitions.parent.mkdir()
        partitions.write_text(f'{{keylocation = "file://{self.keys}/disk.key";}}\n')
        ssh_key(self.keys / "id_ed25519")
        ssh_key(self.keys / "ssh_host_ed25519_key")
        subprocess.run(
            ["age-keygen", "-o", self.keys / "pilot.age"],
            check=True,
            capture_output=True,
        )
        (self.keys / "disk.key").write_text("synthetic fixture passphrase\n")
        self.target = self.root / "target"
        passwd = self.target / "etc/passwd"
        passwd.parent.mkdir(parents=True)
        passwd.write_text(f"hugob:x:{os.getuid()}:{os.getgid()}::/home/hugob:/bin/sh\n")
        self.script = scripts / "live.sh"
        self.script.write_text(
            INSTALLER.replace("/tmp/disk.key", str(self.root / "disk.key"))
            .replace("/mnt", str(self.target))
            .replace("/kagutsuchi/secrets", str(keys))
        )
        tools = self.root / "bin"
        tools.mkdir()
        stub = tools / "stub"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        for tool in (
            "git",
            "nix",
            "nixos-generate-config",
            "nixos-install",
            "nixos-enter",
            "mountpoint",
            "zpool",
        ):
            (tools / tool).symlink_to(stub)
        (scripts / "kagutsuchi.sh").symlink_to(stub)
        self.log = self.root / "commands.jsonl"
        self.env = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "COMMAND_LOG": str(self.log),
        }

    def run_installer(self, *args, **env):
        self.log.unlink(missing_ok=True)
        result = subprocess.run(
            [shutil.which("bash"), str(self.script), *args],
            # The script must find the checkout even when invoked elsewhere.
            cwd=self.root,
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        calls = (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )
        return result, calls

    def assert_stopped_before(self, result, calls, forbidden):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("All done!", result.stdout)
        self.assertFalse(
            any(operation(c) == forbidden or c[0] == forbidden for c in calls),
            calls,
        )

    def test_invalid_arguments_do_not_open_keys_or_run_disko(self):
        for args in (
            (),
            ("missing", "mount"),
            ("../fixture", "disko"),
            ("fixture", "invalid"),
            ("fixture", "mount", "invalid"),
            ("fixture", "mount", ""),
        ):
            with self.subTest(args=args):
                result, calls = self.run_installer(*args)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(calls, [])

    def test_required_failures_stop_the_sequence(self):
        for tool, status, action, forbidden in (
            ("nix:flake", 13, "install", "kagutsuchi.sh"),
            ("kagutsuchi.sh:open", 17, "install", "nixos-generate-config"),
            ("nix:eval", 19, "install", "nix:run"),
            ("nixos-generate-config", 23, "install", "nix:run"),
            ("git:add", 29, "install", "nix:run"),
            ("nix:build", 31, "install", "nix:run"),
            ("nix:run", 37, "install", "nixos-install"),
            ("nixos-install", 41, "install", "nixos-enter"),
            ("nixos-enter", 43, "enter", "nixos-install"),
            ("kagutsuchi.sh:close", 47, "enter", "nixos-install"),
        ):
            with self.subTest(tool=tool):
                previous = self.hardware.read_bytes()
                result, calls = self.run_installer(
                    "fixture",
                    "mount",
                    action,
                    FAIL_TOOL=tool,
                    FAIL_STATUS=str(status),
                )
                self.assert_stopped_before(result, calls, forbidden)
                if tool == "nixos-generate-config":
                    self.assertEqual(self.hardware.read_bytes(), previous)
                if tool != "nix:flake":
                    self.assertIn(["kagutsuchi.sh", "close"], calls)

    def test_system_is_built_before_disko_and_installed_as_built(self):
        result, calls = self.run_installer("fixture", "disko", "install")
        self.assertEqual(result.returncode, 0, result.stderr)
        order = [operation(c) for c in calls]
        tools = [c[0] for c in calls]
        self.assertLess(order.index("nix:build"), order.index("nix:run"))
        self.assertLess(tools.index("nixos-generate-config"), order.index("nix:run"))
        self.assertIn(["nixos-install", "--system", "/nix/store/fixture-system"], calls)

    def test_missing_luks_password_stops_before_disko(self):
        partitions = self.repo / "hosts/nixos/fixture/filesystems/partitions.nix"
        partitions.write_text(f'{{passwordFile = "{self.root}/disk.key";}}\n')
        result, calls = self.run_installer("fixture", "disko", "install")
        self.assert_stopped_before(result, calls, "nix:run")

    def test_unusable_keys_stop_before_disko(self):
        def encrypted_host_key(keys):
            host_key = keys / "ssh_host_ed25519_key"
            host_key.unlink()
            Path(f"{host_key}.pub").unlink()
            ssh_key(host_key, "passphrase")

        cases = {
            "missing pilot age key": lambda k: (k / "pilot.age").unlink(),
            "short passphrase": lambda k: (k / "disk.key").write_text("short\n"),
            "long passphrase": lambda k: (k / "disk.key").write_text("x" * 513),
            "missing passphrase": lambda k: (k / "disk.key").unlink(),
            "encrypted host key": encrypted_host_key,
            "public key as identity": lambda k: shutil.copy(
                k / "id_ed25519.pub", k / "id_ed25519"
            ),
            "corrupt identity": lambda k: (k / "id_ed25519").write_text(
                "-----BEGIN OPENSSH PRIVATE KEY-----\nnot a key\n"
            ),
            "missing pilot identity": lambda k: None,
        }
        for name, damage in cases.items():
            with self.subTest(name):
                self.setUp()
                damage(self.keys)
                env = {}
                if name == "missing pilot identity":
                    env["PILOT_KEYS"] = "hugob\nid_ed25519_inari\nid_ed25519"
                result, calls = self.run_installer("fixture", "disko", "install", **env)
                self.assert_stopped_before(result, calls, "nix:run")
                self.assertIn(["kagutsuchi.sh", "close"], calls)

    def test_passphrase_protected_identity_is_accepted(self):
        for name in ("id_ed25519", "id_ed25519.pub"):
            (self.keys / name).unlink()
        ssh_key(self.keys / "id_ed25519", "pilot passphrase")
        result, _ = self.run_installer("fixture", "disko", "install")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_passphrase_is_only_checked_where_disko_reads_it(self):
        (self.keys / "disk.key").write_text("short\n")
        result, _ = self.run_installer("fixture", "mount", "enter")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_success_stages_only_hardware_and_closes_owned_keys(self):
        for _ in range(2):
            result, calls = self.run_installer("fixture", "mount", "install")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("All done!", result.stdout)
            self.assertEqual(
                [call for call in calls if call[0] == "git"],
                [["git", "add", "--", "hosts/nixos/fixture/hardware/generated.nix"]],
            )
            self.assertIn(["kagutsuchi.sh", "close"], calls)
            self.assertEqual(self.hardware.read_text(), "# generated fixture\n{}\n")
            self.assertTrue(
                (self.target / "persist/state/etc/ssh/ssh_host_ed25519_key").is_file()
            )

    def test_pilot_keys_are_private_and_owned_by_the_pilot(self):
        other = self.target / "persist/state/ssh/home/other"
        other.mkdir(parents=True)
        ssh_key(self.keys / "id_ed25519_inari")
        result, _ = self.run_installer(
            "fixture",
            "mount",
            "install",
            PILOT_KEYS="hugob\nid_ed25519_inari\nid_ed25519",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        ssh = self.target / "persist/state/ssh/home/hugob/.ssh"
        age = self.target / "persist/state/sops/home/hugob/.config/sops/age/keys.txt"
        self.assertEqual(stat.S_IMODE(age.stat().st_mode), 0o600)
        self.assertEqual(age.stat().st_uid, os.getuid())
        for directory in (ssh.parent, ssh, age.parent):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(directory.stat().st_uid, os.getuid())
        for name in ("id_ed25519", "id_ed25519_inari"):
            self.assertEqual(stat.S_IMODE((ssh / name).stat().st_mode), 0o600)
            self.assertEqual((ssh / name).stat().st_uid, os.getuid())
        self.assertEqual(stat.S_IMODE((ssh / "id_ed25519.pub").stat().st_mode), 0o644)
        # Another user's home must not receive the pilot's private keys.
        self.assertEqual(list(other.iterdir()), [])
        host_key = self.target / "persist/state/etc/ssh/ssh_host_ed25519_key"
        self.assertEqual(stat.S_IMODE(host_key.stat().st_mode), 0o600)

    def test_missing_pilot_account_installs_no_root_owned_keys(self):
        (self.target / "etc/passwd").write_text("root:x:0:0::/root:/bin/sh\n")
        result, calls = self.run_installer("fixture", "mount", "install")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse((self.target / "persist/state/ssh/home/hugob").exists())
        self.assertIn(["kagutsuchi.sh", "close"], calls)

    def test_preexisting_key_mount_is_left_open(self):
        result, calls = self.run_installer(
            "fixture", "mount", "enter", KEYS_ALREADY_OPEN="1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(["kagutsuchi.sh", "close"], calls)

    def test_empty_hardware_output_keeps_previous_file(self):
        previous = self.hardware.read_bytes()
        result, calls = self.run_installer(
            "fixture", "mount", "install", EMPTY_HARDWARE="1"
        )
        self.assert_stopped_before(result, calls, "git")
        self.assertEqual(self.hardware.read_bytes(), previous)
        self.assertIn(["kagutsuchi.sh", "close"], calls)


if __name__ == "__main__":
    unittest.main()
