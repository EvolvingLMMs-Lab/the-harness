"""The groups of Commons and the group chat in the world of an agent (harness_agent.runtime.life_group_chat): what participants send comes
in by the App and goes on to the behaviour tree as before, what the Agent sends goes out by the App, joining and leaving, and
what was sent while an agent was not running. A real `Service` with a real `CommonsSpace`, and a real `Life` for each agent."""

from __future__ import annotations

import json
import threading
import time
import unittest
from unittest import mock

from test_life_chat import ECHO, Platform
from test_life_exchange import ExchangeCase, on_host
from test_life_world import _Model, until

from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.app.chat import RECEIVED, SENDING
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsAccessError
from harness_agent.runtime import life as life_module, life_group_chat
from harness_agent.runtime.life import Life
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import NoSuchObject

GROUPS = "/App/group_chat"
TEA = {"platform": "commons", "group": "tea"}
G = f"{GROUPS}/commons:tea"
CHAT = "place-commons-room-tea"  # of the group, for the tree and the model


class GroupCase(ExchangeCase):
    def setUp(self):
        self.asked = []  # who asked the model, once for each time

        def life(identity, **given):
            class Counted(_Model):
                def complete(counted, system, messages, **more):
                    self.asked.append(identity.id)
                    return super().complete(system, messages, **more)

            return Life(identity, **given | {"model": lambda *a, **k: Counted(), "orient_on_start": False, "model_ready": None,
                                          "model_entry_ready": None, "runner_factory": None})

        super().setUp()
        mocked = mock.patch.object(life_module, "Life", life)
        mocked.start()
        self.addCleanup(mocked.stop)
        for name in ("ada", "bo"):
            self.service.close_life(name)
        self.space = self.service.get_commons()
        self.space.create_room("tea", creator_id="owner", members=["owner", "ada", "bo"])
        self.ada, self.bo = self.start("ada"), self.start("bo")

    def start(self, name):
        life = self.service.life(name)
        self.assertTrue(until(lambda: getattr(life.places.get("commons"), "presence", None)))
        self.settled(life)
        life._chat_of("commons", {"data": {"chat": "room:tea", "group_name": "#Tea"}})  # as with the first message there
        return life

    def settled(self, life):
        """The loop has nothing to do, and no turn goes on."""
        self.assertTrue(until(lambda: self.still(life)))

    @staticmethod
    def still(life):
        for _ in range(4):
            if not life.inbox.empty() or life.busy or life._loop_planned_wake is None:
                return False
            time.sleep(0.1)
        return True

    def wakes(self, life):
        """What the model was woken for in the group, once for each turn."""
        return [row for row in life.chats.read(CHAT) if row["event"] == "woken"]

    def ask(self, action, **body):
        return json.loads(json.dumps(host.api["commons"](self.server, {"identity": "ada", "action": action, "room": "tea", **body})))

    def told(self, life):
        """The events of messages that the behaviour tree of a life is given from now on. One that waited is given again, as the same
        row of the chat."""
        events, route = [], life._route

        def routed(chat, event, *more, **named):
            if event.get("kind") == "commons.message" and event["seq"] not in [known["seq"] for _, known in events]:
                events.append((chat, json.loads(json.dumps(event))))
            return route(chat, event, *more, **named)

        life._route = routed
        return events

    def messages(self, life, group=G):
        with life._world_lock:
            try:
                there = life.world.resolve(group)
            except NoSuchObject:
                return []
            found = [(int(name), life.world.content(one)) for name, one in life.world.components(there)]
        return [content for _, content in sorted(found, key=lambda one: one[0])]

    def texts(self, life, group=G):
        return [message["content"]["text"] for message in self.messages(life, group)]

    def state(self, life, group=G):
        return self.content(life, group)["state"]

    def on_platform(self):
        return [(message["sender"], message["text"]) for message in self.space.read_room("tea", actor_id="owner")["messages"]]


