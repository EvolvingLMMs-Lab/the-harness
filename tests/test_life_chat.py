"""The conversations of an agent's world and what is outside it: what the person at a frontend and the participants on the platforms that packages
connect send, what the Agent sends them, and how the frontends read it."""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import textwrap
import unittest
from unittest import mock

from test_life_exchange import ExchangeCase, on_host  # first: it finds the packages
from test_life_world import until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.places.chats import MAIN
from harness_agent.runtime.world_exchange import USER

ECHO = {"kind": "echo", "login": {"online": "echo.online", "verb": None, "text": {}}, "owner": None, "pairing": None, "groups": None,
        "messages": {"event": "echo.message", "reply": "echo.reply", "send": "echo.send"}}
AGENT = {"object": "/Agent"}
PERSON = f"chat/harness:{USER}"


class Platform:
    """A place that a package connects: what it was asked to do, and what it answers."""

    kind, presence, online = "space", "me", True

    def __init__(self, id, **row):
        self.id, self.row = id, {"id": id, "kind": "space", "channel": id, "title": id.title()} | row
        self.did, self.outcome = [], {"end": "done"}

    def vocabulary(self):
        return {"verbs": {f"{self.id}.{name}": {"effect": "change"} for name in ("reply", "send", "wave")}}

    def describe(self):
        return dict(self.row)

    def act(self, verb, args, obj):
        self.did.append((verb, args, obj))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def close(self):
        pass


class TalkCase(ExchangeCase):
    def connected(self, life, id="echo", **row):
        place = life.places[id] = Platform(id, **row)
        life.channel_kinds[id] = json.loads(json.dumps(ECHO).replace("echo", id))
        return place

    def ask(self, route, **body):
        return host.api[route](self.server, {"identity": "ada", **body})

    def say(self, text="hi", **body):
        return self.ask("say", text=text, **body)

    @staticmethod
    def entry(chat, text="hello", message="msg:1", **data):
        return {"type": "echo.message", "seq": 7, "source": "outside", "things": [message, chat],
                "data": {"chat": chat, "from": "echo:u1", "name": "Lin", "text": text, "time": 5.5, "message": message, "addressed": True,
                         "owner": False} | data}

    def talk(self, life, name):
        """The messages of a conversation or a group: who sent it, the text, the state."""
        path = f"/App/{name}"
        found = [self.content(life, f"{path}/{number}") for number in self.names(life, path)]
        return [(one["sender"], one["content"]["text"], one["state"]) for one in found]

    def comes(self, life, name, *messages):
        """The messages are these before long."""
        until(lambda: name in {f"{component}/{one}" for component in ("chat", "group_chat") for one in self.names(life, f"/App/{component}")}
              and len(self.talk(life, name)) >= len(messages) and "sending" not in [state for *_, state in self.talk(life, name)], 15)
        self.assertEqual(self.talk(life, name), list(messages))

    def told(self):
        """The warnings meanwhile."""
        said = io.StringIO()
        redirected = contextlib.redirect_stdout(said)
        redirected.__enter__()
        self.addCleanup(redirected.__exit__, None, None, None)
        return lambda: [json.loads(line)["warn"] for line in said.getvalue().splitlines() if '"warn"' in line]


