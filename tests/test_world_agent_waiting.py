"""What the Agent waits for has its node triggered (harness_agent.agent, spec 5.8): a signal that is there already, one that arrived where the Agent passed by, a time, a file that nobody of the
world wrote. And a clock event by which nothing is to be done leaves nothing behind. A stand-in takes the place of the model."""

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

from harness_agent.agent import Reply, initial, situation
from harness_agent.world import CLOCK_EVENT, Event, WorldError, signals
from harness_agent.world.backends import WorkDirectory
from test_world_agent_growth import NOTHING
from test_world_agent_tick import DEEP, AgentCase, happens, judged, leaf, of_most
from test_world_agent_wake import call, calls_in, cause_in

BROWSER, RECEIVED, ARRIVED = "/App/browser", situation.RECEIVED, situation.ARRIVED
SECOND = 1.0


class WaitingCase(AgentCase):
    FAR = DEEP

    def later(self, seconds, times=1):
        """The clock goes on so often by so many seconds, and the world looks at it each time. Gives the ticks."""
        before = self.last()
        for _ in range(times):
            self.world_clock.now += seconds
            self.w.event_occurred(CLOCK_EVENT)
        return self.ticks(before)

    def received(self, path, at):
        return self.w.received(self.w.resolve(path), self.w.resolve(at))

    def there(self, at):
        """All signals that are received at a location, but for those of the Agent itself."""
        found = ((self.w.path(obj), strength) for obj, strength in self.w.signals(self.w.resolve(at)))
        return {path: strength for path, strength in found if not f"{path}/".startswith("/Agent/")}

    def on_the_blackboard(self, tick):
        """The signals that were on it in a tick. One that arrived and is there as received besides has one strength."""
        items = [one for one in tick.result["situation"]["items"] if one["what"] in (ARRIVED, RECEIVED)]
        found = {one["object"]: one["value"] for one in items}
        self.assertEqual([one["value"] for one in items], [found[one["object"]] for one in items])
        [strongest] = [one for one in tick.result["situation"]["items"] if one["what"] == situation.STRONGEST]
        self.assertEqual((strongest["value"],) * 2, (max(found.values()), found[strongest["object"]]))
        return found

    def walks(self):
        """Counts how often a tick is looked at for something to do."""
        counted = mock.patch.object(initial, "_has_something_to_do", side_effect=initial._has_something_to_do)
        self.addCleanup(counted.stop)
        return counted.start()


class SignalThatIsThereTests(WaitingCase):
    def test_a_node_that_begins_to_wait_for_it_is_triggered_within_an_interval(self):
        self.go_to("/App")
        self.later(SECOND, 3)
        self.assertGreater(self.received(BROWSER, "/App"), 0)
        self.add_exactly(leaf("ok", 1, judged(RECEIVED, BROWSER, self.received(BROWSER, "/App") - of_most(1))))
        self.assertEqual(self.log(), [])
        asked = len(self.stand_in.asked)
        [tick] = self.later(SECOND)
        self.assertEqual((self.log(), situation.came(tick.result["situation"]), len(self.stand_in.asked)), ([1], [], asked))

    def test_where_it_is_not_received_it_triggers_nothing_and_from_a_move_on_it_does(self):
        self.go_to(self.FAR)
        self.assertEqual(self.received(BROWSER, self.FAR), 0)
        self.add(leaf("ok", 1, judged(RECEIVED, BROWSER)))
        self.assertEqual((self.later(SECOND, 50), self.log()), ([], []))
        self.go_to("/App")
        count = len(self.log())
        self.later(SECOND)
        self.assertEqual(len(self.log()), count + 1)


class OtherWay:
    """The same with another way to compute the strengths and how they get weaker."""

    def setUp(self):
        for name, other in (("strengths", lambda creations, _seed, _others: [of_most(70) for _ in creations]), ("received", lambda whole, distance: max(0.0, whole - of_most(9) * distance))):
            replaced = mock.patch.object(signals, name, other)
            replaced.start()
            self.addCleanup(replaced.stop)
        super().setUp()


class OtherSignalsTests(OtherWay, SignalThatIsThereTests):
    pass


