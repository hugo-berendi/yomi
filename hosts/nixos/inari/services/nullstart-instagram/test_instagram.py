"""Offline tests for instagram.py against a small local stand-in for Meta's Graph API."""

import datetime as dt
import functools
import json
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import instagram
import publish

ACCOUNT = "1784"
NOW = dt.datetime(2026, 12, 26, 18, 30, tzinfo=dt.timezone(dt.timedelta(hours=1)))
KEYS = {"token": "secret-token", "account_id": ACCOUNT}
POST = {
    "title": "TESTDATEN",
    "description": "text",
    "tags": ["slow motion", "physics"],
    "synthetic": False,
}


class Meta(ThreadingHTTPServer):
    """`silent` takes the film without answering, `lose` posts without answering, once each."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.containers, self.media, self.paths = {}, {}, []
        self.account, self.losses = ACCOUNT, 0
        self.rejections = 0
        self.silent = self.lose = self.refuse = False

    def handle_error(self, *args):
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        server, path = self.server, urllib.parse.urlsplit(self.path).path[1:]
        server.paths.append(self.path)
        assert self.headers["Authorization"] == "Bearer secret-token"
        if path == "me/assigned_instagram_accounts":
            return self.answer(200, {"data": [{"id": server.account}]})
        if path == f"{ACCOUNT}/media":
            posts = [{"id": k, **v} for k, v in reversed(server.media.items())]
            return self.answer(200, {"data": posts})
        if path in server.media:
            return self.answer(200, {"permalink": f"https://example.org/{path}"})
        container = server.containers[path]
        phase = {"status": "error" if container.get("lost") else "complete"}
        return self.answer(
            200,
            {
                "status_code": container["state"],
                "video_status": {"uploading_phase": phase},
            },
        )

    def do_POST(self):
        server = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        server.paths.append(self.path)
        if self.path.startswith("/up/"):
            container = server.containers[self.path[4:]]
            container["film"] = body
            if server.losses:
                server.losses -= 1
                container["lost"] = True
                return self.answer(400, {"debug_info": {"retriable": False}})
            container["state"] = "FINISHED"
            if server.silent:
                self.connection.close()
                return None
            return self.answer(200, {"success": True})
        form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
        if self.path.endswith("/media"):
            name = f"c{len(server.containers) + 1}"
            server.containers[name] = {**form, "state": "IN_PROGRESS"}
            return self.answer(200, {"id": name})
        if server.rejections:
            server.rejections -= 1
            return self.answer(400, {"error": {"code": -1, "error_subcode": 2207032}})
        if server.refuse:
            return self.answer(400, {"error": {"code": 9, "message": "private"}})
        container = server.containers[form["creation_id"]]
        assert container["state"] == "FINISHED", container["state"]
        container["state"] = "PUBLISHED"
        name = f"m{len(server.media) + 1}"
        server.media[name] = {"caption": container["caption"]}
        if server.lose:
            server.lose = False
            self.connection.close()
            return None
        return self.answer(200, {"id": name})


class InstagramTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.outbox, self.state = self.root / "outbox", self.root / "state"
        self.outbox.mkdir()
        self.state.mkdir()
        self.youtube = {}
        self.meta = Meta()
        threading.Thread(target=self.meta.serve_forever, daemon=True).start()
        self.addCleanup(self.meta.server_close)
        self.addCleanup(self.meta.shutdown)

    def add(self, slug, day=25, **entry):
        film, meta = self.root / "film.mp4", self.root / "post.json"
        film.write_bytes((slug * 1000).encode())
        meta.write_text(json.dumps({**POST, "title": slug}))
        publish.queue(self.outbox, slug, film, meta)
        self.youtube[slug] = {
            "state": "published",
            "visibility": "public",
            "at": f"2026-12-{day}T18:00:00+01:00",
            **entry,
        }

    def run_once(self, days=0):
        listed = self.root / "published.json"
        listed.write_text(json.dumps(self.youtube))
        config = {
            "outbox": str(self.outbox),
            "state": str(self.state),
            "youtube": str(listed),
            "startDate": "2026-12-25",
        }
        client = functools.partial(
            instagram.Instagram,
            graph=self.meta.url,
            upload=self.meta.url + "/up",
            sleep=lambda s: None,
        )
        return instagram.run(config, KEYS, NOW + dt.timedelta(days=days), client)

    def test_follows_youtube_one_film_a_day(self):
        self.add("popcorn", 26)
        self.add("airbag", 25)
        self.add("waiting", state="uploading")
        self.add("hidden", visibility="private")
        self.assertEqual(self.run_once(), "posted airbag: https://example.org/m1")
        self.assertEqual(self.run_once(), "already posted today")
        self.assertIn("posted popcorn", self.run_once(1))
        self.assertEqual(self.run_once(2), "nothing new on YouTube")
        sent = self.meta.containers["c1"]
        self.assertEqual(sent["film"], ("airbag" * 1000).encode())
        self.assertEqual(sent["caption"], "airbag\n\ntext\n\n#slowmotion #physics")
        self.assertEqual(
            (sent["media_type"], sent["is_ai_generated"]), ("REELS", "true")
        )

    def test_film_that_arrived_without_an_answer_is_posted(self):
        self.add("airbag")
        self.meta.silent = True
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(len(self.meta.containers), 1)

    def test_lost_answer_does_not_post_twice(self):
        self.add("airbag")
        self.meta.lose = True
        with self.assertRaisesRegex(publish.Refused, "no answer"):
            self.run_once()
        self.assertEqual(self.run_once(), "posted airbag: https://example.org/m1")
        self.assertEqual((len(self.meta.media), len(self.meta.containers)), (1, 1))

    def test_refused_publishing_is_tried_again_with_the_same_upload(self):
        self.add("airbag")
        self.meta.refuse = True
        with self.assertRaisesRegex(publish.Refused, "refused: 400 code 9/0"):
            self.run_once()
        self.meta.refuse = False
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(len(self.meta.containers), 1)

    def test_rejected_container_is_replaced_once(self):
        self.add("airbag")
        self.meta.rejections = 1
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual((len(self.meta.media), len(self.meta.containers)), (1, 2))

    def test_second_rejection_stops_and_keeps_latest_container(self):
        self.add("airbag")
        self.meta.rejections = 2
        with self.assertRaisesRegex(publish.Refused, "2207032"):
            self.run_once()
        self.assertEqual(len(self.meta.containers), 2)
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual(self.meta.containers["c2"]["state"], "PUBLISHED")

    def test_rejection_with_visible_post_does_not_repeat_it(self):
        self.add("airbag")
        self.meta.rejections = 1
        self.meta.media["m1"] = {
            "caption": instagram.caption({**POST, "title": "airbag"})
        }
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual((len(self.meta.media), len(self.meta.containers)), (1, 1))

    def test_expired_container_is_replaced(self):
        self.add("airbag")
        self.meta.refuse = True
        with self.assertRaises(publish.Refused):
            self.run_once()
        self.meta.refuse = False
        self.meta.containers["c1"]["state"] = "EXPIRED"
        self.assertIn("posted airbag", self.run_once(2))
        self.assertEqual((len(self.meta.media), len(self.meta.containers)), (1, 2))

    def test_lost_uploads_are_repeated(self):
        self.add("airbag")
        self.meta.losses = 4
        self.assertIn("posted airbag", self.run_once())
        self.assertEqual((len(self.meta.media), len(self.meta.containers)), (1, 5))

    def test_gives_up_until_the_next_run(self):
        self.add("airbag")
        self.meta.losses = instagram.ATTEMPTS
        with self.assertRaisesRegex(publish.Refused, "lost the film 12 times"):
            self.run_once()
        self.assertEqual(self.meta.media, {})
        self.assertIn("posted airbag", self.run_once())

    def test_other_account_changed_film_stop_and_end(self):
        self.add("airbag")
        self.meta.account = "9"
        with self.assertRaisesRegex(publish.Refused, "other accounts"):
            self.run_once()
        self.meta.account = ACCOUNT
        self.assertIn("outside", self.run_once(90))
        (self.outbox / "STOP").touch()
        self.assertIn("STOP", self.run_once())
        (self.outbox / "STOP").unlink()
        (self.outbox / "airbag/film.mp4").write_bytes(b"other")
        with self.assertRaisesRegex(publish.Refused, "not the one"):
            self.run_once()
        self.assertEqual(self.meta.containers, {})

    def test_token_stays_out_of_addresses_and_files(self):
        self.add("airbag")
        self.run_once()
        self.assertNotIn("secret", "".join(self.meta.paths))
        for file in self.state.iterdir():
            self.assertNotIn("secret", file.read_text())

    def test_long_caption_keeps_its_tags(self):
        text = instagram.caption({**POST, "description": "x" * 5000})
        self.assertLessEqual(len(text), instagram.MAX_CAPTION)
        self.assertTrue(text.endswith("\n\n#slowmotion #physics"))


if __name__ == "__main__":
    unittest.main()
