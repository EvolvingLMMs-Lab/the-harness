import json
from pathlib import Path
import sys
from types import SimpleNamespace
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import helpers
from harness.host.sessions import Sessions, history, table_rows
from harness.host import Host
from harness.host.tasks import TaskHost
from harness.host.server import HostServer

sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))
from harness_external_agents.acp import AcpSession
from harness_external_agents.session import Session


class ExternalSessionIndexTests(unittest.TestCase):
    def test_external_identity_persists_after_rename_and_host_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            index = directory / "index.jsonl"
            run_dir = directory / "conversation"
            run_dir.mkdir()
            conversation = SimpleNamespace(
                directory=run_dir, instruction="Work on the project", status="IDLE",
                session_metadata={"kind": "acp", "project": "project", "source": "managed"},
                capabilities={"send": True},
            )
            sessions = Sessions(index=index)
            identifier = sessions.add("conversation", conversation, frontend="python")
            conversation.session_metadata["external_id"] = "remote-42"
            sessions.save_metadata("conversation")
            sessions.rename("conversation", "New name")
            live = sessions.describe(identifier)
            self.assertEqual(live["agents"][0]["id"], "main")
            self.assertEqual(live["capabilities"], {"send": True})
            stored, = history(index)
            self.assertEqual(stored["id"], identifier)
            self.assertEqual(stored["project"], "project")
            self.assertEqual(stored["title"], "New name")
            self.assertEqual(stored["metadata"]["external_id"], "remote-42")
            self.assertIsNone(stored["capabilities"])


PEER = """
import json, sys
def send(**message):
    print(json.dumps(dict(jsonrpc="2.0", **message)), flush=True)

def reply(id, **result):
    send(id=id, result=result)

for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if method == "initialize":
        reply(message["id"], protocolVersion=1, agentCapabilities={})
    elif method == "session/new":
        reply(message["id"], sessionId="session-1")
    elif method == "session/prompt":
        pending = message["id"]
        text = message["params"]["prompt"][0]["text"]
        send(id="permission-" + str(pending), method="session/request_permission", params={
            "sessionId": "session-1", "toolCall": {"toolCallId": "tool-" + str(pending), "title": text},
            "options": [{"kind": "allow_once", "optionId": "allow"}, {"kind": "reject_once", "optionId": "deny"}],
        })
    elif message.get("result", {}).get("outcome", {}).get("outcome") == "selected":
        send(method="session/update", params={"sessionId": "session-1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Done " + text},
        }})
        reply(pending, stopReason="end_turn")
    elif method == "session/cancel":
        reply(pending, stopReason="cancelled")
"""


