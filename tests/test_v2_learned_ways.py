"""Ways of acting without the model: kept from uses of the model settled 爽, found again only in exactly
the same situation, retired when a replay is settled 不爽.

The situations are read from the records of a real `SharedSubstrate` with one generic object (`Box`).
No model is involved: a test says how a use of the model, or a replay, was settled.
"""

from __future__ import annotations

import errno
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
        ways = LearnedWays(self.root / where, agent, clock=lambda: 5.0)
        self.addCleanup(ways.close)
        return ways

    def reopen(self) -> LearnedWays:
        self.ways.close()
        self.ways = self.open()
        return self.ways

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

    def test_a_record_does_not_set_itself_off(self) -> None:
        action = WorldEvent(2, 1.0, "object.invoked", AGENT, "box:1", action="look", prev_state_key="as seen", outcome_key="o")
        with self.assertRaises(ValueError):
            situation_of(AGENT, action, action)

    def test_the_look_is_compared_exactly_case_included(self) -> None:
        self.ways.store("t1", SHUANG, Situation("box:1", "object.exogenous", "As seen 1"), ACTIONS)
        for ways in (self.ways, self.reopen()):
            for look in ("as seen 1", "AS SEEN 1", "As  seen 1", "As seen", "As seen 10"):
                with self.subTest(look):
                    self.assertIsNone(ways.lookup(Situation("box:1", "object.exogenous", look)))
            self.assertEqual(ways.lookup(Situation("box:1", "object.exogenous", "As seen 1")).thought_id, "t1")

    def test_what_is_found_can_be_changed_without_changing_what_is_stored(self) -> None:
        args = {"value": ["x"]}
        action = WayAction("box:1", "set", args)
        args["value"].append("y")
        self.ways.store("t1", SHUANG, self.situation(), [action])
        self.ways.lookup(self.situation()).actions[0].args["value"].append("z")
        self.assertEqual(self.ways.lookup(self.situation()).actions[0].args, {"value": ["x"]})


    def test_what_store_and_ways_return_can_be_changed_without_changing_what_is_stored(self) -> None:
        action = WayAction("box:1", "set", {"value": ["x"]})
        self.ways.store("t1", SHUANG, self.situation(), [action]).actions[0].args["value"].append("new")
        self.ways.store("t1", SHUANG, self.situation(), [action]).actions[0].args["value"].append("told again")
        listed = self.ways.ways()
        listed[0].actions[0].args["value"].append("listed")
        listed.clear()
        action.args["value"].append("given")
        self.assertEqual([way.actions[0].args for way in self.ways.ways()], [{"value": ["x"]}])
        self.assertEqual(self.ways.lookup(self.situation()).actions[0].args, {"value": ["x"]})


