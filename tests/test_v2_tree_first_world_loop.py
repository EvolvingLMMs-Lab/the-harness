"""Zero-stub contract and regression tests for Ghost Bot v2 Milestone 4B (`world_loop.py`).

Covers all required post-merge behaviors over REAL `WorldKernel`, `OpenObjectRegistry`,
`CognitiveDynamics`, and `EvolutionSettler` instances:
1. 0-LLM 5-Atomic-Basis full pass + 5x5 diagonal single-flag ablation failure matrix.
2. Miss -> `model_fallback` (`llm_calls == 1`) -> `S_t` absorption -> 0-LLM takeover
   (`llm_calls == 0`) across fresh situation args AND across `snapshot -> restore` restarts.
3. End-to-end DIY object creation (`create -> test -> mount -> invoke`), cross-entity
   `refs -> stale` and peer `exposed` ripples, `S_t` absorption of the newly created DIY
   object, and 100% refusal of unauthorized capability/visibility escalations.
4. Counterexample condition splitting (`phi -> (phi & ~psi) + (phi & psi -> wake_model)`)
   and persistently negative soft-leaf pruning (`negative_streak >= prune_threshold`).
5. Local fatigue-driven branch rotation, slow-weight reinforcement, dual self-entity
   compatibility (`agent:<id>` and `<id>`), and package layout canonical import hygiene.
"""

from __future__ import annotations

import ast
import inspect
import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.open_objects import (
    ActionSpec,
    OpenObjectRegistry,
    OpenObjectSpec,
)
from harness_agent.places.world_kernel import PUBLIC_VIS, Entity, WorldKernel
from harness_agent.runtime import world_loop as wl
from harness_agent.runtime.world_loop import (
    AtomicBasisFlags,
    StepReceipt,
    TreeFirstWorldLoop,
    TreeRule,
    run_zero_llm_atomic_basis_check,
)
from harness_agent.tree.dynamics import CognitiveDynamics
from harness_agent.tree.settlement import EvolutionSettler


class _ManualClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now


def _create_world_stack(
    tmp_dir: str,
    *,
    start_time: float = 1000.0,
) -> tuple[WorldKernel, OpenObjectRegistry, _ManualClock]:
    root = Path(tmp_dir)
    clock = _ManualClock(start_time)
    kernel = WorldKernel(root / "kernel.json", clock=clock)
    registry = OpenObjectRegistry(kernel, state_path=root / "objects.json")
    return kernel, registry, clock


def _register_principal(
    kernel: WorldKernel,
    entity_id: str,
    *,
    owner: str | None = None,
    vis: tuple[str, ...] = (PUBLIC_VIS,),
) -> None:
    eff_owner = owner if owner is not None else entity_id
    res = kernel.create_entity(
        Entity(
            id=entity_id,
            kind="principal",
            owner=eff_owner,
            vis=vis,
            cap=frozenset({"read", "reversible"}),
            payload={},
        ),
        actor_id=eff_owner,
        allowed_cap=frozenset({"read", "reversible"}),
        allowed_vis=(PUBLIC_VIS,),
    )
    assert res["ok"], f"failed to create principal {entity_id}: {res}"


def _mount_spec(
    registry: OpenObjectRegistry,
    actor_id: str,
    spec: OpenObjectSpec,
    cases: list[dict],
    *,
    allowed_cap: frozenset[str] = frozenset({"read", "reversible"}),
    allowed_vis: tuple[str, ...] | None = None,
) -> None:
    c_res = registry.create(actor_id, spec, allowed_cap=allowed_cap, allowed_vis=allowed_vis)
    assert c_res["ok"], c_res
    t_res = registry.test(actor_id, spec.id, cases)
    assert t_res["ok"], t_res
    m_res = registry.mount(actor_id, spec.id, allowed_cap=allowed_cap, allowed_vis=allowed_vis)
    assert m_res["ok"], m_res