class InTests(GroupCase):
    def test_a_message_of_the_person_at_a_frontend(self):
        told = {life.identity.id: self.told(life) for life in (self.ada, self.bo)}
        self.assertEqual((self.state(self.ada), self.state(self.bo)), ("joined", "joined"))
        before = self.ada.clock()
        posted = self.ask("send", text="@ada tea is ready")["message"]
        for life in (self.ada, self.bo):
            self.assertTrue(until(lambda: self.messages(life)))
            message, = self.messages(life)
            self.assertEqual((message["sender"], message["state"]), (on_host(USER), RECEIVED))
            self.assertEqual({name: message["content"][name] for name in ("text", "id", "seq", "time")},
                             {name: posted[name] for name in ("text", "id", "seq", "time")})
        self.assertTrue(until(lambda: all(told.values()) and "ada" in self.asked))
        self.settled(self.ada)
        self.settled(self.bo)

        # The event as it was before the message went by the world.
        (chat, event), = told["ada"]
        self.assertEqual(chat, CHAT)
        self.assertGreaterEqual(event.pop("time"), before)
        row = next(row for row in self.ada.chats.read(CHAT) if row["seq"] == event["seq"])
        self.assertEqual((row["event"], row["kind"], row["place"], row["data"], row["addressed"]),
                         ("event", "commons.message", "commons", event["data"], True))
        self.assertEqual(event, {
            "seq": event["seq"], "kind": "commons.message", "scope": "world", "place": "commons", "addressed": True, "end": None,
            "verb": None, "own": False, "provenance": "owner", "others": True,
            "data": {"chat": "room:tea", "group_name": "#Tea", "room": "tea", "id": posted["id"], "seq": 1, "from": "owner", "sender": "owner",
                     "name": "Owner", "owner": True, "others": True, "addressed": True, "mentions": ["ada"], "text": "@ada tea is ready",
                     "has_shared_artifact": False, "time": posted["time"]}})
        self.assertEqual([event["addressed"] for _, event in told["bo"]], [False])
        self.assertEqual(len(self.wakes(self.ada)), 1)

    def test_the_answer_to_a_message(self):
        first = self.ask("send", text="who is coming?")["message"]
        told = self.told(self.ada)
        self.ask("send", text="me", reply_to=first["id"], actor_id="bo")
        self.assertTrue(until(lambda: any(event["data"]["text"] == "me" for _, event in told)))
        data, preview = told[-1][1]["data"], {"id": first["id"], "sender": "owner", "name": "Owner", "excerpt": "who is coming?"}
        self.assertEqual((data["reply_to"], data["reply_preview"], data["sender"], data["owner"]), (first["id"], preview, "bo", False))
        self.assertEqual(told[-1][1]["provenance"], "peer")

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
                    for one in self.records(self.ada, after=last)]

        by_person = programs("owner", 2)
        self.assertGreater(len(by_person), 3)
        self.assertEqual(by_person, programs("bo", 3))
        self.assertEqual([message["sender"] for message in self.messages(self.ada)][1:], [on_host(USER), on_host("bo")])

    def test_an_event_that_the_connection_repeats(self):
        entries, tell = [], self.ada.tell
        self.ada.places["commons"].tell = lambda place, entry: (entries.append(entry), tell(place, entry))[1]
        told = self.told(self.ada)
        self.ask("send", text="once")
        self.assertTrue(until(lambda: told))
        again, = [entry for entry in entries if entry["type"] == "commons.message"]
        tell("commons", again)
        self.settled(self.ada)
        self.assertEqual((self.texts(self.ada), len(told)), (["once"], 1))

    def test_a_message_while_the_agent_is_paused(self):
        told = self.told(self.ada)
        self.ada.pause()
        self.ask("send", text="later")
        self.assertTrue(until(lambda: self.ada.waiting.get(CHAT)))
        self.assertEqual(([event["data"]["text"] for event in self.ada.waiting[CHAT]], self.texts(self.ada), told), (["later"], ["later"], []))
        self.assertNotIn("ada", self.asked)
        self.ada.resume()
        self.assertTrue(until(lambda: "ada" in self.asked))
        self.settled(self.ada)
        self.assertEqual((len(self.wakes(self.ada)), self.texts(self.ada)), (1, ["later"]))


