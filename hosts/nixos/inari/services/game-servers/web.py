"""A small same-origin control page, served behind Pangolin's sign-in."""

import asyncio
import html
import math
import secrets
from http import HTTPStatus
from urllib.parse import parse_qs, urlsplit

TITLES = {"valheim": "Valheim", "vrising": "V Rising", "windrose": "Windrose"}
STYLE = """
  :root { color-scheme: dark; font: 1rem/1.5 system-ui, sans-serif;
          background: #171922; color: #f0eff4; }
  body { max-width: 34rem; margin: auto; padding: 2rem 1rem; }
  h1 { margin: 0 0 1.5rem; font-size: 2.2rem; }
  section { border-top: 1px solid #444753; padding: 1.1rem 0; }
  h2 { font-size: 1.25rem; margin: 0; }
  p { color: #c5c6cf; margin: .25rem 0; }
  button { font: inherit; font-weight: 600; min-height: 3rem; width: 100%;
           margin-top: .6rem; padding: .5rem 1rem; border: 0; border-radius: .45rem;
           background: #dbd3fa; color: #201831; cursor: pointer; }
  button:focus-visible { outline: 2px solid #fff; outline-offset: 3px; }
  code { color: #f0eff4; font-weight: 600; font-size: 1.1em; }
"""


class Web:
    def __init__(self, games, origin):
        self.games = games
        self.origin = origin
        self.host = urlsplit(origin).netloc
        self.token = secrets.token_urlsafe(32)

    def page(self):
        sections = []
        refresh_needed = False
        for name, game in self.games.items():
            detail = ""
            form = ""
            if game.wake_at is not None or game.phase == "activating":
                state = "Startet"
                refresh_needed = True
            elif game.phase == "active":
                refresh_needed = True
                state = "Startet"
                if game.ready_seen:
                    state = (
                        "Läuft" if game.players.ready else "Spielstatus wird geprüft"
                    )
                if game.players.ready and name != "vrising":
                    count = game.players.count
                    detail += (
                        f"<p>Spieler: {count if count is not None else 'unbekannt'}</p>"
                    )
                if game.players.join_code:
                    detail += f"<p>Beitrittscode: <code>{html.escape(game.players.join_code)}</code></p>"
                if game.idle_since is not None:
                    minutes = max(
                        0, math.ceil((3600 - (game.clock() - game.idle_since)) / 60)
                    )
                    detail += f"<p>Abschaltung bei Leerlauf in etwa {minutes} Min.</p>"
            elif game.phase == "deactivating":
                state = "Fährt herunter"
                refresh_needed = True
            elif game.phase in ("inactive", "failed"):
                state = "Aus" if game.phase == "inactive" else "Start fehlgeschlagen"
                form = (
                    f'<form method="post" action="/start/{name}">'
                    f'<input type="hidden" name="token" value="{self.token}">'
                    f"<button>{TITLES[name]} starten</button></form>"
                )
            else:
                state = "Status wird geprüft"
                refresh_needed = True
            sections.append(
                f"<section><h2>{TITLES[name]}</h2><p>{state}</p>{detail}{form}</section>"
            )
        refresh = '<meta http-equiv="refresh" content="10">' if refresh_needed else ""
        return (
            '<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"{refresh}<title>Spielserver</title><style>{STYLE}</style></head>"
            "<body><main><h1>Spielserver</h1>"
            + "".join(sections)
            + "</main></body></html>"
        ).encode()

    async def route(self, reader):
        # Not ASCII: Pangolin passes on the visitor's name, umlauts included.
        request = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        request_line, *lines = request.strip("\r\n").split("\r\n")
        method, target, _version = request_line.split()
        path = target.partition("?")[0]  # the sign-in may leave a query behind
        headers = {}
        for line in lines:
            key, value = line.split(":", 1)
            key = key.lower()
            if key in headers:
                return HTTPStatus.BAD_REQUEST, b""
            headers[key] = value.strip()
        if headers.get("host") != self.host or "transfer-encoding" in headers:
            return HTTPStatus.BAD_REQUEST, b""
        if path == "/" and method == "GET":
            return HTTPStatus.OK, self.page()
        game = (
            self.games.get(path.removeprefix("/start/"))
            if path.startswith("/start/")
            else None
        )
        if game is None:
            return HTTPStatus.NOT_FOUND, b""
        if method != "POST":
            return HTTPStatus.METHOD_NOT_ALLOWED, b""
        if headers.get("origin") != self.origin:
            return HTTPStatus.FORBIDDEN, b""
        length = int(headers.get("content-length", "0"))
        if (
            not 0 < length <= 128
            or headers.get("content-type") != "application/x-www-form-urlencoded"
        ):
            return HTTPStatus.BAD_REQUEST, b""
        body = parse_qs(
            (await reader.readexactly(length)).decode("ascii"), max_num_fields=1
        )
        token = body.get("token", [""])[0]
        if not token.isascii() or not secrets.compare_digest(token, self.token):
            return HTTPStatus.FORBIDDEN, b""
        game.request_wake()
        return HTTPStatus.SEE_OTHER, b""

    async def serve(self, reader, writer):
        try:
            async with asyncio.timeout(3):
                status, body = await self.route(reader)
        except (
            ValueError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
        ):
            status, body = HTTPStatus.BAD_REQUEST, b""
        extra = {
            HTTPStatus.SEE_OTHER: "Location: /\r\n",
            HTTPStatus.METHOD_NOT_ALLOWED: "Allow: POST\r\n",
        }.get(status, "")
        headers = (
            f"HTTP/1.1 {status.value} {status.phrase}\r\n{extra}"
            "Content-Type: text/html; charset=utf-8\r\n"
            "Cache-Control: no-store\r\n"
            "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'\r\n"
            f"Connection: close\r\nContent-Length: {len(body)}\r\n\r\n"
        )
        try:
            writer.write(headers.encode() + body)
            await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()
