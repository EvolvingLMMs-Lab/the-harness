"""Bytes in what the Agent does and in what comes to it (harness_agent.agent): its own content is JSON, and says how many there are. A stand-in takes the place of the model."""

from __future__ import annotations

import base64
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.agent import Reply, situation
from harness_agent.app import COMPONENTS
from harness_agent.app.component import Component, having, native, only
from harness_agent.world.programs import shortened, sizes_for_bytes
from test_world_agent_own_doings import OwnCase
from test_world_agent_tick import ADA, PROBE, StandIn
from test_world_agent_wake import call, calls_in, cause_in, part

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 12  # longer than what the record of an execution keeps of it
SIZE = f"[{len(PNG)} bytes]"
GIVEN = {"$bytes": base64.b64encode(PNG).decode("ascii")}  # as the model writes it
CREATE = call("/Agent", "create", name="a.png", content={"data": GIVEN})
CAMERA = Component("camera", lambda app: having(receive=(native("camera.receive"), only(app))), "receive",
                   {"camera.receive": lambda me, value: {"kind": value["kind"], "object": None, "picture": PNG}})


class BytesCase(OwnCase):
    COMPONENTS = (*COMPONENTS, PROBE, CAMERA)

    def setUp(self):
        super().setUp()
        self.ended.clear()

    def message(self, text="hi"):
        self.event("chat", "message", participant=ADA, content={"text": text})

    def goes_on(self):
        """A message wakes the model, and that wake goes on until what is given is set. Its tick is over, so the next one is walked in the thread that brings it about."""
        there, over = threading.Event(), threading.Event()
        self.addCleanup(over.set)

        def answer(_given, _stopped):
            if not there.is_set():
                there.set()
                over.wait(20)
            return Reply()

        self.stand_in.answer = answer
        self.message()
        self.assertTrue(there.wait(20))
        return over

    def while_it_goes_on(self, *calls, then):
        """A wake makes these calls, and before it ends this follows. Gives what came of the calls."""
        over = self.goes_on()
        made = [self.stand_in.call(one) for one in calls]
        then()
        over.set()
        self.settled()
        return made

    def all_ended(self):
        self.assertEqual([tick.number for tick in self.ticks() if tick.ended is None], [])


class InProgressTests(BytesCase):
    def test_a_message_while_a_wake_goes_on_that_wrote_bytes(self):
        made = self.while_it_goes_on(CREATE, call("/a.png", "read"), then=lambda: self.message("again"))
        self.assertEqual((made[0]["result"], (self.work / "a.png").read_bytes()), ("/a.png", PNG))
        self.assertEqual(made[1]["content"][0]["data"], GIVEN["$bytes"])  # what it read it has whole
        self.all_ended()
        [given] = [one for one in self.stand_in.asked if "/App/chat/test:ada/2" in cause_in(one)]
        said = json.loads(part(given, "Other wakes of /Agent").partition("its calls until now: ")[2])
        self.assertEqual(said, [call("/Agent", "create", name="a.png", content={"data": SIZE}) | {"created": ["/a.png"]}, call("/a.png", "read")])
        self.assertNotIn(GIVEN["$bytes"][:100], str(given))

    def test_a_signal_while_a_wake_goes_on_that_wrote_bytes(self):
        before = self.last()
        self.while_it_goes_on(CREATE, then=lambda: None)
        self.all_ended()
        self.assertIn((situation.OWN, "/a.png"), self.came_since(before))

    def test_a_wake_that_waits_for_its_turn(self):
        """What is kept for it was written while the other went on, and its own tick is over."""
        ask, turn = StandIn.__call__, threading.Event()
        self.addCleanup(turn.set)

        def in_turn(stand_in, given, *, on_begin, call):
            if stand_in.asked:
                call.waits()
                turn.wait(20)
            return ask(stand_in, given, on_begin=on_begin, call=call)

        def then():
            self.message("again")
            self.queued = self.content("/Agent")["queued"], str(self.content("/Agent")["contexts"][str(self.go.wakes[-1].execution.number)])
            turn.set()

        self.stand_in.asked.clear()
        with mock.patch.object(StandIn, "__call__", in_turn):
            self.while_it_goes_on(CREATE, then=then)
        self.all_ended()
        numbers, kept = self.queued
        self.assertEqual((len(numbers), SIZE in kept, len(self.stand_in.asked)), (1, True, 2))


