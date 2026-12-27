"""Post-activation checks must reject application failures and allow warm-up."""

import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "deployment_health", Path(__file__).parents[1] / "scripts/ops/deployment-health.py"
)
health = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(health)


class DeploymentHealthTests(unittest.TestCase):
    def test_http_success_with_failed_database_is_unhealthy(self):
        with (
            patch.object(
                health, "urlopen", return_value=io.BytesIO(b'{"database":"error"}')
            ),
            self.assertRaises(RuntimeError),
        ):
            health.probe(
                {
                    "url": "http://127.0.0.1:3000/api/health",
                    "json": {"database": "ok"},
                },
                5,
            )

    def test_required_command_failure_is_unhealthy(self):
        with (
            patch.object(
                health.subprocess,
                "run",
                side_effect=health.subprocess.CalledProcessError(1, ["check"]),
            ),
            self.assertRaises(health.subprocess.CalledProcessError),
        ):
            health.probe({"command": ["check"]}, 5)

    def test_warming_service_can_recover(self):
        with (
            patch.object(health, "probe", side_effect=[OSError(), None]),
            patch.object(health.time, "sleep"),
            patch.object(health.time, "monotonic", side_effect=[0, 1, 2, 3]),
        ):
            self.assertTrue(health.wait_healthy([{"name": "application"}], 5, 1))

    def test_failure_after_deadline_rejects_deployment(self):
        with (
            patch.object(health, "probe", side_effect=OSError()),
            patch.object(health.time, "monotonic", side_effect=[0, 1, 6]),
        ):
            self.assertFalse(health.wait_healthy([{"name": "application"}], 5, 1))

    def test_no_probe_starts_after_deadline(self):
        with (
            patch.object(health, "probe") as probe,
            patch.object(health.time, "monotonic", side_effect=[0, 6, 6]),
        ):
            self.assertFalse(health.wait_healthy([{"name": "application"}], 5, 1))
        probe.assert_not_called()

    def test_probe_timeout_ends_at_deadline(self):
        with (
            patch.object(health, "probe") as probe,
            patch.object(health.time, "monotonic", side_effect=[0, 3]),
        ):
            self.assertTrue(health.wait_healthy([{"name": "application"}], 5, 1))
        probe.assert_called_once_with({"name": "application"}, 2)

    def test_reported_failure_carries_the_reason(self):
        error = health.subprocess.CalledProcessError(1, ["check"], stderr=b"stale\n")
        for report, expected in ((True, "feature (stale)"), (False, "Error)")):
            errors = io.StringIO()
            with (
                patch.object(health, "probe", side_effect=error),
                patch.object(health.time, "monotonic", side_effect=[0, 1, 6]),
                patch.object(health.sys, "stderr", errors),
            ):
                health.wait_healthy([{"name": "feature", "report": report}], 5, 1)
            self.assertIn(expected, errors.getvalue())


if __name__ == "__main__":
    unittest.main()
