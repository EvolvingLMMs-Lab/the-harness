"""Several things that come to the Agent at the same time (harness_agent.agent): for which ticks they are, what the model is given of them, and what grows from the
wake; and the node that writes the record there was at the beginning. A stand-in takes the place of the model."""

from __future__ import annotations

import itertools
import re
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import AgentExecutions, Reply, behavior_tree, context, initial, nodes, situation, thresholds
from harness_agent.agent.tick import FAILURE, SUCCESS, read_tree, walk
from harness_agent.app import ANYONE, COMPONENTS, Component, exchanged, having, native, only
from harness_agent.app.browser import BROWSER
from harness_agent.app.chat import CHAT, KEPT
from harness_agent.app.tasks import TASKS
from harness_agent.app.terminal import TERMINAL
from harness_agent.world import EXTERNAL_EVENT, SIGNAL, signals
from test_world_agent_context import programs_in, records_in
from test_world_agent_growth import LAST, NOTHING, GrowthCase, grown_earlier
from test_world_agent_tick import ADA, CAUSED, DEEP, FIRST, PROBE, happens, judged, leaf, of_most
from test_world_agent_wake import BOB, call, calls_in, cause_in, one_after_another

ARRIVED = situation.ARRIVED
TREE = "/Agent/behavior_tree"
TEXT = "You are Cy."


def make(me, value):
    """The App creates several objects for one event, and says that it was about one of them."""
    for name in value["content"]["names"]:
        me.create(name, having(read=(native("maker.read"), ANYONE)) | {"name": name})
    if task := value["content"].get("task"):
        me.call("/App/tasks", "create", task)
    if said := value["content"].get("says"):
        me.call("/App/chat", "send", said)
    return {"kind": value["kind"], "object": me.path(f"{me.path()}/{value['content']['about']}")}


MAKER = Component("maker", lambda app: having(receive=(native("maker.receive"), only(app))), "receive",
                  {"maker.receive": make, "maker.read": lambda me, _arguments: {"name": me.content()["name"]}})
CHATTING, BROWSING, WORKING, PROBING = (f"/App/{name}" for name in ("chat", "browser", "terminal", "probe"))


def NEAR(whole, distance):
    """In place of `signals.received`: what is one step away is received as it is, and nothing from farther away. The App is two steps away from where the Agent is."""
    return whole if distance < 2 else 0.0


def caused(given):
    """The objects that the context says the wake was caused by."""
    return re.findall(r"What caused this wake: [^\n]*?, about (\S+), with", cause_in(given))


class SignalCase(GrowthCase):
    COMPONENTS = (CHAT, BROWSER, TERMINAL, PROBE, MAKER)
    AT = FAR = "/a"

    def setUp(self):
        self.acts = {}  # what the model does, by the object that came
        super().setUp()
        self.answers()

    def each_with_another_strength(self):
        """Another world, in which of the objects there are at the beginning the one that is created first is the strongest and each after it a little weaker, and all of
        them are from 80 to 90 hundredths of the greatest there can be."""
        self.doCleanups()
        order = itertools.count()
        with mock.patch.object(signals, "strengths", lambda creations, _seed, _others: [of_most(90 - min(next(order) / 10, 10)) for _ in creations]):
            self.setUp()

    def answers(self):
        def answer(given, _stopped):
            return Reply([] if calls_in(given) else [self.acts[path] for path in caused(given) if path in self.acts])

        self.stand_in.answer = answer

    def of(self, group):
        """The leaves that write, by the object."""
        return {self.content(path)["condition"][0]["item"]["object"]: path for path in self.parts(f"{group}/1")}

    def came(self, tick):
        return [one["object"] or one["what"] for one in situation.came(tick.result["situation"])]

    def arrive(self, *paths):
        """The signals of some objects of the App arrive together. Gives the ticks."""
        for step in ("..", "App"):
            before = self.last()
            with mock.patch.object(signals, "received", NEAR):
                with self.w._changing():
                    for path in paths:
                        self.w._move(self.w.resolve(path), step)
                self.w.begin()
                self.settled()
            if step == "..":
                ticks = self.ticks(before)
        return ticks

    def woken(self, do, *given):
        """What the model was given first in each wake by this, and what it gives."""
        before = len(self.stand_in.asked)
        result = do(*given)
        return [one for one in self.stand_in.asked[before:] if not calls_in(one)], result

    def thresholds_now(self):
        return {node.path: node.condition[0]["threshold"] for node in read_tree(self.w, self.w.resolve(TREE)).each() if node.condition}

    def changed_by(self, do, *given):
        """The nodes whose threshold is easier now, and those whose is harder."""
        before = self.thresholds_now()
        do(*given)
        now = self.thresholds_now()
        return {path for path in before if now[path] < before[path]}, {path for path in before if now[path] > before[path]}


