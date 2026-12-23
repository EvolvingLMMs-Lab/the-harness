"""Follow-ups of a write, judged from the event records, and the reading measured from them.

A write is a record a known agent did whose object declared something left (`data["wrote"]`,
`data["wrote_in"]`). A later record is a follow-up of it when it came after it, succeeded, was done by
someone the records name, and touched what the write left: anyone else by pointing at it or adding
content there, the writer only in another known burst, by declaring that it used the thing
(`data["used"]`), and once that burst has left something that itself has a follow-up. The share of
an object's writes that got a follow-up is the sixth channel of the `ObjectiveBroadcastField`.

Everything runs on a real `SharedSubstrate` with one generic object (`Shelf`) that knows nothing of
conversations or files: the judgement reads the generic event fields and the two declared fields only.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.objective_broadcast import CHANNELS, SCHEMA, ObjectiveBroadcastField, follow_up_share
from harness_agent.places.world_substrate import (
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
    declared_use,
    declared_write,
    follow_ups,
    world_writes,
    write_follow_up_counts,
)

T0 = 1_900_000_000.0


class Clock:
    """Every reading is one second later than the last."""

    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        self.t += 1.0
        return self.t


class Shelf:
    """A generic object. `put` leaves things, optionally in a place, and may cite existing things;
    `look` takes the things it is about in; `touch` acts on the things it is about without taking them in.

    Each is about the things in `args["about"]` and fails when asked to (`args["fail"]`); a failing
    `put` has still left its things.
    """

    def __init__(self, obj_id: str, clock: Clock) -> None:
        self._spec = WorldObjectSpec(id=obj_id, kind="generic.shelf", declared_action_count=2, kappa_ext=0,
                                     kappa_write=1)
        self._clock = clock
        self._puts = 0

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        del actor_id
        return {"puts": self._puts}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        del actor_id
        failed = bool(args.get("fail"))
        data: dict[str, Any] = {}
        if action == "put":
            self._puts += 1
            data["wrote"] = list(args["things"])
            if args.get("place"):
                data["wrote_in"] = args["place"]
        used = args.get("cites", ()) if action == "put" else args.get("about", ()) if action == "look" else ()
        if used:
            data["used"] = list(used)
        return WorldReceipt(ok=not failed, object_id=self._spec.id, action=action,
                            outcome_key="err" if failed else f"{action}:{self._puts}",
                            delta_hash=f"d{self._puts}" if action == "put" else "", ts=self._clock(),
                            artifacts=(*args.get("about", ()), *args.get("cites", ())),
                            error="it failed" if failed else "", data=data)


def wake(n: int) -> dict[str, str]:
    return {"kind": "wake", "ref_id": f"wake-{n}"}


def after(ev: WorldEvent) -> dict[str, str]:
    return {"kind": "event", "ref_id": ev.event_id}


def ev(seq: int, event_id: str, actor: str, cause: dict[str, str] | None, *, about: tuple[str, ...] = (),
       uris: tuple[str, ...] = (), wrote: tuple[str, ...] = (), wrote_in: str = "", used: tuple[str, ...] = (),
       ts: float | None = None) -> WorldEvent:
    """A bare record carrying only what is given: what it is about is not declared as used."""
    data = {**({"wrote": list(wrote)} if wrote else {}), **({"wrote_in": wrote_in} if wrote_in else {}),
            **({"used": list(used)} if used else {})}
    return WorldEvent(seq=seq, ts=T0 + seq if ts is None else ts, kind="k", actor_id=actor, source_id="shelf",
                      event_id=event_id, action="act" if actor else "", target_ids=about, uris=uris, caused_by=cause,
                      payload={"data": data} if data else {})


class World:
    def __init__(self, root: Path, *objects: str) -> None:
        self.clock = Clock()
        self.sub = SharedSubstrate(root / "me", persist_dir=root / "state", clock=self.clock)
        for obj_id in objects or ("shelf",):
            self.sub.register_object(Shelf(obj_id, self.clock))

    def put(self, actor: str, things: list[str], cause: dict[str, str] | None, *, place: str = "",
            about: tuple[str, ...] = (), cites: tuple[str, ...] = (), obj: str = "shelf",
            fail: bool = False) -> WorldEvent:
        self.sub.invoke_object(actor, obj, "put", {"things": things, "place": place, "about": list(about),
                                                   "cites": list(cites), "fail": fail}, caused_by=cause)
        return self.sub.events_since()[-1]

    def touch(self, actor: str, about: list[str], cause: dict[str, str] | None) -> WorldEvent:
        self.sub.invoke_object(actor, "shelf", "touch", {"about": about}, caused_by=cause)
        return self.sub.events_since()[-1]

    def look(self, actor: str, about: list[str], cause: dict[str, str] | None, *, obj: str = "shelf",
             fail: bool = False) -> WorldEvent:
        self.sub.invoke_object(actor, obj, "look", {"about": about, "fail": fail}, caused_by=cause)
        return self.sub.events_since()[-1]

    def record(self, about: list[str], cause: dict[str, str] | None, *, actor: str = "", action: str = "",
               data: dict[str, Any] | None = None, ts: float | None = None) -> WorldEvent:
        """A record an object emits by itself: no actor and no action unless given.

        It declares the things it is about as used, unless `data` says what it declares.
        """
        if data is None and about:
            data = {"used": list(about)}
        return self.sub.emit_event(WorldEvent(
            seq=0, ts=self.clock() if ts is None else ts, kind="object.exogenous", actor_id=actor, action=action,
            source_id="shelf", target_ids=tuple(about), caused_by=cause, payload={"data": data} if data else {}))

    def arrive(self, things: list[str], place: str, ref: str) -> WorldEvent:
        """Content from outside lands in a place: marked as arriving from outside, nobody's action here."""
        return self.record([], {"kind": "exogenous", "ref_id": ref}, data={"wrote": things, "wrote_in": place})

    def used_and_passed_on(self, actor: str, about: list[str], cause: dict[str, str]) -> WorldEvent:
        """`actor` takes the things in, leaves a result in the same burst, and someone else picks that up.

        Returns the record of the taking in: a use of the things that led on to another party.
        """
        used = self.look(actor, about, cause)
        result = f"result-{used.event_id}"
        self.put(actor, [result], after(used))
        self.touch(f"reader-of-{actor}", [result], {"kind": "wake", "ref_id": f"wake-for-{result}"})
        return used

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


