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

from harness_agent.agent import Reply, context, growth, initial, memory, situation
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.agent.records import did
from harness_agent.agent.wake import DONE
from harness_agent.app import COMPONENTS, exchanged
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, WorldStore
from said import said, words
from test_world_agent_tick import ADA, FIRST, PROBE, happens, judged, leaf
from test_world_agent_wake import BOB, WakeCase, call, calls_in, cause_in, one_after_another, part

OPERATOR = {"platform": "test", "account": "cy"}
LAST = FIRST + "/1"  # the node that wakes the model for what no other handles
CHAT = "/App/chat/test:ada"
TERMINAL = "/App/terminal"


def programs_in(given):
    """The programs that the context tells of, by the path of the object."""
    lines = [line for entry in given if entry["from"] == "node" and entry["text"].startswith("Programs of objects") for line in entry["text"].splitlines()[1:]]
    return {json.loads(path + '"'): json.loads(programs) for path, _, programs in (line.partition('": ') for line in lines)}


def read_in(given):
    """What the cause has of what the object gave."""
    text = cause_in(given)
    return json.loads(text.split("What the program `read` of ", 1)[1].split(":\n", 1)[1].splitlines()[0]) if "What the program `read` of " in text else None


def records_in(given):
    return [json.loads(line) for line in part(given, "The memory contains ").splitlines()[1:]]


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
                one = one | {"tick": -number, "time": self.world_clock.now}
                self.w._create(obj, str(number), one)
                own["lines"] += memory._line(number, memory.about_of(memory.in_brief(one), "/Agent"))
            self.w._change(obj, own | {"records": own["records"] + count})

    @staticmethod
    def done(object, participant=None, what="external event chat/message", said=None):
        """A record of a wake in which the model called something, that was about an object."""
        return {"node": LAST, "situation": {"items": [{"what": what, "object": object, "value": 100}]},
                "result": {"calls": [{"path": "/App/probe", "program": "ok", "arguments": {}}], "failed": 0, "ended": "done", "executed": True, "due": True,
                           "changed_by": [{"path": "/App/probe", "program": "ok", "changed": ["/App/probe"]}]},
                "programs": {"read": {"native": "Agent.memory.record.read"}}, "permissions": {"read": {"*": True}}} | (
                    {} if participant is None else {"participant": participant}) | ({} if said is None else {"came": [{"object": object, "read": said}]})

    def in_group(self, text, participant=ADA, *calls):
        self.stand_in.answer = one_after_another(*calls or [call("/App/probe", "ok", n=1)])  # or nothing would wake it for the next one
        given = self.enters("group_chat", "message", participant=participant, content={"group": {"platform": "test", "group": "g"}, "message": {"text": text}})
        self.stand_in.answer = lambda _given, _stopped: Reply()
        return given

    def as_earlier(self, index=None):
        """The memory as it was when it did not have what each record is about, or had all of that in one text."""
        with self.w._changing():
            obj = self.w.resolve("/Agent/memory")
            own = {name: value for name, value in self.w.content(obj).items() if name not in ("lines", "first", "put_away")}
            self.w._change(obj, own if index is None else own | {"index": index})

    def reads(self, after):
        """How many records were read since an execution."""
        return sum(one.program == "read" and one.path.startswith("/Agent/memory/") for one in self.w.executions(after))


class EventTests(ContextCase):
    def test_a_message_is_there_with_all_that_the_app_gave(self):
        given = self.says("the red umbrella")
        self.assertEqual(read_in(given)["content"], said("the red umbrella"))
        self.assertIn('What the App gave of this event:\n{"kind": "message", "object": "/App/chat/test:ada/1", "participant": {"platform": "test", "account": "ada"}, "component": "chat"}', cause_in(given))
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
        self.assertNotIn("command", str(self.content(self.ended[-1].grown[0])["condition"]))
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
        self.assertEqual((words(found["content"]), found["state"]), ("from the Agent", "sent"))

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
        self.assertEqual(set(self.content("/App/probe/changes")), {"programs", "permissions"})

    def test_a_clock_event_is_about_no_object(self):
        given = self.clock_event()
        self.assertEqual(cause_in(given), "What caused this wake: clock event, with the value 100.")
        self.assertEqual((read_in(given), part(given, "What the program `read`")), (None, ""))


