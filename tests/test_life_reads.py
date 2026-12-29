"""What the frontends read of an agent while something occurs in its world: they do not wait for it, and have the world as it was after the last change that
took effect, all of it from one moment."""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from test_life_chat import PERSON, TalkCase  # first: it finds the packages
from test_life_steps import StepsCase, told

from harness_agent.app import exchanged
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import World
from world_entries import asked

WORKSPACE = "/App/terminal"
READS = {"chat": {}, "chats": {}, "life": {}, "workspaces": {}, "consent": {}, "steps": {}, "memory": {}, "behavior_tree_changes": {}, "doing": {}, "file_changes": {"execution": 1}}
AT_ONCE = 0.1  # seconds


class HeldCase(TalkCase):
    def setUp(self):
        super().setUp()
        self.go = threading.Event()
        self.addCleanup(self.go.set)

    def held(self, life, change=1):
        """From now on the change with this number that begins to take effect there does not, with all that it does done, until `go`. Gives what tells that it has come so far."""
        world, whole, counted, reached = life.world, World._keep_arrivals, iter(range(1, 10 ** 6)), threading.Event()

        def keep(of, held):
            whole(of, held)
            if of is world and next(counted) == change:
                reached.set()
                self.go.wait(60)

        patched = mock.patch.object(World, "_keep_arrivals", keep)
        patched.start()
        self.addCleanup(patched.stop)
        return reached

    def at_once(self, route, **body):
        """What a route gives, if it gives it in time: the shortest of three, as the computer can be busy with something else."""
        took = []
        for _ in range(3):
            given = []
            reading = threading.Thread(target=lambda: given.append((self.ask(route, **body), time.perf_counter())), daemon=True)  # noqa: B023
            began = time.perf_counter()
            reading.start()
            reading.join(3)
            self.assertTrue(given, f"{route} waits for what occurs in the world")
            took.append(given[0][1] - began)
        self.assertLess(min(took), AT_ONCE, route)
        return given[0][0]


