"""What the Agent does does not depend on that there are tasks: what it came to do by the link of a task it still does when all tasks are gone.
Nor does it on any other object that was there when a node grew and is gone since."""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, nodes, situation
from harness_agent.agent.records import Records, outcome_of
from harness_agent.app import exchanged
from harness_agent.app.browser import BROWSER
from harness_agent.app.chat import CHAT
from harness_agent.app.tasks import TASKS
from harness_agent.app.terminal import TERMINAL
from harness_agent.world import EXTERNAL_EVENT, signals
from test_world_agent_growth import LAST, GrowthCase
from test_world_agent_tick import ADA, PROBE, judged, of_most
from test_world_agent_wake import call, calls_in, cause_in

ACTS = {"/App/browser": call("/App/browser", "open", url="https://example.org/"),
        "/App/chat": call("/App/chat", "send", participant=ADA, content={"text": "hello"})}


class PinnedCase(GrowthCase):
    """Every signal is as strong as another at the same distance, so what is triggered does not depend on how strong each object happens to be."""

    NEAREST = 0  # what is nearer than so many steps is received as from there

    def setUp(self):
        pinned = mock.patch.object(signals, "received", lambda whole, distance: of_most(max(0, 100 - 10 * max(distance, self.NEAREST))))
        pinned.start()
        self.addCleanup(pinned.stop)
        super().setUp()

    def remove(self, *paths):
        with self.w._changing():
            for path in paths:
                self.w._remove(self.w.resolve(path))
        self.w.begin()
        self.settled()


class WithoutTasksTests(PinnedCase):
    COMPONENTS = (CHAT, BROWSER, TERMINAL, TASKS)

    def answer(self, given, _stopped):
        """The model does one thing after another, each wake when those before it are over. For a task it goes to what the task has a link to. When the signal of
        that place arrives it goes there and does what can be done there. It does not look whether there are tasks."""
        number = int(threading.current_thread().name.split()[1])
        for wake in self.go.wakes:
            if wake.execution is not None and wake.execution.number < number:
                self.go.wait(wake)
        cause, here = cause_in(given), self.location()
        if "external event tasks/create" in cause:
            task = cause.partition("external event tasks/create, about ")[2].partition(",")[0]
            return Reply([] if here == self.place else [call("/Agent", "move", step="target" if here == task else self.step_to(task))])
        if f"signal that arrived, about {self.place}," in cause and ACTS[self.place]["program"] not in [entry["program"] for entry in calls_in(given)]:
            return Reply([ACTS[self.place] if here == self.place else call("/Agent", "move", step=self.step_to(self.place))])
        return Reply()

    def location(self):
        return self.w.path(self.w.location(self.agent))

    def step_to(self, path):
        inside = self.location().rstrip("/") + "/"
        return path.removeprefix(inside).split("/")[0] if path.startswith(inside) else ".."

    def acted(self):
        """How often the Agent did what can be done at the place."""
        return len(list(self.w.executions(object=self.w.resolve(self.place), program=ACTS[self.place]["program"])))

    def triggered_since(self, before):
        self.settled()
        return [node for tick in self.ticks(before) for node in self.triggered(tick)]

    def habit(self):
        """The one node that does what the model did when the signal of the place arrived."""
        [node] = [one["node"] for one in self.do("/Agent/behavior_tree", "read") if one["kind"] == "leaf" and one["action"]["kind"] == "call"
                  and any(one | ACTS[self.place] == one for one in nodes.calls_of(one["action"])) and self.place in self.of(one["condition"][0]["item"])]
        return node

    @staticmethod
    def of(item):
        return [one.get("object") for one in item.get("any", [item])]

    def goes_there(self):
        """The Agent is where the signal of the place arrives: the node is triggered, and does there what the model did. What was made there the last time arrives as something new, which no node is
        for: the model does nothing for it."""
        habit = self.habit()
        before, acted, threshold = self.last(), self.acted(), self.threshold(habit)
        self.do("/Agent", "move", step="App" if self.location() == "/" else "..")
        self.assertIn(habit, self.triggered_since(before))
        self.assertGreater(self.acted(), acted)
        done = [one for one in self.w.executions(before, object=self.w.resolve(self.place), program=ACTS[self.place]["program"])]
        self.assertNotIn("wake", [one.cause.program for one in done])
        self.assertLess(self.threshold(habit), threshold)

    def what_a_task_led_to_goes_on(self, place):
        self.place = place
        self.stand_in.answer = self.answer
        there, before = self.children(), self.last()
        self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, exchanged(
            "tasks", "create", participant=ADA, content={"text": "Look at this.", "target": self.place})).entered)
        self.assertEqual(self.triggered_since(before)[0], LAST)
        self.assertEqual((self.location(), self.acted() > 0), (self.place, True))
        self.assertIn(self.habit(), set(self.children()) - set(there))
        self.goes_there()
        grown = self.children()
        self.remove(*(f"/App/tasks/{number}" for number in self.names("/App/tasks")))
        self.assertEqual(self.names("/App/tasks"), [])
        for _ in range(3):
            self.goes_there()
        self.remove("/App/tasks")  # nor on that there can be any
        self.goes_there()
        self.assertLessEqual(set(grown), set(self.children()))

    def test_the_agent_goes_on_to_use_the_browser_when_all_tasks_are_gone(self):
        self.what_a_task_led_to_goes_on("/App/browser")

    def test_the_agent_goes_on_to_chat_when_all_tasks_are_gone(self):
        self.what_a_task_led_to_goes_on("/App/chat")


