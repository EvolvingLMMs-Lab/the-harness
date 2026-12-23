"""When a use of the model was 爽, settled from the records alone (design section 7.3).

Small constructed records, no model. `ev` builds a bare event record at second `seq` (or `ts`) after T0;
`thought` one use of the model in the burst `wake-<n>`. What a write or a follow-up is belongs to
`test_v2_follow_ups`; here it is only used.
"""

from __future__ import annotations

import itertools
import json
import random
import tempfile
import unittest
from pathlib import Path

from harness_agent.memory.thought_settlement import (
    BY_EVENT,
    BY_THOUGHT,
    BY_WAITING,
    NOT_SHUANG,
    PENDING,
    SHUANG,
    SettlementLog,
    Thought,
    ThoughtLog,
    settle,
    settlement_changes,
)
from harness_agent.places.world_substrate import SharedSubstrate, WorldEvent
from test_v2_follow_ups import T0, Clock, Shelf, ev, wake

FROM_OUTSIDE = {"kind": "exogenous", "ref_id": "feed"}


def thought(n: int, ts: float, *, agent: str = "alice", needed: bool = True, name: str = "") -> Thought:
    return Thought(name or f"think-{n}", agent, T0 + ts, f"wake-{n}", needed)


def at(seq: int, ts: float, event_id: str, actor: str, cause: dict[str, str] | None, **kw: object) -> WorldEvent:
    return ev(seq, event_id, actor, cause, ts=T0 + ts, **kw)


def history(waited: float, *, place: str = "", start: float = 0.0, seq: int = 1, name: str = "old",
            by: str = "zed") -> list[WorldEvent]:
    """A write in `place` that was followed after `waited` seconds."""
    return [at(seq, start, name, by, wake(900), wrote=(f"{name}-thing",), wrote_in=place),
            at(seq + 1, start + waited, f"{name}-read", "yan", wake(901), about=(f"{name}-thing",))]


class Base(unittest.TestCase):
    def state(self, thoughts: list[Thought], events: list[WorldEvent], now: float, name: str | None = None) -> str:
        return settle(thoughts, events, T0 + now)[name or thoughts[0].thought_id].state

    def changes(self, thoughts: list[Thought], events: list[WorldEvent], now: float) -> list[tuple[object, ...]]:
        return [(c.thought_id, c.before, c.after, c.ts - T0, c.by, c.ref_id)
                for c in settlement_changes(thoughts, events, T0 + now)]


