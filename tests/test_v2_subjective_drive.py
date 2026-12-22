"""Ghost Bot v2 Wave 3B: the subjective drive and wake homeostat, with the Tier-2 proofs of §3.3 run for real.

The shared field comes from a real `ObjectiveBroadcastField`; two agents read the same bytes and
diverge only through their private profiles. The 24 h homeostasis run and the chronic-noise run
drive the real `CognitiveDynamics` homeostat through a simulated clock; nothing is mocked.
"""

from __future__ import annotations

import ast
import itertools
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import harness_agent.tree.subjective_drive as sdh_mod
from harness_agent.places import objective_broadcast as ob
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.tree.subjective_drive import (
    CHANNELS,
    PersonalityProfile,
    SubjectiveDriveAndHomeostat,
    js_divergence,
    normalize_field,
    validate_eval_trigger,
)

T0 = 1_800_000_000.0
REPO = Path(__file__).resolve().parents[1]
MODULE = REPO / "packages" / "agent" / "harness_agent" / "tree" / "subjective_drive.py"
LAMBDA_CAP = 0.002
WAKE_KEYS = {"wake_id", "ts", "agent_id", "eval_trigger", "schedule_creator", "gamma_t", "lambda_t", "mu_t",
             "lambda_cap", "winner_node", "winner_drive", "decision", "next_wakeup_time", "channel_scales",
             "candidates", "seq"}
CANDIDATE_KEYS = {"s_raw", "s_norm", "dot", "w_slow", "tension", "fatigue", "drive"}


def ev(k: int | str) -> dict[str, str]:
    return {"kind": "event", "event_id": f"ev-{k}"}


def hot_field(n: int) -> dict[str, dict[str, float]]:
    return {f"src{i}": {"empowerment": 3.9, "h_exo": 4.6, "kappa_ext": 1.0, "kappa_write": 1.0, "unprocessed": 6.0}
            for i in range(n)}


class Loops:
    """An `OpenLoopPort`: one loop per node, `base * 0.5 ** (dt / half_life)` (the W3A decay law)."""

    def __init__(self, tensions: dict[str, float], t0: float, half_life_s: float = 72 * 3600.0) -> None:
        self.tensions, self.t0, self.half_life_s = tensions, t0, half_life_s

    def node_tension(self, node_id: str, now: float) -> float:
        base = self.tensions.get(node_id, 0.0)
        return base * 0.5 ** (max(0.0, now - self.t0) / self.half_life_s)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def sdh(self, weights=(0.6,) * 5, name: str = "a", **kw) -> SubjectiveDriveAndHomeostat:
        prof_kw = {k: kw.pop(k) for k in ("beta_fatigue", "tau_fatigue_s", "fatigue_gain", "base_threshold") if k in kw}
        return SubjectiveDriveAndHomeostat(PersonalityProfile(name, weights, **prof_kw), self.root / name, **kw)


class ProfileAndTriggerTests(Base):
    def test_channels_are_the_broadcast_fields_own(self) -> None:
        self.assertIs(CHANNELS, ob.CHANNELS)
        self.assertEqual(CHANNELS, ("empowerment", "h_exo", "kappa_ext", "kappa_write", "unprocessed"))

    def test_profile_validates_channels_and_signs(self) -> None:
        self.assertEqual(PersonalityProfile("a", {"h_exo": 2.0}).vector, (0.0, 2.0, 0.0, 0.0, 0.0))
        self.assertEqual(PersonalityProfile("a", [1, 2, 3, 4, 5]).weight_map()["unprocessed"], 5.0)
        for bad in ({"u_o": 1.0}, {"empowerment": -0.1}, [1.0, 2.0], [1, 2, 3, 4, float("nan")], "abcde"):
            with self.subTest(weights=bad), self.assertRaises(ValueError):
                PersonalityProfile("a", bad)
        with self.assertRaises(ValueError):
            PersonalityProfile("", [1] * 5)
        with self.assertRaises(ValueError):
            PersonalityProfile("a", [1] * 5, tau_fatigue_s=0.0)

    def test_eval_trigger_is_required_and_strict_and_a_bad_one_writes_nothing(self) -> None:
        s = self.sdh()
        good = [ev(1), {"kind": "threshold_crossing", "from_wake_id": "wake-x", "scheduled_at": T0},
                {"kind": "schedule", "schedule_id": "cal-1", "schedule_creator": "owner"}]
        for g in good:
            self.assertEqual(validate_eval_trigger(g)["kind"], g["kind"])
        bad = [None, {}, {"kind": "timer"}, {"kind": "event"}, {"kind": "event", "event_id": "  "},
               # an unknown kind is refused even when it carries a valid schedule's fields
               {"kind": "timer", "schedule_id": "c", "schedule_creator": "owner"},
               {"kind": "threshold_crossing", "from_wake_id": "w"},
               {"kind": "threshold_crossing", "from_wake_id": "w", "scheduled_at": float("inf")},
               {"kind": "schedule", "schedule_id": "c"},
               {"kind": "schedule", "schedule_id": "c", "schedule_creator": "cron"}]
        for b in bad:
            with self.subTest(trigger=b), self.assertRaises(ValueError):
                s.evaluate_candidates(hot_field(1), T0, eval_trigger=b)
        self.assertFalse(s.wakes_path.exists())
        with self.assertRaises(TypeError):
            s.evaluate_candidates(hot_field(1), T0)  # eval_trigger has no default

    def test_schedule_creator_comes_from_the_schedule(self) -> None:
        s = self.sdh()
        d = s.evaluate_candidates(hot_field(1), T0, eval_trigger={"kind": "schedule", "schedule_id": "c1",
                                                                  "schedule_creator": "scenario"})
        self.assertEqual(d.schedule_creator, "scenario")
        self.assertEqual(s.evaluate_candidates(hot_field(1), T0 + 1, eval_trigger=ev(2)).schedule_creator, "none")
        with self.assertRaises(ValueError):
            s.evaluate_candidates(hot_field(1), T0 + 2, eval_trigger=ev(3), schedule_creator="cron")