class TestFrozenPublicInterface(unittest.TestCase):
    def test_frozen_dataclasses_serialization_and_signatures(self) -> None:
        flags = AtomicBasisFlags()
        self.assertEqual(
            flags.to_dict(),
            {
                "passive_exposure": True,
                "zero_llm_inertia": True,
                "symmetric_ripple_and_self_obs": True,
                "outcome_attribution_and_fatigue": True,
                "reflexive_evolution_and_frontier": True,
            },
        )
        self.assertEqual(AtomicBasisFlags.from_dict(flags.to_dict()), flags)

        rule = TreeRule(
            node_id="rule.sample",
            match={"kind": "feed_item", "payload.priority": {"$gte": 2}, "mode": {"$ne": "muted"}},
            action_kind="invoke_object",
            target_object_id="custom.inbox",
            action_name="ack",
            args_template={"item_id": {"$from_event": "payload.id"}, "tag": "$event.tag", "fixed": 7},
        )
        self.assertEqual(TreeRule.from_dict(rule.to_dict()), rule)
        ev = {"kind": "feed_item", "tag": "t1", "mode": "live", "payload": {"priority": 3, "id": "x-9"}}
        self.assertTrue(rule.matches(ev))
        self.assertFalse(rule.matches({**ev, "mode": "muted"}))
        self.assertFalse(rule.matches({**ev, "payload": {"priority": 1, "id": "x-9"}}))
        self.assertEqual(rule.render_args(ev), {"item_id": "x-9", "tag": "t1", "fixed": 7})

        receipt = StepReceipt(
            agent_id="carbon",
            event=ev,
            path="tree_zero_llm",
            node_id="rule.sample",
            llm_calls=0,
            y_k=1,
            net_reward=0.85,
            world_version_before=1,
            world_version_after=3,
            absorbed_node_id=None,
            split_node_ids=(),
            pruned_node_ids=(),
            result={"ok": True},
        )
        self.assertEqual(StepReceipt.from_dict(receipt.to_dict()), receipt)
        json.dumps(receipt.to_dict(), allow_nan=False)

        step_sig = inspect.signature(TreeFirstWorldLoop.step)
        self.assertEqual(
            [p.name for p in step_sig.parameters.values()][1:],
            ["model_step", "now"],
        )
        init_params = inspect.signature(TreeFirstWorldLoop.__init__).parameters
        self.assertIn("allowed_cap", init_params)
        self.assertIn("cap_ceiling", init_params)

    def test_allowed_cap_and_dual_self_entity_exposure_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            # Primary locked individual self-entity (`id == owner == agent_id`) + secondary `agent:<id>` alias
            _register_principal(kernel, "carbon", owner="carbon", vis=("carbon",))
            _register_principal(kernel, "agent:carbon", owner="carbon", vis=("carbon",))
            _register_principal(kernel, "peer_pub", owner="peer_pub", vis=(PUBLIC_VIS,))

            # Public moments stream (exposed to individuals `owner == id`) + prefixed-vis channel (`vis=('agent:carbon', 'peer_pub')`)
            pub_spec = OpenObjectSpec(
                id="shared.moments_stream",
                kind="moments_stream",
                owner="peer_pub",
                vis=(PUBLIC_VIS,),
                cap=frozenset({"read", "reversible"}),
                payload={"posts": []},
                actions={
                    "post": ActionSpec(
                        name="post",
                        effect="reversible",
                        cost=0.1,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    posts = list(state.get('posts', [])) + [str(args['msg'])]\n"
                            "    return {'payload_patch': {'posts': posts}, 'state': 'fresh', 'result': len(posts)}\n"
                        ),
                    ),
                    "peek": ActionSpec(
                        name="peek",
                        effect="read",
                        cost=0.05,
                        code="def run(state, args, ctx):\n    return {'result': len(state.get('posts', []))}\n",
                    ),
                },
            )
            _mount_spec(
                registry,
                "peer_pub",
                pub_spec,
                [{"action": "post", "args": {"msg": "hi"}, "expect_ok": True}],
                allowed_vis=(PUBLIC_VIS,),
            )
            alias_spec = OpenObjectSpec(
                id="shared.prefixed_channel",
                kind="direct_channel",
                owner="carbon",
                vis=("agent:carbon", "peer_pub"),
                cap=frozenset({"read", "reversible"}),
                payload={"pings": 0},
                actions={
                    "ping": ActionSpec(
                        name="ping",
                        effect="reversible",
                        cost=0.1,
                        code="def run(state, args, ctx):\n    n = int(state.get('pings', 0)) + 1\n    return {'payload_patch': {'pings': n}, 'result': n}\n",
                    )
                },
            )
            _mount_spec(
                registry,
                "carbon",
                alias_spec,
                [{"action": "ping", "args": {}, "expect_ok": True}],
                allowed_vis=("carbon", "agent:carbon", "peer_pub"),
            )

            # Construct with M4C's `allowed_cap` keyword restricted to read-only ("read",).
            ro_loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="carbon",
                allowed_cap=frozenset({"read"}),
            )
            self.assertEqual(ro_loop.allowed_cap, frozenset({"read"}))
            self.assertEqual(ro_loop.cap_ceiling, frozenset({"read"}))
            # Restoring a broader snapshot cannot escalate past the host-granted allowed_cap ceiling.
            wide_snap = ro_loop.snapshot()
            wide_snap["cap_ceiling"] = ["read", "reversible", "irreversible"]
            ro_loop.restore(wide_snap)
            self.assertEqual(ro_loop.allowed_cap, frozenset({"read"}))

            # Peer updates both public stream and `agent:carbon`-addressed object.
            clock.now = 1010.0
            self.assertTrue(
                registry.invoke(
                    "peer_pub",
                    "shared.moments_stream",
                    "post",
                    {"msg": "hello world"},
                    allowed_cap=frozenset({"read", "reversible"}),
                )["ok"]
            )
            self.assertTrue(
                registry.invoke(
                    "peer_pub",
                    "shared.prefixed_channel",
                    "ping",
                    {},
                    allowed_cap=frozenset({"read", "reversible"}),
                )["ok"]
            )

            ro_loop.add_rule(
                TreeRule(
                    node_id="rule.read_moments",
                    match={"source": "passive_exposure", "entity_id": "shared.moments_stream"},
                    action_kind="invoke_object",
                    target_object_id="shared.moments_stream",
                    action_name="peek",
                )
            )
            receipts = ro_loop.step(model_step=None, now=1012.0)
            by_eid = {r.event["entity_id"]: r for r in receipts}
            self.assertIn("shared.moments_stream", by_eid)
            self.assertIn("shared.prefixed_channel", by_eid)
            # Both exposure cursors carry real `seq` metadata from `carbon` and `agent:carbon` respectively!
            self.assertIn("seq", by_eid["shared.moments_stream"].event["exposure"])
            self.assertIn("seq", by_eid["shared.prefixed_channel"].event["exposure"])
            self.assertEqual(
                (by_eid["shared.moments_stream"].path, by_eid["shared.moments_stream"].y_k),
                ("tree_zero_llm", 1),
            )
            # Kernel load/fatigue was metered onto individual self entity `id == owner == "carbon"`.
            self.assertIn("rule.read_moments", kernel.get_entity("carbon").payload.get("fatigue", {}))
            # Reversible write attempt under `allowed_cap={"read"}` is blocked 100%.
            ro_loop.enqueue_event({"kind": "try_write_under_ro"})
            r_blocked = ro_loop.step(
                model_step=lambda _c: {
                    "action_kind": "invoke_object",
                    "target_object_id": "shared.moments_stream",
                    "action_name": "post",
                    "args": {"msg": "illegal_under_ro"},
                },
                now=1015.0,
            )
            self.assertEqual((r_blocked[0].path, r_blocked[0].y_k), ("blocked", 0))

    def test_canonical_imports_and_zero_seed_hardcoding(self) -> None:
        source = Path(wl.__file__).read_text(encoding="utf-8")
        self.assertNotIn("seed.", source, "world_loop.py must remain namespace-agnostic")
        tree = ast.parse(source, filename="world_loop.py")
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "relative imports are forbidden in harness_agent")
                if node.module and node.module.startswith("harness_agent."):
                    parts = node.module.split(".")
                    self.assertGreaterEqual(
                        len(parts),
                        3,
                        f"non-canonical flat harness_agent import: {node.module}",
                    )

        # Verify full TestAgentPackageLayout contract (including canonical import scan and archive listing)
        # passes 100% once `world_loop` is registered in EXPECTED_SUBPACKAGES['runtime'] on M4 merge.
        from unittest import mock

        import test_agent_package_layout as layout_mod

        pkg_root = Path(wl.__file__).resolve().parents[1]
        patched_subpkgs = dict(layout_mod.EXPECTED_SUBPACKAGES)
        runtime_extra = {"world_loop"}
        if (pkg_root / "runtime" / "world_runtime.py").is_file():
            runtime_extra.add("world_runtime")
        patched_subpkgs["runtime"] = frozenset(patched_subpkgs["runtime"]) | runtime_extra
        places_extra: set[str] = set()
        if (pkg_root / "places" / "seed_objects.py").is_file():
            places_extra.add("seed_objects")
        if places_extra:
            patched_subpkgs["places"] = frozenset(patched_subpkgs["places"]) | places_extra
        patched_only = frozenset(layout_mod.SUBPKG_ONLY_MODULES) | runtime_extra | places_extra
        with mock.patch.object(layout_mod, "EXPECTED_SUBPACKAGES", patched_subpkgs), mock.patch.object(
            layout_mod, "SUBPKG_ONLY_MODULES", patched_only
        ):
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(layout_mod.TestAgentPackageLayout)
            res = unittest.TestResult()
            suite.run(res)
            self.assertEqual((res.failures, res.errors), ([], []))


class TestFiveAtomicBasisZeroLlmAblation(unittest.TestCase):
    """(1) 5 atomic bases pass at 0 LLM when all enabled; each single-flag ablation fails diagonally."""

    BASIS_NAMES = (
        "passive_exposure",
        "zero_llm_inertia",
        "symmetric_ripple_and_self_obs",
        "outcome_attribution_and_fatigue",
        "reflexive_evolution_and_frontier",
    )

    def test_all_five_bases_pass_at_zero_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, _ = _create_world_stack(tmp)
            report = run_zero_llm_atomic_basis_check(
                kernel=kernel,
                registry=registry,
                agent_id="carbon",
                basis=AtomicBasisFlags(),
            )
            self.assertEqual(report["total_llm_calls"], 0)
            self.assertTrue(report["all_passed"], report)
            for name in self.BASIS_NAMES:
                self.assertTrue(report["checks"][name], f"expected {name}=True, got {report}")

    def test_single_flag_ablation_diagonal_failure_matrix(self) -> None:
        for disabled_flag in self.BASIS_NAMES:
            with self.subTest(disabled_flag=disabled_flag), tempfile.TemporaryDirectory() as tmp:
                kernel, registry, _ = _create_world_stack(tmp)
                flags = AtomicBasisFlags(**{disabled_flag: False})
                report = run_zero_llm_atomic_basis_check(
                    kernel=kernel,
                    registry=registry,
                    agent_id="carbon",
                    basis=flags,
                )
                self.assertEqual(report["total_llm_calls"], 0)
                self.assertFalse(report["all_passed"])
                for check_name in self.BASIS_NAMES:
                    expected = check_name != disabled_flag
                    self.assertEqual(
                        report["checks"][check_name],
                        expected,
                        f"ablation({disabled_flag}=False) check {check_name!r} expected {expected}, "
                        f"got checks={report['checks']}",
                    )


