"""What a call of a wake in progress brings about (harness_agent.agent): that it is of a kind of its own on the blackboard, whatever kind of object it is about, and that the tree begins with
a node that does nothing for it; what has a result still wakes the model; and what grows from a wake in which nothing was called. A stand-in takes the place of the model."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import test_world_agent_tick
from harness_agent.agent import Reply, initial, situation, thresholds
from harness_agent.app import COMPONENTS, create_initial_objects, exchanged
from harness_agent.app.consent import ALLOW
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT
from harness_agent.world.backends import WorkDirectory
from test_world_agent_growth import LAST, NOTHING, GrowthCase
from test_world_agent_tick import ADA, FIRST, PROBE
from test_world_agent_wake import call, calls_in, cause_in

ARRIVED, OWN = situation.ARRIVED, situation.OWN
TREE = "/Agent/behavior_tree"
OF_OWN = FIRST + "/2"  # the node that does nothing for it
TERMINAL = "/App/terminal"


class OwnCase(GrowthCase):
    COMPONENTS = (*COMPONENTS, PROBE)

    def setUp(self):
        consenting = mock.patch.object(test_world_agent_tick, "create_initial_objects", lambda world, *given: create_initial_objects(world, *given, consenting=[ADA]))
        consenting.start()
        self.addCleanup(consenting.stop)
        super().setUp()
        self.stand_in.asked.clear()

    def world(self, name="world", *, top_level, **options):
        self.work = self.base / "work"
        self.work.mkdir(exist_ok=True)
        return super().world(name, top_level=top_level | {"workspace": WorkDirectory(self.work)}, **options)

    def event(self, component, kind, object=None, **fields):
        found = self.w.event_occurred(EXTERNAL_EVENT, exchanged(component, kind, object=object, **fields))
        self.assertTrue(found.entered, found.reason)

    def in_a_wake(self, *calls, then=lambda: None):
        """The model is woken, makes these calls, and while the wake goes on this follows. Gives what came meanwhile, `(what, object)` of each, and how often the model was woken in all."""
        def answer(given, _stopped):
            if "external event probe/go" not in cause_in(given):
                return Reply()
            if (done := len(calls_in(given))) < len(calls):
                return Reply([calls[done]])
            self.returned = [one.get("result", one.get("failed")) for one in calls_in(given)]
            then()
            return Reply()

        self.stand_in.answer = answer
        ended = len(self.ended)
        before = self.happen("go").number
        self.settled()
        return self.came_since(before), len(self.ended) - ended

    def came_since(self, number):
        return [(one["what"], one["object"]) for tick in self.ticks(number) for one in situation.came(tick.result["situation"])]


class KindTests(OwnCase):
    def test_what_it_creates_and_that_it_was_sent_is_of_one_kind_whatever_the_object_is(self):
        self.event("moments", "post", participant=ADA, content={"id": "p1", "post": {"text": "snow"}})
        self.settled()
        (self.work / "notes").mkdir()
        self.w.begin()
        self.settled()
        post = "/App/moments/" + self.names("/App/moments")[0]
        for number, (made, component) in enumerate((
                (call("/App/chat", "send", participant=ADA, content={"text": "hello"}), "chat"),
                (call("/App/moments", "comment", post=post, content={"text": "cold"}), "moments"),
                (call("/App/showcase", "publish", title="Rain", kind="text", body="rain"), "showcase"),
                (call("/App/calendar", "create", text="tea", time=2_000_000.0), None),
                (call("/App/tasks", "create", text="buy tea"), None),
                (call("/notes", "create", name="a.txt", text="hi"), None))):
            with self.subTest(made["path"], program=made["program"]):
                came, woken = self.in_a_wake(made, then=lambda: component and self.event(component, "sent", self.returned[0]))
                path = self.returned[0] or "/notes/a.txt"
                self.assertIn((OWN, path), came)
                self.assertEqual(({what for what, _ in came}, woken), ({OWN}, 1))
                self.assertEqual(sum(one == (OWN, path) for one in came), 2 if component else 1)

    def test_a_work_that_is_gone_when_it_was_done(self):
        self.in_a_wake(call("/App/showcase", "publish", title="Rain", kind="text", body="rain"), then=lambda: self.event("showcase", "sent", self.returned[0]))
        [work] = self.returned
        came, woken = self.in_a_wake(call("/App/showcase", "remove", work=work), then=lambda: self.event("showcase", "sent", work))
        self.assertEqual((came, woken, self.names("/App/showcase")), ([(OWN, None)], 1, []))

    def test_the_value_is_that_of_the_signal_or_of_the_event(self):
        self.in_a_wake(call("/App/chat", "send", participant=ADA, content={"text": "hello"}), then=lambda: self.event("chat", "sent", self.returned[0]))
        values = [one["value"] for tick in self.ticks() for one in situation.came(tick.result["situation"]) if one["what"] == OWN and one["object"] == self.returned[0]]
        self.assertEqual(values, [self.w.received(self.w.resolve(self.returned[0]), None), situation.EVENT])

    def test_after_the_wake_it_is_as_anything_that_comes(self):
        self.in_a_wake(call("/App/chat", "send", participant=ADA, content={"text": "hello"}))
        before, ended = self.last(), len(self.ended)
        self.event("chat", "sent", self.returned[0])
        self.settled()
        self.assertEqual((self.came_since(before), len(self.ended) - ended), ([("external event chat/sent", self.returned[0])], 1))

    def test_what_another_does_meanwhile_is_not_its_own(self):
        came, woken = self.in_a_wake(then=lambda: self.event("chat", "message", participant=ADA, content={"text": "hi"}))
        self.assertIn(("external event chat/message", "/App/chat/test:ada/1"), came)
        self.assertNotIn(OWN, dict(came))
        self.assertGreater(woken, 1)

    def test_what_arrives_because_the_agent_moves_is_not_its_own(self):
        came, _ = self.in_a_wake(call("/App/chat", "send", participant=ADA, content={"text": "hello"}), call("/Agent", "move", step="App"))
        path = self.returned[0]
        self.assertEqual([one for one in came if one[1] == path], [(OWN, path), (ARRIVED, path)])


class ConsequenceTests(OwnCase):
    """What the App creates of its own accord because of what a call did is not what the call created: the model does not know of it, and is woken."""

    BROWSE = call("/App/browser", "open", url="https://a.example/")
    SAY = call("/App/chat", "send", participant=ADA, content={"text": "hello"})
    ASK = call("/App/tasks", "create", text="buy tea")

    def tasks(self, *numbers):
        return {f"/App/tasks/{number}" for number in numbers}

    def woken_by(self, came, paths):
        """That each came once, as the signal of something new, and that the model was woken for them: by the last node, or by one that grew when the first tasks were there."""
        self.assertEqual(sorted(one for one in came if one[1] in paths), sorted((ARRIVED, path) for path in paths))
        for tick in self.ticks():
            if paths & {one["object"] for one in situation.came(tick.result["situation"])}:
                [node] = self.triggered(tick)
                self.assertNotEqual(node, OF_OWN)
                self.assertIn(node, [wake.node.rpartition("/")[0] if self.is_group(node) else wake.node for wake in self.ended])

    def begun(self):
        """The first of the three tasks of the introduction but the message is done."""
        self.in_a_wake(self.BROWSE, self.ASK, then=lambda: self.event("browser", "opened", self.returned[0], content={"title": "A", "text": "snow"}))

    def test_the_tasks_that_appear_when_a_message_was_sent(self):
        self.begun()
        came, woken = self.in_a_wake(self.SAY, then=lambda: self.event("chat", "sent", self.returned[0]))
        self.assertEqual([what for what, path in came if path == self.returned[0]], [OWN, OWN])
        self.woken_by(came, self.tasks(4, 5, 6))
        self.assertEqual(woken, 2)
        self.assertIn("/App/tasks/4", cause_in(self.stand_in.asked[-1]))

    def test_the_tasks_that_appear_when_a_call_is_over(self):
        """Nothing is sent out for it, and no event says that it was done."""
        self.begun()
        self.event("terminal", ALLOW, TERMINAL, participant=ADA, content={"program": "execute"})
        self.in_a_wake(self.SAY, then=lambda: self.event("chat", "sent", self.returned[0]))
        self.in_a_wake(call(TERMINAL, "execute", command="date"), call("/App/showcase", "publish", title="Rain", kind="text", body="rain"), then=lambda: (
            self.event("terminal", "ended", TERMINAL, content={"number": self.returned[0], "exit_code": 0, "output": "today"}), self.event("showcase", "sent", self.returned[1])))
        came, woken = self.in_a_wake(call("/App/calendar", "create", text="tea", time=2_000_000.0))
        self.assertIn((OWN, self.returned[0]), came)
        self.woken_by(came, self.tasks(7, 8))
        self.assertEqual(woken, 2)

    def test_a_task_that_the_model_creates_itself_does_not_wake_it(self):
        came, woken = self.in_a_wake(self.ASK)
        self.assertEqual((came, woken), ([(OWN, self.returned[0])], 1))

    def test_a_task_that_the_model_has_appear_later_wakes_it_then(self):
        came, woken = self.in_a_wake(call("/App/tasks", "create", text="buy tea", appears=self.world_clock.now + 60))
        self.assertEqual((came, woken), ([], 1))
        before, ended = self.last(), len(self.ended)
        self.world_clock.now += 60
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        self.assertEqual((self.came_since(before), len(self.ended) - ended), ([(ARRIVED, self.returned[0])], 1))


class ResultTests(OwnCase):
    """What the model does not know yet wakes it."""

    def test_a_message_that_was_not_sent(self):
        came, woken = self.in_a_wake(call("/App/chat", "send", participant=ADA, content={"text": "hello"}),
                                     then=lambda: self.event("chat", "not sent", self.returned[0], content={"reason": "the line is dead"}))
        self.assertIn(("external event chat/not sent", self.returned[0]), came)
        self.assertEqual(woken, 2)
        self.assertIn("the line is dead", str(self.stand_in.asked[-1]))

    def test_a_page_that_was_opened(self):
        came, woken = self.in_a_wake(call("/App/browser", "open", url="https://a.example/"),
                                     then=lambda: self.event("browser", "opened", self.returned[0], content={"title": "A", "text": "all about snow"}))
        self.assertEqual([one for one in came if one[1] == self.returned[0]], [(OWN, self.returned[0]), ("external event browser/opened", self.returned[0])])
        self.assertEqual(woken, 2)
        self.assertIn("all about snow", str(self.stand_in.asked))

    def test_a_command_that_has_ended(self):
        self.event("terminal", ALLOW, TERMINAL, participant=ADA, content={"program": "execute"})
        self.settled()

        def ends():
            end = time.monotonic() + 20
            while not any(one["kind"] == "execute" for one in self.sent) and time.monotonic() < end:
                time.sleep(0.01)
            self.event("terminal", "ended", TERMINAL, content={"number": 1, "exit_code": 0, "output": "it is snowing"})

        thread = threading.Thread(target=ends)
        thread.start()
        came, woken = self.in_a_wake(call(TERMINAL, "execute", command="weather"))
        thread.join()
        self.settled()
        self.assertEqual((came, woken), ([("external event terminal/ended", TERMINAL)], 2))
        self.assertIn("it is snowing", str([given for given in self.stand_in.asked if "terminal/ended" in cause_in(given)]))


class NodeTests(OwnCase):
    SEND = call("/App/chat", "send", participant=ADA, content={"text": "hello"})

    def sends(self):
        return self.in_a_wake(self.SEND, then=lambda: self.event("chat", "sent", self.returned[0]))[1]

    def opened(self):
        self.open()
        self.w.begin()

    def test_it_is_the_first_of_a_new_tree_and_changes_as_every_node(self):
        node = self.content(OF_OWN)
        children = self.content(FIRST)["children"]
        self.assertEqual(([children[0], children[-1]], node["action"], self.items(OF_OWN)), (["2", "1"], NOTHING, [{"what": OWN, "object": None}]))
        self.assertTrue(thresholds.holds(node["condition"][0]["threshold"], OWN, "not below", 1.0))
        seen = [self.threshold(OF_OWN)]
        self.sends()
        for path, before in ((OF_OWN, seen[0]),):
            self.assertLess(self.threshold(path), before)
        [first, *_, last] = [one for one in self.records() if one["node"] == OF_OWN]
        self.assertEqual((first["result"]["returned"], last["situation"]["items"][0]["what"]), ("success", OWN))
        before = self.threshold(OF_OWN)
        self.world_clock.now += 30 * 86400
        self.assertGreater(self.threshold(OF_OWN), before)

    def test_the_model_changes_and_removes_it_and_nobody_puts_it_back(self):
        self.do(TREE, "change", node=OF_OWN, condition=[{"item": {"what": OWN, "object": None}, "direction": "not below", "threshold": 99}])
        self.assertEqual(self.sends(), 2)  # for the signals, which are weaker, and not for the event
        self.do(TREE, "remove", node=OF_OWN)
        self.opened()
        self.happened("a")
        self.assertNotIn(OF_OWN, [one["node"] for one in self.do(TREE, "read")])
        self.assertNotIn([{"what": OWN, "object": None}], [self.items(path) for path in self.children()])

    def test_a_world_of_an_earlier_version_gets_it_once(self):
        self.do(TREE, "remove", node=OF_OWN)
        self.happened("a")
        there = self.content(FIRST)["children"]
        with self.w._changing():
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: 1})
        self.opened()
        self.assertEqual(self.sends(), 1)
        first, *others = self.content(FIRST)["children"]
        self.assertEqual((self.items(f"{FIRST}/{first}"), self.content(f"{FIRST}/{first}")["action"]), ([{"what": OWN, "object": None}], NOTHING))
        self.assertLessEqual(set(there), set(others))
        self.do(TREE, "remove", node=f"{FIRST}/{first}")
        for _ in range(2):
            self.opened()
            self.happened("b")
            self.assertNotIn([{"what": OWN, "object": None}], [self.items(path) for path in self.children()])


class NothingCalledTests(OwnCase):
    """The model calls nothing: whether it gives a text besides makes no difference, but which condition the node that grows has."""

    def gives(self, text):
        self.stand_in.answer = lambda _given, _stopped: Reply(text=text)

    def test_for_the_signal_of_an_object_that_was_there_one_wake_is_enough(self):
        for text in ("nothing to do", ""):
            with self.subTest(text):
                self.gives(text)
                self.world_clock.now += 3600
                self.assertEqual(self.signal_of(TERMINAL), [LAST])
                grown = self.grew()
                self.assertEqual((self.items(grown), self.content(grown)["action"]), ([{"what": ARRIVED, "object": TERMINAL}], NOTHING))
                asked = len(self.stand_in.asked)
                self.assertEqual((self.signal_of(TERMINAL), len(self.stand_in.asked)), ([grown], asked))
                self.doCleanups()
                self.setUp()

    def test_for_a_message_it_is_not(self):
        for text in ("that was not for me", ""):
            with self.subTest(text):
                self.gives(text)
                self.said("hi")
                [grown] = [path for path in self.children() if self.items(path)[0] == {"what": "external event chat/message", "in": "/App/chat/test:ada"}]
                self.assertEqual(self.action(grown), "wake")
                asked = len(self.stand_in.asked)
                self.assertEqual((self.said("and you?"), len(self.stand_in.asked)), ([grown], asked + 1))
                self.doCleanups()
                self.setUp()

    def test_for_a_clock_event_it_is_as_it_was(self):
        for text, action in (("all is quiet", "wake"), ("", "nothing")):
            with self.subTest(text):
                self.gives(text)
                self.assertEqual(self.clock(), [LAST])
                self.assertEqual(self.action(self.grew()), action)
                self.doCleanups()
                self.setUp()


del GrowthCase

if __name__ == "__main__":
    unittest.main()
