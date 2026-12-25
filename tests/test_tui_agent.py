"""The terminal chat on an identity's chats: its conversation is the identity's main
conversation through the host (say, then the record polled), notices about its other chats are
"—" lines that are never written into the main conversation's record, approvals are answered
through the host, and /calendar, /library (the tree browsed like folders) and /usage draw what
the routes give; harness host and harness library tree in the core command line."""
import asyncio
import contextlib
import io
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401
from test_life_chat import TalkCase  # first: it finds the packages
from test_life_world import until

from harness.host.client import RemoteError
from harness.tui import agent as life_view
from harness_agent.agent import Reply
from test_agent_frontends import Base, FakeHost
from test_agent_life import wait_for
from test_tui_recovery import chat as bare_chat
from world_entries import asked


class Routes:
    """The test host as the session host answers over HTTP: a route its agent package does
    not have is refused with "no such route" (the chat then goes on without it)."""

    def __init__(self, host):
        self.host = host

    def __getattr__(self, name):
        return getattr(self.host, name)

    def get(self, path):
        try:
            return self.host.get(path)
        except KeyError:
            raise RemoteError("no such route") from None

    def post(self, path, body, timeout=None):
        try:
            return self.host.post(path, body, timeout)
        except KeyError:
            raise RemoteError("no such route") from None


class Following:
    """An AgentChat's records, read on a thread of their own until stopped."""

    def __init__(self, conversation):
        self.records, self.stop = [], threading.Event()
        self.thread = threading.Thread(target=self._read, args=(conversation,), daemon=True)
        self.thread.start()

    def _read(self, conversation):
        for record in conversation.records(self.stop):
            self.records.append(record)

    def close(self):
        self.stop.set()
        self.thread.join(5)


class MainConversationTests(TalkCase):
    """The terminal chat on the world of an agent, by the routes."""

    def follow(self):
        for name in ("LOOK", "POLL"):
            patched = mock.patch.object(life_view, name, 0.05)
            patched.start()
            self.addCleanup(patched.stop)
        host = FakeHost(self.ada)
        host.server = self.server
        conversation = life_view.AgentChat(Routes(host), {"id": "ada", "name": "ada"})
        following = Following(conversation)
        self.addCleanup(following.close)
        self.assertTrue(until(lambda: conversation.life))
        return conversation, following

    def test_what_is_said_and_sent(self):
        person = {"platform": "harness", "account": "@user"}
        self.ada.given_ask.answer = lambda context, *_: Reply([asked("/App/chat", "send", participant=person, content={"text": "Hello, owner."})]
                                                              if "/App/chat/harness:@user/1," in context[-1]["text"] else [])
        conversation, following = self.follow()
        conversation.send("hi")
        self.assertTrue(until(lambda: any(row.get("event") == "reply" for row in following.records)))
        self.assertEqual([(row["event"], row["text"]) for row in following.records if row.get("event") in ("user", "reply")],
                         [("user", "hi"), ("reply", "Hello, owner.")])
        conversation.steer("adjust course")
        self.assertTrue(until(lambda: any(row.get("text") == "adjust course" for row in following.records)))

    def test_why_nothing_is_done_is_in_the_status_line(self):
        conversation, _ = self.follow()
        self.assertEqual(life_view.state_text(conversation.life), "")
        self.ada.pause()
        self.assertTrue(until(lambda: life_view.state_text(conversation.life) == "paused"))
        self.ada.resume()
        self.ada.problem = {"error": "no connection", "state": "failed"}
        self.assertTrue(until(lambda: life_view.state_text(conversation.life) == "model error: no connection"))