class ClockTests(WaitingCase):
    def test_an_hour_in_which_nothing_comes(self):
        self.settled()
        asked, still, walks = len(self.stand_in.asked), self.disk(), self.walks()
        self.assertEqual(self.later(SECOND, 3600), [])
        self.assertEqual((walks.call_count, len(self.stand_in.asked), self.go.wakes, self.disk()), (3600, asked, [], still))

    def test_a_time_that_comes(self):
        begun = self.world_clock.now
        node = self.add_exactly(leaf("ok", 1, judged("clock", threshold=begun + 900)))
        self.assertEqual((self.later(SECOND, 899), self.log()), ([], []))

        def holds():  # the threshold gets a little harder with the time that passes, as every one does
            [judgment] = self.do("/Agent/behavior_tree", "read", node=node)[0]["condition"]
            return self.world_clock.now + SECOND >= judgment["threshold"]["at"]

        while not holds():
            self.assertEqual(self.later(SECOND), [])
        self.assertLess(self.world_clock.now, begun + 1000)
        self.later(SECOND, 2)
        self.assertIn(1, self.log())

    def test_after_failures_and_when_it_is_opened_again_it_goes_on(self):
        for _ in range(3):
            with mock.patch.object(initial, "_has_something_to_do", side_effect=ValueError("it fails")), self.assertLogs("harness_agent.world", "WARNING"):
                [failed] = self.later(SECOND)
            self.assertEqual((failed.cause, failed.failure is not None, failed.changed), (Event(CLOCK_EVENT), True, []))
        self.open()
        self.w.begin()
        walks = self.walks()
        self.later(SECOND, 5)
        self.assertEqual(walks.call_count, 5)
        self.later(86400.5)  # once, however long nobody looked
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual(walks.call_count, 6)
        self.later(SECOND)
        self.assertEqual(walks.call_count, 7)

    def test_a_node_with_a_condition_in_which_nothing_is_triggered_leaves_nothing(self):
        self.add({"kind": "Sequence", "condition": judged("remaining quota"), "children": [leaf("ok", 1, happens("a"))]})
        still = self.disk()
        self.assertEqual((self.later(SECOND, 5), self.disk()), ([], still))
        self.happen("a")
        self.assertEqual(self.log(), [1])

    def test_a_node_that_wakes_the_model_does_not_begin_again_while_its_wake_goes_on(self):
        self.settled()
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.asked.clear()
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        node = self.add({"kind": "leaf", "condition": judged("remaining quota"), "action": {"kind": "wake", "before": [{"path": "/Agent", "program": "write_cause"}]}})
        self.assertEqual(len(self.later(SECOND)), 1)
        still = self.disk()
        self.assertEqual((self.later(SECOND, 5), len(self.stand_in.asked), self.disk()), ([], 1, still))
        self.assertEqual(cause_in(self.stand_in.asked[0]), "What caused this wake: clock event.")
        self.happen("a")  # for what comes there is another at the same time
        self.assertEqual(len(self.go.wakes), 2)
        release.set()
        self.settled()
        self.assertEqual({one["cause"]["what"] for one in self.do("/Agent/memory", "find", node=node)["records"]}, {"clock event", "external event probe/a"})
        self.later(SECOND)
        self.settled()
        self.assertEqual(len(self.stand_in.asked), 3)


class EarlierTests(WaitingCase):
    """In an earlier version the clock event was an item on the blackboard."""

    CLOCKED = [{"item": {"what": "clock event", "object": None}, "direction": "not below", "threshold": 5}]

    def test_a_node_and_a_record_that_name_the_clock_event_are_read_and_hold_no_more(self):
        node = self.add(leaf("ok", 1, happens("a")))
        self.happen("a")
        [record] = self.do("/Agent/memory", "find", node=node)["records"]
        with self.w._changing():
            for path, more in ((node, {"condition": self.CLOCKED}), (record["record"], {"situation": {"items": [situation.item("clock event", 100), situation.item("clock", 5.0)]}})):
                self.w._change(self.w.resolve(path), self.content(path) | more)
        self.open()
        self.w.begin()
        self.assertEqual((self.later(SECOND, 3), self.log()), ([], [1]))
        self.assertEqual(self.do("/Agent/behavior_tree", "read", node=node)[0]["condition"][0]["item"], self.CLOCKED[0]["item"])
        [found] = self.do("/Agent/memory", "find", node=node)["records"]
        self.assertEqual(found["cause"], situation.item("clock event", 100))
        self.happen("b")
        self.settled()
        self.assertEqual(self.log(), [1])

    def test_no_new_condition_names_it(self):
        with self.assertRaisesRegex(WorldError, "nothing on the blackboard is 'clock event'"):
            self.add(leaf("ok", 1, self.CLOCKED))


