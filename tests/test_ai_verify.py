import json
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_no_host_fallback_or_cleanup_on_guest_refusal(self):
        run = api["run_vm"]
        check = api["PROFILES"]["website-astro"][1][0]
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, "", "offline"),
        ) as call:
            result = run(Path.cwd(), check, False)
            self.assertEqual(result["status"], "blocked")
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0], ["t3code-test", "status"])

    def test_reject_wrong_receipt_and_clean_only_owned_workspace(self):
        calls = []

        def capture(command, **kwargs):
            calls.append(command)
            data = {
                "status": {"guest_reachable": True},
                "prepare": {"guest_path": "/tmp/test"},
                "run": {"run_id": "different"},
                "cleanup": {},
            }
            return subprocess.CompletedProcess(
                command, 0, json.dumps(data[command[1]]), ""
            )

        run = api["run_vm"]
        with patch.dict(run.__globals__, captured=capture):
            result = run(Path.cwd(), api["PROFILES"]["broxy"][1][-1], False)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("invalid run receipt", result["error"])
        self.assertEqual(
            calls[-1], ["t3code-test", "cleanup", "--run-id", result["run_id"]]
        )
