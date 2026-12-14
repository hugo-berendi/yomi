"""Guards that must hold before yomi-recover writes to a disk or installs keys.

Nothing here needs root, disks or real key material.
"""

import contextlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("recover", sys.argv.pop(1))
recover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recover)
RealTemporaryDirectory = tempfile.TemporaryDirectory


def ssh_key(path, kind="ed25519", passphrase=""):
    subprocess.run(
        ["ssh-keygen", "-q", "-t", kind, "-N", passphrase, "-f", path], check=True
    )


class Stop(Exception):
    pass


class Case(unittest.TestCase):
    def setUp(self):
        work = RealTemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)


class DiskIdentityTests(Case):
    info = {
        "name": "/dev/vdc",
        "model": "fixture",
        "size": 3 * 1024**3,
        "serial": "SERIAL",
        "wwn": None,
        "log-sec": 512,
        "rdev": 0xFC20,
        "mountpoints": [None],
    }

    def same(self, **changes):
        current = {**self.info, **changes}
        with (
            patch.object(recover, "disk_info", return_value=current),
            patch.object(recover, "pool_devices", return_value=set()),
        ):
            return recover.same_disk("/dev/disk/by-id/fixture", self.info)

    def test_unchanged_disk_passes(self):
        self.assertEqual(self.same()["name"], "/dev/vdc")

    def test_replugged_renumbered_or_resized_disk_is_refused(self):
        for changes in (
            {"name": "/dev/vdd"},
            {"rdev": 0xFC30},
            {"serial": "OTHER"},
            {"size": 2 * 1024**3},
            {"log-sec": 4096},
            {"model": "other"},
            {"mountpoints": ["/mnt"]},
        ):
            with self.subTest(changes), self.assertRaises(recover.RecoveryError):
                self.same(**changes)

    def test_labels_are_not_cleared_on_a_changed_disk(self):
        changed = {**self.info, "rdev": 1}
        with (
            patch.object(recover, "disk_info", return_value=changed),
            patch.object(recover, "run") as run,
            self.assertRaises(recover.RecoveryError),
        ):
            recover.clear_stale_zfs_labels("/dev/vdc", self.info)
        run.assert_not_called()

    def test_opened_device_must_be_the_confirmed_one(self):
        path = self.directory / "image"
        path.write_bytes(b"\0" * 16)
        with recover.open_target({"name": path, "rdev": 0}) as target:
            self.assertEqual(target.read(4), b"\0" * 4)
        with self.assertRaises(recover.RecoveryError):
            recover.open_target({"name": path, "rdev": 1})


def make_keys(directory):
    subprocess.run(
        ["age-keygen", "-o", directory / "pilot.age"], check=True, capture_output=True
    )
    for name in ("id_ed25519", "id_ed25519_inari", "ssh_host_ed25519_key"):
        ssh_key(directory / name)
    (directory / "disk.key").write_bytes(b"fixture passphrase\n")
    return directory


