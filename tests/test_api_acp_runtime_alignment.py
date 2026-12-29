"""Contract and regression tests for API vs ACP runtime alignment.

Covers:
1. `embodiment="none"` default `turn_grace_seconds=30.0` & `realtime_control=False` (SSOT with workspace).
2. `TaskRun._ambient_status()` gating: non-realtime emits neutral `WHILE_RUNNING_INTERACTIVE`
   (no `after("e1")`, no `expect`, no `reply_pace`), while `realtime_control=True` preserves full
   embodied continuous-control pipelining (`WHILE_RUNNING` + `reply_pace`).
3. Native `python` tool `background=True` (0ms Think-While-Act even with 30s grace) vs default
   synchronous completion (`background=False` waits within 30s grace without `e1` churn).
4. `learning._extract_json_object()` regression for `JSONDecodeError: Extra data` on trailing
   prose or multiple JSON blocks.
5. Prompt SSOT checks (`core.md`, `Session._system_prompt()`, `life.WAKE*`).
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

import helpers  # noqa: F401
from harness.sdk import TaskConfig
from harness.embodiments import KINDS
from harness.runtime.decision import loop as decisions
from harness.runtime.decision.tools import build_native_tools
from harness.runtime.execution.noenv import NoEnvironment
from harness.runtime.task.run import TaskRun


def _tc(call_id: str, name: str, args: dict) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


class _FakeNativeChat:
    """Minimal scripted chat backend exercising native OpenAI tool_calls in TaskRun."""

    model = "fake-native-api"
    backend = "openrouter"
    uses_native_tools = True

    def __init__(self, script):
        self._script = list(script)
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        snap = {
            "system": system,
            "messages": json.loads(json.dumps(messages, default=str)),
            "tools": options.get("tools"),
        }
        self.calls.append(snap)
        item = self._script.pop(0) if self._script else {"text": "done"}
        if callable(item):
            item = item(snap)
        if isinstance(item, str):
            item = {"text": item}
        return SimpleNamespace(
            text=item.get("text", ""),
            reasoning="",
            reasoning_details=[],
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


def _make_run(tmp: Path, *, purpose: str = "optional", grace: float = 30.0,
              realtime_control=None, chat=None) -> TaskRun:
    runtime = {
        "purpose": purpose,
        "reflex_method": "optional" if purpose == "optional" else "required",
        "turn_grace_seconds": grace,
        "lazy_kernel": True,
        "verifier": False,
        "isolation": False,
        "skills": [],
    }
    if realtime_control is not None:
        runtime["realtime_control"] = realtime_control
    cfg = TaskConfig(
        path=tmp / "chat.toml",
        task="chat",
        seeds=[0],
        embodiment="none",
        system_prompt="",
        base_prompt="",
        main={"model": "fake-native-api"},
        verifier={},
        runtime=runtime,
        environment={"endpoint": "http://127.0.0.1:1"},
        max_model_calls=12,
        max_wall_seconds=60,
    )
    return TaskRun(
        cfg, 0, tmp,
        chat=chat or _FakeNativeChat([]),
        environment=NoEnvironment(),
        interactive=True,
        confirmation="never",
        instruction="",
    )


class ApiAcpRuntimeAlignmentTests(unittest.TestCase):
    def test_none_embodiment_defaults_match_workspace_ssot(self):
        none_kind = KINDS["none"]
        rt = (none_kind.agent or {}).get("runtime") or {}
        self.assertEqual(rt.get("purpose"), "optional")
        self.assertEqual(rt.get("reflex_method"), "optional")
        self.assertEqual(rt.get("turn_grace_seconds"), 30.0)

        tools, _ = build_native_tools(kinds=("python", "wait", "answer_program"))
        py_tool = next(t for t in tools if t["function"]["name"] == "python")
        props = py_tool["function"]["parameters"]["properties"]
        self.assertIn("background", props)
        self.assertEqual(props["background"]["type"], "boolean")

    def test_ambient_status_gates_embodied_pipelining_by_realtime_control(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            dummy_loop = SimpleNamespace(post_calls=0)
            # Non-realtime (Ghost Bot / workspace): no after("e1"), no reply_pace, no Units running spam
            non_rt = _make_run(tmp / "non_rt", purpose="optional", grace=30.0)
            non_rt.summary = {"model_calls": 0}
            self.assertFalse(non_rt._realtime_control)
            non_rt._units = {"e1": {"name": "program 1", "kind": "program", "cell": "c1", "started": time.monotonic()}}
            non_rt._reply_pace = (8.0, 8.0)
            ambient = non_rt._ambient(dummy_loop)["text"]
            self.assertIn("Background work is still running (e1)", ambient)
            self.assertNotIn('after("e1")', ambient)
            self.assertNotIn("Write the program for what comes after it", ambient)
            self.assertNotIn("Your last reply took", ambient)
            self.assertNotIn("Units running:", ambient)

            # Realtime embodied control (purpose="required"): preserves WHILE_RUNNING + reply_pace 100%
            rt = _make_run(tmp / "rt", purpose="required", grace=2.0)
            rt.summary = {"model_calls": 0}
            self.assertTrue(rt._realtime_control)
            rt._units = {"e1": {"name": "program 1", "kind": "program", "cell": "c1", "started": time.monotonic()}}
            rt._reply_pace = (8.0, 8.0)
            rt_ambient = rt._ambient(dummy_loop)["text"]
            self.assertIn('after("e1")', rt_ambient)
            self.assertIn("Units running:", rt_ambient)
            self.assertIn("Your last reply took", rt_ambient)

            # Explicit override validation
            with self.assertRaises(ValueError):
                _make_run(tmp / "bad", realtime_control="yes")

    def test_native_python_sync_default_and_explicit_background_concurrency(self):
        import os
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        with tempfile.TemporaryDirectory() as td:
            old_data = os.environ.get("HARNESS_DATA")
            os.environ["HARNESS_DATA"] = td
            try:
                seen_tool_results: list[str] = []

                def step2(req):
                    for m in req["messages"]:
                        if m.get("role") == "tool":
                            seen_tool_results.append(str(m.get("content") or ""))
                    joined = json.dumps(req["messages"], ensure_ascii=False)
                    self.assertNotIn('after("e1")', joined)
                    self.assertNotIn("Your last reply took", joined)
                    return {"text": "", "tool_calls": [_tc("tc_wait", "wait", {"seconds": 5})]}

                def step3(req):
                    return {
                        "text": "",
                        "tool_calls": [_tc(
                            "tc_sync",
                            "python",
                            {"code": "import time; time.sleep(0.25); print('SYNC_OK')"},
                        )],
                    }

                def step4(req):
                    for m in req["messages"]:
                        if m.get("role") == "tool" and m.get("tool_call_id") == "tc_sync":
                            seen_tool_results.append(str(m.get("content") or ""))
                    return {"text": "All finished cleanly."}

                chat = _FakeNativeChat([
                    # Step 1: explicit background=True with 0.6s sleep -> immediate receipt despite 30s grace!
                    {
                        "text": "",
                        "tool_calls": [_tc(
                            "tc_bg",
                            "python",
                            {"code": "import time; time.sleep(0.6); print('BG_OK')", "background": True},
                        )],
                    },
                    step2,
                    step3,
                    step4,
                ])
                life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
                life.start()
                try:
                    session = life._session("main")
                    session.chat = chat
                    session._ensure_run()
                    # Verify default grace is 30s and realtime_control is False for Ghost Bot
                    self.assertEqual(session._task_run._grace, 30.0)
                    self.assertFalse(session._task_run._realtime_control)

                    bg_returned_at = []
                    orig_complete = chat.complete

                    def timed_complete(*args, **kwargs):
                        if len(chat.calls) == 1:
                            bg_returned_at.append(time.monotonic())
                        return orig_complete(*args, **kwargs)

                    chat.complete = timed_complete
                    t0 = time.monotonic()
                    res = session.turn("Run a background task then a sync task.")
                    self.assertEqual(res, "All finished cleanly.")
                finally:
                    life.close()

                self.assertEqual(len(chat.calls), 4)
                # Background receipt arrived fast (well before 30s grace; even faster than full sync wait)
                self.assertTrue(bg_returned_at and (bg_returned_at[0] - t0) < 3.0)
                self.assertTrue(any("Running in background (" in r for r in seen_tool_results), seen_tool_results)
                self.assertTrue(any("SYNC_OK" in r for r in seen_tool_results), seen_tool_results)
                self.assertFalse(any("Program 1 is still running" in r for r in seen_tool_results))
            finally:
                if old_data is None:
                    os.environ.pop("HARNESS_DATA", None)
                else:
                    os.environ["HARNESS_DATA"] = old_data

    def test_learning_extract_json_object_handles_extra_data_and_fences(self):
        from harness_agent.memory.learning import _extract_json_object

        # Two JSON objects back-to-back (previously crashed with JSONDecodeError: Extra data)
        two_blocks = '{"propose": "memory", "key": "k1", "text": "v1"}\n{"propose": "nothing"}'
        self.assertEqual(_extract_json_object(two_blocks), {"propose": "memory", "key": "k1", "text": "v1"})

        # Valid JSON followed by trailing note containing braces (exact Extra data repro)
        trailing = '```json\n{"memory": {"key": "stack", "text": "Python"}}\n```\nNote: skipped {unused} field.'
        self.assertEqual(_extract_json_object(trailing), {"memory": {"key": "stack", "text": "Python"}})

        # Prefix brace garbage before real JSON object
        prefixed = 'Thought: {not valid json}\n{"propose": "nothing"}'
        self.assertEqual(_extract_json_object(prefixed), {"propose": "nothing"})

        # Empty / plain text fallback
        self.assertEqual(_extract_json_object("No proposal needed."), {"propose": "nothing"})
        self.assertEqual(_extract_json_object(""), {"propose": "nothing"})

    def test_prompts_enforce_background_and_no_scheduler_leak_ssot(self):
        from harness_agent.runtime import life

        core_md = (Path(__file__).resolve().parents[1] / "src" / "harness" / "builtin" / "prompts" / "core" / "core.md").read_text(encoding="utf-8")
        self.assertIn("background=true", core_md)
        self.assertIn("never expose internal scheduler IDs", core_md)
        self.assertIn("internal debugging monologues", life.WAKE)
        self.assertIn("internal debugging monologues", life.WAKE_NATIVE)


if __name__ == "__main__":
    unittest.main()
