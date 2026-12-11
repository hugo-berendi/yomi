"""Bounded feed transport, parsing and deterministic source ownership."""

import datetime as dt
import hashlib
import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SOURCES = [
    (
        "heise Developer",
        "Developer",
        "https://www.heise.de/developer/rss/news-atom.xml",
        ("www.heise.de",),
    ),
    (
        "NixOS",
        "Developer",
        "https://nixos.org/blog/announcements-rss.xml",
        ("nixos.org",),
    ),
    ("Node.js", "Developer", "https://nodejs.org/en/feed/blog.xml", ("nodejs.org",)),
    (
        "TypeScript",
        "Developer",
        "https://devblogs.microsoft.com/typescript/feed/",
        ("devblogs.microsoft.com",),
    ),
    ("Astro", "Developer", "https://astro.build/rss.xml", ("astro.build",)),
    (
        "BR24",
        "Bayern, Deutschland und Welt",
        "https://feeds.br24.de/rss/nachrichten",
        ("www.br.de",),
    ),
    (
        "tagesschau",
        "Bayern, Deutschland und Welt",
        "https://www.tagesschau.de/xml/rss2",
        ("www.tagesschau.de",),
    ),
    (
        "heise",
        "Technik und IT",
        "https://www.heise.de/rss/heise-atom.xml",
        ("www.heise.de",),
    ),
    (
        "Good News",
        "Positiv und konstruktiv",
        "https://goodnews.eu/feed/",
        ("goodnews.eu",),
    ),
]


GROUPS = list(dict.fromkeys(source[1] for source in SOURCES))


MAX_FEED = 2_000_000


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, _attrs):
        if tag in ("script", "style"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def text_only(text, limit):
    parser = TextOnly()
    parser.feed(text)
    return " ".join("".join(parser.parts).split())[:limit]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _newurl):
        raise ValueError("Redirect refused: feed URLs must be explicitly verified")


def read_url(url, limit, timeout, data=None):
    # Ignore inherited proxy settings: the model must stay on loopback.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(
        url,
        data=data,
        headers={
            "User-Agent": "Yomi-News-Briefing/1.0",
            "Accept": "application/json"
            if data is not None
            else "application/atom+xml, application/rss+xml, application/xml",
            **({"Content-Type": "application/json"} if data is not None else {}),
        },
    )
    deadline = time.monotonic() + timeout
    with opener.open(request, timeout=timeout) as response:
        chunks = []
        size = 0
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("Response deadline exceeded")
            chunk = response.read1(min(65536, limit + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > limit:
                raise ValueError("Response exceeds size limit")
        return b"".join(chunks)


# Permanent redirect destinations verified on 2026-12-11; refuse all other redirects.
FEED_DESTINATIONS = {
    "https://www.heise.de/developer/rss/news-atom.xml": "https://www.heise.de/developer/feed.xml",
    "https://www.tagesschau.de/xml/rss2": "https://www.tagesschau.de/infoservices/alle-meldungen-100~rss2.xml",
}


def fetch_feed(source):
    if source not in SOURCES:
        raise ValueError("Unknown feed")
    return read_url(FEED_DESTINATIONS.get(source[2], source[2]), MAX_FEED, 25)


def canonical_url(url):
    parts = urlsplit(url)
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query)
        if not k.startswith("utm_") and k not in ("wt_mc", "fbclid")
    ]
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path.rstrip("/"),
            urlencode(sorted(query)),
            "",
        )
    )


def article_key(article):
    return hashlib.sha256(canonical_url(article["url"]).encode()).hexdigest()


def parse_feed(raw, source, now):
    if len(raw) > MAX_FEED or re.search(rb"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("Unsafe or oversized XML")
    root = ET.fromstring(raw.decode("utf-8-sig"))
    # RSS and Atom use the same local field names after removing namespaces.
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    if root.tag not in ("rss", "feed", "RDF"):
        raise ValueError("Not an RSS/Atom feed")
    items = root.findall(".//item") if root.tag != "feed" else root.findall("entry")
    result = []
    for item in items:
        url = item.findtext("link") or ""
        if root.tag == "feed":
            url = next(
                (
                    el.get("href", "")
                    for el in item.findall("link")
                    if el.get("rel", "alternate") == "alternate"
                ),
                "",
            )
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.hostname not in source[3]
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
            or any(c.isspace() or ord(c) < 32 for c in url)
            or len(url) > 2048
        ):
            continue
        date = (
            item.findtext("published")
            or item.findtext("pubDate")
            or item.findtext("updated")
            or item.findtext("date")
        )
        try:
            try:
                published = dt.datetime.fromisoformat(date.replace("Z", "+00:00"))
            except ValueError:
                published = parsedate_to_datetime(date)
            if published.tzinfo is None or not dt.timedelta(
                0
            ) <= now - published <= dt.timedelta(hours=30):
                continue
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        title = text_only(item.findtext("title") or "", 240)
        snippet = text_only(
            item.findtext("description")
            or item.findtext("summary")
            or item.findtext("encoded")
            or item.findtext("content")
            or "",
            1000,
        )
        if not title or not snippet:
            continue
        article = {
            "title": title,
            "snippet": snippet,
            "url": url,
            "source": source[0],
            "group": source[1],
        }
        article["id"] = article_key(article)
        result.append(article)
    return result


def deduplicate(articles, seen):
    keys = set(seen)
    titles = set()
    result = []
    for article in articles:
        title = re.sub(r"\W+", "", article["title"].casefold())
        key = article_key(article)
        if key not in keys and title not in titles:
            result.append(article)
            keys.add(key)
            titles.add(title)
    return result
