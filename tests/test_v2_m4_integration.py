"""Zero-stub end-to-end integration tests for Ghost Bot v2 Milestone 4 (M4A + M4B + M4C).

Exercises all three real Milestone 4 slices together over the real Milestone 1 `WorldKernel`
and `OpenObjectRegistry` with ZERO injected fakes or test doubles for seeds or loop:

1. Zero-arg `WorldV2Runtime` boot auto-wiring real `bootstrap_personal_world` (M4A) and
   real `TreeFirstWorldLoop` (M4B): all 5 `seed.*@alice` objects mounted, public self-entity
   `id == owner == "alice"`, automatic `now` injection for `web_feed.ingest_item(ttl_s=...)`
   and `calendar.schedule_commitment`, clock expiry propagation, and persistent
   `left_unmounted` state across restarts.
2. Real `TreeFirstWorldLoop` over real M4A seeds + M4C runtime across ticks:
   unmet demand -> model-step DIY `create -> test -> mount -> invoke` hot-mount and `S_t`
   absorption -> 0-LLM execution (`llm_calls == 0`) -> `snapshot` + process restart preserves
   entities, mounted objects, and absorbed rules at 0-LLM -> 100% boundary refusal on
   unauthorized DIY capability escalation and cross-`vis` access; plus fresh `now` injection
   for absorbed time-sensitive seed actions.
3. 5-atomic-basis orthogonal ablation matrix (`run_zero_llm_atomic_basis_check`) with
   `total_llm_calls == 0`: full 5/5 pass and strict 5x5 diagonal-only ablation failure.
4. Multi-agent shared-world (`alice` + `bob` + read-only onlooker `carol`) on one `root_dir`:
   public ripple visibility, private isolation, and zero spurious `boundary_refusals` when
   a read-only onlooker boots (`withheld` seeds & self-entity) while writes remain refused.
5. Live `Life` wiring (`life.world_v2`, `hooks["action:world_v2"]`, `hooks["tick:world_v2"]`,
   strict `session._LIFE_TOOL_METADATA["world_v2"]` schema, and `sessions/chats.db`
   structured history continuity).
"""

from __future__ import annotations

import gc
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.open_objects import ActionSpec, OpenObjectSpec
from harness_agent.places.seed_objects import SEED_OBJECT_IDS, seed_object_id
from harness_agent.runtime import world_runtime
from harness_agent.runtime.world_loop import (
    AtomicBasisFlags,
    TreeFirstWorldLoop,
    run_zero_llm_atomic_basis_check,
)
from harness_agent.runtime.world_runtime import (
    KERNEL_STATE_FILENAME,
    LOOP_STATE_FILENAME,
    OBJECTS_STATE_FILENAME,
    TOOL_OPS,
    WORLD_V2_STATE_DIR,
    WorldV2Runtime,
)


class _ManualClock:
    def __init__(self, start: float = 10_000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class _M4IntegrationBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="harness_m4_e2e_")
        self.root = Path(self._tmp)
        world_runtime._SHARED.clear()

    def tearDown(self) -> None:
        world_runtime._SHARED.clear()
        gc.collect()

        def _onerror(fn, p, _exc):
            try:
                os.chmod(p, stat.S_IWRITE)
                fn(p)
            except OSError:
                pass

        for _ in range(6):
            try:
                shutil.rmtree(self._tmp, onerror=_onerror)
                break
            except OSError:
                gc.collect()
                time.sleep(0.05)

    @staticmethod
    def simulate_restart() -> None:
        """Drop in-process shared instances so the next runtime reloads strictly from disk."""
        world_runtime._SHARED.clear()