class PermissionTests(BytesCase):
    def test_the_agent_changes_who_may_call_the_programs_of_a_file_that_it_created(self):
        def let(may):
            return call("/a.png", "change_permissions", permissions={"write": {"*": may}})

        self.while_it_goes_on(CREATE, let(False), then=lambda: None)
        self.assertEqual(self.content("/a.png")["permissions"], {"*": {"*": True}, "change_permissions": {self.agent.id: True}, "write": {"*": False}})


class RecordTests(BytesCase):
    def is_recorded(self, record):
        """The call is in the record of the trigger, and the program of the memory gives it."""
        self.assertEqual(self.w.given_by("/Agent/memory", "read", {"record": record}), self.w.given_by(record, "read", {}))
        first = self.content(record)["result"]["calls"][0]
        self.assertEqual((first["path"], first["program"], first["result"]), ("/Agent", "create", "/a.png"))
        self.assertEqual(first["arguments"], shortened(CREATE["arguments"]))

    def test_after_the_wake_and_after_the_world_was_closed(self):
        self.while_it_goes_on(CREATE, call("/a.png", "read"), then=lambda: self.message("again"))
        self.all_ended()
        first, second = sorted(self.ended, key=lambda wake: wake.execution.number)
        shown = self.content(first.record), self.content(second.record), self.content("/Agent")
        for _ in range(2):
            self.is_recorded(first.record)
            [read] = [one for one in self.content(first.record)["result"]["calls"] if one["path"] == "/a.png"]
            self.assertEqual((read["content"][0]["type"], read["content"][0]["size"]), ("resource_link", len(PNG)))
            self.assertEqual((self.content(first.record), self.content(second.record), self.content("/Agent")), shown)
            self.assertEqual((self.work / "a.png").read_bytes(), PNG)
            [made] = [one for one in self.w.executions(object=self.agent, program="create")]
            self.assertEqual(sizes_for_bytes(made.arguments), {"name": "a.png", "content": {"data": SIZE}})
            self.open()

    def test_a_wake_that_was_going_on_when_the_world_was_closed(self):
        over = self.goes_on()
        self.stand_in.call(CREATE)
        [wake] = self.go.wakes
        self.message("again")
        self.all_ended()
        self.go.close()
        over.set()
        self.go.wait(wake, 20)
        self.open()
        self.w.begin()
        self.settled()
        self.assertEqual(self.content(wake.record)["result"]["ended"], "interrupted")
        self.is_recorded(wake.record)

    def test_what_the_model_did_by_a_tool_of_its_own(self):
        """An external agent says it in JSON, bytes as it writes them."""
        entry = {"own_tool": "edit", "title": "write", "paths": ["b.bin"], "result": "done", "input": {"data": {"$bytes": "AAH/"}}}
        self.while_it_goes_on(CREATE, then=lambda: (self.stand_in.call.did(entry), self.message("again")))
        self.all_ended()
        first = min(self.ended, key=lambda wake: wake.execution.number)
        self.assertEqual(self.content(first.record)["result"]["calls"][1], entry)


class EventTests(BytesCase):
    def test_an_event_of_which_the_app_gave_bytes(self):
        self.stand_in.answer = lambda given, _stopped: Reply()
        self.event("camera", "taken")
        self.settled()
        self.all_ended()
        given = self.stand_in.asked[-1]
        self.assertIn(f'"picture": "{SIZE}"', cause_in(given))
        [came] = self.content(self.ended[-1].record)["came"]
        self.assertEqual(came["event"]["picture"], SIZE)


class SizeTests(unittest.TestCase):
    def test_whole_and_as_a_record_keeps_them(self):
        for value in (b"", b"plain", PNG, b"four... [3 bytes]", PNG * 100):
            for kept in (value, shortened(value)):
                self.assertEqual(sizes_for_bytes({"a": [kept, "text", 1]}), {"a": [f"[{len(value)} bytes]", "text", 1]})

    def test_what_was_cut_before_says_how_long_the_whole_is(self):
        for value in ("x" * 4108, b"x" * 4108, "four... [3 characters]" + "x" * 4000):
            once = shortened(value)
            self.assertEqual(once[2000:], f"... [{len(value)} characters]" if isinstance(value, str) else f"... [{len(value)} bytes]".encode())
            self.assertEqual(shortened([once, {"a": once}]), [once, {"a": once}])
            least = shortened([*["y" * 2000] * 9, "y" * 1500, once])[-1]  # little is left for it
            self.assertLess(len(least), 600)
            self.assertEqual(least[-22:].count(once[2000:][-10:]), 1)
        ending = "x" * 3000 + "... [3 characters]"  # its own words: nothing that long is cut to that
        self.assertTrue(shortened(ending).endswith(f"... [{len(ending)} characters]"))


if __name__ == "__main__":
    unittest.main()
