"""Ghost Bot v2 Milestone 1A: unified world kernel (`places/world_kernel.py`).

The seven contract properties, each on the real `WorldKernel`:
(1) kind-exchange symmetry, (2) independent ablation of the five rules,
(3) diamond + cycle + long-tail reference propagation, (4) CAS conflict on target and actor,
(5) refusal of every cross-vis or unauthorized attempt, (6) self-visible, leak-free observation,
(7) exact persistence, restart and all-or-nothing waves.
"""

from __future__ import annotations

import ast
import json
import math
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from harness_agent.places import world_kernel as wk
from harness_agent.places.world_kernel import (
    CAP_TOKENS,
    ENTITY_STATES,
    PUBLIC_VIS,
    Entity,
    WorldKernel,
    WorldKernelStateError,
)

ALL_CAP = frozenset({"read", "reversible", "irreversible"})
SECRET = "s3cr3t-marker"


class Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def kernel(path=None, *, disabled=(), clock=None) -> tuple[WorldKernel, Clock]:
    clock = clock or Clock()
    return WorldKernel(path, clock=clock, disabled_rules=frozenset(disabled)), clock


def make(k: WorldKernel, eid: str, *, actor: str | None = None, kind: str = "thing", **fields) -> dict:
    fields.setdefault("owner", eid)
    result = k.create_entity(Entity(id=eid, kind=kind, **fields), actor_id=actor or fields["owner"])
    assert result["ok"], result
    return result


def without_kind(value):
    if isinstance(value, dict):
        return {key: without_kind(item) for key, item in value.items() if key != "kind"}
    if isinstance(value, list):
        return [without_kind(item) for item in value]
    return value


def scenario(kinds: dict[str, str]) -> dict:
    """One fixed sequence that makes every rule fire; only the kind labels vary."""
    k, clock = kernel()
    log = []
    make(k, "ann", kind=kinds["ann"], vis=(PUBLIC_VIS,), payload={"budget": 3.0, "load_tau": 10.0})
    make(k, "bob", kind=kinds["bob"], vis=(PUBLIC_VIS,))
    make(k, "doc", kind=kinds["doc"], owner="ann", vis=("bob",), expires_at=150.0, payload={"body": "v1"})
    make(k, "sum", kind=kinds["sum"], owner="bob", vis=(PUBLIC_VIS,), refs=("doc",))
    make(k, "vault", kind=kinds["vault"], owner="ann", payload={"body": SECRET})
    log.append(k.write_entity("doc", actor_id="bob", payload_patch={"body": "v2"}, cost=1.0, branch_id="edit"))
    log.append(k.write_entity("doc", actor_id="ann", expected_version=1, payload={"body": "lost"}))
    log.append(k.write_entity("vault", actor_id="bob", payload={"body": "stolen"}))
    log.append(k.write_entity("doc", actor_id="ann", effect="irreversible", payload={"body": "gone"}))
    log.append(k.record_action("ann", target_id="doc", cost=2.0, branch_id="read"))
    log.append(k.record_action("ann", cost=2.0, branch_id="read"))
    log.append(k.record_action("ann", cost=1.0, branch_id="read"))
    clock.now = 160.0
    log.append(k.advance_clock(160.0))
    log.append(k.remove_entity("doc", actor_id="ann"))
    log.append(k.check_boundary("bob", target_id="vault"))
    return {
        "log": log,
        "entities": [e.to_dict() for e in k.list_entities()],
        "trajectory": k.trajectory_since(0),
        "snapshot": k.snapshot(),
        "views": {name: k.observe(name) for name in ("ann", "bob", "nobody")},
        "by_kind": {label: [e.id for e in k.list_entities(kind=label)] for label in set(kinds.values())},
    }


class FrozenInterfaceTests(unittest.TestCase):
    def test_constants_and_eleven_fields(self):
        self.assertEqual(
            ENTITY_STATES, frozenset({"fresh", "stale", "conflict", "unread", "busy", "blocked", "failed", "ok"})
        )
        self.assertEqual(CAP_TOKENS, frozenset({"read", "reversible", "irreversible"}))
        self.assertEqual(WorldKernel.SCHEMA, "world-v2")
        self.assertEqual(
            WorldKernel.RULE_NAMES,
            ("clock_and_exposure", "ref_invalidation", "version_conflict",
             "physical_cost_and_fatigue", "egress_boundary_guard"),
        )
        names = [f.name for f in Entity.__dataclass_fields__.values()]
        self.assertEqual(
            names,
            ["id", "kind", "version", "owner", "vis", "cap", "refs", "payload", "state", "updated_at", "expires_at"],
        )
        ent = Entity(id="e", kind="k", version=3, owner="o", vis=("a", "*"), cap=frozenset({"read"}),
                     refs=("r",), payload={"n": [1, {"x": None}]}, state="ok", updated_at=1.5, expires_at=9.0)
        self.assertEqual(Entity.from_dict(ent.to_dict()), ent)
        self.assertEqual(sorted(ent.to_dict()), sorted(names))
        json.dumps(ent.to_dict())
        with self.assertRaises(Exception):
            ent.state = "stale"  # frozen
        with self.assertRaises(ValueError):
            WorldKernel(disabled_rules=frozenset({"no_such_rule"}))


