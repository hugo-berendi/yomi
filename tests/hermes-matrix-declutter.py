"""Exercise the pinned gateway's Matrix presentation and transcript delivery."""

import asyncio
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock

from gateway.config import Platform
from gateway.platforms.base import BasePlatformAdapter
from gateway.run_inbound import GatewayInboundMixin
from gateway.run_turn_progress import GatewayTurnProgressMixin
from gateway.stream_events import ToolCallChunk
from plugins.platforms.matrix.adapter import MatrixAdapter


class Adapter(BasePlatformAdapter):
    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def get_chat_info(self, *args):
        pass

    async def send(self, *args, **kwargs):
        pass


def check(platform):
    adapter = object.__new__(MatrixAdapter if platform == Platform.MATRIX else Adapter)
    adapter.platform = platform
    adapter.send = AsyncMock(return_value=SimpleNamespace(success=True))
    source = SimpleNamespace(platform=platform, chat_id="room", chat_type="dm")
    count = asyncio.run(
        GatewayInboundMixin._echo_stt_transcripts(
            None, adapter, source, ["private words"]
        )
    )
    rendered = adapter.format_tool_event(
        ToolCallChunk("terminal", "ls", {"command": "ls"})
    )
    ctx = SimpleNamespace(
        source=source,
        progress_mode="all",
        last_was_terminal_block=[False],
        progress_queue=queue.Queue(),
    )
    runner = SimpleNamespace(_delivery_adapter_for=lambda _: adapter)
    progress = object.__new__(GatewayTurnProgressMixin)
    progress._ctx = ctx
    progress._runner = runner
    line = progress._progress_build_message("terminal", "ls", {"command": "ls"})
    if platform == Platform.MATRIX:
        assert count == 0 and adapter.send.await_count == 0
        assert rendered.startswith("·") and line.startswith("·")
    else:
        assert count == 1 and adapter.send.await_count == 1
        assert not rendered.startswith("·") and not line.startswith("·")


check(Platform.MATRIX)
check(Platform.TELEGRAM)
print("Matrix and Telegram gateway checks passed")
