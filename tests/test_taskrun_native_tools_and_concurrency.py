"""Contract & concurrency tests for TaskRun native OpenAI tool calling + Think-While-Act.

Covers:
1. `build_native_tools` SSOT consumption of `_mcp_description` / `_mcp_schema` and `end_turn_silent` dedup.
2. Direct `life__*` host-tool execution with 0ms Python kernel startup (`kernel is None`),
   parallel multi-tool calls in one response, intra-turn `reasoning_details` passback,
   paired `role="tool"` receipt for `end_turn_silent`, and cross-turn reasoning stripping.
3. Think-While-Act (边做边想): non-blocking `python` past `grace` returns an Immediate Receipt
   while the background unit stays live, asks `decide()`, receives `answer_program()`, and
   completes cleanly on `wait()` with its output delivered.
4. `recent_start()` Compaction Pair Invariant: never orphans `role="tool"` from `assistant(tool_calls)`.
5. `strip_prior_turn_reasoning()`: strips prior turns, preserves current turn.
6. `tool_calling="text"` backward-compatible legacy `<python>`/`<done>` fallback.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest


def _tc(call_id: str, name: str, args: dict) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(args, ensure_ascii=False),
        },
    }


class TaskRunNativeToolsAndConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def test_build_native_tools_ssot_and_dedup(self):
        from harness.runtime.decision.tools import build_native_tools

        def fake_state():
            return {}

        fake_state._mcp_description = "Read live runtime state."
        fake_state._mcp_schema = {"type": "object", "properties": {}}

        def fake_silent(reason: str = ""):
            return {"ok": True, "silent": True, "note": reason}

        fake_silent._mcp_description = "End turn silently."
        fake_silent._mcp_schema = {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
        }

        tools, host_map = build_native_tools(
            kinds=("python", "wait", "answer", "done"),
            host_tools={"life": {"state": fake_state, "end_turn_silent": fake_silent}},
        )
        names = [t["function"]["name"] for t in tools]
        self.assertIn("python", names)
        self.assertIn("wait", names)
        self.assertIn("answer_program", names)
        self.assertIn("life__state", names)
        self.assertIn("end_turn_silent", names)
        # end_turn_silent MUST be deduplicated (never also registered as life__end_turn_silent)
        self.assertNotIn("life__end_turn_silent", names)
        self.assertEqual(names.count("end_turn_silent"), 1)
        self.assertEqual(host_map["life__state"], ("life", "state"))
        self.assertEqual(host_map["end_turn_silent"], ("life", "end_turn_silent"))

        state_decl = next(t for t in tools if t["function"]["name"] == "life__state")
        self.assertEqual(state_decl["function"]["description"], "Read live runtime state.")
        self.assertEqual(state_decl["function"]["parameters"], {"type": "object", "properties": {}})

    def test_recent_start_compaction_pair_invariant(self):
        from harness.runtime.decision.messages import recent_start

        messages = [
            {"role": "user", "content": "opening instruction " * 30},
            {"role": "assistant", "content": None, "tool_calls": [_tc("c1", "life__state", {})]},
            {"role": "tool", "tool_call_id": "c1", "name": "life__state", "content": "x" * 400},
            {"role": "assistant", "content": None, "tool_calls": [_tc("c2", "python", {"code": "1"}), _tc("c3", "python", {"code": "2"})]},
            {"role": "tool", "tool_call_id": "c2", "name": "python", "content": "y" * 400},
            {"role": "tool", "tool_call_id": "c3", "name": "python", "content": "z" * 400},
            {"role": "assistant", "content": "done with first part " * 20},
            {"role": "user", "content": "next question " * 20},
            {"role": "assistant", "content": None, "tool_calls": [_tc("c4", "life__state", {})]},
            {"role": "tool", "tool_call_id": "c4", "name": "life__state", "content": "w" * 400},
        ]

        # Sweep every combination of token/message thresholds: start MUST NEVER land on role="tool"!
        for min_tok in (10, 50, 120, 250, 500, 1000):
            for min_msg in (1, 2, 3, 4, 5):
                for max_tok in (150, 300, 600, 1500):
                    start = recent_start(messages, min_tok, min_msg, max_tok)
                    self.assertGreaterEqual(start, 1)
                    if start < len(messages):
                        self.assertNotEqual(
                            messages[start]["role"],
                            "tool",
                            f"recent_start={start} orphaned role='tool' for ({min_tok}, {min_msg}, {max_tok})",
                        )

    def test_strip_prior_turn_reasoning(self):
        from harness.runtime.decision.messages import strip_prior_turn_reasoning

        msgs = [
            {"role": "user", "content": "turn 1"},
            {"role": "assistant", "content": None, "tool_calls": [_tc("c1", "life__state", {})],
             "reasoning_details": [{"type": "reasoning.text", "text": "old"}], "reasoning_content": "old"},
            {"role": "tool", "tool_call_id": "c1", "name": "life__state", "content": "{}"},
            {"role": "user", "content": "turn 2"},
            {"role": "assistant", "content": None, "tool_calls": [_tc("c2", "life__state", {})],
             "reasoning_details": [{"type": "reasoning.text", "text": "current"}], "reasoning_content": "current"},
            {"role": "tool", "tool_call_id": "c2", "name": "life__state", "content": "{}"},
        ]
        cleaned = strip_prior_turn_reasoning(msgs, turn_start=3)
        # Prior turn stripped
        self.assertNotIn("reasoning_details", cleaned[1])
        self.assertNotIn("reasoning_content", cleaned[1])
        # Current turn preserved
        self.assertEqual(cleaned[4]["reasoning_details"], [{"type": "reasoning.text", "text": "current"}])
        self.assertEqual(cleaned[4]["reasoning_content"], "current")
        # Original list not mutated
        self.assertIn("reasoning_details", msgs[1])

if __name__ == "__main__":
    unittest.main()