class PassingTests(SignalCase):
    AT, FAR = "/", "/a"

    def test_the_node_of_the_browser_is_triggered_each_time_though_its_signal_is_not_the_strongest(self):
        """The two examples of a signal that waits for the Agent on its way, and of a threshold that gets lower by it."""
        self.each_with_another_strength()
        near, far = (self.w.received(self.w.resolve(BROWSING), self.w.resolve(path)) for path in ("/App", "/"))
        self.assertLess(near, max(strength for _, strength in self.w.signals(self.w.resolve("/App"))))
        node = self.add_exactly({"kind": "leaf", "condition": judged(ARRIVED, BROWSING, near), "action": NOTHING})
        seen = [self.threshold(node)]
        self.assertGreater(seen[0], far)

        def passes(step):
            before = self.last()
            self.do("/Agent", "move", step=step)
            self.settled()
            return sum(self.triggered(tick).count(node) for tick in self.ticks(before))

        for _ in range(3):
            self.assertEqual(passes("App"), 1)
            seen.append(self.threshold(node))
            if len(seen) == 2:
                self.assertEqual(passes(".."), 0)
            else:
                passes("..")
        self.assertEqual(sorted(seen, reverse=True), seen)
        self.assertLess(self.threshold(node), far)
        self.assertEqual(passes("a"), 1 if self.w.received(self.w.resolve(BROWSING), self.w.resolve("/a")) >= seen[-1] else 0)
        self.assertEqual(passes(".."), 1)  # with a strength for which it did not hold at first

    def test_what_the_agent_sent_does_not_take_what_a_participant_sends(self):
        self.stand_in.answer = one_after_another(call(CHATTING, "send", participant=ADA, content={"text": "good morning"}))
        self.sends_by_itself()
        self.assertNotIn({"what": ARRIVED, "in": f"{CHATTING}/test:ada"}, [self.items(path)[0] for path in self.children()])
        for number in (2, 3):
            [given], tick = self.woken(self.comes_from_ada)
            self.assertEqual((caused(given), self.came(tick)), ([f"{CHATTING}/test:ada/{number}"],) * 2)

    def sends_by_itself(self):
        """The model sends a message, and then does nothing for what that brings."""
        sends, answer = self.stand_in.answer, lambda _given, _stopped: Reply()
        self.stand_in.answer = lambda given, stopped: (sends if "probe/time" in cause_in(given) else answer)(given, stopped)
        self.world_clock.now += 3600
        self.happened("time")
        self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))

    def comes_from_ada(self):
        tick = self.message()
        self.settled()
        return tick

    def test_a_message_is_one_tick_and_one_wake(self):
        before = self.last()
        given, tick = self.woken(self.comes_from_ada)
        self.assertEqual((len(self.ticks(before)), len(given), self.came(tick)), (1, 1, [f"{CHATTING}/test:ada/1"]))
        self.assertLessEqual({f"{CHATTING}/test:ada", f"{CHATTING}/test:ada/1"}, {one["object"] for one in tick.result["situation"]["items"] if one["what"] == situation.RECEIVED})

    def test_the_signal_of_what_the_agent_sends_comes(self):
        self.add(leaf("ok", 1, happens("a")) | {"action": {"kind": "call"} | call(CHATTING, "send", participant=ADA, content={"text": "from the Agent"})})
        before = self.last()
        self.happened("a")
        self.assertEqual([self.came(tick) for tick in self.ticks(before)][1:], [[f"{CHATTING}/test:ada", f"{CHATTING}/test:ada/1"]])

    def test_of_what_one_event_created_only_the_signal_of_what_it_names_is_left_out(self):
        before = self.last()
        event = exchanged("maker", "made", content={"names": ["x", "y", "z"], "about": "y"})
        [given], _ = self.woken(lambda: (self.w.event_occurred(EXTERNAL_EVENT, event), self.settled()))
        self.assertEqual([self.came(tick) for tick in self.ticks(before)], [["/App/maker/y", "/App/maker/x", "/App/maker/z"]])
        self.assertEqual(sorted(caused(given)), ["/App/maker/x", "/App/maker/y", "/App/maker/z"])


class LinkTests(SignalCase):
    """What an object names by a path in its own content comes with that object."""

    COMPONENTS = (CHAT, BROWSER, TERMINAL, PROBE, MAKER, TASKS)
    AT, FAR = "/App", DEEP
    HERS = f"{CHATTING}/test:ada"

    def says(self, about, text="look"):
        return self.enters(exchanged("chat", "message", participant=ADA, content={"text": text, "about": about}))

    def enters(self, event):
        """Gives what the model was given first in each wake by an external event, and what came in each tick."""
        before = self.last()
        given, _ = self.woken(lambda: (self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, event).entered), self.settled()))
        return given, [self.came(tick) for tick in self.ticks(before)]

    def test_a_message_with_a_link_is_one_tick_and_one_wake(self):
        given, came = self.says(PROBING)
        self.assertEqual((len(given), came), (1, [[f"{self.HERS}/1"]]))
        self.assertEqual(caused(given[0]), [f"{self.HERS}/1"])
        [tick] = self.ticks()[-1:]  # its signal is there all the same
        self.assertIn(f"{self.HERS}/1/about", [one["value"]["object"]["path"] for one in tick.arguments["events"] if one["event"] == SIGNAL])

    def test_with_each_message_with_a_link_that_the_agent_sends_one_node_grows_and_none_for_the_link(self):
        """The model does nothing for it, and the next message is another one."""
        self.add(leaf("ok", 1, happens("a")) | {"action": {"kind": "call"} | call(CHATTING, "send", participant=ADA, content={"text": "look", "about": PROBING})})
        counts = []
        for _ in range(10):
            with mock.patch.object(signals, "received", lambda whole, distance: of_most(max(0, 100 - 10 * distance))):
                self.happen("a")
                self.settled()
            counts.append(len(self.do(TREE, "read")))
        self.assertEqual(len(self.names(self.HERS)), 10)
        self.assertEqual(counts, list(range(counts[0], counts[0] + 10)))

    def test_a_task_is_one_and_its_link_is_not_another(self):
        before = set(self.names("/App/tasks"))
        _, came = self.enters(exchanged("maker", "made", content={"names": ["x"], "about": "x", "task": {"text": "look at it", "target": PROBING}}))
        [task] = set(self.names("/App/tasks")) - before
        self.assertEqual(self.names(f"/App/tasks/{task}"), ["target"])
        every = [one for each in came for one in each]
        self.assertEqual((every.count(f"/App/tasks/{task}"), f"/App/tasks/{task}/target" in every), (1, False))

    def test_messages_that_were_brought_together_come_each(self):
        messages = [{"sender": ADA, "content": {"text": str(number)} | ({"about": PROBING} if number == 2 else {}), "time": float(number), "state": "received"}
                    for number in range(1, 4)]
        _, came = self.enters(exchanged("chat", KEPT, content={"conversations": [{"participant": ADA, "messages": messages}]}))
        every = [one for each in came for one in each]
        self.assertEqual([every.count(f"{self.HERS}/{number}") for number in (1, 2, 3)], [1, 1, 1])
        self.assertNotIn(f"{self.HERS}/2/about", every)

    def test_where_the_agent_is_at_what_contains_it_a_link_comes_by_itself(self):
        self.says(PROBING)
        before = set(self.names("/App/tasks"))
        self.enters(exchanged("tasks", "create", participant=ADA, content={"text": "look at it", "target": PROBING}))
        [task] = [f"/App/tasks/{name}" for name in set(self.names("/App/tasks")) - before]
        for around, link in ((f"{self.HERS}/1", "about"), (task, "target")):
            with self.subTest(around):
                node = self.add({"kind": "leaf", "condition": judged(ARRIVED, f"{around}/{link}"), "action": NOTHING})
                before = self.last()
                self.go_to(around)
                ticks = self.ticks(before)
                came = [tick for tick in ticks if f"{around}/{link}" in self.came(tick)]
                self.assertEqual([node in self.triggered(tick) for tick in came], [True])
                self.assertGreater(len(ticks), 2)  # it was received on the way there too
                self.do("/Agent", "move", step=link)  # one step from there to what it leads to
                self.assertEqual(self.w.path(self.w.location(self.agent)), PROBING)
                self.go_to("/App")

    def test_what_is_received_only_by_a_link_comes(self):
        """A step to the link in the message leads to where the Agent is, so what is around the message is near then."""
        self.says(PROBING)
        self.go_to(self.FAR)
        chat = self.w.resolve(CHATTING)
        self.assertEqual(self.w.received(chat, self.w.resolve(self.FAR)), 0)
        _, came = self.says(self.FAR)
        self.assertGreater(self.w.received(chat, self.w.resolve(self.FAR)), 0)
        every = [one for each in came for one in each]
        self.assertEqual([every.count(path) for path in (f"{self.HERS}/2", self.HERS, CHATTING, f"{self.HERS}/2/about")], [1, 1, 1, 0])

    def test_what_a_link_leads_to_comes_besides_what_contains_the_link(self):
        said = {"participant": ADA, "content": {"text": "look", "about": "/App/maker/x"}}
        _, came = self.enters(exchanged("maker", "made", content={"names": ["x", "y"], "about": "y", "says": said}))
        every = [one for each in came for one in each]
        self.assertEqual([every.count(path) for path in ("/App/maker/x", f"{self.HERS}/1", f"{self.HERS}/1/about")], [1, 1, 0])


