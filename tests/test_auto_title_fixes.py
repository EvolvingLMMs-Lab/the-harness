"""Fail-before/pass-after regression tests for conversation auto-title generation:
1. Built-in HTTP title generation disables reasoning where supported, uses a safe output budget,
   and retries once with reasoning allowed + larger budget when a reasoning model returns empty
   content or rejects disabling reasoning.
2. Life._resolve_title_model_config skips unconfigured HTTP fallback candidates when
   `model_entry_ready` reports missing credentials (e.g., ACP-only setup without OPENROUTER_API_KEY).
3. Native ACP (`native_agent=True`) new chats generate inline `<chat_title>` when no ready
   out-of-band HTTP title model is available, stripping the tag cleanly from live chunks,
   pre-tool commentary, and final replies while keeping `main` chats untouched.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.identity import titles
from harness_agent.memory.state import Identity
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import Session
from harness_agent.world.model import Model


class AutoTitleFixesTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self.identity = Identity("title-bot")

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_01_build_title_config_disables_reasoning_where_supported_and_raises_budget(self):
        or_cfg = titles.build_title_model_config({
            "backend": "openrouter",
            "model": "google/gemini-2.5-flash",
            "reasoning_effort": "high",
        })
        self.assertIsNotNone(or_cfg)
        self.assertEqual(or_cfg["reasoning_effort"], "none")
        self.assertGreaterEqual(or_cfg["max_output_tokens"], 256)

        anth_cfg = titles.build_title_model_config({
            "backend": "openai_chat",
            "base_url": "https://api.anthropic.com/v1",
            "model": "claude-sonnet-4-5",
            "reasoning_effort": "medium",
        })
        self.assertIsNotNone(anth_cfg)
        self.assertEqual(anth_cfg["reasoning_effort"], "none")
        self.assertGreaterEqual(anth_cfg["max_output_tokens"], 256)

        # Plain local/OpenAI-compatible endpoint where effort_levels is empty keeps reasoning_effort=None
        plain_cfg = titles.build_title_model_config({
            "backend": "openai_chat",
            "base_url": "http://127.0.0.1:9999/v1",
            "model": "gpt-4o-mini",
            "reasoning_effort": "high",
        })
        self.assertIsNotNone(plain_cfg)
        self.assertIsNone(plain_cfg["reasoning_effort"])
        self.assertGreaterEqual(plain_cfg["max_output_tokens"], 256)

    def test_02_complete_title_retries_when_reasoning_burns_budget_or_rejects_disable(self):
        # Case A: reasoning model returns empty content on first attempt -> retries with larger budget
        payloads_a = []

        def transport_empty_then_ok(url, headers, payload, timeout):
            payloads_a.append(dict(payload))
            if len(payloads_a) == 1:
                return {
                    "choices": [{
                        "message": {"content": "", "reasoning_content": "Thinking about a concise title..."},
                        "finish_reason": "length",
                    }],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 256, "total_tokens": 286},
                }
            return {
                "choices": [{"message": {"content": "Fix Login Session Timeout"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 80, "total_tokens": 110},
            }

        raw_a = titles.complete_title_from_config(
            {
                "backend": "openai_chat",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-5",
                "max_tokens_key": "max_completion_tokens",
            },
            "Please help me debug why login sessions time out after 5 minutes",
            world_model=Model(self.root / "world", clock=time.time),
            transport=transport_empty_then_ok,
        )
        self.assertEqual(titles.clean_title(raw_a or ""), "Fix Login Session Timeout")
        self.assertEqual(len(payloads_a), 2)
        self.assertGreater(payloads_a[1]["max_completion_tokens"], payloads_a[0]["max_completion_tokens"])

        # Case B: OpenRouter reasoning-mandatory model rejects reasoning.enabled=False with HTTP 400
        payloads_b = []

        def transport_400_then_ok(url, headers, payload, timeout):
            payloads_b.append(dict(payload))
            if len(payloads_b) == 1:
                raise RuntimeError("Provider HTTP 400: reasoning cannot be disabled for this model")
            return {
                "choices": [{"message": {"content": "SQL Query Optimization"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 64, "total_tokens": 89},
            }

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-test-title"}):
            raw_b = titles.complete_title_from_config(
                {"backend": "openrouter", "model": "deepseek/deepseek-r1"},
                "Help me optimize this slow PostgreSQL query",
                world_model=Model(self.root / "world", clock=time.time),
            transport=transport_400_then_ok,
            )
        self.assertEqual(titles.clean_title(raw_b or ""), "SQL Query Optimization")
        self.assertEqual(len(payloads_b), 2)
        self.assertEqual(payloads_b[0].get("reasoning"), {"enabled": False})
        self.assertNotIn("reasoning", payloads_b[1])
        self.assertGreater(payloads_b[1]["max_tokens"], payloads_b[0]["max_tokens"])

        # Case C: Missing API key never raises
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            self.assertIsNone(
                titles.complete_title_from_config(
                    {"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash"},
                    "Test missing key safety",
                    world_model=Model(self.root / "world", clock=time.time),
            transport=transport_400_then_ok,
                )
            )

    def test_03_resolve_title_model_skips_unconfigured_http_fallback(self):
        def fake_model_config(entry):
            if entry == "acp:claude-code":
                return {"backend": "acp", "agent": "acp:claude-code", "model": "claude-sonnet"}
            # Global fallback defaults to openrouter, but user never configured OPENROUTER_API_KEY
            return {"backend": "openrouter", "model": "deepseek/deepseek-v4.1-flash"}

        def fake_entry_ready(entry):
            return entry == "acp:claude-code"

        life = Life(
            self.identity,
            model_config=fake_model_config,
            model_entry_ready=fake_entry_ready,
            orient_on_start=False,
        )
        self.addCleanup(life.close)
        chat_id = life.chats.new("New conversation")
        life.chats.update(chat_id, model="acp:claude-code")
        self.assertIsNone(life._resolve_title_model_config("acp:claude-code"))
        self.assertFalse(life._has_out_of_band_title(chat_id))

    def test_04_native_acp_new_chat_generates_inline_title_and_strips_tag_live(self):
        chats = Chats(self.identity)
        chat_id = chats.new("New conversation")
        self.assertEqual(chats.meta(chat_id)["title_source"], "default")

        live_seen = []
        captured_contexts = []

        class _FakeTrace:
            def __init__(self):
                self._subs = []

            def subscribe(self, fn):
                self._subs.append(fn)

            def emit(self, event, **fields):
                row = {"event": event, **fields}
                for fn in list(self._subs):
                    fn(row)

        class _FakeNativeRun:
            native_agent = True

            def __init__(self, payloads):
                self._payloads = list(payloads)
                self.trace = _FakeTrace()
                self.on_live = None
                self.on_turn_done = None
                self.turn_context = None
                self.messages = []
                self.summary = {}
                self.status = "IDLE"
                self._closed = False

            def run(self):
                import time
                self.trace.emit("state", status="IDLE", reason="ready")
                while not self._closed:
                    time.sleep(0.01)

            def send_message(self, text, files=()):
                ctx = self.turn_context() if callable(self.turn_context) else ""
                captured_contexts.append(ctx)
                payload = self._payloads.pop(0)
                if payload.get("commentary"):
                    self.trace.emit("commentary", text=payload["commentary"], seq=1)
                reply = payload["reply"]
                if callable(self.on_live):
                    for i in range(0, len(reply), 5):
                        self.on_live("text", reply[i:i + 5])
                self.trace.emit("agent_message", text=reply, seq=2)
                if callable(self.on_turn_done):
                    self.on_turn_done("reply", reply)

            def close(self):
                self._closed = True

        fake_run = _FakeNativeRun([
            {
                "commentary": "<chat_title>Debug Docker Volume Mount</chat_title>",
                "reply": "<chat_title>Debug Docker Volume Mount</chat_title>\nHere is the root cause.",
            },
            {
                "reply": "<chat_title>literal tag</chat_title> stays verbatim on turn 2.",
            },
        ])

        def runner_factory(*a, **k):
            return fake_run, (lambda: None), (lambda: None)

        class _DummyModel:
            model = "claude-sonnet"
            images = True

        sess = Session(
            self.identity,
            _DummyModel(),
            session=chat_id,
            chats=chats,
            runner_factory=runner_factory,
        )
        sess.has_out_of_band_title = lambda: False
        sess.on_live = lambda text, reasoning: live_seen.append(text) if text else None
        try:
            ans1 = sess.turn("Why is my Docker volume empty inside the container?")
            self.assertEqual(ans1, "Here is the root cause.")
            self.assertIn("<chat_title>", captured_contexts[0])
            self.assertNotIn("<python>", captured_contexts[0])
            # Live chunks never flashed the raw tag
            self.assertTrue(live_seen)
            self.assertTrue(all("<chat_title" not in chunk for chunk in live_seen))
            # Title upgraded atomically and fallback cleared
            meta = chats.meta(chat_id)
            self.assertEqual(meta["title"], "Debug Docker Volume Mount")
            self.assertEqual(meta["title_source"], "auto")
            self.assertFalse(meta.get("title_fallback"))
            # Tag-only pre-tool commentary was not emitted as a raw <chat_title> bubble
            recs = chats.read(chat_id)
            self.assertFalse(any(r.get("event") == "commentary" and "<chat_title>" in str(r.get("text") or "") for r in recs))
            replies = [r for r in recs if r.get("event") == "reply"]
            self.assertEqual(replies[-1]["text"], "Here is the root cause.")

            # Turn 2: inline title prompt disarmed and literal tags preserved verbatim
            ans2 = sess.turn("Show me an example tag")
            self.assertNotIn("<chat_title>", captured_contexts[1])
            self.assertEqual(ans2, "<chat_title>literal tag</chat_title> stays verbatim on turn 2.")
        finally:
            sess.close()

    def test_05_clean_title_and_fallback_title_strip_chat_title_tags_and_refusals(self):
        # Standard wrapped tag, nested tags, unclosed leading tag, stray & truncated closing tags
        self.assertEqual(
            titles.clean_title("<chat_title>热挂载插件化架构探讨</chat_title>"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("<chat_title><chat_title>热挂载插件化架构探讨</chat_title></chat_title>"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("<chat_title>Inner <chat_title>Sub</chat_title> Rest</chat_title>"),
            "Inner Sub Rest",
        )
        self.assertEqual(
            titles.clean_title("<chat_title>热挂载插件化架构探讨"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("热挂载插件化架构探讨</chat_title>"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("<chat_title>热挂载插件化架构探讨</chat_titl..."),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("<chat_title>热挂载插件化架构探讨</chat_titl…"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title("<chat_title>热挂载插件化架构探讨</chat_"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.clean_title('<chat_title>Title: "Fix Bug."</chat_title>'),
            "Fix Bug",
        )
        # Empty tags and refusal strings return ""
        self.assertEqual(titles.clean_title("<chat_title></chat_title>"), "")
        self.assertEqual(titles.clean_title("<chat_title>   </chat_title>"), "")
        self.assertEqual(titles.clean_title("<chat_title>"), "")
        self.assertEqual(titles.clean_title("<chat_title>I cannot generate a title</chat_title>"), "")
        self.assertEqual(titles.clean_title("<chat_title>抱歉，无法生成标题</chat_title>"), "")

        # fallback_title strips leading <chat_title> wrappers if fed raw assistant text
        self.assertEqual(
            titles.fallback_title("<chat_title>热挂载插件化架构探讨</chat_title>"),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.fallback_title("<chat_title>热挂载插件化架构探讨</chat_title>\nHere is the reply."),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.fallback_title("<chat_title>热挂载插件化架构探讨</chat_titl..."),
            "热挂载插件化架构探讨",
        )
        self.assertEqual(
            titles.fallback_title("<chat_title></chat_title>"),
            "",
        )
        self.assertEqual(
            titles.fallback_title("<chat_title></chat_title>\nPlease help me fix login"),
            "fix login",
        )
        # Non-leading literal <chat_title> in a user prompt stays intact
        self.assertEqual(
            titles.fallback_title("Why is <chat_title> leaking into the sidebar?"),
            "Why is <chat_title> leaking into the sidebar?",
        )

    def _run_native_session_with_session_titles(self, session_titles, reply):
        chats = Chats(self.identity)
        chat_id = chats.new("New conversation")

        class _FakeTrace:
            def __init__(self):
                self._subs = []

            def subscribe(self, fn):
                self._subs.append(fn)

            def emit(self, event, **fields):
                row = {"event": event, **fields}
                for fn in list(self._subs):
                    fn(row)

        class _FakeNativeRun:
            native_agent = True

            def __init__(self):
                self.trace = _FakeTrace()
                self.on_live = None
                self.on_turn_done = None
                self.turn_context = None
                self.messages = []
                self.summary = {}
                self.status = "IDLE"
                self._closed = False

            def run(self):
                import time
                self.trace.emit("state", status="IDLE", reason="ready")
                while not self._closed:
                    time.sleep(0.01)

            def send_message(self, text, files=()):
                if callable(self.turn_context):
                    self.turn_context()
                for st in session_titles:
                    self.trace.emit("session_title", title=st)
                if callable(self.on_live):
                    self.on_live("text", reply)
                self.trace.emit("agent_message", text=reply, seq=2)
                if callable(self.on_turn_done):
                    self.on_turn_done("reply", reply)

            def close(self):
                self._closed = True

        fake_run = _FakeNativeRun()

        def runner_factory(*a, **k):
            return fake_run, (lambda: None), (lambda: None)

        class _DummyModel:
            model = "gemini-pro"
            images = True

        sess = Session(
            self.identity,
            _DummyModel(),
            session=chat_id,
            chats=chats,
            runner_factory=runner_factory,
        )
        sess.has_out_of_band_title = lambda: False
        try:
            ans = sess.turn("我们也把 app 做成热挂载插件化架构行吗")
            return ans, chats.meta(chat_id)
        finally:
            sess.close()

    def test_06_native_session_title_strips_chat_title_tags_before_reply(self):
        ans, meta = self._run_native_session_with_session_titles(
            session_titles=["<chat_title>热挂载插件化架构探讨</chat_title>"],
            reply="<chat_title>热挂载插件化架构探讨</chat_title>\n完全可以做到。",
        )
        self.assertEqual(ans, "完全可以做到。")
        self.assertEqual(meta["title"], "热挂载插件化架构探讨")
        self.assertNotIn("<chat_title>", meta["title"])
        self.assertNotIn("</chat_title>", meta["title"])
        self.assertEqual(meta["title_source"], "auto")
        self.assertFalse(meta.get("title_fallback"))

    def test_07_native_session_title_ignores_empty_or_refusal_tags_so_inline_title_applies(self):
        ans, meta = self._run_native_session_with_session_titles(
            session_titles=[
                "<chat_title></chat_title>",
                "<chat_title>I cannot generate a title</chat_title>",
            ],
            reply="<chat_title>热挂载插件化架构探讨</chat_title>\n完全可以做到。",
        )
        self.assertEqual(ans, "完全可以做到。")
        self.assertEqual(meta["title"], "热挂载插件化架构探讨")
        self.assertEqual(meta["title_source"], "auto")
        self.assertFalse(meta.get("title_fallback"))


if __name__ == "__main__":
    unittest.main()
