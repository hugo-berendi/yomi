"""Read game readiness and player evidence without touching game state."""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

VALHEIM_READY = r"with join code ([0-9]+) and IP .* is active with [0-9]+ player\(s\)"
# PlayFab also logs transient network errors without disconnecting the server.
VALHEIM_OFFLINE = r"Game server disconnected|Valheim server is not running"
VALHEIM_COUNT = r"Connections ([0-9]+) ZDOS:"
VALHEIM_PEER = r"Got connection|Got handshake|Got character ZDOID|OnNewConnection|New connection|Peer .*got"


@dataclass(frozen=True)
class Players:
    ready: bool
    count: int | None = None
    sampled_at: float | None = None
    join_code: str | None = None


def valheim_session(entries):
    for entry in entries:  # journalctl --reverse
        message = entry["MESSAGE"]
        if re.search(VALHEIM_OFFLINE, message, re.IGNORECASE):
            return None
        match = re.search(VALHEIM_READY, message)
        if match:
            return match[1]
    return None


def valheim_players(entries, join_code, now):
    if join_code is None:
        return Players(False)
    for entry in entries:
        message = entry["MESSAGE"]
        if re.search(VALHEIM_PEER, message, re.IGNORECASE):
            return Players(True, join_code=join_code)
        match = re.search(VALHEIM_COUNT, message)
        if match:
            timestamp = int(entry["__MONOTONIC_TIMESTAMP"]) / 1_000_000
            if 0 <= now - timestamp <= 660:
                return Players(True, int(match[1]), timestamp, join_code)
    return Players(True, join_code=join_code)


def windrose_players(status, now, started_at):
    if not isinstance(status, dict):
        return Players(False)
    timestamp = status.get("timestamp")
    players = status.get("players")
    server = status.get("server")
    if (
        type(timestamp) is not int
        or timestamp <= started_at
        or not 0 <= now - timestamp <= 45
        or status.get("degraded")
        or status.get("mode") == "degraded"
        or not isinstance(players, list)
        or not isinstance(server, dict)
        or type(server.get("player_count")) is not int
        or server["player_count"] != len(players)
    ):
        return Players(False)
    return Players(True, len(players), timestamp)


def read_windrose(path, now, started_at):
    # The mod rewrites this file every 5 s with players, every 30 s when idle.
    # A partial write or the mod's degraded fallback is never an empty server.
    with Path(path).open("rb") as stream:
        return windrose_players(json.loads(stream.read(128 * 1024)), now, started_at)


def vrising_ready(path, started_at):
    with Path(path).open("rb") as stream:
        if os.fstat(stream.fileno()).st_mtime < started_at:
            return False
        return b"[Server] Startup Completed" in stream.read(1024 * 1024)