class NodeTests(ContextCase):
    def test_the_nodes_of_a_new_world_write_all_of_it(self):
        self.says("hi", ADA, call("/App/probe", "ok", n=1))
        [grown] = self.ended[-1].grown
        self.assertEqual([one["program"] for one in self.content(LAST)["action"]["before"]], ["write_facts", *STEPS, "write_cause"])
        self.assertEqual([(one["program"], one["arguments"]) for one in self.content(f"{grown}/2")["action"]["before"]],
                         [("write_facts", {}), ("write_programs", {"came": False}), ("write_records", {}), ("write_wakes", {})])
        self.assertEqual(self.content(f"{grown}/1/1")["action"], call("/Agent", "write_came", what="external event chat/message", **{"in": CHAT}) | {"kind": "call"})
        self.assertEqual([one for one in self.w.executions(program="determine")], [])  # they were created so
        self.assertIsNotNone(self.says("and"))
        self.assertEqual(self.ended[-1].node, f"{grown}/2")
        self.assertIn(f"{CHAT}/2", programs_in(self.stand_in.asked[-1]))


class ProgramTests(ContextCase):
    AT = "/"

    def test_what_a_message_is_answered_with(self):
        def answer(given, _stopped):
            """It asks for what it reads in the context, and for nothing before."""
            if calls_in(given) or "chat/message" not in cause_in(given):
                return Reply()
            for path, has in programs_in(given).items():
                if (has.get("send") or "").startswith("send(participant, content, object?)\nparticipant: "):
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
        return [words(one["content"]) for one in json.loads(text.split("\n", 1)[1])["messages"]] if text else None

    def test_the_messages_before(self):
        for number in (1, 2):
            self.says(f"message {number}", ADA, call("/App/chat", "send", participant=ADA, content={"text": f"answer {number}"}))
            self.world_clock.now += 3 * 86400
        self.assertEqual(self.conversation(self.says("message 3")), ["message 1", "answer 1", "message 2", "answer 2", "message 3"])

    def test_a_message_of_long_ago(self):
        self.says("tea at five", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        self.world_clock.now += 30 * 86400
        self.go_to(CHAT)
        given = next(given for given in self.stand_in.asked if f"signal that arrived, about {CHAT}/1" in cause_in(given))
        self.assertEqual(self.conversation(given), ["tea at five"])
        self.assertIn("Ada likes tea", [one.get("text") for one in records_in(given)])
        self.assertNotIn(f"Its current location is {self.AT}.", given[0]["text"])  # on the way there, where it is received first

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
            # A record of an earlier trigger has what was read then.
            self.assertEqual(str([one for one in given if not one["text"].startswith("The memory contains ")]).count("Use tabs."), 1)
        self.assertEqual(read_in(ended)["output"], "a b")
        self.assertIn(path, part(connected, f"What the program `read` of {TERMINAL} gives"))


class RecordTests(ContextCase):
    OTHER = {"node": LAST, "tick": 1, "result": {"calls": [], "failed": 0, "changed_by": [], "returned": "success"},
             "situation": {"items": [{"what": "external event probe/x", "object": "/App/probe", "value": 100}]},
             "programs": {"read": {"native": "Agent.memory.record.read"}}, "permissions": {"read": {"*": True}}}

    def test_a_conversation_that_goes_on_after_days(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        first = self.ended[-1].record
        self.many_records(memory.LOOKED_AT + 50, self.OTHER)
        self.world_clock.now += 4 * 86400
        # The memory is one whole: what was recorded in one conversation is there in another, and what was said there is not read for it.
        given = self.says("hello", BOB)
        self.assertEqual([one["record"] for one in records_in(given)], ["/Agent/memory/2", first])
        self.assertNotIn(f"`read` of {CHAT}", str(given))
        of_bob = self.ended[-1].record
        given = self.says("me again")
        found = records_in(given)
        self.assertEqual([one["record"] for one in found], [of_bob, "/Agent/memory/2", first])  # the latest first, and not the one of this wake
        self.assertEqual((found[1]["text"], found[1]["about"]), ("Ada likes tea", [f"{CHAT}/1", "/Agent/memory/2"]))
        self.assertEqual((found[2]["node"], found[2]["cause"]["object"], found[2]["result"]["ended"], found[2]["result"]["due"], found[2]["result"]["calls"][0]["program"]),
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
        self.many_records(2 * memory.FOUND, self.done("/App/chat/test:cy/1", OPERATOR))
        given = self.enters("terminal", "ended", object=TERMINAL, content={"number": 1, "exit_code": 0, "output": "made"})
        found = [one["record"] for one in records_in(given)]
        self.assertEqual((len(found), found[-1]), (memory.FOUND + 1, self.ended[0].record))  # those of the chat do not push it out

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
        found = records_in(self.clock_event(call("/Agent/memory", "create", text="of the time"), call("/App/probe", "ok", n=1)))
        self.assertEqual([one.get("text") or one["cause"]["what"] for one in found], ["of a message", "external event chat/message"])
        found = records_in(self.clock_event())
        self.assertEqual([one.get("text") or one["cause"]["what"] for one in found], ["of the time", CLOCK_EVENT, "of a message", "external event chat/message"])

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
        self.many_records(memory.FOUND + 5, self.done(f"{CHAT}/1", ADA))
        numbers = [int(one["record"].rpartition("/")[2]) for one in records_in(self.says("hi"))]
        self.assertEqual(numbers, list(range(memory.FOUND + 5, 5, -1)))


class RelatedTests(ContextCase):
    """It is the Agent that goes on from one place to the next, and not a conversation."""

    def test_what_was_recorded_in_one_place_is_there_in_every_other(self):
        for who in (ADA, {"platform": "harness", "account": "@user"}):  # whoever it is
            with self.subTest(who):
                at = f"/App/chat/{who['platform']}:{who['account']}"
                note = f"the birthday of {who['account']} is in May"
                self.says("my birthday is in May", who, call("/Agent/memory", "create", text=note))
                for given in (self.says("when is it", BOB, call("/App/probe", "ok", n=1)), self.in_group("hi all", who), self.clock_event(call("/App/probe", "ok", n=1))):
                    self.assertIn(note, [one.get("text") for one in records_in(given)])
                    self.assertNotIn(f"`read` of {at}", str(given))
                    count, here = (int(part(given, "The memory contains ").split()[place]) for place in (3, 5))
                    self.assertEqual(here, len(records_in(given)))
                    self.assertGreater(count, here)
                    self.assertIn("`find` of /Agent/memory gives", part(given, "The memory contains "))

    def test_what_a_participant_said_elsewhere_is_there_as_it_was_said(self):
        for who, gone in ((ADA, False), ({"platform": "harness", "account": "@user"}, True)):
            with self.subTest(who):
                at = f"/App/chat/{who['platform']}:{who['account']}"
                self.says("the blue door is mine", who, call("/App/chat", "send", participant=who, content={"text": "noted"}))
                record = self.ended[-1].record
                self.many_records(memory.FOUND + 5, self.done("/App/chat/test:cy/1", OPERATOR))
                if gone:
                    with self.w._changing():
                        for name in self.names(at):
                            self.w._remove(self.w.resolve(f"{at}/{name}"))
                given = self.in_group("which door is it", who)
                [found] = [one for one in records_in(given) if one["record"] == record]
                self.assertEqual(found["came"][0]["read"]["content"], said("the blue door is mine"))
                self.assertEqual((found["participant"], found["result"]["participants"]), (who, [who]))
                self.assertNotIn("blue door", part(given, "What the program `read`"))

    def test_what_was_recorded_here_is_there_whatever_was_recorded_since(self):
        self.says("my birthday is in May", ADA, call("/Agent/memory", "create", text="the birthday of Ada is in May"))
        for number in range(memory.FOUND + 5):
            self.do("/Agent/memory", "create", text=f"other {number}")
        self.assertNotIn("the birthday of Ada is in May", [one.get("text") for one in records_in(self.says("hello", BOB, call("/App/probe", "ok", n=1)))])
        for given in (self.says("hello", ADA, call("/App/probe", "ok", n=1)), self.in_group("hi all")):
            self.assertIn("the birthday of Ada is in May", [one.get("text") for one in records_in(given)])

    def test_of_one_tick_it_is_the_record_of_the_node_that_handled_it(self):
        self.add(leaf("fail", 1, happens("a")))
        self.add(leaf("fail", 3, happens("c")))
        self.add({"kind": "leaf", "condition": happens("c"), "action": {"kind": "nothing"}})
        self.add({"kind": "Sequence", "condition": happens("b"), "children": [leaf("ok", 0), leaf("ok", 0) | {"action": {"kind": "call"} | call("/Agent", "write", text="x")}, leaf("ok", 2)]})
        self.stand_in.answer = one_after_another(call("/App/probe", "ok", n=1))
        for kind in "abc":  # an action that fails and another node, two that are done, and one that fails and a node that does nothing
            self.happen(kind)
            self.settled()
        self.assertEqual([one["result"] for one in self.happen("c").result["triggered"]], ["failure", "success"])
        acted = [self.content(one["record"]) for one in self.do("/Agent/memory", "find", acted=True)["records"]]
        self.assertEqual([(one["situation"]["items"][0]["what"], one["result"]["calls"][0]["arguments"], "executed" in one["result"]) for one in acted],
                         [("external event probe/b", {"n": 2}, False), ("external event probe/a", {"n": 1}, True)])

    def test_a_clock_event_has_what_was_just_said(self):
        self.says("the blue door is mine", ADA, call("/App/probe", "ok", n=1))
        self.many_records(30, self.done(None, what=CLOCK_EVENT))
        found = records_in(self.clock_event())
        self.assertIn("the blue door is mine", str(found))
        self.assertEqual(len(found), memory.FOUND + 1)

    def test_the_conversation_does_not_push_out_what_was_elsewhere(self):
        self.says("hi", BOB, call("/Agent/memory", "create", text="Bob has a kettle"))
        elsewhere = self.ended[-1].record
        self.many_records(200, self.done(f"{CHAT}/1", ADA))
        found = records_in(self.says("hello"))
        self.assertIn("Bob has a kettle", [one.get("text") for one in found])
        self.assertIn(elsewhere, [one["record"] for one in found])
        self.assertEqual(sum(one.get("participant") == ADA for one in found), memory.FOUND)

    def test_nodes_that_do_nothing_push_out_nothing(self):
        with mock.patch("test_world_agent_tick.INITIAL_AGENT", initial.initial_agent(initial.beginning("You are Cy."))):
            self.doCleanups()
            self.setUp()
        self.add({"kind": "leaf", "condition": happens("x"), "action": {"kind": "nothing"}}, position=0)
        self.says("hi", BOB, call("/App/probe", "ok", n=1))
        elsewhere = self.ended[-1].record
        for _ in range(28):
            self.happen("x")
        given = self.says("hello")
        self.assertEqual([one["record"] for one in records_in(given)], [elsewhere])
        self.assertEqual(str(given).count("You are Cy."), 1)  # which a step of its own writes

    def test_the_same_name_on_two_platforms_is_two_participants(self):
        other = {"platform": "other", "account": "ada"}
        self.says("the blue door is mine", other, call("/App/probe", "ok", n=1))
        self.many_records(memory.FOUND + 5, self.done("/App/chat/test:cy/1", OPERATOR))
        self.assertNotIn("blue door", str(self.says("which door")))
        self.assertIn("blue door", str(records_in(self.in_group("which door", other))))

    def test_a_node_that_the_model_adds_writes_the_records_of_another_place(self):
        self.says("the blue door is mine", ADA, call("/Agent/memory", "create", text="Ada has the blue door"))
        filler = self.done("/App/chat/test:cy/1", OPERATOR)
        self.many_records(memory.FOUND + 5, filler)
        for number in range(memory.FOUND + 5):
            self.do("/Agent/memory", "create", text=f"other {number}")
        writes = call("/Agent", "write_records", objects=[CHAT])
        self.add({"kind": "leaf", "condition": happens("a"), "action": {"kind": "wake", "before": [writes]}}, position=0)
        [written] = self.enters("probe", "a")
        self.assertEqual([one.get("text") for one in records_in([written])], ["Ada has the blue door", None])
        self.assertIn("the blue door is mine", written["text"])
        self.assertNotIn("blue door", str(self.enters("probe", "b")))  # where that node is not triggered
        self.assertEqual(len(self.do("/Agent/memory", "find", objects=[CHAT], kind="text")["records"]), 1)

    def test_what_the_agent_sent_by_itself_is_about_who_it_was_sent_to(self):
        self.clock_event(call("/App/chat", "send", participant=ADA, content={"text": "good morning"}))
        record = self.ended[-1].record
        self.assertEqual(self.content(record)["result"]["participants"], [ADA])
        self.many_records(memory.FOUND + 5, self.done("/App/chat/test:cy/1", OPERATOR))
        self.assertIn(record, [one["record"] for one in records_in(self.in_group("thanks"))])
        self.many_records(memory.FOUND + 5, self.done("/App/chat/test:cy/1", OPERATOR))
        self.assertNotIn(record, [one["record"] for one in records_in(self.in_group("hello", BOB))])

    def test_a_record_has_what_came_before_the_wake_is_over(self):
        asked, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.stand_in.answer = lambda _given, _stopped: (asked.set(), release.wait(20), Reply())[2]
        self.message("the blue door is mine")
        self.assertTrue(asked.wait(20))
        [wake] = self.go.wakes
        self.assertIsNone(self.content(wake.record)["result"])
        before = self.go
        self.open()
        self.w.begin()
        release.set()
        self.assertTrue(before.wait(wake, 20))
        kept = self.content(wake.record)
        self.assertEqual((kept["result"]["ended"], words(kept["came"][0]["read"]["content"])), ("interrupted", "the blue door is mine"))
        self.assertEqual((kept["came"][0]["event"]["kind"], len(kept["came"])), ("message", 1))
        self.assertNotIn("blue door", str(self.content("/Agent/blackboard")))

    def test_a_record_has_all_that_came_together(self):
        def each(me, _arguments):  # a node that writes what came, one after another
            page = context._Page(me)
            page.write("came", "\n".join(context._what_came(page, situation.item("signal that arrived", 1, path)) for path in (f"{CHAT}/1", CHAT)))
            return page.written()

        with mock.patch.dict(self.agents._natives, {"Agent.write_cause": each}):
            self.go_to("/App/chat")
            self.says("x" * 1500)
        came = self.content(self.ended[-1].record)["came"]
        self.assertEqual([one["object"] for one in came], [f"{CHAT}/1", CHAT])
        self.assertEqual((words(came[0]["read"]["content"]), words(came[1]["read"]["messages"][0]["content"])), ("x" * 1500,) * 2)

    def test_the_records_of_an_earlier_world(self):
        self.says("one", ADA, call("/App/chat", "send", participant=BOB, content={"text": "to Bob"}), call("/Agent/memory", "create", text="a note"))
        self.says("two", BOB)
        with self.w._changing():
            self.w._remove(self.w.resolve("/App/chat/test:bob/2"))
            for number in range(1, self.content("/Agent/memory")["records"] + 1):
                obj = self.w.resolve(f"/Agent/memory/{number}")
                own = self.w.content(obj)
                own = {name: value for name, value in own.items() if name not in ("participant", "came")}
                if own.get("result"):
                    own["result"] = {name: value for name, value in own["result"].items() if name != "participants"}
                self.w._change(obj, own)
        self.as_earlier()
        there = {name: self.content(f"/Agent/memory/{name}") for name in self.names("/Agent/memory")}
        self.assertEqual(self.do("/Agent/memory", "find", participant=ADA)["records"], [])  # nothing has asked yet
        self.enters("probe", "a", object="/App/probe")
        self.assertEqual({name: self.content(f"/Agent/memory/{name}") for name in there}, there)
        found = {who["account"]: [one["record"].rpartition("/")[2] for one in self.do("/Agent/memory", "find", participant=who)["records"]] for who in (ADA, BOB)}
        self.assertEqual(found, {"ada": ["2", "1"], "bob": ["2", "1"]})  # the third was about a message that is gone
        self.assertNotIn("unasked", self.content("/Agent/memory"))

    def test_the_objects_of_an_earlier_world_are_asked_some_at_a_time(self):
        self.says("one")
        self.many_records(2 * memory.LOOKED_AT, self.done(f"{CHAT}/1"))
        with mock.patch.object(memory, "LOOKED_AT", 1):
            self.many_records(1, self.done(CHAT))
            self.as_earlier()
            asked = []
            whole = memory.participant_of
            with mock.patch.object(memory, "participant_of", lambda me, path: asked.append(path) or whole(me, path)):
                left = []
                for _ in range(5):
                    self.do("/Agent/memory", "create", text="next")
                    left.append("unasked" in self.content("/Agent/memory"))
        self.assertEqual(left, [True, True, True, False, False])
        self.assertEqual(sorted(asked), sorted({"/App/probe", CHAT, f"{CHAT}/1"}))
        self.assertEqual(len(self.do("/Agent/memory", "find", participant=ADA, limit=100)["records"]), 100)


class AboutTests(ContextCase):
    """What each record is about is kept by the memory, so only those that are found are read."""

    def scanned(self, **asked):
        """The records about something, the latest first, found by looking at the content of every one."""
        about, found, creations = set(), [], [one for one in self.w.executions(object=self.w.resolve("/Agent/memory"), program="create")]
        wakes = {one.result: next(self.w.executions(one.cause.number - 1)).arguments["record"] for one in creations if getattr(one.cause, "program", None) == "wake"}
        for number in range(1, self.content("/Agent/memory")["records"] + 1):
            path, record = f"/Agent/memory/{number}", self.content(f"/Agent/memory/{number}")
            if "text" in record:
                holds = wakes.get(path) in about
            else:
                [cause], result = situation.came(record["situation"]), record["result"] or {}
                paths = [cause["object"], *(path for one in result.get("changed_by", ()) for how in ("created", "changed", "removed") for path in one.get(how, ()))]
                holds = cause["what"] == asked.get("cause") or any(
                    path == one or (path or "").startswith(one + "/") for path in paths for one in asked.get("objects", ()))
            if holds:
                about.add(path)
                found.insert(0, path)
        return found

    def lines(self):
        """The numbers of the records that there are lines for, wherever these are."""
        put_away = [one for one in self.w.executions(object=self.w.resolve("/Agent/memory"), program="record") if "lines" in one.arguments]
        text = "".join(piece for one in put_away for piece in one.arguments["lines"]) + self.content("/Agent/memory")["lines"]
        return {number for number, _ in memory._read_lines(text)} - {0}

    def written(self, do):
        """How many characters are written into the storages of the world by this."""
        count, text, record = [0], WorldStore._text, WorldStore.record

        def counted(content):
            count[0] += len(whole := text(content))
            return whole

        def recorded(store, *given):
            count[0] += len(given[5])  # the text
            return record(store, *given)

        with mock.patch.object(WorldStore, "_text", staticmethod(counted)), mock.patch.object(WorldStore, "record", recorded):
            do()
        return count[0]

    def test_as_much_is_written_for_a_record_however_many_there_are(self):
        counts = []
        for total in (3000, 13_000):
            self.many_records(total - self.content("/Agent/memory")["records"] - 1, self.done(f"{CHAT}/1", ADA))
            self.do("/Agent/memory", "create", text="the last before")  # by which all of these are put away
            self.assertEqual(self.content("/Agent/memory")["lines"], "")
            counts.append([self.written(lambda: self.do("/Agent/memory", "create", text="one more")) for _ in range(3)])
            self.assertEqual(len(self.lines()), total + 3)
        for few, many in zip(*counts):
            self.assertLess(abs(many - few), 20)  # a number has a digit more
        self.assertLess(max(counts[1]), 3000)

    def test_lines_are_put_away_and_found_there(self):
        """Also when the result of a record comes after its line was put away, and a line is longer than one text of a record can be."""
        with mock.patch.object(memory, "LOOKED_AT", 3):
            self.says("hi", ADA, call("/Agent/memory", "create", text="of Ada"))
            asked, release = threading.Event(), threading.Event()
            self.addCleanup(release.set)

            def answer(_given, _stopped):
                asked.set()
                release.wait(20)
                if not calls_in(_given):
                    return Reply([call("/App/probe", "make", name="x" * 200 + str(number)) for number in range(120)])
                return Reply()

            self.stand_in.answer = answer
            self.happen("a", "/App/chat")
            self.assertTrue(asked.wait(20))
            [wake] = self.go.wakes
            for number in range(7):
                self.do("/Agent/memory", "create", text=f"other {number}")
            self.assertGreater(self.content("/Agent/memory")["first"], int(wake.record.rpartition("/")[2]))
            release.set()
            self.settled()
            for number in range(3):
                self.do("/Agent/memory", "create", text=f"after {number}")
            self.assertNotIn("xxx", self.content("/Agent/memory")["lines"])
            made = f"/App/probe/{'x' * 200}119"
            for asked_for in ({"objects": [made]}, {"objects": [CHAT]}, {"objects": ["/App/chat"]}):
                self.assertEqual(self.find(**asked_for), self.scanned(**asked_for))
            self.assertEqual(self.find(objects=[made]), [wake.record])
            self.assertEqual(self.find(participant=ADA), ["/Agent/memory/2", "/Agent/memory/1"])
            self.assertEqual(self.find(objects=[CHAT], kind="text", before=9), ["/Agent/memory/2"])
            self.assertEqual(len(self.lines()), self.content("/Agent/memory")["records"])

    def test_lines_that_are_not_there_any_more_are_made_of_the_records(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"))
        for some in range(3):
            self.many_records(memory.LOOKED_AT, RecordTests.OTHER)
            self.do("/Agent/memory", "create", text=f"note {some}")
        own, still = self.content("/Agent/memory"), {number: self.content(f"/Agent/memory/{number}") for number in (1, 2, 300)}
        self.assertGreaterEqual(own["put_away"], 3)
        expected = self.find(objects=[CHAT])
        self.assertEqual(expected, ["/Agent/memory/2", "/Agent/memory/1"])
        for which in (slice(None), slice(0, 1), slice(1, 2), slice(-1, None)):  # all of them, the first, one between others, the last
            with self.subTest(which):
                rows = [one for one in self.w.executions(object=self.w.resolve("/Agent/memory"), program="record") if "lines" in one.arguments]
                begins = max(place for place, one in enumerate(rows) if one.arguments["first"] == 1)  # those before were made anew
                gone = [(one.number,) for one in rows[begins:][which]]
                if which == slice(None):  # and which wake created a record is not in the executions either
                    gone += [(one.number,) for one in self.w.executions(object=self.w.resolve("/Agent/memory"), program="create")]
                with self.w._own._lock:
                    self.w._own._db.executemany("DELETE FROM executions WHERE number = ?", gone)
                before = self.last()
                self.assertEqual([one["record"] for one in self.w.given_by("/Agent/memory", "find", {"objects": [CHAT]})["records"]], expected)  # and changes nothing
                self.assertEqual(self.last(), before)
                for made_anew in (True, False):
                    before = self.last()
                    self.assertEqual(self.find(objects=[CHAT]), expected)
                    self.assertEqual(self.reads(before) > 600, made_anew)
        self.assertEqual({number: self.content(f"/Agent/memory/{number}") for number in still}, still)

    def test_one_text_becomes_lines_that_give_the_same(self):
        self.says("I like tea", ADA, call("/Agent/memory", "create", text="Ada likes tea"), call("/App/chat", "send", participant=ADA, content={"text": "so do I"}))
        self.says("hi", BOB, call("/App/probe", "ok", n=1))
        self.many_records(300, RecordTests.OTHER)
        self.many_records(300, self.done(f"{CHAT}/1", ADA))
        self.as_earlier(self.content("/Agent/memory")["lines"])
        asks = ({"objects": [CHAT]}, {"participant": ADA, "acted": True}, {"kind": "text"}, {"acted": True, "without": {"participant": ADA}}, {"participant": BOB},
                {"cause": "external event chat/message", "before": 400})
        before, there = [self.find(**asked) for asked in asks], {number: self.content(f"/Agent/memory/{number}") for number in (1, 2, 3, 500)}
        self.assertEqual(list(map(len, before)), [100, 100, 1, 1, 1, 99])
        read = self.last()
        self.enters("probe", "z")
        self.assertLess(self.reads(read), 100)
        self.assertNotIn("index", self.content("/Agent/memory"))
        self.assertGreater(self.content("/Agent/memory")["first"], 600)
        last = self.content("/Agent/memory")["records"]
        after = [[path for path in self.find(**asked) if int(path.rpartition("/")[2]) < last] for asked in asks]
        self.assertEqual(after, before)
        self.assertEqual({number: self.content(f"/Agent/memory/{number}") for number in there}, there)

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
        self.assertLess(self.reads(before), 20)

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
        expected = ["/Agent/memory/2", "/Agent/memory/1"]
        self.as_earlier()
        self.assertEqual(self.w.given_by("/Agent/memory", "find", {"objects": [CHAT]})["records"][0]["record"], expected[0])  # also for one that only reads
        self.assertNotIn("lines", self.content("/Agent/memory"))
        expected = [self.ended[-1].record, *expected]  # what was said to Bob is not about Ada, but was not long ago
        for looked_at_all in (True, False):
            before = self.last()
            given = self.says("me again", ADA, call("/App/probe", "ok", n=1))
            self.assertEqual([one["record"] for one in records_in(given)], expected)
            self.assertEqual(self.reads(before) > 500, looked_at_all)
            expected = [self.ended[-1].record, *expected]
        self.assertEqual(len(self.lines()), self.content("/Agent/memory")["records"])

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
        self.assertEqual(len(self.lines()), self.content("/Agent/memory")["records"])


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
        self.assertEqual((self.content(f"{wake.grown[0]}/2")["action"]["kind"], result["said"]), ("wake", True))
        self.assertNotIn("Hello Ada!", str(result))
        self.assertIsNotNone(self.enters("chat", "message", participant=ADA, content={"text": "are you there"}))

    def test_nothing_at_all(self):
        self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        wake = self.ended[-1]
        self.assertEqual((self.content(f"{wake.grown[0]}/2")["action"]["kind"], self.content(wake.record)["result"]["said"]), ("wake", False))
        self.assertIsNotNone(self.enters("chat", "message", participant=ADA, content={"text": "again"}))

    def test_what_a_node_does_by_what_is_recorded(self):
        last = SimpleNamespace(path=LAST, action={"kind": "wake", "before": []})
        made = {"path": "/p", "program": "make", "changed": ["/p"]}
        rested = {"calls": [], "failed": 0, "changed_by": [], "ended": DONE}
        for said, calls, results, kind in (
                (False, [], [], "nothing"), (False, [], [rested | {"changed_by": [made]}], "nothing"), (False, [], [rested | {"changed_by": [made], "ended": "stopped"}], "nothing"),
                (False, [], [{"calls": [], "failed": 0, "changed_by": [made], "returned": "success"}], "nothing"),
                (True, [], [], "wake"), (True, [], [rested], "nothing"), (True, [], [rested, rested | {"changed_by": [made]}], "wake"),
                (False, [{"own_tool": "read"}], [rested], "nothing"), (False, [{"own_tool": "edit", "failed": "no"}], [rested], "wake"),
                (False, [{"own_tool": "read"}], [rested | {"changed_by": [made]}], "wake"),
                (False, [{"path": "/p"}], [], "wake"), (False, [{"path": "/p"}], [rested, rested | {"changed_by": [made]}], "wake"),
                # Only what was since the model changed an object, or a wake was in vain, counts.
                (False, [{"path": "/p"}], [rested | {"changed_by": [made]}, rested], "nothing"), (True, [], [rested | {"failed": 1}, rested], "nothing"),
                (False, [{"path": "/p"}], [rested, rested | {"ended": "stopped"}], "wake"),
                (False, [{"path": "/p"}], [rested, {"calls": [], "failed": 0, "changed_by": [made], "returned": "success"}], "wake")):  # another node changes it
            # `kind` is for a clock event. Without a call the signal of an object that was there is enough, with a text or without; whatever is in an object is more than was there this once.
            for condition, kind in ((judged("clock event"), kind), (judged("signal that arrived", "/App/terminal"), kind if calls else "nothing"),
                                    ([{"item": {"what": "external event chat/message", "in": "/App/chat/test:ada"}, "direction": "not below", "threshold": 0}], kind if calls or said else "wake")):
                with self.subTest(said=said, calls=calls, results=results, condition=condition):
                    points = [SimpleNamespace(by={FIRST: did(result)}) for result in results]
                    wake = SimpleNamespace(ended=DONE, changed=[], calls=[one for one in calls if "own_tool" not in one], made=calls, said=said)
                    self.assertEqual(growth.action_after(self.w, wake, last, points, condition)["kind"], kind)


if __name__ == "__main__":
    unittest.main()
