"""Exercise the kagutsuchi helper and `just export-keys` against stub devices.

The stubs keep LUKS and mount state in files, so the scripts' identity checks
run against real paths without cryptsetup, root or a USB stick.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HELPER = Path(sys.argv.pop(1)).read_text()
JUSTFILE = Path(sys.argv.pop(1)).read_text()
STUB = r"""
import json
import os
from pathlib import Path
import sys

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
state = Path(os.environ["STATE"])
with (state / "log").open("a") as log:
    log.write(json.dumps([tool, *args]) + "\n")
if os.environ.get("FAIL_TOOL") in (tool, tool + ":" + (args[0] if args else "")):
    sys.exit(9)
backing, mounted = state / "backing", state / "mounted"
if tool == "cryptsetup" and args[0] == "status":
    if not backing.exists():
        sys.exit(4)
    print(f"/dev/mapper/{args[1]} is active.\n  type:    LUKS2\n  device:  {backing.read_text()}")
elif tool == "cryptsetup" and args[0] == "open":
    backing.write_text(args[1])
    Path(os.environ["MAPPER"]).touch()
elif tool == "cryptsetup" and args[0] == "close":
    backing.unlink()
    Path(os.environ["MAPPER"]).unlink()
elif tool == "mount":
    mounted.write_text(args[0])
elif tool == "umount":
    mounted.unlink()
elif tool == "mountpoint":
    sys.exit(0 if mounted.exists() else 1)
elif tool == "findmnt":
    if not mounted.exists():
        sys.exit(1)
    print(mounted.read_text())
elif tool == "sudo":
    # The build sandbox has no /usr/bin/env for the helper's shebang.
    if args[0].endswith(".sh"):
        args = ["bash", *args]
    os.execvp(args[0], args)
