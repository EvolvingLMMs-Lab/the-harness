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
from harness_agent.app.tasks import programs
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, signals
from harness_agent.world.backends import WorkDirectory
from test_world_agent_growth import LAST, NOTHING, GrowthCase
from test_world_agent_tick import ADA, FIRST, PROBE, of_most
from test_world_agent_wake import BOB, call, calls_in, cause_in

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
        self.gone = getattr(self, "gone", 0) + 1  # another event each time, for which there is no node yet
        before = self.happen(f"go{self.gone}").number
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


class AppearingTests(OwnCase):
    """A task appears as an object that the App creates of its own accord. It is not what a call of the model created, though a call can have led to it: the model does not know of it, and is woken by its signal."""

    BROWSE = call("/App/browser", "open", url="https://a.example/")
    SAY = call("/App/chat", "send", participant=ADA, content={"text": "hello"})
    ASK = call("/App/tasks", "create", text="buy tea")

    def tasks(self):
        """The paths of the tasks of the introduction that are there."""
        return [path for path in map("/App/tasks/{}".format, self.names("/App/tasks")) if self.content(path)["group"]]

    def became(self, component, done, made):
        self.event(component, done, made, content={"title": "A", "text": "snow"} if done == "opened" else {})

    def last_thing(self, *calls, then=lambda: None, wakes=2):
        """The model does the last thing of a group in a wake. The next group is created then, comes as something new, and wakes the model. Gives the paths of its tasks."""
        there = self.tasks()
        came, woken = self.in_a_wake(*calls, then=then)
        new = [path for path in self.tasks() if path not in there]
        self.woken_by(came, new)
        self.assertEqual(woken, wakes)
        return new

    def woken_by(self, came, paths):
        """Each came once, as the signal of something new, and the model was woken for them."""
        self.assertTrue(paths)
        self.assertEqual(sorted(one for one in came if one[1] in paths), sorted((ARRIVED, path) for path in paths))
        for tick in self.ticks():
            if set(paths) & {one["object"] for one in situation.came(tick.result["situation"])}:
                [node] = self.triggered(tick)
                self.assertNotEqual(node, OF_OWN)
                self.assertIn(node, [wake.node for wake in self.ended])
        self.assertTrue([given for given in self.stand_in.asked if paths[0] in cause_in(given)])  # also while the wake goes on that led to it

    def at(self, time):
        """The clock shows a time. Gives what came, and how often the model was woken."""
        before, ended = self.last(), len(self.ended)
        self.world_clock.now = time
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        return self.came_since(before), len(self.ended) - ended

    def test_only_what_is_there_at_the_beginning_gives_a_signal(self):
        self.assertEqual(self.names("/App/tasks"), ["1", "2", "3"])
        self.assertEqual({path for what, path in self.came_since(0) if path and path.startswith("/App/tasks/")}, {f"/App/tasks/{number}" for number in (1, 2, 3)})

    def test_the_next_group_whatever_the_last_thing_of_the_one_before_is(self):
        says = (self.SAY, lambda: self.became("chat", "sent", self.returned[0]))
        browses = (self.BROWSE, lambda: self.became("browser", "opened", self.returned[0]))
        asks = (self.ASK, lambda: None)
        claims = (call("/App/tasks", "claim", task="/App/tasks/4"), lambda: self.at(self.world_clock.now))  # which creates nothing, so the clock is waited for
        for name, first, last, wakes in (("a message", (browses, asks), says, 2), ("a page", (says, asks), browses, 3),  # what is on the page wakes it too
                                         ("a task", (says, browses), asks, 2), ("a claim", (says, browses), claims, 2)):
            with self.subTest(name):
                if name == "a claim":
                    self.event("tasks", "create", participant=ADA, content={"text": "draw a cat"})
                    self.settled()
                for made, then in first:
                    self.in_a_wake(made, then=then)
                self.assertEqual(len(self.tasks()), 3)
                self.assertEqual(len(self.last_thing(last[0], then=last[1], wakes=wakes)), 3)
                self.doCleanups()
                self.setUp()

    def test_the_last_group_when_an_entry_of_the_calendar_was_created(self):
        """Nothing is sent out for it, and no event says that it was done."""
        for made, then in ((self.BROWSE, lambda: self.became("browser", "opened", self.returned[0])), (self.ASK, lambda: None), (self.SAY, lambda: self.became("chat", "sent", self.returned[0]))):
            self.in_a_wake(made, then=then)
        self.event("terminal", ALLOW, TERMINAL, participant=ADA, content={"program": "execute"})
        self.in_a_wake(call(TERMINAL, "execute", command="date"), call("/App/showcase", "publish", title="Rain", kind="text", body="rain"), then=lambda: (
            self.event("terminal", "ended", TERMINAL, content={"number": self.returned[0], "exit_code": 0, "output": "today"}), self.became("showcase", "sent", self.returned[1])))
        self.assertEqual(len(self.tasks()), 6)
        self.assertEqual(len(self.last_thing(call("/App/calendar", "create", text="tea", time=2_000_000_000.0))), 2)

    def test_on_its_day_when_nothing_was_done(self):
        self.at(self.world_clock.now)
        began = self.content("/App/tasks")["began"]
        for day, there in ((2, 3), (4, 6)):
            morning = programs._morning(began, day - 1)
            self.at(morning - 1)
            self.assertEqual(len(self.tasks()), there)
            before = self.tasks()
            came, woken = self.at(morning)
            self.woken_by(came, [path for path in self.tasks() if path not in before])
            self.assertEqual(woken, 1)
        self.assertEqual(len(self.tasks()), 8)

    def test_one_that_is_to_appear_later(self):
        def by_the_model(**asked):
            came, woken = self.in_a_wake(call("/App/tasks", "create", **asked))
            self.assertEqual((came, woken), ([], 1))
            return self.returned[0]

        def by_the_person(**asked):
            self.event("tasks", "create", participant=ADA, content=asked)
            self.settled()
            return f"/App/tasks/{self.content('/App/tasks')['tasks']}"

        for creates in (by_the_model, by_the_person):
            with self.subTest(creates.__name__):
                now = self.world_clock.now
                path = creates(text="buy tea", appears=now + 3600)
                self.at(now + 3599)
                self.assertNotIn(path.rpartition("/")[2], self.names("/App/tasks"))
                self.assertEqual(self.at(now + 3600), ([(ARRIVED, path)], 1))
                self.assertIn(path.rpartition("/")[2], self.names("/App/tasks"))

    def test_one_that_the_model_creates_and_that_is_there_at_once_does_not_wake_it(self):
        self.assertEqual(self.in_a_wake(self.ASK), ([(OWN, "/App/tasks/4")], 1))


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
        came, woken = self.in_a_wake(call(TERMINAL, "execute", command="weather"), then=thread.join)  # the wake goes on until it has ended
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
        self.assertTrue(thresholds.holds(node["condition"][0]["threshold"], OWN, "not below", signals.LEAST_RECEIVED))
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
        self.do(TREE, "change", node=OF_OWN, condition=[{"item": {"what": OWN, "object": None}, "direction": "not below", "threshold": of_most(99)}])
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
    """The model calls nothing and ends the wake itself: a node grows that does nothing for the same of the same object. Whether it gives a text besides makes no difference."""

    COMES = 60  # times

    def setUp(self):
        disk = mock.patch("os.fsync")  # so much comes here that waiting for the disk would be most of the time
        disk.start()
        self.addCleanup(disk.stop)
        super().setUp()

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
                for _ in range(self.COMES if text else 1):
                    self.world_clock.now += 3600
                    self.assertEqual((self.signal_of(TERMINAL), len(self.stand_in.asked)), ([grown], asked))
                self.assertTrue(self.ended[-1].due)
                self.doCleanups()
                self.setUp()

    def test_when_the_node_is_too_hard_to_trigger_by_then_the_situation_has_one_again(self):
        self.signal_of(TERMINAL)
        grown = self.grew()
        for number in range(40):  # what is new meanwhile keeps the last node easy to trigger, and not the one that grew
            self.world_clock.now += 10 * 86400
            self.assertEqual(self.happened(f"new {number}"), [LAST])
        self.assertEqual(self.signal_of(TERMINAL), [LAST])
        self.assertEqual((self.grew(), self.action(grown), self.ended[-1].due), (grown, "nothing", True))
        self.world_clock.now += 86400
        self.assertEqual(self.signal_of(TERMINAL), [grown])

    def test_the_same_event_does_not_wake_it_again(self):
        self.world_clock.now += 3600
        for object in (None, TERMINAL):
            with self.subTest(object):
                there = set(self.children())
                self.assertEqual(self.happened("b" if object else "a", object), [LAST])
                [grown], wake = set(self.children()) - there, self.ended[-1]
                self.assertEqual((self.items(grown), self.action(grown), self.grew(wake), wake.due),
                                 ([{"what": f"external event probe/{'b' if object else 'a'}"} | ({"object": object} if object else {"no_object": True})], "nothing", grown, True))
                asked = len(self.stand_in.asked)
                for _ in range(self.COMES):
                    self.world_clock.now += 3600
                    self.assertEqual(self.happened("b" if object else "a", object), [grown])
                self.assertEqual(len(self.stand_in.asked), asked)
        self.assertEqual(self.happened("b", "/App/chat"), [LAST])  # of another object
        self.assertEqual(self.happened("c", TERMINAL), [LAST])  # another event

    def test_each_message_is_another_one(self):
        for text in ("that was not for me", ""):
            with self.subTest(text):
                self.gives(text)
                for number in range(1, 4):
                    asked = len(self.stand_in.asked)
                    self.assertEqual((self.said("hi"), len(self.stand_in.asked)), ([LAST], asked + 1))
                    [grown] = [path for path in self.children() if self.items(path)[0] == {"what": "external event chat/message", "object": f"/App/chat/test:ada/{number}"}]
                    self.assertEqual(self.action(grown), "nothing")
                self.doCleanups()
                self.setUp()

    def rest_for_what_is_in_one(self):
        return [path for path in self.children() if self.action(path) == "nothing" and any("in" in item for item in self.items(path))]

    def test_after_very_many_messages_without_an_answer_the_next_wakes_it(self):
        reads = call("/App/chat", "read", participant=ADA)
        for asks in ((), (reads,)):
            with self.subTest(asks):
                self.stand_in.answer = lambda given, _stopped, asks=asks: Reply([] if calls_in(given) else asks)
                resting = 0
                for _ in range(self.COMES):
                    self.world_clock.now += 3600
                    self.said("hi")
                resting = sum(self.action(path) == "nothing" for path in self.children())
                self.assertGreater(resting, 0)
                asked = len(self.stand_in.asked)
                self.said("are you there?")
                self.assertGreater(len(self.stand_in.asked), asked)
                self.assertEqual(self.rest_for_what_is_in_one(), [])
                self.doCleanups()
                self.setUp()

    def test_in_a_world_of_an_earlier_version_what_grew_for_all_that_is_in_an_object_is_taken_out(self):
        """What the model added so stays. What grew for something about no object says that now."""
        cy, message = {"platform": "test", "account": "cy"}, "external event chat/message"
        acts = lambda given, _stopped: Reply([] if calls_in(given) or "external event" not in cause_in(given) else [call("/App/probe", "ok", n=1)])

        def earlier(one):
            return {"what": one["what"]} | ({"object": None} if one["object"] is None else {"in": situation.container(one["object"])})

        for version in (6, 7):
            with self.subTest(version):
                with mock.patch.object(situation, "itself", earlier):
                    self.said("hi")
                    self.happened("a")
                    self.stand_in.answer = acts
                    self.said("hi", BOB)
                    self.happened("b")
                own = self.add({"kind": "leaf", "condition": [{"item": {"what": message, "in": "/App/chat/test:cy"}, "direction": "not below", "threshold": 0}], "action": NOTHING})
                wide = {self.items(path)[0]["in"]: path for path in self.children() if "in" in self.items(path)[0]}
                [rests, acts_again] = [next(path for path in self.children() if self.items(path)[0] == {"what": f"external event probe/{kind}", "object": None}) for kind in "ab"]
                self.assertEqual({self.action(path) for path in wide.values()}, {"nothing", "call"})
                self.assertEqual([self.said("and you?", one) for one in (ADA, BOB, cy)], [[wide[f"/App/chat/test:{name}"]] for name in ("ada", "bob", "cy")])
                self.assertEqual(self.happened("a", TERMINAL), [rests])
                with self.w._changing():
                    self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: version})
                self.open()
                self.w.begin()
                self.assertEqual([(self.said("are you there?", one), len(self.stand_in.asked)) for one in (ADA, BOB, cy)], [([LAST], 1), ([LAST], 2), ([own], 2)])
                self.assertEqual([path for path in self.children() if any("in" in item for item in self.items(path))], [own])
                self.assertEqual([self.items(path) for path in (rests, acts_again)], [[{"what": f"external event probe/{kind}", "no_object": True}] for kind in "ab"])
                self.assertEqual([self.happened(kind) for kind in "ab"], [[rests], [acts_again]])
                self.assertEqual([self.happened(kind, TERMINAL) for kind in "ab"], [[LAST], [LAST]])
                self.assertEqual(self.content("/Agent")[initial.BROUGHT], initial.VERSION)
                self.doCleanups()
                self.setUp()

    def test_an_event_by_which_its_object_was_removed_is_of_that_one(self):
        """At the same path there is another one later, and then that is removed."""
        path = None
        for _ in range(2):
            self.event("browser", "subscribe", participant=ADA, content={"url": "https://example.org/feed"})
            self.settled()
            [name] = self.names("/App/browser")
            path, id = f"/App/browser/{name}", self.w.resolve(f"/App/browser/{name}").id
            before = self.last()
            self.event("browser", "unsubscribe", participant=ADA, content={"url": "https://example.org/feed"})
            self.settled()
            self.assertEqual([(one["object"], one["id"]) for tick in self.ticks(before) for one in situation.came(tick.result["situation"])], [(path, id)])
            self.assertEqual(self.ended[-1].node, LAST)


del GrowthCase

if __name__ == "__main__":
    unittest.main()
