"""What the nodes write to a context before they wake the model (harness_agent.agent.context): the event, what the object it is about and the
one that contains it give, the programs there are, and the records about the same. A stand-in takes the place of the model."""

from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, context, growth, initial, memory
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.agent.records import did
from harness_agent.agent.wake import DONE
from harness_agent.app import COMPONENTS, exchanged
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT
from test_world_agent_tick import ADA, FIRST, PROBE, happens, leaf
from test_world_agent_wake import BOB, WakeCase, call, calls_in, cause_in, one_after_another, part

LAST = FIRST + "/1"  # the node that wakes the model for what no other handles
CHAT = "/App/chat/test:ada"
TERMINAL = "/App/terminal"


def programs_in(given):
    """The programs that the context tells of, by the path of the object."""
    lines = part(given, "Programs of objects").splitlines()[1:]
    return {json.loads(path + '"'): json.loads(programs) for path, _, programs in (line.partition('": ') for line in lines)}


def read_in(given):
    """What the cause has of what the object gave."""
    text = cause_in(given)
    return json.loads(text.split("What the program `read` of ", 1)[1].split(":\n", 1)[1].splitlines()[0]) if "What the program `read` of " in text else None


def records_in(given):
    return [json.loads(line) for line in part(given, "Records of the memory about").splitlines()[1:]]


class ContextCase(WakeCase):
    COMPONENTS = (*COMPONENTS, PROBE)

    def enters(self, component, kind, **value):
        """An external event. Gives what the model was given first for it, None if it was not woken."""
        before = len(self.stand_in.asked)
        occurred = self.w.event_occurred(EXTERNAL_EVENT, exchanged(component, kind, **value))
        self.assertTrue(occurred.entered, occurred.reason)
        self.settled()
        return next(iter(self.stand_in.asked[before:]), None)

    def says(self, text, participant=ADA, *calls):
        """A participant sends a message, and the model asks for these calls. Gives what it was given first."""
        self.stand_in.answer = one_after_another(*calls)
        given = self.enters("chat", "message", participant=participant, content={"text": text})
        self.stand_in.answer = lambda _given, _stopped: Reply()
        return given

    def clock_event(self, *calls):
        self.stand_in.answer = one_after_another(*calls)
        before = len(self.stand_in.asked)
        self.world_clock.now += initial.CLOCK_INTERVAL
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        self.stand_in.answer = lambda _given, _stopped: Reply()
        return next(iter(self.stand_in.asked[before:]), None)

    def many_records(self, count, one):
        """So many records like this one, as if they had come one after another."""
        with mock.patch("os.fsync"), self.w._changing():
            obj = self.w.resolve("/Agent/memory")
            own = self.w.content(obj)
            for number in range(own["records"] + 1, own["records"] + count + 1):
                self.w._create(obj, str(number), one | {"time": self.world_clock.now})
                own["about"] += memory._line(number, memory._paths_of(memory.in_brief(one)))
            self.w._change(obj, own | {"records": own["records"] + count})

    def as_earlier(self):
        """The memory as it was when it did not have what each record is about."""
        with self.w._changing():
            obj = self.w.resolve("/Agent/memory")
            self.w._change(obj, {name: value for name, value in self.w.content(obj).items() if name != "about"})

    def reads(self, after):
        """How many records were read since an execution."""
        return sum(one.program == "read" and one.path.startswith("/Agent/memory/") for one in self.w.executions(after))