class NormalizationTests(Base):
    """§3.3 proof 2: floor-bounded normalization."""

    def test_bit_scale_channel_does_not_drown_a_unit_channel(self) -> None:
        scales, raw, norm = normalize_field({"term": {"empowerment": 3.9}, "repo": {"kappa_write": 1.0}})
        self.assertEqual(scales["empowerment"], 3.9)
        self.assertEqual(scales["kappa_write"], 1.0)
        self.assertEqual(norm["term"]["empowerment"], 1.0)
        self.assertEqual(norm["repo"]["kappa_write"], 1.0)
        s = self.sdh({"empowerment": 1.0, "kappa_write": 1.0})
        d = s.evaluate_candidates({"term": {"empowerment": 3.9}, "repo": {"kappa_write": 1.0}}, T0, eval_trigger=ev(1))
        self.assertAlmostEqual(d.candidates["term"]["dot"], d.candidates["repo"]["dot"], places=12)

    def test_lone_near_zero_candidate_is_not_inflated(self) -> None:
        scales, _, norm = normalize_field({"quiet": {c: 0.02 for c in CHANNELS}})
        self.assertEqual(set(scales.values()), {1.0})
        self.assertEqual(norm["quiet"], {c: 0.02 for c in CHANNELS})
        d = self.sdh((1.0,) * 5).evaluate_candidates({"quiet": {c: 0.02 for c in CHANNELS}}, T0, eval_trigger=ev(1))
        self.assertAlmostEqual(d.candidates["quiet"]["dot"], 0.10, places=12)
        self.assertEqual(d.decision, "silent")

    def test_negative_and_missing_channels(self) -> None:
        _, raw, norm = normalize_field({"a": {"h_exo": -2.0}, "b": {}})
        self.assertEqual(raw["a"]["h_exo"], -2.0)
        self.assertEqual(norm["a"]["h_exo"], 0.0)
        self.assertEqual(norm["b"], {c: 0.0 for c in CHANNELS})
        for bad in ({"": {}}, {"a": 3}, {"a": {"h_exo": float("nan")}}, [("a", {})]):
            with self.subTest(field=bad), self.assertRaises(ValueError):
                normalize_field(bad)


class DriveEquationTests(Base):
    def test_drive_is_exactly_the_governing_equation(self) -> None:
        loops = Loops({"b": 0.9}, T0, half_life_s=3600.0)
        s = self.sdh((0.3, 0.7, 0.2, 1.1, 0.4), beta_fatigue=0.55, fatigue_gain=0.6, tau_fatigue_s=1800.0)
        field = {"a": {"empowerment": 3.0, "h_exo": 1.5, "unprocessed": 4.0}, "b": {"kappa_ext": 1.0, "h_exo": 0.5}}
        d1 = s.evaluate_candidates(field, T0, eval_trigger=ev(1), open_loops=loops)
        self.assertTrue(d1.woke)
        winner = d1.winner_node
        t = T0 + 900.0
        d2 = s.evaluate_candidates(field, t, eval_trigger=ev(2), open_loops=loops)
        scales = {"empowerment": 3.0, "h_exo": 1.5, "kappa_ext": 1.0, "kappa_write": 1.0, "unprocessed": 4.0}
        self.assertEqual(d2.channel_scales, scales)
        w = dict(zip(CHANNELS, (0.3, 0.7, 0.2, 1.1, 0.4)))
        for node, vec in field.items():
            dot = math.fsum(w[c] * max(0.0, vec.get(c, 0.0)) / scales[c] for c in CHANNELS)
            tension = loops.node_tension(node, t)
            fat = 0.6 * math.exp(-900.0 / 1800.0) if node == winner else 0.0
            expected = 1.0 * dot + tension - 0.55 * fat
            c = d2.candidates[node]
            self.assertAlmostEqual(c["dot"], dot, places=12)
            self.assertAlmostEqual(c["tension"], tension, places=12)
            self.assertAlmostEqual(c["fatigue"], fat, places=12)
            self.assertAlmostEqual(c["drive"], expected, places=9)
            self.assertEqual(set(c), CANDIDATE_KEYS)

    def test_winner_ties_go_to_the_lowest_id_and_empty_field_is_silent(self) -> None:
        s = self.sdh()
        d = s.evaluate_candidates({"zeta": {"h_exo": 2.0}, "alpha": {"h_exo": 2.0}}, T0, eval_trigger=ev(1))
        self.assertEqual(d.winner_node, "alpha")
        e = s.evaluate_candidates({}, T0 + 1, eval_trigger=ev(2))
        self.assertIsNone(e.winner_node)
        self.assertEqual(e.decision, "silent")
        self.assertIsNone(e.next_wakeup_time)

    def test_low_signal_winner_is_a_zero_llm_reflex_and_costs_no_wake(self) -> None:
        s = self.sdh()
        lam0 = s.dynamics.equilibrium_state(T0)["lambda"]
        d = s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(1), low_signal_nodes={"src0"})
        self.assertEqual(d.decision, "zero_llm_reflex")
        self.assertEqual(s.dynamics.equilibrium_state(T0)["lambda"], lam0)
        self.assertEqual(s.fatigue("src0", T0), 0.0)
        d2 = s.evaluate_candidates(hot_field(1), T0 + 1, eval_trigger=ev(2))
        self.assertEqual(d2.decision, "wake_model")
        self.assertGreater(s.dynamics.equilibrium_state(T0 + 1)["lambda"], lam0)

    def test_time_never_runs_backwards(self) -> None:
        s = self.sdh()
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(1))
        with self.assertRaises(ValueError):
            s.evaluate_candidates(hot_field(1), T0 - 1, eval_trigger=ev(2))


