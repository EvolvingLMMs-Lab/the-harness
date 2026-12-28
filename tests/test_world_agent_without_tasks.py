"""What the Agent does does not depend on that there are tasks: what it came to do by the link of a task it still does when all tasks are gone."""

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

from harness_agent.agent import Reply
from harness_agent.app import exchanged
from harness_agent.app.browser import BROWSER
from harness_agent.app.chat import CHAT
from harness_agent.app.tasks import TASKS
from harness_agent.app.terminal import TERMINAL
from harness_agent.world import EXTERNAL_EVENT, signals
from test_world_agent_growth import LAST, GrowthCase
from test_world_agent_tick import ADA, of_most
from test_world_agent_wake import call, calls_in, cause_in

ACTS = {"/App/browser": call("/App/browser", "open", url="https://example.org/"),
        "/App/chat": call("/App/chat", "send", participant=ADA, content={"text": "hello"})}


class WithoutTasksTests(GrowthCase):
    COMPONENTS = (CHAT, BROWSER, TERMINAL, TASKS)

    def setUp(self):
        # Every signal is as strong as another at the same distance, so what is triggered does not depend on how strong each object happens to be.
        pinned = mock.patch.object(signals, "received", lambda whole, distance: of_most(max(0, 100 - 10 * distance)))
        pinned.start()
        self.addCleanup(pinned.stop)
        super().setUp()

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
        """The one node that wakes the model for the signal of the place, or the part of it that does if it was split since."""
        [writer] = [one["node"] for one in self.do("/Agent/behavior_tree", "read") if one["kind"] == "leaf" and one["action"]["kind"] == "call"
                    and one["condition"][0]["item"] == {"what": "signal that arrived", "object": self.place, "id": self.w.resolve(self.place).id}]
        return writer.removesuffix("/" + "/".join(writer.split("/")[-2:]))

    def goes_there(self):
        """The Agent is a step away from the place, and so the signal of that arrives where it is: the node is triggered, and the Agent goes there and does the same. When it leaves,
        what it made there the last time arrives as something new, which no node is for: the model does nothing for it, and that says nothing of what it makes the next time."""
        habit = self.habit()
        before, acted, threshold = self.last(), self.acted(), self.threshold(habit)
        self.do("/Agent", "move", step="..")
        triggered = self.triggered_since(before)
        self.assertEqual((triggered[0], LAST in triggered, self.location()), (habit, True, self.place))
        self.assertGreater(self.acted(), acted)
        if self.habit() == habit:  # else what is for the place was kept apart from the rest by this
            self.assertLess(self.threshold(habit), threshold)

    def remove(self, *paths):
        with self.w._changing():
            for path in paths:
                self.w._remove(self.w.resolve(path))
        self.w.begin()
        self.settled()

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


if __name__ == "__main__":
    unittest.main()