class KeyTests(Case):
    def keys(self):
        return make_keys(self.directory)

    def test_passphrase_length_follows_zfs(self):
        for data in (b"12345678", b"x" * 512, b"12345678\n", b"x" * 512 + b"\n"):
            recover.check_passphrase(data, "fixture")
        for data in (b"", b"1234567", b"1234567\n", b"x" * 513, b"short\nlonger line"):
            with self.subTest(data), self.assertRaises(recover.RecoveryError):
                recover.check_passphrase(data, "fixture")

    def test_valid_install_keys_pass(self):
        keys = self.keys()
        # The pilot may protect a personal key; the host key cannot have one.
        for name in ("id_ed25519", "id_ed25519.pub"):
            (keys / name).unlink()
        ssh_key(keys / "id_ed25519", passphrase="pilot passphrase")
        recover.check_install_keys(keys, ["id_ed25519_inari", "id_ed25519"])

    def test_unusable_install_keys_are_refused(self):
        def encrypted_host(keys):
            for name in ("ssh_host_ed25519_key", "ssh_host_ed25519_key.pub"):
                (keys / name).unlink()
            ssh_key(keys / "ssh_host_ed25519_key", passphrase="secret")

        def rsa_host(keys):
            for name in ("ssh_host_ed25519_key", "ssh_host_ed25519_key.pub"):
                (keys / name).unlink()
            ssh_key(keys / "ssh_host_ed25519_key", kind="rsa")

        damage = {
            "invalid age key": lambda k: (k / "pilot.age").write_text("invalid"),
            "short disk key": lambda k: (k / "disk.key").write_bytes(b"short"),
            "no disk key": lambda k: (k / "disk.key").unlink(),
            "encrypted host key": encrypted_host,
            "rsa host key": rsa_host,
            "public key as identity": lambda k: (k / "id_ed25519").write_bytes(
                (k / "id_ed25519.pub").read_bytes()
            ),
            "corrupt identity": lambda k: (k / "id_ed25519").write_bytes(
                b"-----BEGIN OPENSSH PRIVATE KEY-----\nnot a key\n"
            ),
            "missing inari identity": lambda k: (k / "id_ed25519_inari").unlink(),
        }
        for name, change in damage.items():
            with self.subTest(name):
                self.setUp()
                keys = self.keys()
                change(keys)
                with self.assertRaises(recover.RecoveryError):
                    recover.check_install_keys(keys, ["id_ed25519_inari", "id_ed25519"])

    def test_pilot_keys_are_owned_by_the_pilot_and_private(self):
        keys = self.keys()
        target = self.directory / "mnt"
        (target / "etc").mkdir(parents=True)
        (target / "etc/passwd").write_text(
            f"root:x:0:0::/root:/bin/sh\nhugob:x:{os.getuid()}:{os.getgid()}::/home/hugob:/bin/sh\n"
        )
        (keys / "id_ed25519").chmod(0o644)
        recover.install_pilot_keys(keys, target, "hugob")
        ssh = target / "persist/state/ssh/home/hugob/.ssh"
        age = target / "persist/state/sops/home/hugob/.config/sops/age/keys.txt"
        self.assertEqual(stat.S_IMODE(age.stat().st_mode), 0o600)
        self.assertEqual(age.stat().st_uid, os.getuid())
        for name in ("id_ed25519", "id_ed25519_inari"):
            self.assertEqual(stat.S_IMODE((ssh / name).stat().st_mode), 0o600)
            self.assertEqual((ssh / name).stat().st_uid, os.getuid())
        self.assertEqual(stat.S_IMODE((ssh / "id_ed25519.pub").stat().st_mode), 0o644)
        for directory in (ssh, ssh.parent, age.parent):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(directory.stat().st_uid, os.getuid())
        self.assertFalse((ssh / "ssh_host_ed25519_key").exists())

    def test_missing_pilot_account_installs_nothing(self):
        keys = self.keys()
        (self.directory / "mnt/etc").mkdir(parents=True)
        (self.directory / "mnt/etc/passwd").write_text("root:x:0:0::/root:/bin/sh\n")
        with self.assertRaises(recover.RecoveryError):
            recover.install_pilot_keys(keys, self.directory / "mnt", "hugob")
        self.assertFalse((self.directory / "mnt/persist").exists())

    def test_key_mapper_from_another_device_is_refused(self):
        stick, other = self.directory / "sdb1", self.directory / "sdc1"
        stick.touch()
        other.touch()
        status = SimpleNamespace(stdout=f"  type: LUKS2\n  device:  {other}\n")
        with (
            patch.object(recover, "KEY_DEVICE", str(stick)),
            patch.object(recover.subprocess, "run", return_value=status),
            self.assertRaises(recover.RecoveryError),
        ):
            recover.check_key_mapper()
        status.stdout = f"  device:  {stick}\n"
        with (
            patch.object(recover, "KEY_DEVICE", str(stick)),
            patch.object(recover.subprocess, "run", return_value=status),
        ):
            recover.check_key_mapper()


class FreshInstallOrderTests(Case):
    def keys(self):
        return make_keys(self.directory)

    def fresh(self, keys):
        source = self.directory / "source"
        source.mkdir()
        (source / "flake.lock").write_text("{}")
        info = {"name": "/dev/vdc", "serial": "S", "size": 1, "rdev": 1}
        self.calls = calls = []
        args = SimpleNamespace(
            mountpoint="/mnt",
            target="/dev/vdc",
            repo=str(source),
            identity="identity",
            confirm="S",
            tpm=False,
        )

        def confirmation(*_):
            calls.append("confirmation")
            raise Stop

        with (
            patch.object(recover, "KEYS", keys),
            patch.object(recover, "recovery_mountpoint"),
            patch.object(recover, "disk_info", return_value=info),
            patch.object(recover, "idle_disk", side_effect=lambda i, *_: i),
            patch.object(recover, "output", return_value="/nix/store/disko"),
            patch.object(recover, "check_key_mount"),
            patch.object(recover, "recipient", return_value="age1fixture"),
            patch.object(recover, "flake_archive", return_value={"path": source}),
            patch.object(recover, "git_tree"),
            patch.object(
                recover, "pilot_identities", return_value=("hugob", ["id_ed25519"])
            ),
            patch.object(
                recover,
                "build_config",
                side_effect=lambda *_: calls.append("build") or "/nix/store/system",
            ),
            patch.object(recover, "confirmation", side_effect=confirmation),
            patch.object(recover, "run", side_effect=lambda *a, **_: calls.append(a)),
            patch.object(
                recover.tempfile,
                "TemporaryDirectory",
                lambda prefix, dir: RealTemporaryDirectory(dir=self.directory),
            ),
            contextlib.suppress(Stop),
        ):
            recover.fresh_install(args)
        return calls

    def test_keys_and_system_are_checked_before_confirmation(self):
        self.assertEqual(self.fresh(self.keys()), ["build", "confirmation"])

    def test_bad_key_stops_before_build_and_confirmation(self):
        keys = self.keys()
        (keys / "disk.key").write_bytes(b"short")
        with self.assertRaises(recover.RecoveryError):
            self.fresh(keys)
        self.assertEqual(self.calls, [])