"""


def recipe(name):
    """The body of a just recipe, unindented."""
    match = re.search(rf"^{name}:\n((?:  .*\n|\n)+)", JUSTFILE, re.M)
    return "".join(line[2:] for line in match[1].splitlines(keepends=True))


class Fixture(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.stick = self.root / "sdb1"
        self.other = self.root / "sdc1"
        self.stick.touch()
        self.other.touch()
        self.uuid_link = self.root / "by-uuid"
        self.uuid_link.symlink_to(self.stick)
        self.mapper = self.root / "mapper-kagutsuchi"
        self.mount = self.root / "kagutsuchi"
        tools = self.root / "bin"
        tools.mkdir()
        stub = tools / "stub"
        stub.write_text(f"#!{sys.executable}\n{STUB}")
        stub.chmod(0o755)
        for tool in ("cryptsetup", "mount", "umount", "mountpoint", "findmnt", "sudo"):
            (tools / tool).symlink_to(stub)
        self.helper = self.root / "key-helper.sh"
        self.helper.write_text(
            HELPER.replace("/dev/disk/by-uuid/$uuid", str(self.uuid_link))
            .replace("/dev/mapper/$name", str(self.mapper))
            .replace("mountpoint=/kagutsuchi", f"mountpoint={self.mount}")
        )
        self.helper.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{tools}:{os.environ['PATH']}",
            "STATE": str(self.state),
            "MAPPER": str(self.mapper),
        }

    def opened_by(self, device):
        (self.state / "backing").write_text(str(device))
        self.mapper.touch()

    def mounted_from(self, source):
        (self.state / "mounted").write_text(str(source))

    def calls(self):
        log = self.state / "log"
        lines = log.read_text().splitlines() if log.exists() else []
        return [json.loads(line) for line in lines]

    def run_script(self, script, *args, **env):
        (self.state / "log").unlink(missing_ok=True)
        return subprocess.run(
            [shutil.which("bash"), str(script), *args],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )


class HelperTests(Fixture):
    def test_open_and_close_own_stick(self):
        result = self.run_script(self.helper, "open")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            ["cryptsetup", "open", str(self.uuid_link), "kagutsuchi"], self.calls()
        )
        self.assertEqual((self.state / "mounted").read_text(), str(self.mapper))
        result = self.run_script(self.helper, "close")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["cryptsetup", "close", "kagutsuchi"], self.calls())
        self.assertFalse(self.mapper.exists())

    def test_mapper_from_another_device_is_neither_used_nor_closed(self):
        self.opened_by(self.other)
        for action in ("open", "close"):
            with self.subTest(action):
                result = self.run_script(self.helper, action)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                tools = [c[0] + ":" + c[1] for c in self.calls() if len(c) > 1]
                self.assertNotIn("cryptsetup:close", tools)
                self.assertNotIn("cryptsetup:open", tools)
                self.assertFalse(any(c[0] == "mount" for c in self.calls()))
                self.assertTrue(self.mapper.exists())

    def test_foreign_mount_is_neither_trusted_nor_unmounted(self):
        self.opened_by(self.stick)
        self.mounted_from(self.other)
        for action in ("open", "close"):
            with self.subTest(action):
                result = self.run_script(self.helper, action)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse(any(c[0] == "umount" for c in self.calls()))
                self.assertTrue((self.state / "mounted").exists())

    def test_missing_stick_is_not_accepted_for_an_open_mapper(self):
        self.opened_by(self.stick)
        self.uuid_link.unlink()
        result = self.run_script(self.helper, "open")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(any(c[0] == "mount" for c in self.calls()))


class ExportKeysTests(Fixture):
    def setUp(self):
        super().setUp()
        self.ssh = self.root / "persist-ssh"
        self.home = self.root / "home"
        (self.home / ".config/sops/age").mkdir(parents=True)
        (self.home / ".config/sops/age/keys.txt").write_text("fixture")
        (self.home / ".ssh").mkdir(parents=True)
        self.ssh.mkdir()
        for path in (
            self.ssh / "ssh_host_ed25519_key",
            self.home / ".ssh/id_ed25519",
            self.home / ".ssh/id_ed25519_inari",
        ):
            path.write_text("synthetic private key\n")
            path.chmod(0o644)
            Path(f"{path}.pub").write_text("synthetic public key\n")
        (self.ssh / "ssh_known_hosts").write_text("not a host key\n")
        self.script = self.root / "export-keys.sh"
        self.script.write_text(
            recipe("export-keys")
            .replace("scripts/recovery/kagutsuchi.sh", str(self.helper))
            .replace("{{hostname}}", "fixture")
            .replace("/dev/mapper/kagutsuchi", str(self.mapper))
            .replace("/persist/state/etc/ssh", str(self.ssh))
            .replace("/kagutsuchi", str(self.mount))
        )
        self.env["HOME"] = str(self.home)
        self.exported = self.mount / "secrets/fixture"

    def test_exports_private_keys_privately_and_locks_what_it_opened(self):
        self.mount.mkdir()
        result = self.run_script(self.script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["cryptsetup", "close", "kagutsuchi"], self.calls())
        for name in ("ssh_host_ed25519_key", "id_ed25519", "id_ed25519_inari"):
            self.assertEqual(stat.S_IMODE((self.exported / name).stat().st_mode), 0o600)
            pub = self.exported / f"{name}.pub"
            self.assertEqual(stat.S_IMODE(pub.stat().st_mode), 0o644)
        self.assertFalse((self.exported / "ssh_known_hosts").exists())
        self.assertEqual(
            stat.S_IMODE((self.exported / "pilot.age").stat().st_mode), 0o600
        )
        self.assertFalse((self.exported / "disk.key").exists())
        self.assertIn("disk encryption key", result.stdout)

    def test_already_open_stick_stays_open(self):
        self.mount.mkdir()
        self.opened_by(self.stick)
        self.mounted_from(self.mapper)
        result = self.run_script(self.script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(c[:2] == ["cryptsetup", "close"] for c in self.calls()))
        self.assertTrue((self.state / "mounted").exists())

    def test_existing_unmounted_mapper_is_not_closed(self):
        self.mount.mkdir()
        self.opened_by(self.stick)
        result = self.run_script(self.script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.mapper.exists())
        self.assertFalse((self.state / "mounted").exists())

    def test_wrong_mount_receives_no_keys(self):
        self.mount.mkdir()
        self.opened_by(self.stick)
        self.mounted_from(self.other)
        result = self.run_script(self.script)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.exported.exists())

    def test_failed_copy_still_locks_the_stick(self):
        self.mount.mkdir()
        (self.home / ".ssh/id_ed25519").chmod(0)
        result = self.run_script(self.script)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(["cryptsetup", "close", "kagutsuchi"], self.calls())
        self.assertFalse(self.mapper.exists())


if __name__ == "__main__":
    unittest.main()
