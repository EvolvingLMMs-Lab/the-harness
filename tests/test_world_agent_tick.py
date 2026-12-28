"""The Agent of a world (harness_agent.agent): what it contains, what is on its blackboard, and how a tick walks its behavior tree."""

from __future__ import annotations

import ast
import contextlib
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness.sdk import SpendingLimit
from harness_agent.agent import INITIAL_AGENT, AgentExecutions, Reply, initial, nodes, situation, thresholds
from harness_agent.app import (AGENT, AGENT_STORAGE, ANYONE, APP, COMPONENTS, STORAGE, Component, ObjectStore, create_initial_objects,
                               exchanged, having, native, natives, only)
from harness_agent.app.browser import BROWSER
from harness_agent.app.chat import CHAT
from harness_agent.app.terminal import TERMINAL
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, Event, Failed, Model, NoSuchObject
from harness_agent.world.signals import MOST
from said import words
from test_agent_app import AppCase
from test_world_objects import execute
from test_world_programs import CALL, source

ADA = {"platform": "test", "account": "ada"}
FIRST = "/Agent/behavior_tree/1"  # the root, a Selector
CAUSED = [{"item": "cause", "direction": "not below", "threshold": 0}]  # holds in every tick


def note(me, arguments):
    me.change(me.content() | {"log": [*me.content()["log"], arguments["n"]]})


def fail(me, arguments):
    note(me, arguments)
    raise ValueError("it fails")


def long(me, arguments):
    note(me, arguments)
    me.go_on()


# A component whose programs succeed, fail and go on, and to which things happen that create no object.
PROBE = Component("probe", lambda app: {"log": []} | having(
    ok=(native("probe.ok"), ANYONE), fail=(native("probe.fail"), ANYONE), long=(native("probe.long"), ANYONE),
    make=(source("me.create(a['name'])"), ANYONE), ask=(CALL, ANYONE), receive=(native("probe.receive"), only(app))), "receive",
    {"probe.ok": note, "probe.fail": fail, "probe.long": long, "probe.receive": lambda me, value: {"kind": value["kind"], "object": value["object"]}})


def leaf(program, n, condition=CAUSED):
    return {"kind": "leaf", "condition": condition, "action": {"kind": "call", "path": "/App/probe", "program": program, "arguments": {"n": n}}}


def judged(what, object=None, threshold=0, direction="not below"):
    return [{"item": {"what": what, "object": object}, "direction": direction, "threshold": threshold}]


def happens(kind):
    """A condition that holds when something of this kind happens to the probe."""
    return judged(f"external event probe/{kind}")


class StandIn:
    """In place of a model. It is asked as one is, and answers what the test says: `answer(context, stopped)` gives the reply.
    It can make calls meanwhile, with `call`."""

    def __init__(self, model):
        self.model, self.asked, self.answer = model, [], lambda context, stopped: Reply()

    def __call__(self, context, *, on_begin, call):
        stopped = threading.Event()
        execution = self.model.begin(None, on_stop=stopped.set)
        if execution is None:
            raise SpendingLimit()
        on_begin(execution)
        self.asked.append(context)
        self.call = call
        try:
            return self.answer(context, stopped)
        finally:
            self.model.report(execution, {"cost_usd": 0.01}, finished=True)