class ShuangTests(Base):
    def test_needed_and_followed_is_shuang_from_the_record_that_followed_it(self) -> None:
        t = thought(1, 0.5)
        events = [ev(1, "w", "alice", wake(1), wrote=("note",)), ev(2, "other", "bob", wake(2)),
                  ev(3, "read", "bob", wake(2), about=("note",))]
        self.assertEqual(settle([t], events[:2], T0 + 50)["think-1"].decided, None)
        self.assertEqual(self.state([t], events, 2.9), PENDING)  # the record is not there before its time
        self.assertEqual(self.changes([t], events, 3), [("think-1", PENDING, SHUANG, 3.0, BY_EVENT, "read")])

    def test_one_followed_write_out_of_several_is_enough_and_the_first_decides(self) -> None:
        events = [ev(1, "w1", "alice", wake(1), wrote=("a",)), ev(2, "w2", "alice", wake(1), wrote=("b",)),
                  ev(3, "r2", "bob", wake(2), about=("b",)), ev(4, "r1", "bob", wake(2), about=("a",))]
        self.assertEqual(self.changes([thought(1, 0.5)], events, 99),
                         [("think-1", PENDING, SHUANG, 3.0, BY_EVENT, "r2")])

    def test_a_thought_that_was_not_needed_is_never_shuang(self) -> None:
        events = [ev(1, "w", "alice", wake(1), wrote=("note",)), ev(2, "read", "bob", wake(2), about=("note",))]
        t = thought(1, 0.5, needed=False)
        for now in (0.5, 1, 2, 99):
            self.assertEqual(self.changes([t], events, now),
                             [("think-1", PENDING, NOT_SHUANG, 0.5, BY_THOUGHT, "think-1")])

    def test_the_agents_own_immediately_following_action_does_not_make_it_shuang(self) -> None:
        events = [ev(1, "w", "alice", wake(1), wrote=("note",)),
                  ev(2, "next", "alice", {"kind": "event", "ref_id": "w"}, about=("note",), used=("note",)),
                  ev(3, "again", "alice", wake(1), wrote=("more",), used=("note",))]
        self.assertEqual(self.state([thought(1, 0.5)], events, 99), PENDING)

    def test_a_thought_is_settled_no_earlier_than_it_happened(self) -> None:
        events = [ev(1, "w", "alice", wake(1), wrote=("note",)), ev(2, "read", "bob", wake(2), about=("note",))]
        self.assertEqual(self.changes([thought(1, 5)], events, 4), [])
        self.assertEqual(self.changes([thought(1, 5)], events, 9),
                         [("think-1", PENDING, SHUANG, 5.0, BY_EVENT, "read")])

    def test_only_writes_of_the_same_agent_in_the_same_burst_count(self) -> None:
        events = [ev(1, "mine", "alice", wake(1), wrote=("a",)), ev(2, "later", "alice", wake(2), wrote=("b",)),
                  ev(3, "bobs", "bob", wake(1), wrote=("c",)),  # another agent under the same id
                  ev(4, "read", "carol", wake(3), about=("b", "c"))]
        self.assertEqual(self.state([thought(1, 0.5)], events, 99), NOT_SHUANG)  # "a" waited longer than any did
        self.assertEqual(self.state([thought(2, 1.5)], events, 99), SHUANG)
        self.assertEqual(self.state([thought(1, 0.5, agent="bob")], events, 99), SHUANG)

    def test_a_reply_the_other_party_continued_is_shuang(self) -> None:
        def line(seq: int, name: str) -> WorldEvent:
            return ev(seq, name, "", FROM_OUTSIDE, wrote=(name,), wrote_in="talk-7")

        came = line(1, "hello")
        reply = ev(3, "reply", "alice", wake(1), wrote=("line-2",), wrote_in="talk-7")
        elsewhere = ev(4, "elsewhere", "", FROM_OUTSIDE, wrote=("x",), wrote_in="talk-8")
        t = thought(1, 2)
        self.assertEqual(self.state([t], [came, reply, elsewhere], 99), PENDING)
        self.assertEqual(self.changes([t], [came, reply, elsewhere, line(5, "and-then")], 99),
                         [("think-1", PENDING, SHUANG, 5.0, BY_EVENT, "and-then")])

    def test_a_chain_of_own_uses_settles_every_link_when_another_party_follows_the_last(self) -> None:
        thoughts = [thought(n, n - 0.5) for n in (1, 2, 3)]
        events = [ev(1, "w1", "alice", wake(1), wrote=("a",)),
                  ev(2, "w2", "alice", wake(2), wrote=("b",), used=("a",)),
                  ev(3, "w3", "alice", wake(3), wrote=("c",), used=("b",))]
        self.assertEqual({s.state for s in settle(thoughts, events, T0 + 99).values()}, {PENDING})
        events.append(ev(4, "read", "bob", wake(9), about=("c",)))
        self.assertEqual(self.changes(thoughts, events, 99),
                         [(f"think-{n}", PENDING, SHUANG, 4.0, BY_EVENT, "read") for n in (1, 2, 3)])

    def test_shuang_never_changes_afterwards(self) -> None:
        events = [ev(1, "w", "alice", wake(1), wrote=("a", ), wrote_in="talk"),
                  ev(2, "w-b", "alice", wake(1), wrote=("b",), wrote_in="talk"),
                  ev(3, "read", "bob", wake(2), about=("a",))]
        t, settled = thought(1, 0.5), ("think-1", PENDING, SHUANG, 3.0, BY_EVENT, "read")
        more = [ev(4, "next", "alice", wake(3), about=("a",)), ev(5, "failed", "bob", wake(4)),
                ev(6, "again", "bob", wake(5), wrote=("c",), wrote_in="talk")]
        for n in range(len(more) + 1):
            for now in (3, 6, 1e6):  # "b" waits for ever, bursts go by, others come again
                self.assertEqual(self.changes([t], events + more[:n], now), [settled])