class SatiationOrderingTests(Base):
    """Satiation decides which source a wake goes to, not only how often (astra #856/#858). Three
    untied sources with dots 1.05 > 1.04 > 1.03, w_slow 1, no tension, no initial fatigue, one
    evaluation per minute: satiation rotates A, B, C and then falls silent below gamma; without it
    every wake goes to A. Every name assignment and input order must give the same sequence."""

    DOTS = (1.05, 1.04, 1.03)  # h_exo carries the difference, kappa_ext a common 0.5; both <= 1, so Z_c = 1

    def run_four(self, names: tuple[str, ...], order: tuple[int, ...], beta: float, tag: str) -> list:
        s = self.sdh({"h_exo": 1.0, "kappa_ext": 1.0}, name=tag, beta_fatigue=beta)
        field = {names[i]: {"h_exo": round(self.DOTS[i] - 0.5, 10), "kappa_ext": 0.5} for i in order}
        return [s.evaluate_candidates(field, T0 + 60 * k, eval_trigger=ev(k)) for k in range(4)]

    def test_satiation_rotates_untied_sources_then_goes_silent(self) -> None:
        n = 0
        for names in itertools.permutations(("alpha", "mid", "zeta")):
            for order in itertools.permutations(range(3)):
                n += 1
                d = self.run_four(names, order, 0.55, f"on{n}")
                ctx = f"names={names} order={order}"
                self.assertEqual([x.winner_node for x in d[:3]], list(names), ctx)
                self.assertEqual([x.decision for x in d], ["wake_model"] * 3 + ["silent"], ctx)
                self.assertAlmostEqual(d[0].candidates[names[0]]["dot"], 1.05, places=12, msg=ctx)
                self.assertEqual({c["w_slow"] for c in d[0].candidates.values()}, {1.0}, ctx)
                self.assertAlmostEqual(d[3].gamma_t, 0.85, places=2, msg=ctx)
                self.assertAlmostEqual(d[3].winner_drive, 1.05 - 0.55 * 0.60 * math.exp(-180 / 1800), places=9,
                                       msg=ctx)  # 0.7514: A, recovered longest, still under gamma
                self.assertLess(d[3].winner_drive, d[3].gamma_t, ctx)
        self.assertEqual(n, 36)

    def test_without_satiation_every_wake_goes_to_the_top_source(self) -> None:
        n = 0
        for names in itertools.permutations(("alpha", "mid", "zeta")):
            for order in itertools.permutations(range(3)):
                n += 1
                d = self.run_four(names, order, 0.0, f"off{n}")
                ctx = f"names={names} order={order}"
                self.assertEqual([x.winner_node for x in d], [names[0]] * 4, ctx)
                self.assertEqual([x.decision for x in d], ["wake_model"] * 4, ctx)
                self.assertAlmostEqual(d[3].winner_drive, 1.05, places=12, msg=ctx)
                self.assertAlmostEqual(d[3].gamma_t, 0.85, places=2, msg=ctx)
        self.assertEqual(n, 36)