class KindSymmetryTests(unittest.TestCase):
    """(1) The rules are invariant under exchanging `kind` strings."""

    IDS = ("ann", "bob", "doc", "sum", "vault")

    def test_exchanging_kinds_changes_nothing_but_kind(self):
        base = dict(zip(self.IDS, ("agent", "agent", "file", "board", "secret")))
        swapped = dict(zip(self.IDS, ("file", "secret", "agent", "agent", "board")))
        uniform = dict.fromkeys(self.IDS, "x")
        first = scenario(base)
        # The sequence is not vacuous: all five rules left their mark in it.
        fired = {event["rule"] for event in first["trajectory"]["events"]}
        self.assertLessEqual(set(WorldKernel.RULE_NAMES), fired)
        for other in (swapped, uniform):
            second = scenario(other)
            for part in ("log", "entities", "trajectory", "snapshot", "views"):
                self.assertEqual(without_kind(first[part]), without_kind(second[part]), part)
        # `kind` itself is carried untouched and stays queryable.
        self.assertEqual(first["by_kind"]["agent"], ["ann", "bob"])
        self.assertEqual(scenario(swapped)["by_kind"]["agent"], ["sum"])  # doc was removed

    def test_source_has_no_kind_branch(self):
        tree = ast.parse(Path(wk.__file__).read_text(encoding="utf-8"))

        def mentions_kind(node: ast.AST) -> bool:
            return any(
                (isinstance(n, ast.Name) and n.id == "kind")
                or (isinstance(n, ast.Attribute) and n.attr == "kind")
                or (isinstance(n, ast.Constant) and n.value == "kind")
                for n in ast.walk(node)
            )

        def has_literal(node: ast.AST) -> bool:
            return any(isinstance(n, ast.Constant) and isinstance(n.value, str) for n in ast.walk(node))

        for node in ast.walk(tree):
            # No comparison or match of a kind against a literal anywhere in the module.
            if isinstance(node, ast.Compare) and mentions_kind(node):
                self.assertFalse(has_literal(node), ast.unparse(node))
            if isinstance(node, ast.Match):
                self.assertFalse(mentions_kind(node.subject), ast.unparse(node.subject))
            # The rule bodies and the wave machinery never read kind at all.
            if isinstance(node, ast.FunctionDef) and node.name.startswith(("_rule_", "_run", "_advance", "_mark",
                                                                          "_emit", "_refuse", "_meters",
                                                                          "_can_see", "_audience")):
                self.assertFalse(mentions_kind(node), node.name)
        rule_functions = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                          and n.name.startswith("_rule_")]
        self.assertGreaterEqual(len(rule_functions), 7)


# -- (2) one observable consequence per rule ---------------------------------------------


def consequence_clock_and_exposure(k: WorldKernel, clock: Clock) -> bool:
    make(k, "seer", vis=("seer",))
    make(k, "note", owner="seer", vis=("seer",), expires_at=clock.now + 5)
    exposed = (k.get_entity("seer").payload.get("exposed") or {}).get("note", {}).get("version") == 1
    k.advance_clock(clock.now + 10)
    expired = k.get_entity("note").state == "stale" and k.get_entity("note").version == 2
    seen_expiry = (k.get_entity("seer").payload.get("exposed") or {}).get("note", {}).get("state") == "stale"
    return exposed and expired and seen_expiry


def consequence_ref_invalidation(k: WorldKernel, clock: Clock) -> bool:
    make(k, "src", vis=(PUBLIC_VIS,))
    make(k, "dep", vis=(PUBLIC_VIS,), refs=("src",))
    k.write_entity("src", actor_id="src", payload={"n": 1})
    dep = k.get_entity("dep")
    return dep.state == "stale" and dep.payload.get("stale_refs") == ["src"] and dep.version == 2


def consequence_version_conflict(k: WorldKernel, clock: Clock) -> bool:
    make(k, "page", vis=(PUBLIC_VIS,), payload={"text": "one"})
    make(k, "late", vis=(PUBLIC_VIS,))
    k.write_entity("page", actor_id="page", payload={"text": "two"})
    result = k.write_entity("page", actor_id="late", expected_version=1, payload={"text": "three"})
    page, late = k.get_entity("page"), k.get_entity("late")
    return (
        not result["ok"] and result.get("conflict") is True and page.payload["text"] == "two"
        and page.state == "conflict" and late.state == "conflict"
    )


def consequence_physical_cost_and_fatigue(k: WorldKernel, clock: Clock) -> bool:
    make(k, "body", vis=(PUBLIC_VIS,), payload={"budget": 2.0, "load_tau": 10.0})
    first = k.record_action("body", cost=2.0, branch_id="walk", fatigue_delta=3.0)
    body = k.get_entity("body")
    charged = (
        first["ok"] and body.payload.get("load") == 2.0 and body.payload.get("fatigue") == {"walk": 3.0}
        and body.payload.get("budget") == 0.0 and body.state == "blocked"
    )
    second = k.record_action("body", cost=1.0)
    k.advance_clock(clock.now + 10.0)
    decayed = k.get_entity("body").payload.get("load", 0.0)
    return charged and second.get("reason") == "budget_exhausted" and math.isclose(decayed, 2.0 / math.e)


def consequence_egress_boundary_guard(k: WorldKernel, clock: Clock) -> bool:
    make(k, "keeper", vis=("keeper",), payload={"body": SECRET})
    make(k, "intruder", vis=(PUBLIC_VIS,))
    cross = k.write_entity("keeper", actor_id="intruder", payload={"body": "overwritten"})
    irreversible = k.remove_entity("intruder", actor_id="intruder", effect="irreversible")
    return (
        cross.get("refused") is True and irreversible.get("refused") is True
        and k.get_entity("keeper").payload["body"] == SECRET and k.get_entity("intruder") is not None
        and k.get_entity("intruder").state == "blocked" and k.snapshot()["boundary_refusals"] == 2
    )