class NothingLeftTests(Base):
    def test_a_thought_that_left_nothing_is_not_shuang_only_once_its_burst_is_over(self) -> None:
        t = thought(1, 1.5)
        events = [ev(1, "look", "alice", wake(1)), ev(2, "look-2", "alice", wake(1)),
                  ev(3, "bobs", "bob", wake(2)),  # another agent's burst says nothing about hers
                  ev(4, "came", "", FROM_OUTSIDE)]
        self.assertEqual(self.state([t], events, 1e6), PENDING)
        events.append(ev(5, "woken", "alice", wake(3)))
        self.assertEqual(self.state([t], events, 4.9), PENDING)
        self.assertEqual(self.changes([t], events, 5), [("think-1", PENDING, NOT_SHUANG, 5.0, BY_EVENT, "woken")])

    def test_a_later_burst_shows_in_its_first_thought_too(self) -> None:
        t, later = thought(1, 1), thought(2, 7)
        self.assertEqual(self.changes([t, later], [], 7), [])
        self.assertEqual(self.changes([t, later], [], 7.1), [("think-1", PENDING, NOT_SHUANG, 7.0, BY_THOUGHT, "think-2")])
        self.assertEqual(self.state([t, thought(1, 7, name="same burst")], [], 99), PENDING)
        self.assertEqual(self.state([t, thought(2, 7, agent="bob")], [], 99), PENDING)

    def test_an_action_with_any_other_kind_of_cause_does_not_begin_a_burst(self) -> None:
        start = ev(1, "start", "alice", wake(1))
        for cause in ({"kind": "event", "ref_id": "start"}, {"kind": "owner", "ref_id": "line-1"},
                      {"kind": "peer", "ref_id": "line-1"}, {"kind": "timer", "ref_id": "t-1", "created_by": "agent"},
                      FROM_OUTSIDE):
            with self.subTest(kind=cause["kind"]):
                events = [start, ev(3, "goes-on", "alice", cause)]
                self.assertEqual(self.state([thought(1, 2)], events, 99), PENDING)

    def test_an_earlier_burst_still_going_on_does_not_end_a_later_one(self) -> None:
        events = [ev(1, "first", "alice", wake(1)), ev(4, "first-goes-on", "alice", wake(1))]
        self.assertEqual(self.state([thought(2, 2)], events, 99), PENDING)

    def test_a_write_left_after_the_burst_was_over_can_still_make_it_shuang(self) -> None:
        events = [ev(1, "start", "alice", wake(1)), ev(2, "woken", "alice", wake(2)),
                  ev(3, "ended", "", {"kind": "event", "ref_id": "start"}, wrote=("out",)),
                  ev(4, "read", "bob", wake(3), about=("out",))]
        self.assertEqual(self.changes([thought(1, 1.5)], events, 99),
                         [("think-1", PENDING, NOT_SHUANG, 2.0, BY_EVENT, "woken"),
                          ("think-1", NOT_SHUANG, SHUANG, 4.0, BY_EVENT, "read")])


