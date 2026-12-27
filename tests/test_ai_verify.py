import hashlib
import json
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tomllib

api = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ops/ai-verify.py"))


class VerifyTest(unittest.TestCase):
    def test_visual_baselines_require_matching_passing_images(self):
        result = {
            "status": "passed",
            "artifacts": [{"path": "log.txt", "sha256": "log"}],
        }
        report = {"profile": "broxy", "checks": [{"id": "visual", "result": result}]}
        hashes = api["screenshot_hashes"]
        with self.assertRaises(ValueError):
            hashes(report, "broxy")
        result["artifacts"].append({"path": "mobile.png", "sha256": "a"})
        self.assertEqual(hashes(report, "broxy"), {"mobile.png": "a"})
        with self.assertRaises(ValueError):
            hashes(report, "website-astro")
        result["status"] = "failed"
        with self.assertRaises(ValueError):
            hashes(report, "broxy")

    def test_all_profiles_require_evidence(self):
        for name, ((file, marker), checks) in api["PROFILES"].items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                path = root / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(marker)
                project, missing = api["discover"](root)
                self.assertEqual(project, name)
                self.assertEqual(len(missing), len(checks))
                self.assertTrue(any(missing.values()))
                for check in checks:
                    for rel, token in check.evidence:
                        path = root / rel
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with path.open("a") as out:
                            out.write("\n" + token)
                self.assertFalse(any(api["discover"](root)[1].values()))

    def run_with_hako(self, check, runner):
        run = api["run_vm"]
        stage = {"archive_sha256": "fixture"}
        with patch.dict(
            api["hako"], stage_project=lambda root, staging: stage, hako_run=runner
        ):
            return run(Path.cwd(), check, False)

    def test_no_host_fallback_on_hako_refusal(self):
        check = api["PROFILES"]["website-astro"][1][0]

        def refuse(staging, timeout):
            self.assertNotEqual(staging, Path.cwd())
            self.assertEqual(timeout, check.timeout + 300)
            definition = tomllib.loads((staging / "hako.toml").read_text())["vm"][
                "check"
            ]
            self.assertEqual(definition["project"], "copy")
            self.assertIn("nixpkgs#bun", definition["run"])
            self.assertIn("/work/ai-check.py", definition["run"])
            return subprocess.CompletedProcess([], 1, "", "hako: unavailable")

        result = self.run_with_hako(check, refuse)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("hako: unavailable", result["error"])

    def test_reject_wrong_receipt_and_report_cleanup_failure(self):
        check = api["PROFILES"]["broxy"][1][-1]

        def wrong_receipt(staging, timeout):
            evidence = {
                "receipt": {
                    "run_id": "different",
                    "command": list(check.command),
                    "exit_code": 0,
                    "timed_out": False,
                },
                "logs": {},
                "artifacts": [],
            }
            return subprocess.CompletedProcess(
                [], 0, json.dumps(evidence), "hako: could not remove hako-1"
            )

        result = self.run_with_hako(check, wrong_receipt)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("invalid Hako guest receipt", result["error"])
        self.assertEqual(result["cleanup"], "failed")

    def test_guest_runner_reports_exit_and_artifacts(self):
        check = api["Check"](
            "fixture",
            "vm",
            (),
            (
                sys.executable,
                "-c",
                "from pathlib import Path; print('started'); "
                "Path('out').mkdir(); Path('out/shot.png').write_bytes(b'shot'); "
                "Path('out/alias').symlink_to('shot.png'); raise SystemExit(7)",
            ),
            "out",
        )
        result = self.run_with_hako(check, self.run_guest_fixture)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["receipt"]["exit_code"], 7)
        self.assertEqual(result["logs"]["stdout"], "started\n")
        self.assertEqual(
            result["artifacts"],
            [
                {"path": "out/shot.png", "sha256": hashlib.sha256(b"shot").hexdigest()},
            ],
        )
        self.assertEqual(result["cleanup"], "removed")

    def test_guest_timeout_is_distinct_from_exit_124(self):
        for command, timeout, expected in (
            ("import time; time.sleep(120)", 0, "timed-out"),
            ("raise SystemExit(124)", 10, "failed"),
        ):
            with self.subTest(expected=expected):
                check = api["Check"](
                    "fixture",
                    "vm",
                    (),
                    (sys.executable, "-c", command),
                    timeout=timeout,
                )
                result = self.run_with_hako(check, self.run_guest_fixture)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["transport_exit"], 124)

    def run_guest_fixture(self, staging, timeout):
        # Exercise the actual receipt, log and artifact code on harmless fixture
        # commands. Hako's project copy is checked separately.
        (staging / "ai_source.py").write_text(
            "from pathlib import Path\nworkspace = Path(__file__).parent / 'source'\nworkspace.mkdir()\n"
        )
        config = tomllib.loads((staging / "hako.toml").read_text())["vm"]["check"]
        _, _, *arguments = shlex.split(config["run"])
        return subprocess.run(
            [sys.executable, "-B", str(staging / "ai-check.py"), *arguments],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
