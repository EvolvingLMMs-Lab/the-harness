"""Ghost Bot v2 stage 3: the want of each agent for each thing, the decision, and when to look again.

Each test is named after a property the plan lists for stage 3 (PLAN-ghost-bot-v2.md, 段 3), checked on
small constructed inputs against design 7.4. No model is involved; the price comes from a real
``CognitiveDynamics``.
"""

from __future__ import annotations

import ast
import inspect
import json
import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from harness_agent.tree import subjective_drive as sd
from harness_agent.tree.dynamics import CognitiveDynamics

MODULE = Path(sd.__file__)
T0 = 1_000_000.0
CAP = 1.0 / 600.0  # a real ceiling of one use of the model per ten minutes


def readings(h: float = 2.0, e: float = 1.0) -> dict[str, float]:
    return {"h_exo": h, "empowerment": e, "follow_up": 0.0}


def looked(*, visits: int = 1, needed: int = 0, shuang: int = 0, not_shuang: int = 0, pending: int = 0,
           last_look: int = 10) -> sd.ThingHistory:
    return sd.ThingHistory(last_look, visits, needed, shuang, not_shuang, pending)


def want_of(history: sd.ThingHistory, *, changes: int = 0, h: float = 2.0, e: float = 1.0, writes: int = 0,
            followed: int = 0) -> sd.Want:
    return sd.want(sd.Candidate("x", readings(h, e), changes, writes, followed), history)


def burst(dyn: CognitiveDynamics, uses: int, at: float = T0) -> None:
    for _ in range(uses):
        dyn.record_wake(at, woke=True, persist=False)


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
        self.assertAlmostEqual(want_of(looked(), changes=3).p_changed, 1.0 - 2.0 ** (-2.0 * 3))
        # A thing whose changes carry more unpredictable bits rises faster per change.
        self.assertLess(want_of(looked(), changes=1, h=0.5).want, want_of(looked(), changes=1, h=3.0).want)
        self.assertEqual(want_of(looked(), changes=4, h=0.0).p_changed, 0.0)

    def test_nothing_but_the_price_depends_on_a_clock(self) -> None:
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse(imported & {"time", "datetime", "calendar", "sched", "asyncio"}, imported)
        self.assertEqual(list(inspect.signature(sd.want).parameters), ["candidate", "history"])
        cands = [sd.Candidate("x", readings(), 2), sd.Candidate("y", readings(1.0, 3.0), 0, 4, 1)]
        history = {"x": looked(), "y": looked(visits=3, needed=2, shuang=1, pending=1)}
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        burst(dyn, 40)
        tables, prices = [], []
        for now in (T0 + 60.0, T0 + 1800.0, T0 + 7200.0):
            prices.append(sd.price(dyn, now))
            table, _, _ = sd.decide([sd.want(c, history[c.thing]) for c in cands], prices[-1])
            tables.append(table)
        self.assertEqual(tables[0], tables[1])
        self.assertEqual(tables[1], tables[2])
        self.assertEqual(len(set(prices)), 3)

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
                self.assertAlmostEqual(want_of(looked(), changes=a, h=h).p_changed, 1 - 2 ** -(h * a), places=12)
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


