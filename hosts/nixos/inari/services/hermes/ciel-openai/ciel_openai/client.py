"""The one HTTP client for OpenAI and Miniflux, and the gate in front of it.

Live use needs, all at once: `live` set in the Nix configuration, the official
endpoint, a billing hard limit Hugo verified (no higher than the current
allocation), fresh prices and a readable key. Without `live` only a loopback
endpoint is accepted, which is what the tests' mock servers listen on. Every
request is sent once: no retries, no redirects, no proxies.
"""

import datetime as dt
import ipaddress
import json
import os
import secrets
import urllib.error
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .budget import BudgetError, Ledger, check_allocations, check_prices

OFFICIAL = "https://api.openai.com/v1"
TIMEOUT = 120
RESPONSE_LIMIT = 30 * 1024 * 1024
# Rejected before any work was done, so nothing was billed. Everything else
# that is not a 2xx (5xx, 408, timeouts, cut connections) is ambiguous.
REJECTED = {400, 401, 403, 404, 413, 415, 422, 429}


class Disabled(Exception):
    """Live use is not allowed by the configuration."""


class Rejected(Exception):
    """The server refused the request before doing billable work."""


class Ambiguous(Exception):
    """The request may have been billed; its reservation stays spent."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


_opener = build_opener(ProxyHandler({}), _NoRedirect())


def is_loopback(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        return False
    try:
        return ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


class Settings:
    def __init__(self, raw: dict, today: dt.date | None = None, clock=None):
        self.raw = raw
        self.today = today or dt.datetime.now(dt.UTC).date()
        self.live = raw.get("live") is True
        self.base_url = raw.get("base_url", "")
        self.phase = raw.get("phase")
        self.budgets = raw.get("budgets_microusd", {})
        self.models = raw.get("models", {})
        self.state_dir = Path(raw["state_dir"])
        self.inbox = Path(raw["inbox"])
        self.miniflux = raw.get("miniflux", {})
        self.key_file = raw.get("key_file")
        self.prices = raw.get("prices_microusd", {})
        self.clock = clock

    @classmethod
    def load(cls, path=None, **kw):
        path = path or os.environ.get("CIEL_OPENAI_CONFIG")
        if not path:
            raise Disabled("CIEL_OPENAI_CONFIG is not set")
        return cls(json.loads(Path(path).read_text()), **kw)

    def ledger(self) -> Ledger:
        return Ledger(
            self.state_dir / "ledger.sqlite",
            self.budgets,
            self.phase,
            self.raw.get("max_call_microusd"),
            today=self.clock,
        )

    def gate(self) -> dict:
        """Raise unless a paid request may go out now; return the prices."""
        prices = check_prices(
            self.prices, self.raw.get("prices_verified_on"), self.today
        )
        allocation = check_allocations(self.budgets, self.phase)
        if not self.live:
            if not is_loopback(self.base_url):
                raise Disabled(
                    "live OpenAI use is disabled (services.ciel-openai.live is off)"
                )
            return prices
        if self.base_url != OFFICIAL:
            raise Disabled(f"live use only talks to {OFFICIAL}")
        limit = self.raw.get("billing_hard_limit")
        if not isinstance(limit, dict):
            raise Disabled("no verified OpenAI billing hard limit is recorded")
        cents, scope, verified = (
            limit.get("usd_cents"),
            limit.get("scope"),
            limit.get("verified_on"),
        )
        if type(cents) is not int or not 0 < cents * 10_000 <= allocation["total"]:
            raise Disabled(
                "the recorded hard limit is missing or above this phase's allocation"
            )
        if scope not in ("project", "api_key"):
            raise Disabled("the hard limit must be enforced on the project or the key")
        try:
            if dt.date.fromisoformat(verified) > self.today:
                raise ValueError
        except (TypeError, ValueError):
            raise Disabled(
                "the hard limit's verification date is missing or malformed"
            ) from None
        if not self.key_file or not Path(self.key_file).is_file():
            raise Disabled("the OpenAI key file is not installed")
        return prices

    def key(self) -> str:
        if not self.live:
            return "offline-mock"
        value = Path(self.key_file).read_text().strip()
        if not value:
            raise Disabled("the OpenAI key file is empty")
        return value


def send(
    url: str, headers: dict, body: bytes | None, timeout=None
) -> tuple[bytes, dict]:
    request = Request(
        url, data=body, headers=headers, method="POST" if body is not None else "GET"
    )
    try:
        with _opener.open(request, timeout=timeout or TIMEOUT) as response:
            if not 200 <= response.status < 300:
                raise Ambiguous(f"HTTP {response.status}")
            data = response.read(RESPONSE_LIMIT + 1)
            if len(data) > RESPONSE_LIMIT:
                raise Ambiguous("response too large")
            return data, dict(response.headers)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2000).decode("utf-8", "replace")
        exc.close()
        if exc.code in REJECTED:
            raise Rejected(f"HTTP {exc.code}: {detail}") from None
        raise Ambiguous(f"HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ConnectionRefusedError):
            raise Rejected("connection refused") from None
        raise Ambiguous(str(exc.reason)) from None
    except (TimeoutError, OSError) as exc:
        raise Ambiguous(str(exc)) from None


class OpenAI:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _post(self, path: str, body: bytes, content_type: str) -> bytes:
        headers = {
            "Authorization": f"Bearer {self.settings.key()}",
            "Content-Type": content_type,
        }
        return send(self.settings.base_url + path, headers, body)[0]

    def json(self, path: str, payload: dict) -> dict:
        data = self._post(path, json.dumps(payload).encode(), "application/json")
        try:
            return json.loads(data)
        except ValueError:
            raise Ambiguous("response was not JSON") from None

    def raw(self, path: str, payload: dict) -> bytes:
        return self._post(path, json.dumps(payload).encode(), "application/json")

    def multipart(
        self, path: str, fields: dict, filename: str, content: bytes, mime: str
    ) -> dict:
        boundary = secrets.token_hex(16)
        parts = []
        for name, value in fields.items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            )
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {mime}\r\n\r\n".encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        data = self._post(
            path, b"".join(parts), f"multipart/form-data; boundary={boundary}"
        )
        try:
            return json.loads(data)
        except ValueError:
            raise Ambiguous("response was not JSON") from None


def charged(ledger: Ledger, category: str, bound: int, detail: str, call, measure):
    """Reserve `bound`, make the one call, settle by what the response proves."""
    rid = ledger.reserve(category, bound, detail)
    try:
        result = call()
    except Rejected:
        ledger.release(rid)
        raise
    except BaseException:
        ledger.settle(rid, bound)
        raise
    try:
        cost = measure(result)
    except Exception:
        cost = None
    ledger.settle(rid, bound if cost is None else cost)
    return result


__all__ = [
    "Ambiguous",
    "BudgetError",
    "Disabled",
    "OpenAI",
    "Rejected",
    "Settings",
    "charged",
    "send",
]
