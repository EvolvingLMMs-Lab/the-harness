"""The terminal chat on an identity's conversations: what is said and sent there through the host,
what waits while it is paused, how it is in the status line, its behavior tree and its memory;
a conversation followed by its stream, or read again and again without one; harness host and
harness library in the core command line."""
import asyncio
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401
from test_life_chat import TalkCase  # first: it finds the packages
from test_life_world import until

from harness.host.client import RemoteError
from harness.problems import Problem
from harness.tui import agent as life_view, views, world
from harness_agent import host as agent_host
from harness_agent.agent import Reply
from test_tui_recovery import chat as bare_chat
from test_world_agent_wake import calls_in, cause_in
from world_entries import asked


class Routes:
    """The session host's /api/agent routes, by the handlers of the agent package (JSON both ways, as over HTTP)."""

    def __init__(self, server):
        self.server = server

    def _answer(self, path, body):
        found = agent_host.api.get(path.rsplit("/", 1)[1])
        if found is None:
            raise RemoteError("no such route")
        return json.loads(json.dumps(found(self.server, body)))

    def get(self, path):
        parts = urlsplit(path)
        return self._answer(parts.path, parse_qs(parts.query))

    def post(self, path, body, timeout=None):
        return self._answer(path, json.loads(json.dumps(body)))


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

    def follow(self, chat="main"):
        for name in ("LOOK", "POLL", "FAST"):
            patched = mock.patch.object(life_view, name, 0.05)
            patched.start()
            self.addCleanup(patched.stop)
        conversation = life_view.AgentChat(Routes(self.server), {"id": "ada", "name": "ada"}, chat)
        following = Following(conversation)
        self.addCleanup(following.close)
        self.assertTrue(until(lambda: conversation.life))
        return conversation, following

    @staticmethod
    def said(following):
        return [(row["event"], row["text"]) for row in following.records if row.get("event") in ("user", "reply")]

    def test_what_is_said_and_sent(self):
        person = {"platform": "harness", "account": "@user"}
        self.ada.given_ask.answer = lambda context, *_: Reply([asked("/App/chat", "send", participant=person, content={"text": "Hello, owner."})]
                                                              if "/App/chat/harness:@user/1," in cause_in(context) and context[-1]["from"] == "node" else [])
        conversation, following = self.follow()
        conversation.send("hi")
        self.assertTrue(until(lambda: any(row.get("event") == "reply" for row in following.records)))
        self.assertEqual(self.said(following), [("user", "hi"), ("reply", "Hello, owner.")])
        self.assertEqual([row["text"] for row in conversation.transcript_records()], ["hi", "Hello, owner."])
        self.assertTrue(until(lambda: conversation.status == "IDLE"))

    def test_what_is_said_while_it_is_paused_waits_and_enters_when_it_goes_on(self):
        conversation, following = self.follow()
        self.assertEqual(life_view.state_text(conversation.life), "")
        self.ada.pause()
        self.assertTrue(until(lambda: life_view.state_text(conversation.life) == "paused"))
        conversation.send("later")
        self.assertTrue(until(lambda: [row["text"] for row in conversation.waiting] == ["later"]))
        self.assertEqual(self.said(following), [])
        self.ada.resume()
        self.assertTrue(until(lambda: self.said(following) == [("user", "later")] and conversation.waiting == []))

    def test_what_was_said_before_the_world_had_it_does_not_come_after_what_is_on_the_screen(self):
        host_ = {"platform": "harness", "account": "@user"}
        conversation, following = self.follow()
        conversation.send("one")
        self.assertTrue(until(lambda: self.said(following) == [("user", "one")]))
        then = [{"sender": host_, "content": {"text": text}, "time": 1.0, "state": "received"} for text in ("long ago", "too")]
        self.ada.in_turn(lambda: self.ada.world_chat._keep([{"participant": host_, "messages": then}]))
        self.assertTrue(until(lambda: self.ada.world_chat.last("main") == 3))
        conversation.send("two")
        self.assertTrue(until(lambda: len(self.said(following)) == 2))
        self.settled(self.ada)
        self.assertEqual(self.said(following), [("user", "one"), ("user", "two")])

    def test_a_branch_begins_with_what_is_said_in_it_and_is_followed_from_there(self):
        main, following = self.follow()
        main.send("one")
        self.assertTrue(until(lambda: self.said(following) == [("user", "one")]))
        self.settled_message(self.ada, self.send(self.ada, "@user", "two"))
        self.assertTrue(until(lambda: self.said(following)[-1] == ("reply", "two")))
        last = main.last_message()
        self.assertEqual(last["text"], "two")
        branch, there = self.follow(life_view.BRANCH + last["id"])
        self.assertTrue(until(lambda: self.said(there) == [("user", "one"), ("reply", "two")]))
        self.assertFalse(branch.read_only)
        branch.send("instead")
        self.assertTrue(until(lambda: self.said(there)[-1] == ("user", "instead")))
        self.assertTrue(until(lambda: branch.title == "instead"))
        self.assertTrue(branch.chat.startswith("c-"))
        branch.send("more")
        self.assertTrue(until(lambda: self.said(there)[2:] == [("user", "instead"), ("user", "more")]))
        self.assertEqual(self.said(following), [("user", "one"), ("reply", "two")])
        self.assertEqual([row.get("text") for row in branch.transcript_records()], ["one", "two", "Branched from Main conversation", "instead", "more"])
        again, _ = self.follow(branch.chat)
        self.assertTrue(until(lambda: again.is_branch and not again.read_only))
        rows = main.client.get("chats")["chats"]
        self.assertEqual([name for _, name in life_view.listed(rows)], ["Main conversation", "  instead", "bo"])
        self.assertEqual([name for _, name in life_view.listed([row | {"hidden": "branched" in row} for row in rows])], ["Main conversation", "bo"])

    def test_the_command_branch(self):
        kept = life_view.Client(Routes(self.server), "ada").post("attach", {"name": "shot.png", "type": "image/png", "data": "iVBORw=="})
        self.ask("say", content=[{"type": "text", "text": "look"}, {"type": "resource_link", "uri": kept["uri"], "name": "shot.png"}])
        found, tasks, put = bare_chat(host=Routes(self.server), identity={"id": "ada", "name": "ada"}), [], []
        found._follow = lambda conversation: setattr(found, "conversation", conversation)
        found._put, found.app.create_background_task = put.append, tasks.append

        def run():
            tasks.clear()
            found.do_branch("")
            for task in tasks:
                asyncio.run(task)

        found.conversation = life_view.AgentChat(found.host, found.identity)
        run()
        self.assertEqual((put, found.notes), (["look"], ["[image: shot.png]"]))  # it is the person's own, to be sent again
        self.assertTrue(found.conversation.chat.startswith(life_view.BRANCH))
        answer = found.conversation.send("look closer")
        [record] = [row for row in self.ask("chat", chat=answer["chat"])["records"]]
        self.assertEqual((record["text"], [one["name"] for one in record["files"]]), ("look closer", ["shot.png"]))
        self.assertEqual([row["text"] for row in self.ask("chat")["records"]], ["look"])
        self.connected(self.ada)
        self.ada.tell("echo", self.entry("private:u1"))
        self.assertTrue(until(lambda: len(self.ask("chats")["chats"]) == 3))
        found.conversation = life_view.AgentChat(found.host, found.identity, next(row["chat"] for row in self.ask("chats")["chats"] if row["kind"] == "place"))
        run()
        self.assertEqual((tasks, found.notes[-1]), ([], "This conversation is read only: /sessions opens the main one"))

    def test_why_its_model_does_not_execute_is_in_the_status_line(self):
        conversation, _ = self.follow()
        self.ada.problem = {"error": "no connection", "state": "failed"}
        self.assertTrue(until(lambda: life_view.state_text(conversation.life) == "model error: no connection"))

    def test_the_behavior_tree_and_the_memory_are_shown_as_the_routes_give_them(self):
        client = life_view.Client(Routes(self.server), "ada")
        conversation, following = self.follow()
        conversation.send("hi")
        self.assertTrue(until(lambda: client.get("memory")["records"]))
        self.settled(self.ada)  # a node grows when the wake is over, after there is a record of it
        shown = {}

        async def browse(title, rows, **_):
            again = title in shown
            shown[title] = rows
            return None if again else ("enter", 0)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch.object(views, "read", new=mock.AsyncMock()) as read:
            asyncio.run(world.tree_view(client))
            asyncio.run(world.memory_view(client))
        self.assertEqual(len(shown["Behavior tree · ada"]), len(client.get("behavior_tree")["nodes"]))
        self.assertTrue(shown["Memory · ada"])
        self.assertEqual(read.await_count, 2)

    def test_a_conversation_on_a_platform_shows_who_said_what(self):
        self.connected(self.ada)
        conversation, following = self.follow()
        self.ada.tell("echo", self.entry("private:u1"))
        listed = life_view.Client(Routes(self.server), "ada")
        self.assertTrue(until(lambda: len(listed.get("chats")["chats"]) == 3))
        self.assertTrue(until(lambda: any(row.get("event") == "notice" and "Lin" in row["text"] for row in following.records)))
        other = listed.get("chats")["chats"][1]
        there, _ = self.follow(other["chat"])
        self.assertTrue(there.read_only)
        self.assertEqual(life_view.lines(there.transcript_records()[0]), [("◆ Lin: hello", "yellow")])


