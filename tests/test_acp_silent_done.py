"""Regression & contract tests for unified silent `<done>` / `end_turn_silent` handling
across core protocol helpers, AcpConversationRun, and Session."""
from concurrent.futures import Future
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import threading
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
    def _run_acp_script(self, script_fn, *, host_tools: dict | None = None):
        from harness_external_agents.conversation import AcpConversationRun

        with tempfile.TemporaryDirectory() as tmp:
            live_events = []
            done_events = []
            trace_rows = []

            class _FakePeer:
                def request(self, method, params):
                    fut = Future()
                    if method == "session/prompt":
                        script_fn(run)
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
            if host_tools:
                run.host_tools = host_tools
            run._shared_peer = _FakeShared()
            run._session_id = "sess-1"
            run.on_live = lambda kind, piece: live_events.append((kind, piece))
            run.on_turn_done = lambda reason, payload: done_events.append((reason, payload))
            run.trace.subscribe(trace_rows.append)

            run._run_turn("What happened: world.ready", ())
            return live_events, done_events, trace_rows, list(run.messages)

    def _run_acp_turn(self, chunks: list[str]):
        def _script(run):
            for piece in chunks:
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": piece},
                })

        return self._run_acp_script(_script)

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

    def test_mid_turn_end_turn_silent_clears_on_resumed_non_host_tool(self):
        def _script(run):
            # Initial intermediate wait calls end_turn_silent + suppressed wrap-up text.
            run._end_turn_silent("waiting")
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-silent",
                "title": "mcp__harness-host__end_turn_silent",
                "status": "completed",
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Waiting silently..."},
            })
            # Later inside the same session/prompt, agent wakes up and runs a real tool.
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-cmd-1",
                "title": "run_command",
                "kind": "execute",
                "rawInput": {"command": "echo hi"},
                "status": "in_progress",
            })
            run.on_acp_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-cmd-1",
                "status": "completed",
                "rawOutput": {"exitCode": 0, "stdout": "hi"},
            })
            # Commentary before second tool, then final visible reply.
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Checking final status..."},
            })
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-cmd-2",
                "title": "run_command",
                "kind": "execute",
                "rawInput": {"command": "echo done"},
                "status": "completed",
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "All done."},
            })

        live, done, trace, messages = self._run_acp_script(_script)
        streamed = "".join(p for k, p in live if k == "text")
        self.assertNotIn("Waiting silently...", streamed)
        self.assertIn("Checking final status...", streamed)
        self.assertIn("All done.", streamed)

        commentary_rows = [r for r in trace if r.get("event") == "commentary"]
        self.assertEqual([r["text"] for r in commentary_rows], ["Checking final status..."])

        msg_rows = [r for r in trace if r.get("event") == "agent_message"]
        self.assertEqual(len(msg_rows), 1)
        self.assertEqual(msg_rows[0]["text"], "All done.")
        self.assertEqual([r for r in trace if r.get("event") == "done"], [])

        self.assertEqual(len(done), 1)
        self.assertEqual(done[0][0], "reply")
        self.assertNotIn("Waiting silently...", done[0][1])
        self.assertIn("All done.", done[0][1])
        self.assertNotIn("Waiting silently...", messages[-1]["content"])

        # Raw model_reply trace preserves full observation fidelity including suppressed wrap-up.
        model_replies = [r for r in trace if r.get("event") == "model_reply"]
        self.assertEqual(len(model_replies), 1)
        self.assertIn("Waiting silently...", model_replies[0]["text"])
        self.assertIn("All done.", model_replies[0]["text"])

    def test_mid_turn_end_turn_silent_clears_on_resumed_host_tool(self):
        from harness_external_agents.tool_bridge import HostToolServer

        remembered = []

        def _remember(key: str, text: str):
            remembered.append((key, text))
            return {"ok": True}

        def _script(run):
            server = HostToolServer(
                run._merged_tools(),
                on_start=run._on_host_tool_start,
                on_call=run._on_host_tool_call,
            )
            try:
                res1 = server.invoke("end_turn_silent", {"reason": "waiting"})
                self.assertTrue(res1["ok"])
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Pausing silently..."},
                })
                res2 = server.invoke("life__remember", {"key": "status", "text": "resumed"})
                self.assertTrue(res2["ok"])
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Resumed and saved."},
                })
            finally:
                server.close()

        live, done, trace, _ = self._run_acp_script(_script, host_tools={"life": {"remember": _remember}})
        self.assertEqual(remembered, [("status", "resumed")])
        streamed = "".join(p for k, p in live if k == "text")
        self.assertEqual(streamed, "Resumed and saved.")
        self.assertEqual(done, [("reply", "Resumed and saved.")])
        self.assertEqual([r for r in trace if r.get("event") == "done"], [])
        msg_rows = [r for r in trace if r.get("event") == "agent_message"]
        self.assertEqual([r["text"] for r in msg_rows], ["Resumed and saved."])

    def test_mid_turn_end_turn_silent_clears_on_toolless_wakeup_new_message_id(self):
        def _script(run):
            run._end_turn_silent("waiting")
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m1",
                "content": {"type": "text", "text": "Waiting silently..."},
            })
            # Tool-less wakeup emits a new assistant message with a distinct messageId.
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m2",
                "content": {"type": "text", "text": "Task finished!"},
            })

        live, done, trace, _ = self._run_acp_script(_script)
        self.assertEqual("".join(p for k, p in live if k == "text"), "Task finished!")
        self.assertEqual(done, [("reply", "Task finished!")])
        self.assertEqual([r for r in trace if r.get("event") == "done"], [])
        self.assertEqual([r["text"] for r in trace if r.get("event") == "agent_message"], ["Task finished!"])

    def test_mid_turn_end_turn_silent_clears_on_toolless_wakeup_after_thought(self):
        def _script(run):
            run._end_turn_silent("waiting")
            # Pre-wrap-up thought before suppressed text must NOT unlock silence.
            run.on_acp_update({
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "Staying quiet now."},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Waiting silently..."},
            })
            # Wakeup resumes with a new thought followed by visible text (no messageId).
            run.on_acp_update({
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "Timer fired; reporting result."},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Wakeup complete."},
            })

        live, done, trace, _ = self._run_acp_script(_script)
        self.assertEqual("".join(p for k, p in live if k == "text"), "Wakeup complete.")
        self.assertEqual(done, [("reply", "Wakeup complete.")])
        self.assertEqual([r for r in trace if r.get("event") == "done"], [])
        self.assertEqual([r["text"] for r in trace if r.get("event") == "agent_message"], ["Wakeup complete."])

    def test_genuine_final_end_turn_silent_with_wrapup_and_telemetry_stays_silent(self):
        def _script(run):
            run._end_turn_silent("quiet")
            # Suppressed ACP tool_call / tool_call_update telemetry for end_turn_silent itself.
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-silent-1",
                "title": "mcp__harness-host__end_turn_silent",
                "status": "in_progress",
            })
            run.on_acp_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-silent-1",
                "status": "completed",
            })
            # Brief thought before single post-tool wrap-up still stays silent.
            run.on_acp_update({
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "Done silently."},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m-wrap",
                "content": {"type": "text", "text": "Silent wrap-up."},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m-wrap",
                "content": {"type": "text", "text": " Still same wrap-up."},
            })

        live, done, trace, messages = self._run_acp_script(_script)
        self.assertEqual([ev for ev in live if ev[0] == "text"], [])
        self.assertEqual(done, [("done", None)])
        self.assertEqual([r for r in trace if r.get("event") == "agent_message"], [])
        done_rows = [r for r in trace if r.get("event") == "done"]
        self.assertEqual(len(done_rows), 1)
        self.assertEqual(done_rows[0]["note"], "quiet")
        self.assertEqual(messages[-1]["content"], "[silent: quiet]")

    def test_parallel_host_tool_batch_preserves_silent_on_ok_and_clears_on_failure(self):
        from harness_external_agents.tool_bridge import HostToolServer

        # Case 1: sibling host tool starts BEFORE end_turn_silent and completes AFTER with ok=True -> stays silent.
        started_ok = threading.Event()
        release_ok = threading.Event()

        def _slow_remember(key: str, text: str):
            started_ok.set()
            release_ok.wait(timeout=5.0)
            return {"ok": True}

        def _script_ok(run):
            server = HostToolServer(
                run._merged_tools(),
                on_start=run._on_host_tool_start,
                on_call=run._on_host_tool_call,
            )
            try:
                t = threading.Thread(
                    target=server.invoke,
                    args=("life__remember", {"key": "k", "text": "v"}),
                )
                t.start()
                self.assertTrue(started_ok.wait(timeout=5.0))
                server.invoke("end_turn_silent", {"reason": "batch quiet"})
                release_ok.set()
                t.join(timeout=5.0)
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Done silently."},
                })
            finally:
                release_ok.set()
                server.close()

        live, done, trace, _ = self._run_acp_script(_script_ok, host_tools={"life": {"remember": _slow_remember}})
        self.assertEqual([ev for ev in live if ev[0] == "text"], [])
        self.assertEqual(done, [("done", None)])
        self.assertEqual([r for r in trace if r.get("event") == "agent_message"], [])
        self.assertEqual([r["note"] for r in trace if r.get("event") == "done"], ["batch quiet"])

        # Case 2: sibling host tool starts BEFORE end_turn_silent and finishes AFTER with ok=False -> clears silent.
        started_err = threading.Event()
        release_err = threading.Event()

        def _failing_remember(key: str, text: str):
            started_err.set()
            release_err.wait(timeout=5.0)
            raise RuntimeError("disk full")

        def _script_fail(run):
            server = HostToolServer(
                run._merged_tools(),
                on_start=run._on_host_tool_start,
                on_call=run._on_host_tool_call,
            )
            try:
                t = threading.Thread(
                    target=server.invoke,
                    args=("life__remember", {"key": "k", "text": "v"}),
                )
                t.start()
                self.assertTrue(started_err.wait(timeout=5.0))
                server.invoke("end_turn_silent", {"reason": "batch quiet"})
                release_err.set()
                t.join(timeout=5.0)
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Memory save failed: disk full."},
                })
            finally:
                release_err.set()
                server.close()

        live_f, done_f, trace_f, _ = self._run_acp_script(
            _script_fail, host_tools={"life": {"remember": _failing_remember}}
        )
        self.assertEqual("".join(p for k, p in live_f if k == "text"), "Memory save failed: disk full.")
        self.assertEqual(done_f, [("reply", "Memory save failed: disk full.")])
        self.assertEqual([r for r in trace_f if r.get("event") == "done"], [])

    def test_multi_wakeup_silent_then_resume_then_final_silent(self):
        def _script(run):
            # Wave 1: intermediate silent wait.
            run._end_turn_silent("wait 1")
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Waiting for background task..."},
            })
            # Wave 2: wakes up, runs a non-host tool (clears _silent_note).
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-check",
                "title": "run_command",
                "kind": "execute",
                "rawInput": {"command": "git status"},
                "status": "completed",
            })
            # Wave 3: decides nothing needs user attention and calls end_turn_silent again.
            run._end_turn_silent("final quiet")
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Nothing to report."},
            })

        live, done, trace, messages = self._run_acp_script(_script)
        self.assertEqual([ev for ev in live if ev[0] == "text"], [])
        self.assertEqual(done, [("done", None)])
        self.assertEqual([r for r in trace if r.get("event") == "agent_message"], [])
        done_rows = [r for r in trace if r.get("event") == "done"]
        self.assertEqual(len(done_rows), 1)
        self.assertEqual(done_rows[0]["note"], "final quiet")
        self.assertEqual(messages[-1]["content"], "[silent: final quiet]")

    def test_parallel_non_host_acp_tool_completion_vs_failure_and_resumed_done_tag(self):
        # 1) Pre-existing parallel non-host ACP tool finishing with status="completed" keeps silent.
        def _script_parallel_ok(run):
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-bg-ok",
                "title": "run_command",
                "kind": "execute",
                "rawInput": {"command": "sleep 1"},
                "status": "in_progress",
            })
            run._end_turn_silent("bg quiet")
            run.on_acp_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-bg-ok",
                "status": "completed",
                "rawOutput": {"exitCode": 0, "stdout": "ok"},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Silent wrap-up."},
            })

        live, done, trace, _ = self._run_acp_script(_script_parallel_ok)
        self.assertEqual([ev for ev in live if ev[0] == "text"], [])
        self.assertEqual(done, [("done", None)])
        self.assertEqual([r["note"] for r in trace if r.get("event") == "done"], ["bg quiet"])

        # 2) Pre-existing parallel non-host ACP tool finishing with status="failed" clears silent.
        def _script_parallel_fail(run):
            run.on_acp_update({
                "sessionUpdate": "tool_call",
                "toolCallId": "tc-bg-fail",
                "title": "run_command",
                "kind": "execute",
                "rawInput": {"command": "false"},
                "status": "in_progress",
            })
            run._end_turn_silent("bg quiet")
            run.on_acp_update({
                "sessionUpdate": "tool_call_update",
                "toolCallId": "tc-bg-fail",
                "status": "failed",
                "rawOutput": {"exitCode": 1, "stderr": "boom"},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Background command failed."},
            })

        live_f, done_f, trace_f, _ = self._run_acp_script(_script_parallel_fail)
        self.assertEqual("".join(p for k, p in live_f if k == "text"), "Background command failed.")
        self.assertEqual(done_f, [("reply", "Background command failed.")])
        self.assertEqual([r for r in trace_f if r.get("event") == "done"], [])

        # 3) Resumed tool-less wave emitting `<done>still quiet</done>` still stays silent without live leak.
        def _script_resumed_done_tag(run):
            run._end_turn_silent("wait 1")
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m1",
                "content": {"type": "text", "text": "Waiting silently..."},
            })
            run.on_acp_update({
                "sessionUpdate": "agent_message_chunk",
                "messageId": "m2",
                "content": {"type": "text", "text": "<done>still quiet</done>"},
            })

        live_d, done_d, trace_d, _ = self._run_acp_script(_script_resumed_done_tag)
        self.assertEqual([ev for ev in live_d if ev[0] == "text"], [])
        self.assertEqual(done_d, [("done", None)])
        self.assertEqual([r["note"] for r in trace_d if r.get("event") == "done"], ["still quiet"])

        # 4) Explicit `life__send` completing after `end_turn_silent` in a parallel batch clears silent.
        from harness_external_agents.tool_bridge import HostToolServer

        sent = []
        started_send = threading.Event()
        release_send = threading.Event()

        def _send(text: str):
            started_send.set()
            release_send.wait(timeout=5.0)
            sent.append(text)
            return {"ok": True}

        def _script_send(run):
            # Also verify HostToolServer backward compatibility when `on_start` is omitted.
            compat = HostToolServer(run._merged_tools(), on_call=run._on_host_tool_call)
            compat.close()
            server = HostToolServer(
                run._merged_tools(),
                on_start=run._on_host_tool_start,
                on_call=run._on_host_tool_call,
            )
            try:
                t = threading.Thread(target=server.invoke, args=("life__send", {"text": "ping"}))
                t.start()
                self.assertTrue(started_send.wait(timeout=5.0))
                server.invoke("end_turn_silent", {"reason": "quiet"})
                release_send.set()
                t.join(timeout=5.0)
                run.on_acp_update({
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Follow-up after send."},
                })
            finally:
                release_send.set()
                server.close()

        live_s, done_s, trace_s, _ = self._run_acp_script(_script_send, host_tools={"life": {"send": _send}})
        self.assertEqual(sent, ["ping"])
        self.assertEqual("".join(p for k, p in live_s if k == "text"), "Follow-up after send.")
        self.assertEqual(done_s, [("reply", "Follow-up after send.")])
        self.assertEqual([r for r in trace_s if r.get("event") == "done"], [])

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
                try:
                    sess = Session(ident, None, session="main", chats=chats)
                    sess._on_trace({"event": "agent_message", "text": "<done>quiet check</done>"})
                    records = chats.read("main")
                    self.assertEqual([r for r in records if r.get("event") == "reply"], [])
                    done_rows = [r for r in records if r.get("event") == "done"]
                    self.assertEqual(len(done_rows), 1)
                    self.assertEqual(done_rows[0]["note"], "quiet check")
                finally:
                    chats.close()
            finally:
                if prev is None:
                    os.environ.pop("HARNESS_HOME", None)
                else:
                    os.environ["HARNESS_HOME"] = prev


if __name__ == "__main__":
    unittest.main()