class AgentCase(AppCase):
    COMPONENTS = (CHAT, BROWSER, TERMINAL, PROBE)
    FAR = "/"  # a location that is there too, so many steps from the App that no signal from there is received
    AT = "/"  # where the Agent is when the world begins
    SEED = 0  # of the world, a byte: what it draws is the same in every run

    def setUp(self):
        self.go = None
        super().setUp()
        self.w.begin()
        self.settled()

    def open(self, go_on=None):
        if self.go is not None:
            self.go.close()
        if self.w is not None:
            self.w.close()
            self.store.close()
            self.agents.close()
        else:
            self.world_clock.now = 1_000_000.0
        self.store = ObjectStore(self.base / "world" / "app.db", natives(self.COMPONENTS))
        self.agents = ObjectStore(self.base / "world" / "agent.db", natives([INITIAL_AGENT]))
        self.addCleanup(self.store.close)
        self.addCleanup(self.agents.close)
        self.model = Model(self.base / "world", clock=self.world_clock)
        self.ended, self.others = [], []
        self.stand_in = StandIn(self.model)
        self.go = AgentExecutions(self.stand_in, on_end=self.ended.append)
        self.addCleanup(self.go.close)
        with mock.patch("os.urandom", lambda count: bytes([self.SEED]) * count):
            self.w = self.world(attached={STORAGE: self.store}, top_level={AGENT_STORAGE: self.agents}, model=self.model,
                                send=lambda number, value: self.sent.append(value), go_on=go_on or self.take)
        if self.w.begun():
            self.go.resume(self.w)
        else:
            create_initial_objects(self.w, self.COMPONENTS, INITIAL_AGENT)
            with self.w.initial_state() as state:
                container = None
                for name in filter(None, self.FAR.split("/")):
                    container = state.create(container, name)
                for name in filter(None, self.AT.split("/")):
                    self.w._move(self.agent, name)

    def take(self, execution):
        (self.go if execution.record.path == "/Agent" else self.others.append)(execution)

    @property
    def agent(self):
        return self.w.resolve("/Agent")

    def settled(self):
        """All wakes have ended."""
        while wakes := self.go.wakes:
            self.assertTrue(self.go.wait(wakes[0], 20))

    def do(self, path, program, **arguments):
        """A program is executed as for an event, and what goes on by it is handed over."""
        result = execute(self.w, self.w.resolve(path), program, arguments)
        self.w.begin()
        return result

    def add(self, node, **where):
        return self.do("/Agent/behavior_tree", "add", **node, **where)

    def happen(self, kind, object=None):
        """Something happens to the probe. Gives the tick."""
        return self.tick_of(self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", kind, object=object)))

    def message(self, text="hi", participant=ADA):
        return self.tick_of(self.w.event_occurred(EXTERNAL_EVENT, exchanged("chat", "message", participant=participant, content={"text": text})))

    def tick_of(self, occurred):
        self.assertTrue(occurred.entered, occurred.reason)
        [tick] = [one for one in self.ticks(min(occurred.executions) - 1) if one.number in occurred.executions
                  and one.cause == Event(EXTERNAL_EVENT)]
        return tick

    def ticks(self, after=0):
        return list(self.w.executions(after, object=self.agent, program="tick"))

    def clock_wakes(self):
        """An hour passes in which nothing comes, and then a node that is there for whatever the clock shows wakes the model. It is gone after that."""
        node = self.add({"kind": "leaf", "condition": judged("remaining quota"), "action": self.content(FIRST + "/1")["action"]})
        self.world_clock.now += 3600
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        self.do("/Agent/behavior_tree", "remove", node=node)

    def log(self):
        return self.content("/App/probe")["log"]

    def blackboard(self):
        return [(one["what"], one["object"], one["value"]) for one in self.content("/Agent/blackboard")["items"]]

    def go_to(self, path):
        for step in [".."] * (self.w.path(self.w.location(self.agent)).rstrip("/").count("/")) + path.strip("/").split("/"):
            if step:
                self.do("/Agent", "move", step=step)
        self.assertEqual(self.w.path(self.w.location(self.agent)), path)
        self.settled()


class CompositionTests(AgentCase):
    COMPONENTS = COMPONENTS

    def test_what_the_agent_contains(self):
        self.assertEqual(self.names(), [APP, AGENT])
        self.assertEqual(self.names("/Agent"), ["behavior_tree", "blackboard", "memory"])
        self.assertEqual(self.names("/Agent/behavior_tree"), ["1"])
        self.assertEqual(self.content(FIRST)["kind"], "Selector")
        self.assertEqual(self.names(FIRST + "/1"), [])
        self.assertEqual(self.content(FIRST + "/1")["action"]["kind"], "wake")
        for path in ("/Agent/behavior_tree", "/Agent/blackboard", "/Agent/memory", FIRST, FIRST + "/1", self.do("/Agent/memory", "create", text="a")):
            obj = self.w.resolve(path)
            self.assertEqual(self.w.path(obj), path)
            self.assertEqual(self.w.path(self.w.location(obj)), path.rpartition("/")[0])
            self.assertGreater(self.w.strength(obj), 0)
            self.assertIn(obj, [one for one, _ in self.w.signals(self.w.location(obj))])
        for path in ("/model", "/Agent/model", "/Agent/context", "/Agent/contexts"):
            with self.assertRaises(NoSuchObject):
                self.w.resolve(path)

    def test_the_same_agent_is_there_when_the_world_is_opened_again(self):
        there = {path: self.content(path) for path in ("/Agent", "/Agent/behavior_tree", FIRST, FIRST + "/1", "/Agent/memory")}
        self.open()
        self.w.begin()
        self.assertEqual({path: self.content(path) for path in there}, there)

    def test_the_fields_of_a_node(self):
        self.assertEqual(set(self.content(FIRST)), {"kind", "condition", "children", "computed_until", "programs", "permissions"})
        leaf = self.content(FIRST + "/1")
        self.assertEqual(set(leaf), {"kind", "condition", "action", "computed_until", "programs", "permissions"})
        [judgment] = leaf["condition"]
        self.assertEqual((set(judgment), judgment["item"], judgment["direction"]), ({"item", "direction", "threshold"}, "cause", "not below"))
        self.assertEqual({name: sorted(self.content(path)["programs"]) for name, path in (("tree", "/Agent/behavior_tree"), ("node", FIRST), ("leaf", FIRST + "/1"))},
                         {"tree": ["add", "change", "grow", "permit", "plant", "read", "remove"]}
                         | dict.fromkeys(("node", "leaf"), ["change", "determine", "insert", "read", "remove", "settle", "split", "trigger"]))


class WalkTests(AgentCase):
    def test_the_three_composites_with_what_their_nodes_return(self):
        # What a node of the kind returns when these are what its nodes return, and how many of them it walks.
        cases = [
            ("Selector", "fail fail", "failure", 2), ("Selector", "fail ok fail", "success", 2), ("Selector", "ok long", "success", 1),
            ("Selector", "fail long ok", "running", 2),
            ("Sequence", "ok ok", "success", 2), ("Sequence", "ok fail ok", "failure", 2), ("Sequence", "ok long ok", "running", 2),
            ("Sequence", "long fail", "running", 1),
            ("Parallel", "ok ok", "success", 2), ("Parallel", "fail ok long", "failure", 3), ("Parallel", "ok long ok", "running", 3),
        ]
        for number, (kind, children, *_) in enumerate(cases):
            # To see what the node returns: only if it succeeds is the second of a Sequence walked, only if it fails that of a Selector.
            tried = {"kind": kind, "condition": happens(str(number)),
                     "children": [leaf(program, f"{number}.{place}") for place, program in enumerate(children.split())]}
            self.add({"kind": "Selector", "condition": happens(str(number)), "children": [
                {"kind": "Sequence", "children": [tried, leaf("ok", "succeeded")]}, leaf("ok", "failed")]})
        for number, (kind, children, result, walked) in enumerate(cases):
            with self.subTest(kind, children=children):
                before = len(self.log())
                tick = self.happen(str(number)).result
                said = {"success": ["succeeded"], "failure": ["failed"], "running": []}[result]
                self.assertEqual(self.log()[before:],
                                 [f"{number}.{place}" for place, program in enumerate(children.split()[:walked]) if program != "fail"] + said)
                self.assertEqual([one["result"] for one in tick["triggered"]][:walked],
                                 [{"ok": "success", "fail": "failure", "long": "running"}[program] for program in children.split()[:walked]])
                self.assertEqual(len(tick["triggered"]), walked + len(said))
                self.assertEqual(tick["result"], "running" if result == "running" else "success")
        self.assertEqual(self.stand_in.asked, [])

    def test_a_program_that_goes_on_is_not_called_again_until_it_has_ended(self):
        self.add(leaf("long", 1, happens("a")))
        self.happen("a")
        self.assertEqual(self.happen("a").result["result"], "running")
        self.assertEqual(self.log(), [1])
        self.happen("b")  # which that node does not handle
        self.settled()
        self.assertEqual(len(self.stand_in.asked), 1)
        self.others[0].end()
        self.happen("a")
        self.assertEqual(self.log(), [1, 1])

    def test_what_took_effect_before_a_failure_stays(self):
        self.add({"kind": "Sequence", "children": [leaf("ok", 1), leaf("fail", 2), leaf("ok", 3)]})
        self.add(leaf("ok", 4), position=2)
        tick = self.happen("a").result
        self.assertEqual(self.log(), [1, 4])
        self.assertEqual([one["result"] for one in tick["triggered"]], ["success", "failure", "success"])
        self.assertIn("it fails", tick["triggered"][1]["reason"])

    def test_a_path_that_leads_nowhere_and_a_call_that_is_not_allowed_fail(self):
        for number, (path, program) in enumerate((("/App/nothing", "read"), ("/App/chat", "receive"), ("/App/chat", "nothing"), ("/Agent/../Agent/memory", "record"))):
            self.add(leaf("ok", 0) | {"action": {"kind": "call", "path": path, "program": program}}, position=number)
        self.add(leaf("ok", "last"))
        self.assertEqual([one["result"] for one in self.happen("a").result["triggered"]], ["failure"] * 4 + ["success"])

    def test_a_tick_caused_in_a_tick_is_walked_after_it(self):
        made = {"kind": "call", "path": "/App/probe", "program": "make", "arguments": {"name": "new"}}
        self.add({"kind": "Sequence", "condition": happens("a"), "children": [
            leaf("ok", 1) | {"action": made}, leaf("ok", 2, happens("a"))]})
        self.add(leaf("ok", 3, judged("signal that arrived", "/App/probe/new")))
        self.happen("a")
        self.assertEqual(self.log(), [2, 3])
        _, last = self.ticks()[-2:]
        self.assertEqual(last.result["situation"]["items"][0]["object"], "/App/probe/new")

    def test_whoever_takes_the_walk_walks_all_that_wait(self):
        """With `walk_by`, the thread that is given a tick does not walk it: the one that took the walk does, once, with all that came by then in their order."""
        self.add(leaf("ok", 1, happens("a")))
        self.add(leaf("ok", 2, happens("b")))
        taken = []
        self.go._walk_by = lambda walk: not taken.append(walk)
        for kind in "ab":
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", kind))
        self.assertEqual((len(taken), self.log(), len(self.w.unfinished())), (1, [], 2))
        taken.pop()()
        self.assertEqual((self.log(), self.w.unfinished(), taken), ([1, 2], [], []))
        self.go._walk_by = lambda walk: False  # nobody takes it: the thread that is given the tick walks
        self.happen("a")
        self.assertEqual((self.log(), self.w.unfinished()), ([1, 2, 1], []))

    def test_a_tick_is_walked_when_nobody_takes_the_walk_and_the_one_that_walked_has_left(self):
        """A thread that is given a tick while another walks asks `walk_by`. If that does not take the walk, and the one that walked has
        left meanwhile because the tick seemed taken, the thread walks it itself: nobody else would until the next tick comes."""
        self.add(leaf("ok", 1, happens("a")))
        self.add(leaf("ok", 2, happens("b")))
        walk, walking, go_on, left = AgentExecutions._walk, threading.Event(), threading.Event(), threading.Event()
        first = threading.Thread(target=lambda: (self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a")), left.set()))

        def held(executions, execution):
            if threading.current_thread() is first and not walking.is_set():
                walking.set()
                go_on.wait(20)
            return walk(executions, execution)

        def nobody(_walk):
            if threading.current_thread() is not first:  # asked while the first walks, which ends its tick and looks for the next before the answer
                go_on.set()
                left.wait(20)
            return False

        self.go._walk_by = nobody
        with mock.patch.object(AgentExecutions, "_walk", held):
            first.start()
            self.assertTrue(walking.wait(20))
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "b"))
            first.join(20)
        self.assertEqual((self.log(), self.w.unfinished()), ([1, 2], []))

    def test_whoever_takes_the_walk_waits_for_one_that_still_walks_without_holding_during(self):
        """If `walk_by` takes the walk while an earlier thread still finishes its tick, the new walker waits before entering `during()`,
        then walks the remaining ticks and clears `_handed` instead of returning early and stranding them."""
        self.add(leaf("ok", 1, happens("a")))
        self.add(leaf("ok", 2, happens("b")))
        walk, walking, go_on = AgentExecutions._walk, threading.Event(), threading.Event()
        ready, during_entered, takers = threading.Event(), [], []
        first = threading.Thread(target=lambda: self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a")))

        @contextlib.contextmanager
        def tracked_during():
            during_entered.append(self.go._walking)
            yield True

        def held(executions, execution):
            if threading.current_thread() is first and not walking.is_set():
                walking.set()
                go_on.wait(20)
            return walk(executions, execution)

        def take(walk_ahead):
            if not ready.is_set():
                return False
            taker = threading.Thread(target=lambda: [None for _ in iter(lambda: walk_ahead(tracked_during, 1), False)])
            takers.append(taker)
            taker.start()
            return True

        self.go._walk_by = take
        with mock.patch.object(AgentExecutions, "_walk", held):
            try:
                first.start()
                self.assertTrue(walking.wait(20))
                ready.set()
                self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "b"))
                taker, = takers
                for _ in range(5000):
                    if not taker.is_alive():
                        break
                    frame = sys._current_frames().get(taker.ident)
                    if frame is not None and frame.f_code.co_name == "wait":
                        break
                    taker.join(0.001)
                during_while_first_walked = list(during_entered)
            finally:
                go_on.set()
            first.join(20)
            taker.join(20)
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
            takers[-1].join(20)
        self.assertEqual((self.log(), self.w.unfinished(), during_while_first_walked, during_entered), ([1, 2, 1], [], [], [False, False]))

    def test_whoever_takes_the_walk_can_walk_one_tick_at_a_time(self):
        """With `at_most`, the walk says whether ticks are left. They stay with whoever took it, also those that come between two of its calls."""
        self.add(leaf("ok", 1, happens("a")))
        self.add(leaf("ok", 2, happens("b")))
        taken = []
        self.go._walk_by = lambda walk: not taken.append(walk)
        for kind in "ab":
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", kind))
        walk, = taken
        self.assertTrue(walk(contextlib.nullcontext, 1))
        self.assertEqual((self.log(), len(self.w.unfinished())), ([1], 1))
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))  # nobody else is asked to walk: one does
        self.assertEqual((len(taken), self.log(), len(self.w.unfinished())), (1, [1], 2))
        self.assertTrue(walk(contextlib.nullcontext, 1))
        self.assertFalse(walk(contextlib.nullcontext, 1))  # the last one: none is left
        self.assertEqual((self.log(), self.w.unfinished()), ([1, 2, 1], []))
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "b"))  # now the next that is given a tick is asked again
        self.assertEqual((len(taken), len(self.w.unfinished())), (2, 1))
        self.assertFalse(taken.pop()(contextlib.nullcontext, 1))
        self.assertEqual((self.log(), self.w.unfinished()), ([1, 2, 1, 2], []))

    def test_a_node_added_in_a_tick_is_there_in_the_next(self):
        node = leaf("ok", "new", happens("a"))
        self.add({"kind": "leaf", "condition": happens("a"), "action": {"kind": "call", "path": "/Agent/behavior_tree", "program": "add",
                                                                        "arguments": node | {"position": 0}}})
        self.happen("a")
        self.assertEqual(self.log(), [])
        self.happen("a")
        self.assertEqual(self.log(), ["new"])

    def test_ticks_that_were_left_when_the_world_was_closed(self):
        self.add(leaf("ok", 1, happens("a")))
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        for _ in range(2):
            self.w.event_occurred(EXTERNAL_EVENT, exchanged("probe", "a"))
        self.assertEqual((len(left), self.log()), (2, []))
        left[0].call("/Agent", "measure", {"came": left[0].value, "signals": []})  # its walk begins, and is cut short
        self.open()
        self.w.begin()
        self.assertEqual((self.log(), self.w.unfinished()), ([1], []))
        self.assertEqual([one.result.get("ended") for one in self.ticks()[-2:]], ["interrupted", None])