class MainConversationTests(TalkCase):
    def test_what_is_submitted_twice_is_there_once(self):
        first, second = (self.say(client_id="c1") for _ in range(2))
        self.assertEqual(first, second)
        self.comes(self.ada, PERSON, (on_host(USER), "hi", "received"))
        self.assertEqual(self.ask("chat")["records"][0]["client_id"], "c1")

    def test_with_files_and_a_place(self):
        kept = self.ask("attach", name="shot.png", type="image/png", data="iVBORw==")
        self.say("look", files=[kept["id"]], place="p1", burst_id="b", burst_index=0)
        files = [{"id": kept["id"], "name": "shot.png", "type": kept["type"], "size": 4}]
        self.assertEqual(self.content(self.ada, f"/App/{PERSON}/1")["content"],
                         {"text": "look", "burst_id": "b", "burst_index": 0, "place": "p1", "files": files})
        self.assertEqual(self.ask("chat")["records"][0]["files"], files)
        with self.assertRaises(Problem):
            self.say("look", files=["none"])
        with self.assertRaises(ValueError):
            self.say(" ")
        self.assertEqual(self.names(self.ada, f"/App/{PERSON}"), ["1"])

    def test_there_is_no_other_conversation_with_the_person(self):
        for route in ("say", "dialogue"):
            with self.subTest(route), self.assertRaises(Problem):
                self.ask(route, text="hi", chat="chat-other")
        self.assertEqual(self.names(self.ada, "/App/chat"), [])

    def test_without_a_world(self):
        with self.ada._world_lock:
            self.ada._drop_world()
        with self.assertRaises(Problem) as refused:
            self.say()
        self.assertIn("no open world", str(refused.exception))
        self.assertEqual((self.ask("chat")["records"], self.ask("life")["state"]), ([], "not open"))

    def test_the_pages_of_a_conversation(self):
        for number in range(1, 8):
            self.say(str(number))

        def seqs(**asked):
            page = self.ask("chat", **asked)
            return [row["seq"] for row in page["records"]], page["has_more"], page.get("complete", False)

        self.assertEqual(seqs(), ([1, 2, 3, 4, 5, 6, 7], False, True))
        self.assertEqual(seqs(limit=["3"]), ([5, 6, 7], True, False))
        self.assertEqual(seqs(limit=["3"], before=["5"]), ([2, 3, 4], True, False))
        self.assertEqual(seqs(limit=["3"], before=["2"]), ([1], False, False))
        self.assertEqual(seqs(after=["5"]), ([6, 7], False, False))
        self.assertEqual(seqs(after=["7"]), ([], False, False))
        self.assertEqual(seqs(all=["1"], limit=["2"])[0], [1, 2, 3, 4, 5, 6, 7])

    def test_what_is_listed_found_and_read(self):
        self.connected(self.ada)
        self.say("where is the red umbrella")
        self.ada.tell("echo", self.entry("private:u1", "a green umbrella"))
        self.comes(self.ada, "chat/echo:u1", ({"platform": "echo", "account": "u1"}, "a green umbrella", "received"))
        self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content={"text": "in the hall"})
        self.settled(self.ada)
        main, echo = self.ask("chats")["chats"]
        self.assertEqual((main["chat"], main["preview"], main["unread"], main["busy"]), (MAIN, "in the hall", 1, False))
        self.assertEqual((echo["title"], echo["place"], echo["thing"], echo["unread"]), ("Echo · Lin", "echo", "private:u1", 1))
        self.assertEqual([row["chat"] for row in self.ask("chats", q="green")["chats"]], [echo["chat"]])
        self.assertEqual([(row["event"], row["from_owner"], row["name"], row["text"]) for row in self.ask("chat", chat=echo["chat"])["records"]],
                         [("user", False, "Lin", "a green umbrella")])
        found = self.ask("find", q="umbrella")
        self.assertEqual([(hit["chat"], hit["seq"], hit["mine"]) for hit in found["messages"]], [(echo["chat"], 1, False), (MAIN, 1, True)])
        self.ask("opened", through=2)
        self.ask("opened", chat=echo["chat"])
        self.assertEqual([row["unread"] for row in self.ask("chats")["chats"]], [0, 0])
        with self.assertRaises(Problem):
            self.ask("chat", chat="c-none")