class StoreTests(WaysCase):
    def test_references_are_kept_exactly_and_in_order(self) -> None:
        refs = ("ref:b", "Ref:A", "ref:a", "ref:b")
        returned = self.ways.store("t1", SHUANG, self.situation(), [WayAction("box:1", "set", {}, refs)])
        doc = json.loads((self.root / "a" / "ways.json").read_text("utf-8"))
        self.assertEqual(doc["ways"][0]["actions"][0]["target_ids"], ["ref:b", "Ref:A", "ref:a", "ref:b"])
        found = self.ways.lookup(self.situation())
        for way in (returned, found, *self.ways.ways(), self.reopen().lookup(self.situation())):
            self.assertEqual(way.actions[0].target_ids, ("ref:b", "Ref:A", "ref:a", "ref:b"))

    def test_references_given_as_a_generator_are_kept(self) -> None:
        action = WayAction("box:1", "set", {}, (ref for ref in ("ref:b", "ref:a")))
        self.assertEqual(action.target_ids, ("ref:b", "ref:a"))
        with self.assertRaises(ValueError):
            WayAction("box:1", "set", {}, (ref for ref in ("ref:b", "")))

    def test_a_surrogate_character_is_refused_before_anything_is_written(self) -> None:
        for args in ({"value": "\ud800"}, {"\udfff": 1}, {"deep": [{"value": "a\ud83d"}]}):
            with self.subTest(args), self.assertRaisesRegex(ValueError, "WayAction.args holds a surrogate"):
                WayAction("box:1", "set", args)
        with self.assertRaisesRegex(ValueError, "target_ids entries holds a surrogate"):
            WayAction("box:1", "set", {}, ("ref:\ud800",))
        with self.assertRaisesRegex(ValueError, "thought_id holds a surrogate"):
            self.ways.store("t\ud800", SHUANG, self.situation(), ACTIONS)
        changed = WayAction("box:1", "set", {"value": "x"})
        changed.args["value"] = "\ud800"  # after it was accepted
        with self.assertRaises(ValueError):
            self.ways.store("t1", SHUANG, self.situation(), [changed])
        self.assertFalse((self.root / "a" / "ways_log.jsonl").exists())
        self.assertIsNotNone(self.ways.store("t1", SHUANG, self.situation(), [WayAction("box:1", "set", {"value": "二😀"})]))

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


    def test_nothing_is_skipped_however_many_ways_were_retired_for_the_thing(self) -> None:
        for n in range(30):
            for look in ("plain", "other"):
                thought = f"t{n}:{look}"
                with self.subTest(thought):
                    self.assertIsNotNone(self.ways.store(thought, SHUANG, self.situation(look=look), ACTIONS))
                    self.assertEqual(self.ways.lookup(self.situation(look=look)).thought_id, thought)
                    self.assertTrue(self.ways.replay_settled(thought, f"w:{thought}", NOT_SHUANG))
        self.reopen().store("last", SHUANG, self.situation(), ACTIONS)
        self.assertEqual(self.ways.lookup(self.situation()).thought_id, "last")


