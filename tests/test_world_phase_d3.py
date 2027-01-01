"""Phase D3 verification tests: transparent behavior tree & execution ledger inject,
memory/context separation (index vs body), and neutral protocol reference completeness.

Covers spec clauses 1.7, 7.2, 7.3, 8.2, 8.3, 9.3, and 9.4 (test matrix D3-T1..T7).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any, Callable, Mapping
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "avatar"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.tree.reactions import SUCCESS
from harness_agent.tree.tree_git import V2_DEFAULT_INJECT_NODE_NAMES, V2_T_MIN_NODES
from harness_agent.world import (
    BEHAVIOR_TREE_OBJECT_NAME,
    MEMORY_OBJECT_NAME,
    NEUTRAL_PROTOCOL_PROMPT,
    AgentWorldRuntime,
    ModelCall,
    ModelOutput,
    PermissionPolicy,
    PermissionRule,
    ProgramSpec,
    QuotaPolicy,
)
from harness_agent.world.app_objects import build_app_handlers


class _RecordingOracleBackend:
    """Thread-safe test ModelBackend capturing exact pure-function context payloads."""

    def __init__(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        self._lock = threading.Lock()
        self._handler = handler
        self.contexts: list[dict[str, Any]] = []

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.contexts)

    def set_handler(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        with self._lock:
            self._handler = handler

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()
        snap = copy.deepcopy(context)
        with self._lock:
            self.contexts.append(snap)
            fn = self._handler
        if fn is not None:
            return fn(snap, cancellation)
        return ModelOutput(text="ok", usage={"calls": 1.0})


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    caller_path: str | None,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
):
    caller_id = rt.world.resolve_path(caller_path) if caller_path is not None else None
    target_id = rt.world.resolve_path(target_path)
    assert target_id is not None, f"Missing target path {target_path!r}"
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="test_d3",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


def _d3_common_handlers() -> dict[str, Any]:
    base_app = build_app_handlers(lambda: None)

    def mkchild(ctx, args):
        oid = ctx.create_child(
            str(args["name"]),
            data=copy.deepcopy(args.get("data") or {}),
            programs=args.get("programs") or None,
            permissions=args.get("permissions"),
        )
        return {"object_id": oid, "path": f"{ctx.self_path}/{args['name']}"}

    def set_data(ctx, args):
        for k, v in (args.get("updates") or {}).items():
            ctx.write_data(str(k), copy.deepcopy(v))
        return {"updated": sorted((args.get("updates") or {}).keys())}

    def _wrap_sync(base_fn):
        def _handler(ctx, args):
            ev_type = args.get("type")
            if ev_type == "_d3.mkchild":
                return mkchild(ctx, args)
            if ev_type == "_d3.set_data":
                return set_data(ctx, args)
            return base_fn(ctx, args)

        return _handler

    handlers: dict[str, Any] = {
        "d3.mkchild": mkchild,
        "d3.set_data": set_data,
    }
    for key in (
        "app.talk.sync_event",
        "app.moments.sync_event",
        "app.calendar.sync_event",
        "app.tasks.sync_event",
    ):
        handlers[key] = _wrap_sync(base_app[key])
    return handlers


def _create_child_object(
    rt: AgentWorldRuntime,
    parent_path: str,
    name: str,
    *,
    data: dict[str, Any] | None = None,
) -> str:
    parent_id = rt.world.resolve_path(parent_path)
    assert parent_id is not None, f"Missing parent {parent_path!r}"
    progs: dict[str, Any] = {
        "_d3_set_data": ProgramSpec(name="_d3_set_data", mode="handler", handler="d3.set_data").to_dict(),
    }
    rec, exc = _exec_as(
        rt,
        caller_path=parent_path,
        target_path=parent_path,
        program_name="sync_event",
        args={
            "type": "_d3.mkchild",
            "name": name,
            "data": data or {},
            "programs": progs,
        },
    )
    assert exc is None, f"Failed to create child {parent_path}/{name}: {exc}"
    return str(rec.result["object_id"])


def _trigger_path_change(rt: AgentWorldRuntime, source_id: str) -> dict[str, Any]:
    agent_id = rt.world.resolve_path("/Agent")
    field = rt.world.observe_local_field(agent_id).to_dict()
    assert source_id in field["entries"], f"source_id {source_id} not in local field"
    entry = copy.deepcopy(field["entries"][source_id])
    return rt.tick_agent(
        trigger={
            "kind": "local_field_changed",
            "source": "local_field",
            "delta": {
                "location": field["location"],
                "previous_location": field["location"],
                "moved": False,
                "added": [],
                "updated": [entry],
                "removed": [],
            },
        },
        raise_on_error=True,
    )


class TestWorldPhaseD3(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_phase_d3_")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_runtime(
        self,
        subdir: str,
        *,
        model_backend=None,
        initial_time: float = 30_000.0,
        quota_policy: QuotaPolicy | None = None,
        extra_handlers: Mapping[str, Any] | None = None,
        extra_agent_programs: Mapping[str, ProgramSpec | dict[str, Any]] | None = None,
    ) -> AgentWorldRuntime:
        handlers = _d3_common_handlers()
        if extra_handlers:
            handlers.update(extra_handlers)
        rt = AgentWorldRuntime(
            world_id=f"d3_{subdir}",
            root_dir=self.tmp_root / subdir,
            participant_id=f"p_{subdir}",
            model_backend=model_backend,
            quota_policy=quota_policy or QuotaPolicy(unit="calls", limit=100.0),
            initial_time=initial_time,
            extra_handlers=handlers,
            extra_agent_programs=extra_agent_programs,
        )
        rt.start(connect_app=False)
        self.addCleanup(rt.stop)
        return rt

    # ------------------------------------------------------------------
    # D3-T1: Explicit inject_tree_ledger injects compact BT + conservation
    #        with action_id provenance & slot order compatibility
    # ------------------------------------------------------------------

    def test_d3_t1_explicit_inject_tree_ledger_and_disable_counterexample(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t1", model_backend=backend, initial_time=30_000.0)

        self.assertIn("inject_tree_ledger", V2_DEFAULT_INJECT_NODE_NAMES)
        seed_by_name = {n["name"]: n for n in V2_T_MIN_NODES}
        self.assertIn("inject_tree_ledger", seed_by_name)
        self.assertEqual(seed_by_name["inject_tree_ledger"]["order"], 35.0)
        self.assertEqual(seed_by_name["inject_tree_ledger"]["invariant"], "soft")

        # 1. Trigger local_field_changed and dynamics_flip; both must inject tree_ledger.
        rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        rt.advance_to_next_flip(raise_on_error=True)
        self.assertEqual(backend.call_count, 2)

        rec_by_id = {r.action_id: r for r in rt.world.execution_records()}
        for ctx_snap in backend.contexts:
            entries = ctx_snap["entries"]
            keys = [e["key"] for e in entries]
            self.assertEqual(keys[0], "local_field")
            self.assertIn("tree_ledger", keys)
            self.assertEqual(keys[-1], "world_overview")
            self.assertLess(keys.index("dynamics"), keys.index("tree_ledger"))
            self.assertLess(keys.index("tree_ledger"), keys.index("world_overview"))

            tl_entry = next(e for e in entries if e["key"] == "tree_ledger")
            # Calibration #2: tree_ledger slice does not duplicate full blackboard dynamics blob.
            self.assertNotIn("blackboard", tl_entry["content"])
            # Clause 7.3 provenance: backed by a real /Agent:写入上下文 execution record.
            rec = rec_by_id.get(tl_entry["action_id"])
            self.assertIsNotNone(rec)
            assert rec is not None
            self.assertEqual(rec.target_path, "/Agent")
            self.assertEqual(rec.program_name, "写入上下文")

            tl = tl_entry["content"]["tree_ledger"]
            bt = tl["behavior_tree"]
            self.assertIsNotNone(bt)
            self.assertEqual(bt["node_count"], len(V2_T_MIN_NODES))
            self.assertIn("inject_local_field", bt["fired_in_tick"])
            self.assertIn("inject_dynamics", bt["fired_in_tick"])

            nodes_by_name = {n["name"]: n for n in bt["nodes"]}
            self.assertEqual(set(nodes_by_name.keys()), set(seed_by_name.keys()))
            for req_key in ("parent", "kind", "order", "enabled", "when", "do", "uses", "slow_weight", "gate_drive", "gate_open"):
                self.assertIn(req_key, nodes_by_name["wake_on_local_field"])
            self.assertEqual(nodes_by_name["proactive_dispatch"].get("selection"), "modulated")
            self.assertIsInstance(nodes_by_name["wake_on_proactive_flip"]["slow_weight"], (int, float))
            self.assertIsInstance(nodes_by_name["wake_on_proactive_flip"]["gate_drive"], (int, float))

            cons = tl["conservation"]
            for ckey in (
                "wake_rate",
                "capacity_rate",
                "shadow_price",
                "global_threshold",
                "marginal_cost",
                "regime",
                "quota_remaining",
                "quota_limit",
            ):
                self.assertIn(ckey, cons)
            self.assertIsNotNone(cons["regime"])
            self.assertEqual(cons["quota_limit"], 100.0)

        # 2. Counterexample: disabling or removing inject_tree_ledger removes the slice completely.
        _, exc_off = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="启停节点",
            args={"name": "inject_tree_ledger", "enabled": False},
        )
        self.assertIsNone(exc_off)
        rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        disabled_keys = [e["key"] for e in backend.contexts[-1]["entries"]]
        self.assertNotIn("tree_ledger", disabled_keys)

        _, exc_rm = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="移除节点",
            args={"name": "inject_tree_ledger"},
        )
        self.assertIsNone(exc_rm)
        rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        removed_keys = [e["key"] for e in backend.contexts[-1]["entries"]]
        self.assertNotIn("tree_ledger", removed_keys)

    # ------------------------------------------------------------------
    # D3-T2: Execution ledger statistics accuracy + repeated_paths
    # ------------------------------------------------------------------

    def test_d3_t2_execution_ledger_stats_and_repeated_paths(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t2", model_backend=backend, initial_time=40_000.0)

        # Suppress immediate auto-decisions while seeding child objects by using a non-empty handler only on explicit ticks.
        # Create two external objects first with a quiet backend, then reset execution_traces to start a crisp ledger count.
        peer_a_id = _create_child_object(rt, "/App/聊天", "peer_a", data={"kind": "conversation", "unread": True})
        noise_1_id = _create_child_object(rt, "/App/朋友圈", "noise_1", data={"kind": "moment", "unread": True})
        peer_b_id = _create_child_object(rt, "/App/聊天", "peer_b", data={"kind": "conversation", "unread": True})

        # Reset execution_traces to a clean slate for exact arithmetic verification.
        _, exc_reset = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{MEMORY_OBJECT_NAME}",
            program_name="写记录",
            args={"key": "execution_traces", "value": []},
        )
        self.assertIsNone(exc_reset)

        # Trace 1: /App/聊天/peer_a -> effective wake (writes memory).
        backend.set_handler(
            lambda ctx, c=None: ModelOutput(
                text="wrote note",
                calls=(ModelCall("/Agent/记忆", "写记录", {"key": "reply_a", "value": "done"}),),
                usage={"calls": 1.0},
            )
        )
        res1 = _trigger_path_change(rt, peer_a_id)
        self.assertTrue(res1["wake_effective"])
        self.assertEqual(res1["trace"]["trigger_paths"], ["/App/聊天/peer_a"])

        # Trace 2: /App/聊天/peer_a -> redundant wake (no world effect).
        backend.set_handler(lambda ctx, c=None: ModelOutput(text="noop", calls=(), usage={"calls": 1.0}))
        res2 = _trigger_path_change(rt, peer_a_id)
        self.assertFalse(res2["wake_effective"])
        self.assertEqual(res2["trace"]["trigger_paths"], ["/App/聊天/peer_a"])

        # Trace 3: /App/朋友圈/noise_1 -> redundant wake before installing nothing filter.
        res3 = _trigger_path_change(rt, noise_1_id)
        self.assertFalse(res3["wake_effective"])
        self.assertEqual(res3["trace"]["trigger_paths"], ["/App/朋友圈/noise_1"])

        # Install a zero-model-cost `nothing` leaf for /App/朋友圈/noise_1 before wake_on_local_field.
        _, exc_add = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "mute_noise_1",
                "parent": "dispatch",
                "before": "wake_on_local_field",
                "when": {"fact": "local_field.changed_paths", "contains": "/App/朋友圈/noise_1"},
                "do": {"nothing": True},
                "about": "absorb noise_1 at zero model cost",
            },
        )
        self.assertIsNone(exc_add)

        # Traces 4 & 5: /App/朋友圈/noise_1 absorbed at zero model cost!
        wakes_before_noise = backend.call_count
        res4 = _trigger_path_change(rt, noise_1_id)
        res5 = _trigger_path_change(rt, noise_1_id)
        self.assertEqual(backend.call_count, wakes_before_noise)
        self.assertFalse(res4["trace"]["woke_oracle"])
        self.assertFalse(res5["trace"]["woke_oracle"])
        self.assertEqual(res4["trace"]["trigger_paths"], ["/App/朋友圈/noise_1"])

        # Now wake on /App/聊天/peer_b and inspect the ledger injected into the oracle context!
        _trigger_path_change(rt, peer_b_id)
        latest_ctx = backend.contexts[-1]
        tl_entry = next(e for e in latest_ctx["entries"] if e["key"] == "tree_ledger")
        ledger = tl_entry["content"]["tree_ledger"]["execution_ledger"]

        # Exact stats over the 5 preceding traces:
        # total=5, woke=3 (1 effective, 2 redundant), zero_model=2 (ratio=0.4), effective_rate=round(1/3, 4)
        self.assertEqual(ledger["total_traces"], 5)
        self.assertEqual(ledger["window_size"], 5)
        self.assertEqual(ledger["woke_count"], 3)
        self.assertEqual(ledger["zero_model_count"], 2)
        self.assertAlmostEqual(ledger["zero_model_ratio"], 0.4, places=4)
        self.assertEqual(ledger["effective_wake_count"], 1)
        self.assertEqual(ledger["redundant_wake_count"], 2)
        self.assertAlmostEqual(ledger["effective_rate"], round(1 / 3, 4), places=4)
        self.assertEqual(ledger["error_count"], 0)
        self.assertEqual(ledger["by_trigger_kind"]["local_field_changed"], 5)
        self.assertEqual(
            ledger["by_wake_node"]["wake_on_local_field"],
            {"wakes": 3, "effective": 1, "redundant": 2},
        )

        # repeated_paths must objectively surface /App/朋友圈/noise_1 (count=3, wakes=1, redundant_wakes=1)
        # and /App/聊天/peer_a (count=2, wakes=2, redundant_wakes=1).
        rep_by_path = {item["path"]: item for item in ledger["repeated_paths"]}
        self.assertEqual(
            rep_by_path["/App/朋友圈/noise_1"],
            {"path": "/App/朋友圈/noise_1", "count": 3, "wakes": 1, "redundant_wakes": 1},
        )
        self.assertEqual(
            rep_by_path["/App/聊天/peer_a"],
            {"path": "/App/聊天/peer_a", "count": 2, "wakes": 2, "redundant_wakes": 1},
        )
        self.assertEqual(ledger["repeated_paths"][0]["path"], "/App/朋友圈/noise_1")
        self.assertEqual(len(ledger["recent_entries"]), 5)
        self.assertEqual(ledger["recent_entries"][-1]["trigger_paths"], ["/App/朋友圈/noise_1"])

    # ------------------------------------------------------------------
    # D3-T3: Memory & context separation (index only, zero body leak)
    # ------------------------------------------------------------------

    def test_d3_t3_memory_context_separation_index_without_body_leak(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t3", model_backend=backend, initial_time=50_000.0)

        sentinel_body = "UNIQUE_SECRET_MEMORY_BODY_94821_MUST_NOT_APPEAR_IN_DEFAULT_CONTEXT"
        _, exc_w = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{MEMORY_OBJECT_NAME}",
            program_name="写记录",
            args={
                "key": "secret_note",
                "value": {"content": sentinel_body, "notes": "long stored memory"},
                "tags": ["private", "draft"],
            },
        )
        self.assertIsNone(exc_w)

        rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        self.assertEqual(backend.call_count, 1)

        seen_ctx = backend.contexts[-1]
        overview_entry = next(e for e in seen_ctx["entries"] if e["key"] == "world_overview")
        mem_summary = overview_entry["content"]["world_overview"]["memory"]

        # Positive: pure index exposes key and tags.
        self.assertIn("secret_note", mem_summary["record_keys"])
        self.assertIn("record_index", mem_summary)
        self.assertIn({"key": "secret_note", "tags": ["private", "draft"]}, mem_summary["record_index"])

        # Counterexample: recent_records is gone and memory body NEVER leaks into default context.
        self.assertNotIn("recent_records", mem_summary)
        serialized_slot = json.dumps(seen_ctx, ensure_ascii=False)
        self.assertNotIn(sentinel_body, serialized_slot)

    # ------------------------------------------------------------------
    # D3-T4: Custom inject leaf selectively assembles memory body & earns credit
    # ------------------------------------------------------------------

    def test_d3_t4_custom_inject_memory_selective_assembly_and_precursor_weight(self) -> None:
        wake_seq = {"n": 0}

        def _effective_handler(ctx: Any, c: Any = None) -> ModelOutput:
            wake_seq["n"] += 1
            return ModelOutput(
                text=f"acted step {wake_seq['n']}",
                calls=(
                    ModelCall(
                        "/Agent/记忆",
                        "写记录",
                        {"key": f"alpha_progress_{wake_seq['n']}", "value": f"step_done_{wake_seq['n']}"},
                    ),
                ),
                usage={"calls": 1.0},
            )

        backend = _RecordingOracleBackend(handler=_effective_handler)
        rt = self._new_runtime("t4", model_backend=backend, initial_time=60_000.0)

        alpha_body = "ALPHA_DESIGN_SPEC_BODY_7731"
        _, exc_mem = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{MEMORY_OBJECT_NAME}",
            program_name="写记录",
            args={"key": "project_alpha", "value": {"spec": alpha_body}, "tags": ["project"]},
        )
        self.assertIsNone(exc_mem)

        # Create a matching task object and a non-matching chat object.
        task_id = _create_child_object(rt, "/App/任务", "alpha_task", data={"kind": "task", "unread": True})
        chat_id = _create_child_object(rt, "/App/聊天", "peer_x", data={"kind": "conversation", "unread": True})

        # Add a custom inject leaf under context_assembly targeting /App/任务/* paths.
        _, exc_add = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "inject_project_mem",
                "parent": "context_assembly",
                "order": 38.0,
                "when": {"fact": "local_field.changed_paths", "matches": "/App/任务/*"},
                "do": {"inject": {"key": "project_mem", "memory_keys": ["project_alpha"]}},
                "about": "load project_alpha memory only when task path changes",
            },
        )
        self.assertIsNone(exc_add)

        # 1. Non-matching path (/App/聊天/peer_x): zero memory body waste in slot.
        _trigger_path_change(rt, chat_id)
        ctx_non_match = backend.contexts[-1]
        self.assertNotIn("project_mem", [e["key"] for e in ctx_non_match["entries"]])
        self.assertNotIn(alpha_body, json.dumps(ctx_non_match, ensure_ascii=False))

        # Baseline weights right before matching wake.
        snap_before = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 90.0, "window_seconds": None},
            oracle_configured=True,
        )
        w_before = {n: snap_before.nodes[n].slow_weight for n in snap_before.nodes}

        # 2. Matching path (/App/任务/alpha_task): project_alpha body is injected directly with provenance.
        res_match = _trigger_path_change(rt, task_id)
        self.assertTrue(res_match["wake_effective"])
        ctx_match = backend.contexts[-1]
        pm_entry = next(e for e in ctx_match["entries"] if e["key"] == "project_mem")
        self.assertEqual(pm_entry["content"]["memory"]["project_alpha"]["value"]["spec"], alpha_body)

        rec_by_id = {r.action_id: r for r in rt.world.execution_records()}
        self.assertEqual(rec_by_id[pm_entry["action_id"]].program_name, "写入上下文")

        # 3. Custom inject_project_mem gains causal slow_weight, while default injects
        #    (including inject_tree_ledger) are NOT spammed.
        w_after = {n: v["slow_weight"] for n, v in res_match["dynamics"]["nodes"].items()}
        self.assertGreater(w_after["inject_project_mem"], w_before["inject_project_mem"])
        for default_inj in V2_DEFAULT_INJECT_NODE_NAMES:
            self.assertEqual(w_after[default_inj], w_before[default_inj])

    # ------------------------------------------------------------------
    # D3-T5: Permission gate counterexample (clause 1.7)
    # ------------------------------------------------------------------

    def test_d3_t5_permission_gate_blocks_unauthorized_memory_ledger(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t5", model_backend=backend, initial_time=70_000.0)

        # Record a trace containing a sensitive path first.
        sens_id = _create_child_object(rt, "/App/聊天", "sensitive_peer", data={"kind": "conversation", "unread": True})
        _trigger_path_change(rt, sens_id)

        # Revoke /Agent's execute permission on /Agent/记忆:读记录 (clause 1.7).
        _, exc_perm = _exec_as(
            rt,
            caller_path="/Agent/记忆",
            target_path=f"/Agent/{MEMORY_OBJECT_NAME}",
            program_name="修改自身权限",
            args={
                "permissions": PermissionPolicy(
                    default_read="deny",
                    default_execute="deny",
                    rules=(
                        PermissionRule(operation="read", program="*", caller="/Agent", decision="allow"),
                        PermissionRule(operation="execute", program="读记录", caller="/Agent", decision="deny"),
                        PermissionRule(operation="execute", program="写记录", caller="/Agent", decision="allow"),
                    ),
                ).to_dict()
            },
        )
        self.assertIsNone(exc_perm)

        # Trigger wake: inject_tree_ledger must NOT crash and must NOT bypass permission.
        rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        latest_ctx = backend.contexts[-1]
        tl_entry = next(e for e in latest_ctx["entries"] if e["key"] == "tree_ledger")
        tl = tl_entry["content"]["tree_ledger"]
        self.assertIsNotNone(tl["behavior_tree"])
        self.assertIsNotNone(tl["conservation"])
        self.assertIsNone(tl["execution_ledger"])
        self.assertNotIn("sensitive_peer", json.dumps(tl, ensure_ascii=False))

    # ------------------------------------------------------------------
    # D3-T6: Objective protocol prompt completeness & zero-nudge audit
    # ------------------------------------------------------------------

    def test_d3_t6_neutral_protocol_prompt_completeness_and_zero_nudge(self) -> None:
        prompt = NEUTRAL_PROTOCOL_PROMPT
        lower = prompt.lower()

        # Positive: objective behavior tree reference, syntax, fields, 6 actions, and trigger kinds.
        required_tokens = (
            "/Agent/行为树",
            "查节点",
            "移动节点",
            "版本日志",
            "回滚提交",
            "commit_ref",
            "all",
            "any",
            "matches",
            "contains",
            "local_field.changed_paths",
            "local_field.by_path",
            "agent_state.skill_results",
            "dynamics.nodes",
            "proactive_dispatch",
            "dynamics_flip",
            "local_field_changed",
            '"wake"',
            '"inject"',
            '"skill"',
            '"remind"',
            '"stop"',
            '"nothing"',
            "$bb",
        )
        for token in required_tokens:
            self.assertIn(token, prompt, f"Missing objective protocol reference token: {token!r}")

        # Counterexample: zero C2 scripted checklist terms and zero behavioral nudges/imperatives.
        forbidden_phrases = (
            "十五项",
            "MomoTalk",
            "主动对话",
            "活人感",
            "选择性沉默",
            "性格分化",
            "顺手晒出来",
            "分寸感",
            "主动聊天",
            "你应该改树",
            "建议你",
            "为了省钱",
            "请改树",
            "请主动",
            "you should edit",
            "you should wrap",
            "you should",
            "please modify the behavior tree",
            "remember to update your tree",
            "save quota",
            "save cost",
        )
        for phrase in forbidden_phrases:
            self.assertNotIn(phrase.lower(), lower, f"Forbidden nudge/script phrase in prompt: {phrase!r}")

    # ------------------------------------------------------------------
    # D3-T7: Protocol manual syntax works verbatim against /Agent/行为树
    #        including 添加节点, 包裹节点, 查节点, 移动节点, and 回滚提交
    # ------------------------------------------------------------------

    def test_d3_t7_protocol_manual_syntax_end_to_end_and_git_revert(self) -> None:
        backend = _RecordingOracleBackend()

        def echo_skill(ctx, args):
            return {"echo": args.get("kind_seen"), "ok": True}

        rt = self._new_runtime(
            "t7",
            model_backend=backend,
            initial_time=80_000.0,
            extra_handlers={"d3.echo_skill": echo_skill},
            extra_agent_programs={
                "echo_skill": ProgramSpec(name="echo_skill", mode="handler", handler="d3.echo_skill"),
            },
        )

        # Seed a memory record and an unread object.
        _, exc_m = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{MEMORY_OBJECT_NAME}",
            program_name="写记录",
            args={"key": "kb_1", "value": "manual_verified"},
        )
        self.assertIsNone(exc_m)
        noise_id = _create_child_object(rt, "/App/朋友圈", "spam_1", data={"kind": "moment", "unread": True})

        # 1. `matches` + `nothing` absorber leaf under dispatch (using `before`).
        rec1, exc1 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "drop_moments_spam",
                "parent": "dispatch",
                "before": "wake_on_local_field",
                "when": {"fact": "local_field.changed_paths", "matches": "/App/朋友圈/*"},
                "do": {"nothing": True},
                "about": "absorb moments spam",
            },
        )
        self.assertIsNone(exc1)
        self.assertEqual(rec1.result["node"]["name"], "drop_moments_spam")

        # 2. `by_path` + `memory_keys` custom inject leaf under context_assembly.
        _, exc2 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "inject_kb_on_unread",
                "parent": "context_assembly",
                "order": 36.0,
                "when": {"fact": "local_field.by_path./App/朋友圈/spam_1.state", "is": "unread"},
                "do": {"inject": {"key": "kb_slice", "memory_keys": ["kb_1"]}},
            },
        )
        self.assertIsNone(exc2)

        # 3. `包裹节点` (sequence) + `skill` using `{"$bb": "..."}` reference.
        _, exc3 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="包裹节点",
            args={
                "target": "wake_on_local_field",
                "wrapper_name": "passive_seq",
                "kind": "sequence",
                "when": {"fact": "trigger.kind", "is": "local_field_changed"},
            },
        )
        self.assertIsNone(exc3)
        _, exc4 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "skill_echo_trigger",
                "parent": "passive_seq",
                "before": "wake_on_local_field",
                "when": {"always": True},
                "do": {"skill": "/Agent:echo_skill", "args": {"kind_seen": {"$bb": "trigger.kind"}}},
            },
        )
        self.assertIsNone(exc4)

        # 4. Add a proactive child under proactive_dispatch with gate_open & refractory_ok.
        _, exc5 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="添加节点",
            args={
                "name": "proactive_explore",
                "parent": "proactive_dispatch",
                "order": 120.0,
                "tags": ["proactive"],
                "when": {
                    "all": [
                        {"fact": "trigger.kind", "is": "dynamics_flip"},
                        {"fact": "dynamics.nodes.proactive_explore.gate_open", "is": True},
                        {"fact": "dynamics.nodes.proactive_explore.refractory_ok", "is": True},
                    ]
                },
                "do": {"wake": True},
            },
        )
        self.assertIsNone(exc5)

        # 5. `查节点` & `移动节点` work cleanly.
        rec_get, exc_get = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="查节点",
            args={"name": "proactive_explore"},
        )
        self.assertIsNone(exc_get)
        self.assertTrue(rec_get.result["found"])
        _, exc_mv = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="移动节点",
            args={"name": "proactive_explore", "order": 90.0},
        )
        self.assertIsNone(exc_mv)

        # Verify live tick executes `drop_moments_spam` at zero model cost, and `passive_seq` executes `skill_echo_trigger`.
        wakes_before = backend.call_count
        res_spam = _trigger_path_change(rt, noise_id)
        self.assertEqual(res_spam["status"], SUCCESS)
        self.assertEqual(backend.call_count, wakes_before)
        self.assertIn("drop_moments_spam", res_spam["trace"]["taken_nodes"])

        res_passive = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        self.assertEqual(backend.call_count, wakes_before + 1)
        self.assertEqual(res_passive["skill_results"][0]["result"]["echo"], "local_field_changed")

        # 6. `版本日志` + `回滚提交` using exact manual parameter `"commit_ref"` cleanly reverts last mutation.
        rec_log, exc_log = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="版本日志",
            args={"limit": 5},
        )
        self.assertIsNone(exc_log)
        latest_sha = rec_log.result["log"][0]["sha"]
        self.assertTrue(latest_sha)

        rec_rev, exc_rev = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="回滚提交",
            args={"commit_ref": latest_sha},
        )
        self.assertIsNone(exc_rev)
        self.assertTrue(rec_rev.result["git"]["clean"])
        # Order of proactive_explore reverted back from 90.0 to 120.0.
        rec_after, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BEHAVIOR_TREE_OBJECT_NAME}",
            program_name="查节点",
            args={"name": "proactive_explore"},
        )
        self.assertEqual(rec_after.result["node"]["order"], 120.0)


if __name__ == "__main__":
    unittest.main()
