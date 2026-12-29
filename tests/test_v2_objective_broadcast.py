"""Ghost Bot v2 Wave 1 W1B: the objective broadcast field, with the Tier-2 numeric theorems run for real.

Diffusion runs on a real row-stochastic topology (a `TopologyPort`-shaped graph built here, the
same contract W1A's `EventTopologyGraph` implements): mass is conserved, the iteration contracts
by `gamma` toward the fixed point of `(I - gamma W~^T) S = (1 - gamma) M`, and three steps at
`gamma = 0.35` land within 1 % of it. The estimators are fed real interaction streams from five
archetypes. Nothing here mocks the field.
"""

from __future__ import annotations

import itertools
import json
import math
import random
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from harness_agent.places import objective_broadcast as ob
from harness_agent.places.objective_broadcast import CHANNELS, ObjectiveBroadcastField


class RandomTopology:
    """A `TopologyPort`: weighted random digraph, rows normalised; isolated nodes keep a self-loop."""

    def __init__(self, n: int, rnd: random.Random, *, isolated: int = 1, density: float = 0.4) -> None:
        self._nodes = tuple(f"n{i:02d}" for i in range(n))
        self._rows: dict[str, dict[str, float]] = {}
        for i, u in enumerate(self._nodes):
            weights = {v: rnd.random() for v in self._nodes if v != u and rnd.random() < density} if i >= isolated else {}
            total = math.fsum(weights.values())
            self._rows[u] = {v: w / total for v, w in weights.items()} if total else {u: 1.0}

    def nodes(self) -> tuple[str, ...]:
        return self._nodes

    def transition_matrix(self, t: float | None = None) -> dict[str, dict[str, float]]:
        return {u: dict(row) for u, row in self._rows.items()}


class FixedTopology:
    def __init__(self, rows: dict[str, dict[str, float]], nodes: tuple[str, ...] | None = None) -> None:
        self._rows = rows
        self._nodes = nodes if nodes is not None else tuple(rows)

    def nodes(self) -> tuple[str, ...]:
        return self._nodes

    def transition_matrix(self, t: float | None = None) -> dict[str, dict[str, float]]:
        return self._rows


@dataclass(frozen=True)
class Spec:  # the WorldObjectSpec shape from wave1_contracts.md section 1
    id: str
    kind: str
    declared_action_count: int
    kappa_ext: int
    kappa_write: int


@dataclass(frozen=True)
class Event:  # the WorldEvent fields the field reads
    source_id: str
    actor_id: str = ""
    action: str = ""
    outcome_key: str = ""
    prev_state_key: str = ""
    unprocessed_delta: float = 0.0
    unprocessed_abs: float | None = None
    caused_by: dict | None = None
    payload: dict | None = None


def seeded_field(rnd: random.Random, topo: RandomTopology, k: int = 8) -> ObjectiveBroadcastField:
    field = ObjectiveBroadcastField()
    for v in topo.nodes()[:k]:
        field.register_prior(v, declared_action_count=rnd.randint(1, 32), kappa_ext=rnd.randint(0, 1),
                             kappa_write=rnd.randint(0, 1), unprocessed=rnd.random() * 3)
    return field


def total(field: dict[str, dict[str, float]], nodes, channel: str) -> float:
    return math.fsum(field[v][channel] for v in nodes)