class OutTests(GroupCase):
    def tools(self, life):
        """The two tools of the model that send in a group."""
        return (("send", lambda text, **more: life.send_message(CHAT, {"text": text, "force": True, **more})),
                ("commons", lambda text, **more: life.commons_action(CHAT, {"op": "send", "room": "tea", "text": text, "force": True, **more})))

    def test_both_tools_send_by_the_world(self):
        told_ada, told_bo = self.told(self.ada), self.told(self.bo)
        post, go = self.space.post_message, threading.Event()
        self.addCleanup(go.set)
        self.space.post_message = lambda *a, **k: (go.wait(20), post(*a, **k))[1]
        for number, (name, send) in enumerate(self.tools(self.ada), 1):
            with self.subTest(name):
                go.clear()
                answers = []
                thread = threading.Thread(target=lambda: answers.append(send(f"by {name}")))
                thread.start()
                self.assertTrue(until(lambda: len(self.messages(self.ada)) == number))
                self.assertEqual(self.messages(self.ada)[-1]["state"], SENDING)
                self.assertEqual(len(self.on_platform()), number - 1)
                go.set()
                thread.join(20)
                posted = self.space.read_room("tea", actor_id="owner")["messages"][-1]
                answer, = answers
                self.assertTrue(answer["ok"])
                if name == "send":
                    self.assertEqual(set(answer), {"ok", "id", "room", "seq", "time"})
                    self.assertEqual((answer["id"], answer["seq"], answer["room"]), (posted["id"], posted["seq"], "tea"))
                else:
                    self.assertEqual(set(answer), {"ok", "message"})
                    self.assertEqual({key: value for key, value in answer["message"].items() if key in posted},
                                     {key: posted[key] for key in answer["message"] if key in posted})
                self.assertTrue(until(lambda: self.messages(self.ada)[-1]["state"] == "sent"))
                sent = self.messages(self.ada)[-1]
                self.assertEqual((sent["sender"], sent["content"]), ({"object": "/Agent"}, {"text": f"by {name}", "id": posted["id"], "seq": posted["seq"]}))
                self.assertTrue(until(lambda: len(self.messages(self.bo)) == number))
                self.assertEqual(self.messages(self.bo)[-1]["sender"], on_host("ada"))
        self.settled(self.ada)
        self.settled(self.bo)
        self.assertEqual(self.on_platform(), [("ada", "by send"), ("ada", "by commons")])
        self.assertEqual(self.texts(self.ada), ["by send", "by commons"])  # and not a second time as another's
        self.assertEqual((told_ada, [event["data"]["sender"] for _, event in told_bo]), ([], ["ada", "ada"]))

    def test_what_a_check_stops_is_not_in_the_world(self):
        self.ada.set_commons_policy("off")
        still = self.disk(self.ada)
        for name, send in self.tools(self.ada):
            with self.subTest(name):
                self.assertIn("policy", send("hi")["error"])
        self.assertIn("policy", self.refused(self.ada, "call", path=GROUPS, program="send", arguments={"group": TEA, "content": {"text": "hi"}}))
        for program in ("join", "leave"):
            self.assertIn("policy", self.refused(self.ada, "call", path=GROUPS, program=program, arguments={"group": TEA}))
        self.assertEqual((self.disk(self.ada), self.on_platform()), (still, []))

        self.ada.set_commons_policy("do")
        self.ada.pause()  # so that no turn goes on in the group
        self.ask("send", text="news")
        self.assertTrue(until(lambda: self.texts(self.ada) == ["news"]))
        self.settled(self.ada)
        for name, send in self.tools(self.ada):
            with self.subTest(name):
                self.ada._session(CHAT)._turn_commons_seq = 0  # as of a turn that began before the news
                self.assertTrue(send("stale", force=False).get("stale"))
        self.assertEqual(self.texts(self.ada), ["news"])

    def test_the_performer_is_asked_twice(self):
        requests, post = [], self.ada.group_chat.post
        self.ada.register_outside("group_chat", "message", lambda request: (requests.append(request), post(request))[1])
        self.assertTrue(self.ada.send_message(CHAT, {"text": "once"})["ok"])
        first = post(requests[0])
        self.assertEqual(first, post(requests[0]))
        self.settled(self.ada)
        self.assertEqual((self.on_platform(), self.texts(self.ada), self.texts(self.bo)), ([("ada", "once")], ["once"], ["once"]))

    def test_a_key_that_the_platform_knows_sends_nothing_again(self):
        for name, send in self.tools(self.ada):
            with self.subTest(name):
                first, second = (send(f"by {name}", idempotency_key=f"key {name}") for _ in range(2))
                self.assertNotIn("deduplicated", first)
                self.assertTrue(second["deduplicated"])
        self.settled(self.ada)
        self.assertEqual((len(self.on_platform()), self.texts(self.ada)), (2, ["by send", "by commons"]))

    def test_the_platform_does_not_take_it(self):
        for number, (name, send) in enumerate(self.tools(self.ada), 1):
            with self.subTest(name), mock.patch.object(self.space, "_append_room_row", side_effect=OSError("the disk is full")):
                answer = send("lost")
                self.assertFalse(answer["ok"])
                self.assertIn("the disk is full", answer["error"])
                self.assertTrue(until(lambda: self.messages(self.ada)[-1]["state"] == "not sent"))
                self.assertIn("the disk is full", self.messages(self.ada)[-1]["reason"])
                self.assertEqual(len(self.messages(self.ada)), number)
        for name, send in self.tools(self.ada):
            with self.subTest(name):
                answer = self.ada.send_message(CHAT, {"text": "x", "reply_to": "nothing"})
                self.assertIn("no message 'nothing'", answer["error"])
                answer = send("x", force=False, expected_seq=9)
                self.assertEqual((answer["ok"], answer["expected_seq"]), (False, 9))

    def test_what_was_not_answered_when_the_agent_stopped(self):
        """It was posted, and the agent stopped before its world knew: after the start it is there once."""
        with mock.patch.object(self.ada, "_answer_from_outside"), mock.patch.object(self.ada._world_outside, "_answer"):
            self.assertTrue(self.ada.send_message(CHAT, {"text": "just before"})["ok"])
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
        told = self.told(self.ada)
        self.ask("send", text="without ada")
        self.assertTrue(until(lambda: len(self.texts(self.bo)) == 2))
        self.settled(self.ada)
        self.assertEqual((self.state(self.ada), self.texts(self.ada), told), ("not joined", ["before"], []))
        self.assertFalse(self.ada.send_message(CHAT, {"text": "why"})["ok"])
        for arguments in ({"group": TEA, "content": {"text": "why"}},):
            self.refused(self.ada, "call", path=GROUPS, program="send", arguments=arguments)
        with self.ada._world_lock, self.assertRaisesRegex(ValueError, "not joined"):  # the group itself refuses too
            self.ada._agent_in_world().call(GROUPS, "send", {"group": TEA, "content": {"text": "why"}})
        # It does not get in by itself again.
        self.call(self.ada, GROUPS, "join", group=TEA)
        self.assertTrue(until(lambda: "reason" in self.content(self.ada, G)))
        self.assertEqual(self.state(self.ada), "not joined")
        self.assertFalse(self.space.has_member("tea", "ada"))

        self.ask("add_room_member", member_id="ada")
        self.assertTrue(until(lambda: self.state(self.ada) == "joined" and len(self.texts(self.ada)) == 2))
        self.assertEqual((self.texts(self.ada), told), (["before", "without ada"], []))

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
        self.assertTrue(self.ada.send_message(CHAT, {"text": "back"})["ok"])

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
        self.assertTrue(self.bo.send_message(CHAT, {"text": "two", "force": True})["ok"])
        self.settled(self.bo)
        self.service.close_life("bo")
        self.ask("send", text="three")
        self.ask("send", text="@bo four", actor_id="ada")
        self.asked.clear()
        told, place_event = [], Life._place_event

        def seen(life, place, entry):
            told.append((life.identity.id, entry.get("type")))
            return place_event(life, place, entry)

        with mock.patch.object(Life, "_place_event", seen):
            bo = self.start("bo")
            self.assertTrue(until(lambda: len(self.texts(bo)) == 4))
            self.settled(bo)
        self.assertEqual(self.texts(bo), ["one", "two", "three", "@bo four"])
        self.assertEqual([message["sender"] for message in self.messages(bo)], [on_host(USER), {"object": "/Agent"}, on_host(USER), on_host("ada")])
        self.assertEqual(([one for one in told if one == ("bo", "commons.message")], self.asked.count("bo")), ([], 0))
        self.assertIn("earlier messages", [one.arguments["value"]["kind"] for one in self.records(bo, program="receive") if one.path == "/Agent"])
        last = bo._last_execution()
        bo.group_chat.catch_up()
        self.assertEqual(bo._last_execution(), last)  # there is nothing more to take

        told = self.told(bo)
        self.ask("send", text="@bo five")
        self.assertTrue(until(lambda: told))
        self.assertEqual((self.texts(bo)[-1], len(told)), ("@bo five", 1))

    def test_a_message_that_came_both_ways(self):
        """It is taken from the platform as an earlier one, and its event comes after that: the tree is told of it, once."""
        tell, held = self.ada.tell, []
        self.ada.places["commons"].tell = lambda place, entry: held.append((place, entry))
        told = self.told(self.ada)
        self.ask("send", text="@ada hello")
        self.assertTrue(until(lambda: held))
        self.ada.group_chat.catch_up()
        self.assertEqual((self.texts(self.ada), told), (["@ada hello"], []))
        for place, entry in held * 2:
            tell(place, entry)
        self.assertTrue(until(lambda: told))
        self.settled(self.ada)
        self.assertEqual((self.texts(self.ada), len(told)), (["@ada hello"], 1))

    def test_a_world_that_cannot_be_read(self):
        self.ask("send", text="one")
        self.assertTrue(until(lambda: self.texts(self.bo) == ["one"]))
        self.assertTrue(self.bo.send_message(CHAT, {"text": "two", "force": True})["ok"])
        self.settled(self.bo)
        self.service.close_life("bo")
        (self.bo.identity.directory / "world" / "world.db").write_bytes(b"not a database" * 999)
        self.asked.clear()
        bo = self.start("bo")
        self.assertEqual(self.texts(bo), ["one", "two"])
        self.assertEqual([(message["sender"], message["state"]) for message in self.messages(bo)], [(on_host(USER), RECEIVED), (on_host("bo"), RECEIVED)])
        self.assertEqual(self.asked.count("bo"), 0)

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
    def test_what_is_not_a_message_goes_on_as_before(self):
        kinds, place_event = [], self.ada._place_event
        self.ada._place_event = lambda place, entry: (kinds.append(entry["type"]), place_event(place, entry))[1]
        posted = self.ask("send", text="hi")["message"]
        self.assertTrue(until(lambda: self.texts(self.ada)))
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

    def test_other_participants_do_not_reach_the_world_of_the_agent(self):
        self.assertIn("error", self.ada.world_action(CHAT, {"op": "call", "path": GROUPS, "program": "leave", "arguments": {"group": TEA}}))
        path = self.call(self.ada, GROUPS, "send", group=TEA, content={"text": "from the main chat"})
        self.assertTrue(until(lambda: self.content(self.ada, path)["state"] == "sent"))
        self.assertEqual(self.on_platform(), [("ada", "from the main chat")])
        self.assertEqual(self.do(self.ada, "wait", path=path, seconds=5)["kind"], "sent")
        self.assertIn(MAIN, self.ada._world_known)