class GoneCase(PinnedCase):
    """What was there when a node grew, and which its condition judges, is gone."""

    def setUp(self):
        self.model_does = {}  # what the model does when the signal of the Terminal arrives or "a" happens, by where the Agent is
        super().setUp()

        def answer(given, _stopped):
            about = any(one in cause_in(given) for one in ("signal that arrived, about /App/terminal,", "external event probe/a"))
            act = self.model_does.get(self.w.path(self.w.location(self.agent)))
            return Reply([act] if about and act and not calls_in(given) else [])

        self.stand_in.answer = answer

    def tearDownWorld(self):
        """Another world, as at the beginning."""
        self.doCleanups()
        self.setUp()

    def arrives(self):
        """The signal of the Terminal arrives two times: it moves out of the App and back. Gives what is triggered by each, before all that comes of it."""
        first, terminal = [], self.w.resolve("/App/terminal")
        for step in ("..", "App"):
            before = self.last()
            with self.w._changing():
                self.w._move(terminal, step)
            self.w.begin()
            self.settled()
            first += self.triggered(self.ticks(before)[0])
        return first

    def judged_objects(self, path):
        """The objects whose signals a node judges besides what came."""
        return [one.get("object") for one in self.named(path)[1:]]

    def too_hard(self, path):
        """The first threshold of a node is one that nothing holds for, as if it had not been triggered for very long."""
        with self.w._changing():
            own = self.content(path)
            beyond = of_most(119 if own["condition"][0]["direction"] == "not below" else -10)
            self.w._change(self.w.resolve(path), own | {"condition": [own["condition"][0] | {"threshold": beyond}, *own["condition"][1:]]})

    def determined(self, path):
        """How often a node was determined anew."""
        return sum(one.arguments["node"] == path for one in self.w.executions(object=self.agent, program="determine"))

    def is_right_for_all_that_is_recorded(self, path, outcome):
        """The condition holds for no situation in which something else was to be done than `outcome`. Gives for how many it holds."""
        recorded, condition, covered = Records(self.w, self.w.resolve("/Agent/memory")), self.content(path)["condition"], 0
        for point in recorded.covered(condition):
            self.assertIn(point.outcome, (outcome, None))
            covered += point.outcome == outcome
        return covered


