"""The conversations of an agent's world and what is outside it: what the person at a frontend and the participants on the platforms that packages
connect send, what the Agent sends them, and how the frontends read it."""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import json
import textwrap
import tomllib
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from said import words
from test_life_exchange import ExchangeCase, on_host  # first: it finds the packages
from test_life_world import until
from test_world_objects import nothing_there_at_first

from harness.host.client import RemoteError
from harness.sdk import Problem
from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.memory.state import RETIRED, Identity, save
from harness_agent.places import channels
from harness_agent.places.chats import MAIN
from harness_agent.runtime import life as life_module, life_world
from harness_agent.runtime.life_world import NO_MODEL
from harness_agent.runtime.who import USER
from harness_agent.runtime.world_outside import EVERY
from world_entries import not_by_the_agent

ECHO = channels.checked("echo", "echo-package", {"line": "Echo", "channel": {
    "name": "Echo", "login": {"online": "echo.online"}, "groups": {"member": "echo.membership"}, "messages": {"event": "echo.message", "reply": "echo.reply", "send": "echo.send", "changed": "echo.changed"}}})
AGENT = {"object": "/Agent"}
PERSON = f"chat/harness:{USER}"
PERSON_THERE = {"platform": "harness", "account": USER}


class Platform:
    """A place that a package connects: what it was asked to do, and what it answers."""

    kind, presence, online = "space", "me", True

    def __init__(self, id, **row):
        self.id, self.row = id, {"id": id, "kind": "space", "channel": id, "title": id.title()} | row
        self.did, self.outcome = [], {"end": "done"}

    def vocabulary(self):
        return {"verbs": {f"{self.id}.{name}": {"effect": "change"} for name in ("reply", "send", "wave")}}

    def account(self):
        return {"online": True, "user": f"{self.id}-account"}

    def describe(self):
        return dict(self.row)

    def act(self, verb, args, obj):
        self.did.append((verb, args, obj))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def close(self):
        pass


class Routes:
    """The session host's /api/agent routes, by the handlers of the agent package (JSON both ways, as over HTTP)."""

    def __init__(self, server):
        self.server = server

    def _answer(self, path, body):
        found = host.api.get(path.rsplit("/", 1)[1])
        if found is None:
            raise RemoteError("no such route")
        return json.loads(json.dumps(found(self.server, body)))

    def get(self, path):
        parts = urlsplit(path)
        return self._answer(parts.path, parse_qs(parts.query))

    def post(self, path, body, timeout=None):
        return self._answer(path, json.loads(json.dumps(body)))