class AcpClientTests(unittest.TestCase):
    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out waiting for the ACP peer")
            time.sleep(0.01)

    def test_cancel_invalidates_original_approval_before_replacement_turn(self):
        with tempfile.TemporaryDirectory() as temporary, patch("harness_external_agents.acp.home",
                                                               return_value=Path(temporary)):
            directory = Path(temporary)
            session = AcpSession(directory / "trace", "acp:test", directory, [sys.executable, "-u", "-c", PEER])
            try:
                session.start("first", ())
                self.wait_for(lambda: session.approval_id)
                original = session.approval_id
                session.steer("replacement")
                self.wait_for(lambda: session.approval_id not in (None, original))
                with self.assertRaisesRegex(ValueError, "no longer pending"):
                    session.confirm(True, request_id=original)
                session.confirm(True, request_id=session.approval_id)
                self.wait_for(lambda: session.status == "IDLE")
                session.send_message("another")
                self.wait_for(lambda: session.approval_id)
                session.confirm(True, request_id=session.approval_id)
                self.wait_for(lambda: session.status == "IDLE")
                trace = (session.directory / "events.jsonl").read_text(encoding="utf-8")
                self.assertIn("Done replacement", trace)
                self.assertIn("Done another", trace)
                self.assertNotIn("Done first", trace)
            finally:
                session.close()

    def test_refusing_one_thing_does_not_end_the_turn_of_codex(self):
        """Codex gives two options of the kind `reject_once`: with `cancel` the turn ends, with `decline` it goes on."""
        cancel, decline = {"kind": "reject_once", "optionId": "cancel"}, {"kind": "reject_once", "optionId": "decline"}
        for agent, given, chosen in (("acp:codex-acp", [cancel, decline], "decline"), ("acp:codex-acp", [cancel], "cancel"), ("acp:test", [cancel, decline], "cancel")):
            with (self.subTest(agent=agent, given=len(given)), tempfile.TemporaryDirectory() as temporary,
                  patch("harness_external_agents.acp.home", return_value=Path(temporary))):
                peer = PEER.replace('{"kind": "reject_once", "optionId": "deny"}', ", ".join(map(json.dumps, given))).replace(
                    '"Done " + text', '"Chose " + message["result"]["outcome"]["optionId"]')
                session = AcpSession(Path(temporary) / "trace", agent, Path(temporary), [sys.executable, "-u", "-c", peer])
                try:
                    session.start("first", ())
                    self.wait_for(lambda: session.approval_id)
                    session.confirm(False, request_id=session.approval_id)
                    self.wait_for(lambda: session.status == "IDLE")
                    self.assertIn(f"Chose {chosen}", (session.directory / "events.jsonl").read_text(encoding="utf-8"))
                finally:
                    session.close()

    def test_sessions_count_each_answered_turn_as_a_call(self):
        """A turn an ACP agent answered is one call in what its session spent: while it runs,
        once it ended (the index a stopped host leaves), and when it goes on."""
        peer = PEER.split('    elif method == "session/prompt":')[0] + """    elif method == "session/prompt":
        reply(message["id"], stopReason="end_turn")
"""
        with tempfile.TemporaryDirectory() as temporary, patch("harness_external_agents.acp.home",
                                                               return_value=Path(temporary)):
            directory = Path(temporary)
            session = AcpSession(directory / "trace", "acp:test", directory, [sys.executable, "-u", "-c", peer])
            sessions = Sessions(index=directory / "index.jsonl")
            identifier = sessions.add("trace", session, frontend="python")
            try:
                self.assertEqual(sessions.describe(identifier)["usage"]["model_calls"], 0)
                session.start("first", ())
                self.wait_for(lambda: session.status == "IDLE")
                self.assertEqual(sessions.describe(identifier)["usage"]["model_calls"], 1)
                session.send_message("second")
                self.wait_for(lambda: sessions.describe(identifier)["usage"]["model_calls"] == 2)
                self.wait_for(lambda: session.status == "IDLE")
            finally:
                session.close()
            stored, = history(directory / "index.jsonl")
            self.assertEqual(stored["usage"]["model_calls"], 2)
            self.assertEqual(table_rows([stored])[0]["spent"], "2 calls")
            self.assertEqual(json.loads((session.directory / "summary.json").read_text(encoding="utf-8")),
                             {"model_calls": 2, "status": "closed"})
            again = Session(session.directory, "acp:test", directory, append=True)
            again.count_call()
            self.assertEqual(again.summary, {"model_calls": 3})

    def test_host_starts_acp_without_a_harness_model_and_routes_approval(self):
        with tempfile.TemporaryDirectory() as temporary, patch("harness_external_agents.acp.home",
                                                               return_value=Path(temporary)):
            directory = Path(temporary)
            app = object.__new__(TaskHost)
            app.directory, app.conversations_dir = directory, directory / "conversations"
            app.starting, app.focus_chat = {}, None

            def factory(agent, trace, *, cwd, isolation, model, effort):
                return AcpSession(trace, agent, cwd, [sys.executable, "-u", "-c", PEER])

            module = SimpleNamespace(session_adapter=factory)
            with (patch("harness.extensions.modules", return_value=[module]),
                  HostServer(("127.0.0.1", 0), app, token="test-key") as server):
                listener = threading.Thread(target=server.serve_forever, daemon=True)
                listener.start()
                try:
                    host = Host(f"http://127.0.0.1:{server.server_port}", "test-key")
                    remote = host.task("first", agent="acp:test", folder=directory)
                    conversation = server.conversations[remote.run]
                    self.wait_for(lambda: conversation.approval_id)
                    row = host.session(remote.run, lines=0)
                    self.assertEqual((row.kind, row.project), ("acp", str(directory)))
                    host.approve(row.id, request_id=conversation.approval_id)
                    self.wait_for(lambda: conversation.status == "IDLE")
                    remote.close()
                    self.assertFalse(host.session(row.id, lines=0).live)
                finally:
                    for conversation in server.conversations.values():
                        conversation.close()
                    server.shutdown()
                    listener.join(5)
