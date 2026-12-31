"""Start games on request and stop them after an hour of observed idle time."""

import asyncio
import json
import logging
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

from players import (
    VALHEIM_COUNT,
    VALHEIM_OFFLINE,
    VALHEIM_PEER,
    VALHEIM_READY,
    Players,
    read_windrose,
    valheim_players,
    valheim_session,
    vrising_ready,
)
from proxy import Proxy
from web import Web

IDLE_SECONDS = 3600
POLL_SECONDS = 5
NAMES = {"valheim": "Valheim", "vrising": "V Rising", "windrose": "Windrose"}


async def command(*args, journal=False):
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        async with asyncio.timeout(4):
            output, errors = await process.communicate()
    except TimeoutError:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode and not (
        journal and process.returncode == 1 and not errors and not output
    ):
        raise OSError("command failed")
    return output.decode()


class Systemd:
    def __init__(self, settings):
        self.settings = settings

    async def status(self, name):
        status = await command(
            self.settings["systemctl"],
            "show",
            "--property=ActiveState,InvocationID,ActiveEnterTimestampMonotonic",
            self.settings["games"][name],
        )
        fields = dict(line.split("=", 1) for line in status.splitlines())
        return (
            fields["ActiveState"],
            fields["InvocationID"],
            int(fields["ActiveEnterTimestampMonotonic"]) / 1_000_000,
        )

    async def change(self, verb, name, invocation=""):
        async with asyncio.timeout(8):
            reader, writer = await asyncio.open_unix_connection(
                self.settings["control_socket"]
            )
            try:
                writer.write(f"{verb} {name} {invocation}\n".encode())
                await writer.drain()
                if await reader.readline() != b"ok\n":
                    raise OSError("unit request rejected")
            finally:
                writer.close()
                await writer.wait_closed()

    async def journal(self, invocation, pattern, *options):
        output = await command(
            self.settings["journalctl"],
            "--quiet",
            "--no-pager",
            "--boot",
            "--reverse",
            "--output=json",
            "--output-fields=MESSAGE",
            f"--grep={pattern}",
            *options,
            f"_SYSTEMD_INVOCATION_ID={invocation}",
            journal=True,
        )
        return [json.loads(line) for line in output.splitlines()]


class Game:
    def __init__(self, name, control, clock=time.monotonic):
        self.name = name
        self.control = control
        self.clock = clock
        self.phase = "unknown"
        self.invocation = None
        self.players = Players(False)
        self.idle_since = None
        self.ready_seen = False
        self.wake_task = None
        self.wake_at = None
        self.notify = False
        self.last_sample = None

    def request_wake(self):
        if (
            self.phase not in ("inactive", "failed")
            or self.wake_task
            or self.wake_at is not None
        ):
            return False
        self.wake_at = self.clock()
        self.wake_task = asyncio.create_task(self.wake())
        return True

    async def wake(self):
        try:
            await self.control.change("start", self.name)
            self.notify = True
        except (OSError, TimeoutError):
            logging.warning("Start request failed for %s", self.name)
            self.wake_at = None
        finally:
            self.wake_task = None

    def update_status(self, phase, invocation):
        if invocation != self.invocation or phase != "active":
            self.players = Players(False)
            self.idle_since = None
            self.last_sample = None
            if invocation != self.invocation:
                self.ready_seen = False
        self.phase = phase
        self.invocation = invocation
        if phase in ("active", "activating") or (
            self.wake_at is not None
            and not self.wake_task
            and self.clock() - self.wake_at >= 15
        ):
            self.wake_at = None
            if phase in ("inactive", "failed"):
                self.notify = False

    async def observe(self, players, *, traffic=None):
        self.players = players
        now = self.clock()
        fresh = players.sampled_at != self.last_sample
        self.last_sample = players.sampled_at
        if not players.ready:
            self.idle_since = None
        elif self.name == "vrising":
            if self.idle_since is None:
                self.idle_since = now
            if traffic is not None:
                self.idle_since = max(self.idle_since, traffic)
            await self.stop_if_idle(now)
        elif players.count == 0:
            if self.idle_since is None:
                self.idle_since = now
            # Renew the observation immediately before stopping, especially
            # for Valheim, where a sample can otherwise be ten minutes old.
            if fresh and 0 <= now - players.sampled_at <= 8:
                await self.stop_if_idle(now)
        else:
            self.idle_since = None

    async def stop_if_idle(self, now):
        if now - self.idle_since >= IDLE_SECONDS:
            await self.control.change("stop", self.name, self.invocation)
            self.phase = "deactivating"
            self.idle_since = None