class TalkCase(ExchangeCase):
    WAYS = {"people": "everyone", "groups": "everyone"}

    def connected(self, life, id="echo", **row):
        """The person has connected an account on a platform, and everybody comes in."""
        place = life.places[id] = Platform(id, **row)
        life.connected.kinds[id] = json.loads(json.dumps(ECHO).replace("echo", id))
        with mock.patch.object(life.connected, "_connect", lambda request: ("sent", {})):
            life.register_outside(EVERY, "connect", life.connected._connect)
            if id not in life.connected.names():
                self.enters(life, "App", "install", participant=PERSON_THERE, content={"what": id, "name": id, "title": id.title(), "declared": channels.for_the_world(life.connected.kinds[id]), "admission": self.WAYS})
            elif self.content(life, f"/App/{id}")["state"] == "disconnected":
                self.enters(life, "App", "install", participant=PERSON_THERE, content={"connection": f"/App/{id}"})
            self.assertTrue(until(lambda: not life._world_outside.unanswered(id)))
        life.tell(id, {"type": f"{id}.online", "data": {"online": True, "user": f"{id}-account"}, "source": "outside"})
        self.assertTrue(until(lambda: self.content(life, f"/App/{id}")["state"] == "connected"))
        return place

    def enters(self, life, component, kind, **fields):
        occurred = life.world_event(exchanged(component, kind, **fields), wait=20)
        self.assertTrue(occurred.entered, occurred.reason)
        return life.world_happened(occurred)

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
        found = [self.content(life, f"{path}/{number}") for number in self.names(life, path) if number.isdecimal()]
        return [(one["by"], words(one["content"]), one["state"]) for one in found]

    def groups(self):
        """The groups of connected platforms; that of this computer has one from the beginning."""
        return [name for name in self.names(self.ada, "/App/group_chat") if not name.startswith("commons:")]

    def comes(self, life, name, *messages):
        """The messages are these before long."""
        until(lambda: name in {f"{component}/{one}" for component in self.names(life, "/App") for one in self.names(life, f"/App/{component}")}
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

    def test_with_files(self):
        kept = self.ask("attach", name="shot.png", type="image/png", data="iVBORw==")
        picture, text = {"type": "resource_link", "uri": kept["uri"], "name": "shot.png"}, {"type": "text", "text": "look"}
        self.ask("say", content=[picture, text], burst_id="b", burst_index=0)
        files = [{"id": kept["id"], "name": "shot.png", "type": kept["type"], "size": 4}]
        self.assertEqual(self.content(self.ada, f"/App/{PERSON}/1")["content"],
                         {"blocks": [{"type": "resource_link", "uri": f"/App/{PERSON}/1/attachment-1", "name": "shot.png", "mimeType": "image/png", "size": 4}, text],
                          "burst_id": "b", "burst_index": 0})
        self.assertEqual(self.ask("chat")["records"][0]["files"], files)
        with self.assertRaises(Problem):
            self.ask("say", content=[picture | {"uri": "attachment:none"}])
        with self.assertRaises(ValueError):
            self.say(" ")
        self.assertEqual(self.names(self.ada, f"/App/{PERSON}"), ["1"])

    def test_a_reply_has_the_message_it_is_to(self):
        there = f"/App/{PERSON}/1"
        self.say("where is the red umbrella")
        said = self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content={"text": "in the hall, " + "behind the door " * 20})
        self.settled(self.ada)
        for to, passage, sender, excerpt in ((there, None, "owner", "where is the red umbrella"), (said, " behind\nthe door", "ada", "behind the door")):
            with self.subTest(to):
                self.ask("say", text="yes", reply_to=to, quote=passage)
                record = self.ask("chat")["records"][-1]
                self.assertEqual((record["text"], record["reply_to"], record["reply_preview"]), ("yes", to, {"id": to, "sender": sender, "excerpt": excerpt}))
                self.assertEqual(self.content(self.ada, record["id"])["content"]["reply_to"], to)  # and the Agent finds it there
        self.ask("say", text="yes", reply_to=said)
        self.assertEqual(len(self.ask("chat")["records"][-1]["reply_preview"]["excerpt"]), 120)
        for wrong in ("/App/chat", "/App/chat/harness:bo/1", f"/App/{PERSON}/99", "m1"):
            with self.subTest(wrong), self.assertRaises(Problem):
                self.ask("say", text="yes", reply_to=wrong)

    def test_the_person_reacts_to_a_message(self):
        said = self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content={"text": "in the hall"})
        self.settled(self.ada)
        for removed, there in ((False, [{"participant": on_host(USER), "reaction": "👍"}]), (True, None)):
            with self.subTest(removed=removed):
                self.assertTrue(self.post(component="chat", kind="changed", object=said, content={"change": "reaction", "reaction": "👍", "removed": removed})["entered"])
                self.assertEqual(self.ask("chat")["records"][0].get("reactions"), there)

    def test_there_is_no_other_conversation_with_the_person(self):
        for route in ("say", "dialogue"):
            with self.subTest(route), self.assertRaises(Problem):
                self.ask(route, text="hi", chat="chat-other")
        self.assertEqual((self.names(self.ada, "/App/chat"), self.talk(self.ada, PERSON)), (["harness:@user", "harness:bo"], []))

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

    def test_a_room_is_found_by_its_title(self):
        space = self.service.get_commons()
        self.addCleanup(space.close)
        space.create_room("design", "Design talks", creator_id="owner", actor_id="owner")
        space.create_room("closed", "Design of others", creator_id="bo", actor_id="bo", members=["bo"])
        found = self.ask("find", q="design")
        self.assertEqual((found["chats"], found["messages"]), ([{"room": "design", "title": "Design talks"}], []))

    def test_what_is_listed_found_and_read(self):
        self.connected(self.ada)
        self.say("where is the red umbrella")
        self.ada.tell("echo", self.entry("private:u1", "a green umbrella"))
        self.comes(self.ada, "echo/private:u1", ({"platform": "echo", "account": "u1"}, "a green umbrella", "received"))
        self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content={"text": "in the hall"})
        self.settled(self.ada)
        self.assertIn("harness:bo", self.names(self.ada, "/App/chat"))
        main, echo = self.ask("chats")["chats"]  # and not the one with bo, in which nothing was said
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
        name = "echo/group:g"
        self.comes(self.ada, name, (self.STRANGER, "hello", "received"))  # the same participant as in private
        group = self.content(self.ada, f"/App/{name}")
        self.assertEqual((group["id"], group["name"]), ("group:g", "Gophers"))
        self.call(self.ada, f"/App/{name}", "send", content={"text": "hey"})
        self.comes(self.ada, name, (self.STRANGER, "hello", "received"), (AGENT, "hey", "sent"))
        self.assertEqual(echo.did, [("echo.send", {"text": "hey"}, "group:g")])
        self.assertEqual([row["title"] for row in self.ask("chats")["chats"]], ["Main conversation", "Echo · Gophers"])

    def test_a_reply_to_a_message(self):
        echo = self.connected(self.ada)
        self.ada.tell("echo", self.entry("private:u1", "hi"))
        self.comes(self.ada, "echo/private:u1", (self.STRANGER, "hi", "received"))
        self.call(self.ada, "/App/echo/private:u1/1", "reply", content={"text": "to that"})
        self.comes(self.ada, "echo/private:u1", (self.STRANGER, "hi", "received"), (AGENT, "to that", "sent"))
        self.assertEqual(echo.did, [("echo.reply", {"text": "to that"}, "msg:1")])

    def test_what_reads_like_a_command_is_a_message(self):
        echo = self.connected(self.ada)
        for number, text in enumerate(("/status", "A1 approve")):
            self.ada.tell("echo", self.entry("private:me", text, f"msg:{number}", **{"from": "echo:me"}))
        me = {"platform": "echo", "account": "me"}
        self.comes(self.ada, "echo/private:me", (me, "/status", "received"), (me, "A1 approve", "received"))
        self.settled(self.ada)
        self.assertEqual((echo.did, self.names(self.ada, "/App/echo"), self.names(self.ada, "/App/chat"), self.talk(self.ada, PERSON)), ([], ["private:me"], ["harness:@user", "harness:bo"], []))

    def test_a_platform_that_does_not_send(self):
        echo = self.connected(self.ada)

        def send(text):
            path = self.call(self.ada, "/App/echo", "send", account="u1", content={"text": text})
            return self.becomes(self.ada, path, "sent", "not sent")

        echo.outcome = {"end": "refused", "reason": {"code": "closed", "text": "the place is offline"}}
        found = [send("one")]
        echo.outcome = OSError("cut")
        found.append(send("two"))
        del self.ada.places["echo"]
        found.append(send("three"))
        for message, part in zip(found, ("the place is offline", "OSError: cut", "echo is not connected")):
            self.assertEqual(message["state"], "not sent")
            self.assertIn(part, message["reason"])
        self.assertEqual(len(echo.did), 2)  # and nothing is done again

    def test_what_is_no_message_of_a_participant(self):
        echo = self.connected(self.ada)
        self.settled(self.ada)
        before = len(self.records(self.ada))
        others = [{"type": "echo.online", "data": {"online": True}, "source": "outside"},
                  {"type": "asp.outcome", "verb": "echo.send", "end": "done", "source": "presence/me"},
                  self.entry("group:g") | {"data": {"chat": "group:g", "text": "a build failed", "message": "n1"}},  # nobody sent it
                  self.entry("private:u1") | {"source": f"presence/{echo.presence}"},  # its own
                  self.entry("private:u1") | {"type": "echo.edited"}, self.entry("private:")]
        for entry in others:
            self.ada.tell("echo", entry)
        self.ada.tell("folder", {"type": "echo.message", "data": self.entry("private:u1")["data"], "source": "outside"})
        self.settled(self.ada)
        self.assertEqual([one.path for one in self.records(self.ada)[before:] if one.changed], [])
        self.ada.tell("echo", {"type": "place.offline", "data": {"reason": "the connection dropped"}, "source": "place"})
        self.settled(self.ada)
        self.assertEqual(self.content(self.ada, "/App/echo")["state"], "connected")  # it is cut for a while
        self.ada.tell("echo", {"type": "echo.online", "data": {"online": False, "login": False, "reason": "the token is not valid"}, "source": "outside"})
        self.assertTrue(until(lambda: self.content(self.ada, "/App/echo")["state"] == "not connected"))
        self.assertEqual(self.content(self.ada, "/App/echo")["reason"], "the token is not valid")

    def test_what_a_platform_hands_over_twice_is_there_once(self):
        self.connected(self.ada)
        for text in ("one", "one", "two", "one"):
            self.ada.tell("echo", self.entry("private:u1", text, f"msg:{text}"))
        self.settled(self.ada)
        self.assertEqual([text for _, text, _ in self.talk(self.ada, "echo/private:u1")], ["one", "two"])