class WhileAnEventOccursTests(HeldCase):
    def setUp(self):
        super().setUp()
        folder = self.root / "project"
        folder.mkdir()
        self.workspace = self.ask("workspaces", action="connect", place={"folder": str(folder)})["workspace"]["workspace"]
        self.say("before", client_id="c1")
        self.settled(self.ada)

    def test_what_is_read_is_what_took_effect_before(self):
        asked = [*READS.items(), ("workspaces", {"workspace": self.workspace}), ("chat", {"about": self.workspace}), ("chats", {"q": "before"})]
        before = [self.ask(route, **body) for route, body in asked]
        self.assertEqual([record["text"] for record in before[0]["records"]], ["before"])
        reached = self.held(self.ada)
        self.ada.world_event(exchanged("chat", "message", participant={"platform": "harness", "account": USER}, content={"text": "during"}, id="c2"))
        self.assertTrue(reached.wait(20))
        for (route, body), known in zip(asked, before):
            with self.subTest(route, **body):
                self.assertEqual(self.at_once(route, **body), known)
        self.at_once("behavior_tree")  # its thresholds are others with each moment
        self.go.set()
        self.settled(self.ada)
        self.assertEqual([record["text"] for record in self.ask("chat")["records"]], ["before", "during"])

    def test_what_is_read_is_of_one_moment(self):
        [record] = self.ask("memory", limit=1)["records"]
        for route, body in [*READS.items(), ("behavior_tree", {}), ("memory", {"record": record["record"]}), ("workspaces", {"workspace": self.workspace}), ("chat", {"about": self.workspace})]:
            with self.subTest(route, **body), mock.patch.object(World, "committed", autospec=True, side_effect=World.committed) as looked:
                self.ask(route, **body)
                self.assertLessEqual(len([one for one in looked.call_args_list if one.args[0] is self.ada.world]), 1)

    def test_a_message_that_took_effect_is_there_while_the_agent_goes_on_with_it(self):
        """The event has made its first change and is held in the next one. The frontend knows the message by what it calls it already then."""
        reached = self.held(self.ada, change=2)
        sent = threading.Thread(target=self.say, args=("during",), kwargs={"client_id": "c2"}, daemon=True)
        sent.start()
        self.assertTrue(reached.wait(20))
        self.assertEqual([(record["text"], record["client_id"]) for record in self.at_once("chat")["records"]], [("before", "c1"), ("during", "c2")])
        self.assertEqual(self.at_once("chats")[("chats")][0]["preview"], "during")
        self.go.set()
        sent.join(20)

    def test_what_enters_when_the_world_goes_on_is_either_waiting_or_said(self):
        self.ada.pause()
        self.say("later", client_id="c2")
        chat = self.ask("chat")
        self.assertEqual(([one["text"] for one in chat["waiting"]], len(chat["records"])), (["later"], 1))
        reached = self.held(self.ada, change=2)
        going_on = threading.Thread(target=self.ada.resume, daemon=True)
        going_on.start()
        self.assertTrue(reached.wait(20))
        chat = self.at_once("chat")
        self.assertEqual((chat["waiting"], [record["text"] for record in chat["records"]]), ([], ["before", "later"]))
        self.go.set()
        going_on.join(20)

    def test_what_is_kept_of_the_world_is_of_no_earlier_change(self):
        """What was read while an event went on is read again once that has made another change, also if nobody says that the world is another."""
        reached = self.held(self.ada)
        folder = self.root / "another"
        folder.mkdir()
        connected = threading.Thread(target=self.ask, args=("workspaces",), kwargs={"action": "connect", "place": {"folder": str(folder)}}, daemon=True)
        connected.start()
        self.assertTrue(reached.wait(20))
        self.assertEqual(len(self.at_once("workspaces")["workspaces"]), 1)
        with mock.patch.object(self.ada, "_world_changed"):
            self.go.set()
            connected.join(20)
            self.assertEqual(len(self.ask("workspaces")["workspaces"]), 2)

    def test_the_agent_is_closed_while_somebody_reads(self):
        with self.ada.seeing_world() as seen:
            closing = threading.Thread(target=self.ada.close, daemon=True)
            closing.start()
            self.assertTrue(self.ada.closing.wait(20))
            time.sleep(0.2)
            self.assertEqual(seen.content(seen.resolve(f"/App/{PERSON}"))["messages"], 1)
        closing.join(20)
        self.assertFalse(closing.is_alive())
        storage = self.ada.identity.world_storage
        storage.rename(storage.with_name("moved"))  # nothing holds a file of it


class WhileAWakeGoesOnTests(HeldCase, StepsCase):
    def test_what_the_agent_did_until_now(self):
        """The wake has made two calls, and something else occurs in the world. What it did, one step of that and that it goes on are given meanwhile."""
        reached = threading.Event()

        def use(own, call, _stopped):
            own.did(told("1", "read", "Read notes.md", [self.work / "notes.md"], output="one"))
            call(asked("/Agent/memory", "create", text="noted"))
            reached.set()
            self.go.wait(60)

        self.by_itself(use)
        self.say("go")
        self.assertTrue(reached.wait(20))
        [work], live = self.ask("steps")["works"], self.ask("chat")["live"]
        self.assertEqual(([self.names(one) for one in work["steps"]], work["state"], live["work"], live["made"]), (["read", "create"], "in progress", work["work"], 2))
        requests = [("steps", {}), ("steps", {"whole": 1}), ("steps", {"step": work["steps"][1]["step"]}), ("steps", {"work": work["work"], "after": work["steps"][0]["step"]}), ("chat", {}), ("chats", {})]
        before = [self.ask(route, **body) for route, body in requests]
        held = self.held(self.ada)
        self.ada.world_event(exchanged("chat", "message", participant={"platform": "harness", "account": USER}, content={"text": "during"}, id="c2"))
        self.assertTrue(held.wait(20))
        for (route, body), known in zip(requests, before):
            with self.subTest(route, **body):
                self.assertEqual(self.at_once(route, **body), known)
        self.go.set()
        self.settled(self.ada)
        self.assertEqual({one["state"] for one in self.ask("steps")["works"]}, {"done"})


if __name__ == "__main__":
    unittest.main()