class FileTests(WaitingCase):
    def world(self, name="world", *, top_level, **options):
        self.work = self.base / "work"
        self.work.mkdir(exist_ok=True)
        return super().world(name, top_level=top_level | {"workspace": WorkDirectory(self.work)}, **options)

    def test_a_file_that_a_command_wrote_arrives_once_within_an_interval(self):
        self.go_to("/")
        self.add(leaf("ok", 1, judged(ARRIVED, "/new.txt")))
        self.later(SECOND, 3)
        (self.work / "new.txt").write_text("hi", encoding="utf-8")
        self.later(SECOND)
        self.assertEqual(self.log(), [1])
        self.later(SECOND, 10)
        self.assertEqual(self.log(), [1])


class PassingTests(WaitingCase):
    """From the conversation the Agent goes to the Terminal, by the App. The signal of the browser is the strongest where it passes, and the node waits for it to be as strong as there."""

    HERS, STEPS = "/App/chat/test:ada", ("..", "..", "terminal")

    def setUp(self):
        super().setUp()
        self.message()
        self.settled()
        self.go_to(self.HERS)
        there = {at: self.received(BROWSER, at) for at in ("/App/chat", "/App", "/App/terminal")}
        self.assertLess(max(there["/App/chat"], there["/App/terminal"]), there["/App"] - of_most(1))
        self.stand_in.answer = lambda _given, _stopped: Reply()
        # A condition that names a signal has it measured in every tick.
        self.node = self.add_exactly({"kind": "leaf", "condition": judged(ARRIVED, BROWSER, there["/App"] - of_most(1)) + judged(RECEIVED, "/App/chat"), "action": NOTHING}, position=0)
        self.before = self.last()

    def was_triggered_by_what_was_received_in_the_app(self):
        self.settled()
        self.assertEqual(self.w.path(self.w.location(self.agent)), "/App/terminal")
        ticks, places = self.ticks(self.before), [self.there(at) for at in ("/App/chat", "/App", "/App/terminal", self.HERS)]
        for tick in ticks:  # each is of one location, and has all that is received there
            self.assertIn(self.on_the_blackboard(tick), places)
        first = next(tick for tick in ticks for one in tick.result["triggered"] if one["node"] == self.node)
        self.assertIn(situation.item(ARRIVED, self.received(BROWSER, "/App"), BROWSER, self.w.resolve(BROWSER).id), first.result["situation"]["items"])
        self.assertEqual(self.on_the_blackboard(first), places[1])

    def moves(self):
        return [{"kind": "call", "path": "/Agent", "program": "move", "arguments": {"step": step}} for step in self.STEPS]

    def test_step_by_step(self):
        for step in self.STEPS:
            self.do("/Agent", "move", step=step)
            self.settled()
        self.was_triggered_by_what_was_received_in_the_app()

    def test_by_a_node_that_goes_on_at_once(self):
        self.add({"kind": "Sequence", "condition": happens("go"), "children": [leaf("ok", 1) | {"action": move} for move in self.moves()]}, position=0)
        self.happen("go")
        self.was_triggered_by_what_was_received_in_the_app()

    def test_by_the_model_in_one_wake(self):
        def answer(given, _stopped):
            done = len(calls_in(given))
            return Reply([call("/Agent", "move", step=step) for step in self.STEPS] if "probe/go" in cause_in(given) and not done else [])

        self.stand_in.answer = answer
        self.happen("go")
        self.was_triggered_by_what_was_received_in_the_app()

    def test_in_one_change(self):
        before = [{name: move[name] for name in ("path", "program", "arguments")} for move in self.moves()]
        self.add({"kind": "leaf", "condition": happens("go"), "action": {"kind": "wake", "before": before}}, position=0)
        self.happen("go")
        self.was_triggered_by_what_was_received_in_the_app()


class OtherPassingTests(OtherWay, PassingTests):
    pass