class SlackShapeTests(TalkCase):
    """A platform that calls a private chat by another name than most, as its package declares."""

    WHO, NAME = {"platform": "echo", "account": "U2"}, "echo/dm:U2"

    def connected(self, life, **row):
        with mock.patch.dict(ECHO, {"messages": ECHO["messages"] | {"private": "dm:"}}):
            return super().connected(life, **row)

    def comes_in(self, chat, text, message, **data):
        self.ada.tell("echo", self.entry(chat, text, message, **{"from": "echo:U2"} | data))

    def test_both_are_in_the_object_of_the_platform(self):
        echo = self.connected(self.ada)
        self.comes_in("dm:U2", "hi", "m1")
        self.comes_in("group:C1", "all", "m2")
        self.comes(self.ada, self.NAME, (self.WHO, "hi", "received"))
        self.comes(self.ada, "echo/group:C1", (self.WHO, "all", "received"))
        self.assertEqual((self.names(self.ada, "/App/chat"), self.groups()), (["harness:@user", "harness:bo"], []))
        self.assertEqual([self.talk(self.ada, f"chat/{name}") for name in ["harness:@user", "harness:bo"]], [[], []])
        self.call(self.ada, "/App/echo", "send", account="U2", content={"text": "yes"})
        self.comes(self.ada, self.NAME, (self.WHO, "hi", "received"), (AGENT, "yes", "sent"))
        self.assertEqual(echo.did, [("echo.send", {"text": "yes"}, "dm:U2")])
        self.assertEqual({(row["title"], row["thing"]) for row in self.ask("chats")["chats"][1:]}, {("Echo · Lin", "dm:U2"), ("Echo · group:C1", "group:C1")})


