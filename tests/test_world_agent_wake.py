"""How a node of the Agent wakes the model (harness_agent.agent), what the model is given, what it can do, and how a wake ends; and the
memory it can write to and find in. A stand-in takes the place of the model."""

from __future__ import annotations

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

from harness.sdk import Preempted
from harness_agent.agent import Reply, context, initial, memory, situation
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.app import exchanged
from harness_agent.world import CLOCK_EVENT, Call, Event, Refused, WorldError, signals
from harness_agent.world.programs import shortened
from said import words
from test_world_agent_tick import ADA, DEEP, FIRST, AgentCase, happens, judged, leaf
from test_world_objects import everything, execute

BOB = {"platform": "test", "account": "bob"}


def call(path, program, /, **arguments):
    return {"path": path, "program": program, "arguments": arguments}


def calls_in(given):
    return [entry for entry in given if entry["from"] == "call"]


def cause_in(given):
    """What the nodes wrote of what caused the wake; if none did, the last that was written before the model was woken."""
    texts = [entry["text"] for entry in given if entry["from"] == "node" and "text" in entry]
    return "\n".join(text for text in texts if text.startswith("What caused this wake: ")) or texts[-1]


def part(given, begins):
    """The text of the one entry of a node that begins so; "" if there is none."""
    return next((entry["text"] for entry in given if entry["from"] == "node" and "text" in entry and entry["text"].startswith(begins)), "")


def one_after_another(*calls):
    """The model asks for these, each when it has what came of the one before, and then for no more."""
    def answer(given, _stopped):
        done = len(calls_in(given))
        return Reply(calls[done:done + 1])

    return answer


class WakeCase(AgentCase):
    """The Agent is where nothing of the App is received: a message is one event and not also the signals of what it creates."""

    AT = FAR = DEEP

    def contexts(self):
        return self.content("/Agent")["contexts"]

    def woken(self, *calls, text="hi"):
        """A message has come, and the model has asked for these calls. Gives the wake."""
        self.stand_in.answer = one_after_another(*calls)
        self.message(text)
        self.settled()
        self.stand_in.answer = lambda given, stopped: Reply()
        return self.ended[-1]

    def texts(self, path="/App/chat/test:ada"):
        return [words(self.content(f"{path}/{name}")["content"]) for name in self.names(path)]


