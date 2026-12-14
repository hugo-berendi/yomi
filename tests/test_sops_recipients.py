import os
import re
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

policy = runpy.run_path(
    os.environ.get(
        "SOPS_POLICY_TOOL",
        Path(__file__).parents[1] / "scripts/ops/sops-recipients.py",
    )
)


def recipient():
    # Ephemeral test identities. Only the public half enters the fixture.
    generated = subprocess.run(
        ["age-keygen", "-pq=false"], capture_output=True, check=True
    )
    return (
        subprocess.check_output(["age-keygen", "-y"], input=generated.stdout)
        .decode()
        .strip()
    )


class RotationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.paths = [
            "profiles/secrets.yaml",
            "hosts/nixos/inari/services/service/secrets.yaml",
            "hosts/nixos/amaterasu/secrets.yaml",
            "home/features/productivity/secrets.yaml",
            "home/features/cli/ai/secrets.yaml",
        ]
        self.config = Path(
            os.environ.get("SOPS_POLICY", Path(__file__).parents[1] / ".sops.yaml")
        ).read_text()
        anchors = dict(re.findall(r"^  - &(\w+) (\S+)$", self.config, re.M))
        self.keys = {
            name: anchors.get(name) or recipient() for name in policy["REPLACEMENTS"]
        }

    def test_scoped_replacements_keep_recovery_and_exclude_other_hosts(self):
        staged = policy["render"](self.config, self.keys, False)
        final = policy["render"](staged, self.keys, True)
        for path, expected in zip(
            self.paths,
            [
                {"inari_host", "amaterasu_host"},
                {"inari_host"},
                {"amaterasu_host"},
                {"amaterasu_user"},
                {"inari_user", "amaterasu_user"},
            ],
            strict=True,
        ):
            old = policy["recipients"](self.config, path)
            new = policy["recipients"](final, path)
            self.assertEqual(
                new & set(self.keys.values()), {self.keys[k] for k in expected}
            )
            self.assertEqual(policy["recipients"](staged, path), old | new)
            self.assertEqual(len(new - set(self.keys.values())), 2)

    def test_retirement_requires_enrollment_in_every_file(self):
        stage = policy["render"](self.config, self.keys, False)
        for path in self.paths:
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            keys = policy["recipients"](stage, path)
            file.write_text(
                yaml.safe_dump({"sops": {"age": [{"recipient": k} for k in keys]}})
            )
        policy["verify"](self.root, self.paths, stage)
        file.write_text("sops:\n  age: []\n")
        with self.assertRaises(ValueError):
            policy["verify"](self.root, self.paths, stage)

    def test_duplicate_invalid_and_unclassified_inputs_fail_closed(self):
        with self.assertRaises(ValueError):
            policy["verify"](self.root, [], self.config)
        with self.assertRaises(ValueError):
            policy["render"](self.config + "\nextra: true\n", self.keys, False)
        for invalid in ("age1" + "0" * 58, self.keys["inari_host"]):
            with self.assertRaises(ValueError):
                policy["render"](
                    self.config, self.keys | {"amaterasu_host": invalid}, False
                )
        with self.assertRaises(ValueError):
            policy["recipients"](self.config, "hosts/nixos/new/secrets.yaml")