class WaitingTests(Base):
    """A write is given up once it has waited longer than the longest wait known for its place."""

    def one(self, *, place: str = "", source: str = "") -> list[WorldEvent]:
        """alice writes at 100 in burst 1 and begins burst 2 at 101."""
        wrote = at(50, 100, "w", "alice", wake(1), wrote=("note",), wrote_in=place)
        if source:
            wrote = WorldEvent.from_dict({**wrote.to_dict(), "source_id": source})
        return [wrote, at(51, 101, "woken", "alice", wake(2))]

    def test_it_is_given_up_only_after_waiting_longer_than_the_longest_in_its_place(self) -> None:
        events = [*history(5, place="talk", name="short"), *history(20, place="talk", start=10, seq=3, name="long"),
                  *history(3, place="talk", start=40, seq=5, name="last"),
                  *history(50, place="other", start=45, seq=7, name="elsewhere"), *self.one(place="talk")]
        t = [thought(1, 99)]
        self.assertEqual(self.state(t, events, 120), PENDING)  # exactly as long is not longer
        self.assertEqual(self.changes(t, events, 120.5), [("think-1", PENDING, NOT_SHUANG, 120.0, BY_WAITING, "w")])

    def test_without_a_declared_place_the_place_is_the_object_it_was_written_on(self) -> None:
        events = [*history(5), *history(30, place="talk", start=6, seq=3, name="talked"), *self.one()]
        self.assertEqual(self.state([thought(1, 99)], events, 105.5), NOT_SHUANG)  # the history of "shelf": 5
        elsewhere = [*history(5), *history(30, place="talk", start=6, seq=3, name="talked"), *self.one(source="desk")]
        self.assertEqual(self.state([thought(1, 99)], elsewhere, 130), PENDING)  # none at "desk": the longest, 30
        self.assertEqual(self.state([thought(1, 99)], elsewhere, 130.5), NOT_SHUANG)

    def test_a_place_without_history_uses_the_longest_wait_in_the_whole_record(self) -> None:
        events = [*history(5, place="one"), *history(30, place="two", start=6, seq=3, name="b"), *self.one(place="new")]
        self.assertEqual(self.state([thought(1, 99)], events, 130), PENDING)
        self.assertEqual(self.state([thought(1, 99)], events, 130.5), NOT_SHUANG)

    def test_without_any_history_it_is_never_given_up(self) -> None:
        unread = at(1, 0, "unread", "alice", wake(900), wrote=("x",), wrote_in="talk")
        self.assertEqual(self.state([thought(1, 99)], [unread, *self.one(place="talk")], 1e9), PENDING)

    def test_a_history_that_appears_while_it_waits_counts_from_then_on(self) -> None:
        t = [thought(1, 99)]
        seen = history(4, place="talk", start=110, seq=60, name="new", by="alice")  # known at 114; "w" has waited 14
        # The place has none and the whole record says 40: the place's own takes over when it appears.
        events = [*history(40, place="far"), *self.one(place="talk"), *seen]
        self.assertEqual(self.state(t, events, 113.9), PENDING)
        self.assertEqual(self.changes(t, events, 114), [("think-1", PENDING, NOT_SHUANG, 114.0, BY_EVENT, "new-read")])
        # Exactly as long as it has waited is not shorter: its time runs out only now.
        as_long = history(14, place="talk", start=100, seq=60, name="new", by="alice")
        events = [*history(40, place="far"), *self.one(place="talk"), *as_long]
        self.assertEqual(self.state(t, events, 114), PENDING)
        self.assertEqual(self.changes(t, events, 115), [("think-1", PENDING, NOT_SHUANG, 114.0, BY_WAITING, "w")])
        # Longer waits elsewhere no longer matter once the place has its own.
        events = [*history(20, place="talk"), *self.one(place="talk"), *history(80, place="far", seq=60, start=30, name="far")]
        self.assertEqual(self.changes(t, events, 120.5)[0][3], 120.0)
        # A longer wait that ends before the time is up moves it.
        slow = [at(10, 60, "slow", "alice", wake(902), wrote=("s",), wrote_in="talk"),
                at(60, 110, "slow-read", "yan", wake(903), about=("s",))]
        events = [*history(20, place="talk"), slow[0], *self.one(place="talk"), slow[1]]
        self.assertEqual(self.changes(t, events, 999)[0][3], 150.0)

    def test_the_wait_of_a_link_in_a_chain_runs_until_another_party_follows(self) -> None:
        chain = [at(1, 0, "link-1", "alice", wake(900), wrote=("a",), wrote_in="talk"),
                 at(2, 2, "link-2", "alice", wake(901), wrote=("b",), used=("a",), wrote_in="other"),
                 at(3, 20, "read", "yan", wake(902), about=("b",))]
        # Her own use came after 2, the other party after 20: the longest wait in "talk" is 20.
        self.assertEqual(self.changes([thought(1, 99)], [*chain, *self.one(place="talk")], 999),
                         [("think-1", PENDING, NOT_SHUANG, 120.0, BY_WAITING, "w")])

    def old_write(self) -> list[WorldEvent]:
        """alice's write carries the time 90 and arrives when the record already stands at 100."""
        return [at(49, 100, "before", "zed", wake(903)),
                at(50, 90, "w", "alice", wake(1), wrote=("note",), wrote_in="talk"),
                at(51, 101, "woken", "alice", wake(2))]

    def test_waiting_is_counted_from_the_writes_own_time_not_from_its_arrival(self) -> None:
        t = [thought(1, 89)]
        self.assertEqual(self.changes(t, [*history(20, place="talk"), *self.old_write()], 999),
                         [("think-1", PENDING, NOT_SHUANG, 110.0, BY_WAITING, "w")])
        # The same for the waits the history is made of: written at 10, arrived at 25, followed at 40.
        old = [at(1, 25, "first", "zed", wake(903)),
               at(2, 10, "h", "alice", wake(900), wrote=("h-thing",), wrote_in="talk"),
               at(3, 40, "h-read", "yan", wake(901), about=("h-thing",))]
        self.assertEqual(self.changes([thought(1, 99)], [*old, *self.one(place="talk")], 999),
                         [("think-1", PENDING, NOT_SHUANG, 130.0, BY_WAITING, "w")])

    def test_a_longest_wait_replaced_before_the_write_was_made_no_longer_counts(self) -> None:
        # The longest in "talk" was 5 and then 20. On arrival "w" has waited 10: longer than 5, not than 20.
        events = [*history(5, place="talk", name="short"), *history(20, place="talk", start=10, seq=3, name="long"),
                  *self.old_write()]
        self.assertEqual(self.changes([thought(1, 89)], events, 999),
                         [("think-1", PENDING, NOT_SHUANG, 110.0, BY_WAITING, "w")])

    def test_when_one_record_raises_the_longest_wait_twice_only_the_last_value_counts(self) -> None:
        # "read" follows both: "a" waited 20, and "b", recorded after it with an older time, 25.
        events = [*history(40, place="far"), *self.one(place="talk"),
                  at(60, 103, "a", "alice", wake(3), wrote=("a-thing",), wrote_in="talk"),
                  at(61, 98, "b", "alice", wake(3), wrote=("b-thing",), wrote_in="talk"),
                  at(62, 123, "read", "yan", wake(901), about=("a-thing", "b-thing"))]
        self.assertEqual(self.changes([thought(1, 99)], events, 999),
                         [("think-1", PENDING, NOT_SHUANG, 125.0, BY_WAITING, "w")])

    def test_a_write_left_exactly_when_the_others_run_out_still_has_to_wait(self) -> None:
        events = [*history(10, place="talk"), at(48, 98, "start", "alice", wake(1)), *self.one(place="talk"),
                  at(52, 110, "ended", "", {"kind": "event", "ref_id": "start"}, wrote=("out",), wrote_in="talk")]
        self.assertEqual(self.changes([thought(1, 97)], events, 999),
                         [("think-1", PENDING, NOT_SHUANG, 120.0, BY_WAITING, "ended")])

    def test_every_write_must_be_given_up_and_the_burst_over(self) -> None:
        old = [*history(10, place="talk"), *history(30, place="room", start=11, seq=3, name="r")]
        two = [at(50, 100, "w1", "alice", wake(1), wrote=("a",), wrote_in="talk"),
               at(51, 101, "w2", "alice", wake(1), wrote=("b",), wrote_in="room")]
        t = [thought(1, 99)]
        self.assertEqual(self.state(t, old + two, 1e6), PENDING)  # no later burst: it may still be going on
        woken = [*old, *two, at(52, 102, "woken", "alice", wake(2))]
        self.assertEqual(self.state(t, woken, 131), PENDING)
        self.assertEqual(self.changes(t, woken, 132), [("think-1", PENDING, NOT_SHUANG, 131.0, BY_WAITING, "w2")])
        late = [*old, *two, at(52, 500, "woken", "alice", wake(2))]
        self.assertEqual(self.changes(t, late, 500), [("think-1", PENDING, NOT_SHUANG, 500.0, BY_EVENT, "woken")])

    def test_a_write_made_while_the_others_are_waited_for_is_waited_for_too(self) -> None:
        events = [*history(10, place="talk"), at(48, 98, "start", "alice", wake(1)), *self.one(place="talk"),
                  at(52, 108, "ended", "", {"kind": "event", "ref_id": "start"}, wrote=("out",), wrote_in="talk")]
        self.assertEqual(self.changes([thought(1, 97)], events, 999),
                         [("think-1", PENDING, NOT_SHUANG, 118.0, BY_WAITING, "ended")])

    def test_not_shuang_turns_shuang_when_a_follow_up_arrives_late(self) -> None:
        events = [*history(5, place="talk"), *self.one(place="talk"), at(60, 300, "read", "bob", wake(5), about=("note",))]
        t = [thought(1, 99)]
        self.assertEqual(self.state(t, events, 299), NOT_SHUANG)
        self.assertEqual(self.changes(t, events, 300),
                         [("think-1", PENDING, NOT_SHUANG, 105.0, BY_WAITING, "w"),
                          ("think-1", NOT_SHUANG, SHUANG, 300.0, BY_EVENT, "read")])
        # The follow-up that comes just as the time runs out is in time.
        in_time = [*events[:-1], at(60, 105, "read", "bob", wake(5), about=("note",))]
        self.assertEqual(self.changes(t, in_time, 999), [("think-1", PENDING, SHUANG, 105.0, BY_EVENT, "read")])