class ConditionTests(AgentCase):
    FAR = "/a/b/c/d/e/f/g/h/i/j/k"

    def test_the_signal_of_the_browser_as_it_is_received(self):
        browser = self.w.resolve("/App/browser")
        there = {path: self.w.received(browser, self.w.resolve(path)) for path in ("/App", "/App/terminal", self.FAR)}
        self.assertTrue(there["/App"] > there["/App/terminal"] > there[self.FAR] == 0)
        for n, threshold in (("high", there["/App"]), ("low", there["/App/terminal"]), ("lowest", -1)):
            self.add(leaf("ok", n, happens("a") + judged("signal received", "/App/browser", threshold)))
        for path, expected in ((self.FAR, None), ("/App/terminal", "low"), ("/App", "high")):
            with self.subTest(path):
                self.go_to(path)
                before = len(self.log())
                self.happen("a")
                self.assertEqual(self.log()[before:], [expected] if expected else [])  # nothing is not zero

    def test_every_judgment_has_to_hold_and_both_directions(self):
        self.world_clock.now = 2_000_000.0
        for n, condition in enumerate((
                judged("clock", threshold=2_000_000) + judged("remaining quota", threshold=99, direction="not above"),
                judged("clock", threshold=1_999_999, direction="not above"),
                judged("clock", threshold=2_000_000) + judged("remaining quota", threshold=100) + happens("a"))):
            self.add(leaf("ok", n, condition))
        self.happen("a")
        self.assertEqual(self.log(), [2])

    def test_what_is_on_the_blackboard(self):
        self.add(leaf("ok", 1, judged("signal received", "/App/browser", 1) + happens("never")))
        self.add(leaf("ok", 2, judged("signal received", "/App/nothing", 0)))
        self.go_to("/App")
        browser, here = self.w.resolve("/App/browser"), {}
        for path in ("/App", "/App/terminal"):
            self.go_to(path)
            here[path] = self.w.received(browser, self.w.resolve(path))
            self.happen("a", "/App/chat")
            self.assertEqual(self.blackboard(), [
                ("external event probe/a", "/App/chat", MOST), ("clock", None, 1_000_000.0), ("time of day", None, situation.time_of_day(1_000_000.0)), ("remaining quota", None, 100),
                ("strongest signal received", *self.strongest()), ("signal received", "/App/browser", here[path])])
        self.assertGreater(here["/App"], here["/App/terminal"])
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 1.0}, finished=True)
        self.world_clock.now += 5
        self.happen("b")
        self.assertEqual(self.blackboard()[:4], [("external event probe/b", None, MOST), ("clock", None, 1_000_005.0),
                                                 ("time of day", None, situation.time_of_day(1_000_005.0)), ("remaining quota", None, 50)])
        self.settled()
        self.go_to("/App")  # by which its signal arrives, and is also received
        arrived = next(one.result["situation"] for one in reversed(self.ticks()) if ("signal that arrived", "/App/browser") in self.names_of(one))
        self.assertEqual([one["value"] for one in arrived["items"] if one["object"] == "/App/browser"], [here["/App"]] * 2)
        self.assertEqual({one["what"] for one in arrived["items"] if one["object"] == "/App/browser"}, {"signal that arrived", "signal received"})

    @staticmethod
    def names_of(tick):
        return [(one["what"], one["object"]) for one in tick.result["situation"]["items"]]

    def strongest(self):
        found = ((self.w.path(obj), strength) for obj, strength in self.w.signals(self.w.location(self.agent)))
        return next(one for one in found if not one[0].startswith("/Agent"))

    def test_only_a_tick_writes_the_blackboard(self):
        before = self.blackboard()
        for path, program, arguments in (("/Agent/blackboard", "write", {"items": []}), ("/Agent", "measure", {"came": [], "signals": []})):
            with self.assertRaisesRegex(Failed, "of the Agent calls this"):
                self.do(path, program, **arguments)
        self.assertEqual(self.blackboard(), before)

    def test_a_value_is_compared_with_the_number_that_was_given(self):
        for what in (None, "remaining quota", "clock"):
            self.assertEqual([thresholds.holds(thresholds.initial(what, direction, 0.0, 5), what, direction, value)
                              for direction in thresholds.DIRECTIONS for value in (4, 5, 6)], [False, True, True, True, True, False])