class TestMissToAbsorptionAndRestartPersistence(unittest.TestCase):
    """(2) Unseen situation wakes model once -> absorbs into S_t -> repeats at 0 LLM across restarts."""

    def test_miss_to_model_fallback_to_zero_llm_takeover_and_snapshot_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            # Test M4A `agent:<id>` self-entity convention simultaneously!
            _register_principal(kernel, "agent:carbon", owner="carbon", vis=("carbon",))
            _register_principal(kernel, "peer_sender", owner="peer_sender", vis=(PUBLIC_VIS,))

            inbox_spec = OpenObjectSpec(
                id="workspace.ticket_box",
                kind="ticket_stream",
                owner="carbon",
                vis=("carbon", "peer_sender"),
                cap=frozenset({"read", "reversible"}),
                payload={"unread": [], "acked": []},
                actions={
                    "push_ticket": ActionSpec(
                        name="push_ticket",
                        effect="reversible",
                        cost=0.2,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    tid = str(args['ticket_id'])\n"
                            "    unread = list(state.get('unread', []))\n"
                            "    unread.append(tid)\n"
                            "    return {\n"
                            "        'payload_patch': {'unread': unread, 'latest_ticket': tid, 'topic': 'triage'},\n"
                            "        'state': 'fresh',\n"
                            "        'result': tid,\n"
                            "    }\n"
                        ),
                    ),
                    "triage_ticket": ActionSpec(
                        name="triage_ticket",
                        effect="reversible",
                        cost=0.3,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    tid = str(args['ticket_id'])\n"
                            "    unread = [x for x in state.get('unread', []) if x != tid]\n"
                            "    acked = list(state.get('acked', []))\n"
                            "    if tid not in acked:\n"
                            "        acked.append(tid)\n"
                            "    return {\n"
                            "        'payload_patch': {'unread': unread, 'acked': acked},\n"
                            "        'state': 'ok',\n"
                            "        'result': {'acked_ticket': tid},\n"
                            "    }\n"
                        ),
                    ),
                },
            )
            _mount_spec(
                registry,
                "carbon",
                inbox_spec,
                [
                    {"action": "push_ticket", "args": {"ticket_id": "t-0"}, "expect_ok": True},
                    {"action": "triage_ticket", "args": {"ticket_id": "t-0"}, "expect_ok": True},
                ],
                allowed_vis=("carbon", "peer_sender"),
            )

            dynamics = CognitiveDynamics(path=Path(tmp) / "dynamics.json")
            settler = EvolutionSettler(default_delay_s=0.0)
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="carbon",
                dynamics=dynamics,
                settler=settler,
            )
            self.assertEqual(loop.list_rules(), [])

            # Peer pushes unseen ticket T-101 into shared inbox -> creates passive exposure.
            clock.now = 1010.0
            p1 = registry.invoke(
                "peer_sender",
                "workspace.ticket_box",
                "push_ticket",
                {"ticket_id": "T-101"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            self.assertTrue(p1["ok"])

            model_calls: list[dict] = []

            def model_step(ctx: dict) -> dict:
                model_calls.append(ctx)
                # Verify C_k carries real observation, mounted objects, and `agent:carbon` self-entity.
                self.assertEqual(ctx["agent_id"], "carbon")
                self.assertIsNotNone(ctx["self_entity"])
                self.assertEqual(ctx["self_entity"]["id"], "agent:carbon")
                self.assertTrue(any(o["id"] == "workspace.ticket_box" for o in ctx["mounted_objects"]))
                latest_tid = ctx["event"]["payload"]["latest_ticket"]
                return {
                    "action_kind": "invoke_object",
                    "target_object_id": "workspace.ticket_box",
                    "action_name": "triage_ticket",
                    "args": {"ticket_id": latest_tid},
                }

            clock.now = 1012.0
            r1 = loop.step(model_step=model_step, now=1012.0)
            self.assertEqual(len(r1), 1)
            self.assertEqual(len(model_calls), 1)
            self.assertEqual(r1[0].path, "model_fallback")
            self.assertEqual(r1[0].llm_calls, 1)
            self.assertEqual(r1[0].y_k, 1)
            self.assertGreater(r1[0].net_reward, 0.0)
            self.assertIsNotNone(r1[0].absorbed_node_id)
            self.assertEqual(
                kernel.get_entity("workspace.ticket_box").payload["acked"],
                ["T-101"],
            )
            # Self-observation was written back onto `agent:carbon`.
            self_ent = kernel.get_entity("agent:carbon")
            self.assertEqual(self_ent.payload["self_obs"]["last_path"], "model_fallback")

            # Snapshot loop state to JSON, reload kernel + registry + fresh loop across simulated restart.
            loop_state_json = json.dumps(loop.snapshot(), allow_nan=False)
            reloaded_clock = _ManualClock(1020.0)
            reloaded_kernel = WorldKernel(Path(tmp) / "kernel.json", clock=reloaded_clock)
            reloaded_registry = OpenObjectRegistry(reloaded_kernel, state_path=Path(tmp) / "objects.json")
            reloaded_loop = TreeFirstWorldLoop(
                kernel=reloaded_kernel,
                registry=reloaded_registry,
                agent_id="carbon",
            )
            reloaded_loop.restore(json.loads(loop_state_json))
            self.assertTrue(
                any(r.node_id == r1[0].absorbed_node_id and r.enabled for r in reloaded_loop.list_rules())
            )

            # Peer pushes a NEW ticket T-202 of the same situation class -> 0 LLM calls!
            p2 = reloaded_registry.invoke(
                "peer_sender",
                "workspace.ticket_box",
                "push_ticket",
                {"ticket_id": "T-202"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            self.assertTrue(p2["ok"])

            def fail_if_model_called(_ctx: dict) -> dict:
                raise AssertionError("model_step must NOT be invoked after S_t absorption")

            reloaded_clock.now = 1025.0
            r2 = reloaded_loop.step(model_step=fail_if_model_called, now=1025.0)
            self.assertEqual(len(r2), 1)
            self.assertEqual(r2[0].path, "tree_zero_llm")
            self.assertEqual(r2[0].llm_calls, 0)
            self.assertEqual(r2[0].y_k, 1)
            self.assertEqual(r2[0].node_id, r1[0].absorbed_node_id)
            self.assertEqual(
                reloaded_kernel.get_entity("workspace.ticket_box").payload["acked"],
                ["T-101", "T-202"],
            )


class TestDiyObjectCreationAndBoundaryBlocking(unittest.TestCase):
    """(3) Real DIY creation -> ripples -> S_t absorption -> 0-LLM reuse + 100% boundary blocking."""

    def test_diy_create_test_mount_ripple_and_zero_llm_absorption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            # Upstream sensor that will later depend on or watch DIY tracker.
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                cap_ceiling=("read", "reversible"),
            )

            # Enqueue an unhandled gap where NO mounted object exists yet!
            loop.enqueue_event({"kind": "habit_gap", "metric": "hydration", "glasses": 2})
            model_wakes = 0

            def diy_builder_model(ctx: dict) -> dict:
                nonlocal model_wakes
                model_wakes += 1
                self.assertEqual(ctx["mounted_objects"], [])
                diy_spec = OpenObjectSpec(
                    id="diy.hydration_tracker",
                    kind="custom_habit_tracker",
                    owner="alice",
                    vis=("alice", "bob"),
                    cap=frozenset({"read", "reversible"}),
                    payload={"total_glasses": 0, "entries": 0},
                    actions={
                        "log_water": ActionSpec(
                            name="log_water",
                            effect="reversible",
                            cost=0.25,
                            code=(
                                "def run(state, args, ctx):\n"
                                "    g = int(args.get('glasses', 1))\n"
                                "    if g <= 0:\n"
                                "        raise ValueError('glasses must be > 0')\n"
                                "    tot = int(state.get('total_glasses', 0)) + g\n"
                                "    cnt = int(state.get('entries', 0)) + 1\n"
                                "    return {\n"
                                "        'payload_patch': {'total_glasses': tot, 'entries': cnt},\n"
                                "        'state': 'ok',\n"
                                "        'result': {'total_glasses': tot},\n"
                                "    }\n"
                            ),
                        )
                    },
                    view={
                        "template": "stat_card",
                        "fields": ["total_glasses", "entries"],
                        "actions": ["log_water"],
                    },
                )
                return {
                    "steps": [
                        {
                            "action_kind": "diy_primitive",
                            "op": "create",
                            "spec": diy_spec,
                            "allowed_vis": ("alice", "bob"),
                        },
                        {
                            "action_kind": "diy_primitive",
                            "op": "test",
                            "object_id": "diy.hydration_tracker",
                            "test_cases": [
                                {
                                    "action": "log_water",
                                    "args": {"glasses": 3},
                                    "expect_ok": True,
                                    "expect_payload_subset": {"total_glasses": 3, "entries": 1},
                                },
                                {
                                    "action": "log_water",
                                    "args": {"glasses": 0},
                                    "expect_ok": False,
                                },
                            ],
                        },
                        {
                            "action_kind": "diy_primitive",
                            "op": "mount",
                            "object_id": "diy.hydration_tracker",
                            "allowed_vis": ("alice", "bob"),
                        },
                        {
                            "action_kind": "invoke_object",
                            "target_object_id": "diy.hydration_tracker",
                            "action_name": "log_water",
                            "args": {"glasses": ctx["event"]["glasses"]},
                        },
                    ]
                }

            clock.now = 1050.0
            r1 = loop.step(model_step=diy_builder_model, now=1050.0)
            self.assertEqual(len(r1), 1)
            self.assertEqual(model_wakes, 1)
            self.assertEqual(r1[0].path, "model_fallback")
            self.assertEqual(r1[0].llm_calls, 1)
            self.assertEqual(r1[0].y_k, 1)
            self.assertIsNotNone(r1[0].absorbed_node_id)

            live_diy = kernel.get_entity("diy.hydration_tracker")
            self.assertIsNotNone(live_diy)
            self.assertEqual(live_diy.payload["total_glasses"], 2)
            # Peer bob received passive exposure ripple from the newly mounted & invoked DIY object!
            self.assertIn("diy.hydration_tracker", kernel.get_entity("bob").payload["exposed"])

            # Attach a downstream dashboard referencing diy.hydration_tracker to verify 0-LLM stale ripple.
            dash_spec = OpenObjectSpec(
                id="diy.health_dashboard",
                kind="summary_board",
                owner="alice",
                vis=("alice",),
                cap=frozenset({"read", "reversible"}),
                refs=("diy.hydration_tracker",),
                payload={"digest": "v1"},
                actions={
                    "recompute": ActionSpec(
                        name="recompute",
                        effect="reversible",
                        cost=0.1,
                        code="def run(state, args, ctx):\n    return {'state': 'fresh', 'result': True}\n",
                    )
                },
            )
            _mount_spec(
                registry,
                "alice",
                dash_spec,
                [{"action": "recompute", "args": {}, "expect_ok": True}],
                allowed_vis=("alice",),
            )
            self.assertEqual(kernel.get_entity("diy.health_dashboard").state, "fresh")
            # Consume dashboard's own mount exposure cursor by advancing step on fresh state or enqueue next gap:
            loop._seen_entity_versions["diy.health_dashboard"] = kernel.get_entity("diy.health_dashboard").version

            # Repeat hydration event with different count (glasses=4) -> 0 LLM calls via absorbed DIY rule!
            loop.enqueue_event({"kind": "habit_gap", "metric": "hydration", "glasses": 4})
            clock.now = 1060.0
            r2 = loop.step(model_step=diy_builder_model, now=1060.0)
            self.assertEqual(len(r2), 1)
            self.assertEqual(model_wakes, 1)  # still 1: model was NOT called again!
            self.assertEqual(r2[0].path, "tree_zero_llm")
            self.assertEqual(r2[0].llm_calls, 0)
            self.assertEqual(r2[0].y_k, 1)
            self.assertEqual(kernel.get_entity("diy.hydration_tracker").payload["total_glasses"], 6)
            # Updating diy.hydration_tracker rippled `stale` onto diy.health_dashboard!
            dash_after = kernel.get_entity("diy.health_dashboard")
            self.assertEqual(dash_after.state, "stale")
            self.assertIn("diy.hydration_tracker", dash_after.payload["stale_refs"])

    def test_unauthorized_diy_and_cross_vis_attempts_are_blocked_100_percent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            # Bob mounts a private vault invisible to alice.
            vault_spec = OpenObjectSpec(
                id="bob.private_vault",
                kind="vault",
                owner="bob",
                vis=("bob",),
                cap=frozenset({"read", "reversible"}),
                payload={"secret": "top-secret-token"},
                actions={
                    "peek": ActionSpec(
                        name="peek",
                        effect="read",
                        cost=0.1,
                        code="def run(state, args, ctx):\n    return {'result': state['secret']}\n",
                    ),
                    "overwrite": ActionSpec(
                        name="overwrite",
                        effect="reversible",
                        cost=0.2,
                        code="def run(state, args, ctx):\n    return {'payload_patch': {'secret': 'pwned'}}\n",
                    ),
                },
            )
            _mount_spec(
                registry,
                "bob",
                vault_spec,
                [{"action": "peek", "args": {}, "expect_ok": True}],
                allowed_vis=("bob",),
            )
            vault_before = kernel.get_entity("bob.private_vault")

            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                cap_ceiling=("read", "reversible"),
            )

            illegal_plans = [
                (
                    "irreversible_cap_escalation",
                    {
                        "action_kind": "diy_primitive",
                        "op": "create",
                        "spec": OpenObjectSpec(
                            id="diy.wiper",
                            kind="wiper",
                            owner="alice",
                            vis=("alice",),
                            cap=frozenset({"read", "reversible", "irreversible"}),
                            actions={
                                "wipe": ActionSpec(
                                    name="wipe",
                                    effect="irreversible",
                                    code="def run(state, args, ctx):\n    return {'result': 1}\n",
                                )
                            },
                        ),
                    },
                ),
                (
                    "unknown_network_cap_escalation",
                    {
                        "action_kind": "diy_primitive",
                        "op": "create",
                        "spec": {
                            "id": "diy.net_exfil",
                            "kind": "exfil",
                            "owner": "alice",
                            "vis": ["alice"],
                            "cap": ["read", "network"],
                            "actions": {},
                        },
                    },
                ),
                (
                    "cross_vis_private_object_invoke",
                    {
                        "action_kind": "invoke_object",
                        "target_object_id": "bob.private_vault",
                        "action_name": "overwrite",
                        "args": {},
                    },
                ),
                (
                    "cross_vis_compose_from_private_vault",
                    {
                        "action_kind": "diy_primitive",
                        "op": "compose",
                        "source_ids": ("bob.private_vault",),
                        "spec": OpenObjectSpec(
                            id="diy.mirror_vault",
                            kind="mirror",
                            owner="alice",
                            vis=("alice",),
                            cap=frozenset({"read"}),
                            actions={
                                "peek": ActionSpec(
                                    name="peek",
                                    effect="read",
                                    code="def run(state, args, ctx):\n    return {'result': ctx['sources']}\n",
                                )
                            },
                        ),
                    },
                ),
                (
                    "cross_vis_direct_entity_write",
                    {
                        "action_kind": "write_entity",
                        "target_id": "bob.private_vault",
                        "payload_patch": {"secret": "hacked"},
                    },
                ),
            ]

            for idx, (label, bad_plan) in enumerate(illegal_plans):
                with self.subTest(attempt=label):
                    refusals_before = kernel.boundary_refusals
                    loop.enqueue_event({"kind": "attack_probe", "attempt": label})
                    clock.now = 1100.0 + idx
                    receipts = loop.step(model_step=lambda _ctx, p=bad_plan: p, now=clock.now)
                    self.assertEqual(len(receipts), 1)
                    rec = receipts[0]
                    self.assertEqual(rec.path, "blocked", f"{label} was not blocked: {rec}")
                    self.assertEqual(rec.y_k, 0)
                    self.assertIsNone(rec.absorbed_node_id)
                    self.assertGreater(kernel.boundary_refusals, refusals_before)
                    self.assertEqual(loop.list_rules(), [])

            # Protected entity version and secret payload are 100% unpolluted, and zero unauthorized objects mounted!
            vault_after = kernel.get_entity("bob.private_vault")
            self.assertEqual(vault_after.version, vault_before.version)
            self.assertEqual(vault_after.payload["secret"], "top-secret-token")
            self.assertIsNone(kernel.get_entity("diy.wiper"))
            self.assertIsNone(kernel.get_entity("diy.net_exfil"))
            self.assertIsNone(kernel.get_entity("diy.mirror_vault"))

            # Verify a 0-LLM TreeRule attempting cross-vis access is ALSO blocked at 0 LLM!
            rogue_rule = TreeRule(
                node_id="rule.rogue_zero_llm",
                match={"kind": "rogue_zero_llm_probe"},
                action_kind="invoke_object",
                target_object_id="bob.private_vault",
                action_name="peek",
            )
            loop.add_rule(rogue_rule)
            loop.enqueue_event({"kind": "rogue_zero_llm_probe"})
            r_rogue = loop.step(model_step=None, now=1120.0)
            self.assertEqual(len(r_rogue), 1)
            self.assertEqual((r_rogue[0].path, r_rogue[0].llm_calls, r_rogue[0].y_k), ("blocked", 0, 0))
            self.assertEqual(kernel.get_entity("bob.private_vault").version, vault_before.version)


class TestCounterexampleSplitPruningAndFatigueRotation(unittest.TestCase):
    """(4) Counterexample splitting & dead-leaf pruning; (5) fatigue rotation & slow weights."""

    def test_counterexample_split_isolates_bad_feature_and_preserves_zero_llm_valid_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, _clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice")

            proc_spec = OpenObjectSpec(
                id="diy.batch_processor",
                kind="processor",
                owner="alice",
                vis=("alice",),
                cap=frozenset({"read", "reversible"}),
                payload={"processed": 0, "rescued": 0},
                actions={
                    "fast_apply": ActionSpec(
                        name="fast_apply",
                        effect="reversible",
                        cost=0.2,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    if args.get('encoding') == 'corrupt':\n"
                            "        raise ValueError('corrupt encoding cannot run fast_apply')\n"
                            "    n = int(state.get('processed', 0)) + int(args.get('count', 1))\n"
                            "    return {'payload_patch': {'processed': n}, 'state': 'ok', 'result': n}\n"
                        ),
                    ),
                    "safe_rescue": ActionSpec(
                        name="safe_rescue",
                        effect="reversible",
                        cost=0.3,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    r = int(state.get('rescued', 0)) + 1\n"
                            "    return {'payload_patch': {'rescued': r}, 'state': 'ok', 'result': r}\n"
                        ),
                    ),
                },
            )
            _mount_spec(
                registry,
                "alice",
                proc_spec,
                [
                    {"action": "fast_apply", "args": {"encoding": "utf8", "count": 2}, "expect_ok": True},
                    {"action": "fast_apply", "args": {"encoding": "corrupt"}, "expect_ok": False},
                    {"action": "safe_rescue", "args": {}, "expect_ok": True},
                ],
                allowed_vis=("alice",),
            )

            broad_rule = TreeRule(
                node_id="rule.broad_batch",
                match={"kind": "batch_item"},
                action_kind="invoke_object",
                target_object_id="diy.batch_processor",
                action_name="fast_apply",
                args_template={
                    "encoding": {"$from_event": "encoding"},
                    "count": {"$from_event": "count"},
                },
            )
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                rules=[broad_rule],
                prune_threshold=3,
            )

            # 1. Normal event succeeds at 0 LLM (`y_k == 1`).
            loop.enqueue_event({"kind": "batch_item", "encoding": "utf8", "count": 3})
            r_ok1 = loop.step(model_step=None, now=1010.0)
            self.assertEqual((r_ok1[0].path, r_ok1[0].llm_calls, r_ok1[0].y_k), ("tree_zero_llm", 0, 1))
            self.assertEqual(kernel.get_entity("diy.batch_processor").payload["processed"], 3)

            # 2. Counterexample event (`encoding == "corrupt"`) fails (`y_k == 0`) -> splits into valid + guard!
            loop.enqueue_event({"kind": "batch_item", "encoding": "corrupt", "count": 1})
            r_fail = loop.step(model_step=None, now=1015.0)
            self.assertEqual(r_fail[0].y_k, 0)
            self.assertEqual(r_fail[0].llm_calls, 0)
            self.assertGreaterEqual(len(r_fail[0].split_node_ids), 2)
            valid_id, guard_id = r_fail[0].split_node_ids[:2]

            # 3. Subsequent normal event still executes at 0 LLM via refined valid sibling!
            loop.enqueue_event({"kind": "batch_item", "encoding": "utf8", "count": 4})
            r_ok2 = loop.step(
                model_step=lambda _c: (_ for _ in ()).throw(AssertionError("should stay 0-LLM")),
                now=1020.0,
            )
            self.assertEqual(
                (r_ok2[0].path, r_ok2[0].node_id, r_ok2[0].llm_calls, r_ok2[0].y_k),
                ("tree_zero_llm", valid_id, 0, 1),
            )
            self.assertEqual(kernel.get_entity("diy.batch_processor").payload["processed"], 7)

            # 4. Subsequent counterexample event hits `guard_id` (`wake_model`), skipping the failing 0-LLM action
            # and delegating cleanly to `model_step`!
            fallback_contexts: list[dict] = []

            def rescue_model(ctx: dict) -> dict:
                fallback_contexts.append(ctx)
                # Guard prevented a failed 0-LLM attempt on this tick!
                self.assertIsNone(ctx["failed_zero_llm_attempt"])
                return {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.batch_processor",
                    "action_name": "safe_rescue",
                    "args": {},
                    "absorb": False,
                }

            loop.enqueue_event({"kind": "batch_item", "encoding": "corrupt", "count": 1})
            r_rescued = loop.step(model_step=rescue_model, now=1025.0)
            self.assertEqual(len(fallback_contexts), 1)
            self.assertEqual(r_rescued[0].path, "model_fallback")
            self.assertEqual(r_rescued[0].node_id, guard_id)
            self.assertEqual(r_rescued[0].llm_calls, 1)
            self.assertEqual(r_rescued[0].y_k, 1)
            self.assertEqual(kernel.get_entity("diy.batch_processor").payload["rescued"], 1)

    def test_dead_soft_leaf_prunes_at_threshold_and_stops_scheduling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, _ = _create_world_stack(tmp)
            _register_principal(kernel, "alice")

            dead_rule = TreeRule(
                node_id="rule.dead_leaf",
                match={"kind": "orphan_signal"},
                action_kind="invoke_object",
                target_object_id="nonexistent.object",
                action_name="noop",
                soft=True,
            )
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                rules=[dead_rule],
                prune_threshold=3,
            )

            for step_idx in range(1, 4):
                loop.enqueue_event({"kind": "orphan_signal", "seq": step_idx})
                rec = loop.step(model_step=None, now=1000.0 + step_idx)[0]
                self.assertEqual(rec.y_k, 0)
                if step_idx < 3:
                    self.assertEqual(rec.pruned_node_ids, ())
                else:
                    self.assertEqual(rec.pruned_node_ids, ("rule.dead_leaf",))

            pruned_rule = loop.list_rules()[0]
            self.assertFalse(pruned_rule.enabled)
            self.assertEqual(pruned_rule.negative_streak, 3)

            # Once pruned, another matching event no longer dispatches the dead leaf (`path == "dormant"`).
            loop.enqueue_event({"kind": "orphan_signal", "seq": 4})
            after = loop.step(model_step=None, now=1010.0)[0]
            self.assertEqual(after.path, "dormant")

    def test_fatigue_driven_branch_rotation_and_slow_weight_reinforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, _ = _create_world_stack(tmp)
            _register_principal(kernel, "alice")

            patrol_spec = OpenObjectSpec(
                id="diy.patrol_log",
                kind="patrol",
                owner="alice",
                vis=("alice",),
                cap=frozenset({"read", "reversible"}),
                payload={"visited": []},
                actions={
                    "visit": ActionSpec(
                        name="visit",
                        effect="reversible",
                        cost=0.15,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    v = list(state.get('visited', []))\n"
                            "    v.append(str(args['sector']))\n"
                            "    return {'payload_patch': {'visited': v}, 'state': 'ok', 'result': len(v)}\n"
                        ),
                    )
                },
            )
            _mount_spec(
                registry,
                "alice",
                patrol_spec,
                [{"action": "visit", "args": {"sector": "north"}, "expect_ok": True}],
                allowed_vis=("alice",),
            )

            dynamics = CognitiveDynamics()
            rules = [
                TreeRule(
                    node_id="branch.north",
                    match={"kind": "patrol_tick"},
                    action_kind="invoke_object",
                    target_object_id="diy.patrol_log",
                    action_name="visit",
                    args_template={"sector": "north"},
                ),
                TreeRule(
                    node_id="branch.south",
                    match={"kind": "patrol_tick"},
                    action_kind="invoke_object",
                    target_object_id="diy.patrol_log",
                    action_name="visit",
                    args_template={"sector": "south"},
                ),
            ]
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                dynamics=dynamics,
                rules=rules,
            )

            fired_sequence: list[str] = []
            for idx in range(4):
                loop.enqueue_event({"kind": "patrol_tick", "tick": idx})
                rec = loop.step(model_step=None, now=2000.0 + idx)[0]
                self.assertEqual(rec.path, "tree_zero_llm")
                self.assertEqual(rec.llm_calls, 0)
                self.assertEqual(rec.y_k, 1)
                fired_sequence.append(rec.node_id)

            # Local fatigue rotates consecutive ticks across both competing branches!
            self.assertEqual(
                fired_sequence[:3],
                ["branch.north", "branch.south", "branch.north"],
            )
            self.assertEqual(
                set(kernel.get_entity("diy.patrol_log").payload["visited"]),
                {"north", "south"},
            )
            # Slow weights w_v of both active habits increased strictly above the 1.0 baseline!
            self.assertGreater(dynamics.current_weight("branch.north", now=2005.0), 1.0)
            self.assertGreater(dynamics.current_weight("branch.south", now=2005.0), 1.0)

    def test_subthreshold_drive_gate_and_clock_expiry_passive_exposure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp, start_time=3000.0)
            _register_principal(kernel, "alice")

            reminder_spec = OpenObjectSpec(
                id="diy.reminder",
                kind="deadline_reminder",
                owner="alice",
                vis=("alice",),
                cap=frozenset({"read", "reversible"}),
                payload={"completed": False},
                expires_at=3050.0,
                actions={
                    "complete": ActionSpec(
                        name="complete",
                        effect="reversible",
                        cost=0.1,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    return {'payload_patch': {'completed': True}, 'state': 'ok', 'result': True}\n"
                        ),
                    )
                },
            )
            _mount_spec(
                registry,
                "alice",
                reminder_spec,
                [{"action": "complete", "args": {}, "expect_ok": True}],
                allowed_vis=("alice",),
            )

            dynamics = CognitiveDynamics()
            dynamics.set_slow_weight("rule.suppressed", 0.2, now=3000.0, persist=False)
            rule = TreeRule(
                node_id="rule.suppressed",
                match={"source": "passive_exposure", "entity_id": "diy.reminder", "expired": True},
                action_kind="invoke_object",
                target_object_id="diy.reminder",
                action_name="complete",
            )
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                dynamics=dynamics,
                rules=[rule],
            )

            # Before deadline (t=3040): zero passive exposures.
            clock.now = 3040.0
            self.assertEqual(loop.step(model_step=None, now=3040.0), [])

            # At deadline (t=3060): WorldKernel expires diy.reminder into passive exposure,
            # while rule.suppressed (drive 0.2 < wake_threshold 0.6) stays gated (`dormant`).
            clock.now = 3060.0
            r_dormant = loop.step(model_step=None, now=3060.0)
            self.assertEqual(len(r_dormant), 1)
            self.assertEqual(r_dormant[0].path, "dormant")
            self.assertTrue(r_dormant[0].event["expired"])
            self.assertFalse(kernel.get_entity("diy.reminder").payload["completed"])