class AgentChatTests(Base):
    def setUp(self):
        super().setUp()
        mock.patch.object(life_view, "LOOK", 0.1).start()
        mock.patch.object(life_view, "POLL", 0.05).start()
        self.followers = []

    def tearDown(self):
        for following in self.followers:
            following.close()  # before the lives close and their folder goes
        super().tearDown()

    def test_the_chat_prints_records_and_skips_its_own_echo(self):
        conversation = SimpleNamespace(pending={}, title="Main conversation", life={})
        found = bare_chat(conversation=conversation, echoed="hello", identity={"id": "default", "name": "default"})
        printed = []
        found._print = lambda *lines: printed.extend(str(getattr(line, "plain", line)) for line in lines)
        found._agent_show({"event": "user", "text": "hello", "agent_chat": "main"})
        self.assertEqual(printed, [])
        found._agent_show({"event": "turn_started", "agent_chat": "main"})
        self.assertEqual(found.status, "RUNNING")
        found._agent_show({"event": "outcome", "verb": "git push", "end": "done", "agent_chat": "main"})
        found._agent_show({"event": "learned", "kind": "memory", "name": "pull requests in English",
                           "agent_chat": "main"})
        found._agent_show({"event": "notice", "text": "QQ · Weekend hike 14 new · /sessions", "agent_chat": "main"})
        self.assertEqual(printed, ["  ✓ git push done", "＋ noted  pull requests in English · private",
                                   "— QQ · Weekend hike 14 new · /sessions"])

    def test_agent_chat_set_model_preserves_options_and_syncs_meta(self):
        posted = []

        class StubHost:
            def get(self, path):
                return {"chat": "main", "held": False, "running": None, "queued": []}

            def post(self, path, body):
                posted.append((path, body))
                return {"chats": []}

        conv = life_view.AgentChat(StubHost(), {"id": "default", "name": "default"}, "main")
        self.assertTrue(conv._sync_meta({"model": "opus-4", "effort": "medium", "model_options": {"thinking": "on"}}))
        self.assertEqual((conv.model, conv.effort, conv.model_options), ("opus-4", "medium", {"thinking": "on"}))
        # Updating effort preserves model and model_options via POST /api/agent/chats
        conv.set_model(reasoning_effort="high")
        self.assertEqual(posted[-1], ("/api/agent/chats", {
            "identity": "default", "action": "model", "chat": "main",
            "model": "opus-4", "effort": "high", "model_options": {"thinking": "on"},
        }))
        # _control emits meta_now when meta changes
        emitted = list(conv._control({"meta": {"model": "sonnet-4", "effort": "low", "model_options": {"speed": "fast"}},
                                      "live": None}))
        meta_events = [row for row in emitted if row.get("event") == "meta_now"]
        self.assertEqual(len(meta_events), 1)
        self.assertEqual((meta_events[0]["model"], meta_events[0]["effort"], meta_events[0]["model_options"]),
                         ("sonnet-4", "low", {"speed": "fast"}))

    def test_agent_chat_records_sse_stream_atomic_state_and_interim_reply(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import json as _json
        from urllib.parse import parse_qs, urlsplit

        seen_headers = []
        seen_queries = []
        frame_gate = threading.Event()
        frames = [
            # Frame 1: short turn that starts and ends atomically (busy=False) + main title sync
            {
                "chat": "main",
                "meta": {"title": "Renamed Main", "title_source": "auto", "mode": "auto"},
                "records": [
                    {"seq": 1, "event": "turn_started", "time": 1.0},
                    {"seq": 2, "event": "user", "text": "hi", "time": 1.1},
                    {"seq": 3, "event": "reply", "text": "quick answer", "time": 1.2},
                ],
                "busy": False,
                "live": None,
                "queue": {"chat": "main", "held": False, "running": None, "queued": []},
            },
            # Frame 2: interim reply while backend is STILL busy with an active job
            {
                "chat": "main",
                "meta": {"title": "Renamed Main", "title_source": "auto", "mode": "auto"},
                "records": [
                    {"seq": 4, "event": "reply", "text": "working on step 2...", "time": 1.3},
                ],
                "busy": True,
                "live": {"job": "j2", "text": "step 2", "reasoning": "", "since": 1.3},
                "queue": {"chat": "main", "held": False, "running": {"id": "j2", "text": "step 2"}, "queued": []},
            },
        ]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parts = urlsplit(self.path)
                seen_headers.append(self.headers.get("X-Session-API-Key"))
                seen_queries.append((parts.path, parse_qs(parts.query)))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
                for idx, payload in enumerate(frames):
                    if idx == 1:
                        frame_gate.wait(5)
                    self.wfile.write(f"event: chat\ndata: {_json.dumps(payload)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                time.sleep(0.5)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        try:
            class SseHost:
                url = f"http://127.0.0.1:{port}"
                token = "secret-tok"

                def get(self, path):
                    if path.startswith("/api/agent/chat?"):
                        return {"chat": "main", "meta": {"title": "Main conversation"}, "records": [], "live": None}
                    if path.startswith("/api/agent/life?"):
                        return {"busy": [], "spent_today": 0.0, "budget": 5.0}
                    if path.startswith("/api/agent/chats?"):
                        return {"chats": [{"chat": "main", "title": "Main conversation", "updated": 1.0}]}
                    raise RemoteError("no such route")

                def post(self, path, body):
                    return {"ok": True}

            conv = life_view.AgentChat(SseHost(), {"id": "default", "name": "default"}, "main")
            following = Following(conv)
            self.followers.append(following)
            wait_for(lambda: any(r.get("event") == "reply" and r.get("text") == "quick answer" for r in following.records))
            wait_for(lambda: conv.status == "IDLE" and conv.title == "Renamed Main")
            self.assertEqual(seen_headers[0], "secret-tok")
            self.assertEqual(seen_queries[0][0], "/api/agent/stream")
            self.assertEqual(seen_queries[0][1].get("after"), ["0"])

            # Feed frame 1 records into Chat._agent_show, then release interim reply frame 2
            chat = bare_chat(conversation=conv, identity={"id": "default", "name": "default"})
            for rec in list(following.records):
                chat._agent_show(rec)
            self.assertEqual(chat.status, "IDLE")

            before_len = len(following.records)
            frame_gate.set()
            wait_for(lambda: any(r.get("event") == "agent_state" and r.get("status") == "RUNNING"
                                 for r in following.records[before_len:]))
            for rec in list(following.records[before_len:]):
                chat._agent_show(rec)
            # Interim reply must NOT suppress subsequent agent_state: RUNNING when busy/running
            self.assertEqual(chat.status, "RUNNING")
            self.assertEqual((conv.live or {}).get("job"), "j2")
        finally:
            for following in list(self.followers):
                following.close()
            self.followers.clear()
            server.shutdown()
            server.server_close()

    def test_agent_chat_sse_404_falls_back_to_polling_and_transient_queue_error_keeps_controls(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from harness.problems import Problem

        class NotFoundHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error": "no such route"}')

        server = ThreadingHTTPServer(("127.0.0.1", 0), NotFoundHandler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            class PollingHost:
                url = f"http://127.0.0.1:{port}"
                token = "tok"

                def __init__(self):
                    self.poll_count = 0
                    self.queue_error = Problem("temporary timeout", code="timeout")

                def get(self, path):
                    if path.startswith("/api/agent/chat?"):
                        self.poll_count += 1
                        if self.poll_count >= 2:
                            return {"records": [{"seq": 1, "event": "reply", "text": "via poll"}], "live": None}
                        return {"records": [], "live": None}
                    if path.startswith("/api/agent/queue?"):
                        if self.queue_error is not None:
                            err, self.queue_error = self.queue_error, None
                            raise err
                        return {"chat": "main", "held": False, "running": None, "queued": []}
                    if path.startswith("/api/agent/life?"):
                        return {"busy": [], "spent_today": 0.0, "budget": 2.0}
                    if path.startswith("/api/agent/chats?"):
                        return {"chats": []}
                    raise RemoteError("no such route")

                def post(self, path, body):
                    return {"ok": True}

            host = PollingHost()
            conv = life_view.AgentChat(host, {"id": "default", "name": "default"}, "main")
            following = Following(conv)
            self.followers.append(following)
            reply = wait_for(lambda: [r for r in following.records if r.get("event") == "reply"])
            self.assertEqual(reply[0]["text"], "via poll")
            # Transient error did NOT permanently disable self.controls
            self.assertTrue(conv.controls)
            # Explicit "no such route" DOES disable self.controls
            host.queue_error = RemoteError("no such route")
            list(conv._control({"live": None}))
            self.assertFalse(conv.controls)
        finally:
            for following in list(self.followers):
                following.close()
            self.followers.clear()
            server.shutdown()
            server.server_close()

    def test_attachment_failure_raises_and_user_files_render_badges(self):
        from harness.problems import Problem
        from pathlib import Path

        posted = []

        class FailingAttachHost:
            def post(self, path, body):
                posted.append((path, body))
                if path.endswith("/attach"):
                    raise RemoteError("file too large")
                return {"queued": "q1"}

        conv = life_view.AgentChat(FailingAttachHost(), {"id": "default", "name": "default"}, "main")
        sample = Path(self.folder.name) / "notes.txt"
        sample.write_text("hello", encoding="utf-8")
        with self.assertRaises(Problem):
            conv.send("read this", [str(sample)])
        # Must NOT fall back to posting /api/agent/say with plain text "(attached: ...)"
        self.assertFalse(any(p.endswith("/say") for p, _ in posted))
        with self.assertRaises(Problem):
            conv.send("missing", [str(Path(self.folder.name) / "nope.txt")])

        rendered = life_view.lines({
            "event": "user",
            "text": "check these",
            "files": [
                {"id": "a1", "name": "spec.md", "mime": "text/markdown"},
                {"id": "a2", "name": "shot.png", "mime": "image/png"},
            ],
        })
        self.assertEqual(rendered, [("› check these  [file: spec.md] [image: shot.png]", "bold")])
        # Auto-title sync also works for main chat when title changes
        self.assertTrue(conv._sync_meta({"title": "Main renamed"}))
        self.assertEqual(conv.title, "Main renamed")


class CoreCommandTests(unittest.TestCase):
    def test_terminal_unreact_only_removes_owner_vote(self):
        from pathlib import Path

        from harness.tui.commands import Commands
        from test_commons_room_and_message_mgmt import _StubServer
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"HARNESS_HOME": tmp, "HARNESS_DATA": tmp}))
        space = CommonsSpace(Path(tmp))
        self.addCleanup(space.close)
        message_id = space.post_message("lounge", "topic", sender_id="a", sender_name="A")["id"]
        space.add_reaction("lounge", "ok", message_id=message_id, sender_id="a", sender_name="A")
        server = _StubServer(space)
        client = SimpleNamespace(post=lambda path, body: host.commons(server, body), get=lambda path: {})
        commands = SimpleNamespace(identity={}, _host=lambda: client, note=lambda msg: None,
                                   app=SimpleNamespace(create_background_task=asyncio.run),
                                   _guarded=lambda fn: fn(), _view=mock.AsyncMock())

        def run(verb, senders):
            Commands.do_commons(commands, f"{verb} lounge {message_id} ok")
            message = space.get_message(message_id)
            self.assertEqual([r["sender"] for r in message["reactions"]], senders)
            return message["reaction_rev"]

        run("react", ["a", "owner"])
        removed_rev = run("unreact", ["a"])
        self.assertEqual(run("unreact", ["a"]), removed_rev)

    def test_harness_host_shows_the_identities_it_holds(self):
        from harness import cli

        class Host:
            url = "http://127.0.0.1:8780"

            def info(self):
                return {"pid": 4120, "version": "0.87.0", "started": time.time() - 60}

            def get(self, path):
                if path == "/api/agent/identities":
                    return [{"id": "default", "name": "Yu"}, {"id": "work", "name": "Work assistant"}]
                if path.startswith("/api/agent/life"):
                    return {"places": [1, 2, 3] if "default" in path else [1, 2], "busy": ["main"] if "default" in path else []}
                return {"chats": [{}, {}, {}]}

        lines = cli.host_lines(Host())
        self.assertIn("pid 4120", lines[0])
        self.assertEqual(lines[1], "  identities  default Yu (3 places) · work Work assistant (2 places)")
        self.assertEqual(lines[2], "  chats       6 · 1 working")
        out = io.StringIO()
        with mock.patch("harness.host.Host.connect", return_value=None), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["host"]), 0)
        self.assertIn("no session host runs", out.getvalue())

    def test_harness_library_tree_is_the_identitys(self):
        from harness import cli

        given = []
        with mock.patch("harness.extensions.require", return_value=lambda words: given.append(words) or 0), \
                mock.patch("harness.packages.activate"):
            self.assertEqual(cli.main(["library", "tree", "desktop/spreadsheet", "--identity", "work"]), 0)
        self.assertEqual(given, [["tree", "desktop/spreadsheet", "--identity", "work"]])


del TalkCase


if __name__ == "__main__":
    unittest.main()
