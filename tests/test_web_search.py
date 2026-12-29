"""Contracts for web search providers and capability gating across TaskHost, TaskRun, and Session."""
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.core.contracts import Observation
from harness.host.tasks import TaskHost, TaskServer
from harness.runtime.decision.model import ScriptedChat
from harness.runtime.decision.prompts import documentation_gaps, features_for
from harness.runtime.execution.skills import exported_names
from harness.runtime.task.run import TaskRun
from harness.runtime.task.search import (
    BRAVE_URL,
    EXA_MCP_URL,
    TAVILY_URL,
    is_enabled,
    resolve_provider,
    web_search,
)


class _FakeResponse:
    def __init__(self, body: str, content_type: str = "application/json", status: int = 200):
        self._buf = io.BytesIO(body.encode("utf-8"))
        self.headers = {"Content-Type": content_type}
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SearchProviderContracts(unittest.TestCase):
    def test_auto_defaults_to_keyless_exa_and_parses_sse_stream(self):
        seen = []
        sse = (
            "event: message\n"
            + "data: "
            + json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "content": [{
                        "type": "text",
                        "text": (
                            "Title: Python 3.11 Release\n"
                            "URL: https://www.python.org/3.11/\n"
                            "Published: 2022-10-24\n"
                            "Author: PSF\n"
                            "Highlights:\n"
                            "Faster CPython and tomllib.\n"
                            "---\n"
                            "Title: Duplicate URL\n"
                            "URL: https://www.python.org/3.11/\n"
                            "Highlights:\n"
                            "Should be deduplicated.\n"
                            "---\n"
                            "Title: What's New in 3.11\n"
                            "URL: https://docs.python.org/3/whatsnew/3.11.html\n"
                            "Highlights:\n"
                            "Exception groups and TaskGroup.\n"
                        ),
                    }],
                },
            })
            + "\n\n"
        )

        def fake_open(req, timeout=None):
            seen.append((req.full_url, req.get_method(), dict(req.header_items()), json.loads(req.data.decode("utf-8"))))
            return _FakeResponse(sse, content_type="text/event-stream")

        provider, rows = web_search({"provider": "auto"}, "python 3.11", 5, environ={}, opener=fake_open)
        self.assertEqual(provider, "exa")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], EXA_MCP_URL)
        self.assertEqual(seen[0][3]["params"]["name"], "web_search_exa")
        self.assertEqual(seen[0][3]["params"]["arguments"], {"query": "python 3.11", "numResults": 5})
        self.assertEqual(
            rows,
            [
                {"title": "Python 3.11 Release", "url": "https://www.python.org/3.11/",
                 "text": "Faster CPython and tomllib."},
                {"title": "What's New in 3.11", "url": "https://docs.python.org/3/whatsnew/3.11.html",
                 "text": "Exception groups and TaskGroup."},
            ],
        )

    def test_auto_prefers_configured_keys_in_priority_order(self):
        self.assertEqual(resolve_provider({"provider": "auto"}, environ={"TAVILY_API_KEY": "t", "BRAVE_API_KEY": "b"})[0], "tavily")
        self.assertEqual(resolve_provider({"provider": "auto"}, environ={"BRAVE_API_KEY": "b", "EXA_API_KEY": "e"})[0], "brave")
        self.assertEqual(resolve_provider({"provider": "auto"}, environ={"EXA_API_KEY": "e"})[0], "exa")
        self.assertEqual(resolve_provider({"provider": "auto"}, environ={}, secret=lambda k: "s" if k == "BRAVE_API_KEY" else None)[0], "brave")

    def test_tavily_and_brave_and_exa_key_adapters(self):
        # Tavily
        tavily_calls = []
        def open_tavily(req, timeout=None):
            tavily_calls.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return _FakeResponse(json.dumps({
                "results": [{"title": "T1", "url": "https://t.example/1", "content": "tavily snippet"}]
            }))
        provider, rows = web_search({"provider": "auto"}, "hello", 3, environ={"TAVILY_API_KEY": "tvly-key"}, opener=open_tavily)
        self.assertEqual(provider, "tavily")
        self.assertEqual(tavily_calls[0][0], TAVILY_URL)
        self.assertEqual(tavily_calls[0][1]["api_key"], "tvly-key")
        self.assertEqual(rows, [{"title": "T1", "url": "https://t.example/1", "text": "tavily snippet"}])

        # Brave
        brave_calls = []
        def open_brave(req, timeout=None):
            brave_calls.append((req.full_url, req.get_header("X-subscription-token")))
            return _FakeResponse(json.dumps({
                "web": {"results": [{"title": "B1", "url": "https://b.example/1",
                                     "description": "brave desc", "extra_snippets": ["more"]}]}
            }))
        provider, rows = web_search({"provider": "brave"}, "hello world", 2, environ={"BRAVE_API_KEY": "brv-key"}, opener=open_brave)
        self.assertEqual(provider, "brave")
        self.assertTrue(brave_calls[0][0].startswith(BRAVE_URL))
        self.assertEqual(brave_calls[0][1], "brv-key")
        self.assertEqual(rows, [{"title": "B1", "url": "https://b.example/1", "text": "brave desc\nmore"}])

        # Exa with API key passes query param per Exa MCP spec
        exa_urls = []
        def open_exa(req, timeout=None):
            exa_urls.append(req.full_url)
            return _FakeResponse(json.dumps({
                "jsonrpc": "2.0", "id": 1,
                "result": {"content": [{"type": "text", "text": "Title: E1\nURL: https://e.example/1\nHighlights:\nok"}]}
            }))
        provider, rows = web_search({"provider": "exa"}, "hello", 1, environ={"EXA_API_KEY": "exa-key"}, opener=open_exa)
        self.assertEqual(provider, "exa")
        self.assertEqual(exa_urls[0], f"{EXA_MCP_URL}?exaApiKey=exa-key")
        self.assertEqual(rows, [{"title": "E1", "url": "https://e.example/1", "text": "ok"}])

    def test_legacy_openrouter_and_off_configs(self):
        self.assertFalse(is_enabled(None))
        self.assertFalse(is_enabled({"provider": "off"}))
        self.assertIsNone(resolve_provider({"provider": "off"}))
        with self.assertRaisesRegex(ValueError, "no search"):
            web_search({"provider": "off"}, "anything")

        self.assertTrue(is_enabled({"model": "openai/gpt-4o-mini"}))
        self.assertEqual(resolve_provider({"model": "openai/gpt-4o-mini"})[0], "openrouter")