class WhoDidItTests(Base):
    """A record is done by its actor, or by whoever did the record its cause points at, or from outside."""

    def test_a_record_that_names_no_actor_is_the_doing_of_the_record_its_cause_points_at(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.record(["note-1"], after(note))  # beside the write itself: the writer's doing, the same burst
        self.assertEqual(w.follow_ups(note), [])
        looked = w.look("bob", [], wake(2))
        beside = w.record(["note-1"], after(looked))  # beside bob's action: bob's doing
        self.assertEqual(w.follow_ups(note), [beside.event_id])
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

    def test_what_a_started_process_does_when_it_ends_by_itself_belongs_to_whoever_started_it(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        started = w.look("alice", [], wake(1))
        w.record(["note-1"], after(started))
        self.assertEqual(w.follow_ups(note), [])  # alice's own, in the burst that wrote
        bobs = w.look("bob", [], wake(2))
        ended = w.record(["note-1"], after(bobs))
        self.assertEqual(w.follow_ups(note), [ended.event_id])  # bob's doing

    def test_a_record_marked_as_arriving_from_outside_with_nothing_upstream_is_an_outside_partys(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        outside = w.record(["note-1"], {"kind": "exogenous", "ref_id": "feed-3"})
        beside = w.record(["note-1"], after(outside))  # a record the arrival caused is the outside party's too
        self.assertEqual(w.follow_ups(note), [outside.event_id, beside.event_id])

    def test_a_record_with_no_actor_and_no_upstream_record_is_nobodys_and_does_not_count(self) -> None:
        # Finding G: only a record explicitly marked as arriving from outside is an outside party's.
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1), place="talk-7")
        w.record(["note-1"], None)
        w.record(["note-1"], wake(2))  # a cause, but no actor and no record upstream
        w.record(["note-1"], {"kind": "peer", "ref_id": "someone"})
        w.record([], None, data={"wrote": ["line-2"], "wrote_in": "talk-7"})  # even adding content in the place
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.counts(), {"shelf": (1, 0)})

    def test_a_cause_naming_a_record_that_does_not_exist_yet_stays_unresolved_when_it_arrives(self) -> None:
        for later_actor in ("alice", "bob"):
            for kind in ("event", "owner", "peer", "exogenous"):
                with self.subTest(later_actor=later_actor, kind=kind):
                    records = [
                        ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                        ev(2, "early", "", {"kind": kind, "ref_id": "late"}, about=("note-1",)),
                        ev(3, "late", later_actor, wake(2)),
                    ]
                    # Only the arrival from outside has a known doer; the arrival of `late` changes neither.
                    expected = ["early"] if kind == "exogenous" else []
                    for upto in (2, 3):
                        self.assertEqual([e.event_id for e in follow_ups(records[:upto], "w")], expected)
                        (write,) = world_writes(records[:upto])
                        self.assertEqual(write.followed_since is not None, bool(expected))
                    # A record that names it after it arrived does resolve.
                    records.append(ev(4, "after", "", {"kind": "event", "ref_id": "late"}, about=("note-1",)))
                    also = ["after"] if later_actor == "bob" else []
                    self.assertEqual([e.event_id for e in follow_ups(records, "w")], expected + also)

    def test_a_burst_is_not_traced_through_a_record_that_arrives_later(self) -> None:
        records = [
            ev(1, "w", "alice", {"kind": "event", "ref_id": "late"}, wrote=("note-1",)),
            ev(2, "late", "alice", wake(1)),
        ]
        for upto in (1, 2):
            self.assertIsNone(world_writes(records[:upto])[0].burst)

    def test_a_cycle_of_causes_of_any_kind_names_nobody_and_no_burst(self) -> None:
        for one, other in (("event", "event"), ("peer", "owner"), ("owner", "event"), ("peer", "peer")):
            with self.subTest(kinds=(one, other)):
                records = [
                    ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                    ev(2, "loop-a", "", {"kind": one, "ref_id": "loop-b"}, about=("note-1",)),
                    ev(3, "loop-b", "", {"kind": other, "ref_id": "loop-a"}, about=("note-1",)),
                    ev(4, "itself", "", {"kind": one, "ref_id": "itself"}, about=("note-1",)),
                    ev(5, "hers-a", "alice", {"kind": one, "ref_id": "hers-b"}, wrote=("x-1",)),
                    ev(6, "hers-b", "alice", {"kind": other, "ref_id": "hers-a"}, wrote=("x-2",)),
                ]
                self.assertEqual(follow_ups(records, "w"), ())
                self.assertEqual([(x.event.event_id, x.burst) for x in world_writes(records)],
                                 [("w", "wake-1"), ("hers-a", None), ("hers-b", None)])

    def test_a_record_without_an_actor_whose_cause_is_a_timer_is_nobodys(self) -> None:
        timer = {"kind": "timer", "ref_id": "t-1", "created_by": "agent"}
        records = [ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                   ev(2, "rang", "", timer, about=("note-1",), wrote=("line-1",))]
        self.assertEqual(follow_ups(records, "w"), ())  # not an outside party's
        self.assertEqual([x.event.event_id for x in world_writes(records)], ["w"])


