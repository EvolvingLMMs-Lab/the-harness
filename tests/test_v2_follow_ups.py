"""Follow-ups of a write, judged from the event records, and the reading measured from them.

A write is declared by its object (`data["wrote"]`, `data["wrote_in"]`). A later event is a
follow-up of it when it happened after it, touched what it left, and does not trace back to the
same origin. The share of an object's writes that got a follow-up is the sixth channel of the
`ObjectiveBroadcastField`.

Everything runs on a real `SharedSubstrate` with one generic object (`Shelf`) that knows nothing of
conversations or files: the judgement reads the generic event fields and the two declared fields only.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.objective_broadcast import CHANNELS, ObjectiveBroadcastField, follow_up_share
from harness_agent.places.world_substrate import (
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
    causal_origin,
    declared_write,
    follow_ups,
    world_writes,
    write_follow_up_counts,
)

T0 = 1_900_000_000.0


class Shelf:
    """A generic object. `put` leaves things, optionally in a place; `look` is about things and leaves nothing."""

    def __init__(self, obj_id: str = "shelf") -> None:
        self._spec = WorldObjectSpec(id=obj_id, kind="generic.shelf", declared_action_count=2, kappa_ext=0,
                                     kappa_write=1)
        self._puts = 0

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        del actor_id
        return {"puts": self._puts}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        del actor_id
        if action == "put":
            self._puts += 1
            data: dict[str, Any] = {"wrote": list(args["things"])}
            if args.get("place"):
                data["wrote_in"] = args["place"]
            return WorldReceipt(ok=True, object_id=self._spec.id, action=action, outcome_key=f"put:{self._puts}",
                                delta_hash=f"d{self._puts}", ts=T0 + self._puts, data=data)
        return WorldReceipt(ok=True, object_id=self._spec.id, action=action, outcome_key="seen", delta_hash="",
                            ts=T0, artifacts=tuple(args.get("things", ())))


def wake(n: int) -> dict[str, str]:
    return {"kind": "wake", "ref_id": f"wake-{n}"}


def after(ev: WorldEvent) -> dict[str, str]:
    return {"kind": "event", "ref_id": ev.event_id}


class World:
    def __init__(self, root: Path, *objects: str) -> None:
        self.sub = SharedSubstrate(root / "me", persist_dir=root / "state", clock=lambda: T0)
        for obj_id in objects or ("shelf",):
            self.sub.register_object(Shelf(obj_id))

    def put(self, actor: str, things: list[str], cause: dict[str, str] | None, *, place: str = "",
            obj: str = "shelf") -> WorldEvent:
        self.sub.invoke_object(actor, obj, "put", {"things": things, "place": place}, caused_by=cause)
        return self.sub.events_since()[-1]

    def look(self, actor: str, things: list[str], cause: dict[str, str] | None, *, obj: str = "shelf") -> WorldEvent:
        self.sub.invoke_object(actor, obj, "look", {"things": things}, caused_by=cause)
        return self.sub.events_since()[-1]

    def arrive(self, things: list[str], place: str, ref: str, *, obj: str = "shelf") -> WorldEvent:
        """Content from outside lands in a place: the object's own exogenous event, nobody's action."""
        return self.sub.emit_event(WorldEvent(
            seq=0, ts=T0, kind="object.exogenous", actor_id="", source_id=obj, outcome_key=f"in:{ref}",
            caused_by={"kind": "exogenous", "ref_id": ref}, payload={"data": {"wrote": things, "wrote_in": place}}))

    def follow_ups(self, write: WorldEvent) -> list[str]:
        return [ev.event_id for ev in follow_ups(self.sub.events_since(), write)]

    def counts(self) -> dict[str, tuple[int, int]]:
        return write_follow_up_counts(self.sub.events_since())


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._worlds = 0

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def world(self, *objects: str) -> World:
        self._worlds += 1
        return World(self.root / f"w{self._worlds}", *objects)


class FollowUpJudgementTests(Base):
    def test_the_writers_own_next_action_in_the_same_burst_is_not_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], after(note))  # chained to the write
        chained = w.look("alice", ["note-1"], after(w.sub.events_since()[-1]))  # two steps down the same chain
        w.look("alice", ["note-1"], wake(1))  # caused by the same wake directly
        self.assertEqual(causal_origin(chained, {e.event_id: e for e in w.sub.events_since()}), ("wake", "wake-1"))
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.counts(), {"shelf": (1, 0)})

    def test_the_writers_use_of_it_in_a_later_separately_caused_burst_is_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], after(note))
        later = w.look("alice", ["note-1"], wake(2))
        self.assertEqual(w.follow_ups(note), [later.event_id])
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

    def test_another_party_writing_into_the_same_conversation_is_a_follow_up(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        reply = w.put("bob", ["line-2"], wake(2), place="talk-7")
        self.assertEqual(w.follow_ups(said), [reply.event_id])
        self.assertEqual(w.follow_ups(reply), [])  # nothing came after the reply
        self.assertEqual(w.counts(), {"shelf": (2, 1)})

    def test_the_same_agent_writing_there_again_is_not_a_follow_up(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        w.put("alice", ["line-2"], wake(2), place="talk-7")  # another burst, the same writer
        w.put("alice", ["line-3"], None, place="talk-7")  # no recorded cause, still the same writer
        self.assertEqual(w.follow_ups(said), [])
        self.assertEqual(w.counts(), {"shelf": (3, 0)})

    def test_content_arriving_from_outside_in_the_same_place_is_a_follow_up_but_not_a_counted_write(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        came = w.arrive(["line-2"], "talk-7", "line-2")
        self.assertEqual(w.follow_ups(said), [came.event_id])
        answer = w.put("alice", ["line-3"], wake(2), place="talk-7")
        self.assertEqual(w.follow_ups(came), [answer.event_id])  # the arrival was itself left there and answered
        self.assertEqual(w.counts(), {"shelf": (2, 1)})  # only alice's two actions are writes made there

    def test_an_event_whose_cause_is_the_write_is_a_follow_up_unless_it_continues_the_burst(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", [], after(note))  # the next step of the same burst
        woken = w.look("bob", [], {"kind": "peer", "ref_id": note.event_id})  # a new burst the write set off
        deeper = w.look("bob", [], after(woken))  # its cause is `woken`, not the write, and it names nothing
        self.assertEqual(w.follow_ups(note), [woken.event_id])
        self.assertNotIn(deeper.event_id, w.follow_ups(note))

    def test_nothing_earlier_and_nothing_that_does_not_touch_it_is_a_follow_up(self) -> None:
        w = self.world()
        w.look("bob", ["note-1"], wake(1))  # about the same name, before the write
        note = w.put("alice", ["note-1"], wake(2), place="talk-7")
        w.look("bob", ["note-2"], wake(3))  # about something else
        w.put("bob", ["line-9"], wake(4), place="talk-8")  # another place
        w.put("bob", ["line-10"], wake(5))  # no place at all
        self.assertEqual(w.follow_ups(note), [])
        touched = w.look("bob", ["note-2", "note-1"], wake(6))
        self.assertEqual(w.follow_ups(note), [touched.event_id])

    def test_a_later_write_that_names_the_thing_or_is_put_into_it_is_a_follow_up(self) -> None:
        w = self.world()
        post = w.put("alice", ["post-1"], wake(1))
        under = w.put("bob", ["reply-1"], wake(2), place="post-1")  # the thing left is where bob writes
        again = w.put("alice", ["post-1"], wake(3))  # alice rewrites the same thing in another burst
        self.assertEqual(w.follow_ups(post), [under.event_id, again.event_id])

    def test_follow_ups_cross_objects_by_the_declared_identifier_alone(self) -> None:
        w = self.world("bench", "window")
        made = w.put("alice", ["thing://a"], wake(1), obj="bench")
        seen = w.look("alice", ["thing://a"], wake(2), obj="window")
        self.assertEqual(w.follow_ups(made), [seen.event_id])
        self.assertEqual(w.counts(), {"bench": (1, 1)})  # counted where the write was made

    def test_an_event_without_a_recorded_cause_is_its_own_origin(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], None)
        loose = w.look("alice", ["note-1"], None)
        by_id = {e.event_id: e for e in w.sub.events_since()}
        self.assertEqual(causal_origin(note, by_id), ("event", note.event_id))
        self.assertEqual(w.sub.root_cause(note.event_id), None)
        self.assertEqual(w.follow_ups(note), [loose.event_id])
        child = w.look("alice", ["note-1"], after(note))
        self.assertEqual(causal_origin(child, by_id | {child.event_id: child}), ("event", note.event_id))
        self.assertNotIn(child.event_id, w.follow_ups(note))

    def test_first_follow_up_is_the_earliest_of_all_follow_ups(self) -> None:
        w = self.world()
        a = w.put("alice", ["a-1"], wake(1), place="talk-7")
        b = w.put("bob", ["b-1"], wake(2), place="talk-7")
        w.look("carol", ["a-1", "b-1"], wake(3))
        c = w.put("carol", ["c-1"], wake(4), place="talk-7")
        events = w.sub.events_since()
        writes = world_writes(events)
        self.assertEqual([x.event.event_id for x in writes], [a.event_id, b.event_id, c.event_id])
        for write in writes:
            every = follow_ups(events, write.event)
            self.assertEqual(write.first_follow_up, every[0] if every else None)
        self.assertEqual([len(follow_ups(events, x.event)) for x in writes], [3, 2, 0])
        self.assertEqual((writes[0].wrote, writes[0].wrote_in, writes[0].by_action), (("a-1",), "talk-7", True))

    def test_the_judgement_needs_only_the_records(self) -> None:
        w = self.world()
        a = w.put("alice", ["a-1"], wake(1), place="talk-7")
        w.look("alice", ["a-1"], after(a))
        w.put("bob", ["b-1"], wake(2), place="talk-7")
        w.arrive(["x-1"], "talk-7", "x-1")
        live = world_writes(w.sub.events_since())
        lines = (w.sub.persist_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        from_disk = world_writes(reversed([WorldEvent.from_dict(json.loads(line)) for line in lines]))  # any order in
        self.assertEqual(
            [(x.event.event_id, x.wrote, x.wrote_in, x.first_follow_up and x.first_follow_up.event_id) for x in live],
            [(x.event.event_id, x.wrote, x.wrote_in, x.first_follow_up and x.first_follow_up.event_id)
             for x in from_disk])
        with self.assertRaises(ValueError):
            follow_ups(w.sub.events_since(), "ev-not-there")
        with self.assertRaises(ValueError):
            follow_ups(w.sub.events_since(), w.sub.events_since()[0])  # a registration is not a write

    def test_declaration_shape_is_validated_on_receipts_and_events(self) -> None:
        def receipt(data: dict[str, Any]) -> WorldReceipt:
            return WorldReceipt(ok=True, object_id="shelf", action="put", outcome_key="k", delta_hash="", ts=T0,
                                data=data)

        self.assertEqual(receipt({"wrote": ("a", "b"), "wrote_in": "p"}).data, {"wrote": ["a", "b"], "wrote_in": "p"})
        self.assertEqual(receipt({"count": 1}).data, {"count": 1})  # declaring nothing is valid
        bad = ({"wrote": []}, {"wrote": "a"}, {"wrote": ["a", ""]}, {"wrote": ["a", " b"]}, {"wrote": ["a", 3]},
               {"wrote": ["a", "a"]}, {"wrote": ["a"], "wrote_in": ""}, {"wrote": ["a"], "wrote_in": ["p"]},
               {"wrote": ["a"], "wrote_in": "p "}, {"wrote_in": "p"}, {"wrote": None})
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                receipt(data)
            with self.subTest(event=data), self.assertRaises(ValueError):
                WorldEvent(seq=0, ts=T0, kind="object.exogenous", actor_id="", source_id="shelf", payload={"data": data})
        plain = WorldEvent(seq=1, ts=T0, kind="k", actor_id="", source_id="shelf", payload={"data": "text"})
        self.assertIsNone(declared_write(plain))


def conversation(w: World, first: str, second: str) -> None:
    """Three writes at `shelf`; one is answered, one is used in a later burst, one is never touched."""
    said = w.put(first, ["line-1"], wake(1), place="talk-7")
    w.look(first, ["line-1"], after(said))
    w.put(second, ["line-2"], wake(2), place="talk-7")
    w.put(first, ["draft-1"], wake(3))
    w.look(second, ["draft-1"], wake(4))


def measured(w: World, field: ObjectiveBroadcastField) -> ObjectiveBroadcastField:
    """What a host does at the end of a window: report the counts from the records, then calibrate."""
    for obj_id, (writes, followed) in w.counts().items():
        field.set_write_counts(obj_id, writes, followed)
    for obj_id in field.object_ids():
        field.update_calibration(obj_id)
    return field


class FixedTopology:
    def __init__(self, rows: dict[str, dict[str, float]]) -> None:
        self._rows = rows

    def nodes(self) -> tuple[str, ...]:
        return tuple(self._rows)

    def transition_matrix(self, t: float | None = None) -> dict[str, dict[str, float]]:
        del t
        return self._rows


class FollowUpReadingTests(Base):
    def field(self, w: World) -> ObjectiveBroadcastField:
        field = ObjectiveBroadcastField()
        for spec in w.sub.list_objects():
            field.register_prior(spec)
        w.sub.subscribe(field.ingest_event)
        return field

    def test_an_object_with_no_writes_reads_zero(self) -> None:
        w = self.world()
        field = self.field(w)
        w.look("alice", ["nothing-1"], wake(1))
        w.look("bob", ["nothing-1"], wake(2))
        self.assertEqual(w.counts(), {})
        self.assertEqual(measured(w, field).vector("shelf")["follow_up"], 0.0)
        self.assertIsNone(follow_up_share(0, 0))

    def test_something_written_that_nobody_reads_reads_zero(self) -> None:
        w = self.world()
        field = self.field(w)
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], after(note))  # her own next step does not count
        self.assertEqual(measured(w, field).vector("shelf")["follow_up"], 0.0)
        w.put("alice", ["note-2"], wake(2))
        self.assertEqual(measured(w, field).vector("shelf")["follow_up"], 0.0)

    def test_the_reading_rises_when_what_was_written_is_read(self) -> None:
        w = self.world()
        field = self.field(w)
        w.put("alice", ["note-1"], wake(1))
        before = measured(w, field).vector("shelf")["follow_up"]
        w.look("bob", ["note-1"], wake(2))
        after_read = measured(w, field).vector("shelf")["follow_up"]
        self.assertEqual(before, 0.0)
        self.assertEqual(after_read, field.alpha * 1.0)  # one window toward a share of 1/1
        self.assertGreater(after_read, before)
        w.put("alice", ["note-2"], wake(3))  # a new unread write: the share is now 1/2
        self.assertAlmostEqual(measured(w, field).vector("shelf")["follow_up"],
                               (1 - field.alpha) * after_read + field.alpha * 0.5, places=15)

    def test_a_window_without_a_new_write_or_follow_up_leaves_the_reading_alone(self) -> None:
        w = self.world()
        field = self.field(w)
        w.put("alice", ["note-1"], wake(1))
        w.look("bob", ["note-1"], wake(2))
        value = measured(w, field).vector("shelf")["follow_up"]
        w.look("bob", ["note-1"], wake(3))  # read again: no new write, no newly followed write
        for _ in range(5):
            self.assertEqual(measured(w, field).vector("shelf")["follow_up"], value)
        self.assertTrue(0.0 <= value <= 1.0)

    def test_the_reading_does_not_depend_on_which_agent_wrote(self) -> None:
        fields = []
        for first, second in (("alice", "bob"), ("bob", "alice"), ("an-agent-of-another-kind", "x")):
            w = self.world()
            field = self.field(w)
            conversation(w, first, second)
            self.assertEqual(w.counts(), {"shelf": (3, 2)})
            fields.append(measured(w, field))
        self.assertEqual(fields[0].vector("shelf")["follow_up"], fields[0].alpha * 2 / 3)
        self.assertEqual(len({f.snapshot_hash() for f in fields}), 1)
        self.assertNotIn("alice", json.dumps(fields[0].to_dict()))

    def test_the_reading_does_not_depend_on_whose_field_computed_it(self) -> None:
        w = self.world()
        of_alice, of_bob = self.field(w), self.field(w)
        conversation(w, "alice", "bob")
        measured(w, of_alice)
        measured(w, of_bob)
        self.assertEqual(of_alice.vector("shelf"), of_bob.vector("shelf"))
        self.assertEqual(of_alice.snapshot_hash(), of_bob.snapshot_hash())
        import inspect
        params = set(inspect.signature(ObjectiveBroadcastField.set_write_counts).parameters)
        self.assertEqual(params, {"self", "obj_id", "writes", "followed"})

    def test_the_two_measured_readings_are_unaffected(self) -> None:
        w = self.world()
        with_counts, without = self.field(w), self.field(w)
        conversation(w, "alice", "bob")
        w.sub.emit_event(WorldEvent(seq=0, ts=T0, kind="object.exogenous", actor_id="", source_id="shelf",
                                    prev_state_key="s0", outcome_key="s1",
                                    caused_by={"kind": "exogenous", "ref_id": "tick"}))
        measured(w, with_counts)
        without.update_calibration("shelf")
        topo = FixedTopology({"shelf": {"near": 1.0}, "near": {"shelf": 1.0}})
        spread_with, spread_without = with_counts.diffuse(topo), without.diffuse(topo)
        self.assertGreater(with_counts.vector("shelf")["follow_up"], 0.0)
        self.assertEqual(without.vector("shelf")["follow_up"], 0.0)
        for channel in CHANNELS:
            if channel == "follow_up":
                continue
            self.assertEqual(with_counts.vector("shelf")[channel], without.vector("shelf")[channel], channel)
            for node in ("shelf", "near"):
                self.assertEqual(spread_with[node][channel], spread_without[node][channel], (node, channel))
        self.assertEqual(with_counts.to_dict()["objects"]["shelf"]["windows"],
                         without.to_dict()["objects"]["shelf"]["windows"])

    def test_the_reading_spreads_over_the_topology_like_the_other_channels(self) -> None:
        w = self.world()
        field = self.field(w)
        conversation(w, "alice", "bob")
        own = measured(w, field).vector("shelf")["follow_up"]
        spread = field.diffuse(FixedTopology({"shelf": {"near": 1.0}, "near": {"shelf": 0.5, "far": 0.5},
                                              "far": {"far": 1.0}}), gamma=0.35, steps=3)
        self.assertAlmostEqual(sum(spread[n]["follow_up"] for n in spread), own, places=12)  # mass is conserved
        self.assertGreater(spread["shelf"]["follow_up"], spread["near"]["follow_up"])
        self.assertGreater(spread["near"]["follow_up"], 0.0)
        self.assertGreater(spread["far"]["follow_up"], 0.0)
        self.assertEqual(field.broadcast_of("near")["follow_up"], spread["near"]["follow_up"])

    def test_bad_counts_are_rejected(self) -> None:
        field = ObjectiveBroadcastField()
        for writes, followed in ((-1, 0), (1, 2), (1.0, 0), (True, 0), (2, "1"), (0, 1)):
            with self.subTest(writes=writes, followed=followed), self.assertRaises(ValueError):
                field.set_write_counts("shelf", writes, followed)
        field.set_write_counts("shelf", 2, 1)
        field.set_write_counts("shelf", 2, 1)  # the same totals again are the same totals
        field.update_calibration("shelf")
        self.assertEqual(field.vector("shelf")["follow_up"], field.alpha * 0.5)

    def test_a_field_saved_before_this_reading_existed_still_loads(self) -> None:
        saved = {  # exactly what the field wrote before the follow-up channel
            "schema": "objective-broadcast-v1", "alpha": 0.6,
            "objects": {"shelf": {"declared_action_count": 4, "kappa_ext": 0, "kappa_write": 1, "unprocessed": 2.0,
                                  "empowerment": 0.75, "h_exo": 0.25, "windows": 3,
                                  "window_actions": [["a", "y"]], "window_exo": [], "registered": True}},
            "field": {"shelf": [0.5, 0.125, 0.0, 0.75, 1.5], "near": [0.25, 0.125, 0.0, 0.25, 0.5]},
        }
        field = ObjectiveBroadcastField.from_dict(saved)
        self.assertEqual(field.vector("shelf"), {"empowerment": 0.75, "h_exo": 0.25, "kappa_ext": 0.0,
                                                 "kappa_write": 1.0, "unprocessed": 2.0, "follow_up": 0.0})
        self.assertEqual(field.broadcast_of("near"), {"empowerment": 0.25, "h_exo": 0.125, "kappa_ext": 0.0,
                                                      "kappa_write": 0.25, "unprocessed": 0.5, "follow_up": 0.0})
        self.assertEqual(field.to_dict()["objects"]["shelf"]["window_actions"], [["a", "y"]])
        field.set_write_counts("shelf", 1, 1)
        field.update_calibration("shelf")
        self.assertEqual(field.vector("shelf")["follow_up"], 0.6)
        again = ObjectiveBroadcastField.from_dict(json.loads(json.dumps(field.to_dict())))
        self.assertEqual(again.snapshot_hash(), field.snapshot_hash())
        for broken in ({"follow_up": 1.5}, {"writes": 1, "followed": 2}, {"calibrated_writes": -1}):
            raw = json.loads(json.dumps(field.to_dict()))
            raw["objects"]["shelf"].update(broken)
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                ObjectiveBroadcastField.from_dict(raw)


if __name__ == "__main__":
    unittest.main()
