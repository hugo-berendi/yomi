import json
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

transport = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/ops/t3code-test.py")
)


class TransportTests(unittest.TestCase):
    def test_ssh_preserves_caller_failure_policy(self):
        with mock.patch("subprocess.run") as run:
            transport["ssh"](["true"], check=True)
            self.assertTrue(run.call_args.kwargs["check"])
            transport["ssh"](["false"])
            self.assertFalse(run.call_args.kwargs["check"])

    def test_status_reports_a_hung_guest_as_unreachable(self):
        hung = mock.Mock(side_effect=subprocess.TimeoutExpired("ssh", 20))
        with (
            mock.patch.dict(transport["main"].__globals__, {"ssh": hung}),
            mock.patch.object(sys, "argv", ["t3code-test", "status"]),
            mock.patch("builtins.print") as output,
        ):
            transport["main"]()
        status = json.loads(output.call_args.args[0])
        self.assertFalse(status["guest_reachable"])
        self.assertIn("20s", status["error"])
        self.assertEqual(hung.call_args.kwargs["timeout"], 20)
