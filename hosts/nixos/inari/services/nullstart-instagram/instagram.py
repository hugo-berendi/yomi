"""Post films that are public on YouTube to one Instagram account as reels, at most one a day.

  instagram.py --config C --credentials F      what the timer does

It reads the outbox and the YouTube publisher's published.json and keeps its own
ledger. An uploaded film stays an invisible container until it is published, so
only that last step can post. The ledger remembers the container before it, and a
later run asks Instagram what became of it: a crash never posts a film twice.
"""

import argparse
import datetime as dt
import json
import sys
import time
import urllib.parse
from pathlib import Path

from publish import DAYS, RETRY, SLUG, Refused, call, check_post, sha256, write

GRAPH = "https://graph.facebook.com/v27.0"
UPLOAD = "https://rupload.facebook.com/ig-api-upload/v27.0"
MAX_BYTES = 300_000_000
MAX_CAPTION = 2200
# Meta loses uploads at random (400 ProcessingFailedError or no answer after half a
# minute): 8 of 13 on 2026-12-26, whatever the file size, headers or HTTP version. A lost
# one leaves an empty container behind, so trying again is harmless.
ATTEMPTS = 12


def reason(body):
    """Meta's error numbers only: messages can carry account details."""
    try:
        error = json.loads(body)["error"]
        return f"code {int(error['code'])}/{int(error.get('error_subcode', 0))}"
    except (ValueError, KeyError, TypeError):
        return "unknown"


def caption(post):
    tags = " ".join(
        "#" + "".join(c for c in t if c.isalnum()) for t in post["tags"][:5]
    )
    text = f"{post['title'].strip()}\n\n{post['description'].strip()}"
    return f"{text[: MAX_CAPTION - len(tags) - 2].rstrip()}\n\n{tags}".strip()


class ContainerRejected(Refused):
    """Meta explicitly requested a new media container."""


class Instagram:
    def __init__(self, credentials, graph=GRAPH, upload=UPLOAD, sleep=time.sleep):
        self.graph, self.upload, self.sleep = graph, upload, sleep
        self.token, self.account = credentials["token"], credentials["account_id"]

    def ask(self, method, path, **values):
        """(status, answer). The token travels in a header, never in an address."""
        query = urllib.parse.urlencode(values)
        status, _, body = call(
            method,
            f"{self.graph}/{path}" + (f"?{query}" if method == "GET" else ""),
            {"Authorization": "Bearer " + self.token},
            query.encode() if method == "POST" else None,
        )
        return (status, json.loads(body)) if status == 200 else (status, reason(body))

    def get(self, path, **values):
        status, answer = self.ask("GET", path, **values)
        if status != 200:
            raise Refused(f"Instagram: {status} {answer}; code 190 means: new token")
        return answer

    def accounts(self):
        found = self.get("me/assigned_instagram_accounts", fields="id")
        return [a["id"] for a in found.get("data", [])]

    def status(self, container):
        return self.get(container, fields="status_code").get("status_code")

    def prepare(self, text, film):
        """Upload the film into a new container that nobody can see yet."""
        for attempt in range(ATTEMPTS):
            if attempt:
                self.sleep(30)
            container = self.fill(text, film)
            if container:
                return container
        raise Refused(f"Instagram lost the film {ATTEMPTS} times; the next run goes on")

    def fill(self, text, film):
        """The container once it is ready, or None when Meta lost the film."""
        status, answer = self.ask(
            "POST",
            f"{self.account}/media",
            media_type="REELS",
            upload_type="resumable",
            caption=text,
            share_to_feed="true",
            # The narrator is a synthetic voice, which Meta wants labelled.
            is_ai_generated="true",
        )
        if status != 200:
            raise Refused(f"no container: {status} {answer}")
        container = answer["id"]
        with open(film, "rb") as file:
            # The answer says little: only the container knows whether the film arrived.
            call(
                "POST",
                f"{self.upload}/{container}",
                {
                    "Authorization": "OAuth " + self.token,
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(film.stat().st_size),
                    "offset": "0",
                    "file_size": str(film.stat().st_size),
                },
                file,
                timeout=150,
            )
        for _ in range(12):
            found = self.get(container, fields="status_code,video_status")
            if found.get("status_code") == "FINISHED":
                return container
            phases = found.get("video_status", {}).values()
            if found.get("status_code") != "IN_PROGRESS" or any(
                p.get("status") == "error" for p in phases if isinstance(p, dict)
            ):
                return None
            self.sleep(10)
        return None

    def publish(self, container):
        status, answer = self.ask(
            "POST", f"{self.account}/media_publish", creation_id=container
        )
        if status == 200:
            return answer["id"]
        if status == 400 and answer == "code -1/2207032":
            raise ContainerRejected(f"publishing refused: {status} {answer}")
        if status in RETRY | {0}:
            raise Refused(
                "no answer to the publishing; the next run looks what happened"
            )
        raise Refused(f"publishing refused: {status} {answer}")

    def newest(self, text):
        """The latest post with this caption, for a container whose answer was lost."""
        found = self.get(f"{self.account}/media", fields="id,caption", limit=10)
        return next(
            (m["id"] for m in found.get("data", []) if m.get("caption") == text), None
        )


