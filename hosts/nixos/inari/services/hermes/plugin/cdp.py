"""A minimal Chrome DevTools Protocol client over websocket-client (in Hermes' venv)."""

import contextlib
import json
import threading
from pathlib import Path

import websocket


def browser_ws(profile: Path, host: str = "127.0.0.1") -> str:
    """The DevTools endpoint Chromium wrote into its user-data-dir at start."""
    port_file = profile / "DevToolsActivePort"
    if not port_file.exists():
        raise RuntimeError(
            "The Bot Screen browser is not running. Open it from the screen's dock "
            "or let Ciel open a page first."
        )
    port, path = port_file.read_text().split()[:2]
    return f"ws://{host}:{port}{path}"


class CDP:
    def __init__(self, url: str, timeout: float = 15):
        self.ws = websocket.create_connection(
            url, timeout=timeout, suppress_origin=True
        )
        self.ws.settimeout(None)
        self.timeout = timeout
        self.next_id = 0
        self.lock = threading.Lock()
        self.waiting: dict[int, tuple[threading.Event, list]] = {}
        self.handlers: list = []
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True, name="ciel-cdp").start()

    def _read(self):
        try:
            while True:
                msg = json.loads(self.ws.recv())
                if "id" in msg:
                    event, box = self.waiting.pop(msg["id"], (None, None))
                    if event:
                        box.append(msg)
                        event.set()
                else:
                    for handler in list(self.handlers):
                        handler(
                            msg.get("method"),
                            msg.get("params", {}),
                            msg.get("sessionId"),
                        )
        except Exception:
            self.closed.set()
            for event, _ in list(self.waiting.values()):
                event.set()

    def send(
        self, method: str, params: dict | None = None, session: str | None = None
    ) -> dict:
        with self.lock:
            self.next_id += 1
            mid = self.next_id
        event, box = threading.Event(), []
        self.waiting[mid] = (event, box)
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        if not event.wait(self.timeout) or not box:
            raise TimeoutError(f"CDP {method} got no answer")
        if "error" in box[0]:
            raise RuntimeError(f"CDP {method}: {box[0]['error'].get('message')}")
        return box[0].get("result", {})

    def pages(self) -> list[dict]:
        return [
            t
            for t in self.send("Target.getTargets")["targetInfos"]
            if t["type"] == "page"
        ]

    def attach(self, target_id: str) -> str:
        return self.send(
            "Target.attachToTarget", {"targetId": target_id, "flatten": True}
        )["sessionId"]

    def close(self):
        self.closed.set()
        with contextlib.suppress(Exception):
            self.ws.close()
