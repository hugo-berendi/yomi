import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import server


def test_clip_truncates():
    assert server.clip("a" * 30_000, 20_000).endswith("[truncated]")
    assert server.clip("  short \n", 20_000) == "short"


def test_snippet_collapses_whitespace():
    assert server.snippet("a \n\n b\t c") == "a b c"


def test_tools_are_read_only():
    names = {t.name for t in __import__("asyncio").run(server.mcp.list_tools())}
    assert names == {"list_folders", "list_recent", "read_message", "search"}