class HalfWritten:
    """The log on a disk that fills up in the middle of a row."""

    def __init__(self, path: Path, mode: str) -> None:
        self.fh = open(path, mode)

    def __enter__(self) -> HalfWritten:
        return self

    def __exit__(self, *exc: object) -> None:
        self.fh.close()

    def write(self, data: bytes) -> None:
        self.fh.write(data[: len(data) // 2])
        raise OSError(errno.ENOSPC, "No space left on device")


class PersistenceTests(WaysCase):
    def log_rows(self) -> list[tuple[int, str]]:
        rows = map(json.loads, (self.root / "a" / "ways_log.jsonl").read_text("utf-8").splitlines())
        return [(row["seq"], row["op"]) for row in rows]

    def assert_refuses_every_change(self) -> None:
        log = self.root / "a" / "ways_log.jsonl"
        before = log.read_bytes()
        with self.assertRaises(RuntimeError):
            self.ways.store("t3", SHUANG, self.situation(look="third"), ACTIONS)
        with self.assertRaises(RuntimeError):
            self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertEqual(log.read_bytes(), before)

    def test_after_a_failed_sync_the_store_takes_no_change_until_it_is_opened_again(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with mock.patch.object(learned_ways.os, "fsync", side_effect=OSError(errno.EIO, "sync")), self.assertRaises(OSError):
            self.ways.store("t2", SHUANG, self.situation(look="other"), ACTIONS)
        self.assert_refuses_every_change()
        self.assertEqual([way.thought_id for way in self.ways.ways()], ["t1"])
        # The whole row is there, so the change is.
        self.assertEqual(self.reopen().lookup(self.situation(look="other")).thought_id, "t2")
        self.ways.store("t3", SHUANG, self.situation(look="third"), ACTIONS)
        self.assertEqual(self.log_rows(), [(1, "stored"), (2, "stored"), (3, "stored")])

    def test_after_a_half_written_row_the_store_takes_no_change_and_can_be_opened_again(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with mock.patch.object(learned_ways, "open", HalfWritten, create=True), self.assertRaises(OSError):
            self.ways.store("t2", SHUANG, self.situation(look="other"), ACTIONS)
        self.assert_refuses_every_change()
        self.assertIsNone(self.reopen().lookup(self.situation(look="other")))  # that change never happened
        self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertEqual(self.log_rows(), [(1, "stored"), (2, "retired")])
        self.assertEqual([way.retired_by for way in self.reopen().ways()], ["w9"])

    def test_a_directory_has_one_open_store_at_a_time(self) -> None:
        with self.assertRaises(BlockingIOError):
            self.open()
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with self.assertRaises(BlockingIOError):  # still held after a change
            self.open()
        closed = self.ways
        self.assertEqual(self.reopen().lookup(self.situation()).thought_id, "t1")
        with self.assertRaises(RuntimeError):
            closed.replay_settled("t1", "w9", NOT_SHUANG)
        closed.close()  # again: gives up nothing of the store opened since
        with self.assertRaises(BlockingIOError):
            self.open()

    def test_a_store_of_another_schema_version_is_refused(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.close()
        path = self.root / "a" / "ways.json"
        written = path.read_text("utf-8")
        self.assertEqual(json.loads(written)["schema"], "learned-ways-v1")
        path.write_text(written.replace("learned-ways-v1", "learned-ways-v2"), "utf-8")
        with self.assertRaisesRegex(ValueError, "learned-ways-v2"):
            self.open()
        path.write_text(written, "utf-8")
        self.assertIsNotNone(self.open().lookup(self.situation()))  # the refused opening holds nothing

    def test_the_store_survives_a_restart(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.store("t2", SHUANG, self.situation(look="other"), ACTIONS)
        self.ways.replay_settled("t2", "w9", NOT_SHUANG)
        before = self.ways.ways()
        again = self.reopen()
        self.assertEqual(again.ways(), before)
        self.assertEqual(again.lookup(self.situation()).actions, ACTIONS)
        self.assertIsNone(again.lookup(self.situation(look="other")))

    def test_the_log_gets_one_row_per_change_and_is_only_appended_to(self) -> None:
        log = self.root / "a" / "ways_log.jsonl"
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        before = log.read_bytes()
        self.ways.store("t2", PENDING, self.situation(look="other"), ACTIONS)
        self.ways.replay_settled("t1", "w8", SHUANG)
        self.assertEqual(log.read_bytes(), before)
        self.reopen().replay_settled("t1", "w9", NOT_SHUANG)
        self.assertTrue(log.read_bytes().startswith(before))
        stored, retired = map(json.loads, log.read_text("utf-8").splitlines())
        self.assertEqual((stored["seq"], stored["op"], stored["way"]["thought_id"]), (1, "stored", "t1"))
        self.assertEqual(retired, {"seq": 2, "ts": 5.0, "agent": AGENT, "op": "retired", "thought_id": "t1", "burst": "w9"})

    def test_a_stop_between_the_log_and_the_state_loses_nothing(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        with mock.patch.object(learned_ways, "atomic_write", side_effect=OSError), self.assertRaises(OSError):
            self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertIsNone(self.reopen().lookup(self.situation()))
        self.assertEqual(json.loads((self.root / "a" / "ways.json").read_text("utf-8"))["seq"], 2)

    def test_a_row_cut_off_while_it_was_written_never_happened(self) -> None:
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.ways.close()
        with open(self.root / "a" / "ways_log.jsonl", "ab") as fh:
            fh.write(b'{"seq":2,"op":"reti')
        again = self.reopen()
        self.assertIsNotNone(again.lookup(self.situation()))
        again.replay_settled("t1", "w9", NOT_SHUANG)
        self.assertEqual(self.reopen().ways(), again.ways())

    def test_the_stores_of_two_agents_are_independent(self) -> None:
        other = self.open("agent:b", "b")
        self.ways.store("t1", SHUANG, self.situation(), ACTIONS)
        self.assertIsNone(other.lookup(self.situation()))
        other.store("t1", SHUANG, self.situation(), ACTIONS[:1])
        self.ways.replay_settled("t1", "w9", NOT_SHUANG)
        other.close()
        self.ways.close()
        self.assertEqual(self.open("agent:b", "b").lookup(self.situation()).actions, ACTIONS[:1])
        with self.assertRaises(ValueError):
            self.open("agent:b", "a")


if __name__ == "__main__":
    unittest.main()
