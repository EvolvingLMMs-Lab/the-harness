"""Regression tests for host-tool argument schema validation and dropped-call surfacing (#566)."""
from __future__ import annotations

import json
import threading
import unittest
from types import SimpleNamespace

from harness.runtime.decision.tools import validate_tool_arguments
from harness.runtime.task.run import TaskRun


class _FakeTrace:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def emit(self, kind: str, **payload) -> None:
        self.events.append((kind, payload))


def _make_stub_run(host_tools: dict) -> TaskRun:
    run = TaskRun.__new__(TaskRun)
    run._condition = threading.Condition()
    run._interrupt = False
    run._silent_done_note = None
    run.trace = _FakeTrace()
    run.summary = {"decisions": {}}
    run.messages = []
    run.host_tools = host_tools
    run._native_host_map = {"life__remember": ("life", "remember")}
    run.reason = None
    run._record = lambda: None
    return run


class HostToolValidationTests(unittest.TestCase):
    def test_validate_tool_arguments_rejects_unexpected_fields(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "op": {"type": "string"},
                "key": {"type": "string"},
                "text": {"type": "string"},
                "scope": {"type": "string"},
            },
            "required": ["op"],
            "additionalProperties": False,
        }
        err = validate_tool_arguments(
            "life__remember",
            {"op": "save", "key": "k", "value": "wrong-key"},
            schema,
        )
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("'value'", err["error"])
        self.assertEqual(err["unexpected_fields"], ["value"])
        self.assertEqual(err["valid_fields"], ["key", "op", "scope", "text"])

    def test_validate_tool_arguments_rejects_missing_required(self) -> None:
        schema = {
            "type": "object",
            "properties": {"op": {"type": "string"}, "text": {"type": "string"}},
            "required": ["op"],
            "additionalProperties": False,
        }
        err = validate_tool_arguments("life__remember", {"text": "hello"}, schema)
        self.assertIsNotNone(err)
        assert err is not None
        self.assertEqual(err["missing_fields"], ["op"])
        self.assertIsNone(validate_tool_arguments("life__remember", {"op": "save", "text": "ok"}, schema))

    def test_out_tool_calls_validates_before_dispatch_and_avoids_typeerror(self) -> None:
        called = []

        def remember(op: str = "save", key: str = "", text: str = "") -> dict:
            called.append((op, key, text))
            return {"ok": True}

        remember._mcp_schema = {
            "type": "object",
            "properties": {"op": {"type": "string"}, "key": {"type": "string"}, "text": {"type": "string"}},
            "required": ["op"],
            "additionalProperties": False,
        }
        run = _make_stub_run({"life": {"remember": remember}})
        tool_calls = [
            {
                "id": "call_bad",
                "function": {
                    "name": "life__remember",
                    "arguments": json.dumps({"key": "ma_waiting_model", "value": "x"}),
                },
            }
        ]
        run._out_tool_calls(SimpleNamespace(), tool_calls, SimpleNamespace(direct=False))

        self.assertEqual(called, [])
        self.assertEqual(run.reason, "error")
        self.assertEqual(len(run.messages), 1)
        payload = json.loads(run.messages[0]["content"])
        self.assertIn("unexpected field", payload["error"])
        self.assertNotIn("TypeError", payload["error"])
        self.assertEqual(payload["unexpected_fields"], ["value"])
        self.assertEqual(run.trace.events[0][0], "host_tool")
        self.assertEqual(run.trace.events[0][1]["error_kind"], "invalid_arguments")

    def test_interrupted_batch_surfaces_dropped_host_tool(self) -> None:
        def remember(op: str = "save", text: str = "") -> dict:
            return {"ok": True}

        run = _make_stub_run({"life": {"remember": remember}})
        run._interrupt = True
        tool_calls = [
            {
                "id": "call_drop",
                "function": {
                    "name": "life__remember",
                    "arguments": json.dumps({"op": "save", "text": "important"}),
                },
            }
        ]
        with self.assertRaises(Exception):
            run._out_tool_calls(SimpleNamespace(), tool_calls, SimpleNamespace(direct=False))

        self.assertEqual(run.summary.get("dropped_tools"), ["life__remember"])
        payload = json.loads(run.messages[0]["content"])
        self.assertTrue(payload["dropped"])
        self.assertTrue(
            any(
                kind == "host_tool" and ev.get("dropped") is True and ev.get("error_kind") == "dropped"
                for kind, ev in run.trace.events
            )
        )

    def test_host_tool_request_validates_schema_and_answers_kernel(self) -> None:
        called = []

        def remember(op: str = "save", key: str = "", text: str = "") -> dict:
            called.append((op, key, text))
            return {"ok": True}

        remember._mcp_schema = {
            "type": "object",
            "properties": {"op": {"type": "string"}, "key": {"type": "string"}, "text": {"type": "string"}},
            "required": ["op"],
            "additionalProperties": False,
        }

        answers: list[tuple[object, dict]] = []

        class _FakeKernel:
            def answer(self, identifier: object, reply: dict) -> None:
                answers.append((identifier, reply))

        run = _make_stub_run({"life": {"remember": remember}})
        run.kernel = _FakeKernel()
        run._host_tool_request(
            {
                "id": "req_bad",
                "namespace": "life",
                "name": "remember",
                "args": [],
                "kwargs": {"op": "save", "key": "ma_waiting_model", "value": "wrong"},
            }
        )

        self.assertEqual(called, [])
        self.assertEqual(len(answers), 1)
        identifier, reply = answers[0]
        self.assertEqual(identifier, "req_bad")
        self.assertIn("unexpected field", reply["error"])
        self.assertEqual(reply["unexpected_fields"], ["value"])
        self.assertEqual(reply["valid_fields"], ["key", "op", "text"])
        self.assertEqual(len(run.trace.events), 1)
        kind, payload = run.trace.events[0]
        self.assertEqual(kind, "host_tool")
        self.assertFalse(payload["ok"])
        self.assertFalse(payload["refused"])
        self.assertEqual(payload["error_kind"], "invalid_arguments")


if __name__ == "__main__":
    unittest.main()