class ShareTests(SignalCase):
    """Which of what comes together is for one tick."""

    def test_what_is_new_beside_a_stronger_signal_that_a_node_handles(self):
        strongest, new = sorted((CHATTING, WORKING), key=lambda path: -self.w.strength(self.w.resolve(path)))
        self.arrive(strongest)
        [given], ticks = self.woken(self.arrive, strongest, new)
        self.assertEqual((sorted(map(self.came, ticks)), caused(given)), (sorted([[strongest], [new]]), [new]))
        self.assertEqual(self.woken(self.arrive, strongest, new)[0], [])

    def test_three_that_are_new_wake_the_model_once(self):
        given, ticks = self.woken(self.arrive, CHATTING, BROWSING, WORKING)
        self.assertEqual((len(given), len(ticks), sorted(caused(given[0]))), (1, 1, sorted([CHATTING, BROWSING, WORKING])))

    def test_a_node_for_two_together_does_not_take_a_third(self):
        both = self.add({"kind": "leaf", "condition": [*judged(ARRIVED, CHATTING), *judged(ARRIVED, BROWSING)], "action": NOTHING})
        [given], ticks = self.woken(self.arrive, CHATTING, BROWSING, WORKING)
        self.assertEqual([self.triggered(tick) for tick in ticks], [[both], [LAST]])
        self.assertEqual((caused(given), len(self.came(ticks[0])), self.came(ticks[1])), ([WORKING], 3, [WORKING]))

    def test_nothing_that_came_is_lost_when_the_agent_moves_for_a_signal_that_comes_first(self):
        move = {"kind": "call", "path": "/Agent", "program": "move", "arguments": {"step": ".."}}
        self.add({"kind": "leaf", "condition": judged(ARRIVED, PROBING), "action": move})
        self.add({"kind": "leaf", "condition": judged(ARRIVED, CHATTING), "action": NOTHING})
        before = self.last()
        value = {"component": "probe", "kind": "late", "object": None, "participant": ADA, "more": "all of it"}
        events = [*({"event": SIGNAL, "value": {"object": {"path": path}, "strength": of_most(50)}} for path in (PROBING, CHATTING)), {"event": EXTERNAL_EVENT, "value": value}]
        given, _ = self.woken(lambda: (self.do("/Agent", "tick", events=events), self.settled()))
        [late] = [one for one in given if "probe/late" in cause_in(one)]
        self.assertIn('"more": "all of it"', cause_in(late))
        first = self.ticks(before)[0]
        ticks = {tick.number: tick for tick in self.ticks(before)}
        second = ticks[first.result["rest"]]
        third = ticks[second.result["rest"]]
        self.assertEqual([self.came(tick) for tick in (first, second, third)], [[PROBING], [CHATTING], ["external event probe/late"]])
        self.assertNotIn("rest", third.result)

    def test_while_a_program_goes_on_what_it_is_for_is_handled(self):
        self.add(leaf("long", 1, judged(ARRIVED, CHATTING)))
        self.arrive(CHATTING)
        [given], ticks = self.woken(self.arrive, CHATTING, WORKING)
        self.assertEqual((sorted(map(self.came, ticks)), caused(given), self.log()), (sorted([[CHATTING], [WORKING]]), [WORKING], [1]))
        self.assertIn("running", [tick.result["result"] for tick in ticks])

    def test_while_a_program_for_two_together_goes_on_a_third_is_not_taken(self):
        self.add(leaf("long", 1, [*judged(ARRIVED, CHATTING), *judged(ARRIVED, BROWSING)]))
        self.arrive(CHATTING, BROWSING)
        [given], ticks = self.woken(self.arrive, CHATTING, BROWSING, WORKING)
        self.assertEqual((caused(given), self.log(), [tick.result["result"] for tick in ticks]), ([WORKING], [1], ["running", "success"]))

    def test_many_that_one_node_handles_wake_the_model_once(self):
        names = [str(number) for number in range(20)]
        self.happen_to_make(names)
        node = self.add({"kind": "leaf", "condition": [{"item": {"what": ARRIVED, "in": "/App/maker"}, "direction": "not below", "threshold": 0}],
                         "action": self.content(LAST)["action"]})
        self.go_to("/App")
        self.ended.clear()
        given, _ = self.woken(self.go_to, "/App/maker")
        [mine] = [one for one in given if any(path.startswith("/App/maker/") for path in caused(one))][-1:]
        self.assertEqual(set(caused(mine)), {f"/App/maker/{name}" for name in names})
        self.assertEqual(sum(wake.node == node for wake in self.ended), 3)  # one for each step there, by the top level

    def happen_to_make(self, names):
        with self.w._changing():
            for name in names:
                self.w._create(self.w.resolve("/App/maker"), name, {"name": name, "programs": {"read": {"native": "maker.read"}}, "permissions": {"read": {"*": True}}})
        self.settled()

    def test_a_node_that_got_easier_by_a_part_of_what_came_does_not_wake_the_model_for_the_rest_too(self):
        self.each_with_another_strength()
        release = threading.Event()
        self.addCleanup(release.set)
        weak, strong = sorted((CHATTING, WORKING), key=lambda path: self.w.strength(self.w.resolve(path)))
        low, high = (self.w.strength(self.w.resolve(path)) for path in (weak, strong))
        self.assertLess(low, high)
        threshold = (low + high) / 2
        self.assertLess(thresholds.triggered(threshold, ARRIVED, "not below"), low)
        node = self.add_exactly({"kind": "leaf", "condition": judged(ARRIVED, threshold=threshold), "action": self.content(LAST)["action"]})
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        with mock.patch.object(self, "settled", lambda: None):
            given, _ = self.woken(self.arrive, weak, strong)
        self.assertEqual(sorted((wake.node, *self.came_of(wake)) for wake in self.go.wakes), sorted([(node, strong), (LAST, weak)]))
        self.assertEqual(len(given), 2)
        release.set()
        self.settled()

    @staticmethod
    def came_of(wake):
        return [one["object"] for one in situation.came(wake.tick.situation)]

    def test_a_tick_that_is_cut_short_leaves_the_rest_to_another(self):
        self.arrive(CHATTING)
        left = []
        self.open(go_on=left.append)
        self.w.begin()
        with mock.patch.object(signals, "received", NEAR):
            with self.w._changing():
                for path in (CHATTING, WORKING):
                    self.w._move(self.w.resolve(path), "..")
            self.w.begin()
            [tick] = left
            first, second = tick.value
            tick.call("/Agent", "measure", {"came": [first], "signals": [], "rest": [second]})
            self.open()
            self.answers()
            self.w.begin()
            self.settled()
        cut, *others = self.ticks(tick.number - 1)
        self.assertEqual((cut.result["ended"], cut.result["rest"], [self.came(one) for one in others]), ("interrupted", others[0].number, [[second["object"]]]))
        self.assertEqual(self.w.unfinished(), [])


