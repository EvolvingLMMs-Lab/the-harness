"""Regression tests for data-less SSE events and streamed annotations preservation."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.core.http import read_sse
from harness.runtime.decision.model import _read_sse


class TestSseDatalessEventsAndAnnotations(unittest.TestCase):
    def test_read_sse_ignores_dataless_events_per_spec(self):
        lines = [
            b"event: ping\n",
            b"\n",
            b": keep-alive\n",
            b'data: {"ok": true}\n',
            b"\n",
        ]
        events = list(read_sse(lines))
        self.assertEqual(events, [(None, "keep-alive"), ("message", '{"ok": true}')])

    def test_model_read_sse_survives_ping_and_empty_data_lines(self):
        chunk = json.dumps({"id": "resp-1", "choices": [{"delta": {"content": "hello"}, "finish_reason": "stop"}]})
        lines = [
            b"event: ping\n",
            b"\n",
            b"data:\n",
            b"\n",
            f"data: {chunk}\n".encode("utf-8"),
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        seen = []
        result = _read_sse(lines, on_text=lambda kind, piece: seen.append((kind, piece)))
        self.assertEqual(result["id"], "resp-1")
        self.assertEqual(result["choices"][0]["message"]["content"], "hello")
        self.assertEqual(result["choices"][0]["finish_reason"], "stop")
        self.assertIn(("text", "hello"), seen)

    def test_model_read_sse_preserves_streamed_annotations(self):
        ann = {"type": "url_citation", "url_citation": {"url": "https://example.com", "title": "Example"}}
        c1 = json.dumps({"id": "resp-2", "choices": [{"delta": {"content": "See ", "annotations": [ann]}}]})
        c2 = json.dumps({"id": "resp-2", "choices": [{"delta": {"content": "ref."}, "finish_reason": "stop"}]})
        lines = [
            f"data: {c1}\n".encode("utf-8"),
            b"\n",
            f"data: {c2}\n".encode("utf-8"),
            b"\n",
            b"data: [DONE]\n",
            b"\n",
        ]
        result = _read_sse(lines)
        msg = result["choices"][0]["message"]
        self.assertEqual(msg["content"], "See ref.")
        self.assertEqual(msg.get("annotations"), [ann])


if __name__ == "__main__":
    unittest.main()
