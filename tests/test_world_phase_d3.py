"""Phase D3 verification tests: mechanical Behavior Tree self-maintenance closure,
memory-vs-context index separation, Windows >4KB async stdin anti-deadlock, and
objective neutral protocol manual calibration.

Covers spec clauses 3.7, 7.2, 7.3, 8.2, 8.3, 9.3, 9.4, and 9.5 (test matrix D3-T1..T8).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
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

from harness.sdk import RequestCancellation
from harness_agent.tree.evolution import BLANK_MODEL_SYSTEM_PROMPT
from harness_agent.tree.tree_git import V2_T_MIN_NODES
from harness_agent.world import (
    NEUTRAL_PROTOCOL_PROMPT,
    AgentWorldRuntime,
    CodexSubscriptionBackend,
    MechanicalTreeMaintenancePolicy,
    ModelCall,
    ModelCancelledError,
    ModelOutput,
    NullTreeMaintenancePolicy,
    ProgramSpec,
    QuotaPolicy,
    StructuredChatModelBackend,
    TreeMaintenancePolicy,
)
from harness_agent.world.app_objects import build_app_handlers


class _RecordingOracleBackend:
    """Thread-safe test ModelBackend capturing invocation contexts (both wake and blank_json)."""

    def __init__(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        self._lock = threading.Lock()
        self._handler = handler
        self.contexts: list[Any] = []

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
        return ModelOutput(text="ok", calls=(), usage={"calls": 1.0})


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


def _d3_test_handlers() -> dict[str, Any]:
    """Isolated test handlers allowing creation/updating of signal objects under /App/*
    and offline stubbing of /App/朋友圈:读, /App/聊天:发一条消息, /App/Terminal:执行一条命令."""
    base_app = build_app_handlers(lambda: None)
    call_log: dict[str, int] = {"moments_read": 0, "chat_send": 0, "term_exec": 0}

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
            ev_type = str(args.get("type") or "")
            if ev_type == "_d3.mkchild":
                return mkchild(ctx, args)
            if ev_type == "_d3.set_data":
                return set_data(ctx, args)
            return base_fn(ctx, args)

        return _handler

    def moments_read_stub(ctx, args):
        call_log["moments_read"] += 1
        return {
            "items": [
                {"moment_id": "m_latest", "author": "peer_b", "text": "hello feed"},
            ],
            "read_seq": call_log["moments_read"],
            "limit": args.get("limit", 10),
        }

    def chat_send_stub(ctx, args):
        call_log["chat_send"] += 1
        ctx.write_data("last_sent_seq", call_log["chat_send"])
        return {"sent": True, "seq": call_log["chat_send"], "text": args.get("text", "")}

    def term_exec_stub(ctx, args):
        call_log["term_exec"] += 1
        ctx.write_data("last_exec_seq", call_log["term_exec"])
        return {"returncode": 0, "seq": call_log["term_exec"], "stdout": "done"}

    handlers: dict[str, Any] = {
        "d3.mkchild": mkchild,
        "d3.set_data": set_data,
        "app.moments.read": moments_read_stub,
        "app.talk.send_message": chat_send_stub,
        "app.terminal.exec": term_exec_stub,
    }
    for key in (
        "app.talk.sync_event",
        "app.group.sync_event",
        "app.moments.sync_event",
        "app.calendar.sync_event",
        "app.tasks.sync_event",
    ):
        handlers[key] = _wrap_sync(base_app[key])
    return handlers


def _create_signal_child(
    rt: AgentWorldRuntime,
    parent_path: str,
    name: str,
    *,
    data: dict[str, Any] | None = None,
) -> str:
    parent_id = rt.world.resolve_path(parent_path)
    assert parent_id is not None, f"Missing parent {parent_path!r}"
    parent_obj = rt.world.get_object(parent_id)
    progs: dict[str, Any] = {
        "_d3_mkchild": ProgramSpec(name="_d3_mkchild", mode="handler", handler="d3.mkchild").to_dict(),
        "_d3_set_data": ProgramSpec(name="_d3_set_data", mode="handler", handler="d3.set_data").to_dict(),
    }
    if "_d3_mkchild" in parent_obj.programs:
        rec, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="_d3_mkchild",
            args={"name": name, "data": data or {}, "programs": progs},
        )
    else:
        rec, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="sync_event",
            args={"type": "_d3.mkchild", "name": name, "data": data or {}, "programs": progs},
        )
    assert exc is None, f"Failed to create child {parent_path}/{name}: {exc}"
    return str(rec.result["object_id"])


def _set_signal_data(rt: AgentWorldRuntime, obj_path: str, updates: dict[str, Any]) -> None:
    obj_id = rt.world.resolve_path(obj_path)
    assert obj_id is not None, f"Missing object {obj_path!r}"
    obj = rt.world.get_object(obj_id)
    if "_d3_set_data" in obj.programs:
        _, exc = _exec_as(
            rt,
            caller_path=obj_path,
            target_path=obj_path,
            program_name="_d3_set_data",
            args={"updates": updates},
        )
    else:
        _, exc = _exec_as(
            rt,
            caller_path=obj_path,
            target_path=obj_path,
            program_name="sync_event",
            args={"type": "_d3.set_data", "updates": updates},
        )
    assert exc is None, f"Failed to update {obj_path}: {exc}"


def _trigger_path_delta(rt: AgentWorldRuntime, obj_path: str) -> dict[str, Any]:
    """Build a genuine local_field_changed trigger delta for an existing local signal object."""
    oid = rt.world.resolve_path(obj_path)
    assert oid is not None, f"Missing path {obj_path!r}"
    return {
        "kind": "local_field_changed",
        "source": "local_field",
        "delta": {
            "moved": False,
            "added": [],
            "updated": [{"source_id": oid}],
            "removed": [],
        },
    }


def _read_current_bb_view(rt: AgentWorldRuntime, obj_path: str) -> dict[str, Any]:
    """Sync /Agent/黑板 with current local_field and return its pure BT view (no wake)."""
    agent_id = rt.world.resolve_path("/Agent")
    assert agent_id is not None
    lf = rt.world.observe_local_field(agent_id).to_dict()
    rec, exc = _exec_as(
        rt,
        caller_path="/Agent",
        target_path="/Agent/黑板",
        program_name="同步观测",
        args={
            "local_field": lf,
            "location_path": rt.world.canonical_path(rt.world.current_location_of(agent_id)),
            "trigger": _trigger_path_delta(rt, obj_path),
        },
    )
    assert exc is None, f"Blackboard sync failed: {exc}"
    return copy.deepcopy(rec.result["view"])


class TestWorldPhaseD3(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_phase_d3_")
        self.tmp_root = Path(self._tmp.name)
        self._runtimes: list[AgentWorldRuntime] = []

    def tearDown(self) -> None:
        for rt in self._runtimes:
            try:
                rt.stop()
            except Exception:
                pass
        self._tmp.cleanup()

    def _new_runtime(
        self,
        name: str,
        *,
        model_backend: Any = None,
        initial_time: float = 10_000.0,
        maintenance_policy: TreeMaintenancePolicy | None = None,
        extra_handlers: Mapping[str, Any] | None = None,
        agent_profile: Mapping[str, Any] | None = None,
        max_oracle_steps: int = 1,
    ) -> AgentWorldRuntime:
        handlers = _d3_test_handlers()
        if extra_handlers:
            handlers.update(extra_handlers)
        rt = AgentWorldRuntime(
            world_id=f"w_{name}",
            root_dir=self.tmp_root / name,
            participant_id=f"agent_{name}",
            model_backend=model_backend,
            initial_time=initial_time,
            quota_policy=QuotaPolicy(unit="calls", limit=500.0, window_seconds=None),
            maintenance_policy=maintenance_policy,
            extra_handlers=handlers,
            agent_profile=agent_profile,
            max_oracle_steps=max_oracle_steps,
        )
        rt.start(connect_app=False)
        self._runtimes.append(rt)
        return rt

    # ------------------------------------------------------------------
    # D3-T1: Ordinary wake minimal 4 slices + memory index separation (anti-leak)
    # ------------------------------------------------------------------

    def test_d3_t1_ordinary_wake_minimal_and_memory_index_no_body_leak(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t1", model_backend=backend)
        secret_body = "TOP_SECRET_MEMORY_BODY_VALUE_987654321_MUST_NOT_LEAK"

        rec, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="写记录",
            args={
                "key": "secret_note",
                "value": secret_body,
                "tags": ["private", "alpha"],
            },
        )
        self.assertIsNone(exc)
        self.assertEqual(rec.status, "ok")

        # 1. Ordinary local_field_changed wake (creating signal child triggers watcher wake automatically)
        _create_signal_child(rt, "/App/朋友圈", "topic_a", data={"status": "active", "rev": 1})
        self.assertGreaterEqual(backend.call_count, 1)
        calls_after_passive = backend.call_count

        # 2. Ordinary dynamics_flip wake
        rt.advance_to_next_flip(raise_on_error=True)
        self.assertGreater(backend.call_count, calls_after_passive)

        for ctx_snap in backend.contexts:
            entries = ctx_snap["entries"]
            keys = [e["key"] for e in entries]
            # Strictly the 4 minimal seed slices; NO full behavior tree or execution ledger injection.
            self.assertEqual(keys, ["local_field", "host_metrics", "dynamics", "world_overview"])
            overview = entries[-1]["content"]["world_overview"]
            mem_summary = overview["memory"]
            self.assertIn("secret_note", mem_summary["record_keys"])
            self.assertIn("record_index", mem_summary)
            self.assertNotIn("recent_records", mem_summary)
            idx_rows = {row["key"]: row for row in mem_summary["record_index"]}
            self.assertIn("secret_note", idx_rows)
            self.assertEqual(idx_rows["secret_note"].get("tags"), ["private", "alpha"])
            self.assertNotIn("value", idx_rows["secret_note"])

            # Anti-leak counterexample: secret memory value never appears anywhere in the wake slot.
            serialized = json.dumps(ctx_snap, ensure_ascii=False)
            self.assertNotIn(secret_body, serialized)
            # Behavior tree overview stays minimal metadata only (no full node definitions or traces).
            bt_summary = overview["behavior_tree"]
            self.assertNotIn("nodes", bt_summary)
            self.assertIn("node_names", bt_summary)

    # ------------------------------------------------------------------
    # D3-T2: 0-model mechanical noise absorption (nothing + wrap), counterexamples & Git revert
    # ------------------------------------------------------------------

    def test_d3_t2_zero_model_mechanical_noise_absorption_counterexamples_and_revert(self) -> None:
        backend = _RecordingOracleBackend(
            handler=lambda _ctx, _cancel: ModelOutput(text="nothing to do", calls=(), usage={"calls": 1.0})
        )
        policy = MechanicalTreeMaintenancePolicy(noise_repeat_threshold=3)
        rt = self._new_runtime("t2", model_backend=backend, maintenance_policy=policy)

        _create_signal_child(rt, "/App/朋友圈", "noise_feed", data={"state": "idle", "seq": 1})
        # Reset backend count after initial signal creation (creation itself triggers local_field once!)
        # Drive explicit ticks cleanly to test exact streak counting.
        initial_head = rt.behavior_tree.git_status()["head"]
        # Clear any creation-triggered wake by starting fresh count on a second path or counting from here:
        _create_signal_child(rt, "/App/朋友圈", "noise_feed_clean", data={"state": "idle", "seq": 0})
        policy._redundant_streaks.clear()
        calls_before = backend.call_count

        # 3 consecutive redundant wakes on /App/朋友圈/noise_feed_clean (model NEVER calls /Agent/行为树)
        results = []
        for i in range(1, 4):
            _set_signal_data(rt, "/App/朋友圈/noise_feed_clean", {"state": "idle", "seq": i})
            # Note: _set_signal_data triggers local_field automatically via watcher!
        # Let's check exact wake count and tree evolution from those 3 signals!
        calls_after_3 = backend.call_count
        self.assertEqual(calls_after_3 - calls_before, 3)

        # Verify mechanical maintenance wrapped wake_on_local_field and added a nothing leaf
        # AND check the 3rd trace strictly preserved wake_effective=False and tree_evolved_by_oracle=False!
        mem_rec, mem_exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertIsNone(mem_exc)
        traces = mem_rec.result["value"]
        last_wake_trace = [t for t in traces if t["woke_oracle"]][-1]
        self.assertFalse(last_wake_trace["wake_effective"])
        self.assertFalse(last_wake_trace["tree_evolved_by_oracle"])
        self.assertIn("/App/朋友圈/noise_feed_clean", last_wake_trace["trigger_paths"])

        head_after_absorb = rt.behavior_tree.git_status()["head"]
        self.assertNotEqual(head_after_absorb, initial_head)
        silence_leaves = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("mech_silence_") and n.get("do") == {"nothing": True}
        ]
        self.assertEqual(len(silence_leaves), 1)
        absorbed_leaf = silence_leaves[0]
        self.assertEqual(absorbed_leaf["parent"], "wake_on_local_field_router")

        # 4th and 5th signals on /App/朋友圈/noise_feed_clean hit `nothing` -> ZERO additional model calls!
        for i in range(4, 6):
            _set_signal_data(rt, "/App/朋友圈/noise_feed_clean", {"state": "idle", "seq": i})
        self.assertEqual(backend.call_count, calls_after_3)

        # Counterexample 1: ephemeral one-off message IDs generalize to `/App/聊天/peer_a/*` (never hardcode msg_001)
        # Move /Agent one hop into /App so depth-4 /App/聊天/peer_a/msg_* is within 3 hops of locality.
        _, mv_exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="移动",
            args={"target": "App"},
        )
        self.assertIsNone(mv_exc)
        _create_signal_child(rt, "/App/聊天", "peer_a", data={"status": "active"})
        for mid in ("msg_001", "msg_002", "msg_003"):
            _create_signal_child(rt, "/App/聊天/peer_a", mid, data={"status": "idle"})
        peer_leaves = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("mech_silence_") and n["name"] != absorbed_leaf["name"]
        ]
        self.assertEqual(len(peer_leaves), 1)
        peer_when_json = json.dumps(peer_leaves[0]["when"], ensure_ascii=False)
        self.assertIn("/App/聊天/peer_a/*", peer_when_json)
        self.assertNotIn("msg_001", peer_when_json)
        self.assertNotIn("msg_003", peer_when_json)
        # 4th ephemeral message msg_004 is absorbed at 0 model cost!
        calls_before_msg4 = backend.call_count
        _create_signal_child(rt, "/App/聊天/peer_a", "msg_004", data={"status": "idle"})
        self.assertEqual(backend.call_count, calls_before_msg4)

        # Counterexample 2: pathless local_field_changed, top-level /App/<cap>, and dynamics_flip are NEVER silenced
        head_before_ce = rt.behavior_tree.git_status()["head"]
        for _ in range(4):
            r_wild = rt.tick_agent(
                trigger={"kind": "local_field_changed", "source": "local_field"},
                raise_on_error=True,
            )
            self.assertFalse(r_wild["maintenance"]["mutated"])
        for _ in range(4):
            r_cap = rt.tick_agent(
                trigger=_trigger_path_delta(rt, "/App/Terminal"),
                raise_on_error=True,
            )
            self.assertFalse(r_cap["maintenance"]["mutated"])
        for _ in range(4):
            r_flip = rt.tick_agent(
                trigger={"kind": "dynamics_flip", "source": "host_metric"},
                raise_on_error=True,
            )
            self.assertFalse(r_flip["maintenance"]["mutated"])
        self.assertEqual(rt.behavior_tree.git_status()["head"], head_before_ce)

        # Git rollback via /Agent/行为树:回滚提交(commit_ref=...) restores waking on noise_feed_clean
        rev_rec, rev_exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": head_after_absorb},
        )
        self.assertIsNone(rev_exc)
        self.assertEqual(rev_rec.status, "ok")
        self.assertIsNone(rt.behavior_tree.node(absorbed_leaf["name"]))
        calls_before_after_revert = backend.call_count
        _set_signal_data(rt, "/App/朋友圈/noise_feed_clean", {"state": "idle", "seq": 99})
        self.assertEqual(backend.call_count, calls_before_after_revert + 1)

    # ------------------------------------------------------------------
    # D3-T3: 0-model-first counterexample split + stateless blank-model fallback
    # ------------------------------------------------------------------

    def test_d3_t3_counterexample_split_mechanical_first_and_stateless_blank_fallback(self) -> None:
        blank_requests: list[dict[str, Any]] = []
        blank_reply_holder: dict[str, str] = {"text": ""}

        def _handler(ctx: Any, _cancel: Any) -> ModelOutput:
            if isinstance(ctx, Mapping) and ctx.get("mode") == "blank_json":
                blank_requests.append(copy.deepcopy(dict(ctx)))
                return ModelOutput(text=blank_reply_holder["text"], calls=(), usage={"calls": 1.0})
            return ModelOutput(text="silent", calls=(), usage={"calls": 1.0})

        backend = _RecordingOracleBackend(handler=_handler)
        policy = MechanicalTreeMaintenancePolicy(noise_repeat_threshold=2)
        rt = self._new_runtime(
            "t3",
            model_backend=backend,
            maintenance_policy=policy,
            agent_profile={"display_name": "SecretPersonaName", "persona_summary": "secret bio"},
        )

        # Case 1: 0-model mechanical counterexample split (same path, status="idle" -> state="idle" vs status="alert" -> state="alert")
        _create_signal_child(rt, "/App/朋友圈", "status_feed", data={"status": "idle", "seq": 1})
        _set_signal_data(rt, "/App/朋友圈/status_feed", {"status": "idle", "seq": 2})

        silence_leaves = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("mech_silence_") and n.get("do") == {"nothing": True}
        ]
        self.assertEqual(len(silence_leaves), 1)
        leaf_name = silence_leaves[0]["name"]

        # Build genuine counterexample view with state="alert" on the same path
        _set_signal_data(rt, "/App/朋友圈/status_feed", {"status": "alert", "seq": 3})
        ce_view = _read_current_bb_view(rt, "/App/朋友圈/status_feed")
        calls_before_split = backend.call_count

        split_res = rt.handle_counterexample_split(
            leaf_name=leaf_name,
            counterexample_view=ce_view,
            raise_on_error=True,
        )
        self.assertTrue(split_res["mutated"])
        self.assertEqual(len(split_res["actions"]), 1)
        act1 = split_res["actions"][0]
        self.assertTrue(act1["applied"])
        self.assertFalse(act1["blank_model_used"])
        # Strictly 0 model calls!
        self.assertEqual(backend.call_count, calls_before_split)
        self.assertEqual(len(blank_requests), 0)

        # Verify live routing: status="idle" -> nothing (0 model calls); status="alert" -> wake!
        _set_signal_data(rt, "/App/朋友圈/status_feed", {"status": "idle", "seq": 4})
        self.assertEqual(backend.call_count, calls_before_split)
        _set_signal_data(rt, "/App/朋友圈/status_feed", {"status": "alert", "seq": 5})
        self.assertEqual(backend.call_count, calls_before_split + 1)

        # Case 2: Pure free-text prose counterexample (mechanical rule cannot separate -> stateless blank fallback)
        _create_signal_child(
            rt,
            "/App/朋友圈",
            "prose_feed",
            data={"status": "active", "title": "casual weather chatter today", "seq": 1},
        )
        _set_signal_data(
            rt,
            "/App/朋友圈/prose_feed",
            {"status": "active", "title": "casual weather chatter today", "seq": 2},
        )
        prose_leaves = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("mech_silence_")
            and n["name"] != leaf_name
            and n.get("do") == {"nothing": True}
        ]
        self.assertEqual(len(prose_leaves), 1)
        prose_leaf = prose_leaves[0]["name"]

        _set_signal_data(
            rt,
            "/App/朋友圈/prose_feed",
            {"status": "active", "title": "CRITICAL outage alert needs review", "seq": 3},
        )
        prose_ce_view = _read_current_bb_view(rt, "/App/朋友圈/prose_feed")
        head_before_bad_blank = rt.behavior_tree.git_status()["head"]

        # 2a. Counterexample: blank model returns a non-generalizable UUID predicate -> HARD REJECTED!
        blank_reply_holder["text"] = json.dumps(
            {
                "discriminating_when": {
                    "fact": "local_field.by_path./App/朋友圈/prose_feed.summary.title",
                    "contains": "550e8400-e29b-41d4-a716-446655440000",
                }
            }
        )
        bad_split = rt.handle_counterexample_split(
            leaf_name=prose_leaf,
            counterexample_view=prose_ce_view,
            raise_on_error=True,
        )
        self.assertFalse(bad_split["mutated"])
        self.assertTrue(bad_split["actions"][0]["blank_model_used"])
        self.assertEqual(rt.behavior_tree.git_status()["head"], head_before_bad_blank)

        # 2b. Valid generalizable predicate from blank model -> verified & applied!
        blank_reply_holder["text"] = json.dumps(
            {
                "discriminating_when": {
                    "fact": "local_field.by_path./App/朋友圈/prose_feed.summary.title",
                    "contains": "CRITICAL",
                }
            }
        )
        good_split = rt.handle_counterexample_split(
            leaf_name=prose_leaf,
            counterexample_view=prose_ce_view,
            raise_on_error=True,
        )
        self.assertTrue(good_split["mutated"])
        self.assertTrue(good_split["actions"][0]["blank_model_used"])
        self.assertNotEqual(rt.behavior_tree.git_status()["head"], head_before_bad_blank)

        # Audit blank model request: strictly persona-free, no whole tree, no chat history
        self.assertGreaterEqual(len(blank_requests), 2)
        last_req = blank_requests[-1]
        self.assertEqual(last_req["mode"], "blank_json")
        self.assertEqual(last_req["system"], BLANK_MODEL_SYSTEM_PROMPT)
        self.assertNotIn("SecretPersonaName", last_req["prompt"])
        self.assertNotIn("secret bio", last_req["prompt"])
        self.assertNotIn("inject_world_overview", last_req["prompt"])
        self.assertNotIn("proactive_dispatch", last_req["prompt"])

        # Live routing after blank-model split: casual -> nothing, CRITICAL -> wake!
        calls_after_good_split = backend.call_count
        _set_signal_data(
            rt,
            "/App/朋友圈/prose_feed",
            {"status": "active", "title": "casual weekend update", "seq": 4},
        )
        self.assertEqual(backend.call_count, calls_after_good_split)
        _set_signal_data(
            rt,
            "/App/朋友圈/prose_feed",
            {"status": "active", "title": "CRITICAL database disk full", "seq": 5},
        )
        self.assertEqual(backend.call_count, calls_after_good_split + 1)

        # Verify CodexSubscriptionBackend and StructuredChatModelBackend both honor blank_json mode
        captured_codex_cmds: list[list[str]] = []

        def _fake_codex_runner(cmd, prompt_text, output_path, cancellation, timeout):
            captured_codex_cmds.append(list(cmd))
            return 0, '{"discriminating_when": {"fact": "local_field.alert_paths", "contains": "/App/x"}}', "", ""

        codex_b = CodexSubscriptionBackend(codex_bin="codex-fake", command_runner=_fake_codex_runner)
        codex_out = codex_b.invoke({"mode": "blank_json", "system": BLANK_MODEL_SYSTEM_PROMPT, "prompt": "split"})
        self.assertEqual(codex_out.metadata["mode"], "blank_json")
        self.assertIn("discriminating_when", codex_out.text)
        # No WORLD_CALL_OUTPUT_SCHEMA forced in blank_json mode unless explicitly provided
        self.assertNotIn("--output-schema", captured_codex_cmds[0])

        class _FakeChat:
            def __init__(self) -> None:
                self.seen_system = ""

            def complete(self, system, messages, *, cancellation=None):
                self.seen_system = system
                return type("R", (), {"text": '{"discriminating_when":{"fact":"a","is":1}}', "usage": {"calls": 1.0}})()

        fc = _FakeChat()
        scb = StructuredChatModelBackend(fc)
        scb_out = scb.invoke({"mode": "blank_json", "system": BLANK_MODEL_SYSTEM_PROMPT, "prompt": "split"})
        self.assertEqual(fc.seen_system, BLANK_MODEL_SYSTEM_PROMPT)
        self.assertIn("discriminating_when", scb_out.text)

    # ------------------------------------------------------------------
    # D3-T4: 0-model solidification of memory inject & safe readonly skill + Gate 0 block
    # ------------------------------------------------------------------

    def test_d3_t4_solidify_memory_inject_readonly_skill_and_gate0_block(self) -> None:
        step_state = {"phase": "mem", "counter": 0}

        def _oracle(ctx: Any, _cancel: Any) -> ModelOutput:
            step_state["counter"] += 1
            n = step_state["counter"]
            phase = step_state["phase"]
            if phase == "mem":
                return ModelOutput(
                    text="read pref and note",
                    calls=(
                        ModelCall("/Agent/记忆", "读记录", {"key": "pref_style"}),
                        ModelCall("/Agent/记忆", "写记录", {"key": f"work_{n}", "value": f"done_{n}"}),
                    ),
                    usage={"calls": 1.0},
                )
            if phase == "mem_after":
                # Model does NOT call 读记录 anymore; it still performs substantive work so wake_effective=True
                return ModelOutput(
                    text="used injected pref directly",
                    calls=(
                        ModelCall("/Agent/记忆", "写记录", {"key": f"work_{n}", "value": f"used_auto_{n}"}),
                    ),
                    usage={"calls": 1.0},
                )
            if phase == "skill":
                return ModelOutput(
                    text="read moments and note",
                    calls=(
                        ModelCall("/App/朋友圈", "读", {"limit": 5}),
                        ModelCall("/Agent/记忆", "写记录", {"key": f"feed_note_{n}", "value": f"ok_{n}"}),
                    ),
                    usage={"calls": 1.0},
                )
            if phase == "skill_after":
                return ModelOutput(
                    text="used prefetched moments",
                    calls=(
                        ModelCall("/Agent/记忆", "写记录", {"key": f"feed_note_{n}", "value": f"prefetched_{n}"}),
                    ),
                    usage={"calls": 1.0},
                )
            # Gate 0 danger phase: irreversible / side-effect actions
            return ModelOutput(
                text="send and exec",
                calls=(
                    ModelCall("/App/聊天", "发一条消息", {"participant_id": "peer_a", "text": f"hi {n}"}),
                    ModelCall("/App/Terminal", "执行一条命令", {"command": "echo hi"}),
                ),
                usage={"calls": 1.0},
            )

        backend = _RecordingOracleBackend(handler=_oracle)
        policy = MechanicalTreeMaintenancePolicy(solidify_repeat_threshold=2)
        rt = self._new_runtime("t4", model_backend=backend, maintenance_policy=policy)

        # Store stable preference record in /Agent/记忆
        _, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="写记录",
            args={"key": "pref_style", "value": "CONCISE_BULLET_STYLE_XYZ"},
        )
        self.assertIsNone(exc)

        # 1. Memory inject solidification (2 effective wakes reading pref_style on /App/朋友圈/design_topic)
        _create_signal_child(rt, "/App/朋友圈", "design_topic", data={"state": "active", "seq": 1})
        _set_signal_data(rt, "/App/朋友圈/design_topic", {"state": "active", "seq": 2})

        auto_mem_nodes = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("auto_mem_") and n.get("parent") == "context_assembly"
        ]
        self.assertEqual(len(auto_mem_nodes), 1)
        mem_node_name = auto_mem_nodes[0]["name"]
        self.assertEqual(auto_mem_nodes[0]["do"]["inject"]["memory_keys"], ["pref_style"])
        # Order calibration: strictly between inject_local_field (10) and inject_world_overview (40)
        self.assertGreater(auto_mem_nodes[0]["order"], 10.0)
        self.assertLess(auto_mem_nodes[0]["order"], 40.0)

        # Capture slow weight before 3rd wake
        dyn = rt.adaptation_strategy.dynamics.dynamics
        st_before = dyn.state_of(mem_node_name)
        w_before = st_before.slow_weight if st_before is not None else 1.0

        # 3rd wake: model does NOT call 读记录; slot ALREADY contains pref_style body, and slow_weight rises!
        step_state["phase"] = "mem_after"
        _set_signal_data(rt, "/App/朋友圈/design_topic", {"state": "active", "seq": 3})
        ctx_3rd = backend.contexts[-1]
        entry_keys = [e["key"] for e in ctx_3rd["entries"]]
        self.assertEqual(entry_keys[0], "local_field")
        self.assertEqual(entry_keys[-1], "world_overview")
        self.assertIn("CONCISE_BULLET_STYLE_XYZ", json.dumps(ctx_3rd, ensure_ascii=False))
        st_after = dyn.state_of(mem_node_name)
        self.assertIsNotNone(st_after)
        assert st_after is not None
        self.assertGreater(st_after.slow_weight, w_before)

        # 2. Safe read-only skill + inject relay solidification (/App/朋友圈:读)
        step_state["phase"] = "skill"
        _create_signal_child(rt, "/App/朋友圈", "feed_watch", data={"state": "active", "seq": 1})
        _set_signal_data(rt, "/App/朋友圈/feed_watch", {"state": "active", "seq": 2})

        seq_nodes = [
            n for n in rt.behavior_tree.data["nodes"]
            if n["name"].startswith("auto_seq_") and n.get("parent") == "context_assembly"
        ]
        self.assertEqual(len(seq_nodes), 1)
        self.assertLess(seq_nodes[0]["order"], 40.0)

        step_state["phase"] = "skill_after"
        _set_signal_data(rt, "/App/朋友圈/feed_watch", {"state": "active", "seq": 3})
        ctx_skill = backend.contexts[-1]
        skill_entry_keys = [e["key"] for e in ctx_skill["entries"]]
        self.assertEqual(skill_entry_keys[0], "local_field")
        self.assertEqual(skill_entry_keys[-1], "world_overview")
        self.assertTrue(any(k.startswith("auto_skill_") for k in skill_entry_keys))
        self.assertIn("hello feed", json.dumps(ctx_skill, ensure_ascii=False))

        # 3. Gate 0 counterexample: irreversible/side-effect programs MUST NEVER be solidified
        step_state["phase"] = "danger"
        nodes_before_danger = {n["name"] for n in rt.behavior_tree.data["nodes"]}
        _create_signal_child(rt, "/App/朋友圈", "danger_zone", data={"state": "active", "seq": 1})
        _set_signal_data(rt, "/App/朋友圈/danger_zone", {"state": "active", "seq": 2})
        _set_signal_data(rt, "/App/朋友圈/danger_zone", {"state": "active", "seq": 3})
        nodes_after_danger = {n["name"] for n in rt.behavior_tree.data["nodes"]}
        self.assertEqual(nodes_after_danger, nodes_before_danger)

    # ------------------------------------------------------------------
    # D3-T5: 0-model dead-leaf pruning via evolution.select_prunable_soft_leaves
    # ------------------------------------------------------------------

    def test_d3_t5_zero_model_dead_leaf_pruning_and_seed_protection(self) -> None:
        backend = _RecordingOracleBackend()
        policy = MechanicalTreeMaintenancePolicy(idle_ttl_s=3600.0, prune_min_weight=0.25, prune_mode="disable")
        rt = self._new_runtime("t5", model_backend=backend, initial_time=10_000.0, maintenance_policy=policy)

        # Add 3 non-seed soft leaves:
        # 1) dead_leaf: born at t=10_000, never hit -> prunable after idle_ttl_s
        # 2) weak_leaf: born at t=10_000, stored slow_weight=0.12 < 0.25 -> prunable after idle_ttl_s
        # 3) healthy_leaf: born at t=10_000, used with healthy weight=1.1 -> MUST be kept!
        for name, cond_val in (
            ("dead_leaf", "/App/朋友圈/never_seen"),
            ("weak_leaf", "/App/朋友圈/weak_seen"),
            ("healthy_leaf", "/App/朋友圈/healthy_seen"),
        ):
            _, exc = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="添加节点",
                args={
                    "name": name,
                    "parent": "dispatch",
                    "order": 50.0,
                    "when": {"fact": "local_field.changed_paths", "contains": cond_val},
                    "do": {"nothing": True},
                    "about": f"test leaf {name}",
                    "origin": {"by": "mechanical_maintenance", "at": 10_000.0},
                },
            )
            self.assertIsNone(exc)

        # Mark healthy_leaf as used & healthy, and weak_leaf as used once with low stored evidence weight
        rt.behavior_tree._stats["healthy_leaf"] = {"uses": 5, "done": 5, "failed": 0, "last": 10_100.0, "created": 10_000.0}
        rt.behavior_tree._stats["weak_leaf"] = {"uses": 3, "done": 3, "failed": 0, "last": 10_100.0, "created": 10_000.0}
        dyn = rt.adaptation_strategy.dynamics.dynamics
        dyn.ensure_node("healthy_leaf", now=10_100.0)
        dyn.ensure_node("weak_leaf", now=10_100.0)
        with dyn._lock:
            dyn._states["healthy_leaf"].slow_weight = 1.15
            dyn._states["healthy_leaf"].updated_at = 10_100.0
            dyn._states["weak_leaf"].slow_weight = 0.12
            dyn._states["weak_leaf"].updated_at = 10_100.0

        calls_before = backend.call_count
        report = rt.run_tree_maintenance(now=20_000.0, raise_on_error=True)
        self.assertEqual(backend.call_count, calls_before)  # 0 model calls
        self.assertTrue(report["mutated"])
        pruned_names = {a["node_name"] for a in report["actions"] if a["applied"]}
        self.assertEqual(pruned_names, {"dead_leaf", "weak_leaf"})

        self.assertFalse(rt.behavior_tree.node("dead_leaf")["enabled"])
        self.assertFalse(rt.behavior_tree.node("weak_leaf")["enabled"])
        self.assertTrue(rt.behavior_tree.node("healthy_leaf")["enabled"])

        # All v2 seed nodes and hard `root` remain 100% enabled and intact
        for seed in V2_T_MIN_NODES:
            node = rt.behavior_tree.node(seed["name"])
            self.assertIsNotNone(node)
            assert node is not None
            self.assertTrue(node["enabled"], f"Seed node {seed['name']} was wrongly pruned!")

        # Revert last prune commit cleanly restores pruned leaf
        last_sha = report["actions"][-1]["commit_sha"]
        reverted_name = report["actions"][-1]["node_name"]
        _, rev_exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": last_sha},
        )
        self.assertIsNone(rev_exc)
        self.assertTrue(rt.behavior_tree.node(reverted_name)["enabled"])

    # ------------------------------------------------------------------
    # D3-T6: Zero-coupling replaceable maintenance policy (NullTreeMaintenancePolicy)
    # ------------------------------------------------------------------

    def test_d3_t6_null_maintenance_policy_swap_zero_mutations(self) -> None:
        backend = _RecordingOracleBackend(
            handler=lambda _ctx, _cancel: ModelOutput(text="silent", calls=(), usage={"calls": 1.0})
        )
        rt = self._new_runtime(
            "t6",
            model_backend=backend,
            maintenance_policy=NullTreeMaintenancePolicy(),
        )
        head_before = rt.behavior_tree.git_status()["head"]
        _create_signal_child(rt, "/App/朋友圈", "null_noise", data={"state": "idle", "seq": 0})
        for i in range(1, 6):
            _set_signal_data(rt, "/App/朋友圈/null_noise", {"state": "idle", "seq": i})

        self.assertEqual(rt.behavior_tree.git_status()["head"], head_before)
        self.assertEqual(backend.call_count, 6)  # 1 creation + 5 updates, none absorbed
        maint_res = rt.run_tree_maintenance(now=999_999.0, raise_on_error=True)
        self.assertFalse(maint_res["mutated"])
        self.assertEqual(maint_res["policy"], "null_tree_maintenance")

    # ------------------------------------------------------------------
    # D3-T7: Windows >4KB async stdin anti-deadlock + neutral protocol audit
    # ------------------------------------------------------------------

    def test_d3_t7_windows_large_stdin_no_deadlock_and_neutral_protocol_audit(self) -> None:
        large_payload = "X" * 24_576  # 24KB >> Windows 4KB pipe buffer

        # 1. Normal echo subprocess reading full 24KB+ stdin without deadlocking
        class _EchoStdinBackend(CodexSubscriptionBackend):
            def build_command(self, *, schema_path: Path | None, output_path: Path, workdir: Path) -> list[str]:
                script = (
                    "import json, pathlib, sys; "
                    "data = sys.stdin.read(); "
                    f"out = pathlib.Path({str(output_path)!r}); "
                    "out.write_text(json.dumps({'thought': f'len={len(data)}', 'calls': [], 'continue': False}), encoding='utf-8')"
                )
                return [sys.executable, "-c", script]

        echo_backend = _EchoStdinBackend(timeout_seconds=15.0)
        out = echo_backend.invoke({"slot_id": "slot_24k", "entries": [{"key": "big", "content": large_payload}]})
        self.assertTrue(out.text.startswith("len="))
        received_len = int(out.text.split("=", 1)[1])
        self.assertGreaterEqual(received_len, 24_576)

        # 2. Blocking subprocess that NEVER reads stdin + 24KB prompt -> RequestCancellation aborts < 2s!
        class _BlockingStdinBackend(CodexSubscriptionBackend):
            def build_command(self, *, schema_path: Path | None, output_path: Path, workdir: Path) -> list[str]:
                return [sys.executable, "-c", "import time; time.sleep(30)"]

        block_backend = _BlockingStdinBackend(timeout_seconds=15.0)
        cancel = RequestCancellation()

        def _trigger_cancel() -> None:
            time.sleep(0.25)
            cancel.cancel()

        t = threading.Thread(target=_trigger_cancel, daemon=True)
        t.start()
        t0 = time.monotonic()
        with self.assertRaises(ModelCancelledError):
            block_backend.invoke(
                {"slot_id": "slot_block_24k", "entries": [{"key": "big", "content": large_payload}]},
                cancellation=cancel,
            )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 2.0)

        # 3. Objective neutral protocol manual audit
        for required_doc in (
            "回滚提交",
            "commit_ref",
            "查节点",
            "移动节点",
            "local_field.changed_paths",
            "agent_state.skill_results",
            "dynamics_flip",
            '"nothing": true',
            '"wake": true',
        ):
            self.assertIn(required_doc, NEUTRAL_PROTOCOL_PROMPT)

        for forbidden_nudge in (
            "十五项",
            "MomoTalk",
            "主动对话",
            "活人感",
            "选择性沉默",
            "性格分化",
            "顺手晒出来",
            "分寸感",
            "你应该改树",
            "请把偏好写进树",
            "主动找人说话",
            "should edit the tree",
            "evolve your tree",
            "you should modify",
        ):
            self.assertNotIn(forbidden_nudge, NEUTRAL_PROTOCOL_PROMPT)

    # ------------------------------------------------------------------
    # D3-T8: Protocol manual syntax consistency against live /Agent/行为树
    # ------------------------------------------------------------------

    def test_d3_t8_protocol_manual_syntax_matches_live_tree_programs(self) -> None:
        rt = self._new_runtime("t8")
        initial_head = rt.behavior_tree.git_status()["head"]

        # 1. 添加节点 (using documented keys: name, parent, when, do, order, about)
        r_add, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "doc_test_leaf",
                "parent": "dispatch",
                "order": 50.0,
                "when": {
                    "all": [
                        {"fact": "trigger.kind", "is": "local_field_changed"},
                        {"fact": "local_field.changed_paths", "contains": "/App/朋友圈/doc_test"},
                    ]
                },
                "do": {"nothing": True},
                "about": "doc syntax test leaf",
            },
        )
        self.assertIsNone(exc)
        self.assertEqual(r_add.status, "ok")
        add_sha = r_add.result["git"]["head"]
        self.assertNotEqual(add_sha, initial_head)

        # 2. 查节点 (using documented key: name)
        r_get, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="查节点",
            args={"name": "doc_test_leaf"},
        )
        self.assertIsNone(exc)
        self.assertTrue(r_get.result["found"])
        self.assertEqual(r_get.result["node"]["name"], "doc_test_leaf")

        # 3. 包裹节点 (using documented keys: target, wrapper_name, kind, about)
        r_wrap, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="包裹节点",
            args={
                "target": "doc_test_leaf",
                "wrapper_name": "doc_test_wrapper",
                "kind": "selector",
                "about": "doc syntax wrapper",
            },
        )
        self.assertIsNone(exc)
        wrap_sha = r_wrap.result["git"]["head"]
        self.assertNotEqual(wrap_sha, add_sha)

        # 4. 移动节点 (using documented keys: name, parent, order)
        r_move, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="移动节点",
            args={"name": "doc_test_leaf", "parent": "doc_test_wrapper", "order": 200.0},
        )
        self.assertIsNone(exc)
        move_sha = r_move.result["git"]["head"]
        self.assertEqual(rt.behavior_tree.node("doc_test_leaf")["order"], 200.0)

        # 5. 回滚提交 (using documented primary parameter: commit_ref)
        r_rev, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": move_sha},
        )
        self.assertIsNone(exc)
        self.assertEqual(r_rev.status, "ok")
        self.assertEqual(rt.behavior_tree.node("doc_test_leaf")["order"], 100.0)

    # ------------------------------------------------------------------
    # D5-T9: tree_git._run_git detaches stdin via DEVNULL (Windows pipe safety)
    # ------------------------------------------------------------------

    def test_d5_t9_run_git_passes_stdin_devnull(self) -> None:
        import subprocess
        from unittest import mock
        from harness_agent.tree import tree_git

        captured: dict[str, Any] = {}

        class _FakeProc:
            returncode = 0

            def communicate(self, timeout=None):
                del timeout
                return "ok\n", ""

        def _fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return _FakeProc()

        with tempfile.TemporaryDirectory(prefix="d5_t9_") as td:
            with (
                mock.patch.object(tree_git, "_resolve_git_bin", return_value="git"),
                mock.patch.object(tree_git.subprocess, "Popen", side_effect=_fake_popen),
            ):
                res = tree_git._run_git(Path(td), "status", "--porcelain")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(captured["kwargs"].get("stdin"), subprocess.DEVNULL)

    # ------------------------------------------------------------------
    # D5-T10: read-only unread=False sync + silence -> y=0 -> group absorb_noise -> 0-model hit
    # ------------------------------------------------------------------

    def test_d5_t10_readonly_unread_sync_then_silence_triggers_group_absorb_noise(self) -> None:
        from harness_agent.world.tree_maintenance import (
            _args_are_generalizable,
            _generalize_world_path,
            _is_one_off_segment,
        )

        # Persistent group channel IDs are generalizable; one-off instance IDs remain blocked.
        self.assertFalse(_is_one_off_segment("th_grp_184d85fbcfc23dd9"))
        self.assertFalse(_is_one_off_segment("th_da2632cc11cd7755a636"))
        self.assertEqual(
            _generalize_world_path("/App/群聊/th_grp_184d85fbcfc23dd9"),
            ("/App/群聊/th_grp_184d85fbcfc23dd9", False),
        )
        self.assertTrue(_is_one_off_segment("mom_17bb612e3dc84182edc7"))
        self.assertTrue(_is_one_off_segment("msg_deadbeef01"))
        self.assertTrue(_is_one_off_segment("pg_5091c7fb102bd2d44f42"))
        self.assertIsNone(_generalize_world_path("/App/朋友圈/mom_17bb612e3dc84182edc7"))
        self.assertFalse(_args_are_generalizable({"page_id": "pg_5091c7fb102bd2d44f42"}))
        self.assertFalse(_args_are_generalizable({"participant_id": "msg_deadbeef01"}))

        group_id = "th_grp_184d85fbcfc23dd9"
        group_path = f"/App/群聊/{group_id}"
        read_calls = {"count": 0}

        def group_read_stub(ctx, args):
            read_calls["count"] += 1
            # Mimic real app_objects.py clearing unread=False on read (bumps world.state_version!)
            ctx.call(group_path, "_d3_set_data", {"updates": {"unread": False}})
            return {"group_id": args.get("group_id"), "messages": [{"text": "自用构建日志，不用回"}]}

        def _read_then_silence(ctx_payload: Any, _cancel: Any) -> ModelOutput:
            # Multi-step: step 1 reads group messages; step 2 stays completely silent.
            entries = ctx_payload.get("entries") if isinstance(ctx_payload, Mapping) else []
            has_step_receipt = any(
                isinstance(e, Mapping) and str(e.get("key") or "").startswith("step_")
                for e in (entries or ())
            )
            if not has_step_receipt:
                return ModelOutput(
                    text="",
                    calls=(ModelCall(path="/App/群聊", program_name="读消息", args={"group_id": group_id, "limit": 5}),),
                    usage={"calls": 1.0},
                    metadata={"continue": True},
                )
            return ModelOutput(text="无需回复", calls=(), usage={"calls": 1.0}, metadata={"continue": False})

        backend = _RecordingOracleBackend(_read_then_silence)
        policy = MechanicalTreeMaintenancePolicy(noise_repeat_threshold=3)
        rt = self._new_runtime(
            "d5_t10",
            model_backend=backend,
            maintenance_policy=policy,
            extra_handlers={"app.group.read_messages": group_read_stub},
            max_oracle_steps=4,
        )
        # 3 build-log updates (real spatial-field propagation): Koko reads (clearing unread=False -> bumps state_version)
        # and chooses silence -> judged y=0 -> 3rd signal triggers 0-model mechanical absorb_noise on th_grp_*.
        _create_signal_child(rt, "/App/群聊", group_id, data={"unread": True, "seq": 1})
        _set_signal_data(rt, group_path, {"unread": True, "seq": 2})
        _set_signal_data(rt, group_path, {"unread": True, "seq": 3})

        decs_after_3 = [
            rec for rec in rt.world.execution_records()
            if rec.program_name == "决策" and rec.status == "ok" and isinstance(rec.result, Mapping)
        ]
        self.assertEqual(len(decs_after_3), 3)
        for idx, rec in enumerate(decs_after_3, 1):
            self.assertFalse(
                rec.result["substantive_world_change"],
                f"decision {idx} read-then-silence must not count as substantive",
            )
            self.assertFalse(rec.result["wake_effective"], f"decision {idx} read-then-silence must judge y=0")

        absorbed_leaves = [
            n for n in rt.behavior_tree.data["nodes"]
            if str(n.get("name", "")).startswith("mech_silence_")
        ]
        self.assertEqual(len(absorbed_leaves), 1, f"expected 1 mech_silence_ leaf, got {absorbed_leaves}")
        self.assertIn(group_path, json.dumps(absorbed_leaves[0]["when"], ensure_ascii=False))

        calls_after_3 = backend.call_count
        self.assertEqual(calls_after_3, 6)  # 3 wakes × 2 steps each (read + silence)

        # 4th & 5th updates on the same group: must hit mechanically grown `mech_silence_*` at 0 model calls!
        _set_signal_data(rt, group_path, {"unread": True, "seq": 4})
        _set_signal_data(rt, group_path, {"unread": True, "seq": 5})
        self.assertEqual(backend.call_count, calls_after_3)
        decs_after_5 = [
            rec for rec in rt.world.execution_records()
            if rec.program_name == "决策" and rec.status == "ok" and isinstance(rec.result, Mapping)
        ]
        self.assertEqual(len(decs_after_5), 5)
        for rec in decs_after_5[3:]:
            self.assertEqual(rec.result["invocations"], [])
            taken_names = [t.get("node") if isinstance(t, Mapping) else t for t in rec.result["taken"]]
            self.assertTrue(
                any(str(n).startswith("mech_silence_") for n in taken_names),
                f"expected mech_silence_* hit, got {taken_names}",
            )

    # ------------------------------------------------------------------
    # D5-T11: stable participant_id/group_id read-only skill solidifies & pre-fetches
    # ------------------------------------------------------------------

    def test_d5_t11_stable_channel_args_solidify_readonly_skill_and_hit(self) -> None:
        dm_path = "/App/聊天/owner"
        read_counter = {"n": 0}

        def talk_read_stub(ctx, args):
            del ctx
            read_counter["n"] += 1
            return {
                "conversation_path": dm_path,
                "participant_id": args.get("participant_id"),
                "messages": [{"text": f"hello #{read_counter['n']}"}],
            }

        def _read_and_reply(ctx_payload: Any, _cancel: Any) -> ModelOutput:
            del ctx_payload
            return ModelOutput(
                text="replying",
                calls=(
                    ModelCall(path="/App/聊天", program_name="读消息", args={"participant_id": "owner", "limit": 10}),
                    ModelCall(path="/App/聊天", program_name="发一条消息", args={"participant_id": "owner", "text": "ok"}),
                ),
                usage={"calls": 1.0},
            )

        backend = _RecordingOracleBackend(_read_and_reply)
        policy = MechanicalTreeMaintenancePolicy(solidify_repeat_threshold=2)
        rt = self._new_runtime(
            "d5_t11",
            model_backend=backend,
            maintenance_policy=policy,
            extra_handlers={"app.talk.read_messages": talk_read_stub},
        )

        # 2 effective wakes calling /App/聊天:读消息(participant_id="owner", limit=10) + 发一条消息.
        _create_signal_child(rt, "/App/聊天", "owner", data={"unread": True, "seq": 1})
        _set_signal_data(rt, dm_path, {"seq": 2})

        decs_after_2 = [
            rec for rec in rt.world.execution_records()
            if rec.program_name == "决策" and rec.status == "ok" and isinstance(rec.result, Mapping)
        ]
        self.assertEqual(len(decs_after_2), 2)
        self.assertTrue(decs_after_2[-1].result["substantive_world_change"])
        self.assertTrue(decs_after_2[-1].result["wake_effective"])
        maint2 = decs_after_2[-1].result["maintenance"]
        self.assertTrue(maint2["mutated"], f"expected solidification on 2nd wake, got {maint2}")
        self.assertTrue(
            any(a["kind"] == "solidify_readonly_skill" and a["applied"] for a in maint2["actions"]),
            f"expected solidify_readonly_skill, got {maint2}",
        )

        # 3rd wake: solidified auto_sk_* + auto_inj_* must prefetch /App/聊天:读消息 BEFORE model wakes!
        _set_signal_data(rt, dm_path, {"seq": 3})
        decs_after_3 = [
            rec for rec in rt.world.execution_records()
            if rec.program_name == "决策" and rec.status == "ok" and isinstance(rec.result, Mapping)
        ]
        self.assertEqual(len(decs_after_3), 3)
        ctx_keys = [c.get("key") for c in decs_after_3[-1].result["contexts"] if isinstance(c, Mapping)]
        self.assertTrue(any(str(k).startswith("auto_skill_") for k in ctx_keys), f"missing prefetched skill context: {ctx_keys}")


if __name__ == "__main__":
    unittest.main()