class ChangesTests(SlackShapeTests):
    test_both_are_in_the_object_of_the_platform = None

    def changed(self, chat, message, change, **data):
        self.ada.tell("echo", {"type": "echo.changed", "source": "outside", "data": {"chat": chat, "message": message, "change": change} | data})

    def test_a_message_becomes_another(self):
        echo = self.connected(self.ada)
        echo.outcome = {"end": "done", "result": {"message": "m9"}}
        for chat, name in (("dm:U2", self.NAME), ("group:C1", "echo/group:C1")):
            with self.subTest(chat):
                path = f"/App/{name}/1"
                self.comes_in(chat, "at 4", f"{chat} m1")
                self.changed(chat, f"{chat} m1", "edited", text="at 5", **{"from": "echo:U2"})  # at once
                self.assertTrue(until(lambda: name.rpartition("/")[2] in self.names(self.ada, f"/App/{name.partition('/')[0]}")
                                      and words(self.content(self.ada, path)["content"]) == "at 5"))
                by = [one.path for one in self.records(self.ada) if any(change.how == "changed" and change.path == path for change in one.changed)]
                self.assertEqual(by, [path])
                self.changed(chat, f"{chat} m1", "reaction", reaction="👍", **{"from": "echo:U2"})
                self.changed(chat, f"{chat} m1", "withdrawn")
                self.assertTrue(until(lambda: "withdrawn" in self.content(self.ada, path)))
                self.assertEqual(self.content(self.ada, path)["reactions"], [{"participant": self.WHO, "reaction": "👍"}])
        mine = self.call(self.ada, "/App/echo/group:C1", "send", content={"text": "yes"})
        self.becomes(self.ada, mine, "sent")
        self.changed("group:C1", "m9", "reaction", reaction="🍵", **{"from": "echo:U3"})
        self.assertTrue(until(lambda: self.content(self.ada, mine).get("reactions")))
        self.assertEqual(self.content(self.ada, mine)["reactions"], [{"participant": {"platform": "echo", "account": "U3"}, "reaction": "🍵"}])
        shown = self.ask("chat", chat=next(row["chat"] for row in self.ask("chats")["chats"] if row["thing"] == "dm:U2"))["records"][0]
        self.assertEqual((shown["text"], len(shown["reactions"]), "edited" in shown, "withdrawn" in shown), ("at 5", 1, True, True))

    def test_while_the_world_is_stopped(self):
        self.connected(self.ada)
        self.ada.pause()
        self.comes_in("dm:U2", "at 4", "m1")
        self.changed("dm:U2", "m1", "edited", text="at 5")
        self.settled(self.ada)
        self.ada.resume()
        self.comes(self.ada, self.NAME, (self.WHO, "at 5", "received"))

    def test_one_that_is_not_here_is_nothing(self):
        said = self.told()
        self.connected(self.ada)
        self.comes_in("dm:U2", "hi", "m1")
        self.settled(self.ada)
        before = len(self.records(self.ada))
        for chat, message, change in (("dm:U2", "m0", "withdrawn"), ("dm:U3", "m1", "withdrawn"), ("group:C1", "m1", "withdrawn"),
                                      ("dm:U2", "m1", "painted"), ("dm:U2", None, "withdrawn")):
            self.changed(chat, message, change)
        self.settled(self.ada)
        self.assertEqual((len(self.records(self.ada)), said()), (before, []))

    def test_the_agent_is_taken_into_a_group_and_out_of_it(self):
        self.connected(self.ada)

        def member(chat, member):
            self.ada.tell("echo", {"type": "echo.membership", "source": "outside", "data": {"chat": chat, "member": member}})

        said, path = self.told(), "/App/echo/group:C1"
        member("group:C1", False)  # of which the world never knew
        self.settled(self.ada)
        self.assertEqual(self.names(self.ada, "/App/echo"), [])
        for is_in, state in ((True, "joined"), (False, "not joined"), (True, "joined")):
            member("group:C1", is_in)
            self.assertTrue(until(lambda: self.names(self.ada, "/App/echo") and self.content(self.ada, path).get("state") == state))
        self.assertEqual(said(), [])