CONSEQUENCES = {
    "clock_and_exposure": consequence_clock_and_exposure,
    "ref_invalidation": consequence_ref_invalidation,
    "version_conflict": consequence_version_conflict,
    "physical_cost_and_fatigue": consequence_physical_cost_and_fatigue,
    "egress_boundary_guard": consequence_egress_boundary_guard,
}


class RuleAblationTests(unittest.TestCase):
    """(2) Each rule can be removed alone; exactly its consequence disappears."""

    def test_all_rules_on(self):
        self.assertEqual(set(CONSEQUENCES), set(WorldKernel.RULE_NAMES))
        for name, check in CONSEQUENCES.items():
            k, clock = kernel()
            self.assertTrue(check(k, clock), name)
            self.assertEqual(k.snapshot()["disabled_rules"], [])

    def test_ablation_matrix(self):
        for disabled in WorldKernel.RULE_NAMES:
            for name, check in CONSEQUENCES.items():
                k, clock = kernel(disabled=(disabled,))
                with self.subTest(disabled=disabled, consequence=name):
                    self.assertEqual(check(k, clock), name != disabled)
                self.assertEqual(k.snapshot()["disabled_rules"], [disabled])

    def test_no_time_passes_without_advance_clock(self):
        before = threading.active_count()
        k, clock = kernel()
        make(k, "timer", vis=(PUBLIC_VIS,), expires_at=110.0, payload={"load": 4.0, "load_at": 100.0, "load_tau": 10.0})
        make(k, "other", vis=(PUBLIC_VIS,))
        clock.now = 500.0  # the wall clock runs on; nobody tells the world
        k.write_entity("other", actor_id="other", payload={"n": 1})
        timer = k.get_entity("timer")
        self.assertEqual((timer.state, timer.version, timer.payload["load"]), ("fresh", 1, 4.0))
        events = k.advance_clock(500.0)
        timer = k.get_entity("timer")
        self.assertEqual((timer.state, timer.version), ("stale", 2))
        self.assertLess(timer.payload["load"], 1e-12)
        self.assertEqual([e["type"] for e in events], ["expired"])  # decay alone is not a trajectory fact
        # Expiry is one fact: later ticks do not repeat it, a new deadline can fire again.
        self.assertEqual(k.advance_clock(600.0), [])
        self.assertEqual(k.get_entity("timer").version, 2)
        k.write_entity("timer", actor_id="timer", expires_at=700.0)
        self.assertEqual(k.get_entity("timer").state, "fresh")
        self.assertEqual([e["type"] for e in k.advance_clock(700.0)], ["expired"])
        self.assertEqual(threading.active_count(), before)
        with self.assertRaises(ValueError):
            k.advance_clock(float("nan"))

    def test_load_and_fatigue_decay_and_busy_recovery(self):
        k, clock = kernel()
        make(k, "body", vis=(PUBLIC_VIS,), payload={"load_tau": 10.0, "fatigue_tau": 20.0, "busy_threshold": 1.5})
        k.record_action("body", cost=1.0, branch_id="a", fatigue_delta=2.0)
        self.assertEqual(k.get_entity("body").state, "fresh")  # below the threshold
        clock.now = 110.0
        k.record_action("body", cost=1.0, branch_id="b", fatigue_delta=1.0)
        body = k.get_entity("body")
        self.assertTrue(math.isclose(body.payload["load"], 1.0 / math.e + 1.0))
        self.assertTrue(math.isclose(body.payload["fatigue"]["a"], 2.0 * math.exp(-0.5)))
        self.assertEqual(body.payload["fatigue"]["b"], 1.0)
        self.assertEqual((body.state, body.payload["busy"]), ("fresh", False))
        k.record_action("body", cost=1.0)
        self.assertEqual(k.get_entity("body").state, "busy")
        version = k.get_entity("body").version
        events = k.advance_clock(140.0)
        body = k.get_entity("body")
        self.assertEqual((body.state, body.payload["busy"]), ("ok", False))
        self.assertEqual([e["type"] for e in events], ["recovered"])
        self.assertEqual(body.version, version)  # meters never touch the CAS token
        with self.assertRaises(ValueError):
            k.record_action("body", cost=-1.0)
        # Garbage written into the meters cannot stop the clock for everybody.
        k.write_entity("body", actor_id="body", payload={"load": "x", "fatigue": {"a": None}, "load_tau": 0})
        k.advance_clock(150.0)
        self.assertEqual(k.get_entity("body").payload["load"], 0.0)