class ContextTests(WakeCase):
    def test_a_message_has_the_model_executed_once_with_what_the_node_wrote(self):
        tick = self.message()
        self.settled()
        self.assertEqual(len(self.stand_in.asked), 1)
        [given] = self.stand_in.asked
        written = [one for one in self.w.executions(tick.number) if one.program.startswith("write") and one.object == self.agent]
        self.assertEqual([(one.cause.number, one.program) for one in written], [(tick.number, program) for program in ("write_facts", *STEPS, "write_cause")])
        self.assertEqual([(entry["from"], shortened(entry["text"])) for entry in given], [("node", one.result) for one in written if one.result])
        self.assertEqual([entry["kind"] for entry in given], ["facts", "programs", "container", "records", "came"])
        for fact in ("Agent", "/Agent", self.FAR, "path", "program", "arguments", "Participants receive only what programs send them that are called with `call`",
                     "reaches no participant", "As this is written the clock of the world shows 1000000 seconds since the epoch, 1970-01-1"):
            self.assertIn(fact, given[0]["text"])
        self.assertIn("external event chat/message, about /App/chat/test:ada/1", cause_in(given))
        self.assertEqual(self.contexts(), {})
        self.assertEqual(list(dict.fromkeys(one[0] for one in self.blackboard())), ["external event chat/message", "clock", "time of day", "remaining quota", "strongest signal received", "signal received"])

    def test_the_model_reads_and_sends_a_message(self):
        wake = self.woken(call("/App/chat", "read", participant=ADA), call("/App/chat", "send", participant=ADA, content={"text": "hello"}))
        first, second, third = self.stand_in.asked
        *before, read = second
        self.assertEqual(before, first)
        self.assertEqual({name: value for name, value in read.items() if name != "result"}, {"from": "call"} | call("/App/chat", "read", participant=ADA))
        self.assertEqual([words(one["content"]) for one in read["result"]["messages"]], ["hi"])
        self.assertEqual((third[:-1], third[-1]["result"]), (second, "/App/chat/test:ada/2"))
        self.assertEqual((self.texts(), self.content("/App/chat/test:ada/2")["sender"]), (["hi", "hello"], {"object": "/Agent"}))
        chain = [next(one for one in self.w.executions(object=self.w.resolve("/App/chat"), program="send"))]
        while isinstance(chain[-1].cause, Call):
            chain.append(next(self.w.executions(chain[-1].cause.number - 1)))
        self.assertEqual([(one.path, one.program) for one in chain], [("/App/chat", "send"), ("/Agent", "wake"), ("/Agent", "tick")])
        self.assertEqual((chain[-1].cause, chain[-1].arguments["events"][0]["value"]["kind"]), (Event("external event"), "message"))
        self.assertEqual((wake.ended, self.contexts()), ("done", {}))
        self.assertIsNotNone(chain[1].ended)

    def test_every_wake_begins_with_an_empty_context(self):
        self.woken(call("/App/probe", "ok", n="the first"), text="one")
        self.stand_in.asked.clear()
        self.message("two", BOB)
        self.settled()
        [given] = self.stand_in.asked
        self.assertEqual({entry["from"] for entry in given}, {"node"})
        others = [entry for entry in given if not entry["text"].startswith("The memory contains ")]  # which has what was recorded of the first
        self.assertNotIn("the first", str(others))
        self.assertNotIn("test:ada", str(others))

    def test_a_node_writes_and_then_wakes(self):
        self.add({"kind": "leaf", "condition": happens("a"), "action": {"kind": "wake", "before": [call("/Agent", "write", text="The current location is Terminal.")]}},
                 position=0)
        self.happen("a")
        self.settled()
        self.assertEqual(self.stand_in.asked, [[{"from": "node", "text": "The current location is Terminal."}]])

    def test_what_is_written_stays_until_the_tick_is_over(self):
        writes = call("/Agent", "write", text="of a node")
        write = leaf("ok", 0) | {"action": {"kind": "call"} | writes}
        self.add(leaf("ok", 0, happens("a")) | {"action": {"kind": "wake", "before": [writes, call("/App/probe", "fail", n=1)]}}, position=0)
        self.add({"kind": "Sequence", "condition": happens("b"), "children": [write, leaf("fail", 1)]})
        self.add(write | {"condition": happens("c")})
        for kind in "ab":  # another node wakes the model in the same tick
            triggered = self.happen(kind).result["triggered"]
            self.assertEqual((triggered[-2]["result"], triggered[-1]["result"]), ("failure", "success"))
            self.settled()
            self.assertEqual(self.stand_in.asked[-1][-2], {"from": "node", "text": "of a node"})  # it is of no kind: just before what came
        asked = len(self.stand_in.asked)
        self.assertEqual([one["result"] for one in self.happen("c").result["triggered"]], ["success"])
        self.assertEqual((self.contexts(), self.content("/Agent")["ticks"], len(self.stand_in.asked)), ({}, {}, asked))
        self.happen("d")
        self.settled()
        self.assertNotIn("of a node", [entry["text"] for entry in self.stand_in.asked[-1]])

    def test_a_node_that_is_not_triggered_does_not_write(self):
        writes = leaf("ok", 0) | {"condition": happens("a"), "action": {"kind": "call"} | call("/Agent", "write", text="of a node")}
        self.add({"kind": "Parallel", "children": [
            {"kind": "Selector", "children": [writes, leaf("ok", 1)]}, leaf("ok", 0) | {"action": {"kind": "wake", "before": [call("/Agent", "write_cause")]}}]})
        for kind, written in (("a", True), ("b", False)):
            self.happen(kind)
            self.settled()
            self.assertEqual(self.stand_in.asked[-1][0]["text"] == "of a node", written)
            self.assertIn(f"probe/{kind}", cause_in(self.stand_in.asked[-1]))

    def test_each_wake_of_a_tick_has_what_was_written_before_it(self):
        def wake(text):
            return leaf("ok", 0) | {"action": {"kind": "wake", "before": [call("/Agent", "write", text=text)]}}

        write = leaf("ok", 0) | {"action": {"kind": "call"} | call("/Agent", "write", text="after the first")}
        self.add({"kind": "Parallel", "condition": happens("a"), "children": [wake("one"), write, wake("two"), write]})
        self.happen("a")
        self.settled()
        self.assertEqual(sorted([entry["text"] for entry in given] for given in self.stand_in.asked), [["one"], ["one", "after the first", "two"]])

    def test_what_is_written_for_a_model_that_must_not_execute_is_dropped(self):
        self.add(leaf("ok", 0, happens("a")) | {"action": {"kind": "wake", "before": [call("/Agent", "write", text="of a node")]}}, position=0)
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        self.happen("a")
        self.assertEqual((self.stand_in.asked, self.contexts(), self.content("/Agent")["ticks"]), ([], {}, {}))
        self.model.change(fill=True)
        self.happen("b")
        self.settled()
        self.assertNotIn("of a node", [entry["text"] for entry in self.stand_in.asked[-1]])

    def test_the_facts_say_nothing_of_what_is_to_be_done(self):
        texts = [value for name, value in vars(context).items() if name.isupper() and isinstance(value, str) and " " in value]
        self.assertLessEqual({context.FACTS, context.CAUSED, context.HAPPENED, context.READ, context.CONTAINER, context.RELATED, context.TRIGGERED, context.GO_ON,
                              context.GOES_ON, context.CALLS, context.PROGRAMS_THERE}, set(texts))
        for text in texts:
            self.assertIsNone(re.search(r"\b(should|must|please|remember|don't|do not|never|always|try|have to|need to|make sure|you|your|owner|master|user)\b", text, re.I))
            self.assertIsNone(re.search("应该|请|必须|记得|不要|务必|需要|主人|用户", text))