class EventTests(AgentCase):
    def test_each_event_causes_a_tick(self):
        before = self.last()
        self.happen("a")
        [external] = self.ticks(before)
        self.settled()
        always = self.add(leaf("ok", 1, judged("remaining quota")))
        before = self.last()
        self.world_clock.now += initial.CLOCK_INTERVAL
        self.w.event_occurred(CLOCK_EVENT)
        [clock] = self.ticks(before)
        self.assertEqual(self.w.earliest_awaited_time(), self.world_clock.now + initial.CLOCK_INTERVAL)
        self.do("/Agent/behavior_tree", "remove", node=always)
        before = self.last()
        self.do("/App/probe", "make", name="new")
        [signal] = self.ticks(before)
        self.assertEqual([[one["what"] for one in situation.came(tick.result["situation"])] for tick in (external, clock, signal)],
                         [["external event probe/a"], [], ["signal that arrived"]])
        self.assertEqual(self.log(), [1])

    def test_a_situation_of_an_earlier_version_is_read_as_if_only_what_was_said_to_have_caused_it_had_come(self):
        signal = lambda value, object: situation.item(situation.ARRIVED, value, object)
        items = [signal(9, "/a"), situation.item("clock", 5), signal(7, "/b"), situation.item("strongest signal received", 9, "/a")]
        before = {"items": items, "cause": 2}
        self.assertEqual((situation.came(before), situation.came({"items": items})), ([items[2]], [items[0], items[2]]))
        self.assertEqual(situation.read(before), {"items": [items[1], situation.item("time of day", situation.time_of_day(5)), *items[2:]]})
        self.assertEqual((situation.cause(before), situation.cause({"items": items})), (items[2], {"what": situation.ARRIVED, "object": None, "value": 9, "each": [items[0], items[2]]}))

    def test_nothing_of_the_agent_itself_causes_one(self):
        before = self.last()
        self.add(leaf("ok", 1, happens("a")))
        self.do("/Agent/memory", "create", text="a")
        self.assertEqual(self.ticks(before), [])
        self.go_to("/Agent/memory")
        self.do("/Agent/memory", "create", text="b")
        caused = {item["object"] for one in self.ticks(before) for item in one.result["situation"]["items"] if item["what"] == "signal that arrived"}
        self.assertTrue(caused and all(path.startswith("/App") for path in caused), caused)

    def test_without_an_event_nothing_is_executed(self):
        self.happen("a")
        self.settled()
        still, last = self.disk(), self.last()
        self.world_clock.now += initial.CLOCK_INTERVAL / 2
        self.w.begin()
        self.w.signals(None), self.w.earliest_awaited_time(), self.model.remaining()
        self.assertEqual((self.disk(), self.last(), self.go.wakes), (still, last, []))
        self.w.event_occurred(CLOCK_EVENT)  # the clock is looked at, and shows no time that is waited for
        self.assertEqual((self.disk(), self.last()), (still, last))

    def clock_waits(self):
        return [wait for wait in self.content("/Agent")["waits"] if wait["event"] == CLOCK_EVENT]

    def waits_each(self, time):
        """The one wait of the Agent for the clock: for this time, and for one after another from then on."""
        return [{"event": CLOCK_EVENT, "program": "tick", "together": True, "time": time, "every": initial.CLOCK_INTERVAL}]

    def clock(self, later=0, fails=False):
        """The clock is looked at so much later. Gives how often the Agent looked for something to do, and the ticks that are recorded, as their cause and whether they failed."""
        self.world_clock.now += later
        before = self.last()
        looks = mock.patch.object(initial, "_has_something_to_do", side_effect=ValueError("it fails") if fails else initial._has_something_to_do)
        with looks as looked, self.assertLogs("harness_agent.world", "WARNING") if fails else contextlib.nullcontext():
            self.w.event_occurred(CLOCK_EVENT)
            self.settled()
        return looked.call_count, [(one.cause, one.failure is not None) for one in self.ticks(before)]

    def test_after_a_tick_that_failed_the_agent_still_waits_for_the_clock(self):
        clock, each = Event(CLOCK_EVENT), initial.CLOCK_INTERVAL
        self.settled()
        waits = self.clock_waits()
        self.assertEqual(waits, self.waits_each(waits[0]["time"]))
        self.assertEqual(self.clock(each, fails=True), (2, [(clock, True)]))  # reading alone, and then as any execution
        self.assertEqual(self.ticks()[-1].changed, [])
        still = self.disk()
        self.assertEqual(self.clock(), (0, []))  # the time that was reached does not come again
        self.assertEqual(self.clock(each), (1, []))  # no message, no change: only time has passed
        self.assertEqual(self.clock(5 * each), (1, []))  # once, however long nobody looked at the clock
        self.assertEqual((self.clock_waits(), self.w.earliest_awaited_time(), self.disk()), (waits, self.world_clock.now + each, still))

    def test_however_often_it_fails_it_is_executed_at_each_interval(self):
        clock, each = Event(CLOCK_EVENT), initial.CLOCK_INTERVAL
        for _ in range(4):
            self.assertEqual(self.clock(each, fails=True)[1], [(clock, True)])
        self.open()
        self.w.begin()
        self.assertEqual(self.clock(), (0, []))
        self.assertEqual([self.clock(each) for _ in range(3)], [(1, [])] * 3)

    def of_version(self, version, *waits):
        """The world is one of an earlier version, in which the Agent waits so for the clock."""
        self.settled()
        with self.w._changing():
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: version})
            self.w._set_waits(self.agent, [*(wait for wait in self.content("/Agent")["waits"] if wait["event"] != CLOCK_EVENT), *waits])
        self.open()
        self.w.begin()
        self.assertEqual(self.clock_waits(), list(waits))

    def test_the_agent_of_an_earlier_version_waits_for_the_clock_again(self):
        each = initial.CLOCK_INTERVAL
        once = lambda: {"event": CLOCK_EVENT, "program": "tick", "together": True, "time": self.world_clock.now + 100}
        hourly = lambda: once() | {"every": 3600.0}
        for name, version, waits, event in (("still waits", 4, [once()], lambda: self.happen("a")), ("waits no more", 4, [], lambda: self.happen("a")),
                                            ("the clock comes first", 4, [once()], lambda: self.clock(100)), ("waits at another interval", 5, [hourly()], lambda: self.happen("a")),
                                            ("the time of that comes first", 5, [hourly()], lambda: self.clock(100))):
            with self.subTest(name):
                self.of_version(version, *waits)
                event()
                self.settled()
                self.assertEqual(self.clock_waits(), self.waits_each(self.world_clock.now + each))
                self.assertEqual(self.content("/Agent")[initial.BROUGHT], initial.VERSION)
                self.assertEqual(self.clock(each), (1, []))
        with self.subTest("the clock comes first, and that fails"):
            self.of_version(4, once())
            self.clock(100, fails=True)
            self.assertEqual(self.clock_waits(), [])
            self.happen("a")
            self.settled()
            self.assertEqual(self.clock_waits(), self.waits_each(self.world_clock.now + each))


