"""Cross-frontend thinking display contract tests (SSOT settings, timing metadata, TUI scrollback & Ctrl+O transcript)."""

from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness.settings import SCHEMA, Settings
from harness.tui import agent as tui_agent
from harness.tui.chat import Chat as TuiChat
from harness.tui import control as tui_control
from harness.tui import settings as tui_settings


class ThinkingSettingTests(unittest.TestCase):
    def test_general_thinking_schema_and_validation(self):
        spec = SCHEMA["general"]["thinking"]
        self.assertEqual(spec.default, "collapsed")
        self.assertEqual(spec.kind, "choice")
        self.assertEqual(spec.bounds, ("collapsed", "expanded", "hidden"))
        self.assertEqual(spec.applies, "now")
        self.assertEqual(spec.scope, "global")
        self.assertIsNotNone(spec.title)
        self.assertIn("en", spec.title)
        self.assertIn("zh", spec.title)
        self.assertEqual(set(spec.labels.keys()), {"collapsed", "expanded", "hidden"})
        self.assertNotIn("general.thinking", tui_settings.LEFT_OUT)

        with tempfile.TemporaryDirectory() as tmp:
            store = Settings(Path(tmp))
            self.assertEqual(store.get()["general"]["thinking"], "collapsed")
            store.update({"general": {"thinking": "expanded"}})
            self.assertEqual(store.get()["general"]["thinking"], "expanded")
            store.update({"general": {"thinking": "hidden"}})
            self.assertEqual(store.get()["general"]["thinking"], "hidden")
            with self.assertRaises(ValueError):
                store.update({"general": {"thinking": "bogus"}})


