"""Ghost Bot v2 stage 3: the want of each agent for each thing, the decision, and when to look again.

Each test is named after a property the plan lists for stage 3 (PLAN-ghost-bot-v2.md, 段 3), checked on
small constructed inputs against design 7.4. No model is involved; the price comes from a quota period, its
limit and the agent's own record of uses.
"""

from __future__ import annotations

import ast
import inspect
import json
import math
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from harness_agent.tree import subjective_drive as sd
from test_v2_kernel_dag_gate import runtime_loaded_modules

MODULE = Path(sd.__file__)
T0 = 1_000_000.0
DAY = 86400.0


def readings(h: float = 2.0, e: float = 1.0) -> dict[str, float]:
    return {"h_exo": h, "empowerment": e, "follow_up": 0.0}


def looked(*, visits: int = 1, needed: int = 0, shuang: int = 0, not_shuang: int = 0, pending: int = 0,
           last_look: int = 10) -> sd.ThingHistory:
    return sd.ThingHistory(last_look, visits, needed, shuang, not_shuang, pending)


def want_of(history: sd.ThingHistory, *, changes: int = 0, h: float = 2.0, e: float = 1.0, writes: int = 0,
            followed: int = 0, all_changes: int | None = None) -> sd.Want:
    n = changes if all_changes is None else all_changes
    return sd.want(sd.Candidate("x", readings(h, e), changes, writes, followed, n), history)


def guess(h: float, n: int) -> float:
    return (n * 2.0 ** -h + 1) / (n + 2)


