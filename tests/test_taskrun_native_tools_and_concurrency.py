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
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


class _ScriptedNativeChat:
    """Minimal scripted ChatModel returning structured `ChatReply`-compatible replies."""

    model = "scripted-native-test"
    backend = "openrouter"

    def __init__(self, replies, *, uses_native_tools: bool = True):
        self._replies = list(replies)
        self.uses_native_tools = uses_native_tools
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        self.calls.append({
            "system": system,
            "messages": json.loads(json.dumps(messages, default=str)),
            "tools": json.loads(json.dumps(options.get("tools"), default=str)) if options.get("tools") is not None else None,
        })
        item = self._replies.pop(0) if self._replies else {"text": "done"}
        if isinstance(item, str):
            item = {"text": item}
        return SimpleNamespace(
            text=item.get("text", ""),
            reasoning=item.get("reasoning", ""),
            reasoning_details=item.get("reasoning_details", []),
            tool_calls=item.get("tool_calls", []),
            usage={
                "input_tokens": 50,
                "output_tokens": 20,
                "cost_usd": 0.0,
                "finish_reason": "tool_calls" if item.get("tool_calls") else "stop",
            },
            response_id=None,
            seconds=0.01,
        )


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

    def test_host_tools_zero_kernel_startup_parallel_and_silent_followup(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat([
            # Turn 1, Call 1: parallel host tool calls (`life__state` + `life__remember`) with reasoning_details
            {
                "text": "",
                "reasoning": "check state and remember",
                "reasoning_details": [{"type": "reasoning.text", "text": "check state and remember"}],
                "tool_calls": [
                    _tc("call_1", "life__state", {}),
                    _tc("call_2", "life__remember", {"key": "style", "text": "concise", "scope": "global"}),
                ],
            },
            # Turn 1, Call 2: end_turn_silent (1-call silent exit)
            {
                "text": "",
                "reasoning": "nothing to tell user",
                "reasoning_details": [{"type": "reasoning.text", "text": "nothing to tell user"}],
                "tool_calls": [
                    _tc("call_3", "end_turn_silent", {"reason": "quiet startup check"}),
                ],
            },
            # Turn 2, Call 1: user follow-up reply in plain prose
            {"text": "Hello! Ready to help."},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat

            # Turn 1: silent wake with parallel host tool calls
            res1 = session.turn("Quiet check.")
            self.assertIsNone(res1)

            # 0ms Python kernel startup: pure life__* + end_turn_silent NEVER booted the kernel!
            self.assertIsNone(session._task_run.kernel)

            # Turn 1 had exactly 2 calls; Call 2 received paired role="tool" + intra-turn reasoning_details
            self.assertEqual(len(chat.calls), 2)
            self.assertIsNotNone(chat.calls[0]["tools"])
            tool_names = [t["function"]["name"] for t in chat.calls[0]["tools"]]
            self.assertIn("life__state", tool_names)
            self.assertIn("life__remember", tool_names)
            self.assertIn("end_turn_silent", tool_names)

            msgs_call2 = chat.calls[1]["messages"]
            asst_call1 = [m for m in msgs_call2 if m["role"] == "assistant"][-1]
            self.assertEqual(asst_call1.get("reasoning_details"), [{"type": "reasoning.text", "text": "check state and remember"}])
            tool_msgs = [m for m in msgs_call2 if m["role"] == "tool"]
            self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["call_1", "call_2"])
            self.assertIn("proactive_mode", tool_msgs[0]["content"])
            self.assertIn('"revision": 1', tool_msgs[1]["content"])

            # Turn 2: follow-up turn MUST have paired role="tool" for call_3 (end_turn_silent)
            # AND MUST have stripped Turn 1's prior reasoning_details!
            res2 = session.turn("Hi there!")
            self.assertEqual(res2, "Hello! Ready to help.")
            self.assertEqual(len(chat.calls), 3)
            msgs_turn2 = chat.calls[2]["messages"]

            # Verify call_3 (end_turn_silent) has its paired role="tool" message
            tool_ids_turn2 = [m["tool_call_id"] for m in msgs_turn2 if m["role"] == "tool"]
            self.assertEqual(tool_ids_turn2, ["call_1", "call_2", "call_3"])

            # Verify prior-turn reasoning_details were stripped on Turn 2
            prior_assts = [m for m in msgs_turn2 if m["role"] == "assistant"]
            self.assertEqual(len(prior_assts), 2)
            for m in prior_assts:
                self.assertNotIn("reasoning_details", m)
                self.assertNotIn("reasoning_content", m)
        finally:
            life.close()

    def test_think_while_act_async_python_decide_and_wait(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat([
            # Call 1: launch a Python unit that takes > grace (0.05s) and calls decide("proceed?")
            {
                "text": "",
                "tool_calls": [
                    _tc("call_py", "python", {
                        "code": (
                            "import time\n"
                            "time.sleep(0.15)\n"
                            "ans = decide('proceed?')\n"
                            "print('DECIDED:', ans)\n"
                        )
                    }),
                ],
            },
            # Call 2: model received Immediate Receipt ("still running") while unit is in flight;
            # wait briefly until decide() arrives (or if decide already arrived, answer_program right away)
            {
                "text": "",
                "tool_calls": [
                    _tc("call_wait1", "wait", {"seconds": 3}),
                ],
            },
            # Call 3: answer the live background program's decide() question!
            {
                "text": "",
                "tool_calls": [
                    _tc("call_ans", "answer_program", {"answer": "go"}),
                ],
            },
            # Call 4: wait for background unit to finish
            {
                "text": "",
                "tool_calls": [
                    _tc("call_wait2", "wait", {"seconds": 5}),
                ],
            },
            # Call 5: final answer after receiving unit_end notice with "DECIDED: go"
            {"text": "Background program finished with DECIDED: go."},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            # Force a tiny grace window (0.05s) so the 0.15s Python program definitely triggers Immediate Receipt
            session._ensure_run()
            session._task_run._grace = 0.05

            res = session.turn("Run a concurrent program that asks decide().")
            self.assertEqual(res, "Background program finished with DECIDED: go.")

            # Verify Immediate Receipt was delivered in role="tool" for call_py!
            call2_msgs = chat.calls[1]["messages"]
            py_tool_msg = next(m for m in call2_msgs if m.get("role") == "tool" and m.get("tool_call_id") == "call_py")
            self.assertIn("running", py_tool_msg["content"].lower())

            # Verify decide() question arrived before Call 3
            call3_dump = json.dumps(chat.calls[2]["messages"], ensure_ascii=False)
            self.assertIn("proceed?", call3_dump)

            # Verify final call saw DECIDED: go from the completed background unit!
            final_dump = json.dumps(chat.calls[-1]["messages"], ensure_ascii=False)
            self.assertIn("DECIDED: go", final_dump)
        finally:
            life.close()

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

    def test_tool_calling_text_fallback_unchanged(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat(
            [
                "<python>print('LEGACY_OK', 2 + 2)</python>",
                "Legacy text mode answered 4.",
            ],
            uses_native_tools=False,
        )
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            res = session.turn("Compute 2+2.")
            self.assertEqual(res, "Legacy text mode answered 4.")
            self.assertEqual(len(chat.calls), 2)
            # tools MUST NOT be sent in text mode
            self.assertIsNone(chat.calls[0]["tools"])
            self.assertIn("LEGACY_OK 4", json.dumps(chat.calls[1]["messages"]))
        finally:
            life.close()


class HostToolArgValidationTests(unittest.TestCase):
    """Issue #566 part (1): schema validation before host-tool dispatch.

    A model call with an unexpected field (``value`` instead of ``text`` on
    ``life__remember``) must be rejected with a structured error naming the
    unexpected and valid fields, never a raw Python ``TypeError``.
    """

    def _remember_fn(self):
        def remember(key: str = "", text: str = ""):
            return {"ok": True}

        remember._mcp_description = "Store a memory."
        remember._mcp_schema = {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "text": {"type": "string"},
                "scope": {"type": "string", "enum": ["global", "chat"]},
            },
            "required": ["key", "text"],
            "additionalProperties": False,
        }
        return remember

    def test_unexpected_field_is_structured_error(self):
        from harness.runtime.decision.tools import validate_host_tool_args

        problem = validate_host_tool_args(
            self._remember_fn(), {"key": "ma_waiting_model", "value": "x", "scope": "global"}
        )
        self.assertIsNotNone(problem)
        self.assertEqual(problem["unexpected_fields"], ["value"])
        self.assertEqual(problem["missing_fields"], ["text"])
        self.assertEqual(problem["valid_fields"], ["key", "scope", "text"])
        self.assertNotIn("TypeError", problem["error"])
        self.assertNotIn("unexpected keyword", problem["error"])

    def test_valid_call_passes_and_enum_and_type_are_checked(self):
        from harness.runtime.decision.tools import validate_host_tool_args

        fn = self._remember_fn()
        self.assertIsNone(validate_host_tool_args(fn, {"key": "k", "text": "t"}))
        bad_enum = validate_host_tool_args(fn, {"key": "k", "text": "t", "scope": "everywhere"})
        self.assertIn("scope", bad_enum["invalid_fields"])
        bad_type = validate_host_tool_args(fn, {"key": "k", "text": 3})
        self.assertIn("text", bad_type["invalid_fields"])

    def test_kwargs_tool_without_schema_passes(self):
        from harness.runtime.decision.tools import validate_host_tool_args

        def flexible(**kwargs):
            return {}

        self.assertIsNone(validate_host_tool_args(flexible, {"anything": 1}))

    def test_dispatch_rejects_then_model_corrects_and_saves(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    _tc("call_bad", "life__remember", {"key": "style", "value": "concise", "scope": "global"}),
                ],
            },
            {
                "text": "",
                "tool_calls": [
                    _tc("call_good", "life__remember", {"key": "style", "text": "concise", "scope": "global"}),
                ],
            },
            {"text": "Saved."},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            res = session.turn("Remember my style.")
            self.assertEqual(res, "Saved.")
            self.assertEqual(len(chat.calls), 3)
            tool_msgs = [m for m in chat.calls[1]["messages"] if m["role"] == "tool" and m["tool_call_id"] == "call_bad"]
            self.assertTrue(tool_msgs)
            payload = json.loads(tool_msgs[0]["content"])
            self.assertEqual(payload["unexpected_fields"], ["value"])
            self.assertIn("text", payload["valid_fields"])
            self.assertNotIn("TypeError", tool_msgs[0]["content"])
            self.assertNotIn("unexpected keyword", tool_msgs[0]["content"])
            good_msgs = [m for m in chat.calls[2]["messages"] if m["role"] == "tool" and m["tool_call_id"] == "call_good"]
            self.assertTrue(good_msgs)
            self.assertIn('"style": "concise"', good_msgs[-1]["content"])
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