def random_course(rng: random.Random) -> tuple[list[Thought], list[WorldEvent]]:
    """A few agents acting in overlapping bursts, with records that carry old or equal times."""
    thoughts, events, now = [], [], 0.0
    bursts = {"alice": 0, "bob": 0}
    for seq in range(1, rng.randint(5, 45)):
        now += rng.choice((0, 1, 1, 2, 7))
        actor = rng.choice(("alice", "bob", ""))
        if actor and rng.random() < 0.4:
            bursts[actor] += 1
        burst = f"{actor}-{bursts.get(actor, 0) - (rng.random() < 0.15)}"
        cause = {"kind": "wake", "ref_id": burst} if actor else FROM_OUTSIDE
        if events and rng.random() < 0.2:
            cause = {"kind": "event", "ref_id": rng.choice(events).event_id}
        if actor and rng.random() < 0.5:
            thoughts.append(Thought(f"t{seq}", actor, T0 + now, burst, rng.random() < 0.85))
            now += rng.choice((0, 1))
        things = [f"x{n}" for n in range(1, seq)] or ["x0"]
        wrote = (f"x{seq}",) if rng.random() < 0.6 else ()
        events.append(at(seq, now - (rng.random() < 0.1) * 5, f"e{seq}", actor, cause, wrote=wrote,
                         wrote_in=rng.choice(("", "p", "q")) if wrote else "",
                         used=(rng.choice(things),) if rng.random() < 0.3 else (),
                         about=(rng.choice(things),) if rng.random() < 0.2 else ()))
    return thoughts, events


class FromTheRecordsAloneTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_recomputing_from_the_raw_files_gives_the_same_result(self) -> None:
        clock = Clock()
        world = SharedSubstrate(self.root / "me", persist_dir=self.root / "state", clock=clock)
        world.register_object(Shelf("shelf", clock))
        thoughts = ThoughtLog(self.root / "mind" / "thoughts.jsonl")
        log = SettlementLog(self.root / "mind" / "settlements.jsonl")
        for n in range(1, 7):
            thoughts.append(Thought(f"think-{n}", "alice", clock(), f"wake-{n}", n != 5))
            if n != 3:
                world.invoke_object("alice", "shelf", "put", {"things": [f"a-{n}"], "place": f"p-{n % 2}"}, caused_by=wake(n))
            if n in (1, 4):
                world.invoke_object("bob", "shelf", "look", {"about": [f"a-{n}"]}, caused_by=wake(100 + n))
            log.update(thoughts.thoughts(), world.events_since())
        now = clock()
        live = settle(thoughts.thoughts(), world.events_since(), now)
        self.assertEqual({s.state for s in live.values()}, {PENDING, SHUANG, NOT_SHUANG})

        raw = [WorldEvent.from_dict(json.loads(line))
               for line in (self.root / "state" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        again = [Thought(**json.loads(line)) for line in thoughts.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(settle(reversed(again), reversed(raw), now), live)  # in whatever order they are read
        self.assertEqual(settlement_changes(again, raw, raw[-1].ts), log.changes())
        self.assertEqual(SettlementLog(self.root / "again.jsonl").update(again, raw), log.changes())

    def test_replaying_the_records_reproduces_the_log_however_often_it_was_updated(self) -> None:
        seen = set()
        for seed in range(40):
            thoughts, events = random_course(random.Random(seed))
            log = SettlementLog(self.root / f"{seed}.jsonl")
            for n in range(1, len(events) + 1):
                if seed % 2 or n % 5 == 0 or n == len(events):
                    # The thoughts there when the n-th event was recorded.
                    latest = max(e.ts for e in events[:n])
                    log.update([t for t in thoughts if t.ts <= latest], events[:n])
            logged = log.changes()
            self.assertEqual(logged, settlement_changes(thoughts, events, max(e.ts for e in events)), seed)
            for t in thoughts:
                steps = [(c.before, c.after) for c in logged if c.thought_id == t.thought_id]
                self.assertIn(steps, ([], [(PENDING, SHUANG)], [(PENDING, NOT_SHUANG)],
                                      [(PENDING, NOT_SHUANG), (NOT_SHUANG, SHUANG)]))
                seen.add(len(steps))
        self.assertEqual(seen, {0, 1, 2})

    def test_the_state_at_a_time_is_the_last_change_up_to_it(self) -> None:
        thoughts, events = random_course(random.Random(7))
        end = max(e.ts for e in events) + 50
        every = settlement_changes(thoughts, events, end)
        for now in itertools.takewhile(lambda x: x < end, itertools.count(T0 - 0.5)):  # between records
            states = {t.thought_id: PENDING for t in thoughts}
            states.update((c.thought_id, c.after) for c in every if c.ts <= now)
            self.assertEqual({k: s.state for k, s in settle(thoughts, events, now).items()}, states)

    def test_a_record_with_an_old_time_does_not_rewrite_what_was_settled_before_it_arrived(self) -> None:
        events = [*history(5, place="talk"), at(3, 100, "w", "alice", wake(1), wrote=("note",), wrote_in="talk"),
                  at(4, 200, "woken", "alice", wake(2))]
        log = SettlementLog(self.root / "log.jsonl")
        t = [thought(1, 99)]
        first = log.update(t, events)
        self.assertEqual([c.after for c in first], [NOT_SHUANG])
        events.append(at(5, 103, "said earlier, arrived now", "", FROM_OUTSIDE, about=("note",)))
        second = log.update(t, events)
        self.assertEqual([(c.after, c.ts - T0) for c in second], [(SHUANG, 200.0)])
        self.assertEqual(log.changes(), first + second)

    def test_the_log_waits_for_the_next_record_and_is_only_ever_appended_to(self) -> None:
        events = [*history(5, place="talk"), at(3, 100, "w", "alice", wake(1), wrote=("note",), wrote_in="talk"),
                  at(4, 101, "woken", "alice", wake(2))]
        log = SettlementLog(self.root / "log.jsonl")
        t = [thought(1, 99)]
        self.assertEqual(log.update(t, []), [])
        self.assertEqual(log.update(t, events), [])  # the time is not up at the last record
        events.append(at(5, 105, "just then", "zed", wake(9)))
        self.assertEqual(log.update(t, events), [])
        events.append(at(6, 110, "anything", "zed", wake(9)))
        (change,) = log.update(t, events)
        self.assertEqual((change.ts - T0, change.by), (105.0, BY_WAITING))
        before = log.path.read_bytes()
        self.assertEqual(log.update(t, events), [])
        events.append(at(7, 300, "read", "bob", wake(5), about=("note",)))
        log.update(t, events)
        self.assertTrue(log.path.read_bytes().startswith(before))
        self.assertEqual(len(log.changes()), 2)
        with self.assertRaises(ValueError):  # other records: they do not reproduce what is logged
            log.update(t, events[2:])
        with self.assertRaises(ValueError):
            log.update([], events)
        self.assertEqual(len(log.changes()), 2)

    def test_a_line_cut_off_by_a_crash_was_never_recorded(self) -> None:
        log = ThoughtLog(self.root / "thoughts.jsonl")
        log.append(thought(1, 1, name="line\u2028break"))
        with open(log.path, "ab") as fh:
            fh.write(b'{"thought_id": "thi')
        self.assertEqual(log.thoughts(), [thought(1, 1, name="line\u2028break")])
        log.append(thought(2, 2))
        self.assertEqual(ThoughtLog(log.path).thoughts(), [thought(1, 1, name="line\u2028break"), thought(2, 2)])

    def test_malformed_and_repeated_thoughts_are_rejected(self) -> None:
        good = {"thought_id": "t", "agent": "alice", "ts": T0, "burst": "wake-1", "needed": True}
        for bad in ({"thought_id": ""}, {"agent": " alice"}, {"burst": None}, {"ts": float("nan")}, {"ts": True},
                    {"needed": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Thought(**{**good, **bad})
        log = ThoughtLog(self.root / "thoughts.jsonl")
        log.append(Thought(**good))
        with self.assertRaises(ValueError):
            log.append(Thought(**good))
        with self.assertRaises(ValueError):
            settle([Thought(**good), Thought(**good)], [], T0)
        with self.assertRaises(ValueError):
            settle([Thought(**good)], [], float("inf"))


if __name__ == "__main__":
    unittest.main()