class EventTests(ContextCase):
    def test_a_message_is_there_with_all_that_the_app_gave(self):
        given = self.says("the red umbrella")
        self.assertEqual(read_in(given)["content"], {"text": "the red umbrella"})
        self.assertIn('What the App gave of this event:\n{"kind": "message", "object": "/App/chat/test:ada/1", "component": "chat"}', cause_in(given))
        self.assertIn("Its current location is " + self.AT, given[0]["text"])

    def test_of_two_commands_it_is_the_one_that_ended(self):
        for command in ("echo one", "echo two"):
            self.do(TERMINAL, "execute", command=command)
        given = self.enters("terminal", "ended", object=TERMINAL, content={"number": 2, "exit_code": 3, "output": "out of two"})
        found = read_in(given)
        self.assertEqual([found[name] for name in ("number", "command", "exit_code", "output")], [2, "echo two", 3, "out of two"])
        self.assertIn('"command": 2, "read": {"number": 2}', cause_in(given))
        self.assertNotIn("echo one", cause_in(given))
        # It is no part of what a condition judges.
        self.assertTrue(all(set(one) == {"what", "object", "value"} for one in self.content("/Agent/blackboard")["items"]))
        self.assertNotIn("command", str(self.content(self.ended[-1].grown)["condition"]))
        self.assertEqual(self.content("/Agent")["ticks"], {})

    def test_of_a_subscription_it_is_the_item_that_is_new(self):
        path = "/App/browser/http:%2F%2Fa.test%2Ffeed"
        self.enters("browser", "subscribe", participant=ADA, content={"url": "http://a.test/feed"})
        for title in ("first", "second"):
            self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))  # or nothing would wake it for the second
            given = self.enters("browser", "new item", object=path, content={"title": title, "url": f"http://a.test/{title}"})
        self.assertEqual([one["title"] for one in read_in(given)["items"]], ["second"])

    def test_a_message_that_was_sent_is_there_with_its_state(self):
        self.clock_event(call("/App/chat", "send", participant=ADA, content={"text": "from the Agent"}))
        found = read_in(self.enters("chat", "sent", object=f"{CHAT}/1"))
        self.assertEqual((found["content"]["text"], found["state"]), ("from the Agent", "sent"))

    def test_an_object_that_does_not_give_anything_keeps_nobody_from_waking(self):
        programs = {"fails": "def run(me, a):\n    raise ValueError('no')", "changes": "def run(me, a):\n    me.change({})\n    return 'it'",
                    "asks": "def run(me, a):\n    return a['which']"}
        with self.w._changing():
            probe = self.w.resolve("/App/probe")
            for name, source in programs.items():
                self.w._create(probe, name, {"programs": {"read": source}})
            self.w._create(probe, "refuses", {"programs": {"read": "def run(me, a):\n    return 'it'"}, "permissions": {"read": {"*": False}}})
            self.w._create(probe, "nothing", {})
        for number, name in enumerate([*programs, "refuses", "nothing", "gone"]):
            with self.subTest(name):
                tick = self.happen(str(number), f"/App/probe/{name}")
                self.settled()
                given = self.stand_in.asked[-1]
                self.assertEqual((tick.result["triggered"][-1]["result"], len(self.ended)), ("success", number + 1))
                self.assertIn(f"probe/{number}, about /App/probe/{name}", cause_in(given))
                self.assertNotIn("What the program `read`", str(given))
        self.assertEqual(set(self.content("/App/probe/changes")), {"programs"})

    def test_a_clock_event_is_about_no_object(self):
        given = self.clock_event()
        self.assertEqual(cause_in(given), "What caused this wake: clock event, with the value 100.")
        self.assertEqual((read_in(given), part(given, "What the program `read`")), (None, ""))


class NodeTests(ContextCase):
    def test_the_nodes_of_a_new_world_write_all_of_it(self):
        self.says("hi", ADA, call("/App/probe", "ok", n=1))
        grown = self.ended[-1].grown
        for path in (LAST, grown):
            self.assertEqual([one["program"] for one in self.content(path)["action"]["before"]], ["write_facts", *STEPS, "write_cause"])
        self.assertEqual([one for one in self.w.executions(program="determine")], [])  # they were created so
        self.assertIsNotNone(self.says("and"))
        self.assertEqual(self.ended[-1].node, grown)
        self.assertIn(f"{CHAT}/2", programs_in(self.stand_in.asked[-1]))


class ProgramTests(ContextCase):
    AT = "/"

    def test_what_a_message_is_answered_with(self):
        def answer(given, _stopped):
            """It asks for what it reads in the context, and for nothing before."""
            if calls_in(given) or "chat/message" not in cause_in(given):
                return Reply()
            for path, has in programs_in(given).items():
                if (has.get("send") or "").startswith("send(participant, content)\nparticipant: "):
                    return Reply([call(path, "send", participant=ADA, content={"text": "hello"})])
            return Reply()

        self.stand_in.answer = answer
        given = self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        self.assertEqual(self.texts(), ["hi", "hello"])
        there = programs_in(given)
        self.assertEqual(there[f"{CHAT}/1"]["read"], "read()")
        self.assertIn("limit?", there[CHAT]["read"])
        self.assertTrue(there["/Agent/memory"]["find"].startswith("find(") and there["/Agent/behavior_tree"]["add"].startswith("add(kind"))
        self.assertEqual({"/App", "/Agent", "/App/chat", "/Agent/blackboard"} - set(there), set())
        self.assertNotIn("adjacent_objects", [one.program for one in self.w.executions()])

    def test_a_clock_event_has_the_programs_around(self):
        there = programs_in(self.clock_event())
        for component in COMPONENTS:
            self.assertTrue(there[f"/App/{component.name}"], component.name)

    def test_what_the_agent_contains_is_there_wherever_it_is(self):
        self.go_to("/App/terminal")
        given = self.says("hi")
        there = programs_in(given)
        self.assertLessEqual({"/Agent/memory", "/Agent/behavior_tree", "/Agent/blackboard", "/App/chat"}, set(there))
        self.assertNotIn("/App/browser", there)
        self.assertIn("Its current location is /App/terminal.", given[0]["text"])