class ThinkingTimingMetadataTests(unittest.TestCase):
    def test_life_live_tracks_thinking_since_and_seconds(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        now = [1000.0]
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"HARNESS_HOME": tmp, "HARNESS_DATA": tmp}):
                ident = Identity("default")
                life = Life(ident, clock=lambda: now[0])
                chat = life.chats.new(title="t")
                life.busy.add(chat)

                life._live(chat, "", "step 1")
                row = life.live[chat]
                self.assertEqual(row["thinking_since"], 1000.0)
                self.assertNotIn("thinking_seconds", row)

                now[0] = 1004.3
                life._live(chat, "Hello!", "step 1 + step 2")
                row = life.live[chat]
                self.assertEqual(row["thinking_since"], 1000.0)
                self.assertEqual(row["thinking_seconds"], 4.3)

                # TUI control.live forwards thinking_since & thinking_seconds cleanly
                parsed = tui_control.live({"live": row})
                self.assertEqual(parsed["thinking_since"], 1000.0)
                self.assertEqual(parsed["thinking_seconds"], 4.3)

    def test_session_reply_emits_thinking_seconds_when_reasoning_present(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"HARNESS_HOME": tmp, "HARNESS_DATA": tmp}):
                ident = Identity("default")
                life = Life(ident)
                life.model_factory = lambda *a, **k: object()
                chat = life.chats.new(title="timing")
                sess = life._session(chat)
                sess._in_turn = True
                life.busy.add(chat)

                ticks = iter([10.0, 14.2])
                with patch("harness_agent.runtime.session.time.monotonic", side_effect=lambda: next(ticks)):
                    sess._on_live_chunk("reasoning", "Checking invariants...")
                    sess._on_live_chunk("text", "All clear.")
                    sess._on_trace({"seq": 1, "event": "agent_message", "text": "All clear."})

                replies = [r for r in life.chats.read(chat) if r.get("event") == "reply"]
                self.assertEqual(len(replies), 1)
                self.assertEqual(replies[0]["reasoning"], "Checking invariants...")
                self.assertEqual(replies[0]["thinking_seconds"], 4.2)

                # Reply without reasoning omits thinking_seconds
                sess._on_trace({"seq": 2, "event": "agent_message", "text": "Quick ack."})
                replies = [r for r in life.chats.read(chat) if r.get("event") == "reply"]
                self.assertEqual(len(replies), 2)
                self.assertNotIn("reasoning", replies[1])
                self.assertNotIn("thinking_seconds", replies[1])

    def test_multistep_non_streaming_reasoning_preserved_after_tool_flush(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"HARNESS_HOME": tmp, "HARNESS_DATA": tmp}):
                ident = Identity("default")
                life = Life(ident)
                life.model_factory = lambda *a, **k: object()

                # 1. Native TaskRun 3-step turn with non-streamed reasoning on model_reply:
                # Step 1 -> tool 1, Step 2 -> tool 2, Step 3 -> final answer.
                chat1 = life.chats.new(title="multistep")
                sess1 = life._session(chat1)
                sess1._in_turn = True
                life.busy.add(chat1)

                sess1._on_trace({"seq": 1, "event": "model_request", "model": "test/m", "new_messages": [{"role": "user"}]})
                sess1._on_trace({"seq": 2, "event": "model_reply", "text": "", "reasoning": "Step 1: inspect repo",
                                 "usage": {"input_tokens": 10, "output_tokens": 5}})
                sess1._on_trace({"seq": 3, "event": "span_start", "lane": "skill", "id": "s1", "name": "read",
                                 "parameters": {"path": "a.py"}})
                sess1._on_trace({"seq": 4, "event": "span_end", "id": "s1"})

                sess1._on_trace({"seq": 5, "event": "model_request", "model": "test/m", "new_messages": []})
                sess1._on_trace({"seq": 6, "event": "model_reply", "text": "", "reasoning": "Step 2: run check",
                                 "usage": {"input_tokens": 20, "output_tokens": 8}})
                sess1._on_trace({"seq": 7, "event": "span_start", "lane": "skill", "id": "s2", "name": "run",
                                 "parameters": {"command": "pytest"}})
                sess1._on_trace({"seq": 8, "event": "span_end", "id": "s2"})

                sess1._on_trace({"seq": 9, "event": "model_request", "model": "test/m", "new_messages": []})
                sess1._on_trace({"seq": 10, "event": "model_reply", "text": "All checks green.",
                                 "reasoning": "Step 3: summarize result",
                                 "usage": {"input_tokens": 30, "output_tokens": 12}})
                sess1._on_trace({"seq": 11, "event": "agent_message", "text": "All checks green."})

                rows1 = life.chats.read(chat1)
                thought_steps = [r for r in rows1 if r.get("event") == "task_step" and r.get("kind") == "thought"]
                self.assertEqual([r["text"] for r in thought_steps],
                                 ["Step 1: inspect repo", "Step 2: run check"])
                replies1 = [r for r in rows1 if r.get("event") == "reply"]
                self.assertEqual(len(replies1), 1)
                self.assertEqual(replies1[0].get("reasoning"), "Step 3: summarize result")
                model_replies = [r for r in rows1 if r.get("event") == "model_reply"]
                self.assertEqual([r.get("reasoning") for r in model_replies],
                                 ["Step 1: inspect repo", "Step 2: run check", "Step 3: summarize result"])

                # 2. Step 2 without new reasoning must NOT duplicate Step 1's flushed thought.
                chat2 = life.chats.new(title="no-dup")
                sess2 = life._session(chat2)
                sess2._in_turn = True
                life.busy.add(chat2)

                sess2._on_trace({"seq": 1, "event": "model_request", "model": "test/m", "new_messages": []})
                sess2._on_trace({"seq": 2, "event": "model_reply", "text": "", "reasoning": "Step 1 only", "usage": {}})
                sess2._on_trace({"seq": 3, "event": "span_start", "lane": "skill", "id": "s1", "name": "read",
                                 "parameters": {"path": "b.py"}})
                sess2._on_trace({"seq": 4, "event": "span_end", "id": "s1"})
                sess2._on_trace({"seq": 5, "event": "model_request", "model": "test/m", "new_messages": []})
                sess2._on_trace({"seq": 6, "event": "model_reply", "text": "Done.", "reasoning": "", "usage": {}})
                sess2._on_trace({"seq": 7, "event": "agent_message", "text": "Done."})

                rows2 = life.chats.read(chat2)
                replies2 = [r for r in rows2 if r.get("event") == "reply"]
                self.assertEqual(len(replies2), 1)
                self.assertNotIn("reasoning", replies2[0])

                # 3. ACP turn emitting thought_segment + aggregated turn-end model_reply must NOT duplicate onto reply.
                chat3 = life.chats.new(title="acp-no-dup")
                sess3 = life._session(chat3)
                sess3._in_turn = True
                life.busy.add(chat3)

                sess3._on_trace({"seq": 1, "event": "thought_segment", "text": "ACP segment 1", "seconds": 1.1})
                sess3._on_trace({"seq": 2, "event": "model_reply", "text": "ACP answer.",
                                 "reasoning": "ACP segment 1", "usage": {"input_tokens": 50, "output_tokens": 20}})
                sess3._on_trace({"seq": 3, "event": "agent_message", "text": "ACP answer."})

                rows3 = life.chats.read(chat3)
                replies3 = [r for r in rows3 if r.get("event") == "reply"]
                self.assertEqual(len(replies3), 1)
                self.assertNotIn("reasoning", replies3[0])
                acp_model_replies = [r for r in rows3 if r.get("event") == "model_reply"]
                self.assertEqual(acp_model_replies[0].get("reasoning"), "ACP segment 1")