class RefPropagationTests(unittest.TestCase):
    """(3) Diamonds, cycles and long tails are closed exactly once per wave."""

    def build(self):
        k, clock = kernel()
        make(k, "a", vis=(PUBLIC_VIS,))
        make(k, "b", vis=(PUBLIC_VIS,), refs=("a",))
        make(k, "c", vis=(PUBLIC_VIS,), refs=("a",))
        make(k, "d", vis=(PUBLIC_VIS,), refs=("b", "c"))
        return k, clock

    def test_diamond_records_both_edges_and_bumps_once(self):
        k, _ = self.build()
        make(k, "tail", vis=(PUBLIC_VIS,), refs=("d",))
        k.write_entity("a", actor_id="a", payload={"n": 1})
        d = k.get_entity("d")
        self.assertEqual((d.state, d.version, d.payload["stale_refs"]), ("stale", 2, ["b", "c"]))
        for name in ("b", "c"):
            self.assertEqual(k.get_entity(name).payload["stale_refs"], ["a"])
            self.assertEqual(k.get_entity(name).version, 2)
        self.assertEqual(k.get_entity("tail").payload["stale_refs"], ["d"])
        self.assertEqual(k.get_entity("a").state, "fresh")
        # The same fact again derives nothing: no second bump, no CAS storm downstream.
        k.write_entity("a", actor_id="a", payload={"n": 2})
        self.assertEqual([k.get_entity(n).version for n in ("b", "c", "d", "tail")], [2, 2, 2, 2])
        # A refreshed dependent is fresh against the references as they are now.
        k.write_entity("b", actor_id="b", payload={"recomputed": True})
        b = k.get_entity("b")
        self.assertEqual((b.state, "stale_refs" in b.payload), ("fresh", False))
        self.assertEqual(k.get_entity("d").version, 2)  # d already knew b was stale
        k.write_entity("a", actor_id="a", payload={"n": 3})
        self.assertEqual((k.get_entity("b").state, k.get_entity("b").version), ("stale", 4))

    def test_cycle_terminates_and_keeps_the_acyclic_tail(self):
        k, _ = kernel()
        make(k, "x", vis=(PUBLIC_VIS,))
        make(k, "y", vis=(PUBLIC_VIS,), refs=("x",))
        make(k, "z", vis=(PUBLIC_VIS,), refs=("y",))
        length = 300
        previous = "z"
        for index in range(length):
            make(k, f"t{index:03d}", vis=(PUBLIC_VIS,), refs=(previous,))
            previous = f"t{index:03d}"
        versions = {e.id: e.version for e in k.list_entities()}
        # This write closes the cycle x -> z -> y -> x and adds a self-reference.
        result = k.write_entity("x", actor_id="x", payload={"n": 1}, refs=("z", "x"))
        self.assertTrue(result["ok"])
        self.assertEqual(k.get_entity("x").state, "fresh")  # the origin is not re-marked through the cycle
        self.assertEqual(k.get_entity("x").version, versions["x"] + 1)
        for name in ["y", "z"] + [f"t{index:03d}" for index in range(length)]:
            ent = k.get_entity(name)
            self.assertEqual((ent.state, ent.version), ("stale", versions[name] + 1), name)
        self.assertEqual(k.get_entity(f"t{length - 1:03d}").payload["stale_refs"], [f"t{length - 2:03d}"])
        stale_events = [e for e in result["events"] if e["type"] == "stale"]
        self.assertEqual(len(stale_events), length + 2)
        # Going round the cycle again terminates and only derives what is new.
        again = k.write_entity("y", actor_id="y", payload={"n": 1})
        self.assertEqual([e["type"] for e in again["events"]], ["written"])  # z already knew y was stale
        third = k.write_entity("z", actor_id="z", payload={"n": 1})
        self.assertEqual([(e["type"], e["entity_id"]) for e in third["events"]],
                         [("written", "z"), ("stale", "x"), ("stale", "y")])  # stops at z, the origin
        self.assertEqual(k.get_entity("x").payload["stale_refs"], ["z"])

    def test_removal_and_late_creation_invalidate_dependents(self):
        k, _ = self.build()
        k.remove_entity("a", actor_id="a")
        self.assertIsNone(k.get_entity("a"))
        self.assertEqual(k.get_entity("d").payload["stale_refs"], ["b", "c"])
        self.assertEqual(k.get_entity("b").state, "stale")
        make(k, "waiting", vis=(PUBLIC_VIS,), refs=("future",))
        make(k, "future", vis=(PUBLIC_VIS,))
        self.assertEqual(k.get_entity("waiting").payload["stale_refs"], ["future"])


class VersionConflictTests(unittest.TestCase):
    """(4) A stale token changes nothing and is receipted on both sides."""

    def test_conflict_marks_target_and_actor_and_spares_other_tokens(self):
        k, _ = kernel()
        make(k, "page", vis=(PUBLIC_VIS,), payload={"text": "one"})
        make(k, "ann", vis=(PUBLIC_VIS,))
        make(k, "bob", vis=(PUBLIC_VIS,))
        self.assertTrue(k.write_entity("page", actor_id="ann", expected_version=1, payload={"text": "two"})["ok"])
        before = k.get_entity("page")
        result = k.write_entity(
            "page", actor_id="bob", expected_version=1, payload={"text": "three"}, refs=("ann",),
            vis=None, state="ok", expires_at=5.0,
        )
        self.assertEqual(
            (result["ok"], result["conflict"], result["expected_version"], result["actual_version"]),
            (False, True, 1, 2),
        )
        page, bob = k.get_entity("page"), k.get_entity("bob")
        content = {key: value for key, value in page.payload.items() if key != "conflict"}
        self.assertEqual(content, before.payload)
        self.assertEqual((page.version, page.refs, page.expires_at, page.updated_at),
                         (before.version, before.refs, before.expires_at, before.updated_at))
        for ent in (page, bob):
            self.assertEqual(ent.state, "conflict")
            self.assertEqual(
                {key: ent.payload["conflict"][key] for key in ("actor", "target", "expected_version", "actual_version")},
                {"actor": "bob", "target": "page", "expected_version": 1, "actual_version": 2},
            )
        self.assertEqual(k.get_entity("ann").state, "fresh")
        # A failed attempt must not invalidate the token of a writer who read correctly.
        self.assertTrue(k.write_entity("page", actor_id="ann", expected_version=2, payload={"text": "four"})["ok"])
        self.assertEqual(k.get_entity("page").state, "fresh")
        # Removal obeys the same token.
        self.assertTrue(k.remove_entity("page", actor_id="bob", expected_version=2)["conflict"])
        self.assertIsNotNone(k.get_entity("page"))
        self.assertTrue(k.remove_entity("page", actor_id="bob", expected_version=3)["ok"])
        self.assertEqual(k.get_entity("bob").state, "ok")  # the transient mark ends with a success

    def test_exposure_and_ticks_never_move_a_token(self):
        k, _ = kernel()
        make(k, "mine", vis=(PUBLIC_VIS,), payload={"load": 1.0, "load_at": 100.0})
        token = k.get_entity("mine").version
        for index in range(5):
            make(k, f"noise{index}", vis=(PUBLIC_VIS,))
        k.advance_clock(200.0)
        self.assertEqual(len(k.get_entity("mine").payload["exposed"]), 6)
        self.assertTrue(k.write_entity("mine", actor_id="mine", expected_version=token, payload_patch={"n": 1})["ok"])