class WhichBurstTests(Base):
    """A burst is the wake id the causes trace back to; without one the burst is unknown."""

    def test_the_writers_own_next_action_in_the_same_burst_is_not_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], after(note))  # chained to the write
        w.look("alice", ["note-1"], after(w.sub.events_since()[-1]))  # two steps down the same chain
        w.look("alice", ["note-1"], wake(1))  # caused by the same wake directly
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.counts(), {"shelf": (1, 0)})
        self.assertEqual(world_writes(w.sub.events_since())[0].burst, "wake-1")

    def test_the_writers_use_of_it_in_a_later_separately_caused_burst_is_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], after(note))
        later = w.used_and_passed_on("alice", ["note-1"], wake(2))  # a use that led on to someone else
        self.assertEqual(w.follow_ups(note), [later.event_id])
        self.assertEqual(w.counts(), {"shelf": (2, 2)})  # the note, and the result of using it

    def test_a_burst_is_the_wake_traced_back_to_never_the_label_of_what_triggered_it(self) -> None:
        # Finding A: the same feed or timer id seen twice is two activations; its label identifies no burst.
        w = self.world()
        timer = {"kind": "timer", "ref_id": "t-1", "created_by": "agent"}
        rung = w.put("alice", ["note-1"], timer)
        w.look("alice", ["note-1"], timer)  # the same timer firing again
        w.look("alice", ["note-1"], {"kind": "timer", "ref_id": "t-2", "created_by": "agent"})
        first_push = w.arrive(["item-1"], "feed", "feed-1")
        fed = w.put("alice", ["note-2"], after(first_push))
        second_push = w.arrive(["item-2"], "feed", "feed-1")  # the same feed id, another arrival
        w.look("alice", ["note-2"], after(second_push))
        self.assertEqual([x.burst for x in world_writes(w.sub.events_since())], [None, None])
        self.assertEqual(w.follow_ups(rung), [])
        self.assertEqual(w.follow_ups(fed), [])
        # The same triggers under two wake ids are two known bursts.
        woken = w.put("alice", ["note-3"], wake(1))
        w.used_and_passed_on("alice", ["note-3"], wake(1))
        again = w.used_and_passed_on("alice", ["note-3"], wake(2))
        self.assertEqual(w.follow_ups(woken), [again.event_id])

    def test_only_a_cause_by_an_event_or_in_answer_to_someone_resolves_to_a_record(self) -> None:
        timer = {"created_by": "agent"}
        for kind, extra, resolves in (("event", {}, True), ("owner", {}, True), ("peer", {}, True),
                                      ("wake", {}, False), ("timer", timer, False), ("exogenous", {}, False)):
            with self.subTest(kind=kind):
                def cause(ref: str, kind: str = kind, extra: dict[str, str] = extra) -> dict[str, str]:
                    return {"kind": kind, "ref_id": ref, **extra}

                records = [
                    ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                    ev(2, "bobs", "bob", wake(2)),
                    # Whose doing: a record without an actor, beside bob's.
                    ev(3, "beside", "", cause("bobs"), wrote=("beside-1",)),
                    # Which burst: alice's next record, whose cause names her write.
                    ev(4, "next", "alice", cause("w"), wrote=("next-1",)),
                    # Pointing at the write: carol's record names nothing else.
                    ev(5, "carols", "carol", cause("w")),
                ]
                writes = {x.event.event_id: (x.writer, x.burst) for x in world_writes(records)}
                self.assertEqual(writes.get("beside"), ("bob", "wake-2") if resolves else None)
                # The id of a wake is itself the burst, even when a record is called the same.
                self.assertEqual(writes["next"], ("alice", "wake-1" if resolves else "w" if kind == "wake" else None))
                self.assertEqual([e.event_id for e in follow_ups(records, "w")], ["carols"] if resolves else [])
                self.assertEqual(world_writes(records)[0].followed_since, records[4] if resolves else None)

    def test_an_arrival_from_outside_is_an_outside_partys_even_when_its_mark_equals_a_record_id(self) -> None:
        records = [
            ev(1, "w", "alice", wake(1), wrote=("note-1",)),
            ev(2, "came", "", {"kind": "exogenous", "ref_id": "w"}, about=("note-1",), wrote=("line-1",)),
        ]
        self.assertEqual([e.event_id for e in follow_ups(records, "w")], ["came"])  # not alice's own doing
        self.assertEqual([x.event.event_id for x in world_writes(records)], ["w"])  # nor a write of hers

    def test_the_writers_next_step_is_its_own_burst_whichever_citing_kind_its_cause_has(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        for kind in ("event", "peer", "owner"):
            w.used_and_passed_on("alice", ["note-1"], {"kind": kind, "ref_id": note.event_id})  # the same burst
            w.used_and_passed_on("alice", ["note-1"], {"kind": kind, "ref_id": "note-1"})  # a thing: no burst known
        self.assertEqual(w.follow_ups(note), [])

    def test_the_writers_use_does_not_count_when_the_burst_of_the_write_is_unknown(self) -> None:
        w = self.world()
        lost = w.put("alice", ["note-1"], None)
        w.used_and_passed_on("alice", ["note-1"], wake(2))  # a known burst that led on to someone else
        self.assertEqual(w.follow_ups(lost), [])
        self.assertIsNone(world_writes(w.sub.events_since())[0].first_follow_up)
        known = w.put("alice", ["note-1"], wake(3))
        used = w.used_and_passed_on("alice", ["note-1"], wake(4))
        self.assertEqual(w.follow_ups(known), [used.event_id])  # the same use of a write whose burst is known

    def test_a_trace_that_reaches_another_agents_record_leaves_the_burst_unknown(self) -> None:
        # An agent's burst is never another agent's wake.
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        reply = w.put("bob", ["reply-1"], after(note))  # bob's cause leads into alice's record, no wake of his own
        deeper = w.put("bob", ["reply-2"], after(reply))
        w.look("bob", ["reply-1", "reply-2"], wake(2))
        self.assertEqual([(x.writer, x.burst) for x in world_writes(w.sub.events_since())],
                         [("alice", "wake-1"), ("bob", None), ("bob", None)])
        self.assertEqual(w.follow_ups(reply), [])
        self.assertEqual(w.follow_ups(deeper), [])
        # The same on the later side: bob's use of his own thing, reached through alice's record.
        made = w.put("bob", ["note-2"], wake(3))
        w.look("bob", ["note-2"], after(note))
        w.look("bob", ["note-2"], {"kind": "peer", "ref_id": note.event_id})
        self.assertEqual(w.follow_ups(made), [])
        # Traced to a wake of his own, the burst is known.
        own = w.used_and_passed_on("bob", ["note-2"], wake(4))
        self.assertEqual(w.follow_ups(made), [own.event_id])

    def test_a_cause_pointing_at_a_missing_record_leaves_the_burst_unknown(self) -> None:
        # Finding F: incomplete records do not show a different burst.
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], {"kind": "event", "ref_id": "ev-99999999"})
        self.assertEqual(w.follow_ups(note), [])
        lost = w.put("alice", ["note-2"], {"kind": "event", "ref_id": "ev-88888888"})
        w.look("alice", ["note-2"], wake(2))
        self.assertEqual(w.follow_ups(lost), [])
        self.assertIsNone(world_writes(w.sub.events_since())[1].burst)

    def test_the_writers_own_event_without_a_recorded_cause_is_not_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        loose = w.look("alice", ["note-1"], None)  # hers, no cause: it cannot be shown to be another burst
        w.look("alice", ["note-1"], after(loose))  # hers, tracing back to an event without a cause
        self.assertEqual(w.follow_ups(note), [])
        other = w.look("bob", ["note-1"], None)  # someone else counts with or without a cause
        self.assertEqual(w.follow_ups(note), [other.event_id])
        # A write without a recorded cause cannot be told apart from the writer's later bursts either.
        bare = w.put("alice", ["note-2"], None)
        w.look("alice", ["note-2"], wake(2))
        self.assertEqual(w.follow_ups(bare), [])