class WantTests(unittest.TestCase):
    def test_a_thing_just_looked_at_that_has_not_changed_falls(self) -> None:
        before = sd.want(sd.Candidate("x", readings(), 0), sd.ThingHistory())
        state = sd.DriveState(None, agent_id="a")
        state.record_look("x", position=10)
        after = sd.want(sd.Candidate("x", readings(), 0), state.history("x"))
        self.assertEqual(after.p_changed, 0.0)
        self.assertLess(after.want, before.want)
        # Looking again with nothing new lowers it further: the share of visits that needed thought falls.
        state.record_look("x", position=11)
        self.assertLess(sd.want(sd.Candidate("x", readings(), 0), state.history("x")).want, after.want)

    def test_a_thing_that_changed_more_rises_more(self) -> None:
        wants = [want_of(looked(), changes=a).want for a in range(5)]
        self.assertEqual(wants, sorted(wants))
        self.assertEqual(len(set(wants)), len(wants))
        self.assertAlmostEqual(want_of(looked(), changes=3).p_changed, 1.0 - guess(2.0, 3) ** 3)
        # A thing whose changes carry more unpredictable bits rises faster per change.
        self.assertLess(want_of(looked(), changes=1, h=0.5).want, want_of(looked(), changes=1, h=3.0).want)
        self.assertEqual(want_of(looked(), changes=0, h=0.0, all_changes=9).p_changed, 0.0)
        self.assertEqual(want_of(sd.ThingHistory(), changes=0, all_changes=0).p_changed, 1.0)

    def test_an_arrival_at_a_thing_with_no_unpredictability_measured_yet_raises_the_want(self) -> None:
        # A new world: one look at the thing, h still 0 for want of history; then one change arrives.
        before = want_of(looked(), changes=0, h=0.0, all_changes=1)
        after = want_of(looked(), changes=1, h=0.0, all_changes=2)
        self.assertEqual(before.p_changed, 0.0)
        self.assertEqual(after.guess, 3 / 4)
        self.assertAlmostEqual(after.p_changed, 1 / 4)
        self.assertGreater(after.want, before.want)
        self.assertEqual(want_of(looked(), changes=0, h=0.0, all_changes=0).guess, 1 / 2)

    def test_a_thing_that_changed_many_times_the_same_way_tends_to_zero(self) -> None:
        components = [want_of(looked(), changes=1, h=0.0, all_changes=n).p_changed for n in (1, 10, 100, 10_000, 10**8)]
        self.assertEqual(components, sorted(components, reverse=True))
        self.assertLess(components[-1], 1e-7)
        self.assertAlmostEqual(components[-1], 1 / (10**8 + 2), delta=1e-15)

    def test_the_component_grows_with_the_changes_since_the_last_look(self) -> None:
        for h in (0.0, 0.3, 2.0):
            values = [want_of(looked(), changes=a, h=h, all_changes=50).p_changed for a in range(11)]
            self.assertEqual(values, sorted(values))
            self.assertEqual(len(set(values)), len(values))
            self.assertAlmostEqual(values[3], 1 - guess(h, 50) ** 3)

    def test_a_candidate_with_more_changes_since_its_last_look_than_in_all_is_refused(self) -> None:
        for changes, all_changes in ((3, 2), (1, 0), (0, -1), (0, 2.5)):
            with self.subTest(changes=changes, all_changes=all_changes), self.assertRaises(ValueError):
                sd.want(sd.Candidate("x", readings(), changes, 0, 0, all_changes), looked())

    def test_nothing_but_the_price_depends_on_a_clock(self) -> None:
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(imported & {"time", "datetime", "calendar", "sched", "asyncio"}, imported)
        self.assertEqual(list(inspect.signature(sd.want).parameters), ["candidate", "history"])
        cands = [sd.Candidate("x", readings(), 2, all_changes=2), sd.Candidate("y", readings(1.0, 3.0), 0, 4, 1)]
        history = {"x": looked(), "y": looked(visits=3, needed=2, shuang=1, pending=1)}
        uses = [sd.Use(i + 1, q, T0 + 60.0 * i) for i, q in enumerate((0.5, 0.6, 0.7))]
        tables, prices = [], []
        for now in (T0 + 600.0, T0 + 6 * 3600.0, T0 + 20 * 3600.0):
            prices.append(sd.price(sd.standing(sd.Quota(T0, T0 + DAY, 12), uses, now=now, first_evaluation=T0)))
            table, _, _ = sd.decide([sd.want(c, history[c.thing]) for c in cands], prices[-1])
            tables.append(table)
        self.assertEqual(tables[0], tables[1])
        self.assertEqual(tables[1], tables[2])
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.assertGreater(prices[0], prices[-1])

    def test_shuang_raises_and_not_shuang_or_pending_lower(self) -> None:
        base = looked(visits=2, needed=1, not_shuang=1)
        shuang = looked(visits=3, needed=2, shuang=1, not_shuang=1)
        not_shuang = looked(visits=3, needed=2, not_shuang=2)
        self.assertGreater(want_of(shuang).want, want_of(base).want)
        self.assertLess(want_of(not_shuang).p_used, want_of(base).p_used)
        self.assertLess(want_of(not_shuang).want, want_of(shuang).want)
        # A pending thought sends the agent back (p_need = 1); thoughts that stay pending pull the
        # chance of being used down, as 不爽 ones do.
        one_pending = looked(visits=3, needed=2, not_shuang=1, pending=1)
        two_pending = looked(visits=4, needed=3, not_shuang=1, pending=2)
        self.assertEqual(want_of(one_pending).p_need, 1.0)
        self.assertLess(want_of(two_pending).want, want_of(one_pending).want)
        self.assertEqual(want_of(two_pending).p_used, want_of(looked(visits=4, needed=3, not_shuang=3)).p_used)
        # The same counts reached through the state's plain calls.
        state = sd.DriveState(None, agent_id="a")
        state.record_look("x", position=1)
        state.record_thought_needed("t1", "x")
        pending = want_of(state.history("x"))
        state.record_thought_state("t1", sd.SHUANG)
        self.assertGreater(want_of(state.history("x")).p_used, pending.p_used)
        state.record_look("x", position=2)
        state.record_thought_needed("t2", "x")
        state.record_thought_state("t2", sd.NOT_SHUANG)
        self.assertEqual(state.history("x"), sd.ThingHistory(2, 2, 2, 1, 1, 0))

    def test_a_never_visited_thing_starts_as_7_4_states(self) -> None:
        fresh = want_of(sd.ThingHistory(), changes=0, h=0.0, e=0.0)
        self.assertEqual((fresh.p_changed, fresh.p_need, fresh.start, fresh.p_used, fresh.want), (1.0, 1.0, 0.5, 0.5, 0.5))
        # The start is counted by the same rule over everyone's writes: (followed + 1) / (writes + 2).
        started = want_of(sd.ThingHistory(), writes=8, followed=6)
        self.assertEqual((started.start, started.p_used, started.want), (0.7, 0.7, 0.7))
        self.assertEqual(want_of(sd.ThingHistory(), writes=1, followed=0).start, 1 / 3)
        self.assertEqual(want_of(sd.ThingHistory(), writes=5, followed=0).want, 1 / 7)
        # The rule and its variant: (s + 1) / (n + 2); (s + 2 p0) / (n + 2) — the start worth two experiences.
        self.assertEqual(sd.estimate(3, 4), 4 / 6)
        self.assertEqual(sd.estimate(3, 4, 0.25), 3.5 / 6)
        self.assertEqual(want_of(looked(visits=2, needed=2, shuang=2), writes=4, followed=1).p_used, (2 + 2 / 3) / 4)

    def test_a_first_write_with_no_follow_up_yet_does_not_shut_the_thing(self) -> None:
        state = sd.DriveState(None, agent_id="a")
        state.record_look("x", position=1)
        state.record_thought_needed("t1", "x")  # it thought there, wrote once; nobody answered yet
        w = sd.want(sd.Candidate("x", readings(), 0, writes=1, followed=0), state.history("x"))
        self.assertEqual(w.p_pending, 1.0)
        self.assertGreater(w.want, 0.0)
        for position in range(2, 12):  # however often it goes back
            state.record_look("x", position=position)
            self.assertGreater(sd.want(sd.Candidate("x", readings(), 0, 1, 0), state.history("x")).want, 0.0)

    def test_the_count_of_changes_is_not_capped(self) -> None:
        for h, a in ((0.001, 1000), (0.0001, 100_000), (1e-6, 3_000_000)):
            with self.subTest(a=a):
                self.assertAlmostEqual(want_of(looked(), changes=a, h=h).p_changed, 1 - guess(h, a) ** a, places=12)
        tiny = [want_of(looked(), changes=a, h=0.001).p_changed for a in (10, 100, 1000, 10_000)]
        self.assertEqual(tiny, sorted(set(tiny)))

    def test_the_three_sources_of_the_unseen_combine_as_7_4_states(self) -> None:
        w = want_of(looked(visits=3, needed=1), changes=1, h=1.0, e=2.0)
        self.assertAlmostEqual(w.p_changed, 0.5)
        self.assertAlmostEqual(w.p_acts, (1 - 2 ** -2.0) * (1 + 1) / (3 + 2))
        self.assertEqual(w.p_pending, 0.0)
        self.assertAlmostEqual(w.p_need, 1 - (1 - 0.5) * (1 - w.p_acts))
        self.assertAlmostEqual(w.want, w.p_need * w.p_used)