class CallTests(WakeCase):
    def test_a_call_that_fails_is_told_and_the_wake_goes_on(self):
        self.woken(call("/App/chat", "receive", kind="message"), call("/App/probe", "fail", n=1), call("/App/nothing", "read"), call("/App/chat", "nothing"),
                   {"path": 5}, {"path": "/App/probe", "program": "ok", "arguments": [1]}, call("/App/probe", "ok", n=2))
        entries = calls_in(self.stand_in.asked[-1])
        for entry, reason in zip(entries, ("does not let '/Agent' call", "it fails", "no object", "no program", "a path is text", "", None)):
            with self.subTest(entry):
                self.assertEqual("failed" in entry, reason is not None)
                self.assertIn(reason or "", entry.get("failed", ""))
        self.assertEqual((len(entries), len(self.stand_in.asked), self.log()), (7, 8, [2]))

    def test_text_alone_ends_the_wake_and_has_no_effect(self):
        def objects():
            """All but what a tick and the end of a wake always change: the blackboard, the behavior tree and the memory."""
            return {path: self.w.content(obj) for path, obj in everything(self.w).items() if path.split("/")[1:2] != ["Agent"] or path == "/Agent"}

        self.stand_in.answer = lambda given, stopped: Reply(text="hello Ada")
        before, last = objects(), self.last()
        self.happen("a")
        self.settled()
        self.assertEqual(objects(), before)
        self.assertEqual(len(self.stand_in.asked), 1)
        self.assertEqual(self.steps(last), [
            ("/App", "receive"), ("/App/probe", "receive"), ("/Agent", "tick"), ("/Agent", "measure"), ("/Agent/blackboard", "write"),
            ("/Agent", "trigger"), ("/Agent/blackboard", "read"), ("/Agent/memory", "record"), (FIRST + "/1", "trigger"),
            ("/Agent", "write_facts"), ("/App/chat", "accounts"), ("/Agent", "write_programs"), ("/Agent/blackboard", "read"), ("/Agent", "write_container"),
            ("/Agent/blackboard", "read"), ("/Agent", "write_records"), ("/Agent/blackboard", "read"), *[("/Agent/behavior_tree", "read"), (FIRST, "read"), ("/Agent/behavior_tree", "read"), (FIRST + "/1", "read")], *[("/Agent/memory", "find")] * 4,
            ("/Agent", "write_wakes"), ("/Agent/blackboard", "read"), ("/Agent", "write_cause"), ("/Agent/blackboard", "read"), ("/Agent", "conclude"), ("/Agent/memory/1", "complete"), ("/Agent", "wake"),
            ("/Agent", "conclude"), ("/Agent/behavior_tree", "grow"), (FIRST, "read"), ("/Agent/behavior_tree", "grow"), (FIRST, "insert"),
            (FIRST + "/1", "settle"), ("/Agent/memory/1", "complete"), ("/Agent/memory", "record"), ("/Agent/memory/1", "read")])
        self.assertEqual(self.sent, [])
        self.assertFalse(any(b"hello Ada" in file.read_bytes() for file in (self.base / "world").rglob("*") if file.is_file()))

    def test_the_model_sees_what_is_around(self):
        self.woken(call("/Agent", "adjacent_objects", path="/App"), call("/Agent", "adjacent_objects", path="/", limit=1), call("/Agent", "adjacent_objects"),
                   call("/Agent", "adjacent_objects", path="/none"))
        app, top, here, none = calls_in(self.stand_in.asked[-1])
        chat = app["result"]["objects"][0]
        self.assertEqual((app["result"]["location"], app["result"]["path"], chat["name"], chat["programs"]["receive"]), (self.FAR, "/App", "chat", None))
        self.assertEqual(chat["programs"]["send"].splitlines()[0], "send(participant, content, object?)")
        self.assertEqual((top["result"]["objects"], top["result"]["next"]), ([{"name": "App", "programs": top["result"]["objects"][0]["programs"]}], 1))
        self.assertEqual([name for name, takes in top["result"]["objects"][0]["programs"].items() if takes is not None], ["connections", "install", "disconnect", "remove", "request"])
        self.assertEqual((here["result"]["path"], here["result"]["objects"]), (self.FAR, []))
        self.assertIn("no object", none["failed"])

    def test_bytes_go_in_as_base64_and_come_back_as_contents(self):
        with self.w._changing():  # an object that gives back what it is given
            self.w._change(self.w.resolve("/a"), {"permissions": {"*": {"*": True}}, "programs": {"same": "def run(me, a):\n    return [a['data'], b'\\xff']"}})
        wake = self.woken(call("/a", "same", data={"$bytes": "aGk="}), call("/a", "same", data={"$bytes": "?"}))
        same = wake.calls[0]
        self.assertEqual(same["result"], [{"content": 1, "mimeType": "text/plain", "size": 2}, {"content": 2, "mimeType": "application/octet-stream", "size": 1}])
        self.assertEqual([one["resource"] for one in same["content"]], [{"uri": "/a", "mimeType": "text/plain", "text": "hi"},
                                                                        {"uri": "/a", "mimeType": "application/octet-stream", "blob": "/w=="}])
        self.assertIn("base64", wake.calls[1]["failed"])

    def test_the_model_adds_a_node(self):
        node = leaf("ok", "grown", happens("b"))
        self.woken({"path": "/Agent/behavior_tree", "program": "add", "arguments": node},
                   {"path": "/Agent/behavior_tree", "program": "add", "arguments": node | {"weight": 1}},
                   {"path": "/Agent/behavior_tree", "program": "add", "arguments": node | {"action": {"kind": "begin"}}},
                   *(call(path, program, node="1", name="1") for path in ("/Agent/behavior_tree", FIRST, FIRST + "/1") for program in ("remove", "change")),
                   call(FIRST, "insert", content={}, position=0))
        added, *others = calls_in(self.stand_in.asked[-1])
        self.assertEqual((added["result"], self.content(FIRST)["children"]), (FIRST + "/3", ["2", "3", "4", "1"]))
        self.assertTrue(all("failed" in entry for entry in others))
        asked = len(self.stand_in.asked)
        self.happen("b")
        self.settled()
        self.assertEqual((self.log(), len(self.stand_in.asked)), (["grown"], asked))