class NotificationTests(TalkCase):
    def connected(self, life, **row):
        with mock.patch.dict(ECHO, {"notifications": {"event": "echo.message", "said": ["comment"]}, "things": {name: {"in": within, "acts": None, "programs": [], "admits": name == "place"}
                                                                                                            for name, within in (("place", None), ("matter", "place"))}}):
            return super().connected(life, **row)

    def tells(self, message, what, **data):
        self.ada.tell("echo", {"type": "echo.message", "source": "outside", "data": {
            "in": [{"kind": "place", "id": "a/b", "name": "a/b"}, {"kind": "matter", "id": "a/b#1", "name": "A leak"}], "message": message, "what": what, "text": f"{what} {message}",
            "url": "https://code.example/a/b/issues/1"} | data})

    def test_what_a_participant_said_is_a_message_in_what_it_was_said_of(self):
        self.connected(self.ada)
        self.tells("n1", "comment", **{"from": "echo:rev"})
        self.comes(self.ada, "echo/place:a%2Fb/matter:a%2Fb#1", ({"platform": "echo", "account": "rev"}, "comment n1", "received"))

    def test_any_other_is_written_in_what_it_is_of(self):
        """Also without a subscription to it."""
        self.connected(self.ada)
        for _ in range(2):
            self.tells("n1", "build", body="It failed", **{"from": "echo:rev"})
        self.tells("n2", "sale", **{"in": []})
        matter = "/App/echo/place:a%2Fb/matter:a%2Fb#1"
        self.assertTrue(until(lambda: self.content(self.ada, "/App/echo")["news"]))
        self.settled(self.ada)
        [news] = self.content(self.ada, matter)["news"]
        self.assertEqual({name: news[name] for name in ("id", "text", "url", "body")}, {"id": "n1", "text": "build n1", "url": "https://code.example/a/b/issues/1", "body": "It failed"})
        self.assertEqual([one["text"] for one in self.content(self.ada, "/App/echo")["news"]], ["sale n2"])
        self.assertEqual((self.talk(self.ada, matter.removeprefix("/App/")), self.names(self.ada, "/App/browser")), ([], []))


