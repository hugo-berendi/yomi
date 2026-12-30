import datetime as dt
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import briefing as b
import feeds

NOW = dt.datetime(2026, 12, 11, 6, tzinfo=dt.timezone.utc)


def feed(count=7):
    return (
        "<rss><channel>"
        + "".join(
            f"<item><title>Release {i}</title><link>https://www.heise.de/news/{i}</link>"
            "<description>Eine konkrete Änderung.</description>"
            "<pubDate>Fri, 11 Dec 2026 05:00:00 GMT</pubDate></item>"
            for i in range(count)
        )
        + "</channel></rss>"
    ).encode()


def answer(articles):
    return [
        {
            "id": a["id"],
            "what": "Eine Änderung &lt;script&gt;.",
            "why": "Sie betrifft Entwickler.",
        }
        for a in articles
    ]


class BriefingTests(unittest.TestCase):
    def test_hourly_retry_reuses_only_unchanged_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(
                    b, "summarize", side_effect=lambda batch: answer(batch[1:])
                ),
                patch.object(b.time, "monotonic", side_effect=[0, 0, 901]),
            ):
                self.assertFalse(b.publish(path, NOW))
            self.assertFalse(path.exists())
            changed = feed().replace(b"Release 1", b"Updated")
            with (
                patch.object(b, "fetch_feed", return_value=changed),
                patch.object(b, "summarize", side_effect=answer) as model,
            ):
                self.assertTrue(b.publish(path, NOW + dt.timedelta(hours=1)))
            self.assertEqual(
                [a["title"] for a in model.call_args.args[0]], ["Updated", "Release 6"]
            )
            self.assertEqual(len(b.load_state(path)["editions"][0]["seen"]), 6)
            self.assertFalse(path.with_suffix(".progress").exists())

    def test_rejected_model_batch_is_retried_as_two_smaller_batches(self):
        def summarize(articles):
            selection = answer(articles)
            return selection if len(articles) < 6 else selection[:-1] + selection[:1]

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(b, "fetch_feed", return_value=feed()),
            patch.object(b, "summarize", side_effect=summarize) as model,
        ):
            path = Path(tmp) / "edition.json"
            self.assertTrue(b.publish(path, NOW))
            self.assertEqual(len(b.load_state(path)["editions"][0]["seen"]), 7)
            self.assertEqual(
                [len(c.args[0]) for c in model.call_args_list], [6, 3, 3, 1]
            )

    def test_invalid_smaller_batch_preserves_previous_edition(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(b, "fetch_feed", return_value=feed()),
            patch.object(b, "summarize", side_effect=answer),
        ):
            path = Path(tmp) / "edition.json"
            b.publish(path, NOW - dt.timedelta(days=1))
            original = path.read_bytes()
            with (
                patch.object(b, "summarize", side_effect=[[None], [None]]) as model,
                self.assertRaisesRegex(b.ModelResponseError, "invalid story fields"),
            ):
                b.publish(path, NOW)
            self.assertEqual(model.call_count, 2)
            self.assertEqual(path.read_bytes(), original)

    def test_publishes_more_than_five_and_repeats_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(b, "summarize", side_effect=answer),
            ):
                self.assertTrue(b.publish(path, NOW))
            original = path.read_bytes()
            with patch.object(
                b, "fetch_feed", side_effect=AssertionError("repeat fetched")
            ):
                self.assertFalse(b.publish(path, NOW))
            self.assertEqual(original, path.read_bytes())
            rss = ET.fromstring(b.render_rss(json.loads(original)))
            self.assertEqual(len(rss.findall("channel/item")), 1)
            item = rss.find("channel/item")
            self.assertEqual(item.findtext("guid"), "urn:yomi:news:2026-12-11")
            self.assertEqual(item.findtext("description").count("<h3>"), 7)

    def test_failed_feed_or_model_preserves_old_edition_then_retry_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(b, "summarize", side_effect=answer),
            ):
                b.publish(path, NOW)
            original = path.read_bytes()
            tomorrow = NOW + dt.timedelta(hours=2)
            tomorrow = tomorrow.replace(day=12)
            fresh = (
                feed()
                .replace(b"Release", b"New")
                .replace(b"/news/", b"/new/")
                .replace(b"11 Dec", b"12 Dec")
            )
            for target in ["fetch_feed", "summarize"]:
                with (
                    patch.object(b, "fetch_feed", return_value=fresh),
                    patch.object(b, target, side_effect=RuntimeError("outage")),
                    self.assertRaises(RuntimeError),
                ):
                    b.publish(path, tomorrow)
                self.assertEqual(path.read_bytes(), original)
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(b, "summarize", side_effect=answer),
            ):
                b.publish(path, tomorrow)
            data = json.loads(path.read_text())
            self.assertEqual(len(data["editions"]), 2)
            self.assertNotIn("<h3>", data["editions"][-1]["html"])

    def test_feed_boundary_rejects_entities_links_and_undated_items(self):
        source = b.SOURCES[0]
        with self.assertRaises(ValueError):
            b.parse_feed(b'<!DOCTYPE rss [<!ENTITY x "boom">]><rss/>', source, NOW)
        xml = feed(1).replace(
            b"https://www.heise.de/news/0", b"https://evil.test/prompt"
        )
        self.assertEqual(b.parse_feed(xml, source, NOW), [])
        self.assertEqual(
            b.parse_feed(
                feed(1)
                .replace(b"<pubDate>", b"<ignored>")
                .replace(b"</pubDate>", b"</ignored>"),
                source,
                NOW,
            ),
            [],
        )

    def test_model_cannot_supply_links_unknown_ids_duplicate_ids_or_tools(self):
        articles = [
            {
                "id": "a",
                "title": "A",
                "snippet": "B",
                "url": "https://www.heise.de/a",
                "group": "Developer",
                "source": "heise",
            }
        ]
        for result in [
            [{"id": "evil", "what": "x", "why": "y"}],
            answer(articles) * 2,
            [{"id": "a", "what": [], "why": "x"}],
        ]:
            with self.assertRaises(ValueError):
                b.validate_selection(result, articles)
        self.assertEqual(
            b.validate_selection(answer(articles), articles)[0]["url"],
            "https://www.heise.de/a",
        )
        with self.assertRaises(ValueError):
            b.completion_content(
                {"choices": [{"message": {"tool_calls": [{}], "content": "[]"}}]}
            )

    def test_html_escapes_both_feed_and_model_text(self):
        article = {
            "id": "a",
            "title": "<img src=x onerror=alert(1)>",
            "url": "https://www.heise.de/a?x=1&y=2",
            "group": "Developer",
            "source": "heise",
            "what": "<script>alert(1)</script>",
            "why": "<b>why</b>",
        }
        html = b.edition_html([article])
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("x=1&amp;y=2", html)

    def test_atomic_write_failure_keeps_previous_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(b, "summarize", side_effect=answer),
            ):
                b.publish(path, NOW)
                original = path.read_bytes()
                with (
                    patch.object(b.os, "replace", side_effect=OSError("disk failure")),
                    self.assertRaises(OSError),
                ):
                    b.publish(path, NOW + dt.timedelta(days=1))
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.glob(".edition-*")), [])

    def test_summarize_allows_slow_local_model_responses(self):
        articles = b.parse_feed(feed(1), b.SOURCES[0], NOW)
        choice = {
            "message": {"content": json.dumps(answer(articles))},
            "finish_reason": "stop",
        }
        response = json.dumps({"choices": [choice]}).encode()
        with (
            patch.dict(b.os.environ, {"NEWS_ALLOW_MODEL_WAKE": "1"}),
            patch.object(b, "read_url", return_value=response) as read,
        ):
            self.assertEqual(len(b.summarize(articles)), 1)
        self.assertEqual(read.call_args.args[2], 180)
        payload = json.loads(read.call_args.args[3])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})

    def test_summarize_refuses_external_endpoint_and_sleeping_model(self):
        with (
            patch.object(b, "AI_URL", "https://external.test/v1/chat/completions"),
            self.assertRaises(ValueError),
        ):
            b.summarize([])
        with (
            patch.dict(b.os.environ, {"NEWS_ALLOW_MODEL_WAKE": "0"}),
            patch.object(b, "read_url", return_value=b'{"is_sleeping":true}'),
            self.assertRaises(ValueError),
        ):
            b.summarize([])

    def test_source_has_to_be_declared_and_oversized_xml_is_rejected(self):
        with self.assertRaises(ValueError):
            b.fetch_feed(("evil", "Developer", "https://evil.test", ("evil.test",)))
        with self.assertRaises(ValueError):
            b.parse_feed(b"x" * (feeds.MAX_FEED + 1), b.SOURCES[0], NOW)

    def test_large_historical_feed_keeps_recent_entries(self):
        raw = feed(1).replace(
            b"</channel>", b"<item><title>Old</title></item>" * 1083 + b"</channel>"
        )
        self.assertEqual(len(b.parse_feed(raw, b.SOURCES[0], NOW)), 1)

    def test_atom_dates_timezone_dedup_and_original_link(self):
        raw = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Release</title>
        <link href="https://www.heise.de/a?utm_source=rss&amp;x=1"/><summary>Text</summary>
        <published>2026-12-11T05:30:00Z</published></entry></feed>"""
        articles = b.parse_feed(raw, b.SOURCES[0], NOW)
        self.assertEqual(
            articles[0]["url"], "https://www.heise.de/a?utm_source=rss&x=1"
        )
        self.assertEqual(len(b.deduplicate(articles * 2, set())), 1)
        self.assertEqual(
            b.day_key(dt.datetime(2026, 12, 10, 23, 30, tzinfo=dt.timezone.utc)),
            "2026-12-11",
        )
        self.assertEqual(
            b.day_key(dt.datetime(2026, 6, 10, 22, 30, tzinfo=dt.timezone.utc)),
            "2026-06-11",
        )

    def test_no_selected_stories_is_honest_and_retention_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "edition.json"
            with (
                patch.object(b, "fetch_feed", return_value=feed()),
                patch.object(b, "summarize", return_value=[]),
            ):
                for day in range(35):
                    b.publish(path, NOW + dt.timedelta(days=day))
            data = json.loads(path.read_text())
            self.assertEqual(len(data["editions"]), 30)
            self.assertIn("Keine", data["editions"][-1]["html"])
            self.assertEqual(
                len(ET.fromstring(b.render_rss(data)).findall("channel/item")), 30
            )


if __name__ == "__main__":
    unittest.main()