class TopLevelTests(WakeCase):
    """The Agent is where it is in a new world."""

    AT = FAR = "/"

    def test_a_message_and_what_it_creates_are_one_tick(self):
        before = self.last()
        self.message()
        self.settled()
        [tick], [given] = self.ticks(before), self.stand_in.asked
        self.assertEqual([one[:2] for one in self.blackboard()], [
            ("external event chat/message", "/App/chat/test:ada/1"), ("clock", None), ("time of day", None), ("remaining quota", None), ("strongest signal received", "/App"),
            *(("signal received", path) for obj, _ in self.w.signals(None) if not (path := self.w.path(obj)).startswith("/Agent"))])
        self.assertNotIn("rest", tick.result)
        self.assertIn("external event chat/message, about /App/chat/test:ada/1", cause_in(given))

    def test_what_follows_when_the_model_sends_a_message(self):
        """The message the model creates is an object, whose signal arrives. That does not wake the model again; that the message was sent does if the wake is over by then."""
        def answer(given, _stopped):
            return Reply([call("/App/chat", "send", participant=ADA, content={"text": "hello"})] if len(self.stand_in.asked) == 1 else [])

        before, self.stand_in.answer = self.last(), answer
        self.message()
        self.settled()
        causes = lambda: [(came["what"], came["object"]) for one in self.ticks(before) for came in situation.came(one.result["situation"])]
        first = [("external event chat/message", "/App/chat/test:ada/1"), (situation.OWN, "/App/chat/test:ada/2")]
        self.assertEqual(causes(), first)
        self.assertEqual([(len(wake.calls), wake.ended) for wake in self.ended], [(1, "done")])
        self.assertEqual((len(self.stand_in.asked), self.go.wakes, self.w.unfinished()), (2, [], []))
        # That the message was sent comes in as an external event. It creates nothing.
        self.w.event_occurred("external event", exchanged("chat", "sent", object="/App/chat/test:ada/2"))
        self.settled()
        self.assertEqual(causes(), first + [("external event chat/sent", "/App/chat/test:ada/2")])
        self.assertEqual((len(self.ended), len(self.stand_in.asked)), (2, 3))

    def test_a_relative_path_goes_from_where_the_agent_is_then(self):
        seen = []

        def answer(given, _stopped):
            if "external event probe/a" not in cause_in(given):
                return Reply()
            seen.append(calls_in(given))
            return Reply([call("/Agent", "move", step="App"), call("chat", "send", participant=ADA, content={"text": "from here"}),
                          call(".", "read"), call("..", "read")] if len(seen) == 1 else [])

        self.stand_in.answer = answer
        self.happen("a")
        self.settled()
        moved, sent, *_ = seen[1]
        self.assertEqual((moved["result"], sent["result"]), ("/App", "/App/chat/test:ada/1"))