def waiting(outbox, youtube, ledger):
    """Films in the order YouTube got them; one that was being published comes first."""
    slugs = [
        s
        for s, e in youtube.items()
        if SLUG.fullmatch(s)
        and e.get("state") == "published"
        and e.get("visibility") == "public"
        and ledger.get(s, {}).get("state") != "published"
        and (outbox / s).is_dir()
    ]
    return sorted(slugs, key=lambda s: (s not in ledger, youtube[s]["at"]))


def run(config, credentials, now=None, instagram=Instagram):
    now = now or dt.datetime.now().astimezone()
    outbox, state = Path(config["outbox"]), Path(config["state"])
    path = state / "ledger.json"
    ledger = json.loads(path.read_text()) if path.exists() else {}

    def save():
        write(path, ledger)
        write(state / "published.json", ledger, 0o644)

    if (outbox / "STOP").exists():
        return "stopped by the STOP file"
    today = now.date()
    if not 0 <= (today - dt.date.fromisoformat(config["startDate"])).days < DAYS:
        return "outside the 90 days, nothing posted"
    if any(
        e["state"] == "published" and e["at"][:10] == today.isoformat()
        for e in ledger.values()
    ):
        return "already posted today"
    line = waiting(outbox, json.loads(Path(config["youtube"]).read_text()), ledger)
    if not line:
        return "nothing new on YouTube"
    slug = line[0]
    folder = outbox / slug
    post = check_post(json.loads((folder / "post.json").read_text()))
    film, text = folder / "film.mp4", caption(post)
    if (
        film.is_symlink()
        or not 0 < film.stat().st_size <= MAX_BYTES
        or sha256(film) != post["sha256"]
    ):
        raise Refused(f"{slug}: the film is not the one that was queued")

    client = instagram(credentials)
    if client.accounts() != [credentials["account_id"]]:
        raise Refused(
            "the token belongs to other accounts than the one it was stored for"
        )
    media, entry = None, ledger.get(slug)
    for attempt in range(2):
        before = client.status(entry["container"]) if entry else None
        if entry and before not in ("PUBLISHED", "FINISHED", "ERROR", "EXPIRED"):
            raise Refused(
                f"{slug}: publishing is still going on; the next run looks again"
            )
        if before == "PUBLISHED" or attempt:
            media = client.newest(text)
            if media:
                break
            if before == "PUBLISHED":
                raise Refused(
                    f"{slug} was posted, but is not on the account; edit {path}"
                )
        if before != "FINISHED" or attempt:
            entry = {"state": "publishing", "container": client.prepare(text, film)}
            ledger[slug] = entry
            save()
        try:
            media = client.publish(entry["container"])
            break
        except ContainerRejected:
            # Reconcile before replacing a rejected upload, at most once per run.
            if attempt:
                raise
    entry.update(state="published", media=media, at=now.isoformat(timespec="seconds"))
    entry.pop("container")
    save()
    entry["url"] = client.get(media, fields="permalink")["permalink"]
    save()
    return f"posted {slug}: {entry['url']}"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print(
            run(
                json.loads(args.config.read_text()),
                json.loads(args.credentials.read_text()),
            )
        )
    except Refused as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