class WhatAWriteIsTests(Base):
    def test_a_write_is_a_record_that_declares_something_left_and_that_a_known_agent_did(self) -> None:
        w = self.world()
        left = {"wrote": ["note-1"], "wrote_in": "talk-7"}
        nobodys = w.record([], wake(1), data=left)  # no actor, nothing upstream
        outside = w.arrive(["note-1"], "talk-7", "note-1")  # an outside party's
        self.assertEqual(declared_write(nobodys), (("note-1",), "talk-7"))
        self.assertEqual(world_writes(w.sub.events_since()), [])
        self.assertEqual(w.counts(), {})
        for not_a_write in (nobodys, outside, w.look("alice", ["note-1"], wake(1))):  # the last declares nothing left
            with self.assertRaises(ValueError):
                follow_ups(w.sub.events_since(), not_a_write)
        named = w.record([], wake(2), actor="alice", data=left)  # an actor written on it
        acted = w.touch("bob", [], wake(3))
        beside = w.record([], after(acted), data=left)  # no actor: whoever did the record its cause points at
        self.assertEqual([(x.event.event_id, x.writer, x.burst) for x in world_writes(w.sub.events_since())],
                         [(named.event_id, "alice", "wake-2"), (beside.event_id, "bob", "wake-3")])

    def test_what_a_started_process_leaves_when_it_ends_is_a_write_of_whoever_started_it(self) -> None:
        w = self.world()
        started = w.touch("alice", [], wake(1))
        ended = w.record([], after(started), data={"wrote": ["out-1"]})
        (write,) = world_writes(w.sub.events_since())
        self.assertEqual((write.event, write.writer, write.burst, write.wrote), (ended, "alice", "wake-1", ("out-1",)))
        self.assertEqual(w.counts(), {"shelf": (1, 0)})
        w.used_and_passed_on("alice", ["out-1"], wake(1))  # her own, in the burst that started it
        self.assertEqual(w.follow_ups(ended), [])
        later = w.used_and_passed_on("alice", ["out-1"], wake(2))  # she comes back for it in another burst
        other = w.look("bob", ["out-1"], wake(3))
        self.assertEqual(w.follow_ups(ended), [later.event_id, other.event_id])
        self.assertEqual(world_writes(w.sub.events_since())[0].first_follow_up, later)

    def test_an_actors_action_is_a_write_even_when_its_cause_is_marked_as_arriving_from_outside(self) -> None:
        # Finding I.
        w = self.world()
        made = w.put("alice", ["note-1"], {"kind": "exogenous", "ref_id": "feed-1"})
        self.assertEqual(w.counts(), {"shelf": (1, 0)})
        seen = w.look("bob", ["note-1"], wake(2))
        self.assertEqual(w.follow_ups(made), [seen.event_id])
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

    def test_a_failed_action_that_left_content_is_still_a_write(self) -> None:
        w = self.world()
        made = w.put("alice", ["note-1"], wake(1), fail=True)
        self.assertFalse(made.payload["ok"])
        self.assertEqual(w.counts(), {"shelf": (1, 0)})
        seen = w.look("bob", ["note-1"], wake(2))
        self.assertEqual(w.follow_ups(made), [seen.event_id])
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

    def test_content_arriving_from_outside_is_not_a_write_but_is_another_partys_follow_up(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        came = w.arrive(["line-2"], "talk-7", "line-2")
        self.assertEqual(w.follow_ups(said), [came.event_id])
        w.put("alice", ["line-3"], wake(2), place="talk-7")
        self.assertEqual([x.writer for x in world_writes(w.sub.events_since())], ["alice", "alice"])
        self.assertEqual(w.counts(), {"shelf": (2, 1)})  # only alice's two actions are writes made there
        with self.assertRaises(ValueError):
            follow_ups(w.sub.events_since(), came)

    def test_declaration_shape_is_validated_on_receipts_and_events(self) -> None:
        def receipt(data: dict[str, Any]) -> WorldReceipt:
            return WorldReceipt(ok=True, object_id="shelf", action="put", outcome_key="k", delta_hash="", ts=T0,
                                data=data)

        self.assertEqual(receipt({"wrote": ("a", "b"), "wrote_in": "p"}).data, {"wrote": ["a", "b"], "wrote_in": "p"})
        self.assertEqual(receipt({"count": 1}).data, {"count": 1})  # declaring nothing is valid
        self.assertEqual(receipt({"wrote_in": "p"}).data, {"wrote_in": "p"})  # aimed there, and nothing left
        bad = ({"wrote": []}, {"wrote": "a"}, {"wrote": ["a", ""]}, {"wrote": ["a", " b"]}, {"wrote": ["a", 3]},
               {"wrote": ["a", "a"]}, {"wrote": ["a"], "wrote_in": ""}, {"wrote": ["a"], "wrote_in": ["p"]},
               {"wrote": ["a"], "wrote_in": "p "}, {"wrote_in": ""}, {"wrote": None},
               {"used": []}, {"used": "a"}, {"used": ["a", "a"]}, {"used": ["a", " "]}, {"used": [1]},
               {"wrote": ["a"], "used": None})
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                receipt(data)
            with self.subTest(event=data), self.assertRaises(ValueError):
                WorldEvent(seq=0, ts=T0, kind="object.exogenous", actor_id="", source_id="shelf", payload={"data": data})
        self.assertEqual(receipt({"used": ("a", "b")}).data, {"used": ["a", "b"]})  # use without leaving anything
        both = WorldEvent(seq=1, ts=T0, kind="k", actor_id="", source_id="shelf",
                          payload={"data": {"wrote": ["a"], "used": ["b"]}})
        self.assertEqual((declared_write(both), declared_use(both)), ((("a",), ""), ("b",)))
        plain = WorldEvent(seq=1, ts=T0, kind="k", actor_id="", source_id="shelf", payload={"data": "text"})
        self.assertIsNone(declared_write(plain))
        self.assertEqual(declared_use(plain), ())


class WhatAFollowUpIsTests(Base):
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

    def test_the_writers_own_later_repeat_or_withdrawal_is_not_a_follow_up_while_its_later_read_or_citation_is(
        self,
    ) -> None:
        # The writer's own record counts only when it declares that it used the thing, in another burst.
        w = self.world()
        post = w.put("alice", ["post-1"], wake(1), place="talk-7")
        w.touch("alice", ["post-1"], wake(2))  # acts on it again (repeats, withdraws, marks): about it, no use
        w.put("alice", ["reply-1"], wake(3), place="post-1", about=("post-1",))  # adds under her own thing
        w.put("alice", ["post-1"], wake(4), about=("post-1",))  # writes the same thing again
        w.put("alice", ["line-2"], wake(5), place="talk-7", about=("post-1",))  # writes in the same place
        w.used_and_passed_on("alice", ["post-1"], wake(1))  # takes it in, but in the burst that wrote it
        self.assertEqual(w.follow_ups(post), [])
        read = w.used_and_passed_on("alice", ["post-1"], wake(6))  # comes back, takes it in, and it leads on
        cited = w.put("alice", ["line-9"], wake(7), place="talk-9", cites=("post-1",))  # cites it somewhere else
        w.put("bob", ["line-10"], wake(8), place="talk-9")  # and gets an answer there
        self.assertEqual(w.follow_ups(post), [read.event_id, cited.event_id])
        # For anyone else, being about the thing is enough.
        touched = w.touch("bob", ["post-1"], wake(9))
        self.assertEqual(w.follow_ups(post), [read.event_id, cited.event_id, touched.event_id])

    def test_the_writer_only_citing_its_own_thing_as_a_cause_has_not_used_it(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        stirred = w.look("alice", [], {"kind": "owner", "ref_id": "line-1"})
        w.look("alice", [], after(stirred))
        w.look("alice", [], wake(2))  # another burst, about nothing
        self.assertEqual(w.follow_ups(said), [])

    def test_a_later_write_that_names_the_thing_or_is_put_into_it_is_a_follow_up_only_from_someone_else(self) -> None:
        w = self.world()
        post = w.put("alice", ["post-1"], wake(1))
        under = w.put("bob", ["reply-1"], wake(2), place="post-1")  # the thing left is where bob writes
        w.put("alice", ["post-1"], wake(3))  # alice rewrites the same thing in another burst
        over = w.put("bob", ["post-1"], wake(4))  # bob rewrites it
        self.assertEqual(w.follow_ups(post), [under.event_id, over.event_id])

    def test_two_writes_that_declare_no_place_are_not_in_the_same_place(self) -> None:
        w = self.world()
        one = w.put("alice", ["note-1"], wake(1))
        w.put("bob", ["note-2"], wake(2))
        self.assertEqual(w.follow_ups(one), [])
        self.assertEqual(w.counts(), {"shelf": (2, 0)})

    def test_another_partys_event_counts_even_when_its_cause_chain_runs_back_through_the_write(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", [], after(note))  # the writer's next step of the same burst
        chained = w.look("bob", [], after(note))  # bob's cause is the write: it traces back to the same wake
        self.assertEqual(w.sub.root_cause(chained.event_id), wake(1))
        deeper = w.look("bob", ["note-1"], after(chained))  # further down the same chain, about the thing
        woken = w.look("carol", [], {"kind": "peer", "ref_id": note.event_id})  # a new burst the write set off
        unrelated = w.look("carol", [], after(woken))  # its cause is `woken`, and it names nothing
        self.assertEqual(w.follow_ups(note), [chained.event_id, deeper.event_id, woken.event_id])
        self.assertNotIn(unrelated.event_id, w.follow_ups(note))
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

    def test_an_event_whose_cause_cites_the_thing_left_is_a_follow_up(self) -> None:
        w = self.world()
        said = w.put("alice", ["line-1"], wake(1), place="talk-7")
        answered = w.look("bob", [], {"kind": "peer", "ref_id": "line-1"})  # cites the message, names nothing else
        elsewhere = w.look("bob", [], {"kind": "peer", "ref_id": "line-0"})  # cites something else
        herself = w.look("alice", [], {"kind": "owner", "ref_id": "line-1"})  # the writer citing her own line
        self.assertEqual(w.follow_ups(said), [answered.event_id])
        self.assertNotIn(elsewhere.event_id, w.follow_ups(said))
        self.assertNotIn(herself.event_id, w.follow_ups(said))
        self.assertEqual(world_writes(w.sub.events_since())[0].first_follow_up, answered)

    def test_a_wake_or_timer_id_never_points_at_a_thing(self) -> None:
        # Finding H: only a cause that cites things or records can point at what a write left.
        w = self.world()
        made = w.put("alice", ["wake-9", "t-9", "feed-9"], wake(1))
        w.look("bob", [], {"kind": "wake", "ref_id": "wake-9"})
        w.look("bob", [], {"kind": "timer", "ref_id": "t-9", "created_by": "owner"})
        w.look("bob", [], {"kind": "exogenous", "ref_id": "feed-9"})
        self.assertEqual(w.follow_ups(made), [])
        cited = [w.look("bob", [], {"kind": kind, "ref_id": "wake-9"}) for kind in ("event", "owner", "peer")]
        self.assertEqual(w.follow_ups(made), [ev.event_id for ev in cited])

    def test_a_failed_later_event_is_not_a_follow_up(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1), place="talk-7")
        failed = w.look("bob", ["note-1"], wake(2), fail=True)  # about the thing, but it did not succeed
        self.assertFalse(failed.payload["ok"])
        w.look("bob", [], {"kind": "peer", "ref_id": note.event_id}, fail=True)  # caused by the write, failed
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.counts(), {"shelf": (1, 0)})
        worked = w.look("bob", ["note-1"], wake(3))
        self.assertEqual(w.follow_ups(note), [worked.event_id])
        self.assertEqual(w.counts(), {"shelf": (1, 1)})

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

    def test_a_record_whose_own_time_is_earlier_than_the_write_is_not_a_follow_up(self) -> None:
        # Finding E: recorded later is not enough. The substrate makes no such record, so it is made here.
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1), place="talk-7")
        outside = {"kind": "exogenous", "ref_id": "line-0"}
        late = replace(note, seq=note.seq + 1, event_id="late", ts=note.ts - 5.0, kind="object.exogenous", actor_id="",
                       action="", caused_by=outside, payload={"data": {"wrote": ["line-0"], "wrote_in": "talk-7"}})
        events = [*w.sub.events_since(), late]
        self.assertEqual(follow_ups(events, note), ())
        self.assertEqual(write_follow_up_counts(events), {"shelf": (1, 0)})
        at_once = w.record(["note-1"], outside, ts=note.ts)
        self.assertEqual(w.follow_ups(note), [at_once.event_id])

    def test_a_thing_named_through_the_addresses_alone_is_touched(self) -> None:
        w = self.world()
        made = w.put("alice", ["thing://a"], wake(1))
        w.sub.invoke_object("bob", "shelf", "look", {}, uris=["thing://a"], caused_by=wake(2))
        seen = w.sub.events_since()[-1]
        self.assertEqual((seen.target_ids, seen.uris), ((), ("thing://a",)))
        self.assertEqual(w.follow_ups(made), [seen.event_id])

    def test_follow_ups_cross_objects_by_the_declared_identifier_alone(self) -> None:
        w = self.world("bench", "window")
        made = w.put("alice", ["thing://a"], wake(1), obj="bench")
        seen = w.look("bob", ["thing://a"], wake(2), obj="window")
        self.assertEqual(w.follow_ups(made), [seen.event_id])
        self.assertEqual(w.counts(), {"bench": (1, 1)})  # counted where the write was made

    def test_a_record_before_the_write_at_the_same_time_is_not_a_follow_up(self) -> None:
        records = [ev(1, "before", "bob", wake(1), about=("note-1",), ts=T0),
                   ev(2, "w", "alice", wake(2), wrote=("note-1",), ts=T0),
                   ev(3, "after", "bob", wake(3), about=("note-1",), ts=T0)]
        self.assertEqual([e.event_id for e in follow_ups(records, "w")], ["after"])
        self.assertEqual(world_writes(records)[0].first_follow_up, records[2])

    def test_each_way_another_party_touches_a_write_is_enough_by_itself_in_every_reading(self) -> None:
        write = ev(1, "w", "alice", wake(1), wrote=("note-1",), wrote_in="talk-7")
        b = wake(2)
        routes = {
            "its cause is the write": ev(2, "t", "bob", {"kind": "event", "ref_id": "w"}),
            "its cause is the thing": ev(2, "t", "bob", {"kind": "peer", "ref_id": "note-1"}),
            "it is about the thing": ev(2, "t", "bob", b, about=("note-1",)),
            "it carries the address": ev(2, "t", "bob", b, uris=("note-1",)),
            "it declares it used the thing": ev(2, "t", "bob", b, used=("note-1",)),
            "it writes the same thing": ev(2, "t", "bob", b, wrote=("note-1",)),
            "it writes under the thing": ev(2, "t", "bob", b, wrote=("line-2",), wrote_in="note-1"),
            "it adds content in the place": ev(2, "t", "bob", b, wrote=("line-2",), wrote_in="talk-7"),
        }
        for route, touch in routes.items():
            with self.subTest(route=route):
                records = [write, touch]
                self.assertEqual(follow_ups(records, "w"), (touch,))
                judged = world_writes(records)[0]
                self.assertEqual((judged.first_follow_up, judged.followed_since), (touch, touch))
                writes, followed = write_follow_up_counts(records)["shelf"]
                self.assertEqual((writes, followed), (len(world_writes(records)), 1))
                field = ObjectiveBroadcastField()
                field.set_write_counts("shelf", writes, followed)
                self.assertEqual(field.vector("shelf")["follow_up"], 1 / writes)
        nothing = ev(2, "t", "bob", b, about=("note-2",), uris=("note-3",), used=("note-4",), wrote=("line-2",),
                     wrote_in="talk-8")
        self.assertEqual(follow_ups([write, nothing], "w"), ())
        self.assertIsNone(world_writes([write, nothing])[0].first_follow_up)

    def test_a_later_follow_up_from_another_party_never_replaces_the_earliest(self) -> None:
        records = [ev(1, "w", "alice", wake(1), wrote=("note-1",), wrote_in="talk-7"),
                   ev(2, "first", "bob", wake(2), about=("note-1",)),
                   ev(3, "by-cause", "carol", {"kind": "event", "ref_id": "w"}),
                   ev(4, "by-thing", "bob", wake(3), used=("note-1",)),
                   ev(5, "in-place", "carol", wake(4), wrote=("line-2",), wrote_in="talk-7")]
        self.assertEqual(follow_ups(records, "w"), tuple(records[1:]))
        for upto in range(2, len(records) + 1):
            judged = world_writes(records[:upto])[0]
            self.assertEqual((judged.first_follow_up, judged.followed_since), (records[1], records[1]))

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
        self.assertEqual((writes[0].wrote, writes[0].wrote_in, writes[0].burst), (("a-1",), "talk-7", "wake-1"))

    def test_the_judgement_needs_only_the_records(self) -> None:
        w = self.world()
        a = w.put("alice", ["a-1"], wake(1), place="talk-7")
        w.look("alice", ["a-1"], after(a))
        w.put("bob", ["b-1"], wake(2), place="talk-7")
        w.arrive(["x-1"], "talk-7", "x-1")
        live = world_writes(w.sub.events_since())
        lines = (w.sub.persist_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        from_disk = world_writes(reversed([WorldEvent.from_dict(json.loads(line)) for line in lines]))  # any order in
        self.assertEqual(len(live), 2)
        self.assertEqual(
            [(x.event.event_id, x.wrote, x.wrote_in, x.burst, x.first_follow_up and x.first_follow_up.event_id)
             for x in live],
            [(x.event.event_id, x.wrote, x.wrote_in, x.burst, x.first_follow_up and x.first_follow_up.event_id)
             for x in from_disk])
        with self.assertRaises(ValueError):
            follow_ups(w.sub.events_since(), "ev-not-there")
        with self.assertRaises(ValueError):
            follow_ups(w.sub.events_since(), w.sub.events_since()[0])  # a registration is not a write


class OwnUseCountsOnlyOnceItLeadsToSomeoneElseTests(Base):
    """The writer using its own thing is a follow-up only once that burst left something others followed."""

    @staticmethod
    def chain(w: World) -> list[WorldEvent]:
        """Three writes by one agent in three bursts, each citing the one before."""
        first = w.put("alice", ["a-1"], wake(1))
        second = w.put("alice", ["a-2"], wake(2), cites=("a-1",))
        third = w.put("alice", ["a-3"], wake(3), cites=("a-2",))
        return [first, second, third]

    def test_a_chain_of_own_citations_with_no_other_party_never_yields_a_follow_up(self) -> None:
        w = self.world()
        links = self.chain(w)
        for n in range(4, 30):  # however long she goes on citing herself and re-reading
            links.append(w.put("alice", [f"a-{n}"], wake(n), cites=(f"a-{n - 1}",)))
            w.look("alice", ["a-1", f"a-{n}"], wake(100 + n))
        self.assertEqual([w.follow_ups(link) for link in links], [[]] * len(links))
        self.assertEqual(w.counts(), {"shelf": (len(links), 0)})
        self.assertEqual({(x.first_follow_up, x.followed_since) for x in world_writes(w.sub.events_since())},
                         {(None, None)})

    def test_once_another_party_follows_the_last_link_every_link_back_to_the_first_has_a_follow_up(self) -> None:
        w = self.world()
        first, second, third = self.chain(w)
        self.assertEqual(w.counts(), {"shelf": (3, 0)})
        picked_up = w.touch("bob", ["a-3"], wake(9))
        self.assertEqual(w.follow_ups(third), [picked_up.event_id])
        self.assertEqual(w.follow_ups(second), [third.event_id])  # her citing it is the follow-up, now that it led on
        self.assertEqual(w.follow_ups(first), [second.event_id])
        self.assertEqual(w.counts(), {"shelf": (3, 3)})
        writes = world_writes(w.sub.events_since())
        self.assertEqual([x.first_follow_up for x in writes], [second, third, picked_up])
        self.assertEqual([x.followed_since for x in writes], [picked_up] * 3)  # all from the moment bob came

    def test_an_own_later_burst_that_used_the_thing_but_left_nothing_does_not_count(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        w.look("alice", ["note-1"], wake(2))  # reads it and leaves nothing
        w.look("alice", ["note-1"], wake(3))
        other = w.put("alice", ["note-2"], wake(4))  # another burst leaves something that is followed
        w.touch("bob", ["note-2"], wake(5))
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.follow_ups(other), [w.sub.events_since()[-1].event_id])
        self.assertEqual(w.counts(), {"shelf": (2, 1)})

    def test_an_own_later_burst_that_used_the_thing_and_left_something_nobody_followed_does_not_count(self) -> None:
        w = self.world()
        note = w.put("alice", ["note-1"], wake(1))
        used = w.look("alice", ["note-1"], wake(2))
        w.put("alice", ["out-1"], after(used))  # left in the using burst, and nobody picks it up
        self.assertEqual(w.follow_ups(note), [])
        # What that burst had left before the use does not ground it either.
        early = w.put("alice", ["early-1"], wake(3))
        w.touch("bob", ["early-1"], wake(4))
        w.look("alice", ["note-1"], after(early))
        self.assertEqual(w.follow_ups(note), [])
        # A failed pick-up, or one by a record nobody is known to have done, is no pick-up.
        w.look("bob", ["out-1"], wake(5), fail=True)
        w.record(["out-1"], None)
        self.assertEqual(w.follow_ups(note), [])
        self.assertEqual(w.counts(), {"shelf": (3, 1)})

    def test_only_what_the_same_agent_left_in_that_burst_grounds_its_use(self) -> None:
        records = [ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                   ev(2, "use", "alice", wake(2), used=("note-1",)),
                   ev(3, "bobs", "bob", wake(2), wrote=("out-b",)),  # another agent under the same wake id
                   ev(4, "seen-b", "carol", wake(3), about=("out-b",))]
        self.assertEqual(follow_ups(records, "w"), ())
        self.assertIsNone(world_writes(records)[0].followed_since)
        records += [ev(5, "hers", "alice", wake(2), wrote=("out-a",)),
                    ev(6, "seen-a", "carol", wake(4), about=("out-a",))]
        self.assertEqual(follow_ups(records, "w"), (records[1],))
        self.assertEqual(world_writes(records)[0].followed_since, records[5])

    def test_a_later_use_that_led_on_counts_though_the_first_use_never_did(self) -> None:
        records = [ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                   ev(2, "use-1", "alice", wake(2), used=("note-1",)),
                   ev(3, "out-1", "alice", wake(2), wrote=("x-1",)),  # nobody ever picks this up
                   ev(4, "use-2", "alice", wake(3), used=("note-1",)),
                   ev(5, "out-2", "alice", wake(3), wrote=("x-2",)),
                   ev(6, "seen-2", "bob", wake(4), about=("x-2",))]
        judged = world_writes(records)[0]
        self.assertEqual((judged.first_follow_up, judged.followed_since), (records[3], records[5]))
        self.assertEqual(follow_ups(records, "w"), (records[3],))

    def test_followed_since_is_the_earliest_record_at_which_the_write_became_followed(self) -> None:
        records = [ev(1, "w", "alice", wake(1), wrote=("note-1",)),
                   ev(2, "use-1", "alice", wake(2), used=("note-1",)),
                   ev(3, "out-1", "alice", wake(2), wrote=("x-1",)),
                   ev(4, "out-1b", "alice", wake(2), wrote=("x-1b",)),
                   ev(5, "use-2", "alice", wake(3), used=("note-1",)),
                   ev(6, "out-2", "alice", wake(3), wrote=("x-2",)),
                   ev(7, "seen-2", "bob", wake(4), about=("x-2",)),  # the later use leads on first
                   ev(8, "seen-1b", "bob", wake(5), about=("x-1b",)),
                   ev(9, "seen-1", "bob", wake(6), about=("x-1",)),
                   ev(10, "direct", "bob", wake(7), about=("note-1",))]
        since = [world_writes(records[:n])[0].followed_since for n in range(1, len(records) + 1)]
        self.assertEqual(since, [None] * 6 + [records[6]] * 4)
        # Within one burst, too, the first pick-up is the one that counts.
        one_use = [r for r in records if r.event_id not in ("use-2", "out-2", "seen-2", "direct")]
        self.assertEqual(world_writes(one_use)[0].followed_since, records[7])

    def test_an_early_write_turns_followed_when_the_grounding_record_arrives_and_never_turns_back(self) -> None:
        w = self.world()
        first, second, third = self.chain(w)
        w.look("alice", ["a-1"], wake(4))
        picked_up = w.touch("bob", ["a-3"], wake(9))
        w.put("alice", ["a-4"], wake(10), cites=("a-3",))  # the chain goes on, ungrounded again at its end
        w.look("alice", ["a-1", "a-2", "a-3", "a-4"], wake(11))
        w.touch("bob", ["a-1"], wake(12))
        events = w.sub.events_since()
        followed_after_each_record = [
            [x.event.event_id for x in world_writes(events[:n]) if x.followed_since is not None]
            for n in range(len(events) + 1)
        ]
        chain_ids = [first.event_id, second.event_id, third.event_id]
        at_arrival = events.index(picked_up) + 1
        for n, followed in enumerate(followed_after_each_record):
            self.assertEqual(followed, chain_ids if n >= at_arrival else [], n)
        # The record it counts from does not move either once it is set.
        self.assertEqual([x.followed_since for x in world_writes(events)][:3], [picked_up] * 3)

    def test_the_share_reading_reflects_a_chain_being_grounded(self) -> None:
        w = self.world()
        field = ObjectiveBroadcastField()
        self.chain(w)
        w.look("alice", ["a-1", "a-2", "a-3"], wake(4))
        field.set_write_counts("shelf", *w.counts()["shelf"])
        self.assertEqual(field.vector("shelf")["follow_up"], 0.0)
        w.touch("bob", ["a-3"], wake(9))
        field.set_write_counts("shelf", *w.counts()["shelf"])
        self.assertEqual(field.vector("shelf")["follow_up"], 1.0)
        w.put("alice", ["a-4"], wake(10), cites=("a-3",))  # one more link nobody has followed yet
        field.set_write_counts("shelf", *w.counts()["shelf"])
        self.assertEqual(field.vector("shelf")["follow_up"], 3 / 4)


def conversation(w: World, first: str, second: str) -> None:
    """Three writes at `shelf`; one is answered, one is used in a later burst, one is never touched."""
    said = w.put(first, ["line-1"], wake(1), place="talk-7")
    w.look(first, ["line-1"], after(said))
    w.put(second, ["line-2"], wake(2), place="talk-7")
    w.put(first, ["draft-1"], wake(3))
    w.look(second, ["draft-1"], wake(4))


def measured(w: World, field: ObjectiveBroadcastField) -> ObjectiveBroadcastField:
    """What a host does at the end of a window: report the counts from the records, and calibrate the rest."""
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
        self.assertEqual(follow_up_share(0, 0), 0.0)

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
        self.assertGreater(after_read, before)
        self.assertEqual(after_read, 1.0)  # the one write there has been read

    def test_the_reading_is_the_share_so_far_and_never_stalls(self) -> None:
        w = self.world()
        field = self.field(w)
        shares = []
        for n in range(1, 5):  # each round: one write that gets read, then one that does not
            w.put("alice", [f"read-{n}"], wake(10 * n))
            w.look("bob", [f"read-{n}"], wake(10 * n + 1))
            w.put("alice", [f"unread-{n}"], wake(10 * n + 2))
            writes, followed = w.counts()["shelf"]
            self.assertEqual((writes, followed), (2 * n, n))
            field.set_write_counts("shelf", writes, followed)
            shares.append(field.vector("shelf")["follow_up"])  # read straight away, no window closed
        self.assertEqual(shares, [0.5, 0.5, 0.5, 0.5])
        for n in range(1, 5):  # the unread ones are read later: the reading is the new share at once
            w.look("bob", [f"unread-{n}"], wake(100 + n))
            field.set_write_counts("shelf", *w.counts()["shelf"])
            self.assertEqual(field.vector("shelf")["follow_up"], (4 + n) / 8)
        before = field.to_dict()["objects"]["shelf"]
        for _ in range(5):  # closing windows neither moves it nor holds it back
            field.update_calibration("shelf")
            self.assertEqual(field.vector("shelf")["follow_up"], 1.0)
        after_windows = field.to_dict()["objects"]["shelf"]
        self.assertEqual((after_windows["writes"], after_windows["followed"]), (before["writes"], before["followed"]))

    def test_the_reading_does_not_depend_on_which_agent_wrote(self) -> None:
        fields = []
        for first, second in (("alice", "bob"), ("bob", "alice"), ("an-agent-of-another-kind", "x")):
            w = self.world()
            field = self.field(w)
            conversation(w, first, second)
            self.assertEqual(w.counts(), {"shelf": (3, 2)})
            fields.append(measured(w, field))
        self.assertEqual(fields[0].vector("shelf")["follow_up"], 2 / 3)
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
        w.sub.emit_event(WorldEvent(seq=0, ts=w.clock(), kind="object.exogenous", actor_id="", source_id="shelf",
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
        self.assertEqual(field.vector("shelf")["follow_up"], 0.5)

    def test_a_field_saved_before_this_reading_existed_still_loads(self) -> None:
        self.assertNotEqual(SCHEMA, "objective-broadcast-v1")  # the new format has its own schema string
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
        field.set_write_counts("shelf", 3, 2)
        self.assertEqual(field.vector("shelf")["follow_up"], 2 / 3)
        self.assertEqual(field.to_dict()["schema"], SCHEMA)  # written back in the new format
        again = ObjectiveBroadcastField.from_dict(json.loads(json.dumps(field.to_dict())))
        self.assertEqual(again.snapshot_hash(), field.snapshot_hash())
        with self.assertRaises(ValueError):  # the new schema does not take the old row width
            ObjectiveBroadcastField.from_dict({**saved, "schema": SCHEMA})
        self.assertEqual(again.vector("shelf")["follow_up"], 2 / 3)
        for broken in ({"writes": 1, "followed": 2}, {"writes": -1}, {"followed": True}):
            raw = json.loads(json.dumps(field.to_dict()))
            raw["objects"]["shelf"].update(broken)
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                ObjectiveBroadcastField.from_dict(raw)


if __name__ == "__main__":
    unittest.main()
