"""The ciel plugin loaded by the real Hermes plugin manager, in a scratch HERMES_HOME.

Run with Hermes' venv: CIEL_PLUGIN=<built plugin dir> python3 test_plugin.py
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HOME = Path(tempfile.mkdtemp(prefix="ciel-plugin-"))
os.environ.update(HOME=str(HOME), HERMES_HOME=str(HOME / ".hermes"))
HERMES = HOME / ".hermes"
(HERMES / "plugins").mkdir(parents=True)
(HERMES / "plugins" / "nix-managed-ciel").symlink_to(os.environ["CIEL_PLUGIN"])
(HERMES / "config.yaml").write_text("plugins:\n  enabled: [ciel]\n")
CFG = json.loads((Path(os.environ["CIEL_PLUGIN"]) / "config.json").read_text())
HUGO = SimpleNamespace(user_id=CFG["trusted_requesters"][0])
STRANGER = SimpleNamespace(user_id="@mallory:example.org")

from hermes_cli import plugins  # noqa: E402
from hermes_cli.plugin_command_dispatch import invoke_plugin_command  # noqa: E402

plugins.discover_plugins()
COMMANDS = plugins.get_plugin_commands()


def command(name: str, args: str = "", source=HUGO) -> str:
    return str(
        invoke_plugin_command(
            COMMANDS[name]["handler"],
            args,
            source=source,
            session_id="s1",
            session_key="k",
            platform="matrix",
        )
    )


def pre(tool: str, args: dict) -> object:
    return plugins._get_pre_tool_call_directive_details(tool, args, session_id="s1")


def request_id(directive) -> str:
    return directive.message.split("(request ")[1].split(")")[0]


class Loading(unittest.TestCase):
    def test_commands_and_tools_registered(self):
        self.assertTrue(
            {"activity", "grant", "reject", "teach", "browser-fallback"}
            <= set(COMMANDS)
        )
        from tools.registry import registry

        names = set(registry.get_all_tool_names())
        self.assertTrue(
            {"activity_timeline", "activity_result", "commitment_track", "demo_replay"}
            <= names
        )


class Approvals(unittest.TestCase):
    ARGS = {"workflowId": "abc", "inputs": {"to": "someone"}}

    def test_one_off_grant_bound_to_hugo_and_action(self):
        first = pre("mcp__n8n__execute_workflow", self.ARGS)
        self.assertEqual(first.action, "block")
        rid = request_id(first)
        # Asking again while pending reuses the request.
        self.assertEqual(request_id(pre("mcp__n8n__execute_workflow", self.ARGS)), rid)
        self.assertIn("Only Hugo", command("grant", rid, STRANGER))
        self.assertIn("Granted once", command("grant", rid))
        # A different action is not covered by the grant.
        other = pre("mcp__n8n__execute_workflow", {**self.ARGS, "workflowId": "other"})
        self.assertEqual(other.action, "block")
        self.assertNotEqual(request_id(other), rid)
        # The granted call runs once, then needs a new approval.
        self.assertIsNone(pre("mcp__n8n__execute_workflow", self.ARGS).action)
        again = pre("mcp__n8n__execute_workflow", self.ARGS)
        self.assertEqual(again.action, "block")
        self.assertNotEqual(request_id(again), rid)
        self.assertIn("already used", command("grant", rid))

    def test_reject_and_expiry(self):
        rid = request_id(pre("send_message", {"to": "x", "text": "hi"}))
        self.assertIn("Rejected", command("reject", rid))
        self.assertEqual(pre("send_message", {"to": "x", "text": "hi"}).action, "block")
        rid2 = request_id(pre("send_message", {"to": "y", "text": "hi"}))
        with sqlite3.connect(HERMES / "ciel" / "ciel.db") as db:
            db.execute(
                "UPDATE approvals SET expires_at=? WHERE id=?", (time.time() - 1, rid2)
            )
        self.assertIn("expired", command("grant", rid2))

    def test_read_only_and_unrelated_tools_pass(self):
        self.assertIsNone(pre("mcp__t3__t3_thread_read", {"threadId": "x"}).action)
        self.assertIsNone(pre("activity_timeline", {}).action)
        self.assertIsNone(pre("mcp__t3__read_issue", {"n": 1}).action)
        self.assertIsNone(pre("mcp__t3__t3_environment_links", {}).action)
        self.assertEqual(
            pre("mcp__t3__t3_thread_launch", {"prompt": "x"}).action, "block"
        )
        self.assertEqual(
            pre("mcp__t3__t3_thread_send", {"threadId": "x", "message": "go"}).action,
            "block",
        )


class Timeline(unittest.TestCase):
    def test_sources_and_results(self):
        hermes = [sys.executable, "-m", "hermes_cli.main"]
        env = dict(os.environ)
        out = subprocess.run(
            hermes + ["kanban", "create", "Research flights", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        task = json.loads(out[out.index("{") :])["id"]
        done = subprocess.run(
            hermes + ["kanban", "create", "Summarise notes", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        done_id = json.loads(done[done.index("{") :])["id"]
        subprocess.run(
            hermes + ["kanban", "complete", done_id, "--result", "three bullet points"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        out_dir = HERMES / "cron" / "output" / "job1"
        out_dir.mkdir(parents=True)
        (out_dir / "2026-12-15_07-00-00.md").write_text(
            "Morning briefing: two events today."
        )
        plugins.invoke_hook(
            "post_tool_call",
            tool_name="mcp__t3__t3_thread_launch",
            args={"prompt": "Fix the flaky backup check"},
            result=json.dumps(
                {
                    "threadId": "thr_42",
                    "status": "running",
                    "link": "https://t3.example/t/thr_42",
                }
            ),
            session_id="s1",
        )
        from tools.registry import registry

        self.assertIn(
            '"ref"',
            registry.dispatch(
                "commitment_track",
                {"title": "Send scout form", "due": "2026-12-16T18:00:00+01:00"},
            ),
        )

        open_view = command("activity")
        self.assertIn(f"kanban:{task}", open_view)
        self.assertIn("t3:thr_42", open_view)
        self.assertIn("[running] Fix the flaky backup check", open_view)
        self.assertIn("Send scout form", open_view)
        done_view = command("activity", "done")
        self.assertIn(f"kanban:{done_id}", done_view)
        self.assertIn("cron:job1/2026-12-15_07-00-00", done_view)

        self.assertIn(
            "two events today",
            command("activity", "show cron:job1/2026-12-15_07-00-00"),
        )
        self.assertIn(
            "three bullet points", command("activity", f"show kanban:{done_id}")
        )
        self.assertIn(
            "https://t3.example/t/thr_42", command("activity", "show t3:thr_42")
        )
        self.assertIn("No result", command("activity", "show cron:../../config"))

        # A later status read moves the T3 entry to completed.
        plugins.invoke_hook(
            "post_tool_call",
            tool_name="mcp__t3__t3_thread_read",
            args={"threadId": "thr_42"},
            result=json.dumps({"threadId": "thr_42", "status": "completed"}),
            session_id="s1",
        )
        self.assertIn(
            "[completed] Fix the flaky backup check", command("activity", "done")
        )

        exported = json.loads((HERMES / "cron" / "commitments.json").read_text())
        self.assertEqual(exported[0]["title"], "Send scout form")


class BrowserGate(unittest.TestCase):
    def test_no_screen_means_no_browser_until_opt_in(self):
        if os.environ.get("CIEL_EXPECT_SCREEN"):
            self.skipTest("this machine can run the Bot Screen")
        blocked = pre("browser_exec", {"code": "new_tab('http://127.0.0.1/')"})
        self.assertEqual(blocked.action, "block")
        self.assertIn("/browser-fallback on", blocked.message)
        self.assertIn("Only Hugo", command("browser-fallback", "on", STRANGER))
        self.assertIn("allowed for", command("browser-fallback", "on"))
        self.assertIsNone(
            pre("browser_exec", {"code": "new_tab('http://127.0.0.1/')"}).action
        )
        command("browser-fallback", "off")
        self.assertEqual(
            pre("browser_exec", {"code": "new_tab('http://127.0.0.1/')"}).action,
            "block",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
