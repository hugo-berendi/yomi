"""A bounded UDP forwarder for V Rising's game and query ports."""

import asyncio
from collections import OrderedDict, deque

PACKET_WINDOW = 5
FLOW_TIMEOUT = 120
MAX_CANDIDATES = 512
MAX_FLOWS = 256


class Upstream(asyncio.DatagramProtocol):
    def __init__(self, proxy, client):
        self.proxy = proxy
        self.client = client
        self.last_reply = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, _address):
        self.last_reply = self.proxy.clock()
        flow = self.proxy.flows.get(self.client)
        if flow is not None and flow[2] and self.last_reply - flow[1] < PACKET_WINDOW:
            self.proxy.activity = self.last_reply
        self.proxy.listener.sendto(data, self.client)


class Proxy(asyncio.DatagramProtocol):
    def __init__(self, backend, game_port, game, clock):
        self.backend = backend
        self.game_port = game_port
        self.game = game
        self.clock = clock
        self.candidates = OrderedDict()
        self.flows = {}
        self.opening = {}
        self.activity = None

    def connection_made(self, transport):
        self.listener = transport

    def datagram_received(self, data, client):
        # Steam A2S polls and one-off datagrams can never wake the game.
        eligible = self.game_port and bool(data) and not data.startswith(b"\xff" * 4)
        now = self.clock()
        if self.game.phase in ("inactive", "failed"):
            if eligible and self.sustained(client, now):
                self.candidates.clear()
                self.game.request_wake()
            return
        if self.game.phase != "active":
            return

        flow = self.flows.get(client)
        if flow is not None:
            upstream, _, qualified = flow
            if eligible:
                qualified = qualified or self.sustained(client, now)
                if (
                    qualified
                    and upstream.last_reply is not None
                    and now - upstream.last_reply < PACKET_WINDOW
                ):
                    self.activity = now
            self.flows[client] = upstream, now, qualified
            upstream.transport.sendto(data)
        elif client in self.opening:
            pending = self.opening[client]
            if len(pending) < 8:
                pending.append(data)
        elif len(self.flows) + len(self.opening) < MAX_FLOWS:
            self.opening[client] = [data]
            asyncio.create_task(self.open_flow(client, now))

    def sustained(self, client, now):
        packets = self.candidates.pop(client, deque(maxlen=3))
        packets.append(now)
        self.candidates[client] = packets
        if len(self.candidates) > MAX_CANDIDATES:
            self.candidates.popitem(last=False)
        return len(packets) == 3 and now - packets[0] <= PACKET_WINDOW

    async def open_flow(self, client, now):
        try:
            (
                transport,
                upstream,
            ) = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: Upstream(self, client), remote_addr=("127.0.0.1", self.backend)
            )
            if self.game.phase == "active":
                self.flows[client] = upstream, now, False
                for packet in self.opening[client]:
                    transport.sendto(packet)
            else:
                transport.close()
        except OSError:
            pass
        finally:
            del self.opening[client]

    def expire(self, now):
        for client, (upstream, last_packet, _) in list(self.flows.items()):
            if self.game.phase != "active" or now - last_packet >= FLOW_TIMEOUT:
                upstream.transport.close()
                del self.flows[client]

    def close(self):
        for upstream, *_ in self.flows.values():
            upstream.transport.close()
        self.listener.close()