class TogetherTests(WakeCase):
    def held(self):
        """The model is asked for the first time and does not answer until the event is set."""
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(given, _stopped):
            if not asked.is_set():
                asked.set()
                release.wait(20)
                return Reply([call("/Agent/memory", "create", text="of the first")])
            return Reply()

        self.stand_in.answer = answer
        return asked, release

    def test_two_wakes_at_once_have_a_context_each(self):
        asked, release = self.held()
        self.message("one")
        self.assertTrue(asked.wait(20))
        [first] = self.go.wakes
        self.message("two", BOB)
        for wake in self.go.wakes:
            if wake is not first:
                self.assertTrue(self.go.wait(wake, 20))
        self.assertEqual((self.go.wakes, [wake.ended for wake in self.ended]), ([first], ["done"]))
        self.assertEqual(list(self.contexts()), [str(first.execution.number)])
        release.set()
        self.settled()
        one, two, again = self.stand_in.asked
        self.assertIn("test:ada", str(one))
        self.assertNotIn("test:bob", str(one) + str(again))
        self.assertNotIn("test:ada", cause_in(two))
        self.assertNotIn("of the first", str(two))
        self.assertNotIn("in progress", str(one))
        begun = "- begun at 1000000 seconds since the epoch, 1970-01-1"
        self.assertEqual([entry["text"].splitlines()[0] for entry in two], [
            f"This is a wake of the object Agent, whose path is /Agent, in a world of objects. Its current location is {DEEP}.",
            context.PROGRAMS_THERE.splitlines()[0], "What the program `read` of /App/chat/test:bob gives, which contains /App/chat/test:bob/1:",
            "The memory contains 2 records. 0 of them are written here, and the program `find` of /Agent/memory gives the others.",
            "Other wakes of /Agent that are still in progress as this is written:", cause_in(two).splitlines()[0]])
        [_, goes_on] = part(two, "Other wakes").splitlines()
        self.assertTrue(goes_on.startswith(begun) and goes_on.endswith(", caused by: external event chat/message, about /App/chat/test:ada/1"), goes_on)
        self.assertNotIn("in progress", str(self.blackboard()))
        self.assertEqual((again[:-1], self.content(again[-1]["result"])["text"]), (one, "of the first"))
        self.assertEqual((self.ended[-1], self.ended[-1].ended, self.contexts()), (first, "done", {}))
        self.message("three")
        self.settled()
        self.assertNotIn("in progress", str(self.stand_in.asked[-1]))

    def test_every_wake_that_goes_on_is_named_whatever_caused_it(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda given, stopped: release.wait(20) and Reply()
        self.message("one")
        self.world_clock.now += 60
        self.happen("a")
        self.world_clock.now += 60
        self.happen("b")
        third = self.stand_in.asked[-1]
        self.assertEqual([line.partition(", caused by: ")[::2] for line in part(third, "Other wakes").splitlines()[1:]], [
            (f"- begun at {context._clock(1_000_000.0)}", "external event chat/message, about /App/chat/test:ada/1"),
            (f"- begun at {context._clock(1_000_060.0)}", "external event probe/a")])
        release.set()
        self.settled()
        self.assertEqual(self.contexts(), {})

    def test_events_occur_during_a_wake(self):
        self.add(leaf("ok", "event", happens("b")))
        self.add_exactly(leaf("ok", "clock", judged("clock", threshold=self.world_clock.now + initial.CLOCK_INTERVAL / 2)))
        asked, release = self.held()
        self.message()
        self.assertTrue(asked.wait(20))
        self.assertEqual(self.happen("b").result["result"], "success")
        self.world_clock.now += initial.CLOCK_INTERVAL
        self.w.event_occurred(CLOCK_EVENT)
        self.assertEqual((self.log()[:2], len(self.go.wakes)), (["event", "clock"], 1))
        release.set()
        self.settled()

    def test_whoever_runs_the_world_stops_one_execution(self):
        def answer(given, stopped):
            asked.set()
            stopped.wait(20)
            raise Preempted("stopped")

        for stop in (lambda wake: self.model.stop(wake.model_execution), lambda wake: self.model.pause()):
            asked, self.stand_in.answer = threading.Event(), answer
            self.message()
            self.assertTrue(asked.wait(20))
            [wake] = self.go.wakes
            stop(wake)
            self.settled()
            self.assertEqual((wake.ended, self.contexts(), self.w.unfinished()), ("stopped", {}, []))
        self.assertEqual(self.message().result["triggered"][-1]["result"], "failure")  # as all of them are
        self.model.resume()

    def test_a_stopped_execution_has_no_calls_made(self):
        def answer(given, stopped):
            self.model.stop(self.go.wakes[0].model_execution)
            return Reply([call("/App/probe", "ok", n=1)])

        self.stand_in.answer = answer
        self.message()
        self.settled()
        self.assertEqual((self.ended[-1].ended, self.log()), ("stopped", []))

    def test_a_request_that_fails_ends_the_wake(self):
        def answer(given, _stopped):
            raise OSError("no network")

        self.stand_in.answer = answer
        tick = self.message()
        self.settled()
        [record] = [one for one in self.w.executions(tick.number) if one.program == "wake"]
        self.assertEqual((record.result["ended"], record.result["reason"], len(self.stand_in.asked)), ("failed", "OSError: no network", 1))
        self.assertEqual(self.content(f"{FIRST}/3/2")["action"]["kind"], "wake")  # what the model would have done is not known, so it is woken again
        self.assertEqual((self.contexts(), self.w.unfinished()), ({}, []))


class MeanwhileTests(WakeCase):
    """A model that makes its calls while it executes."""

    def answers(self, answer):
        """`answer(call)` is what the model does. Gives what the context had just before it was dropped, once the wake has ended."""
        self.stand_in.answer = lambda given, stopped: answer(self.stand_in.call) or Reply(text="done")
        contexts, drop = [], context.drop
        with mock.patch.object(context, "drop", lambda content, number: (contexts.append(content["contexts"].get(str(number))), drop(content, number))[1]):
            self.message()
            self.settled()
        self.assertEqual(self.contexts(), {})
        return calls_in(contexts[-1])

    def test_each_call_is_written_as_it_is_given_back(self):
        calls, given = [call("/App/probe", "ok", n=1), call("/App/probe", "fail", n=2), call("/App/chat", "read", participant=ADA)], []
        entries = self.answers(lambda make: given.extend(make(one) for one in calls))
        [wake] = self.ended
        self.assertEqual((given, wake.calls, wake.ended), (entries, entries, "done"))
        self.assertEqual([{name: entry[name] for name in ("path", "program", "arguments")} for entry in entries], calls)
        self.assertEqual(["failed" in entry for entry in entries], [False, True, False])
        [made] = self.w.executions(object=self.w.resolve("/App/probe"), program="ok")
        self.assertEqual((self.log(), made.cause.object, made.cause.number), ([1], self.agent, wake.execution.number))
        self.assertEqual((wake.changed, len(self.stand_in.asked)), (["/App/probe"], 1))

    def test_two_threads_call_at_once(self):
        given = []

        def answer(make):
            together = [threading.Thread(target=lambda n=n: given.append(make(call("/App/probe", "ok", n=n)))) for n in range(8)]
            for one in together:
                one.start()
            for one in together:
                one.join()

        entries = self.answers(answer)
        self.assertEqual((sorted(self.log()), len(entries)), (list(range(8)), 8))
        self.assertTrue(all(entry in entries for entry in given))

    def test_nothing_is_called_once_it_is_to_stop_or_is_over(self):
        def answer(make):
            for stop in (self.go.stop, lambda wake: None):
                stop(self.go.wakes[0])
                refused.append(make(call("/App/probe", "ok", n=1)))
            kept.append(make)

        refused, kept = [], []
        self.assertEqual(self.answers(answer), [])
        self.assertEqual((self.ended[-1].ended, self.ended[-1].calls), ("stopped", []))
        self.answers(lambda make: kept.append(make))
        before = self.last()
        refused.append(kept[-1](call("/App/probe", "ok", n=2)))
        self.assertEqual([entry["failed"] for entry in refused], ["nothing was called, the wake is to stop: stopped"] * 2 + ["nothing was called, the wake is over"])
        self.assertEqual((self.log(), self.last()), ([], before))

    def test_a_stop_while_a_call_is_made(self):
        """Between two executions of the model."""
        by_the_world = lambda wake: self.model.stop(wake.model_execution)
        for stop in (self.go.stop, by_the_world):
            self.stand_in.asked.clear()
            before, asked = len(self.log()), []
            make = self.go._call_for_model

            def making(wake, one):
                self.assertTrue(wake.model_execution.finished)
                asked.append(one)
                stop(wake)
                return make(wake, one)

            self.stand_in.answer = lambda given, stopped: Reply([call("/App/probe", "ok", n=1), call("/App/probe", "ok", n=2)])
            with mock.patch.object(self.go, "_call_for_model", making):
                self.message()
                self.settled()
            wake = self.ended[-1]
            self.assertEqual((wake.ended, len(self.stand_in.asked), len(asked), self.log()[before:], len(wake.calls)), ("stopped", 1, 1, [1], 1))
            self.assertEqual((self.contexts(), self.w.unfinished()), ({}, []))

    def test_a_stop_just_before_the_model_begins(self):
        ask = self.go._ask

        def stopping(given, **functions):
            self.go.stop(self.go.wakes[0])
            return ask(given, **functions)

        self.go._ask, seen = stopping, []
        self.stand_in.answer = lambda given, stopped: seen.append(stopped.is_set()) or Reply([call("/App/probe", "ok", n=1)])
        self.message()
        self.settled()
        self.assertEqual((seen, self.ended[-1].ended, self.log()), ([True], "stopped", []))

    def test_what_is_too_long_is_cut_before_it_is_written(self):
        with self.w._changing():
            self.w._change(self.w.resolve("/a"), {"permissions": {"*": {"*": True}}, "programs": {"same": "def run(me, a):\n    return a['value']"}})
        given = []
        entries = self.answers(lambda make: given.extend(
            make(call("/a", "same", value=value)) for value in ("x" * 119_000, 'a"\n' * 60_000, ["long " * 5] * 9_000)))
        self.assertEqual(given, entries)
        whole, escaped, many = (entry["result"] for entry in entries)
        self.assertEqual(whole, "x" * 119_000)
        self.assertTrue(escaped.endswith("... [180000 characters]") and escaped.startswith('a"\na"\n'))
        self.assertTrue(many.startswith('["long long') and many.endswith(" characters]"))
        for entry in entries:
            self.assertLessEqual(len(context.came_of(entry)), context.LONGEST)
        self.assertGreater(len(context.came_of(entries[1])), context.LONGEST * 0.9)


class BeginTests(WakeCase):
    def test_the_model_does_not_execute_when_the_quota_is_used_up(self):
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        tick = self.message().result
        self.assertEqual([(one["node"], one["result"]) for one in tick["triggered"]], [(FIRST + "/1", "failure")])
        self.assertEqual(tick["result"], "failure")
        self.assertEqual((self.stand_in.asked, self.contexts(), self.go.wakes, self.w.unfinished()), ([], {}, [], []))
        [record] = self.w.executions(object=self.agent, program="wake", latest_first=True, limit=1)
        self.assertEqual(record.result["ended"], "not begun")
        self.model.change(fill=True)
        self.assertEqual(self.message().result["triggered"][0]["result"], "success")
        self.settled()
        self.assertEqual(len(self.stand_in.asked), 1)

    def test_a_reply_that_did_not_begin_at_the_model_of_the_world_has_no_effect(self):
        self.go._ask = lambda given, on_begin, call: Reply([call("/App/probe", "ok", n=1)])
        self.assertEqual(self.message().result["triggered"][0]["result"], "failure")
        self.assertEqual((self.log(), self.contexts()), ([], {}))

    def test_only_a_node_begins_a_wake(self):
        still = self.disk()
        with self.assertRaisesRegex(Refused, "does not let '/App/probe' call 'wake'"):
            execute(self.w, self.w.resolve("/App/probe"), "ask", {"path": "/Agent", "program": "wake", "with": {"node": FIRST}})
        self.assertEqual(self.disk(), still)
        wake = self.woken(call("/Agent", "wake", node=FIRST + "/1"), call("/Agent", "tick"), call("/Agent", "write", text="mine"), call("/Agent", "measure"),
                          call("/Agent/blackboard", "write", items=[]))
        self.assertTrue(all("failed" in entry for entry in wake.calls))
        self.assertEqual((wake.changed, len(self.ended), self.contexts()), ([], 1, {}))
        # Nor a node by a call, as with a path that says only later what it leads to.
        self.add(leaf("ok", 0, happens("a")) | {"action": {"kind": "call", "path": "../" * 11 + "Agent", "program": "wake", "arguments": {"node": FIRST}}})
        before = self.last()
        self.assertEqual([one["result"] for one in self.happen("a").result["triggered"]], ["failure", "success"])
        self.settled()
        self.assertEqual(len([one for one in self.w.executions(before) if one.program == "wake"]), 1)

    def test_a_wake_that_was_going_on_when_the_world_was_closed(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(given, _stopped):
            if not calls_in(given):
                return Reply([call("/App/probe", "ok", n=1)])
            asked.set()
            release.wait(20)
            return Reply([call("/App/probe", "ok", n=2)])

        self.stand_in.answer = answer
        self.message()
        self.assertTrue(asked.wait(20))
        [wake] = self.go.wakes
        before = self.go
        self.assertEqual(list(self.contexts()), [str(wake.execution.number)])
        self.open()
        self.w.begin()
        release.set()
        self.assertTrue(before.wait(wake, 20))
        [record] = self.w.executions(wake.execution.number - 1, limit=1)
        self.assertEqual(record.result, {"tick": wake.tick.number, "node": FIRST + "/1", "ended": "interrupted"})
        self.assertEqual((self.contexts(), self.w.unfinished(), self.log(), self.stand_in.asked), ({}, [], [1], []))
        self.message()
        self.settled()
        self.assertEqual((len(self.stand_in.asked), self.ended[-1].ended), (1, "done"))


class LeftTests(WakeCase):
    def test_what_is_known_of_a_wake_when_it_ends(self):
        self.add({"kind": "Parallel", "condition": happens("a"), "children": [
            leaf("ok", 0) | {"action": {"kind": "wake", "before": [call("/Agent", "write_cause")]}}, leaf("ok", 1)]})
        self.stand_in.answer = one_after_another(call("/App/chat", "send", participant=ADA, content={"text": "a"}), call("/App/probe", "fail", n=2),
                                                 call("/App/chat", "read", participant=ADA))
        tick = self.happen("a", "/App/chat")
        self.settled()
        [wake] = self.ended
        there = [(path, strength) for obj, strength in self.w.signals(self.w.location(self.agent)) if not (path := self.w.path(obj)).startswith("/Agent")]
        self.assertEqual(wake.tick.situation, {"items": [
            {"what": "external event probe/a", "object": "/App/chat", "value": signals.MOST, "id": self.w.resolve("/App/chat").id}, {"what": "clock", "object": None, "value": 1_000_000.0},
            {"what": "time of day", "object": None, "value": situation.time_of_day(1_000_000.0)}, {"what": "remaining quota", "object": None, "value": 100}, *(
                {"what": what, "object": path, "value": strength} for what, those in (("strongest signal received", there[:1]), ("signal received", there)) for path, strength in those)]})
        self.assertEqual([(one["node"], one["result"]) for one in wake.tick.triggered], [(FIRST + "/3/1", "success"), (FIRST + "/3/2", "success")])
        self.assertEqual(([(one["path"], one["program"], "failed" in one) for one in wake.calls], wake.changed),
                         ([("/App/chat", "send", False), ("/App/probe", "fail", True), ("/App/chat", "read", False)],
                          ["/App/chat/test:ada", "/App/chat/test:ada/1"]))
        # The same is in the records of the two executions.
        [record] = self.w.executions(wake.execution.number - 1, limit=1)
        self.assertEqual(record.result, wake.told())
        self.assertEqual((record.result["tick"], tick.result["situation"], tick.result["triggered"][0]["wake"]), (tick.number, wake.tick.situation, record.number))

    def test_a_wake_that_only_reads_changes_nothing(self):
        self.assertEqual(self.woken(call("/App/chat", "read", participant=ADA)).changed, [])


class MemoryTests(WakeCase):
    def test_the_model_records_something_and_finds_it(self):
        wake = self.woken(call("/Agent/memory", "create", text="Ada likes tea"), call("/Agent/memory", "find", text="TEA"),
                          call("/Agent/memory", "find", text="coffee"), call("/Agent/memory", "read", record="/Agent/memory/2"), call("/Agent/memory", "read", record="/App"))
        made, found, none, read, wrong = wake.calls
        record = {"text": "Ada likes tea", "time": 1_000_000.0}
        about = {"about": ["/App/chat/test:ada/1"]}
        self.assertEqual((made["result"], found["result"]), ("/Agent/memory/2", {"records": [{"record": "/Agent/memory/2"} | record | about], "before": None}))
        self.assertEqual((none["result"]["records"], read["result"], "failed" in wrong), ([], record, True))
        self.assertEqual(wake.changed, ["/Agent/memory", "/Agent/memory/2"])

    def test_of_thousands_of_records_only_some_are_read(self):
        with mock.patch("os.fsync"), self.w._changing():
            obj = self.w.resolve("/Agent/memory")
            own = self.w.content(obj)
            one = {"programs": {"read": {"native": "Agent.memory.record.read"}}, "permissions": {"read": {"*": True}}}
            for number in range(1, 3001):
                self.w._create(obj, str(number), {"text": f"record {number}", "time": float(number)} | one)
            self.w._change(obj, own | {"records": 3000})

        def find(**asked):
            before = self.last()
            result = execute(self.w, self.w.resolve("/Agent/memory"), "find", asked)
            return [int(one["record"].rpartition("/")[2]) for one in result["records"]], result["before"], self.last() - before - 1

        self.assertEqual(find(limit=3), ([3000, 2999, 2998], 2998, 3))
        self.assertEqual(find(limit=2, before=2998), ([2997, 2996], 2996, 2))
        self.assertEqual(find(since=2999), ([3000, 2999], None, 3))
        numbers, before, read = find(until=10, since=9)
        self.assertEqual((numbers, before), ([10, 9], None))
        self.assertLess(read, 20)
        numbers, before, read = find(text="record 2700")
        self.assertEqual((numbers, before, read), ([], 2801, memory.LOOKED_AT))
        self.assertEqual(find(text="record 2700", before=before, limit=1)[0], [2700])
        for wrong in ({"limit": 0}, {"text": 5}, {"since": "now"}, {"before": 1.5}, {"about": "x"}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                find(**wrong)


if __name__ == "__main__":
    unittest.main()