class TuiThinkingDisplayTests(unittest.TestCase):
    def test_agent_lines_respects_all_three_thinking_modes(self):
        reply_rec = {
            "event": "reply",
            "text": "Final answer.",
            "reasoning": "Line 1 internal\nLine 2 internal",
            "thinking_seconds": 3.4,
            "time": 1700000000,
        }
        thought_step = {
            "event": "task_step",
            "kind": "thought",
            "text": "Internal monologue about checking git status first.",
            "seconds": 2.4,
            "time": 1700000001,
        }

        # Collapsed (default): single-line dim header above plain replies and thought steps
        self.assertEqual(
            tui_agent.lines(reply_rec, thinking="collapsed"),
            [("  · Thought (3.4s)", "dim"), ("answer", "Final answer.")],
        )
        collapsed_step = tui_agent.lines(thought_step, thinking="collapsed")
        self.assertEqual(collapsed_step, [("  · Thought (2.4s)", "dim")])

        # Expanded: reply shows dimmed italic reasoning before answer; step renders multiline dim italic
        expanded_reply = tui_agent.lines(reply_rec, thinking="expanded")
        self.assertEqual(len(expanded_reply), 2)
        self.assertEqual(expanded_reply[0], ("Line 1 internal\nLine 2 internal", "dim italic"))
        self.assertEqual(expanded_reply[1], ("answer", "Final answer."))
        expanded_step = tui_agent.lines(thought_step, thinking="expanded")
        self.assertEqual(expanded_step[0], ("  · Thought (2.4s)", "dim"))
        self.assertEqual(expanded_step[1], ("Internal monologue about checking git status first.", "dim italic"))

        # Hidden: omits thought steps and reasoning from main scrollback
        self.assertEqual(tui_agent.lines(reply_rec, thinking="hidden"), [("answer", "Final answer.")])
        self.assertEqual(tui_agent.lines(thought_step, thinking="hidden"), [])

    def test_ctrl_o_transcript_details_always_exposes_reasoning_and_live_thinking(self):
        records = [
            {"event": "user", "text": "check status", "time": 1700000000},
            {"event": "task_step", "kind": "thought", "text": "Need to run git status.", "seconds": 1.5, "time": 1700000001},
            {"event": "reply", "text": "Repo is clean.", "reasoning": "Verified output has no edits.", "thinking_seconds": 4.2, "time": 1700000002},
        ]
        rows = tui_agent.details(records, live={"reasoning": "Still thinking about next step...", "thinking_since": 1700000005})
        flat = "\n".join(line for _, lines_ in rows for line in lines_)
        self.assertIn("Thought (1.5s)", flat)
        self.assertIn("Need to run git status.", flat)
        self.assertIn("thinking (4.2s):", flat)
        self.assertIn("Verified output has no edits.", flat)
        self.assertIn("Repo is clean.", flat)
        self.assertIn("thinking (live)", flat)
        self.assertIn("Still thinking about next step...", flat)

    def test_classic_task_reasoning_item_obeys_thinking_mode(self):
        chat = object.__new__(TuiChat)
        chat.program = None
        item = {"kind": "reasoning", "text": "Step A\nStep B", "keys": {}}

        chat.thinking_mode = "collapsed"
        collapsed = chat._item(item, {})
        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0].plain, "  · Thought")

        chat.thinking_mode = "hidden"
        self.assertEqual(chat._item(item, {}), [])

        chat.thinking_mode = "expanded"
        rendered = chat._item(item, {})
        self.assertEqual(len(rendered), 1)
        self.assertIn("Step A", rendered[0].plain)

    def test_classic_task_show_wires_thinking_mode_through_transcript_items(self):
        from types import SimpleNamespace
        from harness.core.lanes import Lanes

        record = {"event": "thought_segment", "text": "Step A\nStep B"}

        def _run_show(mode: str) -> list:
            printed = []
            chat = object.__new__(TuiChat)
            chat.generation = 0
            chat.program = None
            chat.host = None
            chat.seen = []
            chat.answers = []
            chat.names = {}
            chat.lanes = Lanes()
            chat.thinking_mode = mode
            chat.app = SimpleNamespace(invalidate=lambda: None)
            chat._print = lambda *lines: printed.extend(lines)
            chat.show(record)
            return printed

        collapsed = _run_show("collapsed")
        self.assertEqual(len(collapsed), 1)
        self.assertEqual(collapsed[0].plain, "  · Thought")

        expanded = _run_show("expanded")
        self.assertEqual(len(expanded), 1)
        self.assertIn("Step A", expanded[0].plain)
        self.assertIn("Step B", expanded[0].plain)

        self.assertEqual(_run_show("hidden"), [])

    def test_live_thinking_pane_streams_only_in_expanded_mode_before_text(self):
        chat = object.__new__(TuiChat)
        chat.live = {"text": "", "reasoning": "Analyzing step 1\nAnalyzing step 2"}

        chat.thinking_mode = "collapsed"
        self.assertFalse(chat._show_live_thinking())

        chat.thinking_mode = "hidden"
        self.assertFalse(chat._show_live_thinking())

        chat.thinking_mode = "expanded"
        self.assertTrue(chat._show_live_thinking())

        chat.live = {"text": "Answer started", "reasoning": "Analyzing step 1"}
        self.assertFalse(chat._show_live_thinking())

    def test_details_skips_slim_stubs_reads_message_count_and_hydrates_ctrl_o(self):
        from urllib.parse import parse_qs, urlsplit

        # 1. Slim=1 placeholders for model_request/model_reply must not render bogus zero rows.
        slim_records = [
            {"seq": 1, "event": "user", "text": "hi", "time": 1700000000},
            {"seq": 2, "event": "model_request", "time": 1700000001},
            {"seq": 3, "event": "model_reply", "time": 1700000002},
            {"seq": 4, "event": "reply", "text": "hello", "time": 1700000003},
        ]
        slim_flat = "\n".join(line for _, lines_ in tui_agent.details(slim_records) for line in lines_)
        self.assertNotIn("0 messages", slim_flat)
        self.assertNotIn("0 in · 0 out tokens", slim_flat)
        self.assertIn("hello", slim_flat)

        # 2. Full unslimmed compacted records expose message_count, usage, and model_reply reasoning.
        full_records = [
            {"seq": 1, "event": "user", "text": "hi", "time": 1700000000},
            {"seq": 2, "event": "model_request", "role": "dialogue", "model": "anthropic/claude-sonnet",
             "message_count": 7, "time": 1700000001},
            {"seq": 3, "event": "model_reply", "role": "dialogue", "reasoning": "Raw model thought",
             "text": "hello", "usage": {"input_tokens": 120, "output_tokens": 30}, "time": 1700000002},
            {"seq": 4, "event": "reply", "text": "hello", "time": 1700000003},
        ]
        full_flat = "\n".join(line for _, lines_ in tui_agent.details(full_records) for line in lines_)
        self.assertIn("anthropic/claude-sonnet", full_flat)
        self.assertIn("7 messages", full_flat)
        self.assertIn("120 in · 30 out tokens", full_flat)
        self.assertIn("Raw model thought", full_flat)

        # 3. AgentChat.transcript_records fetches unslimmed records (no slim=1) and TuiChat prefers them.
        queries = []

        class _FakeHost:
            def get(self, path):
                parsed = urlsplit(path)
                q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                queries.append((parsed.path, q))
                after = int(q.get("after") or 0)
                rows = slim_records if q.get("slim") == "1" else full_records
                return {"records": [r for r in rows if r["seq"] > after]}

        conv = tui_agent.AgentChat(_FakeHost(), {"id": "default", "name": "Default"}, "main")
        fetched = conv.transcript_records(after=0)
        self.assertEqual(len(queries), 1)
        self.assertEqual(queries[0][0], "/api/agent/chat")
        self.assertNotIn("slim", queries[0][1])
        self.assertEqual(len(fetched), 4)
        self.assertEqual(fetched[2]["reasoning"], "Raw model thought")

        chat = object.__new__(TuiChat)
        chat.conversation = conv
        chat.seen = list(slim_records)
        chat.live = None
        # Fallback to self.seen skips slim stubs cleanly
        fallback_text = chat.transcript_text(everything=True)
        self.assertNotIn("0 messages", fallback_text)
        self.assertNotIn("0 in · 0 out tokens", fallback_text)
        # Hydrated records surface full model call details and reasoning
        chat._transcript_records = fetched
        hydrated_text = chat.transcript_text(everything=True)
        self.assertIn("7 messages", hydrated_text)
        self.assertIn("120 in · 30 out tokens", hydrated_text)
        self.assertIn("Raw model thought", hydrated_text)


class TuiTranscriptHydrationAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_do_transcript_hydrates_unslimmed_records_and_clears_on_close(self):
        import asyncio
        from urllib.parse import parse_qs, urlsplit
        from harness.tui import views

        slim_records = [
            {"seq": 1, "event": "user", "text": "inspect", "time": 1700000000},
            {"seq": 2, "event": "model_request", "time": 1700000001},
            {"seq": 3, "event": "model_reply", "time": 1700000002},
            {"seq": 4, "event": "reply", "text": "checked", "time": 1700000003},
        ]
        full_records = [
            {"seq": 1, "event": "user", "text": "inspect", "time": 1700000000},
            {"seq": 2, "event": "model_request", "role": "dialogue", "model": "test/m",
             "message_count": 4, "time": 1700000001},
            {"seq": 3, "event": "model_reply", "role": "dialogue", "reasoning": "Hydrated thought",
             "text": "checked", "usage": {"input_tokens": 80, "output_tokens": 15}, "time": 1700000002},
            {"seq": 4, "event": "reply", "text": "checked", "time": 1700000003},
        ]
        queries = []

        class _Host:
            def get(self, path):
                parsed = urlsplit(path)
                q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                queries.append((parsed.path, q))
                after = int(q.get("after") or 0)
                return {"records": [r for r in full_records if r["seq"] > after]}

        class _App:
            def __init__(self):
                self.tasks = []
                self.invalidated = 0

            def create_background_task(self, coro):
                task = asyncio.create_task(coro)
                self.tasks.append(task)
                return task

            def invalidate(self):
                self.invalidated += 1

        chat = object.__new__(TuiChat)
        chat.conversation = tui_agent.AgentChat(_Host(), {"id": "default", "name": "Default"}, "main")
        chat.seen = list(slim_records)
        chat.live = None
        chat.status = "IDLE"
        chat.keymap = None
        chat.app = _App()

        captured = []

        async def _fake_view(coro):
            return await coro

        async def _fake_read(title, text_fn, **_kw):
            captured.append(text_fn())
            await asyncio.sleep(0.01)

        chat._view = _fake_view
        chat._guarded = lambda fn: fn()

        with patch.object(views, "read", side_effect=_fake_read):
            chat.do_transcript("")
            await asyncio.gather(*chat.app.tasks)

        self.assertEqual(len(captured), 1)
        self.assertIn("4 messages", captured[0])
        self.assertIn("80 in · 15 out tokens", captured[0])
        self.assertIn("Hydrated thought", captured[0])
        self.assertFalse(chat.transcript_open)
        self.assertIsNone(chat._transcript_records)
        self.assertTrue(queries and "slim" not in queries[0][1])


if __name__ == "__main__":
    unittest.main()
