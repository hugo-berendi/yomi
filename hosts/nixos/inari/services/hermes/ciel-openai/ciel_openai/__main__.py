"""ciel-openai: `mcp` serves Ciel's tools over stdio; the rest is a CLI.

Every failure comes back as {"refused": reason}: the budget, the live gate
and the approval checks all fail closed, and Ciel should report the reason
rather than try another way.
"""

import argparse
import json
import sqlite3
import sys

from . import features
from .budget import BudgetError
from .client import Ambiguous, Disabled, Rejected, Settings


def guarded(fn):
    def run(*args, **kwargs):
        try:
            return fn(Settings.load(), *args, **kwargs)
        except (BudgetError, Disabled, Rejected, features.Refused) as exc:
            return {"refused": f"{type(exc).__name__}: {exc}"}
        except sqlite3.DatabaseError as exc:
            return {
                "refused": f"ledger unreadable ({exc}); spending stays off until it is repaired"
            }
        except Ambiguous as exc:
            return {
                "refused": f"Ambiguous: {exc}. The reservation stays spent and the call is not retried."
            }

    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


def status(settings):
    """Budget phase, period, allocations, spend and whether live use is allowed."""
    result = settings.ledger().status()
    try:
        settings.gate()
        result["live_allowed"] = True
    except (BudgetError, Disabled) as exc:
        result["live_allowed"] = False
        result["live_blocked_by"] = str(exc)
    result["live"] = settings.live
    return result


def serve():
    from mcp.server.mcpserver import MCPServer  # noqa: PLC0415

    mcp = MCPServer("openai")

    @mcp.tool()
    def budget_status() -> dict:
        """OpenAI budget: allocations, spend and whether live use is allowed."""
        return guarded(status)()

    @mcp.tool()
    def news_digest(limit: int = 25, index: bool = False) -> dict:
        """Rank, deduplicate and summarize unread entries from allowlisted public feeds in Miniflux."""
        return guarded(features.news_digest)(limit, index)

    @mcp.tool()
    def speak(text: str) -> dict:
        """Turn text into speech (mp3). Needs Hugo's one-off approval for this exact text."""
        return guarded(features.speak)(text)

    @mcp.tool()
    def transcribe(path: str, sha256: str) -> dict:
        """Transcribe one WAV file in the inbox. Needs Hugo's approval for this file and hash."""
        return guarded(features.transcribe)(path, sha256)

    @mcp.tool()
    def pdf_extract(path: str, sha256: str, summarize: bool = False) -> dict:
        """Extract text from one PDF in the inbox (local); summarize=true spends. Needs approval."""
        return guarded(features.pdf_extract)(path, sha256, summarize)

    @mcp.tool()
    def index_document(path: str, sha256: str) -> dict:
        """Embed one inbox document (PDF or UTF-8 text) for semantic search. Needs approval."""
        return guarded(features.index_document)(path, sha256)

    @mcp.tool()
    def semantic_search(query: str, k: int = 5) -> dict:
        """Search indexed news and approved documents by meaning."""
        return guarded(features.semantic_search)(query, k)

    @mcp.tool()
    def experiment_run(threshold: float = 0.85) -> dict:
        """Embedding-dedupe experiment on built-in synthetic headlines only."""
        return guarded(features.experiment_run)(threshold)

    mcp.run()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ciel-openai")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("mcp")
    sub.add_parser("status")
    news = sub.add_parser("news-digest")
    news.add_argument("--limit", type=int, default=25)
    sub.add_parser("experiment")
    args = parser.parse_args(argv)
    if args.command == "mcp":
        return serve()
    result = {
        "status": guarded(status),
        "news-digest": lambda: guarded(features.news_digest)(args.limit),
        "experiment": guarded(features.experiment_run),
    }[args.command]()
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 1 if "refused" in result else 0


if __name__ == "__main__":
    sys.exit(main())