class ArchiveTests(Case):
    def test_recovery_archive_follows_only_the_secrets_link(self):
        root = self.directory / "root"
        outside = self.directory / "outside-secret"
        outside.write_text("must not be archived")
        for path in (
            "boot/zroot-recovery-key.age",
            "persist/state/etc/secrets/initrd/key",
        ):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("fixture")
        ssh = root / "persist/state/etc/ssh"
        ssh.mkdir(parents=True)
        (ssh / "ssh_host_ed25519_key").write_text("fixture")
        (ssh / "linked").symlink_to(outside)
        generation = root / "run/secrets.d/1"
        (generation / "rendered").mkdir(parents=True)
        for name in recover.SECRETS:
            (generation / name).write_text(f"secret {name}")
        (root / "run/secrets").symlink_to("secrets.d/1")
        archive = self.directory / "recovery.tar"
        with archive.open("wb") as handle:
            subprocess.run(recover.recovery_archive(root), stdout=handle, check=True)
        with tarfile.open(archive) as tar:
            members = {m.name: m for m in tar.getmembers()}
            for name in recover.SECRETS:
                member = members[f"run/secrets/{name}"]
                self.assertTrue(member.isfile())
                self.assertEqual(
                    tar.extractfile(member).read().decode(), f"secret {name}"
                )
            linked = members["persist/state/etc/ssh/linked"]
            self.assertTrue(linked.issym())
            self.assertIn("boot/zroot-recovery-key.age", members)
        (generation / "backup_password").unlink()
        with self.assertRaises(recover.RecoveryError):
            recover.recovery_archive(root)

    def test_flake_source_copy_is_writable_and_keeps_links(self):
        source = self.directory / "store-path"
        (source / "hosts").mkdir(parents=True)
        (source / "AGENTS.md").write_text("guide")
        (source / "hosts/CLAUDE.md").symlink_to("../AGENTS.md")
        (source / "big").symlink_to("/nix/store")
        for path in (source / "AGENTS.md", source / "hosts", source):
            path.chmod(0o555 if path.is_dir() else 0o444)
        self.addCleanup(lambda: [p.chmod(0o755) for p in (source, source / "hosts")])
        repo = self.directory / "repo"
        shutil.copytree(source, repo, symlinks=True)
        recover.make_writable(repo)
        (repo / "hosts/new.nix").write_text("{}")
        (repo / "AGENTS.md").write_text("rewritten")
        self.assertTrue((repo / "big").is_symlink())
        self.assertEqual(os.readlink(repo / "hosts/CLAUDE.md"), "../AGENTS.md")


class LayoutTests(Case):
    def test_encrypted_root_is_the_pool_or_its_recovered_child(self):
        for names, root in (
            (["zroot", "zroot/root", "zroot/root/persist/state"], "zroot"),
            (
                ["zroot", "zroot/recovered", "zroot/recovered/root/persist/state"],
                "zroot/recovered",
            ),
        ):
            with self.subTest(root):
                answers = {"list": "\n".join(names), "get": root}
                with patch.object(
                    recover,
                    "output",
                    side_effect=lambda *a, answers=answers: answers[a[1]],
                ):
                    self.assertEqual(recover.encrypted_root("zroot"), root)

    def test_ambiguous_or_unencrypted_root_is_refused(self):
        for names, encryption_root in (
            (
                ["zroot/root/persist/state", "zroot/recovered/root/persist/state"],
                "zroot",
            ),
            (["zroot", "zroot/root/persist/state"], "-"),
            (["zroot"], "zroot"),
        ):
            answers = {"list": "\n".join(names), "get": encryption_root}
            with (
                self.subTest(names),
                patch.object(
                    recover,
                    "output",
                    side_effect=lambda *a, answers=answers: answers[a[1]],
                ),
                self.assertRaises(recover.RecoveryError),
            ):
                recover.encrypted_root("zroot")

    def mounts(self, *entries):
        filesystems = [{"target": t, "source": s} for t, s in entries]
        return json.dumps({"filesystems": filesystems})

    def check(self, *entries):
        esp = self.directory / "vdc1"
        esp.touch()
        with patch.object(recover, "output", return_value=self.mounts(*entries)):
            recover.check_mounts("/mnt", "zroot/recovered", str(esp))
        return esp

    def test_expected_mounts_pass(self):
        esp = self.directory / "vdc1"
        esp.touch()
        self.check(
            ("/", "tmpfs"),
            ("/run", "tmpfs"),
            ("/mnt", "zroot/recovered"),
            ("/mnt/nix", "zroot/recovered/root/local/nix"),
            ("/mnt/persist/state", "zroot/recovered/root/persist/state"),
            ("/mnt/boot", str(esp)),
        )

    def test_unexpected_mounts_below_the_target_are_refused(self):
        other = self.directory / "vdd1"
        other.touch()
        for entries in (
            [("/mnt", "zroot")],
            [("/mnt/persist/data", "zroot/root/persist/data")],
            [("/mnt/boot", str(other))],
            [("/mnt/persist/state/var", "tmpfs")],
        ):
            with self.subTest(entries), self.assertRaises(recover.RecoveryError):
                self.check(*entries)


if __name__ == "__main__":
    unittest.main()
