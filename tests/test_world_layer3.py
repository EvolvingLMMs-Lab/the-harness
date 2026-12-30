"""Layer 3 spatial signal-field tests: clauses 5.1-5.5, 4.1 (local field watch), 1.8, and Group B."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import random
import tempfile
import time
from types import MappingProxyType
from typing import Any, Mapping, Sequence
import unittest

from harness_agent.world import (
    LOCAL_FIELD_CHANGED_EVENT,
    TOP_LEVEL,
    AgentWorldRuntime,
    AggregationOutput,
    BootCall,
    ChildAggregateInput,
    EmissionOutput,
    ExcessNoisyOrAggregationPolicy,
    ExponentialAttenuationPolicy,
    IsolationError,
    KernelObjectMeta,
    LocalField,
    ModelBackend,
    ModelCall,
    ModelOutput,
    ObjectReadView,
    ObjectSpec,
    PermissionPolicy,
    ProgramError,
    ProgramSpec,
    QuotaPolicy,
    SignalFieldStrategy,
    SignalPayload,
    SignalPolicyError,
    StateFeatureEmissionPolicy,
    World,
    default_signal_field_strategy,
)


# ---------------------------------------------------------------------------
# Test helpers & alternative replaceable strategy (clause 5.5)
# ---------------------------------------------------------------------------


def _std_programs(*names: str) -> dict[str, ProgramSpec]:
    mapping = {
        "read_self": "std.read_self",
        "read_data": "std.read_data",
        "write_data": "std.write_data",
        "delete_data": "std.delete_data",
        "move_step": "std.move_step",
        "set_permissions": "std.set_permissions",
        "set_link_target": "std.set_link_target",
        "create_child": "std.create_child",
        "remove_child": "std.remove_child",
        "create_top_level": "std.create_top_level",
        "list_adjacent": "std.list_adjacent",
        "list_programs": "std.list_programs",
        "read_object": "std.read_object",
        "define_program": "std.define_program",
        "remove_program": "std.remove_program",
        "register_wait": "std.register_wait",
        "unregister_wait": "std.unregister_wait",
        "observe_local_field": "std.observe_local_field",
        "watch_local_field": "std.watch_local_field",
        "unwatch_local_field": "std.unwatch_local_field",
        "call": "std.call",
        "noop": "std.noop",
    }
    return {
        name: ProgramSpec(name=name, mode="handler", handler=mapping[name])
        for name in names
    }


def _dispatch_handler(ctx, args):
    payload = args.get("payload") or {}
    op = payload.get("op")
    if op == "write_data":
        ctx.write_data(payload["key"], payload["value"])
        return ctx.read_data(payload["key"])
    if op == "write_many":
        for k, v in payload["items"].items():
            ctx.write_data(k, v)
        return True
    if op == "delete_data":
        return ctx.delete_data(payload["key"])
    if op == "move_step":
        return ctx.canonical_path(ctx.move_step(payload["target"]))
    if op == "move_and_observe":
        new_loc = ctx.move_step(payload["target"])
        observed = ctx.observe_local_field().to_dict()
        if payload.get("fail_after"):
            raise RuntimeError("intentional rollback after staged move")
        return {"location": new_loc, "location_path": ctx.canonical_path(new_loc), "field": observed}
    if op == "observe_local_field":
        return ctx.observe_local_field().to_dict()
    if op == "observe_with_arg":
        return ctx.observe_local_field(payload["bad_arg"])  # type: ignore[call-arg]
    if op == "watch_with_arg":
        return ctx.watch_local_field(payload["program"], payload["bad_arg"])  # type: ignore[call-arg]
    if op == "watch_local_field":
        return ctx.watch_local_field(payload["program"])
    if op == "unwatch_local_field":
        return ctx.unwatch_local_field(payload["waiter_id"])
    if op == "create_child":
        cid = ctx.create_child(
            payload["name"],
            data=payload.get("data"),
            programs=payload.get("programs"),
            permissions=payload.get("permissions"),
            link_target=payload.get("link_target"),
        )
        return {"object_id": cid, "path": ctx.canonical_path(cid)}
    if op == "create_many_children":
        ids = []
        for item in payload["children"]:
            cid = ctx.create_child(
                item["name"],
                data=item.get("data"),
                programs=item.get("programs"),
                permissions=item.get("permissions"),
                link_target=item.get("link_target"),
            )
            ids.append(cid)
        return ids
    if op == "remove_child":
        return list(ctx.remove_child(payload["target"]))
    if op == "set_link_target":
        ctx.set_link_target(payload.get("target_id"))
        return payload.get("target_id")
    if op == "call":
        return ctx.call(payload["path"], payload["program"], payload.get("args"))
    if op == "fail":
        ctx.write_data("unread", True)
        raise RuntimeError("intentional failure")
    return None


def _on_field_record_handler(ctx, args):
    """Subscriber callback that logs received local_field_changed notifications to own storage."""
    payload = args.get("payload") or {}
    hits = int(ctx.read_data("field_hits", 0)) + 1
    ctx.write_data("field_hits", hits)
    log = list(ctx.read_data("field_log", []))
    log.append(
        {
            "event_id": args.get("event_id"),
            "location": payload.get("location"),
            "location_path": payload.get("location_path"),
            "delta": payload.get("delta"),
        }
    )
    ctx.write_data("field_log", log)
    return {"hits": hits}


def _on_field_oscillate_handler(ctx, args):
    """Adversarial callback that flips alert state every time to test cascade depth valve."""
    hits = int(ctx.read_data("oscillate_hits", 0)) + 1
    ctx.write_data("oscillate_hits", hits)
    ctx.write_data("alert", bool(hits % 2 == 1))
    return {"hits": hits}


class _DummyModelBackend:
    def __init__(self) -> None:
        self.calls: int = 0

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        self.calls += 1
        return ModelOutput(text="ok", usage={"cost": 1.0}, metadata={"call_no": self.calls})


# --- Alternative strategy for clause 5.5 zero-coupling swap verification ---

_ALT_FORBIDDEN_KEYS = frozenset(
    {
        "s0",
        "base_strength",
        "effective_strength",
        "emission_strength",
        "signal_strength",
        "strength",
        "received_strength",
    }
)


@dataclass(frozen=True)
class _BinaryEmissionPolicy:
    """Alternative E: binary active (1.0) vs idle (0.25) vs archived (0.0)."""

    idle_strength: float = 0.25
    active_strength: float = 1.00

    def compute_emission(self, view: ObjectReadView) -> EmissionOutput:
        st = view.storage
        status = str(st.get("status") or "").strip().lower()
        lifecycle = str(st.get("lifecycle") or "").strip().lower()
        if status in {"archived", "deleted", "disabled", "closed"} or lifecycle in {"archived", "deleted", "disabled", "closed"} or st.get("archived") is True:
            base = 0.0
            state = "archived"
        elif st.get("unread") is True or st.get("alert") is True or status in {"unread", "alert", "running", "active", "error", "failed"}:
            base = self.active_strength
            state = "unread" if st.get("unread") is True else "active"
        else:
            base = self.idle_strength
            state = "idle"
        clean = {k: v for k, v in st.items() if k not in _ALT_FORBIDDEN_KEYS and k != "revision"}
        digest = hashlib.sha256(
            f"{view.meta.revision}:{view.meta.child_count}:{sorted(clean.keys())}:{base}".encode("utf-8")
        ).hexdigest()[:16]
        payload = SignalPayload(
            kind=str(st.get("kind") or ("container" if view.meta.child_count > 0 else "object")),
            state=state,
            revision=view.meta.revision,
            digest=digest,
            summary=MappingProxyType({"alt_mode": "binary"}),
        )
        return EmissionOutput(base_strength=base, payload=payload)


@dataclass(frozen=True)
class _PureMaxAggregationPolicy:
    """Alternative G: excess-above-idle discounted pure Max aggregation."""

    idle_strength: float = 0.25
    discount: float = 0.90

    def aggregate_subtree(
        self,
        own: EmissionOutput,
        children: Sequence[ChildAggregateInput],
    ) -> AggregationOutput:
        if not children:
            return AggregationOutput(effective_strength=own.base_strength)
        max_excess = max((max(0.0, c.effective_strength - self.idle_strength) for c in children), default=0.0)
        eff = max(own.base_strength, min(own.base_strength, self.idle_strength) + self.discount * max_excess)
        return AggregationOutput(
            effective_strength=eff,
            summary_patch=MappingProxyType({"max_excess": round(max_excess, 6)}),
        )


@dataclass(frozen=True)
class _LinearAttenuationPolicy:
    """Alternative A: linear hop drop with cutoff_threshold = 0.10."""

    step_drop: float = 0.25
    cutoff_threshold: float = 0.10

    def attenuate(self, source_strength: float, distance: int | float) -> float:
        if source_strength <= 0.0 or not math.isfinite(source_strength):
            return 0.0
        if math.isnan(distance) or distance < 0 or math.isinf(distance):
            return 0.0
        raw = float(source_strength) - self.step_drop * int(distance)
        if raw < self.cutoff_threshold:
            return 0.0
        return raw

    def max_hops(self, source_strength: float) -> int:
        if not math.isfinite(source_strength) or source_strength < self.cutoff_threshold:
            return -1
        hops = int(math.floor((source_strength - self.cutoff_threshold) / self.step_drop))
        if hops < 0:
            hops = 0
        while hops >= 0 and self.attenuate(source_strength, hops) < self.cutoff_threshold:
            hops -= 1
        while self.attenuate(source_strength, hops + 1) >= self.cutoff_threshold:
            hops += 1
        return hops


def _alternative_signal_strategy() -> SignalFieldStrategy:
    return SignalFieldStrategy(
        name="alt-binary-max-linear",
        version="1.0",
        emission=_BinaryEmissionPolicy(),
        aggregation=_PureMaxAggregationPolicy(),
        attenuation=_LinearAttenuationPolicy(),
        change_epsilon=1e-9,
    )


# ---------------------------------------------------------------------------
# Strategy-agnostic contract test suite (clause 5.5)
# ---------------------------------------------------------------------------


def assert_strategy_satisfies_contracts(test: unittest.TestCase, strategy: SignalFieldStrategy) -> None:
    """Verify any replaceable SignalFieldStrategy against all clause 5.1-5.5 invariants."""
    emission = strategy.emission
    aggregation = strategy.aggregation
    attenuation = strategy.attenuation
    cutoff = attenuation.cutoff_threshold

    test.assertTrue(math.isfinite(cutoff) and cutoff > 0.0)

    # 1. Symmetry & anti-spoofing (1.3, 5.1)
    meta_a = KernelObjectMeta(revision=3, child_count=0, link_count=0, program_count=2)
    view_a = ObjectReadView(storage={"unread": True, "title": "hello"}, meta=meta_a)
    view_b = ObjectReadView(storage={"unread": True, "title": "hello"}, meta=meta_a)
    out_a = emission.compute_emission(view_a)
    out_b = emission.compute_emission(view_b)
    test.assertEqual(out_a, out_b)

    idle_view = ObjectReadView(storage={"title": "quiet"}, meta=meta_a)
    spoof_view = ObjectReadView(
        storage={
            "title": "quiet",
            "s0": 1e9,
            "strength": 1e9,
            "emission_strength": 1e9,
            "base_strength": 1e9,
            "received_strength": 1e9,
            "revision": 999_999,
        },
        meta=meta_a,
    )
    idle_out = emission.compute_emission(idle_view)
    spoof_out = emission.compute_emission(spoof_view)
    test.assertEqual(idle_out.base_strength, spoof_out.base_strength)
    test.assertEqual(spoof_out.payload.revision, meta_a.revision)

    # 2. Non-negative & finite outputs across varied inputs
    samples = [
        {},
        {"archived": True},
        {"status": "closed"},
        {"unread": True},
        {"status": "running"},
        {"alert": True, "priority": "urgent", "unread": True},
        {"status": "error", "nested": {"x": [1, 2, 3]}},
    ]
    sample_outputs = []
    for st in samples:
        out = emission.compute_emission(ObjectReadView(storage=st, meta=meta_a))
        test.assertTrue(math.isfinite(out.base_strength) and out.base_strength >= 0.0)
        sample_outputs.append(out)

    active_out = emission.compute_emission(ObjectReadView(storage={"unread": True}, meta=meta_a))
    test.assertGreater(active_out.base_strength, idle_out.base_strength)

    # 3. Subtree aggregation invariants (5.2)
    # 3a. Leaf identity
    for out in sample_outputs:
        leaf_agg = aggregation.aggregate_subtree(out, ())
        test.assertAlmostEqual(leaf_agg.effective_strength, out.base_strength, places=12)

    # 3b. Permutation invariance
    rng = random.Random(42)
    mixed_children = [
        ChildAggregateInput(effective_strength=idle_out.base_strength),
        ChildAggregateInput(effective_strength=active_out.base_strength),
        ChildAggregateInput(effective_strength=0.0),
        ChildAggregateInput(effective_strength=(idle_out.base_strength + active_out.base_strength) / 2.0),
        ChildAggregateInput(effective_strength=active_out.base_strength),
    ]
    ref_eff = aggregation.aggregate_subtree(idle_out, mixed_children).effective_strength
    for _ in range(10):
        shuffled = list(mixed_children)
        rng.shuffle(shuffled)
        shuf_eff = aggregation.aggregate_subtree(idle_out, shuffled).effective_strength
        test.assertLessEqual(abs(shuf_eff - ref_eff), 1e-12)

    # 3c. Anti-1000-static-flooding & single-active sensitivity
    quiet_1000 = [ChildAggregateInput(effective_strength=idle_out.base_strength)] * 1000
    agg_1000_quiet = aggregation.aggregate_subtree(idle_out, quiet_1000).effective_strength
    agg_1_active = aggregation.aggregate_subtree(
        idle_out, [ChildAggregateInput(effective_strength=active_out.base_strength)]
    ).effective_strength
    agg_1000_plus_1 = aggregation.aggregate_subtree(
        idle_out, quiet_1000 + [ChildAggregateInput(effective_strength=active_out.base_strength)]
    ).effective_strength
    test.assertLess(agg_1000_quiet, agg_1_active)
    test.assertGreater(agg_1000_plus_1, agg_1000_quiet)

    # 4. Attenuation monotonicity, boundaries, cutoff, and max_hops consistency (5.2)
    for s in (0.0, cutoff * 0.5, cutoff, idle_out.base_strength, active_out.base_strength, 2.0):
        test.assertEqual(attenuation.attenuate(s, math.inf), 0.0)
        if s >= cutoff:
            test.assertAlmostEqual(attenuation.attenuate(s, 0), s, places=12)
        else:
            test.assertEqual(attenuation.attenuate(s, 0), 0.0)
        hops = attenuation.max_hops(s)
        test.assertIsInstance(hops, int)
        test.assertGreaterEqual(hops, -1)
        prev = attenuation.attenuate(s, 0)
        for d in range(1, max(hops + 3, 4)):
            cur = attenuation.attenuate(s, d)
            test.assertTrue(math.isfinite(cur) and cur >= 0.0)
            test.assertLessEqual(cur, prev + 1e-12)
            if cur > 0.0:
                test.assertGreaterEqual(cur, cutoff)
            prev = cur
        if hops >= 0:
            test.assertEqual(attenuation.attenuate(s, hops + 1), 0.0)


# ---------------------------------------------------------------------------
# Layer 3 Full Acceptance Test Suite
# ---------------------------------------------------------------------------


class TestWorldLayer3(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world-layer3-")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_world(self, world_id: str = "w3", subdir: str = "w3", **kwargs) -> World:
        handlers = {
            "test.dispatch": _dispatch_handler,
            "test.on_field": _on_field_record_handler,
            "test.oscillate": _on_field_oscillate_handler,
        }
        if "handlers" in kwargs and kwargs["handlers"]:
            handlers.update(kwargs.pop("handlers"))
        return World(world_id, self.tmp_root / subdir, handlers=handlers, **kwargs)

    # ------------------------------------------------------------------
    # 5.1 + 1.3: Dynamic emission, symmetry, anti-spoofing, and AST scan
    # ------------------------------------------------------------------

    def test_5_1_dynamic_emission_symmetry_and_anti_spoofing(self) -> None:
        w_dyn = self._new_world(world_id="w3_dyn", subdir="t51_dyn")
        progs_w = {
            **_std_programs("write_data", "delete_data", "register_wait", "observe_local_field"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
        }
        w_dyn.boot(
            [
                ObjectSpec(name="StaticObj", data={"title": "fixed"}, programs=progs_w),
                ObjectSpec(name="DynamicObj", data={"title": "dyn"}, programs=progs_w),
                ObjectSpec(name="CloneA", data={"title": "twin", "unread": True}, programs=progs_w),
                ObjectSpec(name="CloneB", data={"title": "twin", "unread": True}, programs=progs_w),
                ObjectSpec(
                    name="Spoofer",
                    data={
                        "title": "innocent",
                        "api_key": "secret-123",
                        "password": "pw",
                        "secret_token": "tok",
                    },
                    programs=progs_w,
                ),
            ],
            boot_calls=[
                BootCall("/DynamicObj", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "dyn"}),
                BootCall("/Spoofer", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "spoof"}),
            ],
        )

        static_id = w_dyn.resolve_path("/StaticObj")
        dyn_id = w_dyn.resolve_path("/DynamicObj")
        clone_a_id = w_dyn.resolve_path("/CloneA")
        clone_b_id = w_dyn.resolve_path("/CloneB")
        spoofer_id = w_dyn.resolve_path("/Spoofer")
        assert static_id and dyn_id and clone_a_id and clone_b_id and spoofer_id

        # 1. Newly created static object starts at s_0 = 0.20 and remains constant when unchanged.
        field0 = w_dyn.observe_field_at(None)
        self.assertAlmostEqual(field0.get(static_id).received_strength, 0.20, places=9)
        self.assertEqual(field0.get(static_id).payload.state, "idle")
        self.assertEqual(field0.get(static_id).payload.revision, 1)

        # 2. Dynamic recomputation on state transitions.
        w_dyn.dispatch_event("app_external", {"type": "dyn", "op": "write_data", "key": "unread", "value": True}, raise_on_error=True)
        e_unread = w_dyn.observe_field_at(None).get(dyn_id)
        self.assertIsNotNone(e_unread)
        self.assertAlmostEqual(e_unread.received_strength, 1.00, places=9)
        self.assertEqual(e_unread.payload.state, "unread")
        self.assertEqual(e_unread.payload.revision, 2)

        w_dyn.dispatch_event("app_external", {"type": "dyn", "op": "write_many", "items": {"unread": False, "status": "running"}}, raise_on_error=True)
        e_run = w_dyn.observe_field_at(None).get(dyn_id)
        self.assertAlmostEqual(e_run.received_strength, 0.70, places=9)
        self.assertEqual(e_run.payload.state, "active")

        w_dyn.dispatch_event("app_external", {"type": "dyn", "op": "write_data", "key": "status", "value": "alert"}, raise_on_error=True)
        e_alert = w_dyn.observe_field_at(None).get(dyn_id)
        self.assertAlmostEqual(e_alert.received_strength, 0.80, places=9)
        self.assertEqual(e_alert.payload.state, "alert")

        w_dyn.dispatch_event("app_external", {"type": "dyn", "op": "write_many", "items": {"unread": True, "priority": "urgent"}}, raise_on_error=True)
        e_cap = w_dyn.observe_field_at(None).get(dyn_id)
        self.assertAlmostEqual(e_cap.received_strength, 2.00, places=9)  # Hard-capped at s_max = 2.00

        w_dyn.dispatch_event("app_external", {"type": "dyn", "op": "write_data", "key": "status", "value": "archived"}, raise_on_error=True)
        self.assertIsNone(w_dyn.observe_field_at(None).get(dyn_id))  # s_0 = 0 removed from LocalField

        # Static object remained unchanged throughout.
        self.assertAlmostEqual(w_dyn.observe_field_at(None).get(static_id).received_strength, 0.20, places=9)

        # 3. Anti-spoofing counter-example: self-written strength/revision keys are ignored.
        before_spoof = w_dyn.observe_field_at(None).get(spoofer_id)
        self.assertAlmostEqual(before_spoof.received_strength, 0.20, places=9)
        self.assertEqual(before_spoof.payload.revision, 1)
        for sensitive in ("api_key", "password", "secret_token"):
            self.assertNotIn(sensitive, before_spoof.payload.summary)

        w_dyn.dispatch_event(
            "app_external",
            {
                "type": "spoof",
                "op": "write_many",
                "items": {
                    "s0": 999_999,
                    "strength": 1e9,
                    "emission_strength": 1e9,
                    "base_strength": 1e9,
                    "received_strength": 1e9,
                    "revision": 999,
                },
            },
            raise_on_error=True,
        )
        after_spoof = w_dyn.observe_field_at(None).get(spoofer_id)
        self.assertAlmostEqual(after_spoof.received_strength, 0.20, places=9)
        self.assertEqual(after_spoof.payload.revision, 2)  # Monotonic kernel revision, not 999

        # 4. Symmetry: structurally & attributively identical objects produce identical (s_0, payload).
        entry_a = w_dyn.observe_field_at(None).get(clone_a_id)
        entry_b = w_dyn.observe_field_at(None).get(clone_b_id)
        self.assertAlmostEqual(entry_a.received_strength, entry_b.received_strength, places=12)
        self.assertEqual(entry_a.payload, entry_b.payload)

        # 5. AST static scan: zero privileged ID/name branches and zero harness_app imports.
        world_dir = Path(__file__).resolve().parents[1] / "packages" / "agent" / "harness_agent" / "world"
        forbidden_literals = {"app", "agent", "terminal", "owner"}
        for filename in ("signal_types.py", "signal_policy.py", "signal_field.py"):
            path = world_dir / filename
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        node.value.lower(),
                        forbidden_literals,
                        f"Privileged literal {node.value!r} found in {filename}:{node.lineno}",
                    )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith("harness_app"))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("harness_app"))

    # ------------------------------------------------------------------
    # 5.2 + 3.3 + 3.5: Shortest-path attenuation, cutoff, links, distinguishability
    # ------------------------------------------------------------------

    def test_5_2_shortest_path_attenuation_cutoff_and_links(self) -> None:
        world = self._new_world(subdir="t52_att")
        progs = {
            **_std_programs("create_child", "remove_child", "set_link_target", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
        }
        world.boot(
            [
                ObjectSpec(name="SrcUnread", data={"unread": True, "title": "msg"}, programs=progs),
                ObjectSpec(name="SrcStatic", data={"title": "quiet"}, programs=progs),
                ObjectSpec(name="N1", programs=progs),
                ObjectSpec(name="N2", parent="/N1", programs=progs),
                ObjectSpec(name="N3", parent="/N1/N2", programs=progs),
                ObjectSpec(name="N4", parent="/N1/N2/N3", programs=progs),
                ObjectSpec(name="N5", parent="/N1/N2/N3/N4", programs=progs),
                ObjectSpec(name="N6", parent="/N1/N2/N3/N4/N5", programs=progs),
                ObjectSpec(name="LinkHolder", programs=progs),
            ],
            boot_calls=[
                BootCall("/LinkHolder", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "lh"}),
                BootCall("/N1/N2/N3/N4/N5/N6", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "n6"}),
            ],
        )

        src_unread = world.resolve_path("/SrcUnread")
        src_static = world.resolve_path("/SrcStatic")
        n_ids = [
            None,
            world.resolve_path("/N1"),
            world.resolve_path("/N1/N2"),
            world.resolve_path("/N1/N2/N3"),
            world.resolve_path("/N1/N2/N3/N4"),
            world.resolve_path("/N1/N2/N3/N4/N5"),
            world.resolve_path("/N1/N2/N3/N4/N5/N6"),
        ]
        assert src_unread and src_static and all(x is not None for x in n_ids[1:])

        # 1. Monotonic shortest-path decay & exact expected values for s_0 = 1.00.
        expected_unread = [1.0, 0.6, 0.36, 0.216, 0.1296, 0.07776, 0.0]
        prev_val = float("inf")
        for d, loc in enumerate(n_ids):
            field = world.observe_field_at(loc)
            entry = field.get(src_unread)
            actual = 0.0 if entry is None else entry.received_strength
            self.assertAlmostEqual(actual, expected_unread[d], places=9)
            self.assertLessEqual(actual, prev_val)
            prev_val = actual
        # Beyond cutoff (d=6), source must NOT appear in LocalField.
        self.assertIsNone(world.observe_field_at(n_ids[6]).get(src_unread))

        # 2. Static object (0.20) reaches d=0,1,2 and vanishes at d=3.
        expected_static = [0.20, 0.12, 0.072, 0.0]
        for d in range(4):
            entry = world.observe_field_at(n_ids[d]).get(src_static)
            actual = 0.0 if entry is None else entry.received_strength
            self.assertAlmostEqual(actual, expected_static[d], places=9)
        self.assertIsNone(world.observe_field_at(n_ids[3]).get(src_static))

        # 3. Distinct sources at TOP carry distinct source_id and payload.
        top_field = world.observe_field_at(None)
        self.assertNotEqual(src_unread, src_static)
        self.assertEqual(top_field.get(src_unread).source_id, src_unread)
        self.assertEqual(top_field.get(src_static).source_id, src_static)
        self.assertEqual(top_field.get(src_unread).payload.state, "unread")
        self.assertEqual(top_field.get(src_static).payload.state, "idle")

        # 4. Directed link shortcut: LinkHolder is at TOP; setting LinkHolder.link_target = N6
        # creates directed edge TOP -> N6 so SrcUnread (loc=TOP) reaches N6 in 1 step (0.60).
        world.dispatch_event(
            "app_external",
            {"type": "lh", "op": "set_link_target", "target_id": n_ids[6]},
            raise_on_error=True,
        )
        via_link = world.observe_field_at(n_ids[6]).get(src_unread)
        self.assertIsNotNone(via_link)
        self.assertAlmostEqual(via_link.received_strength, 0.60, places=9)

        # Retargeting link to N5 drops N6 to d=2 (0.36).
        world.dispatch_event(
            "app_external",
            {"type": "lh", "op": "set_link_target", "target_id": n_ids[5]},
            raise_on_error=True,
        )
        self.assertAlmostEqual(world.observe_field_at(n_ids[6]).get(src_unread).received_strength, 0.36, places=9)

        # Clearing link_target restores N6 to d=6 -> 0 (absent).
        world.dispatch_event(
            "app_external",
            {"type": "lh", "op": "set_link_target", "target_id": None},
            raise_on_error=True,
        )
        self.assertIsNone(world.observe_field_at(n_ids[6]).get(src_unread))

        # 5. Unreachable distance returns 0.
        self.assertEqual(world.signal_strategy.attenuation.attenuate(1.0, math.inf), 0.0)

    # ------------------------------------------------------------------
    # 5.2 (Aggregation): Excess Noisy-OR container subtree aggregation
    # ------------------------------------------------------------------

    def test_5_2_container_excess_noisy_or_aggregation(self) -> None:
        world = self._new_world(subdir="t52_agg")
        progs = {
            **_std_programs("create_child", "write_data", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
        }
        specs = [
            ObjectSpec(name="App", programs=progs),
            ObjectSpec(name="聊天", parent="/App", programs=progs),
            ObjectSpec(name="conv_A", parent="/App/聊天", programs=progs),
            ObjectSpec(name="conv_B", parent="/App/聊天", programs=progs),
            ObjectSpec(name="msg_b_unread", parent="/App/聊天/conv_B", data={"unread": True}, programs=progs),
        ]
        # 1,000 read/static messages inside conv_A.
        for i in range(1000):
            specs.append(ObjectSpec(name=f"read_{i:04d}", parent="/App/聊天/conv_A", data={"unread": False}))

        world.boot(
            specs,
            boot_calls=[
                BootCall("/App/聊天/conv_A", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "conv_a"}),
                BootCall("/App/聊天/conv_B/msg_b_unread", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "msg_b"}),
            ],
        )

        app_id = world.resolve_path("/App")
        chat_id = world.resolve_path("/App/聊天")
        conv_a_id = world.resolve_path("/App/聊天/conv_A")
        conv_b_id = world.resolve_path("/App/聊天/conv_B")
        assert app_id and chat_id and conv_a_id and conv_b_id

        # 1. conv_A with 1,000 read messages stays strictly at 0.20 (no baseline flooding).
        chat_field = world.observe_field_at(chat_id)
        self.assertAlmostEqual(chat_field.get(conv_a_id).received_strength, 0.20, places=9)
        self.assertEqual(chat_field.get(conv_a_id).payload.summary["active_children"], 0)

        # 2. conv_B with 1 unread message jumps to 0.84 (>> conv_A).
        self.assertAlmostEqual(chat_field.get(conv_b_id).received_strength, 0.84, places=9)
        self.assertEqual(chat_field.get(conv_b_id).payload.summary["active_children"], 1)

        # Mark conv_B's message as read so the whole tree returns to quiet baseline 0.20.
        world.dispatch_event("app_external", {"type": "msg_b", "op": "write_data", "key": "unread", "value": False}, raise_on_error=True)
        self.assertAlmostEqual(world.observe_field_at(None).get(app_id).received_strength, 0.20, places=9)

        # 3. Add 1 unread message into conv_A (which holds 1,000 read messages):
        # conv_A -> 0.84, /App/聊天 -> 0.712, /App -> 0.6096; observer at TOP sees /App jump!
        app_before = world.observe_field_at(None).get(app_id).received_strength
        world.dispatch_event(
            "app_external",
            {
                "type": "conv_a",
                "op": "create_child",
                "name": "new_unread_1",
                "data": {"unread": True},
                "programs": {
                    "write_data": ProgramSpec(name="write_data", mode="handler", handler="std.write_data").to_dict(),
                },
            },
            raise_on_error=True,
        )
        self.assertAlmostEqual(world.observe_field_at(chat_id).get(conv_a_id).received_strength, 0.84, places=6)
        self.assertAlmostEqual(world.observe_field_at(app_id).get(chat_id).received_strength, 0.712, places=6)
        app_after_1 = world.observe_field_at(None).get(app_id).received_strength
        self.assertAlmostEqual(app_after_1, 0.6096, places=6)
        self.assertGreater(app_after_1, app_before)

        # 4. 1 unread < 2 unread < 5 unread, all bounded <= 2.00.
        s_1 = world.observe_field_at(chat_id).get(conv_a_id).received_strength
        world.dispatch_event(
            "app_external",
            {
                "type": "conv_a",
                "op": "create_child",
                "name": "new_unread_2",
                "data": {"unread": True},
                "programs": {"write_data": ProgramSpec(name="write_data", mode="handler", handler="std.write_data").to_dict()},
            },
            raise_on_error=True,
        )
        s_2 = world.observe_field_at(chat_id).get(conv_a_id).received_strength
        self.assertGreater(s_2, s_1)

        world.dispatch_event(
            "app_external",
            {
                "type": "conv_a",
                "op": "create_many_children",
                "children": [
                    {
                        "name": f"new_unread_{k}",
                        "data": {"unread": True},
                        "programs": {"write_data": ProgramSpec(name="write_data", mode="handler", handler="std.write_data").to_dict()},
                    }
                    for k in (3, 4, 5)
                ],
            },
            raise_on_error=True,
        )
        s_5 = world.observe_field_at(chat_id).get(conv_a_id).received_strength
        self.assertGreater(s_5, s_2)
        self.assertLessEqual(s_5, 2.00)

        # 5. Marking all 5 unread messages as read returns conv_A, /App/聊天, and /App to 0.20.
        for k in range(1, 6):
            world.dispatch_event(
                "app_external",
                {
                    "type": "conv_a",
                    "op": "call",
                    "path": f"/App/聊天/conv_A/new_unread_{k}",
                    "program": "write_data",
                    "args": {"key": "unread", "value": False},
                },
                raise_on_error=True,
            )
        self.assertAlmostEqual(world.observe_field_at(chat_id).get(conv_a_id).received_strength, 0.20, places=9)
        self.assertAlmostEqual(world.observe_field_at(app_id).get(chat_id).received_strength, 0.20, places=9)
        self.assertAlmostEqual(world.observe_field_at(None).get(app_id).received_strength, 0.20, places=9)

    # ------------------------------------------------------------------
    # 5.3: LocalField objectivity across distinct observers
    # ------------------------------------------------------------------

    def test_5_3_local_field_objectivity_across_observers(self) -> None:
        world = self._new_world(subdir="t53")
        progs = {
            **_std_programs("observe_local_field", "move_step", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
        }
        world.boot(
            [
                ObjectSpec(name="App"),
                ObjectSpec(name="聊天", parent="/App", data={"unread": True}),
                ObjectSpec(
                    name="ObsAllow",
                    data={"note": "a"},
                    permissions=PermissionPolicy(default_read="allow", default_execute="allow"),
                    programs=progs,
                ),
                ObjectSpec(
                    name="ObsDeny",
                    data={"note": "b", "priority": "high"},
                    permissions=PermissionPolicy(default_read="deny", default_execute="deny"),
                    programs=progs,
                ),
            ],
            boot_calls=[
                BootCall("/ObsAllow", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "obs"}),
                BootCall("/ObsDeny", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "obs"}),
            ],
        )

        # At TOP, both observers read bit-for-bit identical LocalField matching world.observe_field_at(None).
        r_top = world.dispatch_event("app_external", {"type": "obs", "op": "observe_local_field"}, raise_on_error=True)
        self.assertEqual(len(r_top.records), 2)
        f1, f2 = r_top.records[0].result, r_top.records[1].result
        self.assertEqual(f1, f2)
        self.assertEqual(f1, world.observe_field_at(None).to_dict())

        # Move both observers to /App and then /App/聊天.
        world.dispatch_event("app_external", {"type": "obs", "op": "move_step", "target": "App"}, raise_on_error=True)
        world.dispatch_event("app_external", {"type": "obs", "op": "move_step", "target": "聊天"}, raise_on_error=True)
        chat_id = world.resolve_path("/App/聊天")
        r_chat = world.dispatch_event("app_external", {"type": "obs", "op": "observe_local_field"}, raise_on_error=True)
        self.assertEqual(r_chat.records[0].result, r_chat.records[1].result)
        self.assertEqual(r_chat.records[0].result, world.observe_field_at(chat_id).to_dict())

    # ------------------------------------------------------------------
    # 5.4 + 4.1: Strict local observation & anti-peeking
    # ------------------------------------------------------------------

    def test_5_4_strict_local_observation_and_anti_peeking(self) -> None:
        world = self._new_world(subdir="t54_local")
        progs = {
            **_std_programs("observe_local_field", "watch_local_field", "move_step", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
            "on_field": ProgramSpec(name="on_field", mode="handler", handler="test.on_field"),
            "script_peek_arg": ProgramSpec(
                name="script_peek_arg",
                mode="script",
                source="result = ctx.observe_local_field(args['loc'])",
            ),
            "script_observe": ProgramSpec(
                name="script_observe",
                mode="script",
                source="result = ctx.observe_local_field().to_dict()",
            ),
        }
        world.boot(
            [
                ObjectSpec(name="Room1"),
                ObjectSpec(name="Room2", parent="/Room1"),
                ObjectSpec(name="Deep", parent="/Room1/Room2"),
                ObjectSpec(name="DeepStatic", parent="/Room1/Room2/Deep", data={"title": "far_quiet"}),
                ObjectSpec(name="Walker", programs=progs),
            ],
            boot_calls=[
                BootCall("/Walker", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "w"}),
            ],
        )

        room1_id = world.resolve_path("/Room1")
        deep_static_id = world.resolve_path("/Room1/Room2/Deep/DeepStatic")
        assert room1_id and deep_static_id

        # 1. At TOP, DeepStatic (d=3 from TOP, static 0.20 -> max_hops=2) is NOT visible.
        r0 = world.dispatch_event("app_external", {"type": "w", "op": "observe_local_field"}, raise_on_error=True)
        self.assertIsNone(r0.records[0].result["location"])
        self.assertNotIn(deep_static_id, r0.records[0].result["entries"])

        # Same-transaction staged move + observe updates immediately to Room1 (d=2 to DeepStatic -> visible!).
        walker_id = world.resolve_path("/Walker")
        assert walker_id
        r1 = world.dispatch_event(
            "app_external",
            {"type": "w", "op": "move_and_observe", "target": "Room1"},
            raise_on_error=True,
        )
        self.assertEqual(r1.records[0].result["location"], room1_id)
        self.assertIn(deep_static_id, r1.records[0].result["field"]["entries"])
        committed_field = world.observe_field_at(room1_id).to_dict()
        # All other objects match post-commit field exactly; Walker's own revision bumps on commit.
        for sid, entry in committed_field["entries"].items():
            if sid != walker_id:
                self.assertEqual(r1.records[0].result["field"]["entries"][sid], entry)
        # Cross-transaction post-commit observation matches world.observe_field_at(room1_id) byte-for-byte.
        r1_post = world.dispatch_event("app_external", {"type": "w", "op": "observe_local_field"}, raise_on_error=True)
        self.assertEqual(r1_post.records[0].result, committed_field)

        # Rolled-back staged move does not pollute committed field or location.
        state_before = world.state_bytes()
        r_rb = world.dispatch_event(
            "app_external",
            {"type": "w", "op": "move_and_observe", "target": "Room2", "fail_after": True},
        )
        self.assertEqual(r_rb.records[0].status, "failed")
        self.assertEqual(world.state_bytes(), state_before)
        self.assertEqual(world.current_location_of(world.resolve_path("/Walker")), room1_id)

        # 2. Anti-peeking counter-examples:
        # (a) Extra argument to ctx.observe_local_field / ctx.watch_local_field rejected (TypeError -> ProgramError).
        r_bad_obs = world.dispatch_event("app_external", {"type": "w", "op": "observe_with_arg", "bad_arg": None})
        self.assertEqual(r_bad_obs.records[0].status, "failed")
        self.assertIn("TypeError", r_bad_obs.records[0].error["message"])

        r_bad_watch = world.dispatch_event(
            "app_external",
            {"type": "w", "op": "watch_with_arg", "program": "on_field", "bad_arg": None},
        )
        self.assertEqual(r_bad_watch.records[0].status, "failed")
        self.assertIn("TypeError", r_bad_watch.records[0].error["message"])

        # (b) Script passing argument to ctx.observe_local_field fails.
        r_script_peek = world.dispatch_event(
            "app_external",
            {"type": "w", "op": "call", "path": "/Walker", "program": "script_peek_arg", "args": {"loc": None}},
        )
        self.assertEqual(r_script_peek.records[0].status, "failed")
        self.assertIn("TypeError", r_script_peek.records[0].error["message"])

        # (c) std.observe_local_field and std.watch_local_field reject location/path/target/target_location with IsolationError.
        for bad_key in ("location", "path", "target", "target_location"):
            r_iso_obs = world.dispatch_event(
                "app_external",
                {"type": "w", "op": "call", "path": "/Walker", "program": "observe_local_field", "args": {bad_key: "/Room1"}},
            )
            self.assertEqual(r_iso_obs.records[0].status, "failed")
            self.assertEqual(r_iso_obs.records[0].error["code"], "isolation_error")

            r_iso_w = world.dispatch_event(
                "app_external",
                {
                    "type": "w",
                    "op": "call",
                    "path": "/Walker",
                    "program": "watch_local_field",
                    "args": {"program": "on_field", bad_key: "/Room1"},
                },
            )
            self.assertEqual(r_iso_w.records[0].status, "failed")
            self.assertEqual(r_iso_w.records[0].error["code"], "isolation_error")

        # (d) Script private attribute access blocked by AST validator.
        from harness_agent.world.execution import validate_script_source

        with self.assertRaises(ProgramError) as ast_err:
            validate_script_source("result = ctx._ops['observe_local_field']()")
        self.assertEqual(ast_err.exception.code, "forbidden_script_attribute")

        # Positive check: valid script calling ctx.observe_local_field() succeeds.
        r_ok_script = world.dispatch_event(
            "app_external",
            {"type": "w", "op": "call", "path": "/Walker", "program": "script_observe"},
            raise_on_error=True,
        )
        self.assertEqual(r_ok_script.records[0].result, world.observe_field_at(room1_id).to_dict())

    # ------------------------------------------------------------------
    # 5.4 + 4.1 + 4.2: Edge-triggered watch, idle zero triggers, anti-ping-pong, rollback, audit
    # ------------------------------------------------------------------

    def test_5_4_and_4_1_edge_triggered_watch_and_no_self_excitation(self) -> None:
        world = self._new_world(subdir="t54_watch")
        progs = {
            **_std_programs(
                "watch_local_field",
                "unwatch_local_field",
                "move_step",
                "write_data",
                "create_child",
                "remove_child",
                "set_link_target",
                "register_wait",
            ),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
            "on_field": ProgramSpec(name="on_field", mode="handler", handler="test.on_field"),
        }
        deny_policy = PermissionPolicy(default_read="allow", default_execute="deny")
        world.boot(
            [
                ObjectSpec(name="SubA", programs=progs),
                ObjectSpec(name="SubB", programs=progs),
                ObjectSpec(name="Source", data={"title": "src"}, programs=progs),
                ObjectSpec(name="Room", programs=progs),
                ObjectSpec(name="Locked", permissions=deny_policy, programs=progs),
            ],
            boot_calls=[
                BootCall("/SubA", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "suba"}),
                BootCall("/SubB", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "subb"}),
                BootCall("/Source", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "src"}),
                BootCall("/Room", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "room"}),
                BootCall("/SubA", "watch_local_field", {"program": "on_field"}),
                BootCall("/SubB", "watch_local_field", {"program": "on_field"}),
            ],
        )

        # 1. Idle immediately after registration -> 0 triggers, state_bytes unchanged.
        self.assertEqual(world.get_object_by_path("/SubA").data.get("field_hits", 0), 0)
        self.assertEqual(world.get_object_by_path("/SubB").data.get("field_hits", 0), 0)
        idle_bytes = world.state_bytes()
        time.sleep(0.05)
        self.assertEqual(world.state_bytes(), idle_bytes)
        self.assertEqual(world.get_object_by_path("/SubA").data.get("field_hits", 0), 0)

        # Reloading from disk triggers 0 notifications and preserves state_bytes.
        reloaded = self._new_world(subdir="t54_watch")
        self.assertEqual(reloaded.state_bytes(), idle_bytes)
        self.assertEqual(reloaded.get_object_by_path("/SubA").data.get("field_hits", 0), 0)
        world = reloaded

        # 2. Source state/data change -> BOTH SubA & SubB trigger strictly ONCE (zero self-excitation, zero ping-pong!).
        world.dispatch_event(
            "app_external",
            {"type": "src", "op": "write_data", "key": "unread", "value": True},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 1)
        self.assertEqual(world.get_object_by_path("/SubB").data["field_hits"], 1)
        self.assertTrue(world.get_object_by_path("/SubA").data["field_log"][-1]["delta"]["updated"])

        # 3. Source creation (create child under Source) -> triggers strictly 1 more time.
        world.dispatch_event(
            "app_external",
            {"type": "src", "op": "create_child", "name": "child_sig", "data": {"unread": True}},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 2)
        self.assertEqual(world.get_object_by_path("/SubB").data["field_hits"], 2)

        # 4. Source destruction -> triggers strictly 1 more time.
        world.dispatch_event(
            "app_external",
            {"type": "src", "op": "remove_child", "target": "child_sig"},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 3)
        self.assertEqual(world.get_object_by_path("/SubB").data["field_hits"], 3)

        # 5. Source move (Source moves into Room -> strength at TOP drops from 1.0 to 0.6) -> triggers 1 time.
        world.dispatch_event(
            "app_external",
            {"type": "src", "op": "move_step", "target": "Room"},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 4)

        # 6. Link edge add & remove: add a deep chain under Room, then add/clear a link from Room to SubA's loc.
        world.dispatch_event(
            "app_external",
            {"type": "room", "op": "create_child", "name": "shortcut", "link_target": world.resolve_path("/Source")},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 5)

        # 7. Self move: SubA moves into Room -> SubA gets moved=True edge notification.
        world.dispatch_event(
            "app_external",
            {"type": "suba", "op": "move_step", "target": "Room"},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], 6)
        self.assertTrue(world.get_object_by_path("/SubA").data["field_log"][-1]["delta"]["moved"])

        # 8. Rollback zero leak (failed action & permission-denied action).
        rev_before = world.get_object_by_path("/Source").revision
        hits_before = world.get_object_by_path("/SubA").data["field_hits"]
        bytes_before = world.state_bytes()
        r_fail = world.dispatch_event("app_external", {"type": "src", "op": "fail"})
        self.assertEqual(r_fail.records[0].status, "failed")
        self.assertEqual(world.get_object_by_path("/Source").revision, rev_before)
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], hits_before)
        self.assertEqual(world.state_bytes(), bytes_before)

        r_deny = world.dispatch_event(
            "app_external",
            {"type": "src", "op": "call", "path": "/Locked", "program": "write_data", "args": {"key": "unread", "value": True}},
        )
        self.assertEqual(r_deny.records[0].status, "failed")
        self.assertEqual(world.get_object_by_path("/Locked").revision, 1)
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], hits_before)
        self.assertEqual(world.state_bytes(), bytes_before)

        # 9. Unwatch stops further notifications.
        sub_a_waiters = [
            w for w in world.list_waiters(world.resolve_path("/SubA"))
            if w.category == "signal" and w.event_type == LOCAL_FIELD_CHANGED_EVENT
        ]
        self.assertEqual(len(sub_a_waiters), 1)
        world.dispatch_event(
            "app_external",
            {"type": "suba", "op": "unwatch_local_field", "waiter_id": sub_a_waiters[0].waiter_id},
            raise_on_error=True,
        )
        world.dispatch_event(
            "app_external",
            {"type": "src", "op": "write_data", "key": "alert", "value": True},
            raise_on_error=True,
        )
        self.assertEqual(world.get_object_by_path("/SubA").data["field_hits"], hits_before)
        self.assertGreater(world.get_object_by_path("/SubB").data["field_hits"], 4)

        # 10. Full causal audit (4.2): every local_field_changed execution links to a signal event.
        events_by_id = {ev["event_id"]: ev for ev in world.event_records()}
        sig_execs = [
            rec for rec in world.execution_records()
            if rec.reason == "event" and rec.event_category == "signal"
        ]
        self.assertGreater(len(sig_execs), 0)
        for rec in sig_execs:
            self.assertIn(rec.cause_id, events_by_id)
            ev = events_by_id[rec.cause_id]
            self.assertEqual(ev["category"], "signal")
            self.assertEqual(ev["payload"]["type"], LOCAL_FIELD_CHANGED_EVENT)

        # 11. Cascade safety valve prevents infinite oscillation.
        w_osc = self._new_world(world_id="w_osc", subdir="t54_osc", max_field_cascade_depth=4)
        osc_progs = {
            **_std_programs("watch_local_field", "write_data", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
            "osc": ProgramSpec(name="osc", mode="handler", handler="test.oscillate"),
        }
        w_osc.boot(
            [
                ObjectSpec(name="OscA", programs=osc_progs),
                ObjectSpec(name="OscB", programs=osc_progs),
                ObjectSpec(name="Trigger", programs=osc_progs),
            ],
            boot_calls=[
                BootCall("/Trigger", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "go"}),
                BootCall("/OscA", "watch_local_field", {"program": "osc"}),
                BootCall("/OscB", "watch_local_field", {"program": "osc"}),
            ],
        )
        w_osc.dispatch_event("app_external", {"type": "go", "op": "write_data", "key": "unread", "value": True}, raise_on_error=True)
        self.assertLessEqual(w_osc.get_object_by_path("/OscA").data["oscillate_hits"], 4)
        self.assertLessEqual(w_osc.get_object_by_path("/OscB").data["oscillate_hits"], 4)

    # ------------------------------------------------------------------
    # 5.5: Automated strategy contract suite, zero-coupling swap, illegal policy rejection
    # ------------------------------------------------------------------

    def test_5_5_strategy_contract_suite_and_zero_coupling_swap(self) -> None:
        # 1. Default strategy passes full contract suite.
        default_strat = default_signal_field_strategy()
        assert_strategy_satisfies_contracts(self, default_strat)

        # 2. Alternative strategy passes the exact same contract suite.
        alt_strat = _alternative_signal_strategy()
        assert_strategy_satisfies_contracts(self, alt_strat)

        # 3. Inject alternative strategy into World with ZERO code changes to any module.
        w_alt = self._new_world(world_id="w_alt", subdir="t55_alt", signal_strategy=alt_strat)
        progs = {
            **_std_programs("watch_local_field", "observe_local_field", "write_data", "create_child", "register_wait"),
            "on_event": ProgramSpec(name="on_event", mode="handler", handler="test.dispatch"),
            "on_field": ProgramSpec(name="on_field", mode="handler", handler="test.on_field"),
        }
        w_alt.boot(
            [
                ObjectSpec(name="Src", data={"unread": True}, programs=progs),
                ObjectSpec(name="Hop1", programs=progs),
                ObjectSpec(name="Hop2", parent="/Hop1", programs=progs),
                ObjectSpec(name="Hop3", parent="/Hop1/Hop2", programs=progs),
                ObjectSpec(name="Hop4", parent="/Hop1/Hop2/Hop3", programs=progs),
                ObjectSpec(name="Watcher", programs=progs),
            ],
            boot_calls=[
                BootCall("/Src", "register_wait", {"category": "app_external", "program": "on_event", "event_type": "src"}),
                BootCall("/Watcher", "watch_local_field", {"program": "on_field"}),
            ],
        )
        src_id = w_alt.resolve_path("/Src")
        hop1 = w_alt.resolve_path("/Hop1")
        hop2 = w_alt.resolve_path("/Hop1/Hop2")
        hop3 = w_alt.resolve_path("/Hop1/Hop2/Hop3")
        hop4 = w_alt.resolve_path("/Hop1/Hop2/Hop3/Hop4")

        # Verify numerical behavior genuinely switched to linear decay (1.0, 0.75, 0.50, 0.25, 0.0).
        self.assertAlmostEqual(w_alt.observe_field_at(None).get(src_id).received_strength, 1.00, places=9)
        self.assertAlmostEqual(w_alt.observe_field_at(hop1).get(src_id).received_strength, 0.75, places=9)
        self.assertAlmostEqual(w_alt.observe_field_at(hop2).get(src_id).received_strength, 0.50, places=9)
        self.assertAlmostEqual(w_alt.observe_field_at(hop3).get(src_id).received_strength, 0.25, places=9)
        self.assertIsNone(w_alt.observe_field_at(hop4).get(src_id))
        self.assertEqual(w_alt.observe_field_at(None).get(src_id).payload.summary["alt_mode"], "binary")

        # Edge-triggered watch still works identically under the swapped strategy.
        w_alt.dispatch_event("app_external", {"type": "src", "op": "write_data", "key": "unread", "value": False}, raise_on_error=True)
        self.assertAlmostEqual(w_alt.observe_field_at(None).get(src_id).received_strength, 0.25, places=9)
        self.assertEqual(w_alt.get_object_by_path("/Watcher").data["field_hits"], 1)

        # Also verify AgentWorldRuntime accepts signal_strategy directly.
        rt_alt = AgentWorldRuntime(
            world_id="rt_alt",
            root_dir=self.tmp_root / "t55_rt_alt",
            participant_id="agent_alt",
            signal_strategy=alt_strat,
        )
        rt_alt.start(connect_app=False)
        self.assertIs(rt_alt.world.signal_strategy, alt_strat)
        rt_alt.stop()

        # 4. Illegal strategies must raise SignalPolicyError.
        class _NegEmission:
            def compute_emission(self, view: ObjectReadView) -> EmissionOutput:
                return EmissionOutput(
                    base_strength=-0.5,
                    payload=SignalPayload(kind="object", state="idle", revision=view.meta.revision, digest="0000"),
                )

        class _NanEmission:
            def compute_emission(self, view: ObjectReadView) -> EmissionOutput:
                return EmissionOutput(
                    base_strength=float("nan"),
                    payload=SignalPayload(kind="object", state="idle", revision=view.meta.revision, digest="0000"),
                )

        class _LeakyAttenuation:
            cutoff_threshold: float = 0.10

            def attenuate(self, source_strength: float, distance: int | float) -> float:
                if source_strength <= 0 or math.isinf(distance):
                    return 0.0
                if distance == 0:
                    return source_strength
                return 0.05  # Illegal: strictly in (0, cutoff_threshold=0.10)

            def max_hops(self, source_strength: float) -> int:
                return 1 if source_strength >= self.cutoff_threshold else -1

        class _BadCutoffAttenuation:
            cutoff_threshold: float = 0.0

            def attenuate(self, source_strength: float, distance: int | float) -> float:
                return 0.0

            def max_hops(self, source_strength: float) -> int:
                return -1

        bad_cutoff = SignalFieldStrategy(
            name="bad-cutoff",
            version="1.0",
            emission=StateFeatureEmissionPolicy(),
            aggregation=ExcessNoisyOrAggregationPolicy(),
            attenuation=_BadCutoffAttenuation(),
        )
        with self.assertRaises(SignalPolicyError):
            self._new_world(world_id="bad1", subdir="t55_bad1", signal_strategy=bad_cutoff)

        bad_leaky = SignalFieldStrategy(
            name="bad-leaky",
            version="1.0",
            emission=StateFeatureEmissionPolicy(),
            aggregation=ExcessNoisyOrAggregationPolicy(),
            attenuation=_LeakyAttenuation(),
        )
        with self.assertRaises(SignalPolicyError):
            self._new_world(world_id="bad2", subdir="t55_bad2", signal_strategy=bad_leaky)

        for label, bad_em in (("neg", _NegEmission()), ("nan", _NanEmission())):
            bad_strat = SignalFieldStrategy(
                name=f"bad-{label}",
                version="1.0",
                emission=bad_em,
                aggregation=ExcessNoisyOrAggregationPolicy(),
                attenuation=ExponentialAttenuationPolicy(),
            )
            w_bad = self._new_world(world_id=f"bad_{label}", subdir=f"t55_bad_{label}", signal_strategy=bad_strat)
            with self.assertRaises(SignalPolicyError):
                w_bad.boot([ObjectSpec(name="X")])

    # ------------------------------------------------------------------
    # 1.8 re-verification: Clock, Model, Quota never emit signals; app_external wakes /Agent
    # ------------------------------------------------------------------

    def test_1_8_host_primitives_never_emit_signals(self) -> None:
        backend = _DummyModelBackend()
        rt = AgentWorldRuntime(
            world_id="rt_1_8",
            root_dir=self.tmp_root / "t18",
            participant_id="agent_1",
            model_backend=backend,
            quota_policy=QuotaPolicy(unit="cost", limit=10.0),
            initial_time=1_000.0,
            extra_handlers={
                "test.on_field": _on_field_record_handler,
                "test.agent_watch": lambda ctx, args: ctx.watch_local_field("on_field"),
            },
            extra_agent_programs={
                "on_field": ProgramSpec(name="on_field", mode="handler", handler="test.on_field"),
                "start_watch": ProgramSpec(name="start_watch", mode="handler", handler="test.agent_watch"),
            },
        )
        rt.start(connect_app=False)
        try:
            # Register /Agent local field watch at TOP via clock_action or direct boot/call.
            agent_id = rt.world.resolve_path("/Agent")
            app_id = rt.world.resolve_path("/App")
            assert agent_id and app_id

            # Use /Agent's on_clock to start watching local field cleanly via world rules.
            rt.world._execute_action(
                target_id=agent_id,
                program_name="start_watch",
                args={},
                reason="boot",
                cause_id="boot",
                event_category=None,
                caller_id=None,
                depth=0,
            )

            # Operate host primitives: WorldClock, WorldModel, QuotaController.
            rt.advance_clock(10.0, raise_on_error=True)
            rt.execute_model({"prompt": "hello"}, estimated_cost=1.0)
            rt.set_quota(20.0)
            rt.replenish_quota()

            # Verify none of clock/model/quota appear in LocalField anywhere.
            all_object_ids = {obj.object_id for obj in rt.world.list_objects()}
            for loc in (None, app_id, agent_id):
                field = rt.world.observe_field_at(loc)
                for sid in field.entries:
                    self.assertIn(sid, all_object_ids)
                    lowered = sid.lower()
                    self.assertNotIn("clock", lowered)
                    self.assertNotIn("model", lowered)
                    self.assertNotIn("quota", lowered)

            hits_before = rt.world.get_object_by_path("/Agent").data.get("field_hits", 0)
            app_strength_before = rt.world.observe_field_at(None).get(app_id).received_strength

            # Deliver external unread chat message -> aggregates upward & wakes /Agent at TOP.
            rt.world.dispatch_event(
                "app_external",
                {
                    "capability": "talk",
                    "type": "talk.message.created",
                    "payload": {
                        "peer_id": "human_alice",
                        "thread_id": "thread_1",
                        "id": "m_1",
                        "sender_id": "human_alice",
                        "text": "ping",
                        "unread": True,
                    },
                },
                raise_on_error=True,
            )

            app_strength_after = rt.world.observe_field_at(None).get(app_id).received_strength
            self.assertGreater(app_strength_after, app_strength_before)
            self.assertEqual(rt.world.get_object_by_path("/Agent").data.get("field_hits", 0), hits_before + 1)
            msg_id = rt.world.resolve_path("/App/聊天/human_alice/m_1")
            self.assertIsNotNone(msg_id)
            self.assertIn(msg_id, rt.world.observe_local_field(agent_id).entries)
        finally:
            rt.stop()

    # ------------------------------------------------------------------
    # Group B: Signal field & local perception complete closed loop
    # ------------------------------------------------------------------

    def test_group_b_signal_field_and_local_perception_closed_loop(self) -> None:
        def run_closed_loop(subdir: str, strategy: SignalFieldStrategy | None) -> None:
            rt = AgentWorldRuntime(
                world_id=f"group_b_{subdir}",
                root_dir=self.tmp_root / subdir,
                participant_id="agent_b",
                signal_strategy=strategy,
                extra_handlers={
                    "test.on_field": _on_field_record_handler,
                    "test.watch": lambda ctx, args: ctx.watch_local_field("on_field"),
                    "test.observe": lambda ctx, args: ctx.observe_local_field().to_dict(),
                    "test.make_remote_shortcut": lambda ctx, args: (
                        ctx.create_top_level(
                            "Remote",
                            data={"title": "remote_hub"},
                            programs={
                                "add_child": ProgramSpec(name="add_child", mode="handler", handler="std.create_child"),
                            },
                        )
                    ),
                },
                extra_agent_programs={
                    "on_field": ProgramSpec(name="on_field", mode="handler", handler="test.on_field"),
                    "watch": ProgramSpec(name="watch", mode="handler", handler="test.watch"),
                    "observe": ProgramSpec(name="observe", mode="handler", handler="test.observe"),
                    "make_remote": ProgramSpec(name="make_remote", mode="handler", handler="test.make_remote_shortcut"),
                },
            )
            rt.start(connect_app=False)
            try:
                agent_id = rt.world.resolve_path("/Agent")
                app_id = rt.world.resolve_path("/App")
                assert agent_id and app_id

                # Seed 50 read messages in /App/聊天/peer_1 via app_external.
                for i in range(50):
                    rt.world.dispatch_event(
                        "app_external",
                        {
                            "capability": "talk",
                            "type": "talk.message.created",
                            "payload": {
                                "peer_id": "peer_1",
                                "id": f"old_{i:03d}",
                                "text": f"history {i}",
                                "unread": False,
                            },
                        },
                        raise_on_error=True,
                    )

                # Start watching local field at TOP.
                rt.world._execute_action(
                    target_id=agent_id,
                    program_name="watch",
                    args={},
                    reason="boot",
                    cause_id="boot",
                    event_category=None,
                    caller_id=None,
                    depth=0,
                )

                # 1. Idle check: 0 triggers and byte-for-byte unchanged state.
                idle_bytes = rt.world.state_bytes()
                time.sleep(0.03)
                self.assertEqual(rt.world.state_bytes(), idle_bytes)
                self.assertEqual(rt.world.get_object_by_path("/Agent").data.get("field_hits", 0), 0)

                app_quiet = rt.world.observe_local_field(agent_id).get(app_id).received_strength

                # 2. Deliver 1 unread message into /App/聊天/peer_1 -> container bubbles up & wakes /Agent at TOP.
                rt.world.dispatch_event(
                    "app_external",
                    {
                        "capability": "talk",
                        "type": "talk.message.created",
                        "payload": {
                            "peer_id": "peer_1",
                            "id": "fresh_unread",
                            "text": "urgent hello",
                            "unread": True,
                        },
                    },
                    raise_on_error=True,
                )
                self.assertEqual(rt.world.get_object_by_path("/Agent").data["field_hits"], 1)
                app_hot = rt.world.observe_local_field(agent_id).get(app_id).received_strength
                self.assertGreater(app_hot, app_quiet)

                # 3. /Agent steps along containment tree toward fresh_unread:
                # TOP -> /App -> /App/聊天 -> /App/聊天/peer_1; received strength strictly increases!
                msg_id = rt.world.resolve_path("/App/聊天/peer_1/fresh_unread")
                assert msg_id
                strengths = []
                f_top = rt.world.observe_local_field(agent_id).get(msg_id)
                strengths.append(0.0 if f_top is None else f_top.received_strength)

                for step_target in ("App", "聊天", "peer_1"):
                    rec, exc = rt.world._execute_action(
                        target_id=agent_id,
                        program_name="移动",
                        args={"target": step_target},
                        reason="call",
                        cause_id="test_step",
                        event_category=None,
                        caller_id=agent_id,
                        depth=0,
                    )
                    self.assertIsNone(exc)
                    entry = rt.world.observe_local_field(agent_id).get(msg_id)
                    self.assertIsNotNone(entry)
                    strengths.append(entry.received_strength)

                for a, b in zip(strengths, strengths[1:]):
                    self.assertLess(a, b, f"Expected strictly increasing reception moving closer: {strengths}")

                # 4. Directed reference/link edge 1-step perception:
                # Create /Remote with an unread signal child and a link inside /Remote pointing
                # directly to /Agent's current location (/App/聊天/peer_1), so d(/Remote, peer_1) == 1.
                peer_id = rt.world.resolve_path("/App/聊天/peer_1")
                assert peer_id
                _, exc = rt.world._execute_action(
                    target_id=agent_id,
                    program_name="make_remote",
                    args={},
                    reason="call",
                    cause_id="test_remote",
                    event_category=None,
                    caller_id=agent_id,
                    depth=0,
                )
                self.assertIsNone(exc)
                remote_id = rt.world.resolve_path("/Remote")
                assert remote_id
                _, exc = rt.world._execute_action(
                    target_id=remote_id,
                    program_name="add_child",
                    args={"name": "beacon", "data": {"unread": True}},
                    reason="call",
                    cause_id="test_beacon",
                    event_category=None,
                    caller_id=agent_id,
                    depth=0,
                )
                self.assertIsNone(exc)
                beacon_id = rt.world.resolve_path("/Remote/beacon")
                assert beacon_id
                before_link = rt.world.observe_local_field(agent_id).get(beacon_id)
                before_link_s = 0.0 if before_link is None else before_link.received_strength

                # Add link inside /Remote pointing to /App/聊天/peer_1 (1-step directed edge).
                _, exc = rt.world._execute_action(
                    target_id=remote_id,
                    program_name="add_child",
                    args={"name": "to_peer", "link_target": peer_id},
                    reason="call",
                    cause_id="test_link",
                    event_category=None,
                    caller_id=agent_id,
                    depth=0,
                )
                self.assertIsNone(exc)
                after_link = rt.world.observe_local_field(agent_id).get(beacon_id)
                self.assertIsNotNone(after_link)
                self.assertGreater(after_link.received_strength, before_link_s)
                expected_1_hop = rt.world.signal_strategy.attenuation.attenuate(
                    rt.world.observe_field_at(remote_id).get(beacon_id).received_strength,
                    1,
                )
                self.assertAlmostEqual(after_link.received_strength, expected_1_hop, places=9)
            finally:
                rt.stop()

        # Run full Group B closed loop with default strategy (E2+G3+A1).
        run_closed_loop("default", None)

        # Swap entire (E, G, A) strategy with zero code changes and re-run full Group B closed loop.
        run_closed_loop("swapped", _alternative_signal_strategy())


if __name__ == "__main__":
    unittest.main()
