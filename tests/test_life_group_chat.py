"""The groups of Commons and the group chat in the world of an agent (harness_agent.runtime.life_group_chat): what participants send comes
in by the App, what the Agent sends goes out by the App, joining and leaving, and
what was sent while an agent was not running. A real `Service` with a real `CommonsSpace`, and a real `Life` for each agent."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from said import words
from test_life_chat import ECHO, Platform
from test_life_exchange import ExchangeCase, on_host
from test_life_world import until

from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.app.chat import RECEIVED, SENDING
from harness_agent.places.commons import CommonsAccessError
from harness_agent.runtime import life_group_chat
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import NoSuchObject

GROUPS = "/App/group_chat"
TEA = {"platform": "commons", "group": "tea"}
G = f"{GROUPS}/commons:tea"


class GroupCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        for name in ("ada", "bo"):
            self.service.close_life(name)
        self.space = self.service.get_commons()
        self.space.create_room("tea", creator_id="owner", members=["owner", "ada", "bo"])
        self.ada, self.bo = self.start("ada"), self.start("bo")

    def start(self, name):
        life = self.service.life(name)
        self.assertTrue(until(lambda: getattr(life.places.get("commons"), "presence", None)))
        self.settled(life)
        return life

    def say(self, life, text, state="sent", **content):
        """The Agent of a life sends a message in the group. Gives the message once it is known what became of it."""
        return self.becomes(life, self.call(life, GROUPS, "send", group=TEA, content={"text": text, **content}), state)

    def told(self, life):
        """The messages that a tick of the Agent was for, by their paths."""
        return [one.arguments["events"][0]["value"]["object"] for one in self.records(life, program="tick")
                if one.arguments["events"][0]["value"].__class__ is dict and one.arguments["events"][0]["value"].get("kind") == "message"]

    def ask(self, action, **body):
        return json.loads(json.dumps(host.api["commons"](self.server, {"identity": "ada", "action": action, "room": "tea", **body})))

    def messages(self, life, group=G):
        with life._world_lock:
            try:
                there = life.world.resolve(group)
            except NoSuchObject:
                return []
            found = [(int(name), life.world.content(one)) for name, one in life.world.components(there)]
        return [content for _, content in sorted(found, key=lambda one: one[0])]

    def texts(self, life, group=G):
        return [words(message["content"]) for message in self.messages(life, group)]

    def state(self, life, group=G):
        return self.content(life, group)["state"]

    def on_platform(self):
        return [(message["sender"], message["text"]) for message in self.space.read_room("tea", actor_id="owner")["messages"]]


class InTests(GroupCase):
    def test_a_message_of_the_person_at_a_frontend(self):
        self.assertEqual((self.state(self.ada), self.state(self.bo)), ("joined", "joined"))
        posted = self.ask("send", text="@ada tea is ready")["message"]
        for life in (self.ada, self.bo):
            self.assertTrue(until(lambda: self.messages(life)))
            message, = self.messages(life)
            self.assertEqual((message["sender"], message["state"]), (on_host(USER), RECEIVED))
            self.assertEqual({name: message["content"][name] for name in ("id", "seq", "time")} | {"text": words(message["content"])},
                             {name: posted[name] for name in ("text", "id", "seq", "time")})

    def test_the_same_programs_whoever_it_is_from(self):
        self.ask("send", text="first")
        self.assertTrue(until(lambda: self.texts(self.ada) == ["first"]))
        self.settled(self.ada)  # it can come both ways

        def programs(account, number):
            last = self.ada._last_execution()
            self.ask("send", text="hi", actor_id=account)
            self.assertTrue(until(lambda: len(self.messages(self.ada)) == number))
            self.settled(self.ada)
            return [(one.path, one.program, [(change.how, change.path.replace(f"{G}/{number}", "MESSAGE")) for change in one.changed])
                    for one in self.records(self.ada, after=last) if one.path.startswith("/App")]

        by_person = programs("owner", 2)
        self.assertGreater(len(by_person), 2)
        self.assertEqual(by_person, programs("bo", 3))
        self.assertEqual([message["sender"] for message in self.messages(self.ada)][1:], [on_host(USER), on_host("bo")])

    def test_an_event_that_the_connection_repeats(self):
        entries, tell = [], self.ada.tell
        self.ada.places["commons"].tell = lambda place, entry: (entries.append(entry), tell(place, entry))[1]
        self.ask("send", text="once")
        self.assertTrue(until(lambda: self.told(self.ada)))
        again, = [entry for entry in entries if entry["type"] == "commons.message"]
        tell("commons", again)
        self.settled(self.ada)
        self.assertEqual((self.texts(self.ada), self.told(self.ada)), (["once"], [f"{G}/1"]))

    def test_a_message_while_the_agent_is_paused(self):
        self.ada.pause()
        self.ask("send", text="later")
        self.ask("send", text="and later")
        self.assertTrue(until(lambda: len(self.ada.entering()) == 2))
        self.assertEqual(self.texts(self.ada), [])
        self.ada.resume()
        self.assertEqual((self.texts(self.ada), self.told(self.ada)), (["later", "and later"], [f"{G}/1", f"{G}/2"]))
        self.settled(self.ada)
        self.assertEqual(self.texts(self.ada), ["later", "and later"])


class OutTests(GroupCase):
    def test_the_performer_is_asked_twice(self):
        requests, post = [], self.ada.group_chat.post
        self.ada.register_outside("group_chat", "message", lambda request: (requests.append(request), post(request))[1])
        self.say(self.ada, "once")
        first = post(requests[0])
        self.assertEqual(first, post(requests[0]))
        self.settled(self.ada)
        self.settled(self.bo)
        self.assertEqual((self.on_platform(), self.texts(self.ada), self.texts(self.bo)), ([("ada", "once")], ["once"], ["once"]))

    def test_the_platform_does_not_take_it(self):
        with mock.patch.object(self.space, "_append_room_row", side_effect=OSError("the disk is full")):
            self.assertIn("the disk is full", self.say(self.ada, "lost", "not sent")["reason"])
        self.assertIn("no message 'nothing'", self.say(self.ada, "x", "not sent", reply_to="nothing")["reason"])

    def test_what_was_not_answered_when_the_agent_stopped(self):
        """It was posted, and the agent stopped before its world knew: after the start it is there once."""
        with mock.patch.object(self.ada, "_answer_from_outside"), mock.patch.object(self.ada._world_outside, "_answer"):
            self.call(self.ada, GROUPS, "send", group=TEA, content={"text": "just before"})
            self.assertTrue(until(self.on_platform))
            self.assertEqual(self.messages(self.ada)[0]["state"], SENDING)
            self.service.close_life("ada")
        ada = self.start("ada")
        self.assertTrue(until(lambda: self.messages(ada)[0]["state"] == "sent"))
        self.assertEqual((self.texts(ada), self.on_platform()), (["just before"], [("ada", "just before")]))


class MemberTests(GroupCase):
    def test_the_agent_is_removed_and_added(self):
        self.ask("send", text="before")
        self.assertTrue(until(lambda: self.texts(self.ada) == ["before"]))
        self.settled(self.ada)
        self.ask("remove_room_member", member_id="ada")
        self.assertTrue(until(lambda: self.state(self.ada) == "not joined"))
        told = len(self.told(self.ada))
        self.ask("send", text="without ada")
        self.assertTrue(until(lambda: len(self.texts(self.bo)) == 2))
        self.settled(self.ada)
        self.assertEqual((self.state(self.ada), self.texts(self.ada), len(self.told(self.ada))), ("not joined", ["before"], told))
        with self.assertRaisesRegex(ValueError, "not joined"):
            self.call(self.ada, GROUPS, "send", group=TEA, content={"text": "why"})
        # It does not get in by itself again.
        self.call(self.ada, GROUPS, "join", group=TEA)
        self.assertTrue(until(lambda: "reason" in self.content(self.ada, G)))
        self.assertEqual(self.state(self.ada), "not joined")
        self.assertFalse(self.space.has_member("tea", "ada"))

        self.ask("add_room_member", member_id="ada")
        self.assertTrue(until(lambda: self.state(self.ada) == "joined" and len(self.texts(self.ada)) == 2))
        self.assertEqual((self.texts(self.ada), len(self.told(self.ada))), (["before", "without ada"], told))

        self.ask("create_room", room="cake", members=["owner", "bo"])
        self.settled(self.ada)
        self.assertNotIn("commons:cake", self.names(self.ada, GROUPS))
        self.ask("add_room_member", room="cake", member_id="ada")
        self.assertTrue(until(lambda: "commons:cake" in self.names(self.ada, GROUPS)))
        self.assertEqual(self.state(self.ada, f"{GROUPS}/commons:cake"), "joined")
        self.ask("delete_room", room="cake")
        self.assertTrue(until(lambda: self.state(self.ada, f"{GROUPS}/commons:cake") == "not joined"))

    def test_the_agent_leaves_and_joins(self):
        self.ask("create_room", room="open")
        self.assertTrue(until(lambda: "commons:open" in self.names(self.ada, GROUPS)))
        for slug in ("tea", "open"):
            with self.subTest(slug):
                group, path = {"platform": "commons", "group": slug}, f"{GROUPS}/commons:{slug}"
                for program, state, is_in in (("leave", "not joined", False), ("join", "joined", True)):
                    self.assertEqual(self.call(self.ada, GROUPS, program, group=group), path)
                    self.assertTrue(until(lambda: "asked" not in self.content(self.ada, path)))
                    self.settled(self.ada)
                    self.assertEqual((self.state(self.ada, path), "reason" in self.content(self.ada, path)), (state, False))
                    self.assertEqual(self.space.has_member(slug, "ada"), is_in)
                    self.assertTrue(self.space.has_member(slug, "bo"))
                    if slug == "tea":
                        self.assertEqual("ada" in self.ask("room_info")["members"], is_in)
        self.say(self.ada, "back")

    def test_who_was_not_let_in_does_not_get_in(self):
        self.space.create_room("closed", creator_id="owner", members=["owner"])
        for member in ("ada", "presence/x"):
            with self.assertRaises(CommonsAccessError):
                self.space.add_room_member("closed", member, actor_id=member)
        with self.assertRaises(CommonsAccessError):
            self.space.remove_room_member("closed", "ada", actor_id="ada")
        self.space.remove_room_member("tea", "ada", actor_id="ada")
        self.space.remove_room_member("tea", "ada", actor_id="owner")  # it had left, and is not to come back
        with self.assertRaises(CommonsAccessError):
            self.space.add_room_member("tea", "ada", actor_id="ada")
        self.space.remove_room_member("lounge", "bo", actor_id="bo")
        other = type(self.space)(self.space.root)  # read anew
        self.addCleanup(other.close)
        self.assertEqual([other.has_member("lounge", name) for name in ("ada", "bo")], [True, False])


class MissedTests(GroupCase):
    def test_what_was_sent_while_the_agent_was_not_running(self):
        self.ask("send", text="one")
        self.assertTrue(until(lambda: self.texts(self.bo) == ["one"]))
        self.say(self.bo, "two")
        self.settled(self.bo)
        self.service.close_life("bo")
        self.ask("send", text="three")
        self.ask("send", text="@bo four", actor_id="ada")
        bo = self.start("bo")
        self.assertTrue(until(lambda: len(self.texts(bo)) == 4))
        self.settled(bo)
        self.assertEqual(self.texts(bo), ["one", "two", "three", "@bo four"])
        self.assertEqual([message["sender"] for message in self.messages(bo)], [on_host(USER), {"object": "/Agent"}, on_host(USER), on_host("ada")])
        self.assertEqual(self.told(bo), [f"{G}/1"])  # of the others in one event
        last = bo._last_execution()
        bo.group_chat.catch_up()
        self.assertEqual(bo._last_execution(), last)  # there is nothing more to take

        self.ask("send", text="@bo five")
        self.assertTrue(until(lambda: len(self.told(bo)) == 2))
        self.assertEqual(self.texts(bo)[-1], "@bo five")

    def test_a_message_that_came_both_ways(self):
        """It is taken from the platform as an earlier one, and its event comes after that: it is there once."""
        tell, held = self.ada.tell, []
        self.ada.places["commons"].tell = lambda place, entry: held.append((place, entry))
        self.ask("send", text="@ada hello")
        self.assertTrue(until(lambda: held))
        self.ada.group_chat.catch_up()
        self.assertEqual((self.texts(self.ada), self.told(self.ada)), (["@ada hello"], []))
        for place, entry in held * 2:
            tell(place, entry)
        self.assertTrue(until(lambda: self.told(self.ada)))
        self.settled(self.ada)
        self.assertEqual((self.texts(self.ada), len(self.told(self.ada))), (["@ada hello"], 1))

    def test_a_world_that_cannot_be_read(self):
        self.ask("send", text="one")
        self.assertTrue(until(lambda: self.texts(self.bo) == ["one"]))
        self.say(self.bo, "two")
        self.settled(self.bo)
        self.service.close_life("bo")
        (self.bo.identity.directory / "world" / "world.db").write_bytes(b"not a database" * 999)
        bo = self.start("bo")
        self.assertEqual(self.texts(bo), ["one", "two"])
        self.assertEqual([(message["sender"], message["state"]) for message in self.messages(bo)], [(on_host(USER), RECEIVED), (on_host("bo"), RECEIVED)])

    def test_no_more_than_the_last_ones(self):
        self.service.close_life("bo")
        for number in range(life_group_chat.CAUGHT_UP + 5):
            self.space.post_message("tea", str(number), sender_id="owner", sender_name="Owner", from_owner=True)
        started = time.monotonic()
        bo = self.start("bo")
        self.assertTrue(until(lambda: self.texts(bo)))
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual(self.texts(bo), [str(number) for number in range(5, life_group_chat.CAUGHT_UP + 5)])


class OtherTests(GroupCase):
    def test_what_is_not_a_message_does_not_reach_the_world(self):
        kinds, event = [], self.ada._event
        self.ada._event = lambda place, entry: (kinds.append(entry["type"]), event(place, entry))[1]
        posted = self.ask("send", text="hi")["message"]
        self.assertTrue(until(lambda: self.texts(self.ada)))
        self.settled(self.ada)
        last = len(self.records(self.ada))
        self.ask("react", reaction="ok", message_id=posted["id"])
        self.ask("write_file", path="a.txt", content="x")
        self.space.set_presence("bo", "bo", "reading")
        self.assertTrue(until(lambda: {"commons.reaction", "commons.file_updated", "commons.presence"} <= set(kinds)))
        self.assertEqual((kinds.count("commons.message"), len(self.records(self.ada))), (1, last))

    def test_a_group_of_another_platform(self):
        group = {"platform": "elsewhere", "group": "tea"}
        occurred = self.ada.world_event(exchanged("group_chat", "message", participant=on_host("bo"), content={
            "group": group, "message": {"text": "hi"}}), wait=20)
        self.assertTrue(occurred.entered)
        path = self.call(self.ada, GROUPS, "send", group=group, content={"text": "hello"})
        self.assertTrue(until(lambda: self.content(self.ada, path)["state"] == "not sent"))
        self.assertIn("'elsewhere'", self.content(self.ada, path)["reason"])
        self.assertEqual(self.on_platform(), [])


class TwoPlatformsTests(GroupCase):
    """The agent is in a group of Commons and in one of a platform that a package connects. Each is handled by what is for its platform
    (`group_platforms`), and by nothing else."""

    GOPHERS = {"platform": "echo", "group": "group:g"}
    THERE = f"{GROUPS}/echo:group%3Ag"

    def connected(self, life):
        echo = life.places["echo"] = Platform("echo")
        life.channel_kinds["echo"] = ECHO
        return echo

    def heard_there(self, life, text, message):
        life.tell("echo", {"type": "echo.message", "seq": 7, "source": "outside", "things": [message, "group:g"], "data": {
            "chat": "group:g", "from": "echo:u1", "name": "Lin", "text": text, "message": message, "addressed": False, "owner": False}})

    def test_each_message_goes_one_way(self):
        ada, echo = self.ada, self.connected(self.ada)
        asked = []
        send_out, post = ada.world_chat.send_out, ada.group_chat.post
        ada.world_chat.send_out = lambda request: (asked.append(("connected", request.content["group"])), send_out(request))[1]
        ada.group_chat.post = lambda request: (asked.append(("commons", request.content["group"])), post(request))[1]

        self.ask("send", text="tea is ready")
        self.assertTrue(until(lambda: self.texts(ada)))
        self.heard_there(ada, "hello", "msg:1")
        self.assertTrue(until(lambda: len(self.told(ada)) == 2))
        self.settled(ada)
        self.assertEqual(self.told(ada), [f"{G}/1", f"{self.THERE}/1"])
        self.assertEqual((self.texts(ada), self.texts(ada, self.THERE)), (["tea is ready"], ["hello"]))

        for group, text in ((TEA, "to tea"), (self.GOPHERS, "to gophers")):
            path = self.call(ada, GROUPS, "send", group=group, content={"text": text})
            self.assertTrue(until(lambda: self.content(ada, path)["state"] == "sent"), path)
        self.settled(ada)
        self.assertEqual(self.on_platform(), [("owner", "tea is ready"), ("ada", "to tea")])
        self.assertEqual(echo.did, [("echo.send", {"text": "to gophers"}, "group:g")])
        self.assertEqual(asked, [("commons", TEA), ("connected", self.GOPHERS)])
        self.assertEqual((self.texts(ada), self.texts(ada, self.THERE)), (["tea is ready", "to tea"], ["hello", "to gophers"]))
        self.assertEqual(len(self.told(ada)), 2)

    def test_joining_and_leaving(self):
        echo = self.connected(self.ada)
        self.heard_there(self.ada, "hello", "msg:1")
        self.assertTrue(until(lambda: self.texts(self.ada, self.THERE)))
        self.call(self.ada, GROUPS, "leave", group=self.GOPHERS)
        self.assertTrue(until(lambda: "reason" in self.content(self.ada, self.THERE)))
        self.assertIn("'echo'", self.content(self.ada, self.THERE)["reason"])
        self.assertEqual((self.state(self.ada, self.THERE), self.state(self.ada), echo.did), ("joined", "joined", []))
        self.call(self.ada, GROUPS, "leave", group=TEA)
        self.assertTrue(until(lambda: self.state(self.ada) == "not joined"))
        self.assertEqual((self.space.has_member("tea", "ada"), self.state(self.ada, self.THERE)), (False, "joined"))

    def test_a_world_that_cannot_be_read(self):
        """What was said on Commons comes from there again, and the rest from the world that was put aside."""
        self.connected(self.ada)
        self.ask("send", text="tea is ready")
        self.heard_there(self.ada, "hello", "msg:1")
        self.assertTrue(until(lambda: self.texts(self.ada) and self.texts(self.ada, self.THERE)))
        self.settled(self.ada)
        self.service.close_life("ada")
        (self.ada.identity.directory / "world" / "world.db").write_bytes(b"not a database" * 999)
        ada = self.start("ada")
        self.assertEqual((self.texts(ada), self.texts(ada, self.THERE)), (["tea is ready"], ["hello"]))
        kinds = [(one.arguments["events"][0]["value"]["kind"], one.arguments["events"][0]["value"]["object"]) for one in self.records(ada, program="tick")
                 if one.arguments["events"][0]["event"] == "external event"]
        self.assertEqual(sorted(kind for kind in kinds if kind[1].startswith(GROUPS)), [("earlier messages", G), ("joined", f"{GROUPS}/commons:lounge"), ("joined", G), ("kept", self.THERE)])


if __name__ == "__main__":
    unittest.main()