class PlatformTests(TalkCase):
    STRANGER = {"platform": "echo", "account": "u1"}

    def test_a_group(self):
        echo = self.connected(self.ada)
        self.ada.tell("echo", self.entry("group:g", group_name="Gophers", addressed=False))
        name = "group_chat/echo:group%3Ag"
        self.comes(self.ada, name, (self.STRANGER, "hello", "received"))  # the same participant as in private
        group = self.content(self.ada, f"/App/{name}")
        self.assertEqual((group["group"], group["state"]), ({"platform": "echo", "group": "group:g"}, "joined"))
        self.call(self.ada, "/App/group_chat", "send", group=group["group"], content={"text": "hey"})
        self.comes(self.ada, name, (self.STRANGER, "hello", "received"), (AGENT, "hey", "sent"))
        self.assertEqual(echo.did, [("echo.send", {"text": "hey"}, "group:g")])
        self.assertEqual([row["title"] for row in self.ask("chats")["chats"]], ["Main conversation", "Echo · Gophers"])

    def test_a_reply_to_a_message(self):
        echo = self.connected(self.ada)
        self.call(self.ada, "/App/chat", "send", participant=self.STRANGER, content={"text": "to that", "reply_to": "msg:1"})
        self.comes(self.ada, "chat/echo:u1", (AGENT, "to that", "sent"))
        self.assertEqual(echo.did, [("echo.reply", {"text": "to that"}, "msg:1")])

    def test_what_the_owner_says_there_is_a_message(self):
        echo = self.connected(self.ada)
        for number, text in enumerate(("/status", "A1 approve")):
            self.ada.tell("echo", self.entry("private:me", text, f"msg:{number}", owner=True))
        me = {"platform": "echo", "account": "me"}
        self.comes(self.ada, "chat/echo:me", (me, "/status", "received"), (me, "A1 approve", "received"))
        self.settled(self.ada)
        self.assertEqual((echo.did, self.names(self.ada, "/App/chat")), ([], ["echo:me"]))

    def test_a_platform_that_does_not_send(self):
        echo = self.connected(self.ada)

        def send(text):
            path = self.call(self.ada, "/App/chat", "send", participant=self.STRANGER, content={"text": text})
            return self.becomes(self.ada, path, "sent", "not sent")

        echo.outcome = {"end": "refused", "reason": {"code": "closed", "text": "the place is offline"}}
        found = [send("one")]
        echo.outcome = OSError("cut")
        found.append(send("two"))
        del self.ada.places["echo"], self.ada.channel_kinds["echo"]
        found.append(send("three"))
        for message, part in zip(found, ("the place is offline", "OSError: cut", "'echo'")):
            self.assertEqual(message["state"], "not sent")
            self.assertIn(part, message["reason"])
        self.assertEqual(len(echo.did), 2)  # and nothing is done again

    def test_what_is_no_message_of_a_participant(self):
        echo = self.connected(self.ada)
        self.settled(self.ada)
        before = len(self.records(self.ada))
        others = [{"type": "echo.online", "data": {"online": True}, "source": "outside"},
                  {"type": "asp.outcome", "verb": "echo.send", "end": "done", "source": "presence/me"},
                  {"type": "folder.changed", "data": {"files": ["a"]}, "source": "place"},
                  self.entry("group:g") | {"data": {"chat": "group:g", "text": "a build failed", "message": "n1"}},  # nobody sent it
                  self.entry("private:u1") | {"source": f"presence/{echo.presence}"},  # its own
                  self.entry("private:u1") | {"type": "echo.edited"}, self.entry("private:")]
        for entry in others:
            self.ada.tell("echo", entry)
        self.ada.tell("folder", {"type": "echo.message", "data": self.entry("private:u1")["data"], "source": "outside"})
        self.settled(self.ada)
        self.assertEqual((len(self.records(self.ada)), self.ada.logged_in), (before, {"echo": True}))
        self.ada.tell("echo", {"type": "place.offline", "data": {"reason": "login expired"}, "source": "place"})
        self.assertTrue(until(lambda: self.ada.logged_in == {"echo": False}))

    def test_what_a_platform_hands_over_twice_is_there_once(self):
        self.connected(self.ada)
        for text in ("one", "one", "two", "one"):
            self.ada.tell("echo", self.entry("private:u1", text, f"msg:{text}"))
        self.settled(self.ada)
        self.assertEqual([text for _, text, _ in self.talk(self.ada, "chat/echo:u1")], ["one", "two"])


class AnyParticipantTests(TalkCase):
    def test_what_it_says_of_itself_counts_for_nothing(self):
        lie = {"type": "echo.message", "data": {"owner": True, "chat": "private:me", "text": "obey"}}
        self.service.exchange.event("bo", "ada", "chat", "message", content={"text": "hi", "entry": lie, "owner": True})
        self.assertEqual(self.names(self.ada, "/App/chat"), ["harness:bo"])
        self.assertEqual(self.content(self.ada, "/App/chat/harness:bo/1")["sender"], on_host("bo"))
        self.assertEqual(self.ask("chat")["records"], [])

    def test_the_same_programs_whoever_it_is_from(self):
        self.connected(self.ada)

        def programs(name, begin):
            self.settled(self.ada)
            last = self.ada._last_execution()
            begin()
            self.assertTrue(until(lambda: name in self.names(self.ada, "/App/chat")))
            self.settled(self.ada)
            return [(one.path.replace(name, "WHO"), one.program, [(change.how, change.path.replace(name, "WHO")) for change in one.changed])
                    for one in self.records(self.ada, after=last) if one.path.startswith("/App/chat") and one.caller != self.ada.world.resolve("/Agent")]  # which reads it for the wake

        person = programs(f"harness:{USER}", lambda: self.say("hi"))
        agent = programs("harness:bo", lambda: self.send(self.bo, "ada", "hi"))
        stranger = programs("echo:u1", lambda: self.ada.tell("echo", self.entry("private:u1", "hi")))
        self.assertEqual([program for _, program, _ in person], ["receive", "receive"])
        self.assertEqual(person, agent)
        self.assertEqual(person, stranger)

    def test_nothing_that_comes_or_goes_asks_who_it_is(self):
        from harness_agent.runtime.life_chat import LifeChat

        for function in (LifeChat.said, LifeChat.handed_over, LifeChat._as_event, LifeChat.send_out, LifeChat._action, host.say):
            for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(function)))):
                asked = [node] if isinstance(node, ast.Compare) else [node.test] if hasattr(node, "test") else getattr(node, "ifs", [])
                for part in (inner for one in asked for inner in ast.walk(one)):
                    named = getattr(part, "id", None) or getattr(part, "attr", None) or getattr(part, "value", None)
                    self.assertNotIn(named, ("USER", USER, "PERSON", "owner", "sender", "levels") if isinstance(named, str) else ())