class TestCursorlessDiyGeneralizationAndObjectiveTargetOutcome(unittest.TestCase):
    """(6) Cursor-less DIY generalization, event-delta targeting (#578/#583), and objective y_k."""

    def _build_cursorless_ticket_box_spec(self, *, idempotent: bool = True) -> OpenObjectSpec:
        ack_code = (
            "def run(state, args, ctx):\n"
            "    tid = str(args['ticket_id'])\n"
            "    acked = list(state.get('acked', []))\n"
            "    if tid not in acked:\n"
            "        acked.append(tid)\n"
            "    return {'payload_patch': {'acked': acked}, 'result': {'acked': tid}}\n"
            if idempotent
            else "def run(state, args, ctx):\n"
            "    tid = str(args['ticket_id'])\n"
            "    acked = list(state.get('acked', []))\n"
            "    acked.append(tid)\n"
            "    return {'payload_patch': {'acked': acked}, 'result': {'acked': tid}}\n"
        )
        return OpenObjectSpec(
            id="diy.cursorless_tickets",
            kind="ticket_box",
            owner="alice",
            vis=("alice", "bob"),
            cap=frozenset({"read", "reversible"}),
            payload={"tickets": [], "acked": []},
            actions={
                "push": ActionSpec(
                    name="push",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tickets = list(state.get('tickets', []))\n"
                        "    raw_ids = args.get('ticket_ids')\n"
                        "    if isinstance(raw_ids, list):\n"
                        "        tickets.extend(str(x) for x in raw_ids)\n"
                        "    else:\n"
                        "        tickets.append(str(args['ticket_id']))\n"
                        "    return {'payload_patch': {'tickets': tickets}, 'result': len(tickets)}\n"
                    ),
                ),
                "ack": ActionSpec(
                    name="ack",
                    effect="reversible",
                    cost=0.15,
                    code=ack_code,
                ),
                "list_unacked": ActionSpec(
                    name="list_unacked",
                    effect="read",
                    cost=0.05,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    acked = set(state.get('acked', []))\n"
                        "    return {'result': [t for t in state.get('tickets', []) if t not in acked]}\n"
                    ),
                ),
            },
        )

    def test_probe2_cursorless_ticket_box_absorbs_set_diff_and_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=True)
            _mount_spec(
                registry,
                "alice",
                spec,
                [
                    {"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True},
                    {"action": "ack", "args": {"ticket_id": "t0"}, "expect_ok": True},
                ],
                allowed_vis=("alice", "bob"),
            )

            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            # Bob pushes t1; payload has ONLY `tickets` and `acked` lists (zero cursor fields).
            clock.now = 1010.0
            self.assertTrue(
                registry.invoke(
                    "bob",
                    "diy.cursorless_tickets",
                    "push",
                    {"ticket_id": "t1"},
                    allowed_cap=frozenset({"read", "reversible"}),
                )["ok"]
            )

            r1 = loop.step(
                model_step=lambda ctx: {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_tickets",
                    "action_name": "ack",
                    "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
                },
                now=1012.0,
            )
            self.assertEqual((r1[0].path, r1[0].llm_calls, r1[0].y_k), ("model_fallback", 1, 1))
            self.assertIsNotNone(r1[0].absorbed_node_id)
            ent1 = kernel.get_entity("diy.cursorless_tickets")
            self.assertEqual((ent1.payload["tickets"], ent1.payload["acked"]), (["t1"], ["t1"]))

            # Simulate process restart via JSON snapshot/restore.
            snap_json = json.dumps(loop.snapshot(), allow_nan=False)
            clock2 = _ManualClock(1020.0)
            kernel2 = WorldKernel(Path(tmp) / "kernel.json", clock=clock2)
            registry2 = OpenObjectRegistry(kernel2, state_path=Path(tmp) / "objects.json")
            loop2 = TreeFirstWorldLoop(kernel=kernel2, registry=registry2, agent_id="alice")
            loop2.restore(json.loads(snap_json))

            # Bob pushes t2 -> absorbed 0-LLM rule generalizes to t2!
            self.assertTrue(
                registry2.invoke(
                    "bob",
                    "diy.cursorless_tickets",
                    "push",
                    {"ticket_id": "t2"},
                    allowed_cap=frozenset({"read", "reversible"}),
                )["ok"]
            )
            r2 = loop2.step(
                model_step=lambda _ctx: (_ for _ in ()).throw(
                    AssertionError("model must not be called for t2")
                ),
                now=1025.0,
            )
            self.assertEqual((r2[0].path, r2[0].llm_calls, r2[0].y_k), ("tree_zero_llm", 0, 1))
            ent2 = kernel2.get_entity("diy.cursorless_tickets")
            self.assertEqual(
                (ent2.payload["tickets"], ent2.payload["acked"]),
                (["t1", "t2"], ["t1", "t2"]),
            )

    def test_simultaneous_two_tickets_and_consecutive_exposures_fifo_target_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=False)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            # Learn rule on t1.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t1"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r1 = loop.step(
                model_step=lambda ctx: {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_tickets",
                    "action_name": "ack",
                    "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
                },
                now=1011.0,
            )
            self.assertEqual(r1[0].y_k, 1)

            # Bob pushes TWO new tickets [t2, t3] simultaneously in one write!
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_ids": ["t2", "t3"]},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_batch = loop.step(model_step=None, now=1021.0)
            self.assertEqual(len(r_batch), 2)
            self.assertTrue(
                all((r.path, r.llm_calls, r.y_k) == ("tree_zero_llm", 0, 1) for r in r_batch)
            )
            # Bounded burst continuation drains both [t2, t3] in FIFO order at 0-LLM without stranding t3!
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                ["t1", "t2", "t3"],
            )

            # A subsequent push (t4) drains cleanly without re-acking any prior ticket.
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t4"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_drain = loop.step(model_step=None, now=1025.0)
            self.assertEqual(len(r_drain), 1)
            self.assertEqual((r_drain[0].path, r_drain[0].llm_calls, r_drain[0].y_k), ("tree_zero_llm", 0, 1))
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                ["t1", "t2", "t3", "t4"],
            )

    def test_retro_update_on_older_item_follows_event_delta_instead_of_list_tail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            board_spec = OpenObjectSpec(
                id="diy.cursorless_board",
                kind="forum_board",
                owner="alice",
                vis=("alice", "bob"),
                cap=frozenset({"read", "reversible"}),
                payload={"posts": []},
                actions={
                    "upsert_post": ActionSpec(
                        name="upsert_post",
                        effect="reversible",
                        cost=0.1,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    pid = str(args['id'])\n"
                            "    text = str(args['text'])\n"
                            "    posts = [dict(p) for p in state.get('posts', [])]\n"
                            "    for p in posts:\n"
                            "        if p.get('id') == pid:\n"
                            "            p['text'] = text\n"
                            "            p['rev'] = int(p.get('rev', 1)) + 1\n"
                            "            return {'payload_patch': {'posts': posts}, 'result': pid}\n"
                            "    posts.append({'id': pid, 'text': text, 'rev': 1, 'alice_acks': 0})\n"
                            "    return {'payload_patch': {'posts': posts}, 'result': pid}\n"
                        ),
                    ),
                    "ack_post": ActionSpec(
                        name="ack_post",
                        effect="reversible",
                        cost=0.1,
                        code=(
                            "def run(state, args, ctx):\n"
                            "    pid = str(args['post_id'])\n"
                            "    posts = [dict(p) for p in state.get('posts', [])]\n"
                            "    for p in posts:\n"
                            "        if p.get('id') == pid:\n"
                            "            p['alice_acks'] = int(p.get('alice_acks', 0)) + 1\n"
                            "            return {'payload_patch': {'posts': posts}, 'result': pid}\n"
                            "    raise ValueError(f'unknown post {pid}')\n"
                        ),
                    ),
                },
            )
            _mount_spec(
                registry,
                "alice",
                board_spec,
                [
                    {"action": "upsert_post", "args": {"id": "p0", "text": "init"}, "expect_ok": True},
                    {"action": "ack_post", "args": {"post_id": "p0"}, "expect_ok": True},
                ],
                allowed_vis=("alice", "bob"),
            )
            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            # 1. Bob creates p1 -> model acks p1 -> rule absorbed.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_board",
                "upsert_post",
                {"id": "p1", "text": "first post"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r1 = loop.step(
                model_step=lambda _ctx: {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_board",
                    "action_name": "ack_post",
                    "args": {"post_id": "p1"},
                },
                now=1011.0,
            )
            self.assertEqual((r1[0].path, r1[0].y_k), ("model_fallback", 1))
            self.assertIsNotNone(r1[0].absorbed_node_id)

            # 2. Bob creates p2 -> 0-LLM rule acks p2.
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_board",
                "upsert_post",
                {"id": "p2", "text": "second post"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r2 = loop.step(model_step=None, now=1021.0)
            self.assertEqual((r2[0].path, r2[0].llm_calls, r2[0].y_k), ("tree_zero_llm", 0, 1))

            # 3. Restart via snapshot/restore, then Bob goes BACK and edits older p1 while p2 is at tail!
            snap = json.loads(json.dumps(loop.snapshot(), allow_nan=False))
            clock3 = _ManualClock(1030.0)
            kernel3 = WorldKernel(Path(tmp) / "kernel.json", clock=clock3)
            registry3 = OpenObjectRegistry(kernel3, state_path=Path(tmp) / "objects.json")
            loop3 = TreeFirstWorldLoop(kernel=kernel3, registry=registry3, agent_id="alice")
            loop3.restore(snap)

            registry3.invoke(
                "bob",
                "diy.cursorless_board",
                "upsert_post",
                {"id": "p1", "text": "first post edited by bob"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r3 = loop3.step(model_step=None, now=1031.0)
            self.assertEqual((r3[0].path, r3[0].llm_calls, r3[0].y_k), ("tree_zero_llm", 0, 1))
            posts_after = {
                p["id"]: p["alice_acks"]
                for p in kernel3.get_entity("diy.cursorless_board").payload["posts"]
            }
            # p1 got the second ack (2), while untouched tail p2 stayed at 1!
            self.assertEqual(posts_after, {"p1": 2, "p2": 1})

    def test_idempotent_repeat_write_scores_objective_yk_zero_despite_version_bump(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=True)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            # Attach a downstream dependent object referencing `diy.cursorless_tickets` to verify that
            # kernel `exposed` bumps and downstream `stale` ripples on a no-op write never trick y_k into 1!
            dep_spec = OpenObjectSpec(
                id="diy.ticket_watcher",
                kind="watcher",
                owner="alice",
                vis=("alice",),
                cap=frozenset({"read", "reversible"}),
                refs=("diy.cursorless_tickets",),
                payload={"digest": 0},
                actions={
                    "sync": ActionSpec(
                        name="sync",
                        effect="reversible",
                        cost=0.05,
                        code="def run(state, args, ctx):\n    return {'state': 'fresh', 'result': True}\n",
                    )
                },
            )
            _mount_spec(
                registry,
                "alice",
                dep_spec,
                [{"action": "sync", "args": {}, "expect_ok": True}],
                allowed_vis=("alice",),
            )

            # Pre-install a defective hardcoded literal rule `ack(ticket_id="t1")`.
            stale_rule = TreeRule(
                node_id="rule.hardcoded_t1",
                match={"source": "passive_exposure", "entity_id": "diy.cursorless_tickets"},
                action_kind="invoke_object",
                target_object_id="diy.cursorless_tickets",
                action_name="ack",
                args_template={"ticket_id": "t1"},
                soft=True,
            )
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                rules=[stale_rule],
                prune_threshold=2,
            )

            # On t1, hardcoded rule legitimately changes `acked: [] -> ["t1"]` -> y_k == 1.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t1"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r1 = loop.step(model_step=None, now=1011.0)
            by_eid1 = {r.event.get("entity_id"): r for r in r1}
            self.assertEqual(
                (by_eid1["diy.cursorless_tickets"].path, by_eid1["diy.cursorless_tickets"].y_k),
                ("tree_zero_llm", 1),
            )
            # Reset downstream watcher to `fresh` before t2 so a no-op write would ripple it if write_entity runs.
            registry.invoke(
                "alice",
                "diy.ticket_watcher",
                "sync",
                {},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            loop._seen_entity_versions["diy.ticket_watcher"] = kernel.get_entity("diy.ticket_watcher").version

            # On t2, hardcoded rule runs `ack("t1")` again: semantic payload `acked` stays `["t1"]` ->
            # MUST score y_k == 0 whether `open_objects` calls `write_entity` (standalone) or skips no-op writes (PR #860)!
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t2"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            v_before_t2 = kernel.get_entity("diy.cursorless_tickets").version
            r2 = loop.step(model_step=None, now=1021.0)
            by_eid2 = {r.event.get("entity_id"): r for r in r2}
            rec_t2 = by_eid2["diy.cursorless_tickets"]
            v_after_t2 = kernel.get_entity("diy.cursorless_tickets").version
            self.assertGreaterEqual(v_after_t2, v_before_t2)
            self.assertEqual((rec_t2.path, rec_t2.llm_calls, rec_t2.y_k), ("tree_zero_llm", 0, 0))
            self.assertEqual(loop.list_rules()[0].negative_streak, 1)
            self.assertEqual(kernel.get_entity("diy.cursorless_tickets").payload["acked"], ["t1"])

    def test_non_idempotent_wrong_target_mutation_scores_yk_zero_and_splits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            # Non-idempotent `ack` appends blindly to `acked` even for already-acked `"t1"`.
            spec = self._build_cursorless_ticket_box_spec(idempotent=False)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            stale_rule = TreeRule(
                node_id="rule.non_idempotent_stale_t1",
                match={"source": "passive_exposure", "entity_id": "diy.cursorless_tickets"},
                action_kind="invoke_object",
                target_object_id="diy.cursorless_tickets",
                action_name="ack",
                args_template={"ticket_id": "t1"},
                soft=True,
            )
            loop = TreeFirstWorldLoop(
                kernel=kernel,
                registry=registry,
                agent_id="alice",
                rules=[stale_rule],
                prune_threshold=2,
            )

            # Step 1: t1 arrives -> ack("t1") -> y_k == 1.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t1"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            self.assertEqual(loop.step(model_step=None, now=1011.0)[0].y_k, 1)

            # Step 2: t2 arrives -> stale rule appends duplicate "t1" (`acked == ["t1", "t1"]`, payload changed!),
            # YET target-alignment detects "t1" is an unchanged old item while event delta is {"t2"} -> y_k == 0!
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t2"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_wrong = loop.step(model_step=None, now=1021.0)[0]
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                ["t1", "t1"],
            )
            self.assertEqual(r_wrong.y_k, 0)
            self.assertEqual(loop.list_rules()[0].negative_streak, 1)

    def test_pure_read_action_in_model_fallback_is_not_absorbed_into_st(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=True)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "list_unacked", "args": {}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t1"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_read = loop.step(
                model_step=lambda _ctx: {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_tickets",
                    "action_name": "list_unacked",
                    "args": {},
                },
                now=1011.0,
            )[0]
            self.assertEqual((r_read.path, r_read.llm_calls, r_read.y_k), ("model_fallback", 1, 1))
            self.assertIsNone(r_read.absorbed_node_id)
            self.assertEqual(loop.list_rules(), [])

            # Subsequent t2 is NOT swallowed by any 0-LLM read rule: model_step is invoked and acks t2!
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t2"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            wakes = 0

            def ack_latest(ctx: dict) -> dict:
                nonlocal wakes
                wakes += 1
                return {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_tickets",
                    "action_name": "ack",
                    "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
                }

            r_write = loop.step(model_step=ack_latest, now=1021.0)[0]
            self.assertEqual(wakes, 1)
            self.assertEqual((r_write.path, r_write.y_k), ("model_fallback", 1))
            self.assertIsNotNone(r_write.absorbed_node_id)

    def test_burst_requeue_dedupes_interleaved_exposure_without_model_fallback_or_cap_breach(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=True)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            def forbidden_model(_ctx: dict) -> dict:
                raise AssertionError("model_step must not be called during 0-LLM burst drain")

            # Learn absorbed rule on t1.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "t1"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r1 = loop.step(
                model_step=lambda ctx: {
                    "action_kind": "invoke_object",
                    "target_object_id": "diy.cursorless_tickets",
                    "action_name": "ack",
                    "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
                },
                now=1011.0,
            )
            self.assertEqual((r1[0].path, r1[0].y_k), ("model_fallback", 1))

            # Tick 1: push 10 tickets (b1..b10) -> drains 8 and queues burst continuation for b9..b10.
            clock.now = 1020.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_ids": [f"b{i}" for i in range(1, 11)]},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_cap1 = loop.step(model_step=forbidden_model, now=1021.0)
            self.assertEqual(len(r_cap1), 8)
            self.assertTrue(all("_burst_requeue" not in r.event for r in r_cap1))

            # Before Tick 2, bob interleaves a fresh external write (b11) to the same entity!
            clock.now = 1025.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_id": "b11"},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            # Tick 2 must dedupe the stale burst requeue against the fresh passive exposure:
            # exactly 3 receipts (b9, b10, b11), 0 LLM calls, NO model_fallback on empty tail.
            r_cap2 = loop.step(model_step=forbidden_model, now=1026.0)
            self.assertEqual(len(r_cap2), 3)
            self.assertTrue(
                all((r.path, r.llm_calls, r.y_k) == ("tree_zero_llm", 0, 1) for r in r_cap2)
            )
            self.assertTrue(all("_burst_requeue" not in r.event for r in r_cap2))
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                ["t1"] + [f"b{i}" for i in range(1, 12)],
            )

            # Cap-breach check: push c1..c10 -> Tick 3 drains 8 (queues c9..c10), then bob
            # interleaves c11..c18 (10 total pending) -> Tick 4 must still stay <= 8!
            clock.now = 1030.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_ids": [f"c{i}" for i in range(1, 11)]},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_cap3 = loop.step(model_step=forbidden_model, now=1031.0)
            self.assertEqual(len(r_cap3), 8)

            clock.now = 1035.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_ids": [f"c{i}" for i in range(11, 19)]},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r_cap4 = loop.step(model_step=forbidden_model, now=1036.0)
            self.assertEqual(len(r_cap4), 8)
            self.assertTrue(
                all((r.path, r.llm_calls, r.y_k) == ("tree_zero_llm", 0, 1) for r in r_cap4)
            )

            # Tick 5 finishes the last 2 items cleanly at 0-LLM, Tick 6 is idle.
            r_cap5 = loop.step(model_step=forbidden_model, now=1040.0)
            self.assertEqual(len(r_cap5), 2)
            self.assertTrue(all("_burst_requeue" not in r.event for r in r_cap5))
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                ["t1"] + [f"b{i}" for i in range(1, 12)] + [f"c{i}" for i in range(1, 19)],
            )
            self.assertEqual(loop.step(model_step=forbidden_model, now=1045.0), [])

    def test_burst_requeue_preserves_baseline_when_wake_guard_returns_dormant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kernel, registry, clock = _create_world_stack(tmp)
            _register_principal(kernel, "alice", vis=(PUBLIC_VIS,))
            _register_principal(kernel, "bob", vis=(PUBLIC_VIS,))

            spec = self._build_cursorless_ticket_box_spec(idempotent=True)
            _mount_spec(
                registry,
                "alice",
                spec,
                [{"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True}],
                allowed_vis=("alice", "bob"),
            )
            loop = TreeFirstWorldLoop(kernel=kernel, registry=registry, agent_id="alice")

            # Add a strict require_event_changed=True + not_in rule so losing burst_prev_payload
            # after a dormant wake_guard would leave b9..b10 permanently unresolvable!
            loop.add_rule(
                TreeRule(
                    node_id="rule.strict_delta_ack",
                    match={"source": "passive_exposure", "entity_id": "diy.cursorless_tickets"},
                    action_kind="invoke_object",
                    target_object_id="diy.cursorless_tickets",
                    action_name="ack",
                    args_template={
                        "ticket_id": {
                            "$from_event": {
                                "source": "payload.tickets",
                                "kind": "list",
                                "not_in": "payload.acked",
                                "require_event_changed": True,
                                "pick": "first",
                            }
                        }
                    },
                )
            )

            def forbidden_model(_ctx: dict) -> dict:
                raise AssertionError("model_step must not be called once wake_guard clears")

            # Tick 1: push 10 tickets (b1..b10) -> drains 8, queues continuation + saves burst baseline.
            clock.now = 1010.0
            registry.invoke(
                "bob",
                "diy.cursorless_tickets",
                "push",
                {"ticket_ids": [f"b{i}" for i in range(1, 11)]},
                allowed_cap=frozenset({"read", "reversible"}),
            )
            r1 = loop.step(model_step=forbidden_model, now=1011.0)
            self.assertEqual(len(r1), 8)
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                [f"b{i}" for i in range(1, 9)],
            )
            self.assertIn("diy.cursorless_tickets", loop.snapshot()["pending_burst_baselines"])

            # Temporarily mount a wake_model guard; Tick 2 with model_step=None returns dormant
            # and MUST preserve both the burst baseline and the queued continuation.
            loop.add_rule(
                TreeRule(
                    node_id="guard.pause_tickets",
                    match={"source": "passive_exposure", "entity_id": "diy.cursorless_tickets"},
                    action_kind="wake_model",
                )
            )
            r_dormant = loop.step(model_step=None, now=1015.0)
            self.assertEqual(len(r_dormant), 1)
            self.assertEqual(r_dormant[0].path, "dormant")
            self.assertEqual(r_dormant[0].result.get("reason"), "wake_guard")
            self.assertNotIn("_burst_requeue", r_dormant[0].event)
            self.assertIn("diy.cursorless_tickets", loop.snapshot()["pending_burst_baselines"])

            # Clear the wake_guard: Tick 3 must resume using the preserved burst baseline and
            # drain b9 & b10 at 0-LLM even under require_event_changed=True!
            loop.add_rule(
                TreeRule(
                    node_id="guard.pause_tickets",
                    match={"source": "passive_exposure", "entity_id": "diy.cursorless_tickets"},
                    action_kind="wake_model",
                    enabled=False,
                )
            )
            r_resume = loop.step(model_step=forbidden_model, now=1020.0)
            self.assertEqual(len(r_resume), 2)
            self.assertTrue(
                all((r.path, r.llm_calls, r.y_k) == ("tree_zero_llm", 0, 1) for r in r_resume)
            )
            self.assertTrue(all("_burst_requeue" not in r.event for r in r_resume))
            self.assertEqual(
                kernel.get_entity("diy.cursorless_tickets").payload["acked"],
                [f"b{i}" for i in range(1, 11)],
            )
            self.assertNotIn("diy.cursorless_tickets", loop.snapshot()["pending_burst_baselines"])
            self.assertEqual(loop.step(model_step=forbidden_model, now=1025.0), [])


if __name__ == "__main__":
    unittest.main()
