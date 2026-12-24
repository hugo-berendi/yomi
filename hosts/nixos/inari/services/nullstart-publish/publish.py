"""Publish finished films from the outbox to one YouTube channel, at most one a day.

  publish.py queue SLUG FILM.mp4 POST.json --outbox DIR     put a checked film in line
  publish.py run --config C --credentials F                 what the timer does
  publish.py login-url CLIENT.json PENDING                  print the consent link
  publish.py login-finish PENDING REDIRECT                  print the credentials JSON

The outbox holds SLUG/film.mp4 and SLUG/post.json; `run` only reads it. The
ledger remembers the upload session before the first byte is sent, so a crash
resumes that upload and never posts a film twice. When it cannot tell whether an
upload went through, it stops and leaves the decision to a person.
"""

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DAYS = 90
API = "https://www.googleapis.com"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REDIRECT = "http://127.0.0.1:8765"
# upload sends the film; readonly names the channel before and the processing result after.
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MAX_BYTES = 500_000_000
THUMBNAIL = "thumbnail.jpg"
MAX_THUMBNAIL = 2_000_000
RETRY = {500, 502, 503, 504}


class Refused(Exception):
    """Nothing was posted, and a person has to look."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # The upload answers 308 for "send the rest", and a token must not follow a redirect.
    def redirect_request(self, *_):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def call(method, url, headers=None, body=None, timeout=60):
    """(status, headers, bytes); status 0 when the connection failed."""
    request = urllib.request.Request(
        url, data=body, headers=headers or {}, method=method
    )
    try:
        with OPENER.open(request, timeout=timeout) as answer:
            return answer.status, answer.headers, answer.read(2_000_000)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, error.read(20_000)
    except (OSError, urllib.error.URLError):
        return 0, {}, b""


def reason(body):
    """Google's error code only: messages can carry account details."""
    try:
        error = json.loads(body)["error"]
        found = error if isinstance(error, str) else error["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return "unknown"
    return re.sub(r"[^A-Za-z0-9_]", "", str(found))[:60]


def write(path, value, mode=0o600):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name)
    with os.fdopen(fd, "w") as file:
        json.dump(value, file, ensure_ascii=False, indent=2, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    os.chmod(name, mode)
    os.replace(name, path)


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_post(post):
    """The metadata as YouTube accepts it, or Refused."""
    keys = {"title", "description", "tags", "synthetic", "sha256", "queued_at"}
    if not isinstance(post, dict) or set(post) != keys:
        raise Refused("post.json needs exactly: " + ", ".join(sorted(keys)))
    title, description, tags = post["title"], post["description"], post["tags"]
    if (
        not isinstance(title, str)
        or not 1 <= len(title.strip()) <= 100
        or re.search(r"[<>\n]", title)
    ):
        raise Refused("title: 1 to 100 characters, no < or >")
    if (
        not isinstance(description, str)
        or len(description.encode()) > 5000
        or re.search(r"[<>]", description)
    ):
        raise Refused("description: at most 5000 bytes, no < or >")
    if not isinstance(tags, list) or not all(
        isinstance(t, str) and 1 < len(t) <= 100 for t in tags
    ):
        raise Refused("tags: a list of short texts")
    if sum(len(t) + 3 for t in tags) > 500:
        raise Refused("tags: at most 500 characters together")
    if not isinstance(post["synthetic"], bool):
        raise Refused(
            "synthetic: true when the film shows realistic scenes that never happened"
        )
    if not re.fullmatch(r"[0-9a-f]{64}", str(post["sha256"])):
        raise Refused("sha256 is missing")
    dt.datetime.fromisoformat(post["queued_at"])
    return post


def queue(outbox, slug, film, post_file, thumbnail=None):
    if not SLUG.fullmatch(slug):
        raise Refused("slug: small letters, digits and hyphens")
    if (outbox / slug).exists():
        raise Refused(f"{slug} is already in the outbox")
    if thumbnail and not (
        thumbnail.read_bytes()[:3] == b"\xff\xd8\xff"
        and thumbnail.stat().st_size <= MAX_THUMBNAIL
    ):
        raise Refused("thumbnail: a JPEG of at most 2 MB")
    post = json.loads(Path(post_file).read_text())
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    post = check_post({**post, "sha256": sha256(film), "queued_at": now})
    part = Path(tempfile.mkdtemp(dir=outbox, prefix=".part-"))
    try:
        shutil.copyfile(film, part / "film.mp4")
        if sha256(part / "film.mp4") != post["sha256"]:
            raise Refused("the film changed while it was copied")
        write(part / "post.json", post, 0o640)
        os.chmod(part / "film.mp4", 0o640)
        if thumbnail:
            shutil.copyfile(thumbnail, part / THUMBNAIL)
            os.chmod(part / THUMBNAIL, 0o640)
        os.chmod(part, 0o750)
        part.rename(outbox / slug)  # the publisher never sees half a film
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return post


def waiting(outbox, ledger):
    """Queued films in order of arrival, without those the ledger knows as done."""
    found = []
    for folder in outbox.iterdir():
        if not SLUG.fullmatch(folder.name) or folder.is_symlink():
            continue
        entry = ledger.get(folder.name)
        if entry and entry["state"] != "uploading":
            continue
        try:
            post = check_post(json.loads((folder / "post.json").read_text()))
        except (OSError, ValueError) as error:
            raise Refused(f"{folder.name}: unreadable post.json") from error
        found.append((dt.datetime.fromisoformat(post["queued_at"]), folder, post))
    # An upload that has begun is finished before a new one starts.
    return sorted(found, key=lambda x: (x[1].name not in ledger, x[0], x[1].name))


class YouTube:
    def __init__(self, credentials, api=API, token_url=TOKEN, sleep=time.sleep):
        self.api, self.sleep = api, sleep
        form = {
            "grant_type": "refresh_token",
            **{
                k: credentials[k]
                for k in ("client_id", "client_secret", "refresh_token")
            },
        }
        status, _, body = call(
            "POST", token_url, body=urllib.parse.urlencode(form).encode()
        )
        if status != 200:
            raise Refused(
                f"login refused ({status} {reason(body)}); invalid_grant means: log in again"
            )
        self.auth = {"Authorization": "Bearer " + json.loads(body)["access_token"]}

    def get(self, path, **query):
        status, _, body = call(
            "GET",
            f"{self.api}/youtube/v3/{path}?{urllib.parse.urlencode(query)}",
            self.auth,
        )
        if status != 200:
            raise Refused(f"{path}: {status} {reason(body)}")
        return json.loads(body).get("items", [])

    def channels(self):
        return [c["id"] for c in self.get("channels", part="id", mine="true")]

    def start(self, post, size, visibility):
        """Open an upload session. Creates nothing visible yet."""
        body = {
            "snippet": {
                "title": post["title"].strip(),
                "description": post["description"],
                "tags": post["tags"],
                "categoryId": "27",
                "defaultLanguage": "en",
                "defaultAudioLanguage": "en",
            },
            "status": {
                "privacyStatus": visibility,
                "selfDeclaredMadeForKids": False,
                "containsSyntheticMedia": post["synthetic"],
            },
        }
        headers = {
            **self.auth,
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        }
        status, answer, text = call(
            "POST",
            f"{self.api}/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            headers,
            json.dumps(body).encode(),
        )
        session = answer.get("Location", "")
        if status != 200 or not session.startswith(self.api + "/"):
            raise Refused(f"no upload session: {status} {reason(text)}")
        return session

    def send(self, session, film):
        """The finished video resource, or None when the session no longer exists."""
        size = film.stat().st_size
        for attempt in range(6):
            if attempt:
                self.sleep(2**attempt)
            # Always ask first: only the server knows what arrived before a break.
            status, headers, body = call(
                "PUT",
                session,
                {
                    **self.auth,
                    "Content-Length": "0",
                    "Content-Range": f"bytes */{size}",
                },
                b"",
            )
            if status == 308:
                got = re.fullmatch(r"bytes=0-(\d+)", headers.get("Range") or "")
                first = int(got[1]) + 1 if got else 0
                with open(film, "rb") as file:
                    file.seek(first)
                    status, _, body = call(
                        "PUT",
                        session,
                        {
                            **self.auth,
                            "Content-Type": "video/mp4",
                            "Content-Length": str(size - first),
                            "Content-Range": f"bytes {first}-{size - 1}/{size}",
                        },
                        file,
                        timeout=1800,
                    )
            if status in (200, 201):
                return json.loads(body)
            if status in (404, 410):
                return None
            if status not in RETRY | {0, 308}:
                raise Refused(f"upload refused: {status} {reason(body)}")
        raise Refused("upload interrupted; the next run resumes it")

    def thumbnail(self, video, image):
        """ "set", "pending" or Google's reason. A Short takes its image only once processed."""
        for attempt in range(40):
            if attempt:
                self.sleep(30)
            found = self.get("videos", part="processingDetails", id=video)
            done = found and found[0].get("processingDetails", {})
            if done and done.get("processingStatus") == "succeeded":
                break
        else:
            return "pending"
        status, _, body = call(
            "POST",
            f"{self.api}/upload/youtube/v3/thumbnails/set?videoId={video}&uploadType=media",
            {**self.auth, "Content-Type": "image/jpeg"},
            image.read_bytes(),
        )
        if status == 200:
            return "set"
        return "pending" if status in RETRY | {0} else f"{status} {reason(body)}"


def review(youtube, ledger):
    """Record what became of earlier posts; returns the ones YouTube turned down."""
    posted = {e["video"]: e for e in ledger.values() if e["state"] == "published"}
    recent = sorted(posted, key=lambda v: posted[v]["at"])[-50:]
    bad = []
    if not recent:
        return bad
    seen = {
        v["id"]: v
        for v in youtube.get("videos", part="status,statistics", id=",".join(recent))
    }
    for video in recent:
        entry, found = posted[video], seen.get(video)
        if found is None:
            entry["youtube"] = "missing"
        else:
            entry["youtube"] = found["status"]["uploadStatus"]
            entry["visibility"] = found["status"]["privacyStatus"]
            entry["views"] = int(found.get("statistics", {}).get("viewCount", 0))
            if entry["youtube"] in ("rejected", "failed"):
                entry["why"] = found["status"].get("rejectionReason") or found[
                    "status"
                ].get("failureReason")
        if entry["youtube"] not in ("uploaded", "processed"):
            bad.append(video)
    return bad


def dress(client, outbox, ledger, save):
    """Give posted films their waiting thumbnails. The film is up either way."""
    for slug, entry in ledger.items():
        if entry.get("thumbnail") != "pending":
            continue
        entry["thumbnail"] = client.thumbnail(entry["video"], outbox / slug / THUMBNAIL)
        save()
        if entry["thumbnail"] not in ("set", "pending"):
            raise Refused(f"{slug} is up, but not its thumbnail: {entry['thumbnail']}")


def run(config, credentials, now=None, youtube=YouTube):
    now = now or dt.datetime.now().astimezone()
    outbox, state = Path(config["outbox"]), Path(config["state"])
    path = state / "ledger.json"
    ledger = json.loads(path.read_text()) if path.exists() else {}

    def save():
        write(path, ledger)
        # The same without the session address, which would let a reader upload.
        public = {
            s: {k: v for k, v in e.items() if k != "session"} for s, e in ledger.items()
        }
        write(state / "published.json", public, 0o644)

    if (outbox / "STOP").exists():
        return "stopped by the STOP file"
    unclear = [s for s, e in ledger.items() if e["state"] == "unclear"]
    if unclear:
        raise Refused(
            f"unclear whether {unclear[0]} was posted; look at the channel, then edit {path}"
        )
    client = youtube(credentials)
    channels = client.channels()
    if channels != [credentials["channel_id"]]:
        raise Refused(
            "the login belongs to another channel than the one it was stored for"
        )
    bad = review(client, ledger)
    save()
    if bad:
        raise Refused("YouTube turned down or removed: " + ", ".join(bad))
    dress(client, outbox, ledger, save)

    today = now.date()
    if not 0 <= (today - dt.date.fromisoformat(config["startDate"])).days < DAYS:
        return "outside the 90 days, nothing posted"
    if any(
        e["state"] == "published" and e["at"][:10] == today.isoformat()
        for e in ledger.values()
    ):
        return "already posted today"
    line = waiting(outbox, ledger)
    if not line:
        return "the outbox is empty"
    _, folder, post = line[0]
    slug, film = folder.name, folder / "film.mp4"
    if (
        film.is_symlink()
        or not 0 < film.stat().st_size <= MAX_BYTES
        or sha256(film) != post["sha256"]
    ):
        raise Refused(f"{slug}: the film is not the one that was queued")
    if any(s != slug and e["sha256"] == post["sha256"] for s, e in ledger.items()):
        raise Refused(f"{slug}: this film was already posted under another name")

    entry = ledger.get(slug)
    if entry is None:
        session = client.start(post, film.stat().st_size, config["visibility"])
        entry = ledger[slug] = {
            "state": "uploading",
            "session": session,
            "sha256": post["sha256"],
            "title": post["title"],
        }
        save()
    elif entry["sha256"] != post["sha256"]:
        raise Refused(f"{slug}: the film changed during the upload")
    video = client.send(entry["session"], film)
    if video is None:
        # The session is gone, and it may have ended because the upload was complete.
        entry["state"] = "unclear"
        save()
        raise Refused(
            f"unclear whether {slug} was posted; look at the channel, then edit {path}"
        )
    entry.pop("session")
    entry.update(
        state="published",
        video=video["id"],
        url="https://www.youtube.com/shorts/" + video["id"],
        at=now.isoformat(timespec="seconds"),
        visibility=video["status"]["privacyStatus"],
    )
    if (folder / THUMBNAIL).is_file():
        entry["thumbnail"] = "pending"
    save()
    if entry["visibility"] != config["visibility"]:
        raise Refused(
            f"{entry['url']} is {entry['visibility']}, not {config['visibility']}"
        )
    dress(client, outbox, ledger, save)
    return f"posted {slug}: {entry['url']} ({entry['visibility']})"


def login_url(client_file, pending):
    client = json.loads(Path(client_file).read_text())
    client = client.get("installed") or client.get("web") or client
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    write(
        Path(pending),
        {
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "verifier": verifier,
            "state": state,
        },
    )
    return (
        AUTH
        + "?"
        + urllib.parse.urlencode(
            {
                "client_id": client["client_id"],
                "redirect_uri": REDIRECT,
                "response_type": "code",
                "scope": " ".join(SCOPES),
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
                "access_type": "offline",
                "prompt": "consent",
            }
        )
    )


def login_finish(pending, redirect, token_url=TOKEN):
    """Exchange the address the browser ended on for lasting credentials."""
    kept = json.loads(Path(pending).read_text())
    answer = urllib.parse.parse_qs(urllib.parse.urlsplit(redirect.strip()).query)
    if answer.get("state") != [kept["state"]] or len(answer.get("code", [])) != 1:
        raise Refused("this address does not belong to the login that was started")
    if not set(SCOPES) <= set(answer.get("scope", [""])[0].split()):
        raise Refused("both YouTube permissions have to be ticked")
    form = {
        "grant_type": "authorization_code",
        "client_id": kept["client_id"],
        "client_secret": kept["client_secret"],
        "code": answer["code"][0],
        "code_verifier": kept["verifier"],
        "redirect_uri": REDIRECT,
    }
    status, _, body = call(
        "POST", token_url, body=urllib.parse.urlencode(form).encode()
    )
    token = json.loads(body).get("refresh_token") if status == 200 else None
    if not token:
        raise Refused(f"no lasting login: {status} {reason(body)}")
    return {
        "client_id": kept["client_id"],
        "client_secret": kept["client_secret"],
        "refresh_token": token,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("queue")
    p.add_argument("slug")
    p.add_argument("film", type=Path)
    p.add_argument("post", type=Path)
    p.add_argument("--outbox", type=Path, required=True)
    p.add_argument("--thumbnail", type=Path, help="JPEG, 9:16")
    p = commands.add_parser("run")
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--credentials", type=Path, required=True)
    p = commands.add_parser("login-url")
    p.add_argument("client")
    p.add_argument("pending")
    p = commands.add_parser("login-finish")
    p.add_argument("pending")
    p.add_argument(
        "redirect", type=Path, help="file holding the address from the browser"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "queue":
            post = queue(args.outbox, args.slug, args.film, args.post, args.thumbnail)
            print("queued", post["title"])
        elif args.command == "run":
            print(
                run(
                    json.loads(args.config.read_text()),
                    json.loads(args.credentials.read_text()),
                )
            )
        elif args.command == "login-url":
            print(login_url(args.client, args.pending))
        else:
            print(json.dumps(login_finish(args.pending, args.redirect.read_text())))
    except Refused as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