class StateTests(unittest.TestCase):
    def test_state_persists_atomically_and_updates_are_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / sd.STATE_FILENAME
            state = sd.DriveState(path, agent_id="a")
            self.assertTrue(state.record_look("x", position=3))
            self.assertFalse(state.record_look("x", position=3))
            self.assertTrue(state.record_thought_needed("t1", "x"))
            self.assertFalse(state.record_thought_needed("t1", "x"))
            self.assertTrue(state.record_thought_needed("t2", "x"))  # same visit: needed counts once
            self.assertTrue(state.record_thought_touched("t1", "y"))
            self.assertFalse(state.record_thought_touched("t1", "y"))
            self.assertTrue(state.record_thought_state("t1", sd.NOT_SHUANG))
            self.assertFalse(state.record_thought_state("t1", sd.NOT_SHUANG))
            self.assertTrue(state.record_thought_state("t1", sd.SHUANG))
            self.assertEqual(state.history("x"), sd.ThingHistory(3, 1, 1, 1, 0, 1))
            self.assertEqual(state.history("y"), sd.ThingHistory(None, 0, 0, 1, 0, 0))
            self.assertEqual([p.name for p in Path(tmp).iterdir()], [sd.STATE_FILENAME])
            again = sd.DriveState(path, agent_id="a")
            self.assertEqual(again.to_dict(), state.to_dict())
            with self.assertRaises(ValueError):
                sd.DriveState(path, agent_id="b")

    def test_state_is_on_disk_after_every_kind_of_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / sd.STATE_FILENAME
            state = sd.DriveState(path, agent_id="a")
            for update in (lambda: state.record_look("x", position=1),
                           lambda: state.record_thought_needed("t1", "x"),
                           lambda: state.record_thought_touched("t1", "y"),
                           lambda: state.record_thought_state("t1", sd.SHUANG)):
                update()
                self.assertEqual(sd.DriveState(path, agent_id="a").to_dict(), state.to_dict())

    def test_a_thought_already_shuang_counts_as_shuang_where_it_acts_later(self) -> None:
        state = sd.DriveState(None, agent_id="a")
        state.record_look("x", position=1)
        state.record_thought_needed("t1", "x")
        state.record_thought_state("t1", sd.SHUANG)
        state.record_thought_touched("t1", "y")
        self.assertEqual(state.history("y"), sd.ThingHistory(None, 0, 0, 1, 0, 0))

    def test_state_refuses_what_the_design_rules_out(self) -> None:
        state = sd.DriveState(None, agent_id="a")
        with self.assertRaises(ValueError):
            state.record_thought_needed("t1", "x")  # a thought is needed on a visit
        state.record_look("x", position=5)
        with self.assertRaises(ValueError):
            state.record_look("x", position=4)
        state.record_thought_needed("t1", "x")
        state.record_thought_state("t1", sd.SHUANG)
        for later in (sd.NOT_SHUANG, sd.PENDING):
            with self.assertRaises(ValueError):
                state.record_thought_state("t1", later)  # 爽 never changes
        with self.assertRaises(ValueError):
            state.record_thought_state("never", sd.SHUANG)


def quota(limit: int = 12, start: float = T0, end: float = T0 + DAY) -> sd.Quota:
    return sd.Quota(start, end, limit)


def standing(qualities_at: list[tuple[float, float]], now: float, *, limit: int = 12, first: float = T0,
             start: float = T0, end: float = T0 + DAY) -> sd.Standing:
    uses = [sd.Use(i + 1, q, at) for i, (q, at) in enumerate(qualities_at)]
    return sd.standing(sd.Quota(start, end, limit), uses, now=now, first_evaluation=first)


def by_price(w: float, st: sd.Standing) -> bool:
    p = sd.price(st)
    return p is not None and w > p