class WhatIsGoneTests(GoneCase):
    COMPONENTS = (CHAT, BROWSER, TERMINAL, TASKS, PROBE)
    OPENS = call("/App/browser", "open", url="https://example.org/")

    def task(self, target=None):
        """A participant creates a task. Gives its path."""
        there = self.names("/App/tasks")
        content = {"text": "Look at this."} | ({} if target is None else {"target": target})
        self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, exchanged("tasks", "create", participant=ADA, content=content)).entered)
        self.settled()
        [name] = set(self.names("/App/tasks")) - set(there)
        return f"/App/tasks/{name}"

    def tasks(self):
        return [f"/App/tasks/{name}" for name in self.names("/App/tasks")]

    def page(self):
        path = self.do("/App/browser", "open", url="https://example.org/there")
        self.settled()
        return path

    def goes_on_without(self, create):
        """The same signal arrives; once nothing was to be done, and now a page is to be opened. What is new since then keeps the two apart, until it is gone."""
        there = self.children()
        self.assertEqual(self.arrives()[0], LAST)
        [rests] = set(self.children()) - set(there)
        new = create()
        self.world_clock.now += 3600
        self.too_hard(rests)
        self.model_does["/"] = self.OPENS
        last, node = self.arrives()
        self.model_does.clear()  # from here on only the node does it
        self.assertEqual((last, self.action(node), self.judged_objects(node)), (LAST, "call", [new]))
        self.assertEqual(self.arrives(), [node, node])
        condition, before = self.content(node)["condition"], self.last()
        self.remove(*dict.fromkeys([new, *self.tasks()]))
        asked = len(self.stand_in.asked)
        for _ in range(2):
            self.assertEqual(self.arrives(), [node, node])
        self.assertEqual([one for one in self.stand_in.asked[asked:] if "/App/terminal," in cause_in(one)], [])
        self.assertNotIn(new, self.judged_objects(node))
        again = next(one.arguments["condition"] for one in self.w.executions(before, object=self.agent, program="determine") if one.arguments["node"] == node)
        self.assertEqual(again[0], condition[0])  # what came is judged as before: what the triggers made of the threshold stays
        self.assertGreaterEqual(self.is_right_for_all_that_is_recorded(node, outcome_of([self.OPENS])), 7)

    def test_a_node_goes_on_when_the_task_is_gone_that_it_judges(self):
        self.goes_on_without(self.task)

    def test_a_node_goes_on_when_the_page_is_gone_that_it_judges(self):
        self.goes_on_without(self.page)

    def test_what_is_done_at_each_of_two_places_goes_on(self):
        """Two things are to be done at two locations when the same happens, and the link of a task is what keeps one of them apart."""
        self.NEAREST = 1  # what the App contains is received as strong at the one as at the other
        places = {"/App/chat": call("/App/probe", "ok", n=1), "/App/browser": call("/App/probe", "ok", n=2)}
        self.message()
        self.settled()
        self.task("/App/browser")
        self.model_does, habits = dict(places), {}
        for place in places:
            for path in habits.values():
                self.too_hard(path)
            self.go_to(place)
            self.assertEqual(self.happened("a"), [LAST])
            habits[place] = self.grew()
        self.go_to("/App/chat")
        self.assertEqual((self.happened("a"), self.grew()), ([LAST], habits["/App/chat"]))  # the first comes to know that there is another
        self.model_does = {}  # from here on only the nodes do it
        judge_a_task = lambda: [path for path in habits.values() if any((one or "").startswith("/App/tasks/") for one in self.judged_objects(path))]
        self.assertIn(habits["/App/browser"], judge_a_task())
        for removed in (False, True):
            if removed:
                self.remove(*self.tasks())
            for _ in range(3):
                for place, act in places.items():
                    self.go_to(place)
                    with self.subTest(removed=removed, place=place):
                        self.assertEqual((self.happened("a"), self.log()[-1]), ([habits[place]], act["arguments"]["n"]))
        self.assertEqual(judge_a_task(), [])
        for place, act in places.items():
            self.assertGreaterEqual(self.is_right_for_all_that_is_recorded(habits[place], outcome_of([act])), 7)

    def test_what_the_model_wrote_stays_as_it_is(self):
        task = self.task()
        node = self.add({"kind": "leaf", "condition": [*judged(situation.ARRIVED, "/App/terminal"), *judged(situation.RECEIVED, task)], "action": {"kind": "call"} | call("/App/probe", "ok", n=3)})
        self.assertEqual((self.arrives(), self.log()), ([node, node], [3, 3]))
        condition = self.content(node)["condition"]
        self.remove(task)
        for _ in range(2):
            self.assertNotIn(node, self.arrives())
        self.assertEqual((self.content(node)["condition"], self.log(), self.determined(node)), (condition, [3, 3], 0))