class PriceTests(unittest.TestCase):
    def test_the_price_is_the_real_quotas_shadow_price(self) -> None:
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        self.assertEqual(sd.price(dyn, T0), 0.0)  # a quota with room costs nothing to use
        burst(dyn, 60)
        self.assertGreater(sd.price(dyn, T0 + 3600.0), 0.0)
        self.assertEqual(sd.price(dyn, T0 + 3600.0), dyn.shadow_price(T0 + 3600.0))
        # The price can rise above every want, so a quota under pressure stops every use.
        self.assertGreater(dyn.threshold_max - dyn.threshold_min, 1.0)

    def test_model_use_settles_at_the_real_quota_under_constant_high_readings(self) -> None:
        """The price paces use to the quota's ceiling in the long run. It rises only as uses accumulate, so it
        lets the first burst run ahead of the ceiling (7.4): that excess is measured and reported here, not
        allowed for; the quota's hard limit, enforced outside this module, is what stops it."""
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        with tempfile.TemporaryDirectory() as tmp:
            state = sd.DriveState(None, agent_id="a")
            drive = sd.SubjectiveDrive(state, dyn, tmp)
            turn = 1.0 / dyn.equilibrium_state(T0)["lambda_cap"] / 10.0  # each use takes a tenth of the ceiling's spacing
            t, position, uses, trigger = T0, 0, 0, sd.RecordTrigger(0)
            end, day, times, excess = T0 + 5 * 86400.0, 86400.0, [], 0.0
            while t < end:
                cands = [sd.Candidate(k, readings(8.0, 8.0), 1, 10, 9) for k in ("x", "y", "z")]
                ev = drive.evaluate(now=t, trigger=trigger, candidates=cands)
                self.assertIsNotNone(ev)
                if isinstance(trigger, sd.PriceTrigger):
                    self.assertEqual(ev.decision, sd.GO)  # the computed moment is the one the price got there
                if ev.decision == sd.GO:
                    self.assertGreaterEqual(ev.table[0].want, 10 / 12)  # start (9 + 1) / (10 + 2) at worst
                    dyn.record_wake(t, woke=True, persist=False)
                    uses += 1
                    times.append(t)
                    excess = max(excess, uses - CAP * (t - T0))
                    position += 1
                    state.record_look(ev.winner, position=position)
                    state.record_thought_needed(f"t{uses}", ev.winner)
                    state.record_thought_state(f"t{uses}", sd.SHUANG)
                    t += turn
                    position += 1
                    trigger = sd.RecordTrigger(position)
                else:
                    self.assertGreater(ev.next_look, t)
                    t, trigger = ev.next_look, sd.PriceTrigger()
            # From the second day on, every day uses exactly what the ceiling allows: the long-run rate.
            per_day = [sum(T0 + d * day <= u < T0 + (d + 1) * day for u in times) for d in range(5)]
            for d in range(1, 5):
                self.assertLessEqual(per_day[d], math.ceil(CAP * day), per_day)
            later = [u for u in times if u >= T0 + day]
            self.assertLessEqual(len(later), CAP * (end - T0 - day) + 1)
            self.assertGreaterEqual(len(later), CAP * (end - T0 - day) - 1)
            # The first burst runs ahead of the ceiling: reported, not folded into what is allowed.
            first_hour = sum(u < T0 + 3600.0 for u in times)
            print(f"\nquota {CAP * day:.0f}/day; uses per day {per_day}; first hour {first_hour}; "
                  f"largest lead over the ceiling {excess:.1f}", file=sys.stderr)
            self.assertGreater(excess, 0.0)

    def test_no_price_crossing_is_missed(self) -> None:
        cases = [(60, 0.4, 900.0), (60, 0.95, 4000.0), (400, 0.3, 600.0), (400, 0.99, 20000.0), (15, 0.05, 300.0)]
        for uses, level, after in cases:
            with self.subTest(uses=uses, level=level):
                dyn = CognitiveDynamics(None, capacity_rate=CAP)
                burst(dyn, uses)
                now = T0 + after
                self.assertGreaterEqual(dyn.shadow_price(now), level)
                moment = sd.next_price_moment(dyn, now, level)
                self.assertIsNotNone(moment)
                self.assertLess(dyn.shadow_price(moment), level)
                self.assertGreaterEqual(dyn.shadow_price(math.nextafter(moment, -math.inf)), level)
                step, s = 5.0, now
                while s < moment:  # a fine scan finds no earlier instant below the level
                    self.assertGreaterEqual(dyn.shadow_price(s), level, s)
                    s += step
                self.assertLess(dyn.shadow_price(moment + step), level)
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        burst(dyn, 60)
        self.assertIsNone(sd.next_price_moment(dyn, T0 + 900.0, 0.0))
        self.assertEqual(sd.next_price_moment(dyn, T0, 0.5), T0)  # already below: now


    def test_a_price_that_does_not_move_gives_no_moment(self) -> None:
        dyn = CognitiveDynamics(None, capacity_rate=CAP, threshold_gain=0.0, threshold_initial=1.0)
        self.assertAlmostEqual(sd.price(dyn, T0), 0.4)
        self.assertEqual(sd.price_moment(dyn, T0, 0.3), (None, sd.DOES_NOT_MOVE))
        self.assertEqual(sd.price_moment(dyn, T0, 0.5), (T0, None))
        self.assertEqual(sd.price_moment(dyn, T0, 0.0)[0], None)

    def test_a_ceiling_of_zero_is_read_as_the_minimum_capacity(self) -> None:
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        burst(dyn, 5)
        dyn.target_wake_rate = 0.0
        self.assertEqual(dyn.equilibrium_state(T0)["lambda_cap"], 0.0)
        now = T0 + 600.0
        level = sd.price(dyn, now) / 2.0
        moment = sd.next_price_moment(dyn, now, level)
        self.assertIsNotNone(moment)
        self.assertLess(dyn.shadow_price(moment), level)
        self.assertGreaterEqual(dyn.shadow_price(math.nextafter(moment, -math.inf)), level)

    def test_a_clock_set_back_gives_no_moment_and_never_raises(self) -> None:
        dyn = CognitiveDynamics(None, capacity_rate=CAP)
        burst(dyn, 80)
        dyn.record_wake(T0 + 7200.0, woke=False, persist=False)  # the class has advanced its state to T0 + 7200
        self.assertGreater(sd.price(dyn, T0 + 7200.0), 0.9)
        moment, why = sd.price_moment(dyn, T0 + 7200.0 - 36000.0, 0.5)
        self.assertEqual((moment, why), (None, sd.NOT_WITHIN_BOUND))
        with tempfile.TemporaryDirectory() as tmp:
            drive = sd.SubjectiveDrive(sd.DriveState(None, agent_id="a"), dyn, tmp)
            ev = drive.evaluate(now=T0 + 7200.0 - 36000.0, trigger=sd.RecordTrigger(1),
                                candidates=[sd.Candidate("x", readings(), 0, 1, 0)])
            self.assertEqual((ev.decision, ev.next_look, ev.no_moment), (sd.NOTHING, None, sd.NOT_WITHIN_BOUND))
            self.assertEqual(json.loads(Path(tmp, sd.LOG_FILENAME).read_text(encoding="utf-8"))["no_moment"],
                             sd.NOT_WITHIN_BOUND)


class DriveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def build(self, root: Path) -> tuple[sd.DriveState, CognitiveDynamics, sd.SubjectiveDrive]:
        state = sd.DriveState(root / sd.STATE_FILENAME, agent_id="a")
        dyn = CognitiveDynamics(root / "tree-dynamics.json", capacity_rate=CAP)
        return state, dyn, sd.SubjectiveDrive(state, dyn, root)

    @staticmethod
    def world() -> list[sd.Candidate]:
        return [sd.Candidate("x", readings(2.0, 1.0), 1, 3, 1), sd.Candidate("y", readings(0.5, 2.0), 0, 0, 0),
                sd.Candidate("z", readings(1.0, 0.0), 2, 6, 6)]

    def test_the_agent_goes_only_where_want_is_above_the_price(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), candidates=self.world())
        self.assertEqual((ev.price, ev.decision, ev.winner, ev.next_look), (0.0, sd.GO, "z", None))
        self.assertEqual([r.thing for r in ev.table], ["z", "y", "x"])
        for uses in range(80):
            dyn.record_wake(T0, woke=True, persist=False)
        ev = drive.evaluate(now=T0 + 3600.0, trigger=sd.RecordTrigger(2), candidates=self.world())
        self.assertEqual(ev.decision, sd.NOTHING)
        self.assertGreaterEqual(ev.price, ev.table[0].want)
        self.assertEqual(ev.next_look, sd.next_price_moment(dyn, T0 + 3600.0, ev.table[0].want))
        empty = drive.evaluate(now=T0 + 3601.0, trigger=sd.RecordTrigger(3), candidates=[])
        self.assertEqual((empty.winner, empty.decision, empty.next_look), (None, sd.NOTHING, None))
        logged = [json.loads(line) for line in (self.tmp / sd.LOG_FILENAME).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["number"] for e in logged], [1, 2, 3])
        self.assertEqual(set(logged[1]), {"number", "agent", "now", "trigger", "price", "table", "winner", "decision", "next_look",
                                         "no_moment"})
        self.assertEqual(logged[1]["trigger"], {"kind": "record", "position": 2})
        self.assertEqual(drive.evaluations()[1], ev)

    def test_the_same_moment_is_never_decided_twice(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        for _ in range(80):
            dyn.record_wake(T0, woke=True, persist=True)
        first = drive.evaluate(now=T0 + 3600.0, trigger=sd.RecordTrigger(5), candidates=self.world())
        self.assertEqual(first.decision, sd.NOTHING)
        self.assertIsNone(drive.evaluate(now=T0 + 3600.0, trigger=sd.RecordTrigger(5), candidates=self.world()))
        self.assertIsNone(drive.evaluate(now=T0 + 3601.0, trigger=sd.RecordTrigger(4), candidates=self.world()))
        moment = first.next_look
        self.assertIsNone(drive.evaluate(now=math.nextafter(moment, -math.inf), trigger=sd.PriceTrigger(),
                                         candidates=self.world()))
        at = drive.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world())
        self.assertEqual((at.trigger, at.decision, at.next_look), ({"kind": "price", "moment": moment}, sd.GO, None))
        self.assertIsNone(drive.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world()))
        _, _, restarted = self.build(self.tmp)
        self.assertIsNone(restarted.evaluate(now=moment, trigger=sd.PriceTrigger(), candidates=self.world()))
        self.assertIsNone(restarted.evaluate(now=moment, trigger=sd.RecordTrigger(5), candidates=self.world()))
        self.assertEqual([e.number for e in restarted.evaluations()], [1, 2])

    def test_a_change_of_the_quota_voids_the_computed_moment(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        dyn.target_wake_rate = 24 / 86400.0  # 24 uses a day
        burst(dyn, 60, at=T0)
        first = drive.evaluate(now=T0 + 1200.0, trigger=sd.RecordTrigger(1), candidates=self.world())
        self.assertEqual(first.decision, sd.NOTHING)
        self.assertIsNone(drive.evaluate(now=T0 + 1300.0, trigger=sd.PriceTrigger(), candidates=self.world()))
        dyn.record_wake(T0 + 1300.0, woke=False, persist=False)  # the class advances itself to the change
        dyn.target_wake_rate = 2400 / 86400.0  # the limit is raised part-way
        widened = drive.evaluate(now=T0 + 1300.0, trigger=sd.QuotaTrigger(), candidates=self.world())
        self.assertEqual(widened.trigger, {"kind": "quota"})
        self.assertEqual(widened.decision, sd.NOTHING)
        self.assertEqual(widened.next_look, sd.next_price_moment(dyn, T0 + 1300.0, widened.table[0].want))
        self.assertLess(widened.next_look, first.next_look)
        self.assertEqual(drive.next_look, widened.next_look)
        again = drive.evaluate(now=T0 + 1300.0, trigger=sd.QuotaTrigger(), candidates=self.world())
        self.assertEqual(again.number, widened.number + 1)  # a change of the quota is accepted at any time
        at = drive.evaluate(now=widened.next_look, trigger=sd.PriceTrigger(), candidates=self.world())
        self.assertEqual(at.decision, sd.GO)
        self.assertEqual([e.trigger["kind"] for e in drive.evaluations()], ["record", "quota", "quota", "price"])

    def test_no_floor_is_added_to_the_want(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        for position in range(1, 11):
            state.record_look("x", position=position)
        state.record_thought_needed("t1", "x")
        state.record_thought_state("t1", sd.NOT_SHUANG)
        ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(11), candidates=[sd.Candidate("x", readings(2.0, 0.1))])
        self.assertLess(ev.table[0].want, 0.05)
        self.assertGreater(ev.table[0].want, ev.price)
        self.assertEqual(ev.decision, sd.GO)

    def test_the_same_thing_cannot_be_a_candidate_twice(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        with self.assertRaises(ValueError):
            drive.evaluate(now=T0, trigger=sd.RecordTrigger(1),
                           candidates=[sd.Candidate("x", readings()), sd.Candidate("x", readings(), 3)])
        self.assertEqual(drive.evaluations(), [])

    def test_another_agents_clock_file_is_refused(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        drive.evaluate(now=T0, trigger=sd.RecordTrigger(1), candidates=self.world())
        with self.assertRaises(ValueError):
            sd.SubjectiveDrive(sd.DriveState(None, agent_id="b"), dyn, self.tmp)

    def test_the_decision_is_identical_after_a_restart(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        state.record_look("x", position=1)
        state.record_thought_needed("t1", "x")
        state.record_thought_touched("t1", "z")
        state.record_look("y", position=2)
        state.record_thought_needed("t2", "y")
        state.record_thought_state("t2", sd.NOT_SHUANG)
        for _ in range(70):
            dyn.record_wake(T0, woke=True, persist=True)
        drive.evaluate(now=T0 + 10.0, trigger=sd.RecordTrigger(3), candidates=self.world())
        copy = self.tmp.parent / (self.tmp.name + "-copy")
        shutil.copytree(self.tmp, copy)
        self.addCleanup(shutil.rmtree, copy, True)
        for now, trigger in ((T0 + 3000.0, sd.RecordTrigger(4)), (None, sd.PriceTrigger())):
            _, _, reloaded = self.build(copy)
            if now is None:
                now = drive.next_look
                self.assertEqual(reloaded.next_look, now)
            before = drive.evaluate(now=now, trigger=trigger, candidates=self.world())
            after = reloaded.evaluate(now=now, trigger=trigger, candidates=self.world())
            self.assertIsNotNone(before)
            self.assertEqual(before.to_dict(), after.to_dict())
        self.assertEqual((self.tmp / sd.LOG_FILENAME).read_bytes(), (copy / sd.LOG_FILENAME).read_bytes())

    def test_the_log_is_completed_after_a_stop_mid_append(self) -> None:
        state, dyn, drive = self.build(self.tmp)
        for position in (1, 2):
            drive.evaluate(now=T0 + position, trigger=sd.RecordTrigger(position), candidates=self.world())
        log = self.tmp / sd.LOG_FILENAME
        lines = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(lines[0] + lines[1][: len(lines[1]) // 2])  # committed, torn in the log
        _, _, restarted = self.build(self.tmp)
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
            drive = sd.SubjectiveDrive(state, CognitiveDynamics(None, capacity_rate=CAP), self.tmp / agent)
            ev = drive.evaluate(now=T0, trigger=sd.RecordTrigger(5), candidates=world)
            # The world's readings in both tables are the same; only the agent's own history differs.
            self.assertEqual([(r.h_exo, r.empowerment, r.changes, r.writes, r.followed) for r in ev.table],
                             [(2.0, 1.0, 0, 4, 2)] * 2)
            tables[agent] = [r.thing for r in ev.table]
        self.assertEqual(tables, {"a": ["x", "y"], "b": ["y", "x"]})

    def test_the_rule_goes_only_strictly_above_the_price_and_breaks_ties_by_name(self) -> None:
        row = want_of(looked(), changes=1)
        self.assertEqual(sd.decide([row], row.want)[2], sd.NOTHING)
        self.assertEqual(sd.decide([row], math.nextafter(row.want, -math.inf))[2], sd.GO)
        same = [sd.want(sd.Candidate(k, readings()), sd.ThingHistory()) for k in ("q", "b", "m")]
        for order in (same, same[::-1]):
            self.assertEqual([r.thing for r in sd.decide(order, 0.0)[0]], ["b", "m", "q"])

    def test_the_module_names_no_concrete_object(self) -> None:
        source = MODULE.read_text(encoding="utf-8").lower()
        for name in ("terminal", "browser", "app_object", "chats", "moments", "seed_objects", "places.places"):
            self.assertNotIn(name, source)


if __name__ == "__main__":
    unittest.main()