class Monitor:
    def __init__(self, settings):
        self.settings = settings
        self.control = Systemd(settings)
        self.games = {name: Game(name, self.control) for name in NAMES}
        self.valheim_code = None
        self.valheim_invocation = None
        self.vrising = Proxy(
            settings["vrising_backend"], True, self.games["vrising"], time.monotonic
        )
        self.vrising_query = Proxy(
            settings["vrising_query_backend"],
            False,
            self.games["vrising"],
            time.monotonic,
        )

    async def players(self, game, started):
        now = time.monotonic()
        wall = time.time()
        started_at = wall - (now - started)
        if game.name == "windrose":
            observation = read_windrose(
                self.settings["windrose_status"], wall, started_at
            )
            if observation.sampled_at is None:
                return observation
            # Convert the mod's wall time to the same clock as the idle timer.
            sample = now - (wall - observation.sampled_at)
            # Round out insignificant differences in the wall-to-monotonic offset.
            return Players(observation.ready, observation.count, round(sample))
        if game.name == "vrising":
            return Players(
                game.ready_seen
                or vrising_ready(self.settings["vrising_log"], started_at)
            )

        session_pattern = f"{VALHEIM_READY}|{VALHEIM_OFFLINE}"
        new_invocation = self.valheim_invocation != game.invocation
        if new_invocation:
            self.valheim_code = None
        # Older join codes remain valid until the game reports leaving the
        # relay session or announces a replacement.
        session = await self.control.journal(
            game.invocation,
            session_pattern,
            "-n",
            "1",
            *(() if new_invocation else ("--since=-12min",)),
        )
        if session:
            self.valheim_code = valheim_session(session)
        self.valheim_invocation = game.invocation
        entries = await self.control.journal(
            game.invocation,
            f"{VALHEIM_COUNT}|{VALHEIM_PEER}",
            "--since=-12min",
            "-n",
            "1",
        )
        return valheim_players(entries, self.valheim_code, time.monotonic())

    async def poll(self, game):
        try:
            phase, invocation, started = await self.control.status(game.name)
            game.update_status(phase, invocation)
            if phase != "active" or not re.fullmatch(r"[a-f0-9]{32}", invocation):
                return
            players = await self.players(game, started)
            if players.ready and not game.ready_seen:
                game.ready_seen = True
            if players.ready and game.notify:
                game.notify = False
                asyncio.create_task(
                    asyncio.to_thread(
                        notify_ready, game.name, players.join_code, self.settings["url"]
                    )
                )
            await game.observe(players, traffic=self.vrising.activity)
        except (OSError, TimeoutError, ValueError, TypeError, KeyError):
            game.players = Players(False)
            game.idle_since = None

    async def run(self):
        loop = asyncio.get_running_loop()
        for proxy, port in (
            (self.vrising, self.settings["vrising_game_port"]),
            (self.vrising_query, self.settings["vrising_query_port"]),
        ):
            await loop.create_datagram_endpoint(
                lambda proxy=proxy: proxy, local_addr=("127.0.0.1", port)
            )
        web = Web(self.games, self.settings["url"])
        server = await asyncio.start_server(
            web.serve, "127.0.0.1", self.settings["port"], limit=8192
        )
        try:
            async with server:
                while True:
                    await asyncio.gather(
                        *(self.poll(game) for game in self.games.values())
                    )
                    self.vrising.expire(time.monotonic())
                    self.vrising_query.expire(time.monotonic())
                    await asyncio.sleep(POLL_SECONDS)
        finally:
            self.vrising.close()
            self.vrising_query.close()


def notify_ready(name, join_code, url):
    endpoint = os.environ.get("NTFY_URL")
    topic = os.environ.get("NTFY_TOPIC")
    if not endpoint or not topic:
        return
    message = f"{NAMES[name]} ist bereit."
    if join_code:
        message += f" Beitrittscode: {join_code}"
    headers = {"Title": NAMES[name], "Priority": "3", "Click": url}
    token = os.environ.get("NTFY_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{endpoint}/{topic}", message.encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=5):
            pass
    except OSError:
        logging.warning("Ready notification failed for %s", name)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(Monitor(json.loads(Path(sys.argv[1]).read_text())).run())