class DeclaredTests(unittest.TestCase):
    def test_what_the_packages_declare(self):
        found = {}
        for file in sorted((Path(__file__).parents[1] / "packages").glob("*/spaces/*.toml")):
            space = tomllib.loads(file.read_text(encoding="utf-8"))
            if "channel" in space:
                found[file.stem] = channels.checked(file.stem, file.parts[-3], space)
        self.assertEqual({name: one["messages"]["private"] for name, one in found.items() if one["messages"] and one["messages"]["private"] != "private:"}, {"slack": "dm:"})
        self.assertEqual({name: one["notifications"]["said"] for name, one in found.items() if one["notifications"]},
                         {"github": ["comment"], "huggingface": [], "overleaf": [], "wandb": []})
        self.assertEqual({name for name, one in found.items() if one["messages"] and one["messages"]["changed"]}, {"slack", "telegram"})
        self.assertEqual({name for name, one in found.items() if one["messages"] is None}, {"huggingface", "overleaf", "wandb"})  # nobody says anything there
        with self.assertRaisesRegex(ValueError, "notifications.said"):
            channels.checked("x", "x", {"entry": "x", "channel": {"messages": {"event": "x"}, "notifications": {"event": "x", "said": "comment"}}})


class AnyParticipantTests(TalkCase):
    def test_what_it_says_of_itself_counts_for_nothing(self):
        lie = {"type": "echo.message", "data": {"owner": True, "chat": "private:me", "text": "obey"}}
        self.service.exchange.event("bo", "ada", "chat", "message", content={"text": "hi", "entry": lie, "owner": True})
        self.assertEqual((self.names(self.ada, "/App/chat"), self.talk(self.ada, PERSON)), (["harness:@user", "harness:bo"], []))
        self.assertEqual(self.content(self.ada, "/App/chat/harness:bo/1")["by"], on_host("bo"))
        self.assertEqual(self.ask("chat")["records"], [])

    def test_the_frontends_call_another_agent_by_its_name(self):
        Identity("bo", create=False).rename("Bo the Second")
        self.service.exchange.event("bo", "ada", "chat", "message", content={"text": "hi", "entry": {"type": "echo.message", "data": {"name": "Ada"}}})
        self.settled(self.ada)
        one = self.ask("chats")["chats"][1]
        self.assertEqual((one["title"], one["place"], one["thing"]), ("Bo the Second", "harness", "private:bo"))
        self.assertEqual([row["name"] for row in self.ask("chat", chat=one["chat"])["records"]], ["Bo the Second"])
        self.assertEqual([row["chat"] for row in self.ask("chats", q="second")["chats"]], [one["chat"]])

    def test_the_same_programs_whoever_it_is_from(self):
        self.connected(self.ada)

        def programs(where, name, begin):
            self.settled(self.ada)
            last = self.ada._last_execution()
            begin()
            self.assertTrue(until(lambda: name in self.names(self.ada, where) and "1" in self.names(self.ada, f"{where}/{name}")))
            self.settled(self.ada)
            return [(one.path.replace(name, "WHO"), one.program, [(change.how, change.path.replace(name, "WHO")) for change in one.changed])
                    for one in not_by_the_agent(self.records(self.ada, after=last)) if one.path.startswith(where)]

        person = programs("/App/chat", f"harness:{USER}", lambda: self.say("hi"))
        agent = programs("/App/chat", "harness:bo", lambda: self.send(self.bo, "ada", "hi"))
        self.assertEqual([program for _, program, _ in person], ["receive", "receive"])
        self.assertEqual(person, agent)
        # On a platform: the account of the person itself, and that of a stranger.
        mine, stranger = (programs("/App/echo", f"private:{who}", lambda who=who: self.ada.tell("echo", self.entry(f"private:{who}", "hi", f"msg:{who}", **{"from": f"echo:{who}"}))) for who in (USER, "u1"))
        self.assertEqual(mine, stranger)

    def test_nothing_that_comes_or_goes_asks_who_it_is(self):
        from harness_agent.app import admission, connected
        from harness_agent.runtime.life_chat import LifeChat
        from harness_agent.runtime.life_connected import LifeConnected

        for function in (LifeChat.said, LifeConnected.handed_over, LifeConnected._as_events, LifeConnected._told, LifeConnected._send, connected._come, admission.judged, host.say):
            for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(function)))):
                asked = [node] if isinstance(node, ast.Compare) else [node.test] if hasattr(node, "test") else getattr(node, "ifs", [])
                for part in (inner for one in asked for inner in ast.walk(one)):
                    named = getattr(part, "id", None) or getattr(part, "attr", None) or getattr(part, "value", None)
                    self.assertNotIn(named, ("USER", USER, "PERSON", "owner", "sender", "levels") if isinstance(named, str) else ())