class StepTests(AgentCase):
    FAR = "/a/b/c/d/e/f/g/h/i/j/k"

    def test_all_that_arrives_by_a_step_is_for_one_of_its_ticks(self):
        before, steps, counts = self.last(), self.FAR.strip("/").split("/"), []
        for step in steps:
            self.do("/Agent", "move", step=step)
            self.settled()
            ticks, here = self.ticks(before), self.w.location(self.agent)
            before = self.last()
            there = {self.w.path(obj): strength for obj, strength in self.w.signals(here) if not self.w.path(obj).startswith("/Agent")}
            arrived = [(one["object"], one["value"]) for tick in ticks for one in situation.came(tick.result["situation"])]
            self.assertEqual((dict(arrived), len(arrived)), (there, len(there)))
            for tick in ticks:  # the others are there as they are received
                received = [(one["object"], one["value"]) for one in tick.result["situation"]["items"] if one["what"] == "signal received"]
                came = [(one["object"], one["value"]) for one in situation.came(tick.result["situation"])]
                self.assertEqual((dict(came + received), len(came + received)), (there, len(there)))
            self.assertEqual([one.result.get("rest") for one in ticks], [*(one.number for one in ticks[1:]), None])
            counts.append(len(ticks))
        self.assertEqual(counts[0], 1)  # nothing handles any of it
        self.assertGreater(max(counts), 1)


