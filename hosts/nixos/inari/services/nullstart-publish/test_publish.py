"""Offline tests for publish.py against a small local stand-in for Google's upload protocol."""

import datetime as dt
import functools
import json
import re
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import publish

CHANNEL = "UC" + "a" * 22
NOW = dt.datetime(2026, 12, 25, 18, 0, tzinfo=dt.timezone(dt.timedelta(hours=1)))
JPEG = b"\xff\xd8\xff" + b"image"
KEYS = {
    "client_id": "id",
    "client_secret": "s",
    "refresh_token": "r",
    "channel_id": CHANNEL,
}
POST = {
    "title": "TESTDATEN",
    "description": "text",
    "tags": ["physics"],
    "synthetic": False,
}


class Google(ThreadingHTTPServer):
    """Keeps sessions and videos. `cut` drops the connection after that many bytes, once;
    `lose` stores the film but drops the answer, once."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.sessions, self.videos, self.starts = {}, {}, []
        self.cut = self.lose = self.gone = None
        self.channel, self.forced = CHANNEL, None
        self.processing, self.thumbnails, self.unverified = 0, {}, False

    def handle_error(self, *args):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, value=None, **headers):
        body = json.dumps(value).encode() if value is not None else b""
        self.send_response(status)
        for name, text in headers.items():
            self.send_header(name, text)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path)
        if path.path.endswith("/channels"):
            return self.answer(200, {"items": [{"id": self.server.channel}]})
        query = urllib.parse.parse_qs(path.query)
        ids = query["id"][0].split(",")
        if query["part"] == ["processingDetails"]:
            self.server.processing -= 1
            state = "processing" if self.server.processing >= 0 else "succeeded"
            return self.answer(
                200, {"items": [{"processingDetails": {"processingStatus": state}}]}
            )
        self.answer(
            200,
            {"items": [self.server.videos[i] for i in ids if i in self.server.videos]},
        )
        return None

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/token":
            form = urllib.parse.parse_qs(body.decode())
            if form.get("refresh_token") == ["old"]:
                return self.answer(400, {"error": "invalid_grant"})
            return self.answer(200, {"access_token": "t", "refresh_token": "new"})
        if "/thumbnails/set" in self.path:
            if self.server.unverified:
                error = {"errors": [{"reason": "forbidden"}]}
                return self.answer(403, {"error": error})
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            self.server.thumbnails[query["videoId"][0]] = body
            return self.answer(200, {"items": []})
        self.server.starts.append(json.loads(body))
        name = f"/upload/{len(self.server.starts)}"
        self.server.sessions[name] = {
            "size": int(self.headers["X-Upload-Content-Length"]),
            "data": b"",
            "id": None,
        }
        self.answer(200, Location=self.server.url + name)
        return None

    def do_PUT(self):
        server, session = self.server, self.server.sessions[self.path]
        length, wanted = (
            int(self.headers["Content-Length"]),
            self.headers["Content-Range"],
        )
        if server.gone:
            self.rfile.read(length)
            return self.answer(404)
        if length:
            first = int(re.match(r"bytes (\d+)-", wanted)[1])
            assert first == len(session["data"]), "gap or overlap"
            if server.cut:
                session["data"] += self.rfile.read(server.cut)
                server.cut = None
                self.connection.close()
                return None
            session["data"] += self.rfile.read(length)
        if len(session["data"]) < session["size"]:
            got = (
                {"Range": f"bytes=0-{len(session['data']) - 1}"}
                if session["data"]
                else {}
            )
            return self.answer(308, **got)
        if not session["id"]:
            session["id"] = f"video{len(server.videos) + 1:06}"
            privacy = server.forced or server.starts[-1]["status"]["privacyStatus"]
            server.videos[session["id"]] = {
                "id": session["id"],
                "status": {"uploadStatus": "uploaded", "privacyStatus": privacy},
                "statistics": {"viewCount": "7"},
            }
        if server.lose:
            server.lose = None
            self.connection.close()
            return None
        self.answer(201, server.videos[session["id"]])
        return None


class PublishTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.outbox, self.state = self.root / "outbox", self.root / "state"
        self.outbox.mkdir()
        self.state.mkdir()
        self.google = Google()
        threading.Thread(target=self.google.serve_forever, daemon=True).start()
        self.addCleanup(self.google.server_close)
        self.addCleanup(self.google.shutdown)
        self.config = {
            "outbox": str(self.outbox),
            "state": str(self.state),
            "visibility": "public",
            "startDate": "2026-12-21",
        }

    def add(self, slug, content=None, image=None, **post):
        film, meta = self.root / "film.mp4", self.root / "post.json"
        film.write_bytes(content or (slug * 40000).encode())
        meta.write_text(json.dumps({**POST, **post}))
        if image:
            (self.root / "image.jpg").write_bytes(image)
            image = self.root / "image.jpg"
        return publish.queue(self.outbox, slug, film, meta, image)

    def run_once(self, days=0, keys=KEYS):
        client = functools.partial(
            publish.YouTube,
            api=self.google.url,
            token_url=self.google.url + "/token",
            sleep=lambda s: None,
        )
        return publish.run(self.config, keys, NOW + dt.timedelta(days=days), client)

    def ledger(self):
        return json.loads((self.state / "ledger.json").read_text())

    def test_posts_one_film_a_day_in_order(self):
        self.add("zebra", title="First")
        first = json.loads((self.outbox / "zebra/post.json").read_text())
        self.add("airbag")
        first["queued_at"] = "2026-12-24T08:00:00+00:00"
        (self.outbox / "zebra/post.json").write_text(json.dumps(first))
        self.assertIn("posted zebra", self.run_once())
        self.assertEqual(self.run_once(), "already posted today")
        self.assertIn("posted airbag", self.run_once(1))
        self.assertEqual(self.run_once(2), "the outbox is empty")
        self.assertEqual(len(self.google.videos), 2)
        sent = self.google.starts[0]
        self.assertEqual(sent["snippet"]["title"], "First")
        self.assertEqual(sent["status"]["privacyStatus"], "public")
        self.assertIs(sent["status"]["containsSyntheticMedia"], False)
        self.assertEqual(
            self.google.sessions["/upload/1"]["data"], ("zebra" * 40000).encode()
        )
        self.assertEqual(self.ledger()["zebra"]["views"], 7)

    def test_thumbnail_waits_for_processing(self):
        self.add("airbag", image=JPEG)
        self.google.processing = 3
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(self.google.thumbnails, {"video000001": JPEG})
        self.assertEqual(self.ledger()["airbag"]["thumbnail"], "set")

    def test_slow_processing_leaves_the_thumbnail_to_the_next_run(self):
        self.add("airbag", image=JPEG)
        self.google.processing = 40
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(self.google.thumbnails, {})
        self.assertEqual(self.run_once(), "already posted today")
        self.assertEqual(self.google.thumbnails, {"video000001": JPEG})
        self.assertEqual(len(self.google.videos), 1)

    def test_refused_thumbnail_is_reported_once_and_keeps_the_film(self):
        self.add("airbag", image=JPEG)
        self.google.unverified = True
        with self.assertRaisesRegex(publish.Refused, "is up, but.*403 forbidden"):
            self.run_once()
        self.assertEqual(self.run_once(), "already posted today")
        self.assertEqual(len(self.google.videos), 1)

    def test_queue_checks_the_thumbnail(self):
        for bad in (b"\x89PNG", JPEG + b"x" * publish.MAX_THUMBNAIL):
            with self.assertRaisesRegex(publish.Refused, "JPEG"):
                self.add("airbag", image=bad)
        self.assertEqual(list(self.outbox.iterdir()), [])

    def test_resumes_after_a_broken_connection(self):
        self.add("airbag")
        self.google.cut = 70000
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(
            self.google.sessions["/upload/1"]["data"], ("airbag" * 40000).encode()
        )
        self.assertEqual(len(self.google.starts), 1)

    def test_lost_answer_does_not_post_twice(self):
        self.add("airbag")
        self.google.lose = True
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual((len(self.google.videos), len(self.google.starts)), (1, 1))

    def test_crash_between_runs_does_not_post_twice(self):
        self.add("airbag")
        self.run_once()
        entry = self.ledger()["airbag"]
        lost = {
            "state": "uploading",
            "session": self.google.url + "/upload/1",
            "sha256": entry["sha256"],
            "title": "x",
        }
        (self.state / "ledger.json").write_text(json.dumps({"airbag": lost}))
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual((len(self.google.videos), len(self.google.starts)), (1, 1))

    def test_vanished_session_waits_for_a_person(self):
        self.add("airbag")
        self.google.gone = True
        for _ in range(2):
            with self.assertRaisesRegex(publish.Refused, "unclear"):
                self.run_once()
        self.assertEqual(len(self.google.starts), 1)

    def test_other_channel_is_refused(self):
        self.add("airbag")
        self.google.channel = "UC" + "b" * 22
        with self.assertRaisesRegex(publish.Refused, "another channel"):
            self.run_once()
        self.assertEqual(self.google.starts, [])

    def test_stop_and_end_of_the_experiment(self):
        self.add("airbag")
        self.assertIn("outside", self.run_once(86))
        self.assertIn("outside", self.run_once(-5))
        (self.outbox / "STOP").touch()
        self.assertIn("STOP", self.run_once())
        self.assertEqual(self.google.starts, [])

    def test_changed_or_repeated_film_is_refused(self):
        self.add("airbag")
        self.run_once()
        self.add("again", ("airbag" * 40000).encode())
        with self.assertRaisesRegex(publish.Refused, "already posted"):
            self.run_once(1)
        (self.outbox / "again/film.mp4").write_bytes(b"other")
        with self.assertRaisesRegex(publish.Refused, "not the one"):
            self.run_once(1)
        self.assertEqual(len(self.google.videos), 1)

    def test_rejection_and_wrong_visibility_are_reported(self):
        self.google.forced = "private"
        self.add("airbag")
        with self.assertRaisesRegex(publish.Refused, "is private, not public"):
            self.run_once()
        self.google.videos["video000001"]["status"] = {
            "uploadStatus": "rejected",
            "privacyStatus": "public",
            "rejectionReason": "duplicate",
        }
        with self.assertRaisesRegex(publish.Refused, "turned down"):
            self.run_once(1)
        self.assertEqual(self.ledger()["airbag"]["why"], "duplicate")

    def test_expired_login_names_the_cure(self):
        with self.assertRaisesRegex(publish.Refused, "invalid_grant.*log in again"):
            self.run_once(keys={**KEYS, "refresh_token": "old"})

    def test_public_list_hides_the_session(self):
        self.add("airbag")
        self.google.gone = True
        with self.assertRaises(publish.Refused):
            self.run_once()
        self.assertIn("session", self.ledger()["airbag"])
        self.assertNotIn("session", (self.state / "published.json").read_text())
        self.assertEqual((self.state / "ledger.json").stat().st_mode & 0o777, 0o600)

    def test_queue_checks_the_metadata(self):
        for bad in (
            {"title": ""},
            {"title": "x" * 101},
            {"title": "a<b"},
            {"tags": ["x" * 90] * 6},
            {"synthetic": "no"},
            {"description": "x" * 5001},
            {"extra": 1},
        ):
            with self.assertRaises(publish.Refused, msg=str(bad)):
                self.add("airbag", **bad)
        self.assertEqual(list(self.outbox.iterdir()), [])
        self.add("airbag")
        with self.assertRaisesRegex(publish.Refused, "already in the outbox"):
            self.add("airbag")
        with self.assertRaises(publish.Refused):
            self.add("../x")

    def test_login(self):
        client, pending = self.root / "client.json", self.root / "pending"
        client.write_text(
            json.dumps({"installed": {"client_id": "id", "client_secret": "s"}})
        )
        query = urllib.parse.parse_qs(
            urllib.parse.urlsplit(publish.login_url(client, pending)).query
        )
        back = {
            "state": query["state"][0],
            "code": "c",
            "scope": " ".join(publish.SCOPES),
        }

        def finish(**change):
            address = (
                publish.REDIRECT + "/?" + urllib.parse.urlencode({**back, **change})
            )
            return publish.login_finish(pending, address, self.google.url + "/token")

        self.assertEqual(
            finish(), {"client_id": "id", "client_secret": "s", "refresh_token": "new"}
        )
        with self.assertRaisesRegex(publish.Refused, "does not belong"):
            finish(state="x")
        with self.assertRaisesRegex(publish.Refused, "ticked"):
            finish(scope=publish.SCOPES[0])


if __name__ == "__main__":
    unittest.main()