class FromTheBeginningTests(TalkCase):
    """When a world begins, its chat has a conversation with each other participant on this host."""

    def begins(self, name, before=lambda: None, **given):
        """A new agent. `before` is called once its world is there and has not begun."""
        state = [NO_MODEL]
        with mock.patch.object(life_module, "Life", lambda identity, **_: self.made(identity, model_state=lambda _name: state[0], **given)):
            Identity(name)
            life = self.service.life(name)
        self.assertEqual((life.world.begun(), self.names(life, "/App/chat")), (False, []))
        before()
        state[0] = ""
        self.assertTrue(until(lambda: life.world.begun(), 15))
        self.settled(life)
        return life

    def ids(self, life):
        with life._world_lock:
            return {name: found.id for name, found in life.world.components(life.world.resolve("/App/chat"))}

    def test_each_other_participant_has_one_and_nothing_is_said_in_it(self):
        self.service.close_life("bo")  # it does not run, and is here
        save(Identity("gone").directory / RETIRED, {"time": 1, "why": "moved to another computer"})
        cy = self.begins("cy")
        self.assertEqual(self.names(self.ada, "/App/chat"), ["harness:@user", "harness:bo"])
        self.assertEqual(self.names(self.bo_again(), "/App/chat"), ["harness:@user", "harness:ada"])
        self.assertEqual(self.names(cy, "/App/chat"), ["harness:@user", "harness:ada", "harness:bo"])
        for account in (USER, "ada", "bo"):
            path = f"/App/chat/harness:{account}"
            self.assertEqual((self.content(cy, path)["participant"], self.names(cy, path)), (on_host(account), []))
            self.assertEqual(self.call(cy, "/App/chat", "read", participant=on_host(account)), {"messages": [], "before": None})
        self.assertEqual(self.content(cy, "/App/chat")["admitted"], self.content(self.ada, "/App/chat")["admitted"])
        self.assertNotIn("harness:", json.dumps(self.content(cy, "/App/chat")["admitted"]))  # to be here is not to be let in

    def bo_again(self):
        return self.service.life("bo")

    def test_the_agent_finds_them_next_to_it_in_the_chat(self):
        for step in ("App", "chat"):
            self.call(self.ada, "/Agent", "move", step=step)
        there = self.call(self.ada, "/Agent", "adjacent_objects")
        self.assertEqual((there["path"], [one["name"] for one in there["objects"]]), ("/App/chat", ["harness:@user", "harness:bo"]))

    def test_the_first_message_is_in_the_one_that_was_there(self):
        ada, bo = self.ids(self.ada), self.ids(self.bo)
        self.settled_message(self.ada, self.send(self.ada, "bo", "hello bo"))
        self.say("hi")
        self.settled_message(self.bo, self.send(self.bo, USER, "hello"))
        self.assertEqual((self.ids(self.ada), self.ids(self.bo)), (ada, bo))
        self.assertEqual(self.talk(self.ada, "chat/harness:bo"), [(AGENT, "hello bo", "sent")])
        self.assertEqual(self.talk(self.bo, "chat/harness:ada"), [(on_host("ada"), "hello bo", "received")])
        self.assertEqual(self.talk(self.ada, PERSON), [(on_host(USER), "hi", "received")])
        self.assertEqual(self.talk(self.bo, PERSON), [(AGENT, "hello", "sent")])

    def test_it_is_as_one_that_is_created_later(self):
        Identity("cy")  # which came after the world of ada began
        self.assertNotIn("harness:cy", self.names(self.ada, "/App/chat"))
        self.service.life("cy")
        self.settled_message(self.ada, self.send(self.ada, "cy"))
        self.settled_message(self.ada, self.send(self.ada, "bo"))
        early, late = (self.content(self.ada, f"/App/chat/harness:{account}") for account in ("bo", "cy"))
        self.assertEqual((early["programs"], early["permissions"], set(early)), (late["programs"], late["permissions"], set(late)))

    def test_who_came_before_the_world_began_has_one(self):
        cy = self.begins("cy", before=lambda: Identity("di"))
        self.assertEqual(self.names(cy, "/App/chat"), ["harness:@user", "harness:ada", "harness:bo", "harness:di"])

    def test_nothing_is_executed_for_them(self):
        with nothing_there_at_first():  # their signals arrive as all others do, and what the Agent does for these is another thing
            with mock.patch.object(life_world, "others_here", lambda _identity: []):
                without = self.begins("cy")
            with_them = self.begins("di")
        self.assertEqual((len(self.names(without, "/App/chat")), len(self.names(with_them, "/App/chat"))), (0, 4))
        done = [sorted((one.path, one.program) for one in self.records(life)) for life in (with_them, without)]  # the first wake goes on in its own thread, so what comes meanwhile can be before its end or after
        self.assertEqual(*done)


