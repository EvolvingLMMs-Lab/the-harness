"""Opt-in CLI reasoning and chronological ACP thought-segment contracts."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import sys
import time
import threading
import unittest
from unittest.mock import Mock, patch

import helpers  # noqa: F401
from harness import cli, transcript
from harness.core.trace import Trace
from harness.core.episodes import read_records
from harness_external_agents.acp import AcpSession


RECORDS = [
    {"event": "user_message", "text": "Example task"},
    {"event": "thought_segment", "text": "First phase"},
    {"event": "span_start", "id": "tool", "lane": "skill", "name": "check"},
    {"event": "thought_segment", "text": "Second phase"},
    {"event": "model_reply", "text": "Answer one", "reasoning": "First phase Second phase"},
    {"event": "agent_message", "text": "Answer one", "reply_call": 1},
    {"event": "user_message", "text": "Next task"},
    {"event": "model_reply", "text": "Answer two", "reasoning": "Independent reasoning"},
    {"event": "agent_message", "text": "Answer two", "reply_call": 2},
]


class ThinkingTranscriptTests(unittest.TestCase):
    def render(self, **kwargs):
        printer = transcript.TextTranscript(**kwargs)
        return "\n".join(line for row in RECORDS for line in printer.lines(row))

    def test_default_text_keeps_reasoning_out(self):
        text = self.render()
        self.assertNotIn("First phase", text)
        self.assertNotIn("Independent reasoning", text)
        self.assertIn("Answer one", text)
        self.assertIn("Answer two", text)

    def test_opt_in_preserves_order_without_other_timeline_items(self):
        text = self.render(thinking=True)
        for phase in ("First phase", "Second phase", "Independent reasoning"):
            self.assertEqual(text.count(phase), 1)
        for a, b in (("First phase", "check"), ("check", "Second phase"), ("Second phase", "Answer one")):
            self.assertLess(text.index(a), text.index(b))
        self.assertNotIn("out tokens", text)

    def test_timeline_items_keep_chronology_and_deduplicate(self):
        names = {}
        rows = [item for record in RECORDS for item in transcript.items(record, names, timeline=True)]
        self.assertEqual([item["text"] for item in rows if item["kind"] == "reasoning"],
                         ["First phase", "Second phase", "Independent reasoning"])

    def test_new_turn_resets_unfinished_segment_state(self):
        printer = transcript.TextTranscript(thinking=True)
        printer.lines({"event": "thought_segment", "text": "Interrupted segment"})
        printer.lines({"event": "user_message", "text": "New turn"})
        text = "\n".join(printer.lines({"event": "model_reply", "text": "Answer", "reasoning": "New reasoning"}))
        self.assertIn("New reasoning", text)

    def test_unseen_segments_do_not_suppress_aggregate(self):
        names = {}
        self.assertEqual(transcript.items(RECORDS[1], names, timeline=True, thinking=False), [])
        rows = transcript.items(RECORDS[4], names, timeline=True, thinking=True)
        self.assertEqual([item["text"] for item in rows if item["kind"] == "reasoning"],
                         ["First phase Second phase"])


class ThinkingCliTests(unittest.TestCase):
    def run_output(self, *flags):
        args = cli.parser(packages=False).parse_args(["run", "task", "--model", "offline:test", *flags])
        conversation = Mock()
        conversation.records.return_value = [
            {"event": "thought_segment", "text": "Example reasoning"},
            {"event": "model_reply", "text": "Example answer", "reasoning": "Example reasoning",
             "presentation": {"kind": "finish", "body": "Example answer"}},
            {"event": "turn_result"},
        ]
        with patch.object(cli, "_starter", return_value=lambda *a, **kw: (Mock(), conversation)), \
                patch.object(cli, "_watch_sub_agents", return_value=threading.Event()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli._run_task(args), 0)
        conversation.close.assert_called_once()
        return out.getvalue()

    def test_run_flag_is_opt_in_and_answer_only_stays_answer_only(self):
        self.assertNotIn("Example reasoning", self.run_output())
        self.assertEqual(self.run_output("--thinking").count("Example reasoning"), 1)
        self.assertEqual(self.run_output("-p"), "Example answer\n")
        records = [json.loads(line) for line in self.run_output("--json").splitlines()]
        self.assertEqual(records[0]["event"], "thought_segment")
        self.assertEqual(records[1]["reasoning"], "Example reasoning")

    def test_replay_flag_and_raw_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Trace(Path(directory) / "trace")
            for record in RECORDS:
                trace.emit(record["event"], **{k: v for k, v in record.items() if k != "event"})
            for flags in ([], ["--thinking"], ["--json"]):
                args = cli.parser(packages=False).parse_args(["replay", directory, *flags])
                with patch("harness.host.resolve_run", return_value=trace.directory), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli._replay(args), 0)
                text = out.getvalue()
                if flags == ["--json"]:
                    self.assertEqual([json.loads(l)["event"] for l in text.splitlines()], [r["event"] for r in RECORDS])
                elif flags:
                    self.assertEqual(text.count("First phase"), 1)
                    self.assertEqual(text.count("Independent reasoning"), 1)
                else:
                    self.assertNotIn("First phase", text)

    def test_output_modes_are_exclusive(self):
        for words in (["run", "task", "--thinking", "-p"], ["run", "task", "--thinking", "--json"],
                      ["replay", "run", "--thinking", "--json"]):
            with self.subTest(words=words), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.parser(packages=False).parse_args(words)


class AcpThoughtUpdateTests(unittest.TestCase):
    def test_active_standalone_acp_records_only_text_thought_chunks(self):
        session = AcpSession.__new__(AcpSession)
        session.active, session.replay, session.trace = object(), None, Mock()
        session.reply_chunks = []
        for chunk in ({"type": "text", "text": "Think"}, {"type": "text", "text": " again"},
                      {"type": "image"}, {"type": "text", "text": ""}):
            session.update({"sessionUpdate": "agent_thought_chunk", "content": chunk})
        self.assertEqual([call.args for call in session.trace.emit.call_args_list],
                         [("thought_segment",), ("thought_segment",)])
        self.assertEqual([call.kwargs["text"] for call in session.trace.emit.call_args_list], ["Think", " again"])
        self.assertEqual(session.reply_chunks, [])
        session.trace.reset_mock()
        session.active = None
        session.update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "late"}})
        session.active, session.replay = object(), []
        session.update({"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "historic"}})
        session.trace.emit.assert_not_called()


    def test_real_stdio_peer_preserves_thought_before_answer(self):
        stub = r"""