class NewWorldTests(AgentCase):
    COMPONENTS = COMPONENTS

    def test_what_a_new_world_begins_with_is_one_tick(self):
        [tick] = self.ticks()
        arrived = [one for one in tick.result["situation"]["items"] if one["what"] == "signal that arrived"]
        self.assertEqual((sorted(one["object"] for one in arrived), len(self.stand_in.asked)), ([f"/App/tasks/{name}" for name in sorted(self.names("/App/tasks"))], 1))


class ExampleTests(AgentCase):
    def test_the_signal_of_the_browser_has_the_agent_move_towards_it(self):
        self.add({"kind": "leaf", "condition": judged("signal that arrived", "/App/browser", 1),
                  "action": {"kind": "call", "path": "/Agent", "program": "move", "arguments": {"step": "browser"}}})
        browser = self.w.resolve("/App/browser")
        self.do("/Agent", "move", step="App")
        self.settled()
        self.assertEqual(self.w.location(self.agent), browser)
        self.assertEqual(self.w.distance(self.w.location(self.agent), browser), 0)

    def test_a_message_is_answered_without_the_model(self):
        self.add({"kind": "leaf", "condition": judged("external event chat/message"), "action": {
            "kind": "call", "path": "/App/chat", "program": "send", "arguments": {"participant": ADA, "content": {"text": "hello"}}}})
        self.add({"kind": "leaf", "condition": judged("signal that arrived"), "action": {"kind": "nothing"}})
        self.message()
        self.assertEqual([words(self.content(f"/App/chat/test:ada/{n}")["content"]) for n in (1, 2)], ["hi", "hello"])
        self.assertEqual(self.content("/App/chat/test:ada/2")["sender"], {"object": "/Agent"})
        self.assertEqual((self.stand_in.asked, len(self.sent)), ([], 1))