class HowItIsDeterminedAnewTests(GoneCase):
    """Two things are done when the same happens, by how near something is."""

    def make(self, *names):
        for name in names:
            self.do("/App/probe", "make", name=name)
        self.settled()
        return [f"/App/probe/{name}" for name in names]

    def happens_to_be(self, near, *paths):
        """Ten minutes later these are nearer or farther, and "a" happens. Gives what is triggered."""
        self.world_clock.now += 600
        for path in paths:
            made = self.w.resolve(path)
            if (self.w.path(self.w.location(made)) == "/App") != near:
                with self.w._changing():
                    self.w._move(made, ".." if near else "probe")
                self.w.begin()
                self.settled()
        [node] = self.happened("a")
        return node

    def leaves_in(self, path):
        parts = self.parts(path)
        return [leaf for part in parts for leaf in self.leaves_in(part)] if parts else [path]

    def model_acts(self, n):
        self.model_does = {} if n is None else {"/": call("/App/probe", "ok", n=n)}

    def test_it_becomes_several_if_one_condition_is_not_enough(self):
        [made] = self.make("x")
        self.model_acts(2)
        self.assertEqual(self.happens_to_be(False, made), LAST)
        far = self.grew()
        self.too_hard(far)
        self.model_acts(1)
        self.assertEqual(self.happens_to_be(True, made), LAST)
        near = self.grew()
        self.model_acts(2)
        self.assertEqual((self.happens_to_be(False, made), self.grew()), (LAST, far))
        self.assertEqual(self.happens_to_be(True, made), near)
        self.assertEqual((self.judged_objects(near), self.judged_objects(far)), ([made], [made]))
        self.model_acts(None)
        self.remove(made)
        for _ in range(2):
            self.assertTrue(self.happens_to_be(True).startswith(near + "/"))  # as the last time
            self.assertEqual(self.log()[-1], 1)
        for node, n in ((near, 1), (far, 2)):
            act, leaves = call("/App/probe", "ok", n=n), self.leaves_in(node)
            self.assertEqual((len(self.parts(node)), [self.content(path)["action"] for path in leaves]), (2, [{"kind": "call"} | act] * len(leaves)))
            self.assertGreaterEqual(sum(self.is_right_for_all_that_is_recorded(path, outcome_of([act])) for path in leaves), 2)
            self.assertNotIn(made, [one for path in leaves for one in self.judged_objects(path)])

    def test_what_was_added_to_what_the_model_wrote_is_determined_anew(self):
        [made] = self.make("x")
        node = self.add_exactly({"kind": "leaf", "condition": judged("external event probe/a"), "action": {"kind": "call"} | call("/App/probe", "ok", n=1)})
        self.too_hard(node)
        self.model_acts(2)
        self.assertEqual(self.happens_to_be(False, made), LAST)
        with self.w._changing():  # it is as easy to trigger again as it was
            own = self.content(node)
            self.w._change(self.w.resolve(node), own | {"condition": judged("external event probe/a")})
        self.model_acts(None)
        self.do("/Agent/behavior_tree", "remove", node=self.grew())
        self.assertEqual(self.happens_to_be(True, made), node)
        self.assertEqual(self.judged_objects(node), [made])  # it was added by what was recorded
        written = self.content(node)
        self.remove(made)
        for _ in range(2):
            self.assertEqual(self.happens_to_be(True), node)
        now = self.content(node)
        self.assertEqual((now["condition"][0]["item"], now[nodes.REWRITTEN], self.log()), (written["condition"][0]["item"], written[nodes.REWRITTEN], [2, 1, 1, 1]))
        self.assertNotIn(made, self.judged_objects(node))
        self.assertEqual(self.is_right_for_all_that_is_recorded(node, outcome_of([call("/App/probe", "ok", n=1)])), 3)

    def test_what_does_nothing_before_a_node_that_wakes_the_model(self):
        """It is determined by something else that keeps the two apart, but never by the time: if there is nothing else it stays, and the model is woken."""
        for several in (True, False):
            with self.subTest(several):
                made = self.make(*("x", "y")[:1 + several])
                node = self.add_exactly({"kind": "leaf", "condition": judged("external event probe/a"), "action": self.content(LAST)["action"]})
                self.model_acts(1)
                self.assertEqual(self.happens_to_be(True, *made), node)
                self.model_acts(None)
                self.assertEqual(self.happens_to_be(False, *made), node)
                rests, wakes = self.parts(node)
                self.assertEqual(self.happens_to_be(False, *made), rests)
                [judged_now] = self.judged_objects(rests)
                condition = self.content(rests)["condition"]
                self.remove(judged_now)
                left = [path for path in made if path != judged_now]
                self.model_acts(1)
                self.assertEqual(self.happens_to_be(True, *left), wakes)
                self.assertEqual(self.happens_to_be(False, *left), rests if several else wakes)
                if several:
                    self.assertEqual(self.judged_objects(rests), left)
                else:
                    self.assertEqual((self.content(rests)["condition"], self.determined(rests)), (condition, 0))
                self.tearDownWorld()


if __name__ == "__main__":
    unittest.main()
