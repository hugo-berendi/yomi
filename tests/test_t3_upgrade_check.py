"""Each T3 Code upgrade check must fail when its feature is missing."""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import threading
import tracemalloc
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "t3_upgrade_check", Path(__file__).parents[1] / "scripts/ops/t3-upgrade-check.py"
)
t3 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(t3)

PATCHED = {
    "/": (200, '<script src="/assets/index-a.js"></script>'),
    "/assets/index-a.js": (200, 'x=["assets/main-b.js"]'),
    "/assets/main-b.js": (200, 'y=["assets/_chat.usage-c.js"]'),
    "/assets/_chat.usage-c.js": (200, 'className:"group/agent-performance"'),
    "/.well-known/t3/environment": (200, json.dumps({"serverVersion": "1.2.3"})),
    "/api/yomi/agent-performance": (401, json.dumps({"code": "auth_invalid"})),
}


class Server(BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):
        # Like T3, unknown paths serve the web client.
        status, body = self.routes.get(self.path, self.routes["/"])
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


class T3UpgradeCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Server.routes = dict(PATCHED)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def run_check(self, feature, *extra):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            status = t3.main([feature, "--url", self.url, *extra])
        return status, errors.getvalue()

    def assert_fails(self, feature, *extra):
        status, message = self.run_check(feature, *extra)
        self.assertEqual(status, 1)
        self.assertIn(f"T3 Code {feature}:", message)

    def test_patched_server_passes(self):
        for feature in ("version", "dashboard", "client"):
            with self.subTest(feature):
                self.assertEqual(self.run_check(feature, "--version", "1.2.3"), (0, ""))

    def test_old_version_fails(self):
        self.assert_fails("version", "--version", "1.2.4")

    def test_upstream_server_lacks_dashboard_route(self):
        del Server.routes["/api/yomi/agent-performance"]
        self.assert_fails("dashboard")

    def test_upstream_client_lacks_panel(self):
        Server.routes["/assets/_chat.usage-c.js"] = (200, "usage")
        self.assert_fails("client")

    def process(self, program, environment=b"T3CODE_MEMORY_ENABLED=true"):
        cgroup = self.root / "user.slice/user-1.slice/user@1.service/app.slice"
        (cgroup / t3.UNIT).mkdir(parents=True, exist_ok=True)
        (cgroup / t3.UNIT / "cgroup.procs").write_text("7\n")
        process = self.root / "7"
        process.mkdir(exist_ok=True)
        (self.root / "t3").write_bytes(program)
        if not (process / "exe").is_symlink():
            os.symlink(self.root / "t3", process / "exe")
        (process / "environ").write_bytes(environment + b"\0SECRET=hunter2\0")
        (process / "cmdline").write_bytes(
            b"bwrap\0/nix/store/new-container-init\0serve\0"
        )
        return ["--proc", str(self.root), "--cgroup-root", str(self.root)]

    def test_memory_tools(self):
        tools = b"t3_memory_list t3_memory_put t3_memory_delete"
        self.assertEqual(self.run_check("memory", *self.process(tools)), (0, ""))
        self.assert_fails("memory", *self.process(b"upstream"))
        status, message = self.run_check(
            "memory", *self.process(tools, b"T3CODE_MEMORY_ENABLED=false")
        )
        self.assertEqual(status, 1)
        self.assertNotIn("hunter2", message)

    def test_memory_names_only_missing_tools_in_order(self):
        for program, missing in (
            (b"", "t3_memory_list, t3_memory_put, t3_memory_delete"),
            (b"t3_memory_put", "t3_memory_list, t3_memory_delete"),
            (b"t3_memory_delete t3_memory_list t3_memory_pu", "t3_memory_put"),
        ):
            with self.subTest(program):
                self.assertEqual(
                    self.run_check("memory", *self.process(program)),
                    (1, f"T3 Code memory: running server lacks {missing}\n"),
                )

    def test_memory_tools_across_chunk_boundaries(self):
        tools = b"t3_memory_delete t3_memory_put t3_memory_list"
        # Chunks shorter than a name must work too, as reads may come up short.
        for chunk in (1, 5, 16, 17, 64):
            for offset in range(chunk):
                location = self.process(b"x" * offset + tools)
                with (
                    self.subTest(chunk=chunk, offset=offset),
                    mock.patch.object(t3, "CHUNK", chunk),
                ):
                    self.assertEqual(self.run_check("memory", *location), (0, ""))

    def test_memory_scan_does_not_load_whole_program(self):
        tools = b" ".join(t3.MEMORY_TOOLS)
        location = self.process(b"\0" * (32 * t3.CHUNK) + tools)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assertEqual(self.run_check("memory", *location), (0, ""))
        self.assertLess(tracemalloc.get_traced_memory()[1], 8 * t3.CHUNK)

    def test_unreadable_program_is_not_the_server(self):
        location = self.process(b"")
        with mock.patch.object(t3, "missing_from", side_effect=PermissionError):
            self.assertEqual(
                self.run_check("memory", *location),
                (1, "T3 Code memory: no t3 server process found\n"),
            )

    def test_process_from_older_build_fails(self):
        location = self.process(b"")
        wrapper = self.root / "wrapper"
        for build, expected in (("new", 0), ("newer", 1)):
            wrapper.write_text(f"exec bwrap /nix/store/{build}-container-init\n")
            status, _ = self.run_check(
                "build", "--exec-start", f'"{wrapper}" "serve"', *location
            )
            self.assertEqual(status, expected)

    def test_stopped_unit_fails(self):
        self.assert_fails("memory", "--cgroup-root", str(self.root))

    def test_local_override_is_reported(self):
        home = ["--home", str(self.root)]
        drop_in = self.root / ".config/systemd/user" / f"{t3.UNIT}.d"
        drop_in.mkdir(parents=True)
        self.assertEqual(self.run_check("override", *home), (0, ""))
        (drop_in / "old.conf").write_text("[Service]\n")
        status, message = self.run_check("override", *home)
        self.assertEqual(status, 1)
        self.assertIn("old.conf", message)


if __name__ == "__main__":
    unittest.main()