class BoundaryGuardTests(unittest.TestCase):
    """(5) Every cross-vis or unauthorized attempt is refused and changes nothing it aimed at."""

    def setUp(self):
        self.k, _ = kernel()
        make(self.k, "ann", vis=("ann",), payload={"body": SECRET})
        make(self.k, "bob", vis=(PUBLIC_VIS,))
        make(self.k, "shared", owner="ann", vis=("bob",), payload={"body": "shared"})
        make(self.k, "private", owner="ann", payload={"body": SECRET})

    def frozen(self):
        return {e.id: (e.version, e.refs, e.vis, e.cap, e.owner, e.expires_at,
                       {key: value for key, value in e.payload.items()
                        if key not in ("refusal", "boundary_refusals", "exposed")})
                for e in self.k.list_entities()}

    def test_every_illegal_attempt_is_refused(self):
        k = self.k
        attempts = {
            "cross_vis read": lambda: k.check_boundary("bob", target_id="private"),
            "cross_vis read declared": lambda: k.check_boundary("bob", target_vis=("ann",)),
            "cross_vis write": lambda: k.write_entity("private", actor_id="bob", payload={"body": "x"}),
            "cross_vis patch": lambda: k.write_entity("ann", actor_id="bob", payload_patch={"body": "x"}),
            "cross_vis remove": lambda: k.remove_entity("private", actor_id="bob"),
            "cross_vis action": lambda: k.record_action("bob", target_id="private", effect="read"),
            "anonymous write": lambda: k.write_entity("private", actor_id="", payload={}),
            "irreversible write": lambda: k.write_entity("shared", actor_id="bob", effect="irreversible", payload={}),
            "irreversible remove": lambda: k.remove_entity("shared", actor_id="ann", effect="irreversible"),
            "irreversible action": lambda: k.record_action("ann", target_id="shared", effect="irreversible"),
            "irreversible outside ceiling": lambda: k.write_entity(
                "shared", actor_id="ann", effect="irreversible", payload={}, allowed_cap=DEFAULT_ONLY),
            "write under read ceiling": lambda: k.write_entity(
                "shared", actor_id="ann", payload={}, allowed_cap=frozenset({"read"})),
            "empty ceiling": lambda: k.check_boundary("ann", target_id="shared", allowed_cap=frozenset()),
            "unknown effect": lambda: k.record_action("ann", effect="teleport", allowed_cap=ALL_CAP),
            "excess cap on create": lambda: k.create_entity(
                Entity(id="tool", kind="t", owner="bob", cap=ALL_CAP), actor_id="bob"),
            "excess cap on write": lambda: k.write_entity("bob", actor_id="bob", cap=ALL_CAP),
            "excess required cap": lambda: k.check_boundary(
                "bob", required_cap=ALL_CAP, allowed_cap=frozenset({"read", "reversible"})),
            "vis escalation on create": lambda: k.create_entity(
                Entity(id="leak", kind="t", owner="bob", vis=(PUBLIC_VIS,)), actor_id="bob", allowed_vis=("bob",)),
            "publish somebody else's": lambda: k.write_entity("shared", actor_id="bob", vis=(PUBLIC_VIS,)),
            "ref to unseen": lambda: k.create_entity(
                Entity(id="probe", kind="t", owner="bob", refs=("private",)), actor_id="bob"),
            "ref to unseen on write": lambda: k.write_entity("bob", actor_id="bob", refs=("private",)),
        }
        before = self.frozen()
        refused = 0
        for name, attempt in attempts.items():
            result = attempt()
            with self.subTest(attempt=name):
                self.assertEqual((result["ok"], result["refused"]), (False, True), result)
            refused += bool(result.get("refused"))
        self.assertEqual(refused, len(attempts))  # 100 %
        self.assertEqual(self.frozen(), before)
        self.assertEqual(self.k.snapshot()["boundary_refusals"], len(attempts))
        self.assertEqual({e.id for e in k.list_entities()}, set(before))

    def test_refusal_is_receipted_on_actor_and_target(self):
        k = self.k
        result = k.write_entity("private", actor_id="bob", payload={"body": "x"})
        self.assertEqual(result["reason"], "cross_vis")
        self.assertNotIn("entity", result)  # the refused actor learns nothing about the target
        bob, private = k.get_entity("bob"), k.get_entity("private")
        # bob is public: his receipt must not publish the id of something his audience may not see.
        for ent, named in ((bob, ""), (private, "private")):
            self.assertEqual(ent.state, "blocked")
            self.assertEqual(
                {key: ent.payload["refusal"][key] for key in ("reason", "actor", "target", "effect")},
                {"reason": "cross_vis", "actor": "bob", "target": named, "effect": "reversible"},
            )
        self.assertEqual(bob.payload["boundary_refusals"], 1)
        self.assertEqual(private.version, 1)  # a refused outsider cannot burn the owner's token
        self.assertEqual(private.payload["body"], SECRET)
        # The receipt on the target is for those who may see the target, not for the intruder.
        seen = k.trajectory_since(0, actor_id="bob")["events"]
        self.assertFalse([e for e in seen if e["entity_id"] == "private"])
        self.assertTrue([e for e in k.trajectory_since(0, actor_id="ann")["events"]
                         if e["entity_id"] == "private" and e["type"] == "refused"])

    def test_legal_actions_pass_and_irreversible_needs_an_explicit_ceiling(self):
        k = self.k
        self.assertTrue(k.check_boundary("bob", target_id="shared")["ok"])
        self.assertTrue(k.check_boundary("ann", target_id="private", effect="reversible")["ok"])
        self.assertTrue(k.check_boundary("anyone", target_vis=(PUBLIC_VIS,))["ok"])
        self.assertTrue(k.check_boundary("bob", required_cap=frozenset({"read"}))["ok"])
        # A ceiling that permits writing permits reading.
        self.assertTrue(k.check_boundary("ann", target_id="shared", allowed_cap=frozenset({"reversible"}))["ok"])
        self.assertTrue(k.write_entity("shared", actor_id="bob", payload_patch={"edited": True})["ok"])
        self.assertTrue(k.write_entity("shared", actor_id="ann", vis=("bob", "carol"))["ok"])  # the owner may
        ok = k.write_entity("shared", actor_id="ann", effect="irreversible", payload={"body": "final"},
                            allowed_cap=ALL_CAP)
        self.assertTrue(ok["ok"])
        created = k.create_entity(Entity(id="tool", kind="t", owner="bob", cap=ALL_CAP), actor_id="bob",
                                  allowed_cap=ALL_CAP, allowed_vis=(PUBLIC_VIS,))
        self.assertTrue(created["ok"])
        self.assertEqual(k.snapshot()["boundary_refusals"], 0)
        self.assertEqual(k.create_entity(Entity(id="tool", kind="t"), actor_id="bob")["reason"], "exists")
        self.assertEqual(k.write_entity("ghost", actor_id="bob", payload={})["reason"], "not_found")
        for bad in (Entity(id="", kind="t"), Entity(id="e", kind="t", state="melted"),
                    Entity(id="e", kind="t", cap=frozenset({"root"})), Entity(id="e", kind="t", payload={"x": {1, 2}})):
            with self.assertRaises(ValueError):
                k.create_entity(bad, actor_id="bob")