class TestV2M4ZeroStubIntegration(_M4IntegrationBase):
    def test_zero_arg_boot_seeds_now_injection_expiry_and_unmount_persistence(self) -> None:
        clock = _ManualClock(10_000.0)
        space = self.root / "alice_world"
        rt = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)

        # Auto-wired real M4A bootstrap + real M4B loop + real M1 kernel/registry.
        self.assertIsInstance(rt.loop, TreeFirstWorldLoop)
        self.assertIsNotNone(rt.bootstrap_receipt)
        expected_ids = [seed_object_id(name, "alice") for name in SEED_OBJECT_IDS]
        self.assertEqual(rt.bootstrap_receipt["mounted"], expected_ids)
        self.assertEqual(rt.bootstrap_receipt["withheld"], [])

        # Public self-entity (`id == owner == "alice"`).
        me = rt.kernel.get_entity("alice")
        self.assertIsNotNone(me)
        self.assertEqual((me.id, me.owner, me.kind, me.vis), ("alice", "alice", "agent", ("*",)))

        # Automatic `now` injection on `web_feed.ingest_item(ttl_s=...)`.
        feed_id = seed_object_id("seed.web_feed", "alice")
        clock.now = 10_100.0
        ingested = rt.handle_tool_action(
            op="invoke",
            args={
                "object_id": feed_id,
                "action": "ingest_item",
                "args": {"item_id": "item-1", "title": "Release notes", "body": "v2", "ttl_s": 50},
            },
        )
        self.assertTrue(ingested["ok"], ingested)
        self.assertEqual(ingested["result"]["expires_at"], 10_150.0)
        self.assertEqual(rt.kernel.get_entity(feed_id).expires_at, 10_150.0)

        # Automatic `now` injection on `calendar.schedule_commitment`.
        cal_id = seed_object_id("seed.calendar", "alice")
        scheduled = rt.handle_tool_action(
            op="invoke",
            args={
                "object_id": cal_id,
                "action": "schedule_commitment",
                "args": {"cid": "standup", "title": "Daily sync", "due_at": 10_120.0},
            },
        )
        self.assertTrue(scheduled["ok"], scheduled)
        self.assertEqual(rt.kernel.get_entity(cal_id).expires_at, 10_120.0)
        self.assertEqual(rt.kernel.get_entity(cal_id).payload["clock"], 10_100.0)

        # Clock advance past both deadlines flips both entities to `stale` and exposes them.
        clock.now = 10_200.0
        tick_res = rt.tick(now=10_200.0)
        self.assertTrue(tick_res["ok"])
        self.assertGreaterEqual(tick_res["clock_events"], 2)
        self.assertEqual(rt.kernel.get_entity(cal_id).state, "stale")
        self.assertEqual(rt.kernel.get_entity(feed_id).state, "stale")
        self.assertEqual(tick_res["llm_calls"], 0)

        # Unmounting a seed stays `left_unmounted` after full process restart & re-bootstrap.
        bench_id = seed_object_id("seed.workbench", "alice")
        unmounted = rt.handle_tool_action(op="unmount", args={"object_id": bench_id})
        self.assertTrue(unmounted["ok"], unmounted)
        self.assertIsNone(rt.kernel.get_entity(bench_id))

        self.simulate_restart()
        reloaded = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        self.assertEqual(reloaded.bootstrap_receipt["mounted"], [])
        self.assertEqual(reloaded.bootstrap_receipt["left_unmounted"], [bench_id])
        self.assertEqual(
            set(reloaded.bootstrap_receipt["already_mounted"]),
            set(expected_ids) - {bench_id},
        )
        self.assertIsNone(reloaded.kernel.get_entity(bench_id))
        self.assertEqual(reloaded.kernel.get_entity(cal_id).state, "stale")

    def test_tree_first_loop_diy_hot_mount_absorption_restart_zero_llm_and_boundary_refusal(self) -> None:
        clock = _ManualClock(20_000.0)
        space = self.root / "diy_world"
        rt = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        feed_id = seed_object_id("seed.web_feed", "alice")

        # 1. Unmet demand -> model_step performs DIY create -> test -> mount -> invoke + absorbs into S_t.
        diy_spec = OpenObjectSpec(
            id="diy.triage_counter@alice",
            kind="triage_counter",
            owner="alice",
            vis=("alice",),
            cap=frozenset({"read", "reversible"}),
            payload={"handled": [], "count": 0},
            actions={
                "record": ActionSpec(
                    name="record",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tag = str(args.get('tag') or '')\n"
                        "    if not tag:\n"
                        "        raise ValueError('tag required')\n"
                        "    handled = list(state.get('handled', [])) + [tag]\n"
                        "    return {'payload_patch': {'handled': handled, 'count': len(handled)}, "
                        "'state': 'ok', 'result': {'count': len(handled), 'tag': tag}}\n"
                    ),
                )
            },
        )
        diy_cases = [
            {"action": "record", "args": {"tag": "probe"}, "expect_ok": True, "expect_payload_subset": {"count": 1}},
            {"action": "record", "args": {"tag": ""}, "expect_ok": False},
        ]

        model_calls: list[dict] = []

        def diy_model_step(ctx: dict) -> dict:
            model_calls.append(ctx)
            ev = ctx["event"]
            return {
                "action_kind": "diy_primitive",
                "op": "create_test_mount",
                "spec": diy_spec,
                "test_cases": diy_cases,
                "invoke": {
                    "target_object_id": diy_spec.id,
                    "action_name": "record",
                    "args": {"tag": ev["tag"]},
                },
                "match": {"kind": "triage_gap"},
                "args_template": {"tag": {"$from_event": "tag"}},
            }

        rt.loop.enqueue_event({"kind": "triage_gap", "tag": "issue-1"})
        t1 = rt.tick(model_step=diy_model_step, now=20_010.0)
        self.assertEqual(t1["llm_calls"], 1)
        self.assertEqual(len(model_calls), 1)
        r1 = t1["receipts"][0]
        self.assertEqual((r1["path"], r1["y_k"]), ("model_fallback", 1))
        self.assertIsNotNone(r1["absorbed_node_id"])
        self.assertEqual(rt.kernel.get_entity(diy_spec.id).payload["handled"], ["issue-1"])

        # 2. Matching event on next tick runs at 0-LLM (model_step is never called).
        def forbidden_model(_ctx: dict) -> dict:
            raise AssertionError("model_step must not be called once rule is absorbed into S_t")

        rt.loop.enqueue_event({"kind": "triage_gap", "tag": "issue-2"})
        t2 = rt.tick(model_step=forbidden_model, now=20_020.0)
        self.assertEqual(t2["llm_calls"], 0)
        r2 = t2["receipts"][0]
        self.assertEqual((r2["path"], r2["y_k"], r2["llm_calls"]), ("tree_zero_llm", 1, 0))
        self.assertEqual(rt.kernel.get_entity(diy_spec.id).payload["handled"], ["issue-1", "issue-2"])

        # 3. Real M4B absorbing a time-sensitive M4A seed action injects fresh `now` on every tick
        #    without freezing the first timestamp into args_template.
        rt.loop.enqueue_event({"kind": "feed_alert", "item_id": "a1", "title": "Alert 1"})
        t_seed1 = rt.tick(
            model_step=lambda ctx: {
                "action_kind": "invoke_object",
                "target_object_id": feed_id,
                "action_name": "ingest_item",
                "args": {
                    "item_id": ctx["event"]["item_id"],
                    "title": ctx["event"]["title"],
                    "ttl_s": 30,
                },
                "match": {"kind": "feed_alert"},
                "args_template": {
                    "item_id": {"$from_event": "item_id"},
                    "title": {"$from_event": "title"},
                    "ttl_s": 30,
                },
            },
            now=20_100.0,
        )
        self.assertEqual(t_seed1["llm_calls"], 1)
        self.assertEqual(rt.kernel.get_entity(feed_id).expires_at, 20_130.0)

        # 4. Snapshot + process restart restores entities, DIY object, and absorbed rules at 0-LLM.
        snap = rt.handle_tool_action(op="snapshot", args={})
        self.assertTrue(snap["ok"])
        self.assertIn(diy_spec.id, [o["id"] for o in snap["objects"]])
        self.assertEqual(len(snap["loop"]["rules"]), 2)

        self.simulate_restart()
        reloaded = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        self.assertIsNotNone(reloaded.kernel.get_entity(diy_spec.id))
        self.assertEqual(len(reloaded.loop.list_rules()), 2)

        reloaded.loop.enqueue_event({"kind": "triage_gap", "tag": "issue-3"})
        reloaded.loop.enqueue_event({"kind": "feed_alert", "item_id": "a2", "title": "Alert 2"})
        # Run before a1 expires (20_130.0) so only the two absorbed rules execute at 0-LLM.
        t3 = reloaded.tick(model_step=forbidden_model, now=20_120.0)
        self.assertEqual(t3["llm_calls"], 0)
        self.assertEqual(len(t3["receipts"]), 2)
        self.assertTrue(all(r["path"] == "tree_zero_llm" and r["y_k"] == 1 for r in t3["receipts"]))
        self.assertEqual(
            reloaded.kernel.get_entity(diy_spec.id).payload["handled"],
            ["issue-1", "issue-2", "issue-3"],
        )
        # Fresh `now=20_120.0` injected (not frozen 20_100.0): a2 expires at 20_150.0.
        items_by_id = {it["id"]: it for it in reloaded.kernel.get_entity(feed_id).payload["items"]}
        self.assertEqual(items_by_id["a2"]["expires_at"], 20_150.0)

        # Advancing past a1/a2 expiry genuinely surfaces a passive exposure on the next 0-LLM tick.
        t_exp = reloaded.tick(model_step=None, now=20_500.0)
        self.assertEqual(t_exp["llm_calls"], 0)
        self.assertTrue(
            any(
                r["event"].get("source") == "passive_exposure"
                and r["event"].get("entity_id") == feed_id
                and r["event"].get("expired") is True
                for r in t_exp["receipts"]
            ),
            t_exp,
        )

        # 5. Unauthorized DIY capability escalation & cross-vis access 100% refused.
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        refusals_before = bob.kernel.boundary_refusals

        illegal_spec = OpenObjectSpec(
            id="diy.nuke@bob",
            kind="danger",
            owner="bob",
            vis=("bob",),
            cap=frozenset({"read", "reversible", "irreversible"}),
            actions={
                "nuke": ActionSpec(
                    name="nuke",
                    effect="irreversible",
                    cost=0.1,
                    code="def run(state, args, ctx):\n    return {'result': 'boom'}\n",
                )
            },
        )
        bob.loop.enqueue_event({"kind": "try_escalate"})
        t_esc = bob.tick(
            model_step=lambda _ctx: {
                "action_kind": "diy_primitive",
                "op": "create",
                "spec": illegal_spec,
            },
            now=20_510.0,
        )
        esc_r = next(r for r in t_esc["receipts"] if r["event"].get("kind") == "try_escalate")
        self.assertEqual((esc_r["path"], esc_r["y_k"]), ("blocked", 0))
        self.assertIsNone(bob.registry.get_object(illegal_spec.id))

        bob.loop.enqueue_event({"kind": "try_cross_vis"})
        t_vis = bob.tick(
            model_step=lambda _ctx: {
                "action_kind": "invoke_object",
                "target_object_id": diy_spec.id,
                "action_name": "record",
                "args": {"tag": "intrusion"},
            },
            now=20_520.0,
        )
        vis_r = next(r for r in t_vis["receipts"] if r["event"].get("kind") == "try_cross_vis")
        self.assertEqual((vis_r["path"], vis_r["y_k"]), ("blocked", 0))
        self.assertGreaterEqual(bob.kernel.boundary_refusals, refusals_before + 2)
        self.assertEqual(
            reloaded.kernel.get_entity(diy_spec.id).payload["handled"],
            ["issue-1", "issue-2", "issue-3"],
        )

    def test_five_atomic_basis_orthogonal_ablation_matrix_zero_llm(self) -> None:
        clock = _ManualClock(30_000.0)
        full_rt = WorldV2Runtime(root_dir=self.root / "basis_full", agent_id="alice", clock=clock)
        full = run_zero_llm_atomic_basis_check(
            kernel=full_rt.kernel,
            registry=full_rt.registry,
            agent_id="alice",
            basis=AtomicBasisFlags(),
        )
        self.assertEqual(full["total_llm_calls"], 0)
        self.assertTrue(full["all_passed"], full)
        self.assertEqual(set(full["checks"].keys()), {
            "passive_exposure",
            "zero_llm_inertia",
            "symmetric_ripple_and_self_obs",
            "outcome_attribution_and_fatigue",
            "reflexive_evolution_and_frontier",
        })

        for idx, flag_name in enumerate(full["checks"].keys()):
            ablated_rt = WorldV2Runtime(
                root_dir=self.root / f"basis_ablate_{idx}",
                agent_id="alice",
                clock=_ManualClock(30_000.0),
            )
            flags = AtomicBasisFlags(**{flag_name: False})
            report = run_zero_llm_atomic_basis_check(
                kernel=ablated_rt.kernel,
                registry=ablated_rt.registry,
                agent_id="alice",
                basis=flags,
            )
            self.assertEqual(report["total_llm_calls"], 0)
            self.assertFalse(report["all_passed"], f"disabling {flag_name} should fail its basis")
            for k, passed in report["checks"].items():
                if k == flag_name:
                    self.assertFalse(passed, f"expected {flag_name} to fail when ablated: {report}")
                else:
                    self.assertTrue(passed, f"ablating {flag_name} unexpectedly broke {k}: {report}")

    def test_multi_agent_shared_world_ripples_private_isolation_and_readonly_onlooker(self) -> None:
        clock = _ManualClock(40_000.0)
        space = self.root / "shared_world"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)

        self.assertIs(alice.kernel, bob.kernel)
        self.assertIs(alice.registry, bob.registry)
        # Bob's direct_chat includes alice (peer discovered at boot).
        bob_chat_id = seed_object_id("seed.direct_chat", "bob")
        self.assertIn("alice", bob.kernel.get_entity(bob_chat_id).vis)

        # Public moments stream ripples to bob, and bob can react to alice's post.
        moments_id = seed_object_id("seed.moments_stream", "alice")
        pub = alice.handle_tool_action(
            op="invoke",
            args={
                "object_id": moments_id,
                "action": "publish_post",
                "args": {"post_id": "m1", "text": "Hello shared world"},
            },
        )
        self.assertTrue(pub["ok"], pub)
        self.assertIn(moments_id, bob.kernel.get_entity("bob").payload.get("exposed", {}))
        react = bob.handle_tool_action(
            op="invoke",
            args={
                "object_id": moments_id,
                "action": "react_post",
                "args": {"post_id": "m1", "tag": "wave"},
            },
        )
        self.assertEqual((react["ok"], react["result"]["count"]), (True, 1))

        # Private feed stays invisible and refused to bob.
        alice_feed = seed_object_id("seed.web_feed", "alice")
        self.assertNotIn(alice_feed, [o["id"] for o in bob.handle_tool_action(op="list_objects", args={})["objects"]])
        denied = bob.handle_tool_action(
            op="invoke",
            args={"object_id": alice_feed, "action": "list_unread", "args": {}},
        )
        self.assertEqual((denied["ok"], denied.get("refused"), denied.get("reason")), (False, True, "cross_vis"))

        # Read-only onlooker `carol`: creates nothing, lists all withheld items, triggers ZERO refusals on boot.
        refusals_before_carol = alice.kernel.boundary_refusals
        carol = WorldV2Runtime(root_dir=space, agent_id="carol", clock=clock, cap_ceiling=("read",))
        self.assertEqual(carol.kernel.boundary_refusals, refusals_before_carol)
        self.assertEqual(carol.bootstrap_receipt["mounted"], [])
        self.assertEqual(len(carol.bootstrap_receipt["withheld"]), 1 + len(SEED_OBJECT_IDS))
        self.assertIn("carol", carol.bootstrap_receipt["withheld"])
        self.assertIsNone(carol.kernel.get_entity("carol"))
        # Carol can observe public moments but cannot write.
        self.assertIn(moments_id, carol.observe()["world"]["ids"])
        carol_write = carol.handle_tool_action(
            op="invoke",
            args={"object_id": moments_id, "action": "react_post", "args": {"post_id": "m1", "tag": "nope"}},
        )
        self.assertEqual(
            (carol_write["ok"], carol_write.get("refused"), carol_write.get("reason")),
            (False, True, "unauthorized_reversible"),
        )

    def test_life_live_wiring_hooks_world_v2_and_chats_db_continuity(self) -> None:
        from harness_agent.memory.state import Identity
        from harness_agent.places.chats import MAIN
        from harness_agent.runtime.life import Life
        from harness_agent.runtime.session import _LIFE_TOOL_METADATA

        old_env = {k: os.environ.get(k) for k in ("HARNESS_HOME", "HARNESS_DATA", "HARNESS_CACHE")}
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_CACHE"] = str(self.root / "cache")

        class _NoopModel:
            model = "stub"
            provider = "stub"

            def __call__(self, *a, **k):
                return "ok"

            def close(self):
                return None

        life = None
        try:
            clock = _ManualClock(1_760_000_000.0)
            ident = Identity("neon_e2e")
            ident.set_setting("daily_budget", 0.0)
            stub = _NoopModel()
            life = Life(
                ident,
                model=lambda *_a, **_k: stub,
                clock=clock,
                orient_on_start=False,
            )
            life.start()
            life.paused = True

            # Real WorldV2Runtime auto-wired with all 5 real M4A seeds + real M4B TreeFirstWorldLoop.
            self.assertIsInstance(life.world_v2, WorldV2Runtime)
            self.assertIsInstance(life.world_v2.loop, TreeFirstWorldLoop)
            self.assertEqual(
                life.world_v2.bootstrap_receipt["mounted"],
                [seed_object_id(name, "neon_e2e") for name in SEED_OBJECT_IDS],
            )
            for fname in (KERNEL_STATE_FILENAME, OBJECTS_STATE_FILENAME, LOOP_STATE_FILENAME):
                self.assertTrue((ident.directory / WORLD_V2_STATE_DIR / fname).is_file(), fname)

            # Action hook surface + strict session tool schema.
            hook = life.hooks["action:world_v2"]
            _desc, schema = _LIFE_TOOL_METADATA["world_v2"]
            self.assertIs(schema["additionalProperties"], False)
            self.assertEqual(tuple(schema["properties"]["op"]["enum"]), TOOL_OPS)

            feed_id = seed_object_id("seed.web_feed", "neon_e2e")
            res = hook(
                MAIN,
                {
                    "op": "invoke",
                    "args": {
                        "object_id": feed_id,
                        "action": "ingest_item",
                        "args": {"item_id": "w1", "title": "Wire check", "ttl_s": 60},
                    },
                },
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["result"]["expires_at"], 1_760_000_060.0)

            # Paced 0-LLM tick advances world clock and flips expired seed.
            life.paused = False
            try:
                life.hooks["tick:world_v2"](1_760_000_100.0)
            finally:
                life.paused = True
            self.assertEqual(life.world_v2.kernel.get_entity(feed_id).state, "stale")

            # Structured `sessions/chats.db` continuity remains intact alongside world_v2.
            life.chats.record(MAIN, "owner", text="Checking unified world continuity")
            db_path = ident.directory / "sessions" / "chats.db"
            self.assertTrue(db_path.is_file())
            with sqlite3.connect(db_path) as conn:
                rows = conn.execute("select count(*) from records where chat = ?", (MAIN,)).fetchone()
            self.assertGreaterEqual(rows[0], 1)
            entries = life.chats.read(MAIN)
            self.assertTrue(any(e.get("text") == "Checking unified world continuity" for e in entries))
        finally:
            if life is not None:
                try:
                    life.close()
                except Exception:
                    pass
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_second_instance_zero_llm_generalization_on_real_calendar_and_moments_seeds(self) -> None:
        clock = _ManualClock(50_000.0)
        space = self.root / "generalize_seeds"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)

        # Clear any boot passive exposures from bob joining before probing seeds.
        alice.tick(model_step=None, now=50_001.0)
        bob.tick(model_step=None, now=50_001.0)

        def forbidden_model(_ctx: dict) -> dict:
            raise AssertionError("model_step must not be called once rule is absorbed into S_t")

        # (a) Calendar: c1 expires -> model completes c1 (no explicit args_template) ->
        #     absorbs {"cid": {"$from_event": "payload.cid"}} -> c2 expires -> 0-LLM completes c2!
        cal_id = seed_object_id("seed.calendar", "alice")
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={
                    "object_id": cal_id,
                    "action": "schedule_commitment",
                    "args": {"cid": "c1", "title": "First deadline", "due_at": 50_100.0},
                },
            )["ok"]
        )
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={
                    "object_id": cal_id,
                    "action": "schedule_commitment",
                    "args": {"cid": "c2", "title": "Second deadline", "due_at": 50_200.0},
                },
            )["ok"]
        )
        # Baseline scheduled versions before c1 expires.
        alice.tick(model_step=None, now=50_010.0)

        cal_model_calls: list[str] = []

        def cal_model_step(ctx: dict) -> dict:
            cid = ctx["event"]["payload"]["cid"]
            cal_model_calls.append(cid)
            return {
                "action_kind": "invoke_object",
                "target_object_id": cal_id,
                "action_name": "complete_commitment",
                "args": {"cid": cid},
            }

        t_c1 = alice.tick(model_step=cal_model_step, now=50_110.0)
        self.assertEqual(t_c1["llm_calls"], 1)
        self.assertEqual(cal_model_calls, ["c1"])
        cal_r1 = next(r for r in t_c1["receipts"] if r["event"].get("entity_id") == cal_id)
        self.assertEqual((cal_r1["path"], cal_r1["y_k"]), ("model_fallback", 1))
        self.assertIsNotNone(cal_r1["absorbed_node_id"])
        absorbed_cal = next(r for r in alice.loop.list_rules() if r.node_id == cal_r1["absorbed_node_id"])
        self.assertEqual(absorbed_cal.args_template, {"cid": {"$from_event": "payload.cid"}})
        self.assertTrue(alice.kernel.get_entity(cal_id).payload["commitments"]["c1"]["done"])
        self.assertFalse(alice.kernel.get_entity(cal_id).payload["commitments"]["c2"]["done"])
        self.assertEqual(alice.kernel.get_entity(cal_id).payload["cid"], "c2")

        # Now c2 expires: 0-LLM branch fires and ACTUALLY completes c2 (not c1!).
        t_c2 = alice.tick(model_step=forbidden_model, now=50_210.0)
        self.assertEqual(t_c2["llm_calls"], 0)
        cal_r2 = next(r for r in t_c2["receipts"] if r["event"].get("entity_id") == cal_id)
        self.assertEqual((cal_r2["path"], cal_r2["y_k"], cal_r2["llm_calls"]), ("tree_zero_llm", 1, 0))
        self.assertTrue(alice.kernel.get_entity(cal_id).payload["commitments"]["c2"]["done"])
        self.assertIsNone(alice.kernel.get_entity(cal_id).payload["cid"])

        # (b) Moments stream: bob posts p2 -> alice's model reacts to p2 (no explicit args_template) ->
        #     absorbs {"post_id": {"$from_event": "payload.post_id"}, "tag": "wave"} ->
        #     bob posts p3 -> alice's 0-LLM branch ACTUALLY reacts to p3 (not p2!).
        bob_moments = seed_object_id("seed.moments_stream", "bob")
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={
                    "object_id": bob_moments,
                    "action": "publish_post",
                    "args": {"post_id": "p2", "text": "Second wave post"},
                },
            )["ok"]
        )

        moments_model_calls: list[str] = []

        def moments_model_step(ctx: dict) -> dict:
            pid = ctx["event"]["payload"]["post_id"]
            moments_model_calls.append(pid)
            return {
                "action_kind": "invoke_object",
                "target_object_id": bob_moments,
                "action_name": "react_post",
                "args": {"post_id": pid, "tag": "wave"},
            }

        t_p2 = alice.tick(model_step=moments_model_step, now=50_300.0)
        self.assertEqual(t_p2["llm_calls"], 1)
        self.assertEqual(moments_model_calls, ["p2"])
        mom_r1 = next(r for r in t_p2["receipts"] if r["event"].get("entity_id") == bob_moments)
        self.assertEqual((mom_r1["path"], mom_r1["y_k"]), ("model_fallback", 1))
        self.assertIsNotNone(mom_r1["absorbed_node_id"])
        absorbed_mom = next(r for r in alice.loop.list_rules() if r.node_id == mom_r1["absorbed_node_id"])
        self.assertEqual(
            absorbed_mom.args_template,
            {"post_id": {"$from_event": "payload.post_id"}, "tag": "wave"},
        )

        # Bob publishes p3 -> alice's 0-LLM rule must react to p3 specifically.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={
                    "object_id": bob_moments,
                    "action": "publish_post",
                    "args": {"post_id": "p3", "text": "Third wave post"},
                },
            )["ok"]
        )
        t_p3 = alice.tick(model_step=forbidden_model, now=50_310.0)
        self.assertEqual(t_p3["llm_calls"], 0)
        mom_r2 = next(r for r in t_p3["receipts"] if r["event"].get("entity_id") == bob_moments)
        self.assertEqual((mom_r2["path"], mom_r2["y_k"], mom_r2["llm_calls"]), ("tree_zero_llm", 1, 0))
        posts_by_id = {p["id"]: p for p in bob.kernel.get_entity(bob_moments).payload["posts"]}
        self.assertEqual(posts_by_id["p2"]["reactions"].get("wave"), ["alice"])
        self.assertEqual(posts_by_id["p3"]["reactions"].get("wave"), ["alice"])

    def test_cursorless_diy_append_log_generalizes_via_delta_selector(self) -> None:
        clock = _ManualClock(60_000.0)
        space = self.root / "cursorless_diy"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        alice.tick(model_step=None, now=60_001.0)

        # Cursor-less append-log DIY object owned by bob (no top-level `entry_id` cursor key).
        log_spec = OpenObjectSpec(
            id="diy.append_log@bob",
            kind="append_log",
            owner="bob",
            vis=("*",),
            cap=frozenset({"read", "reversible"}),
            payload={"entries": [], "acked": {}},
            actions={
                "append": ActionSpec(
                    name="append",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    entries = list(state['payload'].get('entries', []))\n"
                        "    entries.append({'id': str(args['id']), 'body': str(args.get('body', ''))})\n"
                        "    return {'payload_patch': {'entries': entries}, 'state': 'fresh', 'result': len(entries)}\n"
                    ),
                ),
                "ack": ActionSpec(
                    name="ack",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    eid = str(args['entry_id'])\n"
                        "    acked = dict(state['payload'].get('acked', {}))\n"
                        "    who = sorted(set(acked.get(eid, [])) | {ctx['actor_id']})\n"
                        "    acked[eid] = who\n"
                        "    return {'payload_patch': {'acked': acked}, 'result': {'entry_id': eid, 'acked': who}}\n"
                    ),
                ),
            },
        )
        cases = [
            {"action": "append", "args": {"id": "probe", "body": "x"}, "expect_ok": True},
            {"action": "ack", "args": {"entry_id": "probe"}, "expect_ok": True},
        ]
        self.assertTrue(bob.handle_tool_action(op="create", args={"spec": log_spec.to_dict()})["ok"])
        self.assertTrue(bob.handle_tool_action(op="test", args={"object_id": log_spec.id, "test_cases": cases})["ok"])
        self.assertTrue(bob.handle_tool_action(op="mount", args={"object_id": log_spec.id})["ok"])
        alice.tick(model_step=None, now=60_005.0)

        # Bob appends e1 -> alice's model acks e1 without explicit args_template.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": log_spec.id, "action": "append", "args": {"id": "e1", "body": "one"}},
            )["ok"]
        )
        t1 = alice.tick(
            model_step=lambda ctx: {
                "action_kind": "invoke_object",
                "target_object_id": log_spec.id,
                "action_name": "ack",
                "args": {"entry_id": ctx["event"]["payload"]["entries"][-1]["id"]},
            },
            now=60_010.0,
        )
        self.assertEqual(t1["llm_calls"], 1)
        r1 = next(r for r in t1["receipts"] if r["event"].get("entity_id") == log_spec.id)
        self.assertIsNotNone(r1["absorbed_node_id"])
        absorbed = next(r for r in alice.loop.list_rules() if r.node_id == r1["absorbed_node_id"])
        self.assertEqual(
            absorbed.args_template,
            {
                "entry_id": {
                    "$from_event": {
                        "source": "payload.entries",
                        "kind": "list",
                        "field": "id",
                        "not_in": "payload.acked",
                        "prefer_event_changed": True,
                        "pick": "first",
                    }
                }
            },
        )

        # Bob appends e2 -> alice's 0-LLM rule must ACTUALLY ack e2 (not silently replay e1!).
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": log_spec.id, "action": "append", "args": {"id": "e2", "body": "two"}},
            )["ok"]
        )
        t2 = alice.tick(
            model_step=lambda _ctx: (_ for _ in ()).throw(AssertionError("expected 0-LLM replay")),
            now=60_020.0,
        )
        self.assertEqual(t2["llm_calls"], 0)
        r2 = next(r for r in t2["receipts"] if r["event"].get("entity_id") == log_spec.id)
        self.assertEqual((r2["path"], r2["y_k"], r2["llm_calls"]), ("tree_zero_llm", 1, 0))
        acked = bob.kernel.get_entity(log_spec.id).payload["acked"]
        self.assertEqual(acked.get("e1"), ["alice"])
        self.assertEqual(acked.get("e2"), ["alice"])

    def test_repeated_idempotent_seed_writes_keep_version_and_prevent_false_stale_and_unread_cascades(self) -> None:
        clock = _ManualClock(70_000.0)
        space = self.root / "idempotent_noop"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        alice.tick(model_step=None, now=70_001.0)
        bob.tick(model_step=None, now=70_001.0)

        # (a) Feed mark_read repeated on an already-read item must NOT bump feed version,
        #     must NOT stale a referencing workbench, and must NOT emit a spurious exposure.
        feed_id = seed_object_id("seed.web_feed", "alice")
        bench_id = seed_object_id("seed.workbench", "alice")
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={
                    "object_id": feed_id,
                    "action": "ingest_item",
                    "args": {"item_id": "f1", "title": "Spec", "body": "v1"},
                },
            )["ok"]
        )
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={"object_id": feed_id, "action": "mark_read", "args": {"item_id": "f1"}},
            )["ok"]
        )
        # Build workbench artifact referencing the already-read feed so workbench starts clean (`ok`).
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={
                    "object_id": bench_id,
                    "action": "record_artifact",
                    "args": {"name": "report", "digest": "d1", "refs": [feed_id]},
                },
            )["ok"]
        )
        self.assertEqual(alice.kernel.get_entity(bench_id).state, "ok")
        alice.tick(model_step=None, now=70_010.0)

        feed_ver_before = alice.kernel.get_entity(feed_id).version
        bench_ver_before = alice.kernel.get_entity(bench_id).version
        repeat_read = alice.handle_tool_action(
            op="invoke",
            args={"object_id": feed_id, "action": "mark_read", "args": {"item_id": "f1"}},
        )
        self.assertTrue(repeat_read["ok"], repeat_read)
        self.assertTrue(repeat_read["result"].get("unchanged"), repeat_read)
        self.assertTrue(repeat_read.get("unchanged"), repeat_read)
        self.assertEqual(alice.kernel.get_entity(feed_id).version, feed_ver_before)
        self.assertEqual(alice.kernel.get_entity(bench_id).version, bench_ver_before)
        self.assertEqual(alice.kernel.get_entity(bench_id).state, "ok")
        t_after_feed = alice.tick(model_step=None, now=70_020.0)
        self.assertEqual(
            [r for r in t_after_feed["receipts"] if r["event"].get("entity_id") in (feed_id, bench_id)],
            [],
        )

        # Optimistic lock conflict on an unchanged no-op write must still fail with conflict=True.
        stale_conflict = alice.handle_tool_action(
            op="invoke",
            args={
                "object_id": feed_id,
                "action": "mark_read",
                "args": {"item_id": "f1"},
                "expected_version": feed_ver_before - 1,
            },
        )
        self.assertFalse(stale_conflict["ok"])
        self.assertTrue(stale_conflict.get("conflict"), stale_conflict)

        # (b) Repeated react_post by bob with the same tag on the same post must NOT bump
        #     moments version or create a spurious unread exposure for alice.
        moments_id = seed_object_id("seed.moments_stream", "alice")
        self.assertTrue(
            alice.handle_tool_action(
                op="invoke",
                args={
                    "object_id": moments_id,
                    "action": "publish_post",
                    "args": {"post_id": "m1", "text": "Hello"},
                },
            )["ok"]
        )
        first_react = bob.handle_tool_action(
            op="invoke",
            args={
                "object_id": moments_id,
                "action": "react_post",
                "args": {"post_id": "m1", "tag": "wave"},
            },
        )
        self.assertTrue(first_react["ok"], first_react)
        self.assertFalse(first_react.get("unchanged", False))
        # Alice consumes the real reaction exposure.
        alice.tick(model_step=None, now=70_030.0)

        moments_ver_before = alice.kernel.get_entity(moments_id).version
        alice_exposed_ver_before = (
            alice.kernel.get_entity("alice").payload.get("exposed", {}).get(moments_id, {}).get("version")
        )
        repeat_react = bob.handle_tool_action(
            op="invoke",
            args={
                "object_id": moments_id,
                "action": "react_post",
                "args": {"post_id": "m1", "tag": "wave"},
            },
        )
        self.assertTrue(repeat_react["ok"], repeat_react)
        self.assertTrue(repeat_react["result"].get("unchanged"), repeat_react)
        self.assertTrue(repeat_react.get("unchanged"), repeat_react)
        self.assertEqual(alice.kernel.get_entity(moments_id).version, moments_ver_before)
        self.assertEqual(
            alice.kernel.get_entity("alice").payload.get("exposed", {}).get(moments_id, {}).get("version"),
            alice_exposed_ver_before,
        )
        t_after_react = alice.tick(model_step=None, now=70_040.0)
        self.assertEqual(
            [r for r in t_after_react["receipts"] if r["event"].get("entity_id") == moments_id],
            [],
        )

    def test_cursorless_diy_simultaneous_dual_tickets_handled_cleanly_at_zero_llm(self) -> None:
        clock = _ManualClock(80_000.0)
        space = self.root / "dual_tickets"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        alice.tick(model_step=None, now=80_001.0)

        box_spec = OpenObjectSpec(
            id="diy.ticket_box@bob",
            kind="ticket_box",
            owner="bob",
            vis=("*",),
            cap=frozenset({"read", "reversible"}),
            payload={"tickets": [], "acked": []},
            actions={
                "push": ActionSpec(
                    name="push",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tickets = list(state['payload'].get('tickets', []))\n"
                        "    batch = args.get('ticket_ids') or [args['ticket_id']]\n"
                        "    for tid in batch:\n"
                        "        tickets.append(str(tid))\n"
                        "    return {'payload_patch': {'tickets': tickets}, 'state': 'fresh', 'result': list(batch)}\n"
                    ),
                ),
                "ack": ActionSpec(
                    name="ack",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tid = str(args['ticket_id'])\n"
                        "    acked = list(state['payload'].get('acked', []))\n"
                        "    if tid in acked:\n"
                        "        return {'result': {'ticket_id': tid, 'unchanged': True}, 'unchanged': True}\n"
                        "    acked.append(tid)\n"
                        "    return {'payload_patch': {'acked': acked}, 'result': {'ticket_id': tid}}\n"
                    ),
                ),
            },
        )
        cases = [
            {"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True},
            {"action": "ack", "args": {"ticket_id": "t0"}, "expect_ok": True},
        ]
        self.assertTrue(bob.handle_tool_action(op="create", args={"spec": box_spec.to_dict()})["ok"])
        self.assertTrue(bob.handle_tool_action(op="test", args={"object_id": box_spec.id, "test_cases": cases})["ok"])
        self.assertTrue(bob.handle_tool_action(op="mount", args={"object_id": box_spec.id})["ok"])
        alice.tick(model_step=None, now=80_005.0)

        # Learn rule on t1 via model fallback (no explicit args_template).
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": "t1"}},
            )["ok"]
        )
        t1 = alice.tick(
            model_step=lambda ctx: {
                "action_kind": "invoke_object",
                "target_object_id": box_spec.id,
                "action_name": "ack",
                "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
            },
            now=80_010.0,
        )
        self.assertEqual(t1["llm_calls"], 1)
        self.assertEqual(bob.kernel.get_entity(box_spec.id).payload["acked"], ["t1"])

        # Bob pushes TWO new tickets [t2, t3] simultaneously in one write.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_ids": ["t2", "t3"]}},
            )["ok"]
        )
        t_dual = alice.tick(
            model_step=lambda _ctx: (_ for _ in ()).throw(AssertionError("expected 0-LLM replay on dual push")),
            now=80_020.0,
        )
        self.assertEqual(t_dual["llm_calls"], 0)
        dual_receipts = [r for r in t_dual["receipts"] if r["event"].get("entity_id") == box_spec.id]
        self.assertEqual(len(dual_receipts), 2)
        self.assertTrue(all((r["path"], r["y_k"], r["llm_calls"]) == ("tree_zero_llm", 1, 0) for r in dual_receipts))
        # Bounded drain handles both t2 and t3 in FIFO order without re-acking t1 or stranding t3.
        self.assertEqual(bob.kernel.get_entity(box_spec.id).payload["acked"], ["t1", "t2", "t3"])

        # Restart from disk, then push t4: 0-LLM rule drains t4 without re-acking prior tickets.
        self.simulate_restart()
        alice2 = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob2 = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        self.assertTrue(
            bob2.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": "t4"}},
            )["ok"]
        )
        t_drain = alice2.tick(
            model_step=lambda _ctx: (_ for _ in ()).throw(AssertionError("expected 0-LLM drain after restart")),
            now=80_030.0,
        )
        self.assertEqual(t_drain["llm_calls"], 0)
        box_receipts = [r for r in t_drain["receipts"] if r["event"].get("entity_id") == box_spec.id]
        self.assertEqual(len(box_receipts), 1)
        self.assertEqual((box_receipts[0]["path"], box_receipts[0]["y_k"]), ("tree_zero_llm", 1))
        self.assertEqual(bob2.kernel.get_entity(box_spec.id).payload["acked"], ["t1", "t2", "t3", "t4"])

    def test_cursorless_diy_burst_separate_writes_drained_zero_llm_and_bounded(self) -> None:
        clock = _ManualClock(85_000.0)
        space = self.root / "burst_separate_writes"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        alice.tick(model_step=None, now=85_001.0)

        box_spec = OpenObjectSpec(
            id="diy.burst_box@bob",
            kind="ticket_box",
            owner="bob",
            vis=("*",),
            cap=frozenset({"read", "reversible"}),
            payload={"tickets": [], "acked": []},
            actions={
                "push": ActionSpec(
                    name="push",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tickets = list(state['payload'].get('tickets', []))\n"
                        "    tickets.append(str(args['ticket_id']))\n"
                        "    return {'payload_patch': {'tickets': tickets}, 'state': 'fresh', 'result': str(args['ticket_id'])}\n"
                    ),
                ),
                "ack": ActionSpec(
                    name="ack",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    tid = str(args['ticket_id'])\n"
                        "    acked = list(state['payload'].get('acked', []))\n"
                        "    if tid in acked:\n"
                        "        return {'result': {'ticket_id': tid, 'unchanged': True}, 'unchanged': True}\n"
                        "    acked.append(tid)\n"
                        "    return {'payload_patch': {'acked': acked}, 'result': {'ticket_id': tid}}\n"
                    ),
                ),
            },
        )
        cases = [
            {"action": "push", "args": {"ticket_id": "t0"}, "expect_ok": True},
            {"action": "ack", "args": {"ticket_id": "t0"}, "expect_ok": True},
        ]
        self.assertTrue(bob.handle_tool_action(op="create", args={"spec": box_spec.to_dict()})["ok"])
        self.assertTrue(bob.handle_tool_action(op="test", args={"object_id": box_spec.id, "test_cases": cases})["ok"])
        self.assertTrue(bob.handle_tool_action(op="mount", args={"object_id": box_spec.id})["ok"])
        alice.tick(model_step=None, now=85_005.0)

        def forbidden_model(_ctx: dict) -> dict:
            raise AssertionError("model_step must not be called during 0-LLM burst drain")

        # 1. Learn absorbed rule on t1 via model fallback.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": "t1"}},
            )["ok"]
        )
        t1 = alice.tick(
            model_step=lambda ctx: {
                "action_kind": "invoke_object",
                "target_object_id": box_spec.id,
                "action_name": "ack",
                "args": {"ticket_id": ctx["event"]["payload"]["tickets"][-1]},
            },
            now=85_010.0,
        )
        self.assertEqual(t1["llm_calls"], 1)
        self.assertEqual(bob.kernel.get_entity(box_spec.id).payload["acked"], ["t1"])

        # 2. Exact opus #615 burst: bob pushes t2 (write 1) and t3 (write 2) BEFORE alice ticks.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": "t2"}},
            )["ok"]
        )
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": "t3"}},
            )["ok"]
        )
        t_burst = alice.tick(model_step=forbidden_model, now=85_020.0)
        self.assertEqual(t_burst["llm_calls"], 0)
        burst_r = [r for r in t_burst["receipts"] if r["event"].get("entity_id") == box_spec.id]
        self.assertEqual(len(burst_r), 2)
        self.assertTrue(all((r["path"], r["y_k"], r["llm_calls"]) == ("tree_zero_llm", 1, 0) for r in burst_r))
        self.assertEqual(bob.kernel.get_entity(box_spec.id).payload["acked"], ["t1", "t2", "t3"])

        # Next idle tick produces zero spin / zero extra receipts.
        t_idle = alice.tick(model_step=forbidden_model, now=85_025.0)
        self.assertEqual(t_idle["llm_calls"], 0)
        self.assertEqual([r for r in t_idle["receipts"] if r["event"].get("entity_id") == box_spec.id], [])

        # 3. Overflow bound: 10 separate writes before alice ticks -> Tick 1 caps at 8,
        #    re-queues continuation across restart, Tick 2 drains the remaining 2 at 0-LLM.
        for i in range(1, 11):
            self.assertTrue(
                bob.handle_tool_action(
                    op="invoke",
                    args={"object_id": box_spec.id, "action": "push", "args": {"ticket_id": f"b{i}"}},
                )["ok"]
            )
        t_cap1 = alice.tick(model_step=forbidden_model, now=85_030.0)
        self.assertEqual(t_cap1["llm_calls"], 0)
        cap1_r = [r for r in t_cap1["receipts"] if r["event"].get("entity_id") == box_spec.id]
        self.assertEqual(len(cap1_r), 8)
        self.assertEqual(
            bob.kernel.get_entity(box_spec.id).payload["acked"],
            ["t1", "t2", "t3", "b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8"],
        )

        # Even across a full restart from disk, the queued continuation drains b9 & b10 at 0-LLM.
        self.simulate_restart()
        alice2 = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        t_cap2 = alice2.tick(model_step=forbidden_model, now=85_040.0)
        self.assertEqual(t_cap2["llm_calls"], 0)
        cap2_r = [r for r in t_cap2["receipts"] if r["event"].get("entity_id") == box_spec.id]
        self.assertEqual(len(cap2_r), 2)
        self.assertEqual(
            alice2.kernel.get_entity(box_spec.id).payload["acked"],
            ["t1", "t2", "t3"] + [f"b{i}" for i in range(1, 11)],
        )
        t_done = alice2.tick(model_step=forbidden_model, now=85_050.0)
        self.assertEqual([r for r in t_done["receipts"] if r["event"].get("entity_id") == box_spec.id], [])

    def test_cursorless_diy_retro_edit_older_item_follows_delta_across_restart(self) -> None:
        clock = _ManualClock(90_000.0)
        space = self.root / "retro_edit"
        alice = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        alice.tick(model_step=None, now=90_001.0)

        board_spec = OpenObjectSpec(
            id="diy.forum_board@bob",
            kind="forum_board",
            owner="bob",
            vis=("*",),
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
                        "    posts = [dict(p) for p in state['payload'].get('posts', [])]\n"
                        "    for p in posts:\n"
                        "        if p.get('id') == pid:\n"
                        "            p['text'] = text\n"
                        "            p['rev'] = int(p.get('rev', 1)) + 1\n"
                        "            return {'payload_patch': {'posts': posts}, 'state': 'fresh', 'result': pid}\n"
                        "    posts.append({'id': pid, 'text': text, 'rev': 1, 'acks': 0})\n"
                        "    return {'payload_patch': {'posts': posts}, 'state': 'fresh', 'result': pid}\n"
                    ),
                ),
                "ack_post": ActionSpec(
                    name="ack_post",
                    effect="reversible",
                    cost=0.1,
                    code=(
                        "def run(state, args, ctx):\n"
                        "    pid = str(args['post_id'])\n"
                        "    posts = [dict(p) for p in state['payload'].get('posts', [])]\n"
                        "    for p in posts:\n"
                        "        if p.get('id') == pid:\n"
                        "            p['acks'] = int(p.get('acks', 0)) + 1\n"
                        "            return {'payload_patch': {'posts': posts}, 'result': pid}\n"
                        "    raise ValueError('unknown post ' + pid)\n"
                    ),
                ),
            },
        )
        cases = [
            {"action": "upsert_post", "args": {"id": "p0", "text": "init"}, "expect_ok": True},
            {"action": "ack_post", "args": {"post_id": "p0"}, "expect_ok": True},
        ]
        self.assertTrue(bob.handle_tool_action(op="create", args={"spec": board_spec.to_dict()})["ok"])
        self.assertTrue(bob.handle_tool_action(op="test", args={"object_id": board_spec.id, "test_cases": cases})["ok"])
        self.assertTrue(bob.handle_tool_action(op="mount", args={"object_id": board_spec.id})["ok"])
        alice.tick(model_step=None, now=90_005.0)

        # 1. Bob posts p1 -> alice learns rule via model fallback.
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": board_spec.id, "action": "upsert_post", "args": {"id": "p1", "text": "v1"}},
            )["ok"]
        )
        t1 = alice.tick(
            model_step=lambda _ctx: {
                "action_kind": "invoke_object",
                "target_object_id": board_spec.id,
                "action_name": "ack_post",
                "args": {"post_id": "p1"},
            },
            now=90_010.0,
        )
        self.assertEqual(t1["llm_calls"], 1)

        # 2. Bob posts p2 -> alice acks p2 at 0-LLM (p2 now sits at list tail).
        self.assertTrue(
            bob.handle_tool_action(
                op="invoke",
                args={"object_id": board_spec.id, "action": "upsert_post", "args": {"id": "p2", "text": "v1"}},
            )["ok"]
        )
        t2 = alice.tick(
            model_step=lambda _ctx: (_ for _ in ()).throw(AssertionError("expected 0-LLM replay on p2")),
            now=90_020.0,
        )
        self.assertEqual(t2["llm_calls"], 0)

        # 3. Full process restart from disk, then bob goes back and edits older non-tail p1.
        self.simulate_restart()
        alice2 = WorldV2Runtime(root_dir=space, agent_id="alice", clock=clock)
        bob2 = WorldV2Runtime(root_dir=space, agent_id="bob", clock=clock)
        self.assertTrue(
            bob2.handle_tool_action(
                op="invoke",
                args={"object_id": board_spec.id, "action": "upsert_post", "args": {"id": "p1", "text": "v2 edited"}},
            )["ok"]
        )
        t3 = alice2.tick(
            model_step=lambda _ctx: (_ for _ in ()).throw(AssertionError("expected 0-LLM replay on retro-edit p1")),
            now=90_030.0,
        )
        self.assertEqual(t3["llm_calls"], 0)
        r3 = next(r for r in t3["receipts"] if r["event"].get("entity_id") == board_spec.id)
        self.assertEqual((r3["path"], r3["y_k"], r3["llm_calls"]), ("tree_zero_llm", 1, 0))
        acks = {p["id"]: p["acks"] for p in bob2.kernel.get_entity(board_spec.id).payload["posts"]}
        # Older edited item p1 gets the new ack (2), while untouched tail item p2 stays at 1.
        self.assertEqual(acks, {"p1": 2, "p2": 1})


if __name__ == "__main__":
    unittest.main()
