"""Run in an isolated test environment; HTTP model replies are explicitly simulated."""

import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

import briefing as b
from test_briefing import NOW, answer, feed


class Model(BaseHTTPRequestHandler):
    calls = 0

    def do_GET(self):
        assert self.path == "/props"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"is_sleeping":false}')

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert payload["model"] == "qwen4-35b-a3b"
        assert "tools" not in payload
        articles = json.loads(payload["messages"][1]["content"])
        assert all("url" not in a for a in articles)
        type(self).calls += 1
        result = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": json.dumps(answer(articles))},
                }
            ]
        }
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def log_message(self, _format, *_args):
        pass


def main():
    if "ID=hako" not in Path("/etc/os-release").read_text().splitlines():
        raise SystemExit("Run this service test inside Hako")
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "edition.json"
        model = HTTPServer(("127.0.0.1", 0), Model)
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            with (
                patch.object(
                    b,
                    "AI_URL",
                    f"http://127.0.0.1:{model.server_port}/v1/chat/completions",
                ),
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.dict(b.os.environ, {"NEWS_ALLOW_MODEL_WAKE": "0"}),
            ):
                b.publish(state, NOW)
                original = state.read_bytes()
                b.publish(state, NOW)
                assert state.read_bytes() == original
                assert Model.calls == 2  # Seven stories, two bounded batches.
        finally:
            model.shutdown()
            model.server_close()
            thread.join()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(b.__file__)),
                "serve",
                "--state",
                str(state),
                "--port",
                str(port),
            ]
        )
        try:
            url = f"http://127.0.0.1:{port}/briefing.xml"
            for _ in range(50):
                try:
                    with urlopen(url, timeout=1) as response:
                        raw = response.read()
                        assert (
                            response.headers["Content-Type"]
                            == "application/rss+xml; charset=utf-8"
                        )
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                raise AssertionError("RSS server did not start")
            root = ET.fromstring(raw)
            item = root.find("channel/item")
            assert item.findtext("guid") == "urn:yomi:news:2026-12-11"
            assert item.findtext("description").count("<h3>") == 7
            assert "https://www.heise.de/news/6" in item.findtext("description")
            for route in ["/", "/edition.json", "/../edition.json"]:
                try:
                    urlopen(f"http://127.0.0.1:{port}{route}", timeout=2)
                    raise AssertionError("Private state route exposed")
                except HTTPError as error:
                    assert error.code == 404
            state.unlink()
            try:
                urlopen(url, timeout=2)
                raise AssertionError("Unpublished feed returned success")
            except HTTPError as error:
                assert error.code == 503
            print(
                "PASS: real HTTP model boundary (simulated content), atomic publication, repeat, RSS GET, seven original links, private-state 404s; no production writes"
            )
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    main()