class ContainerTests(ContextCase):
    def conversation(self, given):
        text = part(given, f"What the program `read` of {CHAT} gives")
        return [one["content"]["text"] for one in json.loads(text.split("\n", 1)[1])["messages"]] if text else None

    def test_the_messages_before(self):
        for number in (1, 2):
            self.says(f"message {number}", ADA, call("/App/chat", "send", participant=ADA, content={"text": f"answer {number}"}))
            self.world_clock.now += 3 * 86400
        self.assertEqual(self.conversation(self.says("message 3")), ["message 1", "answer 1", "message 2", "answer 2", "message 3"])

    def test_a_message_of_long_ago(self):
        self.says("tea at five", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        self.world_clock.now += 30 * 86400
        self.go_to(CHAT)
        [given] = [given for given in self.stand_in.asked if f"signal that arrived, about {CHAT}/1" in cause_in(given)][:1]
        self.assertEqual(self.conversation(given), ["tea at five"])
        self.assertIn("Ada likes tea", [one.get("text") for one in records_in(given)])
        self.assertIn(f"Its current location is {CHAT}.", given[0]["text"])

    def test_a_container_that_has_to_be_told_more(self):
        given = self.enters("group_chat", "joined", content={"group": {"platform": "test", "group": "g"}})
        self.assertIn("about /App/group_chat/test:g", cause_in(given))
        self.assertEqual((read_in(given)["state"], part(given, "What the program `read`")), ("joined", ""))

    def test_the_instructions_of_a_workspace_are_there_once(self):
        place = {"place": {"folder": "/home/ada"}, "title": "ada", "system": "Linux", "shell": "/bin/sh", "instructions": "Use tabs.\nBe brief."}
        self.enters("terminal", "connect", participant=ADA, content=place)
        path = "/App/terminal/%2Fhome%2Fada"
        self.do(path, "execute", command="ls")
        self.enters("terminal", "ended", object=path, content={"number": 1, "exit_code": 0, "output": "a b"})
        self.enters("chat", "message", participant=ADA, content={"text": "look", "about": path})
        connected, ended, said = self.stand_in.asked
        for given in (connected, ended, said):
            self.assertEqual(str(given).count("Use tabs."), 1)
        self.assertEqual(read_in(ended)["output"], "a b")
        self.assertIn(path, part(connected, f"What the program `read` of {TERMINAL} gives"))


class RecordTests(ContextCase):
    OTHER = {"node": LAST, "tick": 1, "result": {"calls": [], "failed": 0, "changed_by": [], "returned": "success"},
             "situation": {"items": [{"what": "external event probe/x", "object": "/App/probe", "value": 100}], "cause": 0},
             "programs": {"read": {"native": "Agent.memory.record.read"}}, "permissions": {"read": {"*": True}}}

    def test_a_conversation_that_goes_on_after_days(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        first = self.ended[-1].record
        self.many_records(memory.LOOKED_AT + 50, self.OTHER)
        self.world_clock.now += 4 * 86400
        # The memory is one whole: what is not written for another conversation is found all the same.
        given = self.says("hello", BOB, call("/Agent/memory", "find", objects=[CHAT]))
        self.assertNotIn("tea", str(given))
        self.assertIn("Ada likes tea", [one.get("text") for one in self.ended[-1].calls[0]["result"]["records"]])
        given = self.says("me again")
        found = records_in(given)
        self.assertEqual([one["record"] for one in found], ["/Agent/memory/2", first])  # the latest first, and not the one of this wake
        self.assertEqual(found[0]["text"], "Ada likes tea")
        self.assertEqual((found[1]["node"], found[1]["cause"]["object"], found[1]["result"]["ended"], found[1]["result"]["due"], found[1]["result"]["calls"][0]["program"]),
                         (LAST, f"{CHAT}/1", "done", True, "create"))
        self.assertIn("I like tea", part(given, f"What the program `read` of {CHAT}"))
        self.assertTrue(self.content(self.ended[-1].record)["result"])

    def test_a_wake_that_changed_the_conversation_for_another_reason(self):
        self.clock_event(call("/App/chat", "send", participant=ADA, content={"text": "good morning"}), call("/App/probe", "ok", n=1))
        record = self.content(self.ended[-1].record)
        self.assertEqual(record["result"]["changed_by"], [
            {"path": "/App/chat", "program": "send", "created": [CHAT, f"{CHAT}/1"], "changed": [CHAT]}, {"path": "/App/probe", "program": "ok", "changed": ["/App/probe"]}])
        [found] = records_in(self.says("and to you"))
        self.assertEqual((found["record"], found["cause"]["what"]), (self.ended[0].record, CLOCK_EVENT))

    def test_the_wake_that_executed_a_command_when_it_is_over(self):
        self.says("run it", ADA, call(TERMINAL, "execute", command="make"))
        self.says("nothing of the Terminal", BOB)
        given = self.enters("terminal", "ended", object=TERMINAL, content={"number": 1, "exit_code": 0, "output": "made"})
        self.assertEqual([one["record"] for one in records_in(given)], [self.ended[0].record])

    def test_the_wake_that_executed_a_command_while_it_goes_on(self):
        done, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def answer(given, _stopped):
            if "chat/message" in cause_in(given):
                self.stand_in.call(call(TERMINAL, "execute", command="make"))
                self.stand_in.call(call("/Agent/memory", "create", text="make is started"))
                done.set()
                release.wait(20)
            return Reply()

        self.stand_in.answer = answer
        self.message("run it")
        self.assertTrue(done.wait(20))
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("terminal", "ended", object=TERMINAL, content={"number": 1, "exit_code": 0, "output": "made"}))
        given = next(given for given in self.stand_in.asked if "terminal/ended" in cause_in(given))
        heading, goes_on, calls = part(given, "Other wakes of /Agent").splitlines()
        self.assertIn("still in progress", heading)
        self.assertIn(f"- begun at {context._clock(1_000_000.0)}, caused by: external event chat/message, about {CHAT}/1", goes_on)
        made = json.loads(calls.partition("its calls until now: ")[2])
        self.assertEqual([(one["path"], one["program"], one["arguments"]) for one in made],
                         [(TERMINAL, "execute", {"command": "make"}), ("/Agent/memory", "create", {"text": "make is started"})])
        self.assertEqual([one.get("text") for one in records_in(given)], ["make is started"])  # and what it recorded, but not its own record
        release.set()
        self.settled()

    def test_one_that_goes_on_about_something_else_is_there_without_its_calls(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda given, _stopped: (self.stand_in.call(call("/App/probe", "ok", n=1)), release.wait(20), Reply())[2]
        self.message("one")
        self.message("two", BOB)
        self.assertEqual(len(part(self.stand_in.asked[-1], "Other wakes of /Agent").splitlines()), 2)
        release.set()
        self.settled()

    def test_clock_events(self):
        self.says("hi", ADA, call("/Agent/memory", "create", text="of a message"))
        self.assertEqual(records_in(self.clock_event(call("/Agent/memory", "create", text="of the time"), call("/App/probe", "ok", n=1))), [])
        found = records_in(self.clock_event())
        self.assertEqual((found[0]["text"], found[1]["cause"]["what"], len(found)), ("of the time", CLOCK_EVENT, 2))

    def test_an_earlier_record_is_about_the_objects_that_were_called(self):
        self.many_records(1, self.OTHER | {"result": {"calls": [{"path": CHAT, "program": "read"}], "ended": "done", "due": False}})
        self.assertEqual(len(records_in(self.says("hi"))), 1)

    def test_a_node_writes_a_record_of_a_trigger(self):
        self.says("hi", ADA, call("/App/probe", "ok", n="this"))
        record = self.ended[-1].record
        self.add(leaf("ok", 0, happens("a")) | {"action": {"kind": "wake", "before": [call("/Agent", "write_record", record=record)]}}, position=0)
        [given] = self.enters("probe", "a")
        self.assertTrue(given["text"].startswith(f"The record {record} of a trigger:\n"))
        found = json.loads(given["text"].split("\n", 1)[1])
        self.assertEqual((found["node"], found["cause"]["object"], found["result"]["ended"], found["result"]["due"]), (LAST, f"{CHAT}/1", "done", True))
        self.assertEqual(found["result"]["calls"][0]["arguments"], {"n": "this"})

    def test_as_many_as_are_found_at_once(self):
        about = self.OTHER | {"situation": {"items": [{"what": "external event chat/message", "object": f"{CHAT}/1", "value": 100}], "cause": 0}}
        self.many_records(memory.FOUND + 5, about)
        numbers = [int(one["record"].rpartition("/")[2]) for one in records_in(self.says("hi"))]
        self.assertEqual(numbers, list(range(memory.FOUND + 5, 5, -1)))


class AboutTests(ContextCase):
    """What each record is about is kept by the memory, so only those that are found are read."""

    def scanned(self, **asked):
        """The records about something, the latest first, found by looking at the content of every one."""
        about, found, creations = set(), [], [one for one in self.w.executions(object=self.w.resolve("/Agent/memory"), program="create")]
        wakes = {one.result: next(self.w.executions(one.cause.number - 1)).arguments["record"] for one in creations if one.cause.program == "wake"}
        for number in range(1, self.content("/Agent/memory")["records"] + 1):
            path, record = f"/Agent/memory/{number}", self.content(f"/Agent/memory/{number}")
            if "text" in record:
                holds = wakes.get(path) in about
            else:
                cause, result = record["situation"]["items"][record["situation"]["cause"]], record["result"] or {}
                paths = [cause["object"], *(path for one in result.get("changed_by", ()) for how in ("created", "changed", "removed") for path in one.get(how, ()))]
                holds = cause["what"] == asked.get("cause") or any(
                    path == one or (path or "").startswith(one + "/") for path in paths for one in asked.get("objects", ()))
            if holds:
                about.add(path)
                found.insert(0, path)
        return found

    def find(self, **asked):
        return [one["record"] for one in self.do("/Agent/memory", "find", limit=100, **asked)["records"]]

    def test_a_find_leaves_as_many_executions_however_large_the_memory_is(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"), call("/App/chat", "send", participant=ADA, content={"text": "so do I"}))
        counts = []
        for more in (3000, 10_000):
            self.many_records(more, RecordTests.OTHER)
            before = self.last()
            found = self.find(objects=[CHAT])
            counts.append(self.last() - before)
            self.assertEqual(found, self.scanned(objects=[CHAT]))
            self.assertEqual(found, ["/Agent/memory/2", "/Agent/memory/1"])
        self.assertEqual(counts, [3, 3])  # `find` itself, and the records it gives
        before = self.last()
        self.assertEqual([one["record"] for one in records_in(self.says("me again"))], found)
        self.assertLess(self.reads(before), 10)

    def test_what_is_found_is_what_looking_at_every_record_finds(self):
        with self.w._changing():
            self.w._create(self.w.resolve("/App/probe"), "tea\u2028 \n5 [", {})
        odd = "/App/probe/tea\u2028 \n5 ["
        self.says("hi", ADA, call("/Agent/memory", "create", text="of Ada"), call("/App/chat", "send", participant=BOB, content={"text": "hello"}))
        self.says("hi", BOB, call("/Agent/memory", "create", text="of Bob"))
        self.clock_event(call("/App/chat", "send", participant=ADA, content={"text": "good morning"}), call("/Agent/memory", "create", text="of the time"))
        self.enters("probe", "a", object=odd)
        self.says("again")
        for asked in ({"objects": [CHAT]}, {"objects": [f"{CHAT}/1"]}, {"objects": ["/App/chat/test:bob"]}, {"objects": ["/App/chat"]}, {"objects": ["/App/chat/test"]},
                      {"objects": [odd]}, {"objects": ["/App/probe", f"{CHAT}/2"]}, {"cause": CLOCK_EVENT}, {"cause": "external event chat/message"}):
            with self.subTest(asked):
                expected = self.scanned(**asked)
                self.assertEqual(self.find(**asked), expected)
                self.assertEqual([number for number in self.find(**asked, before=5)], [path for path in expected if int(path.rpartition("/")[2]) < 5])
        self.assertEqual(self.find(objects=["/App/chat/test"]), [])
        self.assertEqual(len(self.find(objects=[odd])), 1)

    def test_a_memory_that_does_not_have_it_yet(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        self.says("hi", BOB)
        self.many_records(500, RecordTests.OTHER)
        whole = self.content("/Agent/memory")["about"]
        expected = ["/Agent/memory/2", "/Agent/memory/1"]
        self.as_earlier()
        self.assertEqual(self.w.given_by("/Agent/memory", "find", {"objects": [CHAT]})["records"][0]["record"], expected[0])  # also for one that only reads
        self.assertNotIn("about", self.content("/Agent/memory"))
        for looked_at_all in (True, False):
            before = self.last()
            given = self.says("me again", ADA, call("/App/probe", "ok", n=1))
            self.assertEqual([one["record"] for one in records_in(given)], expected)
            self.assertEqual(self.reads(before) > 500, looked_at_all)
            expected = [self.ended[-1].record, *expected]
        self.assertTrue(self.content("/Agent/memory")["about"].startswith(whole))

    def test_a_result_is_there_at_once(self):
        self.enters("probe", "a", object="/App/probe")
        self.assertEqual(self.find(objects=[CHAT]), [])
        self.clock_event(call("/App/chat", "send", participant=ADA, content={"text": "good morning"}))
        self.assertEqual(self.find(objects=[CHAT]), [self.ended[-1].record])
        self.add(leaf("ok", 0, happens("b")) | {"action": {"kind": "call"} | call("/App/chat", "send", participant=ADA, content={"text": "by a node"})}, position=0)
        self.happen("b")
        self.settled()
        self.assertEqual(self.find(objects=[f"{CHAT}/2"]), self.scanned(objects=[f"{CHAT}/2"]))
        self.assertEqual(len(self.find(objects=[f"{CHAT}/2"])), 1)
        self.assertEqual(self.content("/Agent/memory")["about"].count("\n"), self.content("/Agent/memory")["records"])


class TogetherTests(ContextCase):
    def test_each_of_two_wakes_has_its_own(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: release.wait(20) and Reply()
        for text, who in (("the umbrella", ADA), ("the kettle", BOB)):
            self.message(text, who)
        one, two = self.stand_in.asked
        kept = self.contexts()
        self.assertEqual(len(kept), 2)
        self.assertEqual(sorted(map(str, kept.values())), sorted(map(str, (one, two))))
        for given, own, other in ((one, "umbrella", "kettle"), (two, "kettle", "umbrella")):
            self.assertIn(own, cause_in(given))
            self.assertNotIn(other, str(given))
        release.set()
        self.settled()


class NothingCalledTests(ContextCase):
    """What grows from a wake in which the model called no program."""

    def test_text_that_is_no_call_is_not_nothing(self):
        self.stand_in.answer = lambda _given, _stopped: Reply(text="Hello Ada!")
        self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        wake = self.ended[-1]
        result = self.content(wake.record)["result"]
        self.assertEqual((self.content(wake.grown)["action"], result["said"]), (self.content(LAST)["action"], True))
        self.assertNotIn("Hello Ada!", str(result))
        self.assertIsNotNone(self.enters("chat", "message", participant=ADA, content={"text": "are you there"}))

    def test_nothing_at_all(self):
        self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        wake = self.ended[-1]
        self.assertEqual((self.content(wake.grown)["action"], self.content(wake.record)["result"]["said"]), ({"kind": "nothing"}, False))
        self.assertIsNone(self.enters("chat", "message", participant=ADA, content={"text": "again"}))

    def test_what_a_node_does_by_what_is_recorded(self):
        last = SimpleNamespace(path=LAST, action={"kind": "wake", "before": []})
        made = {"path": "/p", "program": "make", "changed": ["/p"]}
        rested = {"calls": [], "failed": 0, "changed_by": [], "ended": DONE}
        for said, calls, results, kind in (
                (False, [], [], "nothing"), (False, [], [rested | {"changed_by": [made]}], "wake"), (False, [], [rested | {"changed_by": [made], "ended": "stopped"}], "wake"),
                (False, [], [{"calls": [], "failed": 0, "changed_by": [made], "returned": "success"}], "nothing"),  # not the model changed it
                (True, [], [], "wake"), (True, [], [rested], "nothing"), (True, [], [rested, rested | {"changed_by": [made]}], "wake"),
                (False, [{"path": "/p"}], [], "wake"), (False, [{"path": "/p"}], [rested, rested | {"changed_by": [made]}], "wake")):
            with self.subTest(said=said, calls=calls, results=results):
                points = [SimpleNamespace(by={"/grown": did(result)}) for result in results]
                wake = SimpleNamespace(ended=DONE, changed=[], calls=calls, said=said)
                self.assertEqual(growth.action_after(wake, last, SimpleNamespace(covered=lambda _condition: iter(points)), [])["kind"], kind)


if __name__ == "__main__":
    unittest.main()
