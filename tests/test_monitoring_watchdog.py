"""Monitoring watchdog: component faults, hysteresis, router fallback and heartbeat."""

import errno
import importlib.util
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

SCRIPT = Path(
    os.environ.get(
        "MONITORING_WATCHDOG",
        Path(__file__).parents[1] / "hosts/nixos/inari/services/alerting/watchdog.py",
    )
)
spec = importlib.util.spec_from_file_location("watchdog", SCRIPT)
watchdog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watchdog)


class Fake(BaseHTTPRequestHandler):
    """One loopback server standing in for every component the watchdog asks."""

    world = {}
    calls = []

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        Fake.calls.append(("GET", self.path, b""))
        w = Fake.world
        if self.path.startswith("/router/status"):
            return self.reply(*w.get("router_status", (200, {"ntfy": {"failing": 0}})))
        if self.path == "/ntfy/v1/health":
            return self.reply(200, {"healthy": w.get("ntfy_healthy", True)})
        if self.path == "/prom/-/ready":
            return self.reply(200, b"ready")
        if self.path.startswith("/prom/api/v1/query"):
            if "timestamp" in self.path:
                return self.reply(
                    200,
                    {
                        "status": "success",
                        "data": {"result": [{"value": [0, str(w.get("prom_age", 5))]}]},
                    },
                )
            return self.reply(
                200,
                {
                    "status": "success",
                    "data": {"result": [{"value": [0, str(w.get("targets", 6))]}]},
                },
            )
        if self.path == "/grafana/api/health":
            return self.reply(200, {"database": "ok"})
        if self.path == "/loki/ready":
            return self.reply(200, b"ready")
        if self.path.startswith("/loki/loki/api/v1/query"):
            lines = w.get("loki_lines", 120)
            return self.reply(
                200, {"data": {"result": [{"value": [0, str(lines)]}] if lines else []}}
            )
        if self.path == "/gatus/api/v1/endpoints/statuses":
            stamp = time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - w.get("gatus_age", 30))
            )
            return self.reply(200, [{"name": "x", "results": [{"timestamp": stamp}]}])
        if self.path == "/n8n/healthz":
            return self.reply(*w.get("n8n", (200, {"status": "ok"})))
        if self.path == "/ping":
            return self.reply(200, b"OK")
        return self.reply(404, b"")

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Fake.calls.append(("POST", self.path, body, dict(self.headers)))
        if self.path == "/router/alert":
            if Fake.world.get("router_down"):
                return self.reply(503, b"")
            return self.reply(200, {"sent": 0})
        if self.path.startswith("/ntfy/") and self.headers.get("Cache") != "no":
            return self.reply(Fake.world.get("ntfy_publish", 200), b"")
        return self.reply(200, b"OK")


class WatchdogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.env = {
            "ALERT_ROUTER_URL": f"{base}/router/alert",
            "NTFY_URL": f"{base}/ntfy",
            "NTFY_TOPIC": "inari-alerts",
            "NTFY_TOKEN": "fixture",
            "PROMETHEUS_URL": f"{base}/prom",
            "GRAFANA_URL": f"{base}/grafana",
            "LOKI_URL": f"{base}/loki",
            "GATUS_URL": f"{base}/gatus",
            "N8N_URL": f"{base}/n8n",
            "EXPECTED_SYSTEM_TARGETS": "6",
        }
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        Fake.world = {}
        Fake.calls = []
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name) / "state.json"
        self.runtime = Path(self.temp.name) / "run" / "state.json"
        self.heartbeat = Path(self.temp.name) / "heartbeat-url"
        self.heartbeat.write_text(f"{self.base}/ping\n")
        self.saved = dict(os.environ)
        os.environ.update(self.env, HEARTBEAT_URL_FILE=str(self.heartbeat))
        self.free = 100 * 1024**3
        usage = shutil.disk_usage(self.temp.name)
        patcher = patch.object(
            watchdog.shutil,
            "disk_usage",
            side_effect=lambda _path: usage._replace(free=self.free),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.temp.cleanup()

    def run_once(self):
        Fake.calls = []
        self.status = watchdog.main(
            ["--state", str(self.state), "--runtime-state", str(self.runtime)]
        )
        posted = [
            json.loads(c[2])
            for c in Fake.calls
            if c[0] == "POST" and c[1] == "/router/alert"
        ]
        return posted[0] if posted else None

    def firing(self, alerts):
        return {a["service"]: a for a in alerts if not a.get("resolved")}

    def test_healthy_chain_resolves_and_pings(self):
        alerts = self.run_once()
        self.assertEqual(self.firing(alerts), {})
        self.assertTrue(
            all(a["host"] == "inari" and a["source"] == "watchdog" for a in alerts)
        )
        self.assertIn(("GET", "/ping", b""), Fake.calls, "success heartbeat")

    def test_retired_check_is_cleared_once(self):
        self.state.write_text(json.dumps({"streaks": {"retired": 3, "idle": 0}}))
        alerts = self.run_once()
        cleared = [a for a in alerts if a["service"] in ("retired", "idle")]
        self.assertEqual(len(cleared), 1, "only a failing retired check needs one")
        self.assertEqual(cleared[0]["fingerprint"], "watchdog:retired")
        self.assertTrue(cleared[0]["resolved"])
        streaks = json.loads(self.state.read_text())["streaks"]
        self.assertNotIn("retired", streaks)
        self.assertNotIn("idle", streaks)
        alerts = self.run_once()
        self.assertFalse(any(a["service"] == "retired" for a in alerts), "sent once")

    def test_retired_check_is_retried_when_router_rejects_it(self):
        self.state.write_text(json.dumps({"streaks": {"retired": 3}}))
        Fake.world["router_down"] = True
        self.run_once()
        Fake.world["router_down"] = False
        alerts = self.run_once()
        cleared = [a for a in alerts if a["service"] == "retired"]
        self.assertEqual(len(cleared), 1)
        self.assertTrue(cleared[0]["resolved"])

    def test_silent_loki_is_a_fault_after_two_runs(self):
        Fake.world["loki_lines"] = 0
        self.assertEqual(self.firing(self.run_once()), {}, "one run is not an outage")
        firing = self.firing(self.run_once())
        self.assertIn("loki", firing)
        self.assertIn("keine Journalzeilen", firing["loki"]["message"])
        self.assertEqual(firing["loki"]["fingerprint"], "watchdog:loki")
        Fake.world["loki_lines"] = 50
        alerts = self.run_once()
        self.assertTrue(
            any(a["service"] == "loki" and a.get("resolved") for a in alerts),
            "all-clear sent",
        )

    def test_missing_and_stale_metrics(self):
        Fake.world.update(targets=4)
        self.run_once()
        self.assertIn("4 von 6", self.firing(self.run_once())["prometheus"]["message"])
        Fake.world.update(targets=6, prom_age=900)
        self.run_once()
        self.assertIn(
            "900 s alt", self.firing(self.run_once())["prometheus"]["message"]
        )

    def test_stalled_gatus_and_unreachable_n8n(self):
        Fake.world.update(gatus_age=1200, n8n=(500, {}))
        self.run_once()
        firing = self.firing(self.run_once())
        self.assertIn("seit 20 Minuten", firing["gatus"]["message"])
        self.assertEqual(firing["n8n"]["severity"], "critical")

    def test_router_down_falls_back_to_ntfy_once_and_fails_heartbeat(self):
        Fake.world["router_down"] = True
        self.run_once()
        self.run_once()
        direct = [
            c for c in Fake.calls if c[0] == "POST" and c[1] == "/ntfy/inari-alerts"
        ]
        self.assertEqual(len(direct), 1, "direct push after the second failed run")
        self.assertIn("Alarmrouter", direct[0][3]["Title"])
        failed = [c for c in Fake.calls if c[0] == "POST" and c[1] == "/ping/fail"]
        self.assertEqual(len(failed), 1, "heartbeat reports the broken push path")
        self.run_once()
        self.assertFalse(
            [c for c in Fake.calls if c[1] == "/ntfy/inari-alerts"],
            "no repeat within a day",
        )

    def test_unhealthy_ntfy_fails_heartbeat(self):
        Fake.world["ntfy_healthy"] = False
        self.run_once()
        self.assertTrue([c for c in Fake.calls if c[1] == "/ping/fail"])

    def full_disk(self, *directories):
        """Refuse writes below these directories, as a full pool does."""
        real = Path.write_text

        def write_text(path, *args, **kwargs):
            if path.parent in directories:
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            return real(path, *args, **kwargs)

        patcher = patch.object(Path, "write_text", write_text)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_full_disk_is_reported_and_streaks_survive(self):
        self.run_once()
        self.free = 5 * 1024**2
        self.full_disk(self.state.parent)
        self.assertEqual(self.firing(self.run_once()), {})
        firing = self.firing(self.run_once())
        self.assertEqual(firing["disk-full"]["severity"], "critical")
        self.assertIn("5 MiB", firing["disk-full"]["message"])
        self.assertEqual(self.status, 0, "the job itself did its work")
        self.assertIn(("GET", "/ping", b""), Fake.calls, "pushes still go out")
        self.free = 100 * 1024**3
        resolved = [a for a in self.run_once() if a["service"] == "disk-full"]
        self.assertTrue(resolved[0]["resolved"])

    def test_no_writable_state_still_checks_and_pings(self):
        self.full_disk(self.state.parent, self.runtime.parent)
        self.assertIsNotNone(self.run_once())
        self.assertIn(("GET", "/ping", b""), Fake.calls)
        self.assertEqual(self.status, 1, "systemd learns that state was lost")

    def test_router_that_cannot_save_is_reported(self):
        Fake.world["router_status"] = (
            200,
            {"ntfy": {"failing": 0}, "storage": {"failing": True, "lastError": "EIO"}},
        )
        self.run_once()
        firing = self.firing(self.run_once())
        self.assertEqual(set(firing), {"disk-full"}, "delivery itself is not at fault")
        self.assertIn("EIO", firing["disk-full"]["message"])

    def test_direct_push_when_router_and_ntfy_cache_fail(self):
        Fake.world.update(router_down=True, ntfy_publish=500)
        self.full_disk(self.state.parent)
        self.run_once()
        self.run_once()
        direct = [c for c in Fake.calls if c[1] == "/ntfy/inari-alerts"]
        self.assertEqual([c[3].get("Cache") for c in direct], [None, "no"])
        self.run_once()
        self.assertFalse([c for c in Fake.calls if c[1] == "/ntfy/inari-alerts"])

    def test_no_heartbeat_configured(self):
        os.environ["HEARTBEAT_URL_FILE"] = ""
        self.run_once()
        self.assertFalse([c for c in Fake.calls if c[1].startswith("/ping")])


class HeartbeatFailureTests(unittest.TestCase):
    """Credential and transport errors must reach systemd without leaking URLs."""

    def run_job(self, credential, transport_error=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "heartbeat"
            if credential is not None:
                path.write_text(credential)
            output = io.StringIO()
            with (
                patch.dict(os.environ, {"HEARTBEAT_URL_FILE": str(path)}),
                patch.object(watchdog, "run_checks", return_value={}),
                patch.object(watchdog, "post_router"),
                patch.object(watchdog, "direct_fallback", return_value={}),
                patch.object(watchdog, "fetch", side_effect=transport_error),
                patch("sys.stderr", output),
            ):
                result = watchdog.main(["--state", str(Path(directory) / "state")])
            return result, output.getvalue()

    def test_missing_credential_fails_job(self):
        self.assertEqual(self.run_job(None)[0], 1)

    def test_empty_credential_fails_job(self):
        self.assertEqual(self.run_job("\n")[0], 1)

    def test_transport_failure_fails_job_without_leaking_url(self):
        url = "https://outside.invalid/private-ping-token"
        result, error = self.run_job(url, URLError(url))
        self.assertEqual(result, 1)
        self.assertNotIn("private-ping-token", error)
        self.assertIn("URLError", error)

    def test_recovered_transport_clears_job_failure(self):
        self.assertEqual(
            self.run_job("https://outside.invalid/private-ping-token")[0], 0
        )


if __name__ == "__main__":
    unittest.main()