import json, sys
def send(**fields):
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    method, identifier = request.get("method"), request.get("id")
    if method == "initialize":
        send(id=identifier, result={"protocolVersion": 1, "agentCapabilities": {}})
    elif method == "session/new":
        send(id=identifier, result={"sessionId": "test-thought"})
    elif method == "session/prompt":
        for kind, text in (("agent_thought_chunk", "Peer thought"), ("agent_message_chunk", "Peer answer")):
            send(method="session/update", params={"sessionId": "test-thought", "update": {
                "sessionUpdate": kind, "content": {"type": "text", "text": text}}})
        send(id=identifier, result={"stopReason": "end_turn"})
"""
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "HARNESS_HOME": str(Path(directory) / "home"),
            "HARNESS_DATA": str(Path(directory) / "data"),
        }):
            root = Path(directory)
            session = AcpSession(root / "trace", "acp:offline-thinking", root, [sys.executable, "-u", "-c", stub])
            try:
                session.open("Example task", ())
                deadline = time.monotonic() + 10
                while session.status == "RUNNING" and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertEqual(session.status, "IDLE")
                records = read_records(session.directory)
                interesting = [(r["event"], r["text"]) for r in records
                               if r["event"] in ("thought_segment", "agent_message")]
                self.assertEqual(interesting, [("thought_segment", "Peer thought"), ("agent_message", "Peer answer")])
                printer = transcript.TextTranscript(thinking=True)
                visible = "\n".join(line for row in records for line in printer.lines(row))
                self.assertLess(visible.index("Peer thought"), visible.index("Peer answer"))
            finally:
                session.close()
