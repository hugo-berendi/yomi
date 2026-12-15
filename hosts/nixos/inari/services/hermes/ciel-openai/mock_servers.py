"""Loopback stand-ins for OpenAI and Miniflux. Test-only; never packaged.

`mode[path]` picks how a path answers: ok, reject (429 spend limit), error
(500), slow (sleeps past the client timeout), garbage, no_usage, overrun.
Every request is recorded so tests can prove what was (not) sent.
"""

import hashlib
import json
import math
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ALLOWED_FEED = "https://www.tagesschau.de/xml/rss2"
PRIVATE_FEED = "https://example.invalid/private-feed.xml"


def vector(text: str, dims: int = 64) -> list[float]:
    v = [0.0] * dims
    for word in re.findall(r"\w+", text.lower()):
        v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % dims] += 1.0
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


ENTRIES = [
    {
        "id": 1,
        "title": "Landtag beschließt Haushalt",
        "url": "https://www.tagesschau.de/a?utm_source=x",
        "content": "<p>Der Landtag hat...</p>",
        "feed": {"title": "tagesschau", "feed_url": ALLOWED_FEED},
    },
    {
        "id": 2,
        "title": "Landtag beschließt Haushalt",
        "url": "https://www.tagesschau.de/a",
        "content": "Duplikat",
        "feed": {"title": "tagesschau", "feed_url": ALLOWED_FEED},
    },
    {
        "id": 3,
        "title": "Neue Bahnstrecke eröffnet",
        "url": "https://www.tagesschau.de/b",
        "content": "Bahn",
        "feed": {"title": "tagesschau", "feed_url": ALLOWED_FEED},
    },
    {
        "id": 4,
        "title": "SECRET private newsletter",
        "url": "https://example.invalid/p",
        "content": "private",
        "feed": {"title": "private", "feed_url": PRIVATE_FEED},
    },
]


class Mock:
    def __init__(self):
        self.mode = {}
        self.requests = []
        self.slow_seconds = 2.0
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                mock.requests.append(
                    ("GET", self.path, self.headers.get("X-Auth-Token"), b"")
                )
                if (
                    self.path.startswith("/v1/entries")
                    and self.headers.get("X-Auth-Token") == "miniflux-test"
                ):
                    return self.reply(200, {"total": len(ENTRIES), "entries": ENTRIES})
                return self.reply(401, {"error": "unauthorized"})

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                mock.requests.append(
                    ("POST", self.path, self.headers.get("Authorization"), body)
                )
                path = self.path.removeprefix("/v1")
                mode = mock.mode.get(path, "ok")
                if mode == "reject":
                    return self.reply(
                        429, {"error": {"code": "project_spend_limit_exceeded"}}
                    )
                if mode == "error":
                    return self.reply(500, {"error": "boom"})
                if mode == "slow":
                    time.sleep(mock.slow_seconds)
                    return self.reply(200, {})
                if mode == "garbage":
                    return self.send_raw(200, b"not json", "application/json")
                return getattr(self, "answer_" + path.strip("/").replace("/", "_"))(
                    body, mode
                )

            def answer_responses(self, body, mode):
                payload = json.loads(body)
                ids = [
                    int(i) for i in re.findall(r'\\?"id\\?": (\d+)', payload["input"])
                ]
                text = json.dumps(
                    [
                        {"ids": ids[:2], "summary": "Zusammenfassung."},
                        {"ids": [999], "summary": "erfunden"},
                    ]
                )
                usage = {"input_tokens": len(body) // 4, "output_tokens": 40}
                if mode == "overrun":
                    usage["output_tokens"] = payload["max_output_tokens"] * 100
                answer = {
                    "output": [
                        {
                            "type": "message",
                            "content": [{"type": "output_text", "text": text}],
                        }
                    ]
                }
                if mode != "no_usage":
                    answer["usage"] = usage
                return self.reply(200, answer)

            def answer_embeddings(self, body, mode):
                texts = json.loads(body)["input"]
                answer = {
                    "data": [
                        {"index": i, "embedding": vector(t)}
                        for i, t in enumerate(texts)
                    ]
                }
                if mode != "no_usage":
                    answer["usage"] = {
                        "prompt_tokens": sum(len(t.split()) for t in texts)
                    }
                return self.reply(200, answer)

            def answer_audio_speech(self, _body, _mode):
                return self.send_raw(200, b"ID3fake-mp3", "audio/mpeg")

            def answer_audio_transcriptions(self, body, _mode):
                assert b'name="model"' in body and b"RIFF" in body
                return self.reply(200, {"text": "synthetische Aufnahme"})

            def reply(self, code, payload):
                self.send_raw(code, json.dumps(payload).encode(), "application/json")

            def send_raw(self, code, data, kind):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def posts(self, path=""):
        return [
            r for r in self.requests if r[0] == "POST" and r[1].startswith("/v1" + path)
        ]

    def close(self):
        self.server.shutdown()
        self.server.server_close()