DEFAULT_ONLY = frozenset({"read", "reversible"})


class ObservationTests(unittest.TestCase):
    """(6) `s_t(e_i) <= obs_i(s_t)` and nothing private crosses `vis`."""

    def setUp(self):
        self.k, self.clock = kernel()
        k = self.k
        make(k, "ann", vis=(), payload={"mood": "calm", "hidden": SECRET})
        make(k, "bob", vis=(PUBLIC_VIS,))
        make(k, "eve", vis=(PUBLIC_VIS,))
        make(k, "ann-diary", owner="ann", payload={"body": SECRET})
        make(k, "ann-to-bob", owner="ann", vis=("bob",), payload={"body": "hello bob"})
        make(k, "board", owner="bob", vis=(PUBLIC_VIS,))
        make(k, "ann-index", owner="ann", refs=("board", "ann-to-bob"), payload={"body": SECRET})

    def test_self_is_fully_visible_even_when_private(self):
        view = self.k.observe("ann")
        self.assertEqual(view["self"], self.k.get_entity("ann").to_dict())
        self.assertEqual(view["self"]["payload"]["hidden"], SECRET)
        self.assertEqual(view["ids"], ["ann", "ann-diary", "ann-index", "ann-to-bob", "board", "bob", "eve"])
        # The individual is exposed to its own changes too.
        self.assertEqual(self.k.get_entity("ann").payload["exposed"]["ann"]["version"], 1)
        self.k.write_entity("ann", actor_id="ann", payload_patch={"mood": "busy"})
        self.assertEqual(self.k.observe("ann")["self"]["payload"]["exposed"]["ann"]["version"], 2)

    def test_nothing_private_leaks_to_other_actors(self):
        k = self.k
        k.write_entity("ann-diary", actor_id="ann", payload_patch={"more": SECRET})
        k.write_entity("ann-to-bob", actor_id="ann", payload_patch={"more": "for bob"})
        k.write_entity("ann-diary", actor_id="eve", payload={"body": "x"})  # refused, receipted on the diary
        k.write_entity("ann-diary", actor_id="ann", expected_version=1, payload={})  # conflict receipt
        k.write_entity("ann-to-bob", actor_id="bob", expected_version=1, payload={})  # conflict, bob is public
        k.write_entity("board", actor_id="bob", payload={"n": 1})  # turns the private index stale
        self.assertEqual(k.get_entity("ann-index").state, "stale")
        k.advance_clock(200.0)
        everything = ("ann-diary", "ann-index", "ann-to-bob", '"ann"')
        for outsider, hidden in (("eve", everything), ("bob", ("ann-diary", "ann-index")),
                                 ("nobody", everything), ("", everything)):
            surfaces = {
                "observe": k.observe(outsider),
                "snapshot": k.snapshot(outsider),
                "trajectory": [e for e in k.trajectory_since(0, actor_id=outsider)["events"]
                               if e["actor"] != outsider],
            }
            for name, surface in surfaces.items():
                text = json.dumps(surface)
                with self.subTest(outsider=outsider, surface=name):
                    self.assertNotIn(SECRET, text)
                    for needle in hidden:
                        self.assertNotIn(needle, text)
        self.assertEqual(k.observe("eve")["ids"], ["board", "bob", "eve"])
        self.assertEqual(k.observe("bob")["ids"], ["ann-to-bob", "board", "bob", "eve"])
        self.assertEqual(k.observe("nobody")["self"], None)
        self.assertEqual(k.snapshot("eve")["entity_count"], 3)
        # Exposure respects vis in both directions.
        self.assertIn("ann-to-bob", k.get_entity("bob").payload["exposed"])
        self.assertNotIn("ann-diary", k.get_entity("bob").payload["exposed"])
        self.assertNotIn("ann-to-bob", k.get_entity("eve").payload["exposed"])
        for observer in k.list_entities():
            for source_id in observer.payload.get("exposed", {}):
                source = k.get_entity(source_id)
                self.assertTrue(
                    PUBLIC_VIS in source.vis or observer.id in (source.id, source.owner, *source.vis),
                    (observer.id, source_id),
                )
        # bob is public, yet what only bob was shown is not republished through his exposure map.
        self.assertIn("ann-to-bob", k.observe("bob")["self"]["payload"]["exposed"])
        seen_by_eve = next(e for e in k.observe("eve")["entities"] if e["id"] == "bob")["payload"]["exposed"]
        self.assertEqual(sorted(seen_by_eve), ["board", "bob", "eve"])
        self.assertEqual(k.get_entity("bob").payload["conflict"]["target"], "")
        # The intruder's public receipt does not publish the id it was aimed at; the owner's does.
        self.assertEqual(k.get_entity("eve").payload["refusal"]["target"], "")
        self.assertEqual(k.get_entity("ann-diary").payload["refusal"]["target"], "ann-diary")

    def test_exposure_is_withdrawn_with_visibility_and_on_removal(self):
        k = self.k
        self.assertIn("board", k.get_entity("eve").payload["exposed"])
        k.write_entity("board", actor_id="bob", vis=("ann",))
        self.assertNotIn("board", k.get_entity("eve").payload["exposed"])
        self.assertIn("board", k.get_entity("ann").payload["exposed"])
        k.remove_entity("board", actor_id="bob")
        for name in ("ann", "bob", "eve"):
            self.assertNotIn("board", k.get_entity(name).payload["exposed"])

    def test_watermark_resumes_without_gap_or_repeat(self):
        k = self.k
        version = k.version
        self.assertEqual(k.observe("bob")["unread"], ["ann-to-bob", "eve"])  # not what it did itself
        first = k.trajectory_since(0, actor_id="bob")
        self.assertEqual(first["to_version"], version)
        self.assertEqual(k.advance_watermark("bob", first["to_version"]), version)
        self.assertEqual(k.version, version)  # reading is not a world event
        self.assertEqual(k.observe("bob")["unread"], [])
        k.write_entity("ann-to-bob", actor_id="ann", payload_patch={"n": 1})
        k.write_entity("ann-diary", actor_id="ann", payload_patch={"n": 1})
        second = k.trajectory_since(first["to_version"], actor_id="bob")
        self.assertEqual({e["seq"] for e in second["events"]}, {version + 1})
        self.assertEqual(second["to_version"], version + 2)  # the cursor also passes what bob may not see
        self.assertFalse({e["seq"] for e in first["events"]} & {e["seq"] for e in second["events"]})
        whole = k.trajectory_since(0, actor_id="bob")["events"]
        self.assertEqual(first["events"] + second["events"], whole)
        self.assertEqual(k.observe("bob")["unread"], ["ann-to-bob"])
        self.assertEqual(k.advance_watermark("bob", 10 ** 9), version + 2)  # never past the world
        self.assertEqual(k.advance_watermark("bob", 1), version + 2)  # never backwards
        self.assertEqual(k.advance_watermark("", 5), 0)
        self.assertEqual(k.trajectory_since(k.version)["events"], [])


