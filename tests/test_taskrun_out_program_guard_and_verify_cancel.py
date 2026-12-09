"""Regression tests for TaskRun._out_program action_guard enforcement and native verify cancellation reason."""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision import loop as decisions
from harness.runtime.decision.thoughts import ThoughtCancelled
from harness.runtime.task.run import TaskRun


class _RecordingTrace:
    def __init__(self):
        self.events = []

    def emit(self, kind, **data):
        self.events.append((kind, data))


class TestTaskRunOutProgramGuardAndVerifyCancel(unittest.TestCase):
    def _minimal_run(self):
        run = TaskRun.__new__(TaskRun)
        run.trace = _RecordingTrace()
        run.summary = SimpleNamespace()
        run.config = SimpleNamespace(runtime={"mode": "program"})
        run.chat = SimpleNamespace(uses_native_tools=True)
        run._purpose_required = False
        run.reason = "start"
        run._condition = threading.Condition()
        run._interrupt = False
        run._unanswered = set()
        run._standing = False
        run._outcome = []
        run.cameras = ()
        run.host_tools = {}
        run._native_host_map = {}
        run._native_space_map = {}
        run._silent_done_note = None
        run.result = None
        run._recorded = 0
        run._record = lambda: None
        run._came_to_notes = []
        run._came_to = lambda text: run._came_to_notes.append(text)
        run._local_exec_disabled = lambda: False
        run._approved = lambda code: True
        return run

    def test_out_program_enforces_action_guard_before_kernel(self):
        run = self._minimal_run()
        guard_calls = []

        def _guard(action, detail):
            guard_calls.append((action, detail))
            return {"end": "refused", "reason": "blocked by BT rule"}

        run.action_guard = _guard
        kernel_called = []
        run._ensure_kernel = lambda: kernel_called.append(True) or SimpleNamespace()

        parsed = SimpleNamespace(program="print('should not run')")
        loop = SimpleNamespace(direct=True)
        res = run._out_program(SimpleNamespace(), parsed, loop)

        self.assertIsNone(res)
        self.assertEqual(len(guard_calls), 1)
        self.assertEqual(guard_calls[0][0], "python")
        self.assertEqual(kernel_called, [])
        self.assertEqual(run.reason, "rejected")
        self.assertEqual(run._came_to_notes, ["blocked by BT rule"])
        self.assertTrue(
            any(k == "program_refused" and d.get("reason") == "behavior_tree_stop" for k, d in run.trace.events)
        )

    def test_native_verify_thought_cancelled_sets_valid_decision_reason(self):
        run = self._minimal_run()
        run._verify = lambda claim: (_ for _ in ()).throw(ThoughtCancelled("deadline expired"))

        messages = []
        run.messages = messages
        loop = SimpleNamespace(direct=True)
        tool_calls = [{"id": "call_v1", "function": {"name": "verify", "arguments": '{"claim": "check state"}'}}]
        reply = SimpleNamespace(
            tool_calls=tool_calls,
            text="",
            reasoning="",
            reasoning_details=None,
            raw_message=None,
        )

        run._out_tool_calls(reply, tool_calls, loop)

        self.assertIn(run.reason, decisions.REASONS)
        self.assertEqual(run.reason, "verify")
        self.assertTrue(any(m.get("role") == "tool" and "cancelled" in m.get("content", "").lower() for m in messages))


if __name__ == "__main__":
    unittest.main()