class PriceTests(unittest.TestCase):
    def test_the_first_opportunity_always_goes(self) -> None:
        for now in (T0, T0 + 1.0, T0 + DAY / 2, math.nextafter(T0 + DAY, -math.inf)):
            for first in (T0, now):
                with self.subTest(now=now, first=first):
                    st = standing([], now, first=first)
                    self.assertTrue(sd.goes(0.01, st))
                    self.assertEqual(sd.price(st), 0.0)
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            ev = drive.evaluate(now=T0 + 3600.0, trigger=sd.RecordTrigger(1), candidates=[sd.Candidate("x", readings())],
                                quota=quota())
            self.assertEqual((ev.decision, ev.since, ev.at_least, ev.remaining), (sd.GO, T0 + 3600.0, 0, 12))

    def test_go_and_want_above_the_price_are_the_same_rule_on_random_inputs(self) -> None:
        rng = random.Random(7)
        grid = [i / 10 for i in range(1, 10)]
        for _ in range(4000):
            limit = rng.randint(0, 15)
            start, end = T0, T0 + rng.choice([3600.0, DAY])
            first = rng.uniform(start, end)
            now = rng.uniform(start, end)  # before ``first`` in about half the cases: a clock set back
            qualities = [rng.choice(grid + [rng.random()]) for _ in range(rng.randint(0, limit + 1))]
            st = standing([(q, rng.uniform(start, end)) for q in qualities], now, limit=limit, first=first,
                          start=start, end=end)
            for w in [0.0, rng.random(), *grid, *qualities]:
                self.assertEqual(sd.goes(w, st), by_price(w, st), (w, st))

    def test_the_moment_is_the_first_instant_the_same_inputs_go(self) -> None:
        rng = random.Random(11)
        found = 0
        for _ in range(3000):
            limit = rng.randint(1, 15)
            first, now = T0 + rng.uniform(0, 3600.0), T0 + rng.uniform(0, DAY)
            uses = [(rng.choice([0.2, 0.5, 0.8, rng.random()]), T0 + rng.uniform(0, DAY)) for _ in range(rng.randint(1, limit))]
            w = rng.choice([0.2, 0.5, 0.8, rng.random()])
            st = standing(uses, now, limit=limit, first=first)
            if sd.goes(w, st) or st.remaining == 0:
                continue
            at, why = sd.moment(w, st)
            self.assertIsNone(why)
            self.assertTrue(sd.goes(w, standing(uses, at, limit=limit, first=first)))
            self.assertFalse(sd.goes(w, standing(uses, math.nextafter(at, -math.inf), limit=limit, first=first)))
            n, r = st.at_least(w), st.remaining
            self.assertAlmostEqual(at, (r * st.since + n * st.end) / (r + n), delta=1e-6)
            found += 1
        self.assertGreater(found, 500)

    def test_opportunities_of_equal_quality_are_spread_evenly(self) -> None:
        limit, offered = 12, 997.0
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            world = [sd.Candidate("x", readings())]  # never looked at: its want stays 1/2
            q, times, position, t = quota(limit), [], 0, T0
            next_offer = T0
            while t < T0 + DAY:
                due = drive.moment(q)
                if due is not None and due <= next_offer:
                    t, trigger = due, sd.PriceTrigger()
                else:
                    t, position = next_offer, position + 1
                    trigger, next_offer = sd.RecordTrigger(position), next_offer + offered
                if t >= T0 + DAY:
                    break
                ev = drive.evaluate(now=t, trigger=trigger, candidates=world, quota=q)
                self.assertIsNotNone(ev)
                if isinstance(trigger, sd.PriceTrigger):
                    self.assertEqual(ev.decision, sd.GO)  # at its computed moment the same opportunity goes
                if ev.decision == sd.GO:
                    k = len(times)
                    computed = sd.moment(0.5, standing([(0.5, u) for u in times], t, limit=limit))[0] if k else T0
                    self.assertGreaterEqual(t, computed)  # the k-th use never comes before its computed moment
                    self.assertAlmostEqual(computed, T0 + k * DAY / limit, delta=1e-6)
                    drive.record_use(ev, at=t)
                    times.append(t)
            self.assertEqual(len(times), limit)  # the uses fill the period
            gaps = [b - a for a, b in zip(times, times[1:])]
            self.assertTrue(all(abs(g - DAY / limit) < 1e-6 for g in gaps), gaps)

    def test_an_opportunity_better_than_every_earlier_one_goes_at_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = sd.DriveState(None, agent_id="a")
            drive = sd.SubjectiveDrive(state, tmp)
            first = drive.evaluate(now=T0 + 10.0, trigger=sd.RecordTrigger(1), quota=quota(),
                                   candidates=[sd.Candidate("x", readings(), 0, 4, 1)])
            drive.record_use(first, at=T0 + 10.0)
            same = drive.evaluate(now=T0 + 11.0, trigger=sd.RecordTrigger(2), quota=quota(),
                                  candidates=[sd.Candidate("x", readings(), 0, 4, 1)])
            self.assertEqual(same.decision, sd.NOTHING)
            better = drive.evaluate(now=T0 + 12.0, trigger=sd.RecordTrigger(3), quota=quota(),
                                    candidates=[sd.Candidate("y", readings(), 0, 4, 3)])
            self.assertGreater(better.table[0].want, first.table[0].want)
            self.assertEqual((better.decision, better.at_least), (sd.GO, 0))

    def test_with_the_limit_used_up_nothing_goes_and_there_is_no_moment(self) -> None:
        st = standing([(0.5, T0 + 1.0), (0.6, T0 + 2.0), (0.7, T0 + 3.0)], T0 + DAY / 2, limit=3)
        self.assertEqual(st.remaining, 0)
        self.assertIsNone(sd.price(st))
        for w in (0.01, 0.99, 1.0):
            self.assertFalse(sd.goes(w, st))
            self.assertEqual(sd.moment(w, st), (None, sd.USED_UP))
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            for i in range(4):
                ev = drive.evaluate(now=T0 + i, trigger=sd.RecordTrigger(i + 1), quota=quota(3),
                                    candidates=[sd.Candidate(f"t{i}", readings(), 0, i + 1, i + 1)])  # each better
                if i < 3:
                    drive.record_use(ev, at=T0 + i)
            self.assertEqual((ev.decision, ev.price, ev.next_look, ev.no_moment), (sd.NOTHING, None, None, sd.USED_UP))
            self.assertIsNone(drive.moment(quota(3)))
            logged = json.loads(Path(tmp, sd.LOG_FILENAME).read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((logged["price"], logged["no_moment"]), (None, sd.USED_UP))

    def test_cumulative_uses_never_exceed_the_limit_at_any_instant(self) -> None:
        limit, step = 12, 120.0  # triggers sixty times as often as the limit allows uses
        with tempfile.TemporaryDirectory() as tmp:
            state = sd.DriveState(None, agent_id="a")
            drive = sd.SubjectiveDrive(state, tmp)
            t, position, uses = T0, 0, 0
            for day in range(3):
                q = quota(limit, T0 + day * DAY, T0 + (day + 1) * DAY)
                in_period = 0
                ev = drive.evaluate(now=q.start, trigger=sd.QuotaTrigger(), quota=q, candidates=self.high())
                t = q.start
                while t < q.end:
                    if ev is not None and ev.decision == sd.GO:
                        uses += 1
                        in_period += 1
                        drive.record_use(ev, at=t)
                        position += 1
                        state.record_look(ev.winner, position=position)
                        state.record_thought_needed(f"t{uses}", ev.winner)
                        state.record_thought_state(f"t{uses}", sd.SHUANG)  # every use 爽: the want keeps rising
                    self.assertLessEqual(in_period, limit)  # at every step
                    due = drive.moment(q)
                    t, trigger = (due, sd.PriceTrigger()) if due is not None and due < t + step else (t + step, None)
                    if t >= q.end:
                        break
                    if trigger is None:
                        position += 1
                        trigger = sd.RecordTrigger(position)
                    ev = drive.evaluate(now=t, trigger=trigger, quota=q, candidates=self.high())
                    self.assertIsNotNone(ev)
                    if isinstance(trigger, sd.PriceTrigger):
                        self.assertEqual(ev.decision, sd.GO)
                self.assertEqual(in_period, limit)
            self.assertEqual(uses, 3 * limit)

    @staticmethod
    def high() -> list[sd.Candidate]:
        return [sd.Candidate(k, readings(8.0, 8.0), 1, 10, 9, 1000) for k in ("x", "y", "z")]

    def test_a_new_period_resets_n_and_r(self) -> None:
        uses = [(0.5, T0 + i * 60.0) for i in range(12)]
        old = standing(uses, T0 + 3600.0)
        self.assertEqual((old.remaining, old.at_least(0.5)), (0, 12))
        new = standing(uses, T0 + DAY + 1.0, start=T0 + DAY, end=T0 + 2 * DAY)
        self.assertEqual((new.remaining, new.at_least(0.5), new.since), (12, 0, T0 + DAY))
        self.assertTrue(sd.goes(0.5, new))

    def test_a_limit_of_zero(self) -> None:
        st = standing([], T0 + 1.0, limit=0)
        self.assertEqual((sd.goes(0.9, st), sd.price(st), sd.moment(0.9, st)), (False, None, (None, sd.USED_UP)))
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), quota=quota(0), candidates=self.high())
            self.assertEqual((ev.decision, ev.price, ev.no_moment), (sd.NOTHING, None, sd.USED_UP))

    def test_no_quota_given_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            for missing in (None, {"start": T0, "end": T0 + DAY, "limit": 12}, 12):
                with self.assertRaises(ValueError):
                    drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), quota=missing, candidates=self.high())
            self.assertEqual(drive.evaluations(), [])
        for bad in ((T0, T0 + DAY, -1), (T0, T0 + DAY, 1.5), (T0, T0 + DAY, True), (T0, T0, 3),
                    (T0, math.inf, 3), (math.nan, T0, 3)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sd.Quota(*bad)

    def test_a_clock_set_back_never_raises(self) -> None:
        late = standing([(0.5, T0 + 1.0)], T0 + 10.0, first=T0 + DAY + 5.0)  # first evaluated after this period
        self.assertFalse(sd.goes(0.5, late))
        self.assertEqual(sd.moment(0.5, late), (None, sd.OUTSIDE_PERIOD))
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), tmp)
            ev = drive.evaluate(now=T0 + 5000.0, trigger=sd.RecordTrigger(1), quota=quota(), candidates=self.high())
            drive.record_use(ev, at=T0 + 5000.0)
            back = drive.evaluate(now=T0 + 1000.0, trigger=sd.RecordTrigger(2), quota=quota(), candidates=self.high())
            self.assertEqual(back.decision, sd.NOTHING)  # before its own first evaluation: no time has gone by
            self.assertGreater(back.next_look, T0 + 5000.0)
            for i, now in enumerate((T0 - 1.0, T0 + DAY, T0 + 3 * DAY)):
                out = drive.evaluate(now=now, trigger=sd.RecordTrigger(3 + i), quota=quota(), candidates=self.high())
                self.assertEqual((out.decision, out.price, out.next_look, out.no_moment),
                                 (sd.NOTHING, None, None, sd.OUTSIDE_PERIOD))


class DriveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def build(self, root: Path) -> tuple[sd.DriveState, sd.SubjectiveDrive]:
        state = sd.DriveState(root / sd.STATE_FILENAME, agent_id="a")
        return state, sd.SubjectiveDrive(state, root)

    @staticmethod
    def world() -> list[sd.Candidate]:
        return [sd.Candidate("x", readings(2.0, 1.0), 1, 3, 1, 5), sd.Candidate("y", readings(0.5, 2.0), 0, 0, 0, 5),
                sd.Candidate("z", readings(1.0, 0.0), 2, 6, 6, 5)]

    def spend(self, drive: sd.SubjectiveDrive, count: int, *, at: float = T0, q: sd.Quota | None = None) -> None:
        for i in range(count):
            ev = drive.evaluate(now=at, trigger=sd.QuotaTrigger(), quota=q or quota(),
                                candidates=[sd.Candidate(f"spend{i}", readings(), 0, 20 + i, 20 + i)])  # each better, all above world()
            self.assertEqual(ev.decision, sd.GO)
            drive.record_use(ev, at=at, use_id=f"spend{i}")

    def test_the_agent_goes_only_where_want_is_above_the_price(self) -> None:
        state, drive = self.build(self.tmp)
        ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), candidates=self.world(), quota=quota())
        self.assertEqual((ev.price, ev.decision, ev.winner, ev.next_look), (0.0, sd.GO, "z", None))
        self.assertEqual([r.thing for r in ev.table], ["z", "y", "x"])
        drive.record_use(ev, at=T0)
        ev = drive.evaluate(now=T0 + 600.0, trigger=sd.RecordTrigger(2), candidates=self.world(), quota=quota())
        self.assertEqual(ev.decision, sd.NOTHING)
        self.assertGreaterEqual(ev.price, ev.table[0].want)
        self.assertEqual(ev.next_look, drive.moment(quota()))
        # 1 x (t1 - t) < 11 x (t - s) is an equality at T0 + DAY / 12: it first holds one instant later.
        self.assertEqual(ev.next_look, math.nextafter(T0 + DAY / 12, math.inf))
        empty = drive.evaluate(now=T0 + 601.0, trigger=sd.RecordTrigger(3), candidates=[], quota=quota())
        self.assertEqual((empty.winner, empty.decision, empty.next_look, empty.no_moment),
                         (None, sd.NOTHING, None, sd.NO_CANDIDATE))
        logged = [json.loads(line) for line in (self.tmp / sd.LOG_FILENAME).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["number"] for e in logged], [1, 2, 3])
        self.assertEqual(set(logged[1]), {"number", "agent", "now", "trigger", "quota", "since", "remaining",
                                          "at_least", "price", "table", "winner", "decision", "next_look", "no_moment"})
        self.assertEqual(logged[1]["quota"], {"start": T0, "end": T0 + DAY, "limit": 12})
        self.assertEqual(drive.evaluations()[1], ev)

    def test_uses_are_recorded_on_disk_once_and_only_after_a_go(self) -> None:
        state, drive = self.build(self.tmp)
        go = drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), candidates=self.world(), quota=quota())
        self.assertTrue(drive.record_use(go, at=T0 + 3.0, use_id="u1"))
        self.assertFalse(drive.record_use(go, at=T0 + 3.0, use_id="u1"))
        self.assertTrue(drive.record_use(go, at=T0 + 9.0))  # a second call on the same visit, failed or not
        self.assertEqual(self.build(self.tmp)[1].uses(), (sd.Use(1, go.table[0].want, T0 + 3.0, "u1"),
                                                          sd.Use(1, go.table[0].want, T0 + 9.0, None)))
        nothing = drive.evaluate(now=T0 + 10.0, trigger=sd.RecordTrigger(2), candidates=self.world(), quota=quota())
        self.assertEqual(nothing.decision, sd.NOTHING)
        with self.assertRaises(ValueError):
            drive.record_use(nothing, at=T0 + 11.0)
        with self.assertRaises(ValueError):
            sd.SubjectiveDrive(sd.DriveState(None, agent_id="b"), self.tmp / "b").record_use(go, at=T0)

    def test_the_same_moment_is_never_decided_twice(self) -> None:
        state, drive = self.build(self.tmp)
        self.spend(drive, 3)
        first = drive.evaluate(now=T0 + 60.0, trigger=sd.RecordTrigger(5), candidates=self.world(), quota=quota())
        self.assertEqual(first.decision, sd.NOTHING)
        self.assertIsNone(drive.evaluate(now=T0 + 60.0, trigger=sd.RecordTrigger(5), candidates=self.world(), quota=quota()))
        self.assertIsNone(drive.evaluate(now=T0 + 61.0, trigger=sd.RecordTrigger(4), candidates=self.world(), quota=quota()))
        moment = first.next_look
        self.assertEqual(drive.moment(quota()), moment)
        self.assertIsNone(drive.evaluate(now=math.nextafter(moment, -math.inf), trigger=sd.PriceTrigger(),
                                         candidates=self.world(), quota=quota()))
        at = drive.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world(), quota=quota())
        self.assertEqual((at.trigger, at.decision, at.next_look), ({"kind": "price", "moment": moment}, sd.GO, None))
        self.assertIsNone(drive.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world(), quota=quota()))
        _, restarted = self.build(self.tmp)
        self.assertIsNone(restarted.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world(), quota=quota()))
        self.assertIsNone(restarted.evaluate(now=moment, trigger=sd.RecordTrigger(5), candidates=self.world(), quota=quota()))
        self.assertEqual(restarted.decided, 5)
        self.assertEqual(len(restarted.evaluations()), 5)

    def test_a_change_of_the_quota_voids_the_computed_moment(self) -> None:
        state, drive = self.build(self.tmp)
        self.spend(drive, 3, q=quota(3))
        first = drive.evaluate(now=T0 + 600.0, trigger=sd.RecordTrigger(1), candidates=self.world(), quota=quota(3))
        self.assertEqual((first.decision, first.no_moment), (sd.NOTHING, sd.USED_UP))
        self.assertIsNone(drive.moment(quota(3)))
        self.assertIsNotNone(drive.moment(quota(300)))  # the moment is solved again for the quota as it stands
        raised = drive.moment(quota(300))
        # A price trigger is judged against the moment as the quota stands now, not the one stored (none here).
        at = drive.evaluate(now=raised, trigger=sd.PriceTrigger(), candidates=self.world(), quota=quota(300))
        self.assertEqual((at.trigger, at.decision), ({"kind": "price", "moment": raised}, sd.GO))
        widened = drive.evaluate(now=raised + 100.0, trigger=sd.QuotaTrigger(), candidates=self.world(), quota=quota(300))
        self.assertEqual((widened.trigger, widened.remaining), ({"kind": "quota"}, 297))
        again = drive.evaluate(now=raised + 100.0, trigger=sd.QuotaTrigger(), candidates=self.world(), quota=quota(300))
        self.assertEqual(again.number, widened.number + 1)  # a change of the quota is accepted at any time
        if widened.decision == sd.NOTHING:
            self.assertEqual(widened.next_look, drive.moment(quota(300)))
        nextday = drive.evaluate(now=T0 + DAY, trigger=sd.QuotaTrigger(), candidates=self.world(),
                                 quota=quota(3, T0 + DAY, T0 + 2 * DAY))
        self.assertEqual((nextday.decision, nextday.remaining), (sd.GO, 3))
        self.assertEqual([e.trigger["kind"] for e in drive.evaluations()][-5:], ["record", "price", "quota", "quota", "quota"])

    def test_no_floor_is_added_to_the_want(self) -> None:
        state, drive = self.build(self.tmp)
        for position in range(1, 11):
            state.record_look("x", position=position)
        state.record_thought_needed("t1", "x")
        state.record_thought_state("t1", sd.NOT_SHUANG)
        ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(11), candidates=[sd.Candidate("x", readings(2.0, 0.1))],
                            quota=quota())
        self.assertLess(ev.table[0].want, 0.05)
        self.assertGreater(ev.table[0].want, ev.price)
        self.assertEqual(ev.decision, sd.GO)

    def test_the_same_thing_cannot_be_a_candidate_twice(self) -> None:
        state, drive = self.build(self.tmp)
        with self.assertRaises(ValueError):
            drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), quota=quota(),
                           candidates=[sd.Candidate("x", readings()), sd.Candidate("x", readings(), 3)])
        self.assertEqual(drive.evaluations(), [])

    def test_another_agents_record_file_is_refused(self) -> None:
        state, drive = self.build(self.tmp)
        drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), candidates=self.world(), quota=quota())
        with self.assertRaises(ValueError):
            sd.SubjectiveDrive(sd.DriveState(None, agent_id="b"), self.tmp)

    def test_the_same_inputs_give_the_same_decision_and_moment_after_a_restart(self) -> None:
        state, drive = self.build(self.tmp)
        state.record_look("x", position=1)
        state.record_thought_needed("t1", "x")
        state.record_thought_touched("t1", "z")
        state.record_look("y", position=2)
        state.record_thought_needed("t2", "y")
        state.record_thought_state("t2", sd.NOT_SHUANG)
        self.spend(drive, 4, at=T0 + 100.0)
        drive.evaluate(now=T0 + 200.0, trigger=sd.RecordTrigger(3), candidates=self.world(), quota=quota())
        copy = self.tmp.parent / (self.tmp.name + "-copy")
        shutil.copytree(self.tmp, copy)
        self.addCleanup(shutil.rmtree, copy, True)
        for now, trigger in ((T0 + 3000.0, sd.RecordTrigger(4)), (None, sd.PriceTrigger()), (T0 + 9000.0, sd.QuotaTrigger())):
            _, reloaded = self.build(copy)
            self.assertEqual(reloaded.moment(quota()), drive.moment(quota()))
            if now is None:
                now = drive.moment(quota())
            before = drive.evaluate(now=now, trigger=trigger, candidates=self.world(), quota=quota())
            after = reloaded.evaluate(now=now, trigger=trigger, candidates=self.world(), quota=quota())
            self.assertIsNotNone(before)
            self.assertEqual(sd._canonical(before.to_dict()), sd._canonical(after.to_dict()))
        for name in (sd.LOG_FILENAME, sd.RECORD_FILENAME, sd.STATE_FILENAME):
            self.assertEqual((self.tmp / name).read_bytes(), (copy / name).read_bytes(), name)

    def test_the_log_is_completed_after_a_stop_mid_append(self) -> None:
        state, drive = self.build(self.tmp)
        for position in (1, 2):
            drive.evaluate(now=T0 + position, trigger=sd.RecordTrigger(position), candidates=self.world(), quota=quota())
        log = self.tmp / sd.LOG_FILENAME
        lines = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(lines[0] + lines[1][: len(lines[1]) // 2])  # committed, torn in the log
        _, restarted = self.build(self.tmp)
        self.assertEqual(log.read_bytes(), b"".join(lines))
        self.assertEqual([e.number for e in restarted.evaluations()], [1, 2])

    def test_two_agents_with_different_histories_rank_the_same_world_differently(self) -> None:
        world = [sd.Candidate("x", readings(), 0, 4, 2), sd.Candidate("y", readings(), 0, 4, 2)]
        tables = {}
        for agent, (good, bad) in {"a": ("x", "y"), "b": ("y", "x")}.items():
            state = sd.DriveState(None, agent_id=agent)
            for i, (thing, verdict) in enumerate([(good, sd.SHUANG), (bad, sd.NOT_SHUANG)] * 2):
                state.record_look(thing, position=i + 1)
                state.record_thought_needed(f"{agent}{i}", thing)
                state.record_thought_state(f"{agent}{i}", verdict)
            drive = sd.SubjectiveDrive(state, self.tmp / agent)
            ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(5), candidates=world, quota=quota())
            # The world's readings in both tables are the same; only the agent's own history differs.
            self.assertEqual([(r.h_exo, r.empowerment, r.changes, r.all_changes, r.writes, r.followed) for r in ev.table],
                             [(2.0, 1.0, 0, 0, 4, 2)] * 2)
            tables[agent] = [r.thing for r in ev.table]
        self.assertEqual(tables, {"a": ["x", "y"], "b": ["y", "x"]})

    def test_the_rule_goes_only_strictly_above_the_price_and_breaks_ties_by_name(self) -> None:
        row = want_of(looked(), changes=1)
        self.assertEqual(sd.decide([row], row.want)[2], sd.NOTHING)
        self.assertEqual(sd.decide([row], math.nextafter(row.want, -math.inf))[2], sd.GO)
        self.assertEqual(sd.decide([row], None)[2], sd.NOTHING)
        same = [sd.want(sd.Candidate(k, readings()), sd.ThingHistory()) for k in ("q", "b", "m")]
        for order in (same, same[::-1]):
            self.assertEqual([r.thing for r in sd.decide(order, 0.0)[0]], ["b", "m", "q"])
        tie = standing([(0.5, T0 + 1.0)], T0 + 2.0)
        self.assertFalse(sd.goes(0.5, tie))  # a use at exactly this quality counts in N
        self.assertTrue(sd.goes(math.nextafter(0.5, math.inf), tie))

    def test_the_module_names_no_concrete_object(self) -> None:
        source = MODULE.read_text(encoding="utf-8").lower()
        for name in ("terminal", "browser", "app_object", "chats", "moments", "seed_objects", "places.places"):
            self.assertNotIn(name, source)

    def test_the_module_contains_no_number_beyond_those_in_7_4(self) -> None:
        numbers = {n.value for n in ast.walk(ast.parse(MODULE.read_text(encoding="utf-8")))
                   if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)}
        self.assertLessEqual(numbers, {0, 1, 2})

    def test_the_module_does_not_use_the_old_price(self) -> None:
        source = MODULE.read_text(encoding="utf-8")
        self.assertNotIn("dynamics", source.lower())
        loaded = runtime_loaded_modules("harness_agent.tree.subjective_drive")
        self.assertNotIn("harness_agent.tree.dynamics", loaded)


if __name__ == "__main__":
    unittest.main()