class TwoPlatformsTests(GroupCase):
    """The agent is in a group of Commons and in one of a platform that a package connects. Each is handled by what is for its platform
    (`group_platforms`), and by nothing else."""

    GOPHERS = {"platform": "echo", "group": "group:g"}
    THERE = f"{GROUPS}/echo:group%3Ag"
    WINDOW = "place-echo-group-g"

    def connected(self, life):
        echo = life.places["echo"] = Platform("echo")
        life.channel_kinds["echo"] = ECHO
        life.check = lambda *_, **__: ("allow", "")
        return echo

    def heard_there(self, life, text, message):
        life.tell("echo", {"type": "echo.message", "seq": 7, "source": "outside", "things": [message, "group:g"], "data": {
            "chat": "group:g", "from": "echo:u1", "name": "Lin", "text": text, "message": message, "addressed": False, "owner": False}})

    def test_each_message_goes_one_way(self):
        ada, echo = self.ada, self.connected(self.ada)
        told, asked, place_event = [], [], ada._place_event
        ada._place_event = lambda place, entry: (entry["type"].endswith(".message") and entry["data"]["from"] != "ada"
                                                 and told.append((place, entry["data"]["text"])), place_event(place, entry))[1]
        send_out, post = ada.world_chat.send_out, ada.group_chat.post
        ada.world_chat.send_out = lambda request: (asked.append(("connected", request.content["group"])), send_out(request))[1]
        ada.group_chat.post = lambda request: (asked.append(("commons", request.content["group"])), post(request))[1]

        self.ask("send", text="tea is ready")
        self.assertTrue(until(lambda: told))
        self.heard_there(ada, "hello", "msg:1")
        self.assertTrue(until(lambda: len(told) == 2))
        self.settled(ada)
        self.assertEqual(told, [("commons", "tea is ready"), ("echo", "hello")])
        self.assertEqual((self.texts(ada), self.texts(ada, self.THERE)), (["tea is ready"], ["hello"]))

        for group, text in ((TEA, "to tea"), (self.GOPHERS, "to gophers")):
            path = self.call(ada, GROUPS, "send", group=group, content={"text": text})
            self.assertTrue(until(lambda: self.content(ada, path)["state"] == "sent"), path)
        self.assertTrue(ada.send_message(CHAT, {"text": "to tea again", "force": True})["ok"])
        self.assertEqual(ada.act(self.WINDOW, "echo.send", "group:g", {"text": "to gophers again"}), {"end": "done"})
        self.settled(ada)
        self.assertEqual(self.on_platform(), [("owner", "tea is ready"), ("ada", "to tea"), ("ada", "to tea again")])
        self.assertEqual(echo.did, [("echo.send", {"text": "to gophers"}, "group:g"), ("echo.send", {"text": "to gophers again"}, "group:g")])
        self.assertEqual(asked, [("commons", TEA), ("connected", self.GOPHERS)] * 2)
        self.assertEqual((self.texts(ada), self.texts(ada, self.THERE)),
                         (["tea is ready", "to tea", "to tea again"], ["hello", "to gophers", "to gophers again"]))
        self.assertEqual(len(told), 2)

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
        kinds = [(one.arguments["value"]["kind"], one.arguments["value"]["object"]) for one in self.records(ada, program="receive") if one.path == "/Agent"]
        self.assertEqual(sorted(kind for kind in kinds if kind[1].startswith(GROUPS)), [("earlier messages", G), ("joined", f"{GROUPS}/commons:lounge"), ("joined", G), ("kept", self.THERE)])


if __name__ == "__main__":
    unittest.main()