class DivergenceTests(Base):
    """§3.3 proof 1 (#15a): one byte-identical world, two private readings."""

    def test_two_personalities_diverge_on_the_same_world(self) -> None:
        obf = ObjectiveBroadcastField()
        obf.register_prior("terminal", declared_action_count=16, kappa_ext=0, kappa_write=1)
        obf.register_prior("feed", declared_action_count=2, kappa_ext=1, kappa_write=0)
        for i in range(64):
            obf.record_exogenous("feed", "", f"post:{i % 24}")
        obf.update_calibration("feed")
        before = obf.snapshot_hash()
        field = {o: obf.vector(o) for o in ("terminal", "feed")}
        frozen = json.dumps(field, sort_keys=True)
        a = self.sdh({"empowerment": 1.0, "kappa_write": 1.0, "h_exo": 0.1, "kappa_ext": 0.1}, name="A")
        b = self.sdh({"h_exo": 1.0, "kappa_ext": 1.0, "empowerment": 0.1, "kappa_write": 0.1}, name="B")
        da = a.evaluate_candidates(field, T0, eval_trigger=ev(1))
        db = b.evaluate_candidates(field, T0, eval_trigger=ev(1))
        self.assertEqual((da.winner_node, db.winner_node), ("terminal", "feed"))
        js = js_divergence(da.choice_distribution(), db.choice_distribution())
        self.assertGreaterEqual(js, 0.15)
        self.assertEqual(obf.snapshot_hash(), before)
        self.assertEqual(json.dumps(field, sort_keys=True), frozen)
        self.assertEqual(da.channel_scales, db.channel_scales)

    def test_js_divergence_bounds(self) -> None:
        self.assertEqual(js_divergence({"a": 0.5, "b": 0.5}, {"a": 0.5, "b": 0.5}), 0.0)
        self.assertAlmostEqual(js_divergence({"a": 1.0}, {"b": 1.0}), 1.0, places=12)


class WakesLogTests(Base):
    def test_one_append_only_row_per_evaluation_with_the_full_schema(self) -> None:
        s = self.sdh()
        rows_seen: list[str] = []
        triggers = [ev(1), {"kind": "threshold_crossing", "from_wake_id": "wake-0", "scheduled_at": T0 + 60},
                    {"kind": "schedule", "schedule_id": "cal-9", "schedule_creator": "agent"}]
        for i, trig in enumerate(triggers):
            d = s.evaluate_candidates(hot_field(2), T0 + 60 * i, eval_trigger=trig)
            lines = s.wakes_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[: len(rows_seen)], rows_seen)  # earlier rows untouched
            self.assertEqual(len(lines), i + 1)
            rows_seen = lines
            row = json.loads(lines[-1])
            self.assertEqual(set(row), WAKE_KEYS)
            self.assertEqual(row, json.loads(json.dumps(d.to_record())))
            self.assertEqual(row["eval_trigger"]["kind"], trig["kind"])
            self.assertIn(row["decision"], sdh_mod.DECISIONS)
            self.assertEqual(row["lambda_cap"], LAMBDA_CAP)
            for c in row["candidates"].values():
                self.assertEqual(set(c), CANDIDATE_KEYS)
        ids = [json.loads(x)["wake_id"] for x in rows_seen]
        self.assertEqual(len(set(ids)), 3)
        self.assertTrue(all(i.startswith("wake-") for i in ids))
        self.assertNotIn(b"\r", s.wakes_path.read_bytes())

    def test_evaluations_that_do_not_wake_are_logged_too(self) -> None:
        s = self.sdh()  # weights 0.6: the weak field stays silent, the hot one would wake
        decisions = [s.evaluate_candidates({"x": {"h_exo": 0.1}}, T0 + k, eval_trigger=ev(k)).decision for k in range(3)]
        decisions.append(s.evaluate_candidates({}, T0 + 9, eval_trigger=ev(9)).decision)
        decisions.append(s.evaluate_candidates(hot_field(1), T0 + 10, eval_trigger=ev(10),
                                               low_signal_nodes={"src0"}).decision)
        self.assertEqual(decisions, ["silent"] * 4 + ["zero_llm_reflex"])
        self.assertEqual([r["decision"] for r in s.read_wakes()], decisions)

    def test_gamma_starts_at_base_and_the_shadow_price_rises_under_load(self) -> None:
        s = self.sdh(base_threshold=0.9)
        first = s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(0))
        self.assertEqual((first.gamma_t, first.mu_t), (0.9, 0.0))
        last = first
        for k in range(1, 240):
            last = s.evaluate_candidates(hot_field(1), T0 + 60 * k, eval_trigger=ev(k))
        self.assertGreater(last.mu_t, 0.0)
        self.assertAlmostEqual(last.gamma_t, 0.9 + last.mu_t, places=9)


class NextWakeupTests(Base):
    def test_satiation_recovery_is_solved_without_polling(self) -> None:
        s = self.sdh((0.35,) * 5)  # dot 1.05 wakes; the visit's satiation (0.33) drops it below 0.85
        field = {"a": {"h_exo": 1.0, "kappa_ext": 1.0, "empowerment": 1.0}}
        d = s.evaluate_candidates(field, T0, eval_trigger=ev(1))
        self.assertTrue(d.woke)
        nxt = d.next_wakeup_time
        self.assertIsNotNone(nxt)
        self.assertGreater(nxt, T0 + 600.0)
        self.assertLess(nxt, T0 + 3600.0)
        before = (s.wakes_path.read_bytes(), s.state_path.read_bytes(), s.fatigue("a", nxt))
        margin = lambda t: s.drive("a", field, t) - s.threshold(t)  # noqa: E731
        self.assertGreaterEqual(margin(nxt), -1e-9)
        self.assertLess(margin(nxt - 0.01), 0.0)
        self.assertEqual(s.next_wakeup_time(field, T0), nxt)
        self.assertEqual((s.wakes_path.read_bytes(), s.state_path.read_bytes(), s.fatigue("a", nxt)), before)

    def test_loop_tension_brings_the_wake_forward_and_unreachable_is_none(self) -> None:
        field = {"a": {"h_exo": 1.0}}
        quiet = self.sdh((0.4,) * 5, name="q")
        self.assertIsNone(quiet.next_wakeup_time(field, T0))
        self.assertEqual(quiet.next_wakeup_time({}, T0), None)

        class Rising:
            def node_tension(self, node_id: str, now: float) -> float:
                return 0.8 * (1.0 - math.exp(-(now - T0) / 7200.0))

        t = quiet.next_wakeup_time(field, T0, open_loops=Rising())
        self.assertIsNotNone(t)
        expected = T0 - 7200.0 * math.log(1.0 - (0.85 - 0.4) / 0.8)  # 0.4 + tension(t) = gamma_0
        self.assertAlmostEqual(t, expected, delta=0.01)
        self.assertEqual(quiet.next_wakeup_time(field, T0, open_loops=Rising(), horizon_s=600.0), None)