class LocationTests(WaitingCase):
    """All that is received at one location is on the blackboard, whatever the tick is for (8.1)."""

    def test_a_message_comes_and_no_node_names_a_signal(self):
        self.go_to("/App")
        tick = self.message()
        items = self.content("/Agent/blackboard")["items"]
        self.assertEqual(items, tick.result["situation"]["items"])
        for path in (BROWSER, "/App/terminal"):
            self.assertIn(situation.item(RECEIVED, self.received(path, "/App"), path), items)
        self.assertGreater(min(self.received(path, "/App") for path in (BROWSER, "/App/terminal")), 0)
        self.assertEqual([one["what"] for one in situation.came(tick.result["situation"])], ["external event chat/message"])
        self.assertLessEqual({"clock", "remaining quota"}, {one["what"] for one in items})

    def test_at_the_chat_there_is_what_is_received_there_and_a_path_leads_to_the_terminal(self):
        self.go_to("/App/chat")
        read = lambda given: [one for one in calls_in(given) if one["path"] == "/App/terminal"]
        self.stand_in.answer = lambda given, _stopped: Reply([] if read(given) else [call("/App/terminal", "read")])
        self.assertEqual(self.on_the_blackboard(self.happen("a")), self.there("/App/chat"))
        self.settled()
        [called] = read(self.stand_in.asked[-1])
        self.assertNotIn("failed", called)
        self.assertEqual(self.w.path(self.w.location(self.agent)), "/App/chat")

    def test_it_is_the_same_for_a_move_an_event_and_the_clock(self):
        self.go_to(self.FAR)
        before = self.last()
        self.go_to("/App")
        moved = self.ticks(before)[-1]
        event = self.happen("a")
        self.add(leaf("ok", 1, judged("remaining quota")), position=0)
        [clock] = self.later(SECOND)
        for tick, came in ((moved, ARRIVED), (event, "external event probe/a"), (clock, None)):
            with self.subTest(came):
                self.assertEqual({one["what"] for one in situation.came(tick.result["situation"])}, {came} - {None})
                self.assertEqual(self.on_the_blackboard(tick), self.there("/App"))

    def test_it_creates_something_and_goes_on_at_once(self):
        self.go_to("/App")
        new = "/App/probe/new"
        self.add_exactly(leaf("ok", "found", judged(ARRIVED, new) + judged(RECEIVED, BROWSER, self.received(BROWSER, "/App"))), position=0)
        self.add({"kind": "Sequence", "condition": happens("go"), "children": [
            leaf("ok", 1) | {"action": {"kind": "call", "path": "/App/probe", "program": "make", "arguments": {"name": "new"}}},
            leaf("ok", 2) | {"action": {"kind": "call", "path": "/Agent", "program": "move", "arguments": {"step": "terminal"}}}]}, position=0)
        before = self.happen("go").number
        self.settled()
        self.assertEqual((self.log(), self.w.path(self.w.location(self.agent))), (["found"], "/App/terminal"))
        self.assertGreater(self.received(BROWSER, "/App"), self.received(BROWSER, "/App/terminal"))
        [tick] = [one for one in self.ticks(before) if situation.came(one.result["situation"])[0]["object"] == new
                  and self.on_the_blackboard(one)[new] == self.received(new, "/App")]
        self.assertEqual(self.on_the_blackboard(tick), self.there("/App"))

    def test_the_location_where_something_arrived_is_gone(self):
        self.do("/App/probe", "make", name="place")
        self.go_to("/App/probe/place")
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        self.do("/App/probe", "make", name="new")
        strength = self.received("/App/probe/new", "/App/probe/place")
        self.do("/Agent", "move", step="..")
        with self.w._changing():
            self.w._remove(self.w.resolve("/App/probe/place"))
        before = min(one.number for one in left) - 1
        self.open()
        self.w.begin()
        self.settled()
        first = self.ticks(before)[0]
        self.assertEqual(situation.came(first.result["situation"]), [situation.item(ARRIVED, strength, "/App/probe/new", self.w.resolve("/App/probe/new").id)])


class OtherLocationTests(OtherWay, LocationTests):
    pass


class BeginningTests(AgentCase):
    """What was there when the world began arrives once at the Agent, which begins to wait then."""

    def world(self, *args, **options):
        world = super().world(*args, **options)
        world.arrives_at_first = True
        return world

    def test_what_is_there_at_the_beginning_arrives_once(self):
        there = {self.w.path(obj) for obj, _ in self.w.signals(None) if not self.w.path(obj).startswith("/Agent")}
        self.assertIn("/App", there)
        came = lambda: sorted(one["object"] for tick in self.ticks() for one in situation.came(tick.result["situation"]))
        self.assertEqual(came(), sorted(there))
        self.w.event_occurred(CLOCK_EVENT)
        self.open()
        self.w.begin()
        self.assertEqual(came(), sorted(there))


if __name__ == "__main__":
    unittest.main()