class EstimatorTests(unittest.TestCase):
    def test_entropy_and_miller_madow_match_hand_values(self) -> None:
        self.assertEqual(ob.entropy_bits([]), 0.0)
        self.assertAlmostEqual(ob.entropy_bits([1, 1, 1, 1]), 2.0, places=15)
        self.assertIsNone(ob.miller_madow_empowerment([]))
        self.assertIsNone(ob.miller_madow_conditional_entropy([]))
        # Two actions, each with its own deterministic outcome, 4 samples: H(Y) = 1, H(Y|A) = 0, bias = 1/(8 ln 2).
        pairs = [("a", "x"), ("a", "x"), ("b", "y"), ("b", "y")]
        self.assertAlmostEqual(ob.miller_madow_empowerment(pairs), 1.0 - 1.0 / (8 * math.log(2)), places=15)
        # One action: no control at all, whatever the outcomes.
        self.assertEqual(ob.miller_madow_empowerment([("a", str(i)) for i in range(50)]), 0.0)
        # One previous state, two equally likely next states, 4 samples: plug-in 1 bit, plus (K_xy - K_x)/(2 N ln 2).
        coin = [("s", "x"), ("s", "y"), ("s", "x"), ("s", "y")]
        self.assertAlmostEqual(ob.miller_madow_conditional_entropy(coin), 1.0 + 1.0 / (8 * math.log(2)), places=15)
        # Deterministic exogenous chain: H(next|prev) = 0 before and after the correction (K_xy = K_x).
        self.assertEqual(ob.miller_madow_conditional_entropy([("s0", "s1"), ("s1", "s2"), ("s2", "s0")] * 5), 0.0)

    def test_static_prior_is_half_log2_of_declared_actions(self) -> None:
        field = ObjectiveBroadcastField()
        for count, prior in ((1, 0.0), (4, 1.0), (16, 2.0), (1024, 5.0)):
            field.register_prior(f"o{count}", declared_action_count=count, kappa_ext=0, kappa_write=1)
            self.assertEqual(field.vector(f"o{count}")["empowerment"], prior)
        spec = Spec("browser", "browser", declared_action_count=64, kappa_ext=1, kappa_write=0)
        self.assertEqual(field.register_prior(spec), (3.0, 0.0, 1.0, 0.0, 0.0))
        for bad in ({"declared_action_count": 0, "kappa_ext": 0, "kappa_write": 0},
                    {"declared_action_count": 2, "kappa_ext": 2, "kappa_write": 0},
                    {"declared_action_count": 2, "kappa_ext": 0, "kappa_write": True},
                    {"declared_action_count": 2, "kappa_ext": 0, "kappa_write": 0, "unprocessed": -1.0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                field.register_prior("x", **bad)


class DiffusionTheoremTests(unittest.TestCase):
    """Tier-2: 50 random 12-node graphs x gamma in {0.25, 0.35, 0.50}."""

    GAMMAS = (0.25, 0.35, 0.50)

    def test_mass_conservation_contraction_and_three_step_accuracy(self) -> None:
        worst_field_error = 0.0
        for seed in range(50):
            rnd = random.Random(seed)
            topo = RandomTopology(12, rnd, isolated=seed % 3)
            field = seeded_field(rnd, topo)
            nodes = topo.nodes()
            masses = {c: math.fsum(field.vector(v)[c] for v in nodes) for c in CHANNELS}
            for gamma in self.GAMMAS:
                with self.subTest(seed=seed, gamma=gamma):
                    three = field.diffuse(topo, gamma=gamma, steps=3)
                    star = field.diffuse(topo, gamma=gamma, steps=400)  # gamma**400 is below double precision
                    # Fixed point of (I - gamma W~^T) S = (1 - gamma) M.
                    rows = topo.transition_matrix()
                    for c in CHANNELS:
                        for v in nodes:
                            pushed = math.fsum(rows[u].get(v, 0.0) * star[u][c] for u in nodes)
                            residual = star[v][c] - gamma * pushed - (1 - gamma) * field.vector(v)[c]
                            self.assertLess(abs(residual), 1e-12)
                        # Mass conservation at every step count.
                        self.assertLess(abs(total(three, nodes, c) - masses[c]), 1e-12)
                        self.assertLess(abs(total(star, nodes, c) - masses[c]), 1e-12)
                        # Proven bound for the cold start S0 = M: ||S_K - S*||_1 <= 2 gamma^(K+1) ||M||_1.
                        err = math.fsum(abs(three[v][c] - star[v][c]) for v in nodes)
                        self.assertLessEqual(err, 2 * gamma ** 4 * masses[c] + 1e-12)
                    if gamma == 0.35:
                        err = math.fsum(abs(three[v][c] - star[v][c]) for v in nodes for c in CHANNELS)
                        worst_field_error = max(worst_field_error, err / math.fsum(masses.values()))
        self.assertLess(worst_field_error, 0.01)  # the whole five-channel field, K = 3, gamma = 0.35

    def test_each_step_contracts_by_gamma(self) -> None:
        rnd = random.Random(11)
        topo = RandomTopology(12, rnd)
        field = seeded_field(rnd, topo)
        star = field.diffuse(topo, gamma=0.35, steps=400)
        errors = []
        for k in range(1, 7):
            s = field.diffuse(topo, gamma=0.35, steps=k)
            errors.append(math.fsum(abs(s[v][c] - star[v][c]) for v in topo.nodes() for c in CHANNELS))
        for before, after in itertools.pairwise(errors):
            self.assertLessEqual(after, 0.35 * before + 1e-12)

    def test_isolated_nodes_keep_their_mass_and_unknown_objects_join_as_isolated(self) -> None:
        field = ObjectiveBroadcastField()
        field.register_prior("lonely", declared_action_count=16, kappa_ext=1, kappa_write=1, unprocessed=2.0)
        field.register_prior("off_graph", declared_action_count=4, kappa_ext=0, kappa_write=0)
        topo = FixedTopology({"lonely": {"lonely": 1.0}, "a": {"lonely": 1.0}})
        out = field.diffuse(topo, gamma=0.35, steps=3)
        self.assertEqual(out["lonely"], field.vector("lonely"))
        self.assertEqual(out["off_graph"], field.vector("off_graph"))
        self.assertEqual(out["a"], dict.fromkeys(CHANNELS, 0.0))
        self.assertEqual(field.broadcast_of("lonely"), out["lonely"])
        self.assertEqual(field.broadcast_of("never_seen"), dict.fromkeys(CHANNELS, 0.0))

    def test_broadcast_spreads_along_edges_toward_neighbours(self) -> None:
        field = ObjectiveBroadcastField()
        field.register_prior("terminal", declared_action_count=256, kappa_ext=0, kappa_write=1)
        topo = FixedTopology({"terminal": {"script": 1.0}, "script": {"terminal": 0.5, "page": 0.5}, "page": {"page": 1.0}})
        out = field.diffuse(topo, gamma=0.35, steps=3)
        e = {v: out[v]["empowerment"] for v in ("terminal", "script", "page")}
        self.assertGreater(e["script"], 0.0)
        self.assertGreater(e["page"], 0.0)
        self.assertGreater(e["terminal"], e["script"])

    def test_bad_topology_and_parameters_are_rejected(self) -> None:
        field = ObjectiveBroadcastField()
        field.register_prior("a", declared_action_count=2, kappa_ext=0, kappa_write=0)
        good = FixedTopology({"a": {"b": 1.0}, "b": {"a": 1.0}})
        for kwargs in ({"gamma": 0.0}, {"gamma": 1.0}, {"gamma": -0.2}, {"steps": 0}, {"steps": 1.5}, {"steps": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                field.diffuse(good, **kwargs)
        for rows in ({"a": {"b": 0.6}, "b": {"a": 1.0}},          # row does not sum to 1
                     {"a": {"b": 1.5, "a": -0.5}, "b": {"a": 1.0}},  # negative weight
                     {"a": {"zzz": 1.0}, "b": {"a": 1.0}},           # unknown column
                     {"a": {"b": float("nan")}, "b": {"a": 1.0}}):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                field.diffuse(FixedTopology(rows, nodes=("a", "b")))
        with self.assertRaises(ValueError):
            field.diffuse(FixedTopology({"ghost": {"ghost": 1.0}}, nodes=("a",)))  # row for a non-node


def feed(field: ObjectiveBroadcastField, rnd: random.Random, obj_id: str, actions: int, outcome, *, exo=None,
         windows: int = 5, per_window: int = 2048) -> list[float]:
    """Run ``windows`` calibration windows of real interactions (and exogenous changes) into ``obj_id``."""
    history = [field.vector(obj_id)["empowerment"]]
    state = "s0"
    for _ in range(windows):
        for _ in range(per_window):
            a = rnd.randrange(actions)
            field.record_interaction(obj_id, f"a{a}", outcome(a))
        if exo is not None:
            for _ in range(per_window):
                nxt = exo(state)
                field.record_exogenous(obj_id, state, nxt)
                state = nxt
        field.update_calibration(obj_id)
        history.append(field.vector(obj_id)["empowerment"])
    return history


class ArchetypeAndCalibrationTests(unittest.TestCase):
    """Tier-2: five archetypes separate on objective quantities alone; new objects calibrate online."""

    def setUp(self) -> None:
        self.rnd = random.Random(7)
        self.field = ObjectiveBroadcastField()
        f, rnd = self.field, self.rnd
        f.register_prior(Spec("terminal", "terminal", 16, kappa_ext=0, kappa_write=1))
        f.register_prior(Spec("browser", "browser", 4, kappa_ext=1, kappa_write=0))
        f.register_prior(Spec("old_note", "file", 1, kappa_ext=0, kappa_write=0))
        f.register_prior(Spec("noise_box", "diy", 16, kappa_ext=1, kappa_write=0))
        self.histories = {
            # Deterministic and fully controllable: every action its own outcome.
            "terminal": feed(f, rnd, "terminal", 16, lambda a: f"y{a}"),
            # Controllable but partly stochastic, with live outside content arriving.
            "browser": feed(f, rnd, "browser", 4, lambda a: f"page{a}-{rnd.randrange(2)}",
                            exo=lambda s: f"page{rnd.randrange(32)}"),
            # A dead file: one action, one outcome, nothing ever arrives.
            "old_note": feed(f, rnd, "old_note", 1, lambda a: "same"),
            # Pure noise: outcomes ignore the action, and it churns by itself.
            "noise_box": feed(f, rnd, "noise_box", 16, lambda a: f"r{rnd.randrange(64)}",
                              exo=lambda s: f"r{rnd.randrange(64)}"),
        }

    def test_five_archetypes_separate_without_any_value_judgement(self) -> None:
        v = {k: self.field.vector(k) for k in self.histories}
        self.assertGreater(v["terminal"]["empowerment"], v["browser"]["empowerment"])
        self.assertGreater(v["browser"]["empowerment"], v["old_note"]["empowerment"])
        self.assertEqual(v["old_note"]["empowerment"], 0.0)
        self.assertLess(v["noise_box"]["empowerment"], 0.25)  # Miller-Madow sees through the noise
        # The noise box keeps its exogenous entropy: the world does not judge whether it is worth anything.
        self.assertGreater(v["noise_box"]["h_exo"], 4.0)
        self.assertGreater(v["browser"]["h_exo"], 4.0)
        self.assertEqual(v["terminal"]["h_exo"], 0.0)
        self.assertEqual(v["old_note"]["h_exo"], 0.0)
        self.assertEqual((v["terminal"]["kappa_ext"], v["terminal"]["kappa_write"]), (0.0, 1.0))
        self.assertEqual((v["browser"]["kappa_ext"], v["browser"]["kappa_write"]), (1.0, 0.0))
        # Without the Miller-Madow term the same noise box would look controllable.
        rnd = random.Random(3)
        noise = [(f"a{rnd.randrange(16)}", f"r{rnd.randrange(64)}") for _ in range(2048)]
        h = ob.entropy_bits
        from collections import Counter
        plug_in = h(Counter(y for _, y in noise).values()) - math.fsum(
            (sum(c.values()) / len(noise)) * h(c.values())
            for c in (Counter(y for a, y in noise if a == act) for act in sorted({a for a, _ in noise})))
        self.assertGreater(plug_in, 0.25)
        self.assertLess(ob.miller_madow_empowerment(noise), 0.25)

    def test_real_sixteen_state_tool_converges_above_3_8_bits(self) -> None:
        history = self.histories["terminal"]
        self.assertEqual(history[0], 2.0)
        self.assertGreater(history[-1], 3.8)
        self.assertEqual(history, sorted(history))  # monotone climb from the prior

    def test_hollow_sixteen_action_tool_collapses_below_0_05_within_five_windows(self) -> None:
        self.field.register_prior("hollow", declared_action_count=16, kappa_ext=0, kappa_write=0)
        history = feed(self.field, random.Random(5), "hollow", 16, lambda a: "constant")
        self.assertEqual(history[0], 2.0)
        self.assertLess(history[5], 0.05)
        self.assertEqual(history, sorted(history, reverse=True))

    def test_empty_window_leaves_estimates_alone(self) -> None:
        before = self.field.vector("terminal")
        self.field.update_calibration("terminal")
        self.assertEqual(self.field.vector("terminal"), before)


class SharedWorldOrthogonalityTests(unittest.TestCase):
    """Two agents sharing one world see the same field byte for byte; who acted never enters it."""

    @staticmethod
    def stream(actor_a: str, actor_b: str) -> list[Event]:
        rnd = random.Random(42)
        events = []
        for i in range(400):
            actor = actor_a if i % 2 else actor_b
            obj = ("terminal", "browser", "app")[i % 3]
            if i % 5 == 0:
                events.append(Event(source_id=obj, prev_state_key=f"s{i}", outcome_key=f"s{rnd.randrange(8)}"))
            else:
                events.append(Event(source_id=obj, actor_id=actor, action=f"a{rnd.randrange(6)}",
                                    outcome_key=f"y{rnd.randrange(12)}", unprocessed_delta=rnd.choice((0.0, 1.0, -1.0))))
        return events

    def build(self, actor_a: str, actor_b: str) -> ObjectiveBroadcastField:
        field = ObjectiveBroadcastField()
        for spec in (Spec("terminal", "terminal", 64, 0, 1), Spec("browser", "browser", 8, 1, 0), Spec("app", "app", 6, 1, 1)):
            field.register_prior(spec)
        for i, ev in enumerate(self.stream(actor_a, actor_b)):
            field.ingest_event(ev)
            if i % 100 == 99:
                for obj in field.object_ids():
                    field.update_calibration(obj)
        topo = FixedTopology({"terminal": {"browser": 0.5, "app": 0.5}, "browser": {"app": 1.0}, "app": {"terminal": 1.0}})
        field.diffuse(topo, gamma=0.35, steps=3)
        return field

    def test_snapshot_is_byte_identical_whoever_acted(self) -> None:
        first = self.build("alice", "bob")
        again = self.build("alice", "bob")
        swapped = self.build("bob", "alice")
        strangers = self.build("agent-with-a-very-different-personality", "x")
        self.assertEqual(first.snapshot_hash(), again.snapshot_hash())
        self.assertEqual(first.snapshot_hash(), swapped.snapshot_hash())
        self.assertEqual(first.snapshot_hash(), strangers.snapshot_hash())
        self.assertNotIn("alice", json.dumps(first.to_dict()))

    def test_the_field_api_takes_no_agent_input(self) -> None:
        import inspect
        for name in ("register_prior", "record_interaction", "record_exogenous", "set_unprocessed", "ingest_event",
                     "update_calibration", "diffuse", "broadcast_of", "vector", "snapshot_hash"):
            params = set(inspect.signature(getattr(ObjectiveBroadcastField, name)).parameters)
            self.assertFalse(params & {"agent", "agent_id", "actor_id", "preferences", "weights", "persona", "reward"},
                             name)


class EventAndPersistenceTests(unittest.TestCase):
    def test_ingest_event_routes_interactions_exogenous_changes_and_unprocessed(self) -> None:
        field = ObjectiveBroadcastField()
        self.assertFalse(field.ingest_event(Event(source_id="")))
        self.assertTrue(field.ingest_event(Event(source_id="app", actor_id="x", action="send", outcome_key="ok")))
        self.assertTrue(field.ingest_event(Event(source_id="app", prev_state_key="0", outcome_key="1")))
        self.assertTrue(field.ingest_event(Event(source_id="app", unprocessed_abs=3.0)))
        self.assertTrue(field.ingest_event(Event(source_id="app", unprocessed_delta=-5.0)))
        self.assertEqual(field.vector("app")["unprocessed"], 0.0)  # never below zero
        self.assertTrue(field.ingest_event(Event(source_id="app", unprocessed_delta=2.5)))
        self.assertEqual(field.vector("app")["unprocessed"], 2.5)
        self.assertFalse(field.ingest_event(Event(source_id="app", actor_id="x", action="look")))  # no outcome bucket
        dump = field.to_dict()["objects"]["app"]
        self.assertEqual((dump["window_actions"], dump["window_exo"]), ([["send", "ok"]], [["0", "1"]]))
        with self.assertRaises(ValueError):
            field.ingest_event(Event(source_id="app", unprocessed_abs=-1.0))

    def test_action_key_carries_the_choice_hidden_in_the_arguments(self) -> None:
        # One action name, sixteen addresses, each always giving its own page: the choice of address is
        # control. Counted under the action name alone it measures nothing.
        keyed, named = ObjectiveBroadcastField(), ObjectiveBroadcastField()
        for f in (keyed, named):
            f.register_prior("web", declared_action_count=6, kappa_ext=1, kappa_write=0)
        for rep in range(8):
            for i in range(16):
                data = {"action_key": f"open_url:https://site/{i}"}
                keyed.ingest_event(Event(source_id="web", action="self_browse", outcome_key=f"page:{i}",
                                         payload={"data": data}))
                named.ingest_event(Event(source_id="web", action="self_browse", outcome_key=f"page:{i}"))
        self.assertEqual(keyed.to_dict()["objects"]["web"]["window_actions"][0], ["open_url:https://site/0", "page:0"])
        for f in (keyed, named):
            f.update_calibration("web")
        # One window: 0.4 * prior (0.5 log2 6) + 0.6 * (4 bits - Miller-Madow 15*15 / (2*128 ln 2)) = 2.156.
        expected = 0.4 * 0.5 * math.log2(6) + 0.6 * (4.0 - 225 / (256 * math.log(2)))
        self.assertAlmostEqual(keyed.vector("web")["empowerment"], expected, places=9)
        self.assertLess(named.vector("web")["empowerment"], 0.6)  # the prior decaying toward MI = 0
        # A key never lifts an exogenous event onto the interaction track, and a non-string key is ignored.
        guard = ObjectiveBroadcastField()
        guard.ingest_event(Event(source_id="web", action="feed_push", outcome_key="p", prev_state_key="x",
                                 caused_by={"kind": "exogenous", "ref_id": "f"}, payload={"data": {"action_key": "k"}}))
        guard.ingest_event(Event(source_id="web", action="self_browse", outcome_key="p", payload={"data": {"action_key": 7}}))
        guard.ingest_event(Event(source_id="web", action="self_browse", outcome_key="p", payload={"data": "x"}))
        dump = guard.to_dict()["objects"]["web"]
        self.assertEqual(dump["window_exo"], [["x", "p"]])
        self.assertEqual(dump["window_actions"], [["self_browse", "p"], ["self_browse", "p"]])

    def test_exogenous_cause_never_counts_as_an_interaction(self) -> None:
        # wave2_contracts section 1.2: feed pushes and other arrivals carry caused_by.kind == "exogenous".
        # A producer that also fills `action` must not turn a push stream into empowerment.
        pushed, clean = ObjectiveBroadcastField(), ObjectiveBroadcastField()
        for f in (pushed, clean):
            f.register_prior("web", declared_action_count=4, kappa_ext=1, kappa_write=0)
        rnd = random.Random(3)
        for i in range(400):
            a, y = f"nav{i % 4}", f"p{rnd.randrange(64)}"
            cause = {"kind": "exogenous", "ref_id": "feed-1"}
            self.assertTrue(pushed.ingest_event(Event(source_id="web", action=a, prev_state_key="x", outcome_key=y,
                                                      caused_by=cause)))
            clean.ingest_event(Event(source_id="web", prev_state_key="x", outcome_key=y, caused_by=cause))
        for f in (pushed, clean):
            f.update_calibration("web")
        self.assertEqual(pushed.to_dict()["objects"]["web"]["window_actions"], [])
        self.assertEqual(pushed.vector("web"), clean.vector("web"))
        self.assertLess(pushed.vector("web")["empowerment"], 0.5 * math.log2(4) + 1e-12)  # only the prior decays
        self.assertGreater(pushed.vector("web")["h_exo"], 3.0)
        # Any other cause (an agent's own wake, an owner message) keeps the interaction track.
        acted = ObjectiveBroadcastField()
        acted.ingest_event(Event(source_id="web", action="nav0", outcome_key="p0", caused_by={"kind": "wake", "ref_id": "w1"}))
        acted.ingest_event(Event(source_id="web", action="nav1", outcome_key="p1", caused_by=None))
        self.assertEqual(acted.to_dict()["objects"]["web"]["window_actions"], [["nav0", "p0"], ["nav1", "p1"]])

    def test_observations_before_declaration_are_kept(self) -> None:
        field = ObjectiveBroadcastField()
        field.record_interaction("late", "a0", "y0")
        field.register_prior("late", declared_action_count=16, kappa_ext=0, kappa_write=1)
        self.assertEqual(field.vector("late")["empowerment"], 2.0)
        self.assertEqual(field.to_dict()["objects"]["late"]["window_actions"], [["a0", "y0"]])
        field.update_calibration("late")
        calibrated = field.vector("late")["empowerment"]
        field.register_prior("late", declared_action_count=32, kappa_ext=1, kappa_write=1)  # re-declaration
        self.assertEqual(field.vector("late")["empowerment"], calibrated)
        self.assertEqual(field.vector("late")["kappa_ext"], 1.0)

    def test_save_and_load_restore_the_exact_state(self) -> None:
        field = SharedWorldOrthogonalityTests().build("alice", "bob")
        field.record_interaction("terminal", "pending", "window")  # an open window survives too
        with tempfile.TemporaryDirectory() as tmp:
            path = field.save(Path(tmp) / "world" / "objective_broadcast.json")
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["objective_broadcast.json"])
            back = ObjectiveBroadcastField.load(path)
            self.assertEqual(back.snapshot_hash(), field.snapshot_hash())
            self.assertEqual(back.broadcast_of("app"), field.broadcast_of("app"))
            self.assertEqual(path.read_bytes(), ob._canonical(field.to_dict()))
            raw = json.loads(path.read_text(encoding="utf-8"))
            for broken in ({**raw, "schema": "other"}, {**raw, "field": {"app": [1.0]}},
                           {**raw, "objects": {"x": {**raw["objects"]["app"], "kappa_ext": 3}}}):
                with self.subTest(broken=list(broken)), self.assertRaises(ValueError):
                    ObjectiveBroadcastField.from_dict(broken)


if __name__ == "__main__":
    unittest.main()