class Answering:
    """A host that gives the same answers, but for those named."""

    def __init__(self, **answers):
        self.answers, self.posted = answers, []

    def get(self, path):
        found = self.answers.get(urlsplit(path).path.rsplit("/", 1)[1], {})
        return found() if callable(found) else found

    def post(self, path, body):
        self.posted.append((path, body))
        return {"ok": True}


class AgentChatTests(unittest.TestCase):
    def test_what_waits_for_consent_is_in_a_branch_as_in_the_main_conversation(self):
        request = {"object": "/App/terminal", "number": 1, "program": "execute", "arguments": {"command": "echo hi"}, "time": 1.0}
        for kind, here in (("branch", 1), ("place", 0)):
            with self.subTest(kind):
                host = Answering(chat={"records": [], "meta": {"kind": kind, "title": "x"}}, consent={"requests": [request], "answered": []}, chats={"chats": []})
                following = self.follow(life_view.AgentChat(host, {"id": "ada"}, "c-1"))
                self.assertTrue(until(lambda following=following: any(row["event"] == "requests_now" for row in following.records)))
                [told] = [row for row in following.records if row["event"] == "requests_now"]
                self.assertEqual((len(told["requests"]), told["elsewhere"]), (here, 1 - here))

    def setUp(self):
        for name, seconds in (("LOOK", 0.1), ("POLL", 0.05)):
            patched = mock.patch.object(life_view, name, seconds)
            patched.start()
            self.addCleanup(patched.stop)

    def follow(self, conversation):
        following = Following(conversation)
        self.addCleanup(following.close)
        return following

    def serve(self, respond):
        """An HTTP server whose every GET `respond(handler)` answers; its address."""
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                respond(self)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_the_chat_prints_records_and_skips_its_own_echo(self):
        found = bare_chat(conversation=life_view.AgentChat(Answering(), {"id": "default"}), echoed=["hello"],
                          identity={"id": "default", "name": "default"})
        printed = []
        found._print = lambda *lines: printed.extend(str(getattr(line, "plain", line)) for line in lines)
        found._agent_show({"event": "user", "text": "hello", "agent_chat": "main"})
        self.assertEqual(printed, [])
        found._agent_show({"event": "agent_state", "status": "RUNNING", "agent_chat": "main"})
        self.assertEqual(found.status, "RUNNING")
        found._agent_show({"event": "notice", "text": "QQ · Weekend hike 14 new · /sessions", "agent_chat": "main"})
        self.assertEqual(printed, ["— QQ · Weekend hike 14 new · /sessions"])
        self.assertEqual(len(found.seen), 1)   # a notice is no record of this conversation

    def test_what_was_not_sent_says_why(self):
        self.assertEqual(life_view.lines({"event": "reply", "text": "hi", "state": "not sent", "reason": "no connection"}),
                         [("answer", "hi"), ("  not sent (no connection)", "red")])
        conversation = life_view.AgentChat(Answering(), {"id": "default"})
        cursor = [0]
        list(conversation._apply({"records": [{"seq": 1, "event": "reply", "text": "hi", "state": "sending"}]}, cursor))
        again = list(conversation._apply({"records": [{"seq": 1, "event": "reply", "text": "hi", "state": "not sent"}]}, cursor))
        self.assertEqual([(row["event"], row["text"]) for row in again], [("notice", "— not sent: hi")])

    def test_what_came_elsewhere_is_told_once(self):
        listed = [{"chat": "main", "title": "Main conversation", "updated": 1},
                  {"chat": "c-1", "title": "Echo · Lin", "updated": 1, "unread": 2, "preview": "old"}]
        conversation = life_view.AgentChat(Answering(chats=lambda: {"chats": listed}), {"id": "default"})
        others = {}
        self.assertEqual([row["text"] for row in conversation._look(others)], ["Echo · Lin 2 new · /sessions"])
        self.assertEqual(list(conversation._look(others)), [])
        listed[1].update(updated=2, unread=3, preview="are you there?")
        self.assertEqual([row["text"] for row in conversation._look(others)], ["Echo · Lin: are you there?"])
        self.assertEqual(list(conversation._look(others)), [])

    def test_the_model_is_changed_keeping_the_rest_and_followed(self):
        host = Answering()
        conversation = life_view.AgentChat(host, {"id": "default", "name": "default"})
        self.assertTrue(conversation._sync_meta({"model": "opus-4", "effort": "medium", "model_options": {"thinking": "on"}}))
        conversation.set_model(reasoning_effort="high")
        self.assertEqual(host.posted[-1], ("/api/agent/chats", {
            "identity": "default", "action": "model", "model": "opus-4", "effort": "high", "model_options": {"thinking": "on"}}))
        emitted = list(conversation._apply({"meta": {"title": "Renamed", "model": "sonnet-4", "effort": "low"}}, [0]))
        self.assertEqual([row["event"] for row in emitted], ["meta_now"])
        self.assertEqual((conversation.title, conversation.model, conversation.effort, conversation.model_options),
                         ("Renamed", "sonnet-4", "low", None))

    def test_it_is_followed_by_its_stream(self):
        asked_, second = [], threading.Event()
        frames = [{"chat": "main", "meta": {"title": "Main conversation"}, "busy": True, "stopping": False, "state": "running",
                   "problem": None, "waiting": [], "live": {"job": "wake 2", "text": "", "reasoning": "", "since": 1.3},
                   "records": [{"seq": 2, "event": "user", "text": "hi", "time": 1.1}, {"seq": 3, "event": "reply", "text": "one", "time": 1.2}]},
                  {"chat": "main", "meta": {"title": "Main conversation"}, "busy": False, "stopping": False, "state": "running",
                   "problem": None, "waiting": [], "live": None, "records": [{"seq": 4, "event": "reply", "text": "two", "time": 1.3}]}]

        def respond(handler):
            parts = urlsplit(handler.path)
            asked_.append((parts.path, parse_qs(parts.query), handler.headers.get("X-Session-API-Key")))
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.end_headers()
            handler.wfile.write(b": keepalive\n\n")
            for number, payload in enumerate(frames if len(asked_) == 1 else ()):
                if number:
                    second.wait(5)
                handler.wfile.write(f"event: chat\ndata: {json.dumps(payload)}\n\n".encode("utf-8"))
                handler.wfile.flush()

        host = Answering(chat={"records": [{"seq": 1, "event": "reply", "text": "before"}], "newest_seq": 1}, chats={"chats": []})
        host.url, host.token = self.serve(respond), "secret-tok"
        conversation = life_view.AgentChat(host, {"id": "default", "name": "default"})
        following = self.follow(conversation)
        self.assertTrue(until(lambda: conversation.status == "RUNNING"))
        self.assertEqual((asked_[0][0], asked_[0][1]["after"], asked_[0][2]), ("/api/agent/stream", ["1"], "secret-tok"))
        self.assertEqual(conversation.live["job"], "wake 2")   # it goes on after what it sent first
        second.set()
        self.assertTrue(until(lambda: conversation.status == "IDLE" and conversation.live is None))
        self.assertEqual([(row["text"], bool(row.get("history"))) for row in following.records if row["event"] in ("user", "reply")],
                         [("before", True), ("hi", False), ("one", False), ("two", False)])

    def test_without_a_stream_it_is_read_again_and_again(self):
        def respond(handler):
            handler.send_response(404)
            handler.send_header("Content-Type", "application/json")
            handler.end_headers()
            handler.wfile.write(b'{"error": "no such route"}')

        answers = iter([{"records": []}])
        host = Answering(chat=lambda: next(answers, {"records": [{"seq": 1, "event": "reply", "text": "read"}]}), chats={"chats": []})
        host.url, host.token = self.serve(respond), "tok"
        following = self.follow(life_view.AgentChat(host, {"id": "default", "name": "default"}))
        self.assertTrue(until(lambda: any(row.get("text") == "read" for row in following.records)))

    def test_a_file_that_cannot_be_attached_is_not_said_and_files_are_named(self):
        posted = []

        class Host:
            def post(self, path, body):
                posted.append(path)
                raise RemoteError("file too large")

        conversation = life_view.AgentChat(Host(), {"id": "default", "name": "default"})
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "notes.txt").write_text("hello", encoding="utf-8")
        with self.assertRaises(Problem):
            conversation.send("read this", [str(folder / "notes.txt")])
        with self.assertRaises(Problem):
            conversation.send("missing", [str(folder / "nope.txt")])
        self.assertEqual(posted, ["/api/agent/attach"])
        self.assertEqual(life_view.lines({"event": "user", "text": "check these", "files": [
            {"id": "a1", "name": "spec.md", "type": "text/markdown"}, {"id": "a2", "name": "shot.png", "type": "image/png"}]}),
            [("› check these  [file: spec.md] [image: shot.png]", "bold")])

    def test_what_is_said_is_content_blocks_in_their_order(self):
        posted = []

        class Host:
            def post(self, path, body):
                posted.append(body)
                return {"id": "f1", "uri": "attachment:f1", "name": body["name"]} if path.endswith("/attach") else {}

        conversation = life_view.AgentChat(Host(), {"id": "default", "name": "default"})
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "notes.txt").write_text("hello", encoding="utf-8")
        file = {"type": "resource_link", "uri": "attachment:f1", "name": "notes.txt"}
        conversation.send("read this", [str(folder / "notes.txt")])
        self.assertEqual(posted[-1]["content"], [{"type": "text", "text": "read this"}, file])
        conversation.send("", [str(folder / "notes.txt")])
        self.assertEqual(posted[-1]["content"], [file])


