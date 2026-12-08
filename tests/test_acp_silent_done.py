"""Regression & contract tests for unified silent `<done>` / `end_turn_silent` handling
across core protocol helpers, AcpConversationRun, and Session."""
from concurrent.futures import Future
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import helpers  # noqa: F401
from harness.runtime.decision.protocol import may_be_silent_done_prefix, parse_silent_done


class SilentDoneProtocolTests(unittest.TestCase):
    def test_parse_silent_done_strict_boundaries(self):
        self.assertEqual(
            parse_silent_done("<done>This is the first start; staying quiet.</done>"),
            "This is the first start; staying quiet.",
        )
        self.assertEqual(parse_silent_done("  <DONE>\n  quiet\n</DONE>  "), "quiet")
        self.assertEqual(parse_silent_done("<done></done>"), "no reply needed")
        self.assertEqual(parse_silent_done("```xml\n<done>fenced quiet</done>\n```"), "fenced quiet")

        # Must NEVER swallow visible user-facing replies that mention <done> or have prose outside it.
        self.assertIsNone(parse_silent_done("Nothing to do right now."))
        self.assertIsNone(parse_silent_done("Use <done>note</done> to end silently."))
        self.assertIsNone(parse_silent_done("Done checking.<done>extra</done>"))
        self.assertIsNone(parse_silent_done("<done>quiet</done> Actually, one thing:"))
        self.assertIsNone(parse_silent_done(""))

    def test_streaming_prefix_guard(self):
        for prefix in ("<", "<d", "<do", "<don", "<done", "<done>still typing", "  <DONE>note</done>"):
            self.assertTrue(may_be_silent_done_prefix(prefix), f"expected hold for {prefix!r}")
        for visible in ("Hello", "<div>hi</div>", "<done>x</done> hello", "```python\nprint(1)"):
            self.assertFalse(may_be_silent_done_prefix(visible), f"expected stream for {visible!r}")


class AcpSilentDoneRegressionTests(unittest.TestCase):
    def _run_acp_turn(self, chunks: list[str]):
        from harness_external_agents.conversation import AcpConversationRun

        with tempfile.TemporaryDirectory() as tmp:
            live_events = []
            done_events = []
            trace_rows = []

            class _FakePeer:
                def request(self, method, params):
                    fut = Future()
                    if method == "session/prompt":
                        for piece in chunks:
                            run.on_acp_update({
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": piece},
                            })
                        fut.set_result({"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5}})
                    else:
                        fut.set_result({})
                    return fut

            class _FakeShared:
                capabilities = {}

                def ensure_peer(self):
                    return _FakePeer()

            run = AcpConversationRun(
                config=SimpleNamespace(main={"agent": "claude"}),
                directory=Path(tmp) / "run",
                cwd=Path(tmp),
                argv=["fake-acp"],
                authority="own",
            )
            run._shared_peer = _FakeShared()
            run._session_id = "sess-1"
            run.on_live = lambda kind, piece: live_events.append((kind, piece))
            run.on_turn_done = lambda reason, payload: done_events.append((reason, payload))
            run.trace.subscribe(trace_rows.append)

            run._run_turn("What happened: world.ready", ())
            return live_events, done_events, trace_rows, list(run.messages)

    def test_acp_streamed_done_tag_becomes_silent_done_without_live_leak(self):
        live, done, trace, messages = self._run_acp_turn([
            "<d",
            "one>",
            "This is the first start and no places are connected yet; staying quiet.",
            "</done>",
        ])
        # Zero live text leaked to the UI during streaming.
        self.assertEqual([ev for ev in live if ev[0] == "text"], [])
        # Turn ended silently as "done", NOT "reply".
        self.assertEqual(done, [("done", None)])
        # Trace has a "done" event and ZERO "agent_message" events.
        done_rows = [r for r in trace if r.get("event") == "done"]
        msg_rows = [r for r in trace if r.get("event") == "agent_message"]
        self.assertEqual(len(done_rows), 1)
        self.assertIn("staying quiet", done_rows[0]["note"])
        self.assertEqual(msg_rows, [])
        self.assertTrue(messages[-1]["content"].startswith("[silent: "))

    def test_acp_normal_reply_and_html_prefix_stream_cleanly(self):
        live, done, trace, _ = self._run_acp_turn(["<", "b>", "Hello", "</b>"])
        self.assertEqual("".join(p for k, p in live if k == "text"), "<b>Hello</b>")
        self.assertEqual(done, [("reply", "<b>Hello</b>")])
        self.assertEqual(len([r for r in trace if r.get("event") == "agent_message"]), 1)

    def test_session_on_trace_defense_in_depth_and_wake_prompt_contract(self):
        from harness_agent.places.chats import Chats
        from harness_agent.runtime.life import WAKE
        from harness_agent.runtime.session import Session
        from harness_agent.memory.state import Identity

        self.assertIn("end_turn_silent", WAKE)
        self.assertIn("<done>", WAKE)

        with tempfile.TemporaryDirectory() as tmp:
            prev = os.environ.get("HARNESS_HOME")
            os.environ["HARNESS_HOME"] = tmp
            try:
                ident = Identity("default")
                chats = Chats(ident)
                sess = Session(ident, None, session="main", chats=chats)
                sess._on_trace({"event": "agent_message", "text": "<done>quiet check</done>"})
                records = chats.read("main")
                self.assertEqual([r for r in records if r.get("event") == "reply"], [])
                done_rows = [r for r in records if r.get("event") == "done"]
                self.assertEqual(len(done_rows), 1)
                self.assertEqual(done_rows[0]["note"], "quiet check")
            finally:
                if prev is None:
                    os.environ.pop("HARNESS_HOME", None)
                else:
                    os.environ["HARNESS_HOME"] = prev


if __name__ == "__main__":
    unittest.main()