class CapabilityGatingContracts(unittest.TestCase):
    def _make_host(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "data"
        root.mkdir()
        patch = mock.patch.dict(os.environ, {"HARNESS_DATA": str(root), "OPENROUTER_API_KEY": "test-no-network"})
        patch.start()
        self.addCleanup(patch.stop)
        app = TaskHost(root, chat=ScriptedChat([]))
        self.addCleanup(app.close)
        server = TaskServer(("127.0.0.1", 0), app, token="test")
        self.addCleanup(server.server_close)
        return app, server, Path(tmp.name)

    def test_search_setting_gates_web_search_skill_and_prompt(self):
        app, _, _ = self._make_host()
        # Default: search.provider = "auto" -> both web (fetch) and web_search (search) enabled.
        cfg_on = app.config(kind="none")
        self.assertEqual(cfg_on.runtime.get("search"), {"provider": "auto"})
        self.assertIn("web", cfg_on.runtime["skills"])
        self.assertIn("web_search", cfg_on.runtime["skills"])
        self.assertIn("fetch(url", cfg_on.system_prompt)
        self.assertIn("search(query", cfg_on.system_prompt)

        # Disabled: search.provider = "off" -> web stays, web_search omitted from skills & prompt.
        app.settings.update({"search": {"provider": "off"}})
        cfg_off = app.config(kind="none")
        self.assertIsNone(cfg_off.runtime.get("search"))
        self.assertIn("web", cfg_off.runtime["skills"])
        self.assertNotIn("web_search", cfg_off.runtime["skills"])
        self.assertIn("fetch(url", cfg_off.system_prompt)
        self.assertNotIn("search(query", cfg_off.system_prompt)

        # Prompt documentation_gaps reports zero missing/stray entries for fetch/search in both modes.
        from harness.paths import ROOT
        pack_dir = ROOT / "prompts" / "conversation"
        exported = exported_names()
        for skills in (["conversation", "web"], ["conversation", "web", "web_search"]):
            gaps = documentation_gaps(pack_dir, skills, exported, features=features_for({}, embodiment="none"))
            for name in ("fetch", "search"):
                self.assertNotIn(name, gaps["missing"], msg=f"skills={skills}")
                self.assertNotIn(name, gaps["stray"], msg=f"skills={skills}")

    def test_build_conversation_gates_environments_and_respects_session_agents_setting(self):
        app, server, base = self._make_host()
        # Plan / restricted mode: allow_environments=False, allow_agents=False.
        run_plan, _, release_plan = app.build_conversation(
            server, base / "run-plan", workspace="none",
            allow_environments=False, allow_agents=False,
        )
        self.addCleanup(release_plan)
        self.assertIsNone(run_plan.environments)
        self.assertIsNone(run_plan.agents)
        self.assertNotIn("environments", run_plan.config.runtime["skills"])
        self.assertNotIn("agents", run_plan.config.runtime["skills"])
        self.assertNotIn("use_environment(", run_plan.config.system_prompt)
        self.assertNotIn("delegate(", run_plan.config.system_prompt)

        # Normal mode with default session.agents == "off": respects setting instead of bypassing it.
        run_default, _, release_default = app.build_conversation(
            server, base / "run-default", workspace="none",
            allow_environments=True, allow_agents=True,
        )
        self.addCleanup(release_default)
        self.assertIsNotNone(run_default.environments)
        self.assertIsNotNone(run_default.agents)
        self.assertIn("environments", run_default.config.runtime["skills"])
        self.assertNotIn("agents", run_default.config.runtime["skills"])

        # Turning session.agents = "on" loads agents from the start.
        app.settings.update({"session": {"agents": "on"}})
        run_agents_on, _, release_on = app.build_conversation(
            server, base / "run-agents-on", workspace="none",
            allow_environments=True, allow_agents=True,
        )
        self.addCleanup(release_on)
        self.assertIn("agents", run_agents_on.config.runtime["skills"])
        self.assertIn("delegate(", run_agents_on.config.system_prompt)

    def test_resident_session_dynamic_system_advertises_only_active_capabilities(self):
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.dict(os.environ, {"HARNESS_HOME": tmp.name}):
            ident = Identity("test-cap", create=True)
            sess = Session(ident, ScriptedChat([]), session="chat-proj", place=None, bound_place="p1")
            sess.extras = {"intend": lambda r: {}, "calendar": lambda r: {}, "persona": lambda r: {},
                           "tree_evolve": lambda r: {}, "write_artifact": lambda r: {}, "read_skill": lambda r: {}}
            sess._task_run = SimpleNamespace(_skills=["conversation", "web", "web_search"])

            # Project chat, no place verbs, no identity skills, no agents skill:
            prompt = sess._dynamic_system()
            self.assertNotIn("delegate(", prompt)
            self.assertNotIn("life.act(", prompt)
            self.assertNotIn("life.read_skill(", prompt)
            self.assertNotIn("life.persona(", prompt)
            self.assertIn("life.history(", prompt)

            # External participant cannot search private history:
            sess.authority = "other"
            self.assertNotIn("life.history(", sess._dynamic_system())

            # Main chat with owner + agents skill + place verbs + installed identity skill:
            skill_dir = ident.directory / "skills" / "demo-skill"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
            main_sess = Session(ident, ScriptedChat([]), session="main",
                                place={"id": "qq", "title": "QQ", "verbs": {"send": "send a message"}})
            main_sess.extras = dict(sess.extras)
            main_sess._task_run = SimpleNamespace(_skills=["conversation", "agents"])
            main_prompt = main_sess._dynamic_system()
            self.assertIn("delegate(", main_prompt)
            self.assertIn("life.act(", main_prompt)
            self.assertIn("life.read_skill(", main_prompt)
            self.assertIn("life.persona(", main_prompt)


class KernelSearchEndToEnd(unittest.TestCase):
    def test_kernel_search_executes_when_enabled_and_is_absent_when_off(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "data"
        root.mkdir()
        with mock.patch.dict(os.environ, {"HARNESS_DATA": str(root), "OPENROUTER_API_KEY": "test-no-network"}, clear=False):
            app = TaskHost(root, chat=ScriptedChat([]))
            self.addCleanup(app.close)

            # 1) Enabled (default auto -> Exa mocked offline)
            cfg = app.config(kind="none")
            cfg.runtime = {**cfg.runtime, "purpose": "optional"}
            chat = ScriptedChat([
                '<python>rows = search("harness test", results=2)\nprint(len(rows), rows[0]["title"], rows[0]["url"])</python>',
                'Found it.',
            ])
            fake_sse = (
                "event: message\n"
                + "data: "
                + json.dumps({
                    "jsonrpc": "2.0", "id": 1,
                    "result": {"content": [{"type": "text", "text": "Title: Harness Docs\nURL: https://example.test/h\nHighlights:\nWorks!"}]},
                })
                + "\n\n"
            )
            with mock.patch("urllib.request.urlopen", return_value=_FakeResponse(fake_sse, "text/event-stream")):
                from harness.sdk import NoEnvironment
                run_dir = Path(tmp.name) / "run-on"
                run = TaskRun(cfg, 0, run_dir, chat=chat, environment=NoEnvironment(),
                              interactive=False, confirmation="never", instruction="search harness")
                run.run()
            events = [json.loads(line) for line in (run_dir / "events.jsonl").read_text("utf-8").splitlines() if line.strip()]
            ws = [e for e in events if e.get("event") == "web_search"]
            self.assertEqual(len(ws), 1)
            self.assertEqual(ws[0]["provider"], "exa")
            self.assertEqual(ws[0]["results"], 1)
            self.assertEqual(ws[0]["items"], [{"title": "Harness Docs", "url": "https://example.test/h"}])

            # 2) Disabled (search.provider = "off"): search is NOT in kernel namespace; fetch still is.
            app.settings.update({"search": {"provider": "off"}})
            cfg_off = app.config(kind="none")
            cfg_off.runtime = {**cfg_off.runtime, "purpose": "optional"}
            chat_off = ScriptedChat([
                '<python>print("has_fetch=" + str("fetch" in globals()), "has_search=" + str("search" in globals()))</python>',
                'Checked.',
            ])
            from harness.sdk import NoEnvironment
            run_off_dir = Path(tmp.name) / "run-off"
            run_off = TaskRun(cfg_off, 0, run_off_dir, chat=chat_off, environment=NoEnvironment(),
                              interactive=False, confirmation="never", instruction="check namespace")
            run_off.run()
            text_off = (run_off_dir / "events.jsonl").read_text("utf-8")
            self.assertIn("has_fetch=True has_search=False", text_off)


if __name__ == "__main__":
    unittest.main()