class CoreCommandTests(unittest.TestCase):
    def test_terminal_unreact_only_removes_owner_vote(self):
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

    def _commons_commands(self):
        from urllib.parse import parse_qs, urlsplit

        from test_commons_room_and_message_mgmt import _StubServer
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace

        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"HARNESS_HOME": tmp, "HARNESS_DATA": tmp}))
        space = CommonsSpace(Path(tmp))
        self.addCleanup(space.close)
        server, notes, shown = _StubServer(space), [], []

        def get(path):
            path.encode("ascii")  # what goes on the request line, as http.client sends it
            return host.commons(server, parse_qs(urlsplit(path).query))

        async def view(tabs):
            shown.append(tabs)

        client = SimpleNamespace(post=lambda path, body: host.commons(server, body), get=get)
        commands = SimpleNamespace(identity={"id": "主人"}, _host=lambda: client, note=notes.append,
                                   app=SimpleNamespace(create_background_task=asyncio.run),
                                   _guarded=lambda fn: fn(), _view=view)
        return space, commands, notes, shown

    def test_terminal_commons_read_opens_the_file_named(self):
        from harness.tui.commands import Commands
        from harness.tui import views

        space, commands, _notes, shown = self._commons_commands()
        files = {"a+b.txt": "PLUS", "a b.txt": "SPACE", "a&b.txt": "AMPERSAND", "a": "LETTER A", "指南.txt": "GUIDE",
                 "网页🇨🇳.txt": "WEB", "report": "OLD", "report final.txt": "NEW"}
        for path, content in files.items():
            space.write_file(path, content, sender_id="o", sender_name="O")
        with mock.patch.object(views, "tabs", lambda title, tabs: (title, tabs)):
            for path in ("a+b.txt", "a&b.txt", "指南.txt", "网页🇨🇳.txt", "report final.txt"):
                Commands.do_commons(commands, f"read {path}")
                title, [(_, lines)] = shown.pop()
                self.assertEqual((title, lines[-1]), (f"Commons · {path}", files[path]))
            space.ensure_room("東京🇯🇵", "東京🇯🇵")
            Commands.do_commons(commands, "東京🇯🇵")
            self.assertEqual(shown.pop()[0], "Commons · #東京🇯🇵")

    def test_terminal_commons_keeps_the_text_as_it_was_typed(self):
        from harness.tui.commands import Commands

        space, commands, notes, _shown = self._commons_commands()
        space.ensure_room("spaces", creator_id="owner")
        for text in ("a    b", "甲\u3000\u3000乙"):
            Commands.do_commons(commands, f"send spaces {text}")
        Commands.do_commons(commands, "new desk Front  desk")
        Commands.do_commons(commands, "rename desk Front\u3000\u3000desk")
        self.assertEqual([m["text"] for m in space.read_room("spaces")["messages"]], ["a    b", "甲\u3000\u3000乙"])
        self.assertEqual(space.title("desk"), "Front\u3000\u3000desk")
        self.assertEqual(notes[:2], ["#spaces sent", "#spaces sent"])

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
            self.assertEqual(cli.main(["library", "tree", "--identity", "work"]), 0)
        self.assertEqual(given, [["tree", "--identity", "work"]])


del TalkCase


if __name__ == "__main__":
    unittest.main()