class GroupTests(SignalCase):
    """What grows from a wake for several things."""

    THREE = (CHATTING, BROWSING, WORKING)

    def three(self):
        """The model does something for each of three that are new. Gives the node that grew."""
        self.acts = {path: call(PROBING, "ok", n=path) for path in self.THREE}
        self.arrive(*self.THREE)
        [group] = self.ended[-1].grown
        return group

    def test_each_is_there_and_has_a_node_afterwards(self):
        [given], _ = self.woken(self.three)
        for path in self.THREE:
            self.assertIn(path, caused(given))
            self.assertIn(path, programs_in(given))
        self.assertIn(f"What the program `read` of {BROWSING} gives", cause_in(given))
        [group] = self.ended[-1].grown
        self.assertEqual(set(self.of(group)), set(self.THREE))
        self.assertEqual((self.content(group)["kind"], self.content(f"{group}/1")["kind"], self.content(f"{group}/1")["succeeds"]), ("Sequence", "Parallel", "one"))
        [judgment] = self.content(f"{group}/2")["condition"]
        self.assertEqual({one["object"] for one in judgment["item"]["any"]}, set(self.THREE))
        for path in self.THREE:
            [tick] = self.arrive(path)
            self.assertEqual(self.triggered(tick), [group])

    def test_what_comes_together_again_wakes_the_model_once_with_all_of_it(self):
        group = self.three()
        given, [tick] = self.woken(self.arrive, *self.THREE)
        self.assertEqual((len(given), sorted(caused(given[0]))), (1, sorted(self.THREE)))
        self.assertEqual({one["node"] for one in tick.result["triggered"]}, {*self.of(group).values(), f"{group}/2"})
        self.assertEqual(sum(one["text"].startswith("What the program `read` of /App gives") for one in given[0]), str(given[0]).count("which contains"))
        [given], [tick] = self.woken(self.arrive, BROWSING)
        self.assertEqual((caused(given), [one["node"] for one in tick.result["triggered"]]), ([BROWSING], [self.of(group)[BROWSING], f"{group}/2"]))
        self.assertNotIn(f"about {WORKING}", cause_in(given))

    def test_what_the_nodes_write_is_in_the_order_of_what_it_is(self):
        kept = []

        def answer(given, _stopped):
            kept.append((given, *self.content("/Agent")["contexts"].values()))
            return Reply([call(PROBING, "ok", n=len(calls_in(given)))] if len(calls_in(given)) < 2 else [])

        self.stand_in.answer = answer
        self.arrive(*self.THREE)
        [group] = self.ended[-1].grown
        kept.clear()
        [tick] = self.arrive(*self.THREE)
        self.assertEqual(self.triggered(tick), [group])
        first, second, third = (given for given, *_ in kept)
        for given, *contexts in kept:  # what the model is given is the context of the wake
            self.assertIn(given, contexts)
        self.assertEqual([one["kind"] for one in first], ["facts", *["programs"] * 4, "records", *["came"] * 3])
        written = [one.result for one in self.w.executions(tick.number) if one.path == "/Agent" and one.program.startswith("write") and one.result]
        self.assertEqual(sorted("\n".join(one["text"] for one in first).splitlines()), sorted("\n".join(self.whole(tick)).splitlines()))
        self.assertEqual(len(written), 6)
        self.assertEqual((second[:-1], third[:-1]), (first, second))
        self.assertEqual([one["arguments"] for one in calls_in(third)], [{"n": 0}, {"n": 1}])
        self.message()
        self.settled()
        for _ in range(2):
            kept.clear()
            self.happened("a", f"{CHATTING}/test:ada/1")
        self.assertTrue(self.is_group(self.ended[-1].node.rpartition("/")[0]))
        self.assertEqual([one["kind"] for one in kept[0][0]], ["facts", "programs", "programs", "container", "records", "came"])

    def whole(self, tick):
        """The texts that a tick wrote, as they were kept by its number before the wake began."""
        return self.taken[tick.number]

    def setUp(self):
        self.taken, take = {}, context.take

        def taking(content, tick, wake):
            self.taken[tick] = [one["text"] for one in content["contexts"].get(str(tick), [])]
            return take(content, tick, wake)

        patched = mock.patch.object(context, "take", taking)
        patched.start()
        self.addCleanup(patched.stop)
        super().setUp()

    def test_it_does_not_hold_for_anything_else(self):
        group, new = self.three(), PROBING
        self.assertFalse(nodes.holds(self.content(f"{group}/2")["condition"], {"items": [situation.item(ARRIVED, 100, new)]}))
        [tick] = self.arrive(new)
        self.assertEqual(self.triggered(tick), [LAST])

    def test_whether_the_model_was_due_is_only_for_the_one_that_wakes_it(self):
        group = self.three()
        self.acts = {path: call(CHATTING, "read", participant=ADA) for path in self.THREE}
        easier, harder = self.changed_by(self.arrive, *self.THREE)
        self.assertEqual((easier, harder), (set(self.of(group).values()), {f"{group}/2"}))

    def test_what_a_writing_node_does_not_hold_for_is_not_there(self):
        group = self.three()
        harder = self.of(group)[BROWSING]
        with self.w._changing():
            own = self.content(harder)
            self.w._change(self.w.resolve(harder), own | {"condition": [own["condition"][0] | {"threshold": of_most(110)}]})
        given, ticks = self.woken(self.arrive, *self.THREE)
        [mine] = [tick for tick in ticks if self.triggered(tick) == [group]]
        [woken] = [one for one in given if BROWSING not in caused(one)]
        self.assertEqual(sorted(caused(woken)), sorted([CHATTING, WORKING]))
        self.assertNotIn(harder, [one["node"] for one in mine.result["triggered"]])
        [last] = [tick for tick in ticks if tick is not mine]  # it is not lost
        self.assertEqual((self.came(last), self.triggered(last)), ([BROWSING], [LAST]))

    def test_one_that_never_leads_to_anything_is_split_off(self):
        group = self.three()
        self.acts.pop(BROWSING)
        for _ in range(2):
            for path in (WORKING, BROWSING):
                self.arrive(path)
        self.assertEqual(self.content(group)["kind"], "Selector")
        parts = [set(self.of(part)) for part in self.parts(group)]
        self.assertEqual(sorted(map(sorted, parts)), sorted(map(sorted, ([BROWSING], [CHATTING, WORKING]) if {CHATTING, WORKING} in parts else ([WORKING], [BROWSING, CHATTING]))))
        for part in self.parts(group):
            [judgment] = self.content(f"{part}/2")["condition"]
            self.assertEqual({one["object"] for one in judgment["item"]["any"]}, set(self.of(part)))
        for path in self.THREE:
            [part] = [part for part in self.parts(group) if path in self.of(part)]
            [tick] = self.arrive(path)
            self.assertEqual(self.triggered(tick), [part])

    def test_what_always_comes_together_is_not_split(self):
        group = self.three()
        for number in range(6):
            self.acts = {CHATTING: call(PROBING, "ok", n=1)} if number % 2 else {}
            self.arrive(*self.THREE)
        self.assertEqual((self.content(group)["kind"], len(self.children())), ("Sequence", 2))

    def test_nothing_is_determined_anew_for_what_only_wrote(self):
        group, before = self.three(), self.last()
        for path in self.THREE * 2:
            self.arrive(path)
        self.arrive(*self.THREE)
        self.assertEqual([one.path for one in self.w.executions(before) if one.program in ("determine", "split")], [])
        self.assertEqual(self.content(group)["kind"], "Sequence")

    def test_when_the_model_gives_nothing_each_has_a_leaf_that_does_nothing(self):
        self.arrive(*self.THREE)
        grown = self.ended[-1].grown
        self.assertEqual([self.content(path)["action"] for path in grown], [NOTHING] * 3)
        self.assertEqual({str(self.items(path)) for path in grown}, {str([{"what": ARRIVED, "object": path}]) for path in self.THREE})
        self.assertEqual(self.woken(self.arrive, *self.THREE)[0], [])

    def test_several_that_come_at_once_have_a_node_each_for_the_one_object(self):
        self.stand_in.answer = one_after_another(call(PROBING, "ok", n=1))
        event = exchanged("maker", "made", content={"names": list("abcdef"), "about": "a"})
        with mock.patch.object(signals, "received", lambda whole, _distance: whole):
            self.w.event_occurred(EXTERNAL_EVENT, event)
            self.settled()
        [group] = self.ended[-1].grown
        new = [{"what": ARRIVED if name != "a" else "external event maker/made", "object": path, "id": self.w.resolve(path).id} for name in "abcdef" for path in [f"/App/maker/{name}"]]
        by_object = lambda items: sorted(items, key=lambda one: one["object"])
        self.assertEqual(by_object(self.content(path)["condition"][0]["item"] for path in self.parts(f"{group}/1")), new)
        self.assertEqual(by_object(self.content(f"{group}/2")["condition"][0]["item"]["any"]), new)

    def test_of_a_node_for_several_things_only_what_is_too_wide_is_taken_out(self):
        """In a world of an earlier version."""
        itself = situation.itself
        with mock.patch.object(situation, "itself", lambda one: {"what": one["what"], "in": "/App"} if one["object"] == CHATTING else itself(one)):
            group = self.three()
        items = lambda: [self.content(path)["condition"][0]["item"] for path in self.parts(f"{group}/1")]
        self.assertIn({"what": ARRIVED, "in": "/App"}, items())
        with self.w._changing():
            self.w._change(self.agent, self.content("/Agent") | {initial.BROUGHT: 7})
        self.open()
        self.w.begin()
        self.answers()
        self.assertEqual([self.triggered(tick) for tick in self.arrive(CHATTING)], [[LAST]])
        self.assertEqual({one["object"] for one in items()}, {BROWSING, WORKING})
        self.assertEqual(self.content(f"{group}/2")["condition"][0]["item"]["any"], items())
        self.assertEqual([self.triggered(tick) for tick in self.arrive(BROWSING, WORKING)], [[group]])

    def test_of_a_tick_there_is_one_record_in_what_is_written(self):
        self.three()
        given, _ = self.woken(self.arrive, *self.THREE)
        given, _ = self.woken(self.arrive, *self.THREE)
        found = [one for one in records_in(given[0]) if "tick" in one]
        self.assertEqual((len(found), len({one["tick"] for one in found})), (2, 2))
        self.assertEqual({one["object"] for one in found[0]["cause"]["each"]}, set(self.THREE))

    def test_the_records_are_found_once_for_all_that_came(self):
        for number in range(25):
            self.do("/Agent/memory", "create", text=f"note {number}")
        for number in range(45):
            self.acts = {None: None}
            self.stand_in.answer = one_after_another(call(PROBING, "ok", n=number))
            self.happened(str(number), PROBING if number % 2 else None)
        with self.w._changing():
            for number in range(20):
                self.w._create(self.w.resolve("/App/maker"), f"new{number}", {"name": "new", "programs": {"read": {"native": "maker.read"}}, "permissions": {"read": {"*": True}}})
        self.settled()
        given, _ = self.woken(self.go_to, "/App/maker")
        many = next(one for one in given if sum("/new" in path for path in caused(one)) == 20)
        records = records_in(many)
        self.assertGreater(len(records), 20)
        self.assertLessEqual(len([one for one in records if "text" in one]), 40)
        self.assertLessEqual(len([one for one in records if "text" not in one]), 60)
        self.assertEqual(sum(one["text"].startswith("The memory contains") for one in many), 1)

    def test_a_wake_that_goes_on_is_said_to_be_caused_by_all_of_it(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        with mock.patch.object(self, "settled", lambda: None):
            self.arrive(CHATTING, WORKING)
            self.happen("a")
        text = next(one["text"] for one in self.stand_in.asked[-1] if one["text"].startswith("Other wakes"))
        self.assertIn(f"{ARRIVED}, about {CHATTING}; {ARRIVED}, about {WORKING}", text)
        release.set()
        self.settled()


class RegroupedTests(SignalCase):
    """What wakes the model again is in one node at most, and that is the one that did so before if it is for nothing else."""

    BOTH = (CHATTING, WORKING)

    def groups(self):
        """The things that each node which wakes the model is for."""
        return {path: set(self.of(path)) for path in self.children() if self.is_group(path)}

    def setUp(self):
        super().setUp()
        self.acts = {path: call(PROBING, "ok", n=path) for path in (*self.BOTH, BROWSING)}

    def begun(self, *paths):
        """A node that woke the model for these and is not triggered any more."""
        self.arrive(*paths)
        [group] = self.ended[-1].grown
        self.stop(group)
        return group

    def stop(self, group):
        with self.w._changing():
            own = self.content(f"{group}/2")
            self.w._change(self.w.resolve(f"{group}/2"), own | {"condition": [own["condition"][0] | {"threshold": of_most(110)}]})

    def test_one_for_the_same_is_determined_anew(self):
        group = self.begun(*self.BOTH)
        writers = [self.content(f"{group}/1/{name}")["condition"] for name in "12"]
        before = self.last()
        self.arrive(*self.BOTH)
        self.assertEqual((self.ended[-1].node, self.ended[-1].grown, self.groups()), (LAST, [group], {group: set(self.BOTH)}))
        self.assertEqual([one.path for one in self.w.executions(before) if one.program == "determine"], [f"{group}/2"])  # only what does not hold
        self.assertTrue(all(new[0]["threshold"] < old[0]["threshold"] or new == old for new, old in zip([self.content(f"{group}/1/{name}")["condition"] for name in "12"], writers)))
        [tick] = self.arrive(*self.BOTH)
        self.assertEqual(self.triggered(tick), [group])

    def test_a_part_of_what_one_is_for_is_taken_out_of_it(self):
        group = self.begun(*self.BOTH, BROWSING)
        self.arrive(BROWSING)
        [other] = self.ended[-1].grown
        self.assertEqual(self.groups(), {group: set(self.BOTH), other: {BROWSING}})
        [judgment] = self.content(f"{group}/2")["condition"]
        self.assertEqual({one["object"] for one in judgment["item"]["any"]}, set(self.BOTH))
        self.assertEqual(self.triggered(self.arrive(BROWSING)[0]), [other])
        self.arrive(*self.BOTH)
        self.assertEqual((self.ended[-1].grown, self.groups()), ([group], {group: set(self.BOTH), other: {BROWSING}}))

    def test_one_that_is_for_nothing_any_more_is_taken_out(self):
        first, second = self.begun(CHATTING), self.begun(WORKING)
        self.arrive(*self.BOTH)
        [both] = self.ended[-1].grown
        self.assertEqual(self.groups(), {both: set(self.BOTH)})
        self.assertNotIn(both, (first, second))
        self.assertEqual(self.children()[-2:], [both, LAST])

    def test_a_selector_that_contains_nothing_any_more_is_taken_out_too(self):
        whole = self.begun_and_split()
        for part in self.parts(whole):
            self.stop(part)
        self.arrive(*self.BOTH)
        self.assertNotIn(whole, self.children())
        self.assertEqual(len(self.parts(self.ended[-1].grown[0])), 2)  # what is recorded of the two is as different as it was, so this one is split too

    def begun_and_split(self):
        self.arrive(*self.BOTH)
        [whole] = self.ended[-1].grown
        self.acts.pop(CHATTING)
        for path in (WORKING, CHATTING):
            self.arrive(path)
        self.assertEqual((self.content(whole)["kind"], len(self.parts(whole))), ("Selector", 2))
        return whole

    def test_what_the_model_added_stays_as_it_is(self):
        self.arrive(CHATTING)
        [group] = self.ended[-1].grown
        added = self.add(self.do(TREE, "read", node=group)[0] and self.whole(group), position=0)
        for one in (group, added):
            self.stop(one)
        before = [self.content(path) for path in (added, f"{added}/1", f"{added}/2")]
        self.arrive(CHATTING)
        self.assertEqual((self.ended[-1].node, self.ended[-1].grown), (LAST, [group]))
        self.assertEqual([self.content(path) for path in (added, f"{added}/1", f"{added}/2")], before)

    @mock.patch(f"{__name__}.NEAR", lambda whole, distance: 0.9 * whole if distance < 2 else 0.0)  # so that none is as strong as the greatest there can be
    def test_what_was_rewritten_stays_as_it_is(self):
        self.arrive(CHATTING)
        [group] = self.ended[-1].grown
        [judgment] = self.content(f"{group}/2")["condition"]
        self.do(TREE, "change", node=f"{group}/2", condition=[judgment | {"threshold": signals.MOST}])
        before = self.content(f"{group}/2"), self.content(TREE).get("rewrites")
        self.arrive(CHATTING)
        self.assertEqual(self.ended[-1].node, LAST)
        self.assertNotIn(group, self.ended[-1].grown)
        self.assertEqual((self.groups()[group], self.content(f"{group}/2")), ({CHATTING}, before[0]))
        self.assertEqual(self.content(TREE).get("rewrites"), before[1])  # that a node grows is not to rewrite the tree

    def whole(self, path):
        """A node as one gives it to be added, with those in it."""
        own = nodes.fields(self.content(path))
        return own | ({"children": [self.whole(f"{path}/{name}") for name in own["children"]]} if "children" in own else {})

    def test_two_that_rest_for_a_time_are_each_determined_anew(self):
        """What came at the same time does not have one node looked at for another."""
        self.arrive(*self.BOTH)
        self.acts = {}
        self.stop(self.ended[-1].grown[0])
        self.world_clock.now += 60
        self.arrive(*self.BOTH)
        resting = self.ended[-1].grown
        self.assertEqual([self.action(path) for path in resting], ["nothing"] * 2)
        self.world_clock.now += 200
        self.arrive(*self.BOTH)
        self.assertEqual((self.ended[-1].node, sorted(self.ended[-1].grown)), (LAST, sorted(resting)))
        self.assertEqual(self.woken(self.arrive, *self.BOTH)[0], [])
        # When there is something to do for one of them again, that wakes the model from then on, and the other does not.
        self.acts = {WORKING: call(PROBING, "ok", n=1)}
        self.world_clock.now += 10_000
        for _ in range(2):
            self.world_clock.now += 60
            self.arrive(WORKING)
            self.assertTrue(self.ended[-1].due)
        by = {str(things): path for path, things in self.groups().items()}
        self.assertEqual((set(by), self.ended[-1].node), ({str({WORKING}), str({CHATTING})}, by[str({WORKING})] + "/2"))

    def test_a_part_that_rests_since_there_was_something_to_do_rests_for_a_time(self):
        self.arrive(*self.BOTH)
        [whole], joint = self.ended[-1].grown, self.ended[-1].tick.situation
        self.acts.pop(CHATTING)
        for path in (CHATTING, CHATTING, WORKING):
            self.world_clock.now += 60
            self.arrive(path)
        waking, rests = self.parts(whole)
        self.assertEqual((set(self.of(waking)), self.action(rests)), ({WORKING}, "nothing"))
        condition = self.content(rests)["condition"]
        self.assertEqual([(one["item"]["what"], one["direction"]) for one in condition], [(ARRIVED, "not below"), ("clock", "not below"), ("clock", "not above")])
        self.assertFalse(nodes.holds(condition, joint))
        self.assertEqual(self.triggered(self.arrive(CHATTING)[0]), [rests])
        self.world_clock.now += 1000
        self.assertEqual(self.triggered(self.arrive(CHATTING)[0]), [LAST])


class WalkTests(GrowthCase):
    """The Agent goes the same way again and again, past all there is in the App. The model does something
    in the first wake for all of it, and then only reads."""

    COMPONENTS = COMPONENTS
    WAY = ("App", "chat", "test:ada", "..", "..", "terminal", "..", "chat", "test:ada", "..", "..", "terminal", "..", "browser", "..", "..")

    def test_in_the_end_it_is_hardly_woken(self):
        did = []

        def answer(given, _stopped):
            if calls_in(given):
                return Reply()
            many = len(caused(given)) > 5  # all that is received in the App comes at once
            did.append(many)
            return Reply([call("/Agent/memory", "create", text="a") if many and did.count(True) == 1 else call(CHATTING, "read", participant=ADA)])

        self.stand_in.answer = answer
        self.message()
        self.settled()
        rounds = [len(self.ended)]
        for _ in range(3):
            begun = len(self.ended)
            for step in self.WAY:
                self.world_clock.now += 60
                self.do("/Agent", "move", step=step)
                self.settled()
            rounds.append(len(self.ended) - begun)
        self.assertIn(True, did)
        self.assertGreater(len(did), 10)
        self.assertLessEqual(rounds[3], 10)
        self.assertLess(rounds[3], rounds[2])


class TextTests(SignalCase):
    """There is a record at the beginning."""

    WRITER = f"{TREE}/2"

    def setUp(self):
        with mock.patch("test_world_agent_tick.INITIAL_AGENT", initial.initial_agent(initial.beginning(TEXT))):
            super().setUp()

    def test_a_node_of_its_own_writes_it(self):
        self.acts = {CHATTING: call(PROBING, "ok", n=1)}
        easier, _ = self.changed_by(self.arrive, CHATTING)
        self.assertIn(self.WRITER, easier)
        for _ in range(2):
            [given], [tick] = self.woken(self.arrive, CHATTING)
            self.assertEqual((str(given).count(TEXT), given[1]["text"].startswith("The record /Agent/memory/1 says")), (1, True))
            [written] = [one for one in self.w.executions(tick.number) if one.program == "write_record"]
            self.assertEqual(tick.result["triggered"][0]["node"], self.WRITER)
            self.assertEqual(written.cause.number, tick.number)
        [group] = [path for path in self.children() if self.is_group(path)]
        for path in (LAST, f"{group}/2"):
            self.assertNotIn("'write_record'", str(self.content(path)["action"]))
        rows = self.do(TREE, "read")
        self.assertEqual([(one["node"], one["kind"]) for one in rows[:3]], [(TREE, "Parallel"), (self.WRITER, "leaf"), (FIRST, "Selector")])

    def test_the_last_node_gives_the_model_what_it_did_before_there_were_others_that_write(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        with mock.patch.object(self, "settled", lambda: None):
            self.message()
            [given], tick = self.woken(self.message, "hi", BOB)
        self.assertEqual(self.triggered(tick), [LAST])
        self.assertEqual([one["kind"] for one in given], ["facts", "record", "programs", "container", "records", "wakes", "came"])
        release.set()
        self.settled()

    def test_what_is_of_no_kind_comes_before_what_came(self):
        writes = {"kind": "leaf", "condition": [CAUSED[0]], "action": {"kind": "call"} | call("/Agent", "write", text="of the model")}
        self.add(writes, under=TREE, position=0)
        [given], _ = self.woken(self.message)
        self.assertEqual([one.get("kind") for one in given], ["facts", "record", "programs", "container", "records", None, "came"])

    def test_when_it_does_not_hold_the_model_is_woken_without_it(self):
        own = self.content(self.WRITER)
        with self.w._changing():
            self.w._change(self.w.resolve(self.WRITER), own | {"condition": [own["condition"][0] | {"threshold": of_most(110)}]})
        [given], _ = self.woken(self.arrive, CHATTING)
        self.assertNotIn(TEXT, str(given))

    def test_what_is_new_still_wakes_the_model_and_has_a_node_then(self):
        [_], _ = self.woken(self.arrive, CHATTING)
        self.assertEqual(self.items(self.ended[-1].grown[0]), [{"what": ARRIVED, "object": CHATTING}])
        self.assertEqual(self.woken(self.arrive, CHATTING)[0], [])
        added = self.add(leaf("ok", 1, happens("a")))
        self.assertEqual((added.rpartition("/")[0], self.content(TREE)["children"]), (FIRST, ["2", "1"]))
        beside = self.add(leaf("ok", 2, happens("a")), under=TREE)
        self.assertEqual((beside, self.content(TREE)["children"]), (f"{TREE}/3", ["2", "1", "3"]))
        self.happened("a")
        self.assertEqual(self.log(), [1, 2])
        self.assertEqual(self.ended[-1].node, LAST)

    def test_it_is_not_determined_anew(self):
        self.acts, before = {CHATTING: call(PROBING, "ok", n=1)}, self.last()
        for path in (CHATTING, WORKING) * 3:
            self.arrive(path)
        self.assertEqual([one for one in self.w.executions(before) if one.path == self.WRITER and one.program == "determine"], [])


class EarlierTests(SignalCase):
    """The world was begun by an earlier version: one thing caused each tick, and the first node wrote the record there was at the beginning."""

    PROGRAMS = ("write_came",)

    def setUp(self):
        planted = behavior_tree.initial

        def earlier(*given):
            first = planted(*given)
            first["children"] = first["children"][-1:]  # there was no other
            first["children"][0]["action"]["before"].insert(1, call("/Agent", "write_record", record="/Agent/memory/1"))
            return first

        with mock.patch("test_world_agent_tick.INITIAL_AGENT", initial.initial_agent(initial.beginning(TEXT))), mock.patch.object(behavior_tree, "initial", earlier), \
                mock.patch.object(behavior_tree, "writer_of", None), mock.patch.object(behavior_tree, "group", grown_earlier), \
                mock.patch.dict(initial._PROGRAMS), \
                mock.patch.dict(initial.INITIAL_AGENT.natives, {"Agent.behavior_tree.plant": self.plant_earlier}), \
                mock.patch.object(AgentExecutions, "_bring", lambda _self, _execution: None):
            for program in self.PROGRAMS:
                del initial._PROGRAMS[program]
            super().setUp()
            with self.w._changing():
                own = self.w.content(self.agent)
                self.w._change(self.agent, own | {"permissions": own["permissions"] | {"tick": {"*": False}}})
            self.grow()
            self.as_of_an_earlier_version()

    @staticmethod
    def plant_earlier(me, _arguments):
        whole = [behavior_tree.initial(me.drawn)]
        me.create("1", nodes.content(whole[0] | {"children": []}, me.id(), me.id(me.path() + "/.."), me.time()))
        behavior_tree._put_in(me, FIRST, whole[0]["children"][0], 0)

    def grow(self):
        self.acts = {CHATTING: call(PROBING, "ok", n=1)}
        self.arrive(CHATTING)
        self.acting = self.grew()
        self.arrive(WORKING)
        self.resting = self.grew()
        self.assertEqual([self.content(path)["condition"][0]["item"].get("cause") for path in (self.acting, self.resting)], [True, None])
        with self.w._changing():
            for path in (self.resting,):
                own = self.content(path)
                self.w._change(self.w.resolve(path), own | {"condition": [own["condition"][0] | {"item": own["condition"][0]["item"] | {"cause": True}}]})

    def opened(self):
        self.open()
        self.answers()
        self.w.begin()

    def test_the_nodes_go_on_to_handle_what_they_did_and_the_record_has_a_node(self):
        children = self.children()
        self.opened()
        given, _ = self.woken(self.arrive, CHATTING)
        self.assertEqual((len(given), str(given[0]).count(TEXT)), (1, 1))
        self.assertEqual(self.woken(self.arrive, WORKING)[0], [])
        self.assertEqual(self.children(), children)
        self.assertEqual([self.items(path) for path in (self.acting, self.resting)], [[{"what": ARRIVED, "object": path}] for path in (CHATTING, WORKING)])
        self.assertEqual(self.content(TREE)["children"], ["2", "1"])
        self.assertNotIn("'write_record'", str([self.content(path)["action"] for path in (LAST, self.acting)]))
        [_], ticks = self.woken(self.arrive, CHATTING, WORKING, BROWSING)[0][1:], self.ticks()[-3:]
        self.assertEqual(sorted(map(self.came, ticks)), sorted([[CHATTING], [WORKING], [BROWSING]]))
        # What is recorded of before there was the node that writes the record has other results than that, and is nothing by which it is determined.
        self.assertEqual([one for one in self.w.executions() if one.path == f"{TREE}/2" and one.program == "determine"], [])
        before = self.disk_of_the_tree()
        self.opened()
        last = self.last()
        self.arrive(WORKING)
        self.assertEqual([one.path for one in self.w.executions(last) if one.program in ("determine", "plant")], [])
        self.assertEqual(self.disk_of_the_tree(), before)

    def disk_of_the_tree(self):
        return [(one["node"], one["kind"], one.get("children"), one.get("action")) for one in self.do(TREE, "read")]

    def test_of_an_earlier_record_only_what_was_said_to_have_caused_the_tick_came(self):
        """The model acted, and it was for the conversation; that the signal of the browser came too says nothing of that."""
        record = self.content("/Agent/memory")["records"]
        with self.w._changing():
            obj = self.w.resolve("/Agent/memory")
            one = next(one for one in self.records() if one.get("node") == LAST and (one["result"] or {}).get("due") and one["result"]["changed_by"])
            items = [situation.item(ARRIVED, 60, CHATTING), situation.item(ARRIVED, 70, BROWSING), situation.item("clock", 1_000_000.0)]
            self.w._create(obj, str(record + 1), one | {"tick": -1, "situation": {"items": items, "cause": 0}})
            self.w._change(obj, self.w.content(obj) | {"records": record + 1})
        self.opened()
        self.acts = {}
        with self.w._changing():  # so that nothing handles the conversation any more
            own = self.content(self.acting)
            self.w._change(self.w.resolve(self.acting), own | {"condition": [own["condition"][0] | {"threshold": of_most(110)}]})
        self.arrive(CHATTING, BROWSING)
        by = {self.items(path)[0]["object"]: self.action(path) for path in self.ended[-1].grown}
        self.assertEqual(by, {CHATTING: "wake", BROWSING: "nothing"})
        found = self.do("/Agent/memory", "read", record=f"/Agent/memory/{record + 1}")
        self.assertEqual(found["situation"], {"items": items, "cause": 0})


class ParallelTests(unittest.TestCase):
    def test_one_that_needs_only_one_to_succeed(self):
        from harness_agent.agent.tick import RUNNING, Node

        for results, expected in (((FAILURE, SUCCESS), SUCCESS), ((FAILURE, FAILURE), FAILURE), ((RUNNING, FAILURE), RUNNING), ((RUNNING, SUCCESS), SUCCESS)):
            children = tuple(Node(str(place), "leaf", [CAUSED[0]], NOTHING, ()) for place in range(len(results)))
            walked = []
            node = Node("whole", "Parallel", [], None, children, "one")
            result = walk(node, {"items": [situation.item(ARRIVED, 1, "/a")]}, lambda one, _inside: (walked.append(one.path), results[int(one.path)])[1])
            self.assertEqual((result, len(walked)), (expected, len(results)))

    def test_what_names_several_is_no_judgment_of_whatever_came(self):
        item = nodes.any_of([{"what": ARRIVED, "object": "/a"}, {"what": "external event chat/message", "object": "/b"}])
        judgment = {"item": item, "direction": "not below", "threshold": thresholds.initial(ARRIVED, "not below", 0.5)}
        for _ in range(200):
            judgment = judgment | {"threshold": thresholds.after_wake(thresholds.triggered(judgment["threshold"], *nodes.kind_of(judgment)), *nodes.kind_of(judgment), False)}
        for what, object in ((ARRIVED, "/a"), ("external event chat/message", "/b")):
            self.assertFalse(nodes.holds([judgment], {"items": [situation.item(what, signals.MOST, object)]}))


if __name__ == "__main__":
    unittest.main()