class ChronicNoiseTests(Base):
    """§3.3 proof 3 (#13): wasted wakes depress a noisy source's slow weight."""

    def run_source(self, valuable: bool) -> tuple[float, float, float]:
        s = self.sdh((0.5,) * 5, name="v" if valuable else "n")
        noise = {"src": {"empowerment": 0.5, "h_exo": 3.0, "kappa_ext": 1.0, "unprocessed": 2.0}}
        woke = []
        for k in range(240):  # an arrival every 5 minutes for 20 hours
            t = T0 + 300 * k
            d = s.evaluate_candidates(noise, t, eval_trigger=ev(k))
            woke.append(d.woke)
            if d.woke:
                s.record_outcome("src", t, valuable=valuable, wake_id=d.wake_id)
        q = len(woke) // 4
        return sum(woke[:q]) / q, sum(woke[-q:]) / q, s.slow_weight("src", T0 + 300 * 240)

    def test_late_wasted_wake_rate_falls_to_a_quarter(self) -> None:
        early, late, w = self.run_source(valuable=False)
        self.assertGreater(early, 0.0)
        self.assertLessEqual(late, 0.25 * early)
        self.assertLess(w, 0.6)

    def test_a_useful_source_keeps_its_weight(self) -> None:
        early, late, w = self.run_source(valuable=True)
        self.assertGreater(w, 1.0)
        self.assertGreater(late, 0.25 * early)

    def test_record_outcome_uses_the_homeostat_cost(self) -> None:
        s = self.sdh()
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(1))
        cost = s.dynamics.marginal_cost(T0)
        out = s.record_outcome("src0", T0, valuable=False)
        self.assertAlmostEqual(out["reward"], -cost, places=12)
        self.assertAlmostEqual(out["w_slow"], 1.0 - 0.25 * cost, places=5)
        out2 = s.record_outcome("src0", T0, valuable=True, cost_override=0.5)
        self.assertEqual((out2["cost"], out2["reward"]), (0.5, 0.5))
        with self.assertRaises(ValueError):
            s.record_outcome("", T0, valuable=True)