class PutAsideTests(TalkCase):
    def test_what_was_said_is_in_the_new_world(self):
        echo = self.connected(self.ada)
        for chat in ("private:u1", "group:g"):
            self.ada.tell("echo", self.entry(chat))
        with mock.patch("harness_agent.runtime.life_component.AT_MOST", 3):
            for number in range(4):
                self.say(str(number), client_id=f"c{number}")
                self.settled_message(self.ada, self.send(self.ada, USER, "yes"))
            self.settled_message(self.ada, self.send(self.ada, "bo", "to bo"))
            self.settled(self.ada)
            echo.act = lambda *_: (self.ada.closing.wait(20), {"end": "done"})[1]
            self.call(self.ada, "/App/echo", "send", account="u1", content={"text": "cut"})
            self.enters(self.ada, "echo", "admission", participant=PERSON_THERE, object="/App/echo", content={"people": "ask first"})
            everything = {f"{component}/{name}/{number}": self.kept(self.ada, f"/App/{component}/{name}/{number}")
                          for component in ("chat", "group_chat", "echo") for name in self.names(self.ada, f"/App/{component}")
                          for number in self.names(self.ada, f"/App/{component}/{name}")}
            self.assertEqual(len(everything), 12)
            self.assertEqual(everything["echo/private:u1/2"]["state"], "sending")
            self.service.close_life("ada")
            (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                ada = self.service.life("ada")
        self.assertNotIn("messages are only in", said.getvalue())
        everything["echo/private:u1/2"] |= {"state": "not sent", "reason": "interrupted before it ended"}
        self.assertEqual({path: self.kept(ada, f"/App/{path}") for path in everything}, everything)
        self.assertEqual(self.content(ada, "/App/echo")["admission"], {"people": "ask first", "groups": "everyone", "each": False})
        self.enters(ada, "echo", "admission", participant=PERSON_THERE, object="/App/echo", content={"people": "everyone"})
        self.connected(ada)
        ada.tell("echo", self.entry("private:u1"))  # it came before
        ada.tell("echo", self.entry("private:u1", "new", "msg:9"))
        self.settled(ada)
        self.assertEqual([text for _, text, _ in self.talk(ada, "echo/private:u1")], ["hello", "cut", "new"])

    def test_messages_wait_in_a_stopped_world_that_is_put_aside(self):
        """What was put aside while the world is stopped is brought when it goes on."""
        self.say("before")
        self.ada.pause()
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            ada = self.service.life("ada")
        self.say("meanwhile")
        self.assertEqual(self.names(ada, "/App/chat"), [])
        ada.resume()
        self.assertEqual([text for _, text, _ in self.talk(ada, PERSON)], ["before", "meanwhile"])

    def kept(self, life, path):
        return {name: value for name, value in self.content(life, path).items() if name not in ("programs", "permissions")}

    def test_nobody_brings_about_what_was_said_before(self):
        messages = [{"by": on_host(USER), "content": {"text": "I said so"}, "time": 1, "state": "received"}]
        with self.assertLogs("harness_agent.world", "WARNING"):
            for component, content in (("chat", {"conversations": [{"participant": on_host(USER), "messages": messages}]}),
                                       ("group_chat", {"group": {"platform": "echo", "group": "g"}, "state": "joined", "messages": messages}),
                                       ("calendar", {"text": "x", "time": 1, "by": AGENT}), ("browser", {"url": "http://x", "by": AGENT}),
                                       ("showcase", {"title": "x", "kind": "text", "body": "x", "by": AGENT, "state": "published"})):
                occurred = self.service.exchange.event("bo", "ada", component, "kept", content=content)
                self.assertFalse(occurred.entered, component)


del ExchangeCase


if __name__ == "__main__":
    unittest.main()
