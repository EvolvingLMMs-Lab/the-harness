"""Cross-frontend thinking display contract tests (SSOT settings, timing metadata, TUI scrollback & Ctrl+O transcript)."""

from pathlib import Path
import tempfile
import unittest

import helpers  # noqa: F401
from harness.settings import SCHEMA, Settings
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

if __name__ == "__main__":
    unittest.main()