class AddTests(AgentCase):
    def test_where_a_node_is_added(self):
        first = self.add(leaf("ok", 1))
        self.assertEqual(self.add(leaf("ok", 2), position=0), FIRST + "/4")
        inner = self.add({"kind": "Parallel", "children": [leaf("ok", 3), {"kind": "Sequence", "children": [leaf("ok", 4)]}]})
        self.add(leaf("ok", 5), under=inner, position=1)
        self.assertEqual((first, self.content(FIRST)["children"], self.content(inner)["children"]),
                         (FIRST + "/3", ["4", "2", "3", "5", "1"], ["1", "3", "2"]))
        read = self.do("/Agent/behavior_tree", "read")
        self.assertEqual([one["node"].removeprefix(FIRST) for one in read], ["", "/4", "/2", "/3", "/5", "/5/1", "/5/3", "/5/2", "/5/2/1", "/1"])
        self.assertEqual(read[1], {"node": FIRST + "/4"} | leaf("ok", 2))
        self.assertEqual(len(self.do("/Agent/behavior_tree", "read", node=inner)), 5)

    def test_what_is_no_node_is_refused(self):
        action = leaf("ok", 1)["action"]
        wake = {"kind": "wake", "before": []}
        wrong = [
            {"kind": "leaf", "condition": [], "action": action}, {"kind": "leaf", "condition": CAUSED}, {"kind": "Loop", "children": [leaf("ok", 1)]},
            {"kind": "Selector", "children": []}, {"kind": "Selector"}, leaf("ok", 1) | {"weight": 1}, leaf("ok", 1) | {"children": []},
            leaf("ok", 1) | {"action": {"kind": "start"}}, leaf("ok", 1) | {"action": action | {"wake": True}},
            leaf("ok", 1) | {"action": {"kind": "call", "path": "/Agent", "program": "wake"}},
            leaf("ok", 1) | {"action": {"kind": "wake", "before": [{"path": "/App/../Agent", "program": "wake"}]}},
            leaf("ok", 1, [CAUSED[0] | {"strength": 1}]), leaf("ok", 1, [CAUSED[0] | {"threshold": "low"}]), leaf("ok", 1, [CAUSED[0] | {"direction": "is"}]),
            leaf("ok", 1, judged("weather")), leaf("ok", 1, judged("signal received")), leaf("ok", 1, judged("clock", "/App")),
            leaf("ok", 1, judged("signal received", 7)),
            leaf("ok", 1) | {"under": "/App"}, leaf("ok", 1) | {"under": FIRST + "/1"}, leaf("ok", 1) | {"position": 9},
            leaf("ok", 1) | {"position": 2}, leaf("ok", 1, happens("a")) | {"action": wake, "position": 2},  # after the node that handles what no other does
            leaf("ok", 1, judged("signal that arrived", "/App") + [CAUSED[0] | {"item": {"what": "clock", "cause": 1}}]),
            leaf("ok", 1, [CAUSED[0] | {"item": {"what": "signal that arrived", "object": "/App", "in": "/App"}}]),
            leaf("ok", 1, [CAUSED[0] | {"item": {"what": "signal received", "in": "/App"}}])]
        still = self.disk()
        for given in wrong:
            with self.subTest(str(given)), self.assertRaises(Failed):
                self.do("/Agent/behavior_tree", "add", **given)
        self.assertEqual(self.disk(), still)

    def test_a_threshold_that_is_not_given_is_easy_to_hold(self):
        path = self.add(leaf("ok", 1, [{"item": {"what": "remaining quota"}, "direction": direction} for direction in thresholds.DIRECTIONS]))
        self.assertTrue(nodes.holds(self.content(path)["condition"], {"items": [situation.item("remaining quota", 50)], "cause": 0}))