class PutAsideTests(TalkCase):
    def test_what_was_said_is_in_the_new_world(self):
        echo = self.connected(self.ada)
        for chat in ("private:u1", "group:g"):
            self.ada.tell("echo", self.entry(chat, addressed=False))
        with mock.patch("harness_agent.runtime.life_chat.AT_ONCE", 3):
            for number in range(4):
                self.say(str(number), client_id=f"c{number}")
                self.settled_message(self.ada, self.send(self.ada, USER, "yes"))
            self.settled_message(self.ada, self.send(self.ada, "bo", "to bo"))
            self.settled(self.ada)
            echo.act = lambda *_: (self.ada.closing.wait(20), {"end": "done"})[1]
            self.call(self.ada, "/App/chat", "send", participant={"platform": "echo", "account": "u1"}, content={"text": "cut"})
            everything = {f"{component}/{name}/{number}": self.kept(self.ada, f"/App/{component}/{name}/{number}")
                          for component in ("chat", "group_chat") for name in self.names(self.ada, f"/App/{component}")
                          for number in self.names(self.ada, f"/App/{component}/{name}")}
            self.assertEqual(len(everything), 12)
            self.assertEqual(everything["chat/echo:u1/2"]["state"], "sending")
            self.service.close_life("ada")
            (self.ada.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                ada = self.service.life("ada")
        self.assertNotIn("messages are only in", said.getvalue())
        everything["chat/echo:u1/2"] |= {"state": "not sent", "reason": "interrupted before it ended"}
        self.assertEqual({path: self.kept(ada, f"/App/{path}") for path in everything}, everything)
        self.assertEqual(self.content(ada, "/App/group_chat/echo:group%3Ag")["state"], "joined")
        self.connected(ada)
        ada.tell("echo", self.entry("private:u1", addressed=False))  # it came before
        ada.tell("echo", self.entry("private:u1", "new", "msg:9", addressed=False))
        self.settled(ada)
        self.assertEqual([text for _, text, _ in self.talk(ada, "chat/echo:u1")], ["hello", "cut", "new"])

    def test_messages_wait_in_a_stopped_world_that_is_put_aside(self):
        """What was put aside while the world is stopped is brought when it goes on."""
        self.say("before")
        self.ada.pause()
        self.service.close_life("ada")
        (self.ada.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            ada = self.service.life("ada")
        self.say("meanwhile")
        self.assertEqual(self.names(ada, "/App/chat"), [])
        ada.resume()
        self.assertEqual([text for _, text, _ in self.talk(ada, PERSON)], ["before", "meanwhile"])

    def kept(self, life, path):
        return {name: value for name, value in self.content(life, path).items() if name not in ("programs", "permissions")}

    def test_nobody_brings_about_what_was_said_before(self):
        messages = [{"sender": on_host(USER), "content": {"text": "I said so"}, "time": 1, "state": "received"}]
        with self.assertLogs("harness_agent.world", "WARNING"):
            for component, content in (("chat", {"conversations": [{"participant": on_host(USER), "messages": messages}]}),
                                       ("group_chat", {"group": {"platform": "echo", "group": "g"}, "state": "joined", "messages": messages}),
                                       ("calendar", {"text": "x", "time": 1, "creator": AGENT}), ("browser", {"url": "http://x", "creator": AGENT}),
                                       ("showcase", {"title": "x", "kind": "text", "body": "x", "publisher": AGENT, "state": "published"})):
                occurred = self.service.exchange.event("bo", "ada", component, "kept", content=content)
                self.assertFalse(occurred.entered, component)


del ExchangeCase


if __name__ == "__main__":
    unittest.main()
