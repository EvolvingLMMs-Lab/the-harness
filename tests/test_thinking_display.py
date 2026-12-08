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

        # Collapsed (default): no raw monologue leaks into main scrollback
        self.assertEqual(tui_agent.lines(reply_rec, thinking="collapsed"), [("answer", "Final answer.")])
        collapsed_step = tui_agent.lines(thought_step, thinking="collapsed")
        self.assertEqual(collapsed_step, [("  · Thought (2.4s)", "dim")])

        # Expanded: reply shows dimmed italic reasoning before answer; step includes snippet
        expanded_reply = tui_agent.lines(reply_rec, thinking="expanded")
        self.assertEqual(len(expanded_reply), 2)
        self.assertEqual(expanded_reply[0], ("Line 1 internal\nLine 2 internal", "dim italic"))
        self.assertEqual(expanded_reply[1], ("answer", "Final answer."))
        expanded_step = tui_agent.lines(thought_step, thinking="expanded")
        self.assertIn("Internal monologue", expanded_step[0][0])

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
        self.assertEqual(chat._item(item, {}), [])

        chat.thinking_mode = "hidden"
        self.assertEqual(chat._item(item, {}), [])

        chat.thinking_mode = "expanded"
        rendered = chat._item(item, {})
        self.assertEqual(len(rendered), 1)
        self.assertIn("Step A", rendered[0].plain)


if __name__ == "__main__":
    unittest.main()
