import asyncio
import sys
import unittest
from contextlib import suppress
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1] / "hosts/nixos/inari/services/game-servers"
    ),
)

from daemon import Game
from players import Players, valheim_players, valheim_session, windrose_players
from proxy import Proxy
from web import Web


class Clock:
    time = 100.0

    def __call__(self):
        return self.time


class Control:
    def __init__(self):
        self.calls = []

    async def change(self, verb, name, invocation=""):
        self.calls.append((verb, name, invocation))


class Echo(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        self.transport.sendto(b"response: " + data, address)


class Client(asyncio.DatagramProtocol):
    def __init__(self):
        self.received = asyncio.Queue()

    def datagram_received(self, data, _address):
        self.received.put_nowait(data)


class TestGames(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = Clock()
        self.control = Control()

    async def test_only_sustained_game_packets_wake_once(self):
        game = Game("vrising", self.control, self.clock)
        game.update_status("inactive", "")
        proxy = Proxy(19876, True, game, self.clock)
        query = Proxy(19877, False, game, self.clock)
        client = ("127.0.0.1", 55555)
        proxy.datagram_received(b"x", client)
        for _ in range(3):
            proxy.datagram_received(b"\xff\xff\xff\xffT", client)
            query.datagram_received(b"x", client)
        await asyncio.sleep(0)
        self.assertEqual(self.control.calls, [])

        self.clock.time += 6
        for _ in range(2):
            proxy.datagram_received(b"x", client)
        await asyncio.sleep(0)
        self.assertEqual(self.control.calls, [])
        proxy.datagram_received(b"x", client)
        for _ in range(8):
            proxy.datagram_received(b"x", client)
        await game.wake_task
        self.assertEqual(self.control.calls, [("start", "vrising", "")])

    async def test_udp_proxy_round_trip(self):
        loop = asyncio.get_running_loop()
        upstream, _ = await loop.create_datagram_endpoint(
            Echo, local_addr=("127.0.0.1", 0)
        )
        backend = upstream.get_extra_info("sockname")[1]
        game = Game("vrising", self.control, self.clock)
        game.update_status("active", "current")
        proxy = Proxy(backend, True, game, self.clock)
        listener, _ = await loop.create_datagram_endpoint(
            lambda: proxy, local_addr=("127.0.0.1", 0)
        )
        client, protocol = await loop.create_datagram_endpoint(
            Client, remote_addr=listener.get_extra_info("sockname")
        )
        try:
            for packet in (b"first", b"second", b"third", b"fourth"):
                client.sendto(packet)
                self.assertEqual(
                    await asyncio.wait_for(protocol.received.get(), 0.5),
                    b"response: " + packet,
                )
                if packet == b"first":
                    self.assertIsNone(proxy.activity)
            self.assertEqual(proxy.activity, self.clock())
            self.assertEqual(self.control.calls, [])
        finally:
            client.close()
            proxy.close()
            upstream.close()

    async def test_idle_hour_from_readiness_and_fresh_sample(self):
        game = Game("windrose", self.control, self.clock)
        game.update_status("active", "current")
        await game.observe(Players(False))
        self.clock.time += 300
        await game.observe(Players(True, 0, self.clock()))
        self.clock.time += 3599
        await game.observe(Players(True, 0, self.clock()))
        self.assertEqual(self.control.calls, [])
        self.clock.time += 1
        await game.observe(Players(True, 0, self.clock() - 1))
        self.assertEqual(self.control.calls, [])
        await game.observe(Players(True, 0, self.clock()))
        self.assertEqual(self.control.calls, [("stop", "windrose", "current")])

    async def test_unknown_or_occupied_resets_idle_even_after_recovery(self):
        game = Game("valheim", self.control, self.clock)
        game.update_status("active", "manual-start")
        await game.observe(Players(True, 0, self.clock()))
        for count in (1, None):
            self.clock.time += 5000
            await game.observe(Players(True, count))
            self.clock.time += 5000
            await game.observe(Players(True, 0, self.clock()))
        self.assertEqual(self.control.calls, [])

    async def test_activity_extends_vrising_idle(self):
        game = Game("vrising", self.control, self.clock)
        game.update_status("active", "current")
        await game.observe(Players(True))
        self.clock.time += 3599
        await game.observe(Players(True), traffic=self.clock())
        self.clock.time += 3599
        await game.observe(Players(True))
        self.assertEqual(self.control.calls, [])
        self.clock.time += 1
        await game.observe(Players(True))
        self.assertEqual(self.control.calls, [("stop", "vrising", "current")])

    async def test_web_get_and_cross_site_post_do_not_wake(self):
        game = Game("valheim", self.control, self.clock)
        game.update_status("inactive", "")
        web = Web({"valheim": game}, "https://play.example.org")
        server = await asyncio.start_server(web.serve, "127.0.0.1", 0, limit=8192)

        async def request(method, path, *, origin=None, token=None):
            port = server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            body = f"token={token}" if token else ""
            message = f"{method} {path} HTTP/1.1\r\nHost: play.example.org\r\nRemote-Name: Jürgen\r\n"
            if origin:
                message += f"Origin: {origin}\r\nContent-Type: application/x-www-form-urlencoded\r\n"
            message += f"Content-Length: {len(body)}\r\n\r\n{body}"
            writer.write(message.encode())
            await writer.drain()
            try:
                return await asyncio.wait_for(reader.read(), 0.5)
            finally:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()

        async with server:
            self.assertIn(b"Valheim starten", await request("GET", "/"))
            self.assertIn(b"Valheim starten", await request("GET", "/?session=1"))
            self.assertIn(b"405", await request("GET", "/start/valheim"))
            self.assertIn(
                b"403",
                await request(
                    "POST",
                    "/start/valheim",
                    origin="https://elsewhere.org",
                    token=web.token,
                ),
            )
            self.assertIn(
                b"403",
                await request(
                    "POST", "/start/valheim", origin=web.origin, token="wrong"
                ),
            )
            self.assertEqual(self.control.calls, [])
            self.assertIn(
                b"303",
                await request(
                    "POST", "/start/valheim", origin=web.origin, token=web.token
                ),
            )
            self.assertEqual(self.control.calls, [("start", "valheim", "")])


class TestPlayerSources(unittest.TestCase):
    def test_valheim_journal(self):
        session = {
            "MESSAGE": "Dec 31 05:10:41 supervisord: valheim-server 12/31/2026 05:10:41: "
            'Session "[world]" with join code 123456 and IP 192.0.2.1:2456 is active with 0 player(s)'
        }
        count = {
            "MESSAGE": "Dec 31 10:30:40 supervisord: valheim-server 12/31/2026 10:30:40:  "
            "Connections 0 ZDOS:225256  sent:0 recv:0",
            "__MONOTONIC_TIMESTAMP": "1438595653934",
        }
        code = valheim_session([session])
        self.assertEqual(code, "123456")
        self.assertEqual(valheim_players([count], code, 1438596).count, 0)
        self.assertIsNone(valheim_players([count], code, 1439300).count)
        self.assertIsNone(valheim_players([], code, 1438596).count)
        self.assertIsNone(
            valheim_session([{"MESSAGE": "Game server disconnected"}, session])
        )

    def test_windrose_status_file(self):
        # Actual WindrosePlus heartbeat with identifying details omitted.
        status = {
            "server": {"game": "Windrose", "player_count": 0},
            "timestamp": 1798709963,
            "players": [],
        }
        now = status["timestamp"] + 20
        self.assertEqual(windrose_players(status, now, now - 60).count, 0)
        self.assertIsNone(windrose_players(status, now + 30, now - 60).count)
        self.assertIsNone(
            windrose_players({**status, "degraded": True}, now, now - 60).count
        )
        self.assertIsNone(windrose_players(status, now, now - 10).count)


if __name__ == "__main__":
    unittest.main()