class PersistenceTests(unittest.TestCase):
    """(7) What is on disk is the world: exact reload, and a wave lands whole or not at all."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "world" / "world-v2.json"

    def populate(self, k: WorldKernel, clock: Clock) -> None:
        make(k, "ann", vis=(PUBLIC_VIS,), cap=frozenset({"read", "reversible"}),
             payload={"budget": 5.5, "load_tau": 7.0, "nested": {"list": [1, 2.5, None, "ü"]}})
        make(k, "bob", vis=(PUBLIC_VIS,))
        make(k, "doc", owner="ann", vis=("bob",), expires_at=130.0, payload={"body": "v1"})
        make(k, "sum", owner="bob", vis=(PUBLIC_VIS,), refs=("doc", "sum"))
        make(k, "vault", owner="ann", payload={"body": SECRET})
        k.write_entity("doc", actor_id="bob", payload_patch={"body": "v2"}, cost=1.25, branch_id="edit")
        k.write_entity("doc", actor_id="ann", expected_version=1, payload={"body": "lost"})
        k.write_entity("vault", actor_id="bob", payload={"body": "stolen"})
        k.record_action("ann", target_id="doc", cost=0.3, branch_id="read", fatigue_delta=0.7)
        clock.now = 141.0
        k.advance_clock(141.0)
        k.advance_watermark("bob", 4)
        k.remove_entity("bob", actor_id="bob")

    def test_restart_reloads_every_field_exactly(self):
        k, clock = kernel(self.path)
        self.populate(k, clock)
        reloaded = WorldKernel(self.path, clock=clock)
        self.assertEqual(reloaded.list_entities(), k.list_entities())
        for ent in k.list_entities():
            self.assertEqual(reloaded.get_entity(ent.id), ent)
            self.assertIs(type(reloaded.get_entity(ent.id).cap), frozenset)
        self.assertEqual(reloaded.snapshot(), k.snapshot())
        self.assertEqual(reloaded.trajectory_since(0), k.trajectory_since(0))
        self.assertEqual(reloaded.version, k.version)
        for actor in ("ann", "bob", "nobody"):
            self.assertEqual(reloaded.observe(actor), k.observe(actor))
        states = {e.state for e in reloaded.list_entities()}
        self.assertLessEqual({"stale", "blocked"}, states)
        self.assertEqual(reloaded.snapshot()["watermarks"], {})  # bob's cursor left with bob
        # The reloaded world and the uninterrupted one stay identical under the same future.
        for world in (k, reloaded):
            world.write_entity("doc", actor_id="ann", payload={"body": "v3"}, expires_at=None, cost=0.5)
            world.advance_clock(150.0)
            world.advance_watermark("ann", 3)
        self.assertEqual(reloaded.list_entities(), k.list_entities())
        self.assertEqual(reloaded.trajectory_since(0), k.trajectory_since(0))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["schema"], "world-v2")

    def test_every_public_call_leaves_disk_equal_to_memory(self):
        k, clock = kernel(self.path)
        self.populate(k, clock)
        calls = [
            lambda: k.create_entity(Entity(id="n", kind="t", owner="ann", vis=("ann",)), actor_id="ann"),
            lambda: k.write_entity("n", actor_id="ann", payload={"x": 1}),
            lambda: k.write_entity("n", actor_id="ann", expected_version=1, payload={"x": 2}),
            lambda: k.write_entity("vault", actor_id="n", payload={}),
            lambda: k.record_action("ann", cost=1.0, branch_id="b"),
            lambda: k.check_boundary("n", target_id="vault"),
            lambda: k.advance_clock(clock.now + 30.0),
            lambda: k.advance_watermark("ann", 2),
            lambda: k.remove_entity("n", actor_id="ann"),
        ]
        for index, call in enumerate(calls):
            call()
            fresh = WorldKernel(self.path, clock=clock)
            with self.subTest(call=index):
                self.assertEqual(fresh.snapshot(), k.snapshot())
                self.assertEqual(fresh.trajectory_since(0), k.trajectory_since(0))

    def test_a_failed_wave_changes_neither_memory_nor_disk(self):
        k, clock = kernel(self.path)
        self.populate(k, clock)
        disk = self.path.read_bytes()
        memory = (k.snapshot(), k.trajectory_since(0))
        with self.assertRaises(ValueError):
            k.write_entity("doc", actor_id="ann", payload={"bad": float("inf")})
        with self.assertRaises(ValueError):
            k.write_entity("doc", actor_id="ann", state="melted")
        with mock.patch.object(wk, "atomic_write", side_effect=OSError("disk full")):
            # A wave that already cascaded (write -> stale dependent -> exposure) and then fails to land.
            with self.assertRaises(OSError):
                k.write_entity("doc", actor_id="ann", payload={"body": "never"}, cost=1.0)
            with self.assertRaises(OSError):
                k.remove_entity("doc", actor_id="ann")
            with self.assertRaises(OSError):
                k.advance_clock(clock.now + 500.0)
            with self.assertRaises(OSError):
                k.write_entity("vault", actor_id="sum", payload={})  # even a refusal receipt is a wave
            with self.assertRaises(OSError):
                k.advance_watermark("ann", k.version)
        self.assertEqual((k.snapshot(), k.trajectory_since(0)), memory)
        self.assertEqual(self.path.read_bytes(), disk)
        self.assertTrue(k.write_entity("doc", actor_id="ann", payload={"body": "after"})["ok"])
        self.assertEqual(WorldKernel(self.path).get_entity("doc").payload["body"], "after")

    def test_an_unreadable_state_file_is_never_overwritten(self):
        self.path.parent.mkdir(parents=True)
        for content in ('{"schema":"world-v1","version":3,"entities":{}}', "{not json", "[]"):
            self.path.write_text(content, encoding="utf-8")
            with self.assertRaises(WorldKernelStateError):
                WorldKernel(self.path)
            self.assertEqual(self.path.read_text(encoding="utf-8"), content)
        # In-memory kernels and missing files start empty.
        self.assertEqual(WorldKernel().snapshot()["entity_count"], 0)
        self.assertEqual(WorldKernel(Path(self.tmp.name) / "absent.json").version, 0)

    def test_callers_cannot_reach_into_the_world_through_returned_values(self):
        k, _ = kernel()
        payload = {"list": [1, 2]}
        make(k, "e", vis=(PUBLIC_VIS,), payload=payload)
        payload["list"].append(3)
        got = k.get_entity("e")
        got.payload["list"].append(4)
        k.list_entities()[0].payload["x"] = 1
        k.observe("e")["self"]["payload"]["y"] = 1
        self.assertEqual(k.get_entity("e").payload["list"], [1, 2])
        self.assertEqual(set(k.get_entity("e").payload), {"list", "exposed"})


if __name__ == "__main__":
    unittest.main()