class SourceTests(unittest.TestCase):
    FOLDER = REPO / "packages" / "agent" / "harness_agent" / "agent"

    def test_no_timer_no_time_of_the_system_and_no_request_to_a_model(self):
        for file in self.FOLDER.glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    for name in [getattr(node, "module", None) or ""] + [alias.name for alias in node.names]:
                        self.assertNotIn(name.partition(".")[0], {"time", "sched", "asyncio", "subprocess", "urllib", "http", "requests",
                                                                  "httpx", "anthropic", "openai", "socket", "harness"}, file.name)
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, {"Timer", "sleep", "monotonic", "complete", "now", "utcnow", "today"}, file.name)

    def test_the_numbers_of_thresholds_are_in_one_file(self):
        used = {"initial", "holds", "triggered", "after_wake", "passed", "inherited", "NOT_BELOW", "NOT_ABOVE", "DIRECTIONS"}
        for file in self.FOLDER.glob("*.py"):
            if file.name == "thresholds.py":
                continue
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) == "thresholds":
                    self.assertIn(node.attr, used, file.name)
                if isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, "harness_agent.agent.thresholds", file.name)
                if isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if getattr(key, "value", None) == "threshold":
                            self.assertNotIsInstance(value, ast.Constant, file.name)


if __name__ == "__main__":
    unittest.main()
