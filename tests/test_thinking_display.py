"""Cross-frontend thinking display contract tests (SSOT settings, timing metadata, TUI scrollback & Ctrl+O transcript)."""

from pathlib import Path
import tempfile
import unittest

import helpers  # noqa: F401
from harness.settings import SCHEMA, Settings
from harness.tui import agent as tui_agent
from harness.tui.chat import Chat as TuiChat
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


if __name__ == "__main__":
    unittest.main()
