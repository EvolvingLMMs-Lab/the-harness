"""Regression and parity contract tests for Ghost Bot (`ghost` == `agent`)."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from harness import cli as harness_cli
from harness import settings as harness_settings
from harness import terminal
from harness.host import http as host_http
from harness.sdk import Agent, Ghost
from harness_agent import cli as agent_cli
from harness_agent.identity import commands as slash_commands
from harness_agent import host as agent_host
from harness_agent.memory import state as agent_state


class GhostEquivalenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.home),
                "HARNESS_HOME": str(self.home),
            },
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_sdk_ghost_is_agent(self):
        self.assertIs(Ghost, Agent)
        created = Ghost.new("alpha", name="Alpha Ghost")
        self.assertIsInstance(created, Agent)
        self.assertIsInstance(created, Ghost)
        self.assertEqual(repr(created), "Ghost('alpha')")
        self.assertEqual(Ghost("alpha").name, Agent("alpha").name)
        self.assertEqual(Ghost.list(), Agent.list())

    def test_cli_ghost_and_agent_subcommands_are_equivalent(self):
        self.assertEqual(harness_cli.FIRST_USE["ghost"], "agent")
        self.assertEqual(harness_cli.FIRST_USE["agent"], "agent")
        self.assertEqual(harness_cli.FIRST_USE["agents"], "external-agents")

        buf_new = io.StringIO()
        with redirect_stdout(buf_new):
            rc = agent_cli.main(["new", "bot1", "--name", "Bot One", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf_new.getvalue())["id"], "bot1")

        buf_ghost, buf_agent = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_ghost):
            rc_ghost = agent_cli.main(["list", "--json"])
        with redirect_stdout(buf_agent):
            rc_agent = agent_cli.agent_main(["list", "--json"])
        self.assertEqual(rc_ghost, 0)
        self.assertEqual(rc_agent, 0)
        self.assertEqual(json.loads(buf_ghost.getvalue()), json.loads(buf_agent.getvalue()))

        buf_use = io.StringIO()
        with redirect_stdout(buf_use):
            self.assertEqual(agent_cli.main(["use", "bot1", "--json"]), 0)
        buf_about_g, buf_about_a = io.StringIO(), io.StringIO()
        with redirect_stdout(buf_about_g):
            self.assertEqual(agent_cli.main(["about", "--json"]), 0)
        with redirect_stdout(buf_about_a):
            self.assertEqual(agent_cli.agent_main(["about", "--json"]), 0)
        self.assertEqual(json.loads(buf_about_g.getvalue()), json.loads(buf_about_a.getvalue()))

    def test_cli_help_and_completion_include_ghost_and_agent(self):
        parser_ghost, _ = agent_cli._parser("the-harness ghost")
        parser_agent, _ = agent_cli._parser("the-harness agent")
        self.assertEqual(parser_ghost.prog, "the-harness ghost")
        self.assertEqual(parser_agent.prog, "the-harness agent")

        for shell in ("bash", "zsh", "fish"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(harness_cli._completion([shell]), 0)
            script = buf.getvalue()
            self.assertIn("ghost", script)
            self.assertIn("agent", script)
            self.assertIn("the-harness", script)
            self.assertIn("harness", script)

    def test_slash_commands_ghost_and_agent_are_equivalent(self):
        self.assertEqual(terminal.find("ghost"), terminal.find("agent"))
        self.assertEqual(terminal.find("ghost"), terminal.find("profile"))
        found = terminal.find("ghost")
        self.assertIsNotNone(found)
        self.assertEqual(found[0], "ghost")
        # External /agents sub-agents stays separate
        agents_cmd = terminal.find("agents")
        self.assertIsNotNone(agents_cmd)
        self.assertEqual(agents_cmd[0], "agents")

        action_by_name = {row["name"]: row for row in slash_commands.BUILTIN_ACTIONS}
        self.assertIn("ghost", action_by_name)
        self.assertIn("agent", action_by_name["ghost"]["aliases"])

    def test_http_api_ghost_routes_match_agent_routes(self):
        self.assertIn("ghost", getattr(agent_host, "api_aliases", ()))
        for endpoint in ("identities", "tree", "settings", "say", "chats", "stream", "learned"):
            self.assertIs(
                host_http.package_api(f"/api/ghost/{endpoint}"),
                host_http.package_api(f"/api/agent/{endpoint}"),
                f"/api/ghost/{endpoint} must resolve to the exact same handler as /api/agent/{endpoint}",
            )
            self.assertIsNotNone(host_http.package_api(f"/api/ghost/{endpoint}"))

    def test_settings_ghost_prefix_aliases_agent_canonically(self):
        self.assertEqual(harness_settings.split("ghost.proactive"), ("agent", "proactive"))
        self.assertEqual(harness_settings.split("agent.proactive"), ("agent", "proactive"))
        self.assertEqual(harness_settings.check("ghost", "proactive", "on"), "on")
        self.assertEqual(harness_settings.page_of("ghost", "proactive"), harness_settings.page_of("agent", "proactive"))

        store = harness_settings.Settings(self.home)
        updated = store.update({"ghost": {"daily_budget": 12.5}})
        self.assertEqual(updated["agent"]["daily_budget"], 12.5)
        self.assertEqual(store.get()["agent"]["daily_budget"], 12.5)
        store.reset("ghost", "daily_budget")
        self.assertEqual(store.get()["agent"]["daily_budget"], harness_settings.SCHEMA["agent"]["daily_budget"].default)

        # Identity-scoped settings accept both ghost.* and agent.*
        ident = agent_state.Identity("default")
        ident.set_setting("proactive", "learn_only", "ghost")
        self.assertEqual(ident.effective()["agent.proactive"], "learn_only")
        self.assertEqual(agent_host.setting_name({"key": "ghost.proactive"}), ("agent", "proactive"))
        self.assertEqual(agent_host.setting_name({"section": "ghost", "key": "daily_budget"}), ("agent", "daily_budget"))

    def test_thought_queue_handles_infinite_timeout_without_json_inf_or_wait_overflow(self):
        import math
        import threading
        from harness.core.trace import Trace
        from harness.runtime.decision.model import ChatReply
        from harness.runtime.decision.thoughts import Thought, ThoughtQueue

        class _FastChat:
            model = "mock"
            def complete(self, system, messages, **kw):
                return ChatReply("ok")

        trace = Trace(self.home / "trace-inf")
        cond = threading.Condition()
        tq = ThoughtQueue(cond, trace=trace)
        thought = Thought("main", "user", _FastChat(), "sys", [{"role": "user", "content": "hi"}], timeout=math.inf)
        tq.submit(thought)
        self.assertTrue(thought.back(5.0))
        self.assertEqual(thought.wait().text, "ok")
        tq.close()
        events = [json.loads(line) for line in (self.home / "trace-inf" / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        started = [e for e in events if e.get("event") == "thought_started"]
        self.assertEqual(len(started), 1)
        self.assertIsNone(started[0].get("deadline_in"))


if __name__ == "__main__":
    unittest.main()