class HomeostasisTests(Base):
    """§3.3 proof 4 (#14): 24 h of high broadcast, an evaluation every minute, no rewards reported."""

    def day(self, **kw) -> dict[str, float]:
        s = self.sdh(name=f"h{len(list(self.root.iterdir()))}", **kw)
        field = hot_field(3)
        per_hour, by_node = [0] * 24, {}
        for k in range(24 * 60):
            d = s.evaluate_candidates(field, T0 + 60.0 * k, eval_trigger=ev(k))
            if d.woke:
                per_hour[k // 60] += 1
                by_node[d.winner_node] = by_node.get(d.winner_node, 0) + 1
        cap_h = LAMBDA_CAP * 3600.0
        total = sum(per_hour)
        excess = {h: sum(per_hour[:h]) - cap_h * h for h in (2, 6, 12, 24)}  # N(T) - lambda_cap * T
        return {"day": total / (cap_h * 24), "steady": sum(per_hour[2:]) / (cap_h * 22), "peak": max(per_hour),
                "top_share": max(by_node.values()) / total, "excess": excess, "total": total}

    def test_full_stays_at_the_cap_and_each_ablation_breaks_it(self) -> None:
        """Contract §8 (A6) items 4a to 4d."""
        full = self.day()
        no_mu = self.day(homeostasis=False)
        no_sat = self.day(beta_fatigue=0.0)
        both = self.day(homeostasis=False, beta_fatigue=0.0)
        # 4a. Full: hours 2 to 24 at the capacity ceiling; the warm-up excess is paid once and does not grow.
        self.assertLessEqual(full["steady"], 1.05)
        self.assertLessEqual(full["day"], 1.20)
        self.assertLessEqual(full["top_share"], 0.5)
        for h in (6, 12, 24):
            self.assertLessEqual(full["excess"][h], full["excess"][2] + 2, (h, full["excess"]))
        # 4b. mu = 0: the total rate runs away for the whole day.
        self.assertGreaterEqual(no_mu["steady"], 3.0)
        # 4c. beta_f = 0 (homeostat on): one source takes every wake and the bursts are not damped.
        self.assertGreaterEqual(no_sat["top_share"], 0.9)
        self.assertGreaterEqual(no_sat["peak"], 1.5 * full["peak"])
        # 4d. Both off: every evaluation wakes the model.
        self.assertEqual(both["total"], 24 * 60)


class PersistenceTests(Base):
    def test_reopen_continues_and_replay_is_deterministic(self) -> None:
        loops = Loops({"src1": 0.4}, T0)
        a = self.sdh(name="r")
        for k in range(30):
            d = a.evaluate_candidates(hot_field(2), T0 + 120 * k, eval_trigger=ev(k), open_loops=loops)
            if d.woke and k % 3 == 0:
                a.record_outcome(d.winner_node, T0 + 120 * k, valuable=False)
        reopened = self.sdh(name="r")
        t = T0 + 120 * 30
        self.assertEqual(reopened.fatigue("src0", t), a.fatigue("src0", t))
        self.assertEqual(reopened.slow_weight("src0", t), a.slow_weight("src0", t))
        self.assertAlmostEqual(reopened.threshold(t), a.threshold(t), places=9)
        da = a.evaluate_candidates(hot_field(2), t, eval_trigger=ev("x"), open_loops=loops)
        with self.assertRaises(ValueError):  # the reopened copy knows the clock already moved on
            reopened.evaluate_candidates(hot_field(2), T0 + 120 * 29 - 1, eval_trigger=ev("y"))
        self.assertTrue(da.wake_id.startswith("wake-"))

        def replay(name: str) -> bytes:  # the same agent, replayed into two fresh directories
            s = SubjectiveDriveAndHomeostat(PersonalityProfile("replayer", (0.6,) * 5), self.root / name)
            for k in range(30):
                d = s.evaluate_candidates(hot_field(2), T0 + 120 * k, eval_trigger=ev(k), open_loops=loops)
                if d.woke and k % 3 == 0:
                    s.record_outcome(d.winner_node, T0 + 120 * k, valuable=False)
            return s.wakes_path.read_bytes()

        self.assertEqual(replay("p1"), replay("p2"))

    def test_state_of_another_agent_is_refused(self) -> None:
        self.sdh(name="x").evaluate_candidates(hot_field(1), T0, eval_trigger=ev(1))
        with self.assertRaises(ValueError):
            SubjectiveDriveAndHomeostat(PersonalityProfile("someone-else", [1] * 5), self.root / "x")


class Stacked:
    """An open-loop port where one loop of tension `base` opens on `node` every `every_s`, up to `n`."""

    def __init__(self, node: str, t0: float, *, base: float = 0.9, every_s: float = 600.0, n: int = 16) -> None:
        self.node, self.t0, self.base, self.every_s, self.n = node, t0, base, every_s, n

    def node_tension(self, node_id: str, now: float) -> float:
        if node_id != self.node or now < self.t0:
            return 0.0
        return self.base * min(self.n, int((now - self.t0) // self.every_s))


class ColdReviewRegressionTests(Base):
    """astra room #875: five failures of `fed1645a`, each pinned by the input that showed it."""

    def margin_at(self, s, field, t, loops=None) -> float:
        return max(s.drive(v, field, t, open_loops=loops) for v in field) - s.threshold(t)

    def test_1_a_short_excursion_between_probes_is_still_found(self) -> None:
        """Write channel 0.54 plus a real loop of 0.54 halving every 5400 s: after the first visit the
        drive clears the threshold for about 40 s, between two of the old log-spaced probes."""
        field = {"a": {"kappa_write": 1.0}}
        loops = Loops({"a": 0.54}, T0, half_life_s=5400.0)
        s = self.sdh(weights={"kappa_write": 0.54})
        d = s.evaluate_candidates(field, T0, eval_trigger=ev(0), open_loops=loops)
        self.assertEqual(d.decision, "wake_model")
        first = next((T0 + x for x in range(1, 4000) if self.margin_at(s, field, T0 + x, loops) >= 0.0), None)
        self.assertIsNotNone(first)  # the excursion is real
        self.assertIsNotNone(d.next_wakeup_time)
        self.assertLessEqual(abs(d.next_wakeup_time - first), 1.0, (d.next_wakeup_time - T0, first - T0))
        self.assertGreaterEqual(self.margin_at(s, field, d.next_wakeup_time, loops), -1e-9)

    def test_1b_a_flat_edged_window_between_far_probes_is_found_by_the_gap_cap(self) -> None:
        """fable #902: an excursion the slope test cannot see. Tension steps up for 600 s and back, flat on
        both sides, placed between two log-spaced probes more than 800 s apart (past +9000 s). Only the
        gap cap puts a probe inside it."""
        horizon = sdh_mod.DEFAULT_HORIZON_S
        logs = [horizon ** (k / sdh_mod._PROBES) for k in range(sdh_mod._PROBES + 1)]
        lo, hi = next((a, b) for a, b in zip(logs, logs[1:]) if a > 9000.0 and b - a > 800.0)
        start = lo + (hi - lo - 600.0) / 2.0

        class Step:
            def node_tension(self, node_id: str, now: float) -> float:
                return 2.0 if T0 + start <= now <= T0 + start + 600.0 else 0.0

        s = self.sdh(weights={"kappa_write": 0.3})
        field = {"a": {"kappa_write": 1.0}}
        self.assertLess(s.drive("a", field, T0, open_loops=Step()), s.threshold(T0))
        self.assertTrue(all(s.drive("a", field, T0 + x, open_loops=Step()) < s.threshold(T0 + x) for x in (lo, hi)))
        nxt = s.next_wakeup_time(field, T0, open_loops=Step())
        self.assertIsNotNone(nxt)
        self.assertAlmostEqual(nxt, T0 + start, delta=1.0)

    def test_2_a_filtered_source_that_stays_loud_is_not_rescheduled(self) -> None:
        """A low-signal winner above the threshold does not cross it again, so following the log must
        not produce a run of schedules a few milliseconds apart."""
        s = self.sdh()
        field = {"noise": hot_field(1)["src0"]}
        t, times = T0, []
        d = s.evaluate_candidates(field, t, eval_trigger=ev(0), low_signal_nodes={"noise"})
        self.assertEqual(d.decision, "zero_llm_reflex")
        for _ in range(12):
            if d.next_wakeup_time is None:
                break
            times.append(d.next_wakeup_time)
            trigger = {"kind": "threshold_crossing", "from_wake_id": d.wake_id, "scheduled_at": d.next_wakeup_time}
            d = s.evaluate_candidates(field, d.next_wakeup_time, eval_trigger=trigger, low_signal_nodes={"noise"})
        self.assertEqual(times, [])
        # With a real source also above the threshold, the real one wakes and the filtered one waits.
        both = {"noise": hot_field(1)["src0"], "real": {k: v * 0.9 for k, v in hot_field(1)["src0"].items()}}
        d = s.evaluate_candidates(both, t + 1.0, eval_trigger=ev(1), low_signal_nodes={"noise"})
        self.assertGreater(d.candidates["noise"]["drive"], d.candidates["real"]["drive"])
        self.assertEqual((d.decision, d.winner_node), ("wake_model", "real"))

    def test_3_a_reopened_agent_decides_exactly_as_the_running_one(self) -> None:
        """A wasted wake leaves an unrounded slow weight; a reopen must not round it (astra: drive
        0.84999832 running vs 0.85000732 reopened, silent vs wake)."""
        field = {"a": {"empowerment": 1.0}}

        def history(name: str) -> SubjectiveDriveAndHomeostat:
            s = self.sdh(weights={"empowerment": 1.0}, name=name)
            d = s.evaluate_candidates(field, T0, eval_trigger=ev(0))
            s.record_outcome("a", T0 + 1.0, valuable=False)
            self.assertEqual(d.decision, "wake_model")
            return s

        running = history("run")
        history("re")
        reopened = self.sdh(weights={"empowerment": 1.0}, name="re")
        moved = [(97.0 * k, running.drive("a", field, T0 + 97.0 * k), reopened.drive("a", field, T0 + 97.0 * k))
                 for k in range(1, 400)
                 if (reopened.drive("a", field, T0 + 97.0 * k), reopened.threshold(T0 + 97.0 * k))
                 != (running.drive("a", field, T0 + 97.0 * k), running.threshold(T0 + 97.0 * k))]
        self.assertEqual(moved[:3], [])

    def test_4_a_failed_state_write_loses_nothing_and_never_reuses_a_wake_id(self) -> None:
        """The row is on disk, the state write fails, the process dies: the reopened agent keeps the
        visit and the wake count, and a retry in the same instant gets a new wake_id."""
        field = hot_field(2)
        twin = self.sdh(name="twin")
        s = self.sdh(name="crash")
        for k in range(3):
            twin.evaluate_candidates(field, T0 + 60.0 * k, eval_trigger=ev(k))
            s.evaluate_candidates(field, T0 + 60.0 * k, eval_trigger=ev(k))
        t = T0 + 180.0
        twin.evaluate_candidates(field, t, eval_trigger=ev(3))
        real_write = sdh_mod.atomic_write
        sdh_mod.atomic_write = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                s.evaluate_candidates(field, t, eval_trigger=ev(3))
        finally:
            sdh_mod.atomic_write = real_write
        reopened = self.sdh(name="crash")  # the crashed process is gone; only the disk remains
        for node in field:
            self.assertEqual(reopened.fatigue(node, t + 1), twin.fatigue(node, t + 1))
        self.assertEqual(reopened.threshold(t + 1), twin.threshold(t + 1))
        self.assertEqual(reopened.dynamics._eq.wake_count, twin.dynamics._eq.wake_count)
        retry = reopened.evaluate_candidates(field, t, eval_trigger=ev("3-retry"))
        ids = [r["wake_id"] for r in reopened.read_wakes()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([r["seq"] for r in reopened.read_wakes()], list(range(1, len(ids) + 1)))
        self.assertEqual(retry.seq, 5)

    def test_4b_a_failed_append_changes_nothing(self) -> None:
        s = self.sdh()
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(0))
        before = (s.fatigue("src0", T0 + 60), s.threshold(T0 + 60), s._seq)
        real = s._append_wake
        s._append_wake = lambda record: (_ for _ in ()).throw(OSError("disk full"))
        with self.assertRaises(OSError):
            s.evaluate_candidates(hot_field(1), T0 + 60, eval_trigger=ev(1))
        s._append_wake = real
        self.assertEqual((s.fatigue("src0", T0 + 60), s.threshold(T0 + 60), s._seq), before)

    def test_4d_two_writers_of_one_directory_never_share_a_wake_id(self) -> None:
        """fable #882: two instances on one state directory, the same instant, one evaluation each."""
        a, b = self.sdh(name="shared"), self.sdh(name="shared")
        da = a.evaluate_candidates(hot_field(2), T0, eval_trigger=ev("a"))
        db = b.evaluate_candidates(hot_field(2), T0, eval_trigger=ev("b"))
        rows = a.read_wakes()
        self.assertEqual([r["seq"] for r in rows], [1, 2])
        self.assertEqual(len({r["wake_id"] for r in rows}), 2)
        self.assertNotEqual(da.wake_id, db.wake_id)
        # b applied a's wake before deciding: its row already sees a's visit.
        self.assertEqual(db.candidates[da.winner_node]["fatigue"], b.fatigue(da.winner_node, T0) - (
            b.profile.fatigue_gain if db.winner_node == da.winner_node else 0.0))
        self.assertEqual(b._replayed, [1])

    def test_4e_a_row_replayed_on_reopen_leaves_a_trace(self) -> None:
        s = self.sdh(name="trace")
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(0))
        real_write = sdh_mod.atomic_write
        sdh_mod.atomic_write = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                s.evaluate_candidates(hot_field(1), T0 + 60, eval_trigger=ev(1))
        finally:
            sdh_mod.atomic_write = real_write
        reopened = self.sdh(name="trace")
        reopened.save()
        self.assertEqual(json.loads((self.root / "trace" / "sdh_state.json").read_text())["journal_replayed"], [2])

    def test_field_hash_is_written_only_when_given(self) -> None:
        s = self.sdh()
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(0))
        s.evaluate_candidates(hot_field(1), T0 + 60, eval_trigger=ev(1), field_hash="abc123")
        rows = s.read_wakes()
        self.assertNotIn("field_hash", rows[0])
        self.assertEqual(rows[1]["field_hash"], "abc123")

    def test_4c_a_torn_last_row_is_dropped_on_reopen(self) -> None:
        """An append that died mid-line was never acknowledged: reopen drops it and keeps logging."""
        s = self.sdh(name="torn")
        s.evaluate_candidates(hot_field(1), T0, eval_trigger=ev(0))
        with s.wakes_path.open("ab") as fh:
            fh.write(b'{"wake_id": "wake-half')
        reopened = self.sdh(name="torn")
        d = reopened.evaluate_candidates(hot_field(1), T0 + 60, eval_trigger=ev(1))
        rows = reopened.read_wakes()
        self.assertEqual([r["seq"] for r in rows], [1, 2])
        self.assertEqual(rows[-1]["wake_id"], d.wake_id)

    def test_5_stacked_loop_tension_does_not_outrun_the_homeostat(self) -> None:
        """Three sources, an evaluation a minute, every wake wasted, and loops piling up on one source
        to 16 (astra: 34 wakes became 929, and hours 2 to 24 ran at 5.1 times the cap)."""
        s = self.sdh()
        field, loops = hot_field(3), Stacked("src0", T0)
        per_hour = [0] * 24
        for k in range(24 * 60):
            t = T0 + 60.0 * k
            d = s.evaluate_candidates(field, t, eval_trigger=ev(k), open_loops=loops)
            if d.woke:
                per_hour[k // 60] += 1
                s.record_outcome(d.winner_node, t, valuable=False)
        cap_h = LAMBDA_CAP * 3600.0
        late = sum(per_hour[12:]) / (cap_h * 12)
        sys.stderr.write(f"\n[stacked tension] wakes per hour {per_hour}; hours 12-24 at {late:.3f} x cap\n")
        self.assertLessEqual(late, 1.05, per_hour)
        self.assertLessEqual(sum(per_hour), 2.0 * cap_h * 24, per_hour)


class KernelPurityTests(unittest.TestCase):
    def test_no_timers_sleeps_or_polling_loops(self) -> None:
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, {"sleep", "Timer", "scheduler"}, ast.dump(node))
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                self.assertFalse({"time", "sched", "asyncio"} & {n.split(".")[0] for n in names}, names)
            if isinstance(node, ast.While):
                self.assertFalse(isinstance(node.test, ast.Constant) and node.test.value, "while True loop")

    def test_full_path_imports_and_a_clean_runtime_closure(self) -> None:
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertNotEqual(node.module, "harness_agent.places", "use the full module path")
        code = ("import sys; import harness_agent.tree.subjective_drive; "
                "print('\\n'.join(sorted(m for m in sys.modules if m.startswith(('harness_agent', 'benches')))))")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(str(REPO / p) for p in ("src", "packages/agent")))
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True,
                             cwd=REPO).stdout.split()
        self.assertIn("harness_agent.places.objective_broadcast", out)
        self.assertIn("harness_agent.tree.dynamics", out)
        forbidden = ("places.places", "memory.state", "places.chats", "places.seed_objects", "app_object",
                     "browser_object", "terminal_object", "places.moments", "benches.browser", "skill_growth",
                     "goal_context_compiler", "atomic_memory")
        self.assertEqual([m for m in out if m.endswith(forbidden) or ".".join(m.split(".")[-2:]) in forbidden], [])


if __name__ == "__main__":
    unittest.main()
