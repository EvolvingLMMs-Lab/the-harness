"""Ways of acting without the model: kept from uses of the model settled 爽, found again only in exactly
the same situation, retired when a replay is settled 不爽.

The situations are read from the records of a real `SharedSubstrate` with one generic object (`Box`).
No model is involved: a test says how a use of the model, or a replay, was settled.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

import harness_agent.memory.learned_ways as learned_ways
from harness_agent.memory.learned_ways import (
    NOT_SHUANG,
    PENDING,
    SHUANG,
    LearnedWays,
    Situation,
    WayAction,
    situation_of,
)
from harness_agent.places.world_substrate import SharedSubstrate, WorldEvent, WorldObjectSpec, WorldReceipt

AGENT = "agent:a"


class Box:
    """A generic object that shows one value, which `set` changes."""

    def __init__(self, oid: str) -> None:
        self.oid, self.value = oid, "plain"

    def spec(self) -> WorldObjectSpec:
        return WorldObjectSpec(self.oid, "box", 2, 0, 1)

    def view(self, actor_id: str) -> dict[str, Any]:
        return {"value": self.value}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        self.value = args.get("value", self.value)
        return WorldReceipt(True, self.oid, action, action, "", 1.0)


class WaysCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sub = SharedSubstrate(self.root / "world")
        self.boxes = {oid: Box(oid) for oid in ("box:1", "box:2")}
        for box in self.boxes.values():
            self.sub.register_object(box)
        self.bursts = 0
        self.ways = self.open()

    def open(self, agent: str = AGENT, where: str = "a") -> LearnedWays:
        return LearnedWays(self.root / where, agent, clock=lambda: 5.0)

    def situation(self, thing: str = "box:1", kind: str = "object.exogenous", action: str = "",
                  look: str = "plain", ref: str = "x") -> Situation:
        """Something is recorded at a thing, and a burst of the agent set off by it looks at the thing."""
        self.bursts += 1
        self.boxes[thing].value = look
        trigger = self.sub.emit_event(WorldEvent(
            0, 1.0, kind, "", thing, action=action, outcome_key=f"item:{self.bursts}", prev_state_key=f"own:{self.bursts}",
            caused_by={"kind": "exogenous", "ref_id": f"{ref}{self.bursts}"}, payload={"n": self.bursts}))
        self.sub.invoke_object(AGENT, thing, "look", caused_by={"kind": "wake", "ref_id": f"w{self.bursts}"})
        return situation_of(AGENT, trigger, self.sub.events_since(trigger.seq)[0])


ACTIONS = (
    WayAction("box:1", "set", {"value": "x", "deep": {"list": [1, None, "二"]}}, ("ref:b", "ref:a")),
    WayAction("box:2", "set", {}, ()),
    WayAction("box:1", "look"),
)


class LookupTests(WaysCase):
    def test_a_thing_that_was_shuang_once_is_handled_the_second_time_without_the_model(self) -> None:
        self.assertIsNone(self.ways.lookup(self.situation()))
        stored = self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        events = len(self.sub.events_since())
        found = self.ways.lookup(self.situation())  # another record of the same kind, in another burst
        self.assertEqual(found, stored)
        self.assertEqual((found.thought_id, found.actions, found.active), ("t1", ACTIONS, True))
        self.assertEqual(len(self.sub.events_since()), events + 2)  # the arrival and the look; nothing was performed

    def test_a_situation_that_differs_in_any_one_part_is_not_matched(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        for differs in ({"thing": "box:2"}, {"kind": "object.structure"}, {"action": "drop"}, {"look": "Plain"}):
            with self.subTest(differs):
                self.assertIsNone(self.ways.lookup(self.situation(**differs)))
        self.assertIsNotNone(self.ways.lookup(self.situation()))

    def test_the_situation_is_read_from_the_generic_fields_of_the_two_records(self) -> None:
        trigger = WorldEvent(1, 1.0, "object.invoked", "agent:b", "box:2", action="drop", prev_state_key="not a look")
        first = WorldEvent(2, 1.0, "object.invoked", AGENT, "box:1", action="look", prev_state_key="as seen", outcome_key="o")
        self.assertEqual(situation_of(AGENT, trigger, first), Situation("box:1", "object.invoked:drop", "as seen"))
        with self.assertRaises(ValueError):
            situation_of("agent:b", trigger, first)
        with self.assertRaises(ValueError):
            situation_of(AGENT, first, trigger)
        with self.assertRaises(ValueError):  # set off by a later record
            situation_of(AGENT, WorldEvent(3, 1.0, "object.exogenous", "", "box:1"), first)
        with self.assertRaises(ValueError):  # not an action
            situation_of(AGENT, trigger, WorldEvent(2, 1.0, "object.exogenous", AGENT, "box:1", prev_state_key="own"))
        with self.assertRaises(ValueError):  # the look is not known
            situation_of(AGENT, trigger, WorldEvent(2, 1.0, "object.invoked", AGENT, "box:1", action="look"))

    def test_what_is_found_can_be_changed_without_changing_what_is_stored(self) -> None:
        args = {"value": ["x"]}
        action = WayAction("box:1", "set", args)
        args["value"].append("y")
        self.ways.store("t1", SHUANG, self.situation(), [action])
        self.ways.lookup(self.situation()).actions[0].args["value"].append("z")
        self.assertEqual(self.ways.lookup(self.situation()).actions[0].args, {"value": ["x"]})


class StoreTests(WaysCase):
    def test_a_way_is_not_stored_for_a_use_that_is_pending_or_not_shuang(self) -> None:
        for state in (PENDING, NOT_SHUANG):
            with self.subTest(state):
                self.assertIsNone(self.ways.store("t1", state, self.situation(), ACTIONS))
                self.assertIsNone(self.ways.lookup(self.situation()))
                self.assertEqual(self.ways.ways(), [])
        with self.assertRaises(ValueError):
            self.ways.store("t1", "good", self.situation(), ACTIONS)
        self.assertIsNotNone(self.ways.store("t1", SHUANG, self.situation(), ACTIONS))  # settled 爽 in the end

    def test_a_situation_has_one_active_way_and_a_use_leaves_one_way(self) -> None:
        first = self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.assertEqual(self.ways.store("t1", SHUANG, self.situation(), ACTIONS), first)
        self.assertIsNone(self.ways.store("t2", SHUANG, self.situation(), ACTIONS[:1]))
        self.assertEqual(self.ways.ways(), [first])
        with self.assertRaises(ValueError):
            self.ways.store("t1", SHUANG, self.situation(), ACTIONS[:1])
        with self.assertRaises(ValueError):
            self.ways.store("t3", SHUANG, self.situation(look="other"), [])


class RetireTests(WaysCase):
    def test_a_replay_settled_not_shuang_retires_the_way_and_the_situation_needs_thought_again(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        for state in (PENDING, SHUANG):
            self.assertFalse(self.ways.replay_settled("t1", "w8", state))
            self.assertIsNotNone(self.ways.lookup(self.situation()))
        self.assertTrue(self.ways.replay_settled("t1", "w9", NOT_SHUANG))
        self.assertIsNone(self.ways.lookup(self.situation()))
        self.assertEqual([(w.active, w.retired_by) for w in self.ways.ways()], [(False, "w9")])
        # Telling again of the use it came from does not bring it back.
        self.assertFalse(self.ways.store("t1", SHUANG, self.situation(), ACTIONS).active)
        self.assertIsNone(self.ways.lookup(self.situation()))

    def test_after_a_retirement_the_next_use_settled_shuang_leaves_a_new_way(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.ways.store("t2", SHUANG, self.situation(), ACTIONS[:1])
        # An earlier replay of the retired way, settled only now, says nothing about the new one.
        self.assertFalse(self.ways.replay_settled("t1", "w8", NOT_SHUANG))
        self.assertEqual(self.ways.lookup(self.situation()).actions, ACTIONS[:1])
        self.assertEqual([w.retired_by for w in self.ways.ways()], ["w9", ""])

    def test_a_retirement_leaves_no_rule_about_the_thing(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.store("t2", SHUANG, self.situation(look="other"), ACTIONS)
        self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertIsNotNone(self.ways.lookup(self.situation(look="other")))
        self.assertIsNotNone(self.ways.store("t3", SHUANG, self.situation(look="third"), ACTIONS))
        doc = json.loads((self.root / "a" / "ways.json").read_text("utf-8"))
        self.assertEqual(set(doc), {"schema", "agent", "seq", "ways"})
        self.assertEqual({key for way in doc["ways"] for key in way}, {"thought_id", "situation", "actions", "retired_by"})


class PersistenceTests(WaysCase):
    def test_the_store_survives_a_restart(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.store("t2", SHUANG, self.situation(look="other"), ACTIONS)
        self.ways.replay_settled("t2", "w9", NOT_SHUANG)
        again = self.open()
        self.assertEqual(again.ways(), self.ways.ways())
        self.assertEqual(again.lookup(self.situation()).actions, ACTIONS)
        self.assertIsNone(again.lookup(self.situation(look="other")))

    def test_the_log_gets_one_row_per_change_and_is_only_appended_to(self) -> None:
        log = self.root / "a" / "ways_log.jsonl"
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        before = log.read_bytes()
        self.ways.store("t2", PENDING, self.situation(look="other"), ACTIONS)
        self.ways.replay_settled("t1", "w8", SHUANG)
        self.assertEqual(log.read_bytes(), before)
        self.open().replay_settled("t1", "w9", NOT_SHUANG)
        self.assertTrue(log.read_bytes().startswith(before))
        stored, retired = map(json.loads, log.read_text("utf-8").splitlines())
        self.assertEqual((stored["seq"], stored["op"], stored["way"]["thought_id"]), (1, "stored", "t1"))
        self.assertEqual(retired, {"seq": 2, "ts": 5.0, "agent": AGENT, "op": "retired", "thought_id": "t1", "burst": "w9"})

    def test_a_stop_between_the_log_and_the_state_loses_nothing(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with mock.patch.object(learned_ways, "atomic_write", side_effect=OSError), self.assertRaises(OSError):
            self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertIsNone(self.open().lookup(self.situation()))
        self.assertEqual(json.loads((self.root / "a" / "ways.json").read_text("utf-8"))["seq"], 2)

    def test_a_row_cut_off_while_it_was_written_never_happened(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with open(self.root / "a" / "ways_log.jsonl", "ab") as fh:
            fh.write(b'{"seq":2,"op":"reti')
        again = self.open()
        self.assertIsNotNone(again.lookup(self.situation()))
        again.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertEqual(self.open().ways(), again.ways())

    def test_the_stores_of_two_agents_are_independent(self) -> None:
        other = self.open("agent:b", "b")
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.assertIsNone(other.lookup(self.situation()))
        other.store("t1", SHUANG, self.situation(), ACTIONS[:1])
        self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertEqual(self.open("agent:b", "b").lookup(self.situation()).actions, ACTIONS[:1])
        with self.assertRaises(ValueError):
            self.open("agent:b", "a")


if __name__ == "__main__":
    unittest.main()
