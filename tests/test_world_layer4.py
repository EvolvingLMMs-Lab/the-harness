"""Layer 4 contract tests: Agent shell, Oracle isolated context slots, reused `tree/`
Behavior Tree (`profile="v2"`), 6 minimal orthogonal actions, `wrap` growth + native Git
rollback, transparent 4-source blackboard, and Group D end-to-end verification.

Covers spec clauses 6.3, 7.1, 7.2, 7.3, 8.1, 8.2, 8.3, 8.4, and Group D (组合检验丁).
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any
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
from harness_agent.tree.reactions import (
    FAILURE,
    RUNNING,
    SUCCESS,
    V2_ANSWERS,
    Tree,
    check_answer,
)
from harness_agent.tree.tree_git import V2_T_MIN_NODES
from harness_agent.world import (
    BEHAVIOR_TREE_OBJECT_NAME,
    BLACKBOARD_OBJECT_NAME,
    MEMORY_OBJECT_NAME,
    VALID_BLACKBOARD_SOURCES,
    AgentWorldRuntime,
    AppDisconnectedError,
    BehaviorTreeError,
    BlackboardError,
    ContextSlotError,
    ModelCall,
    ModelCancelledError,
    ModelError,
    ModelOutput,
    PermissionDeniedError,
    PermissionPolicy,
    PermissionRule,
    ProgramSpec,
    QuotaExhaustedError,
    QuotaPolicy,
)


class _RecordingOracleBackend:
    """Thread-safe test ModelBackend capturing exact pure-function context payloads."""

    def __init__(self, handler=None) -> None:
        self._lock = threading.Lock()
        self.contexts: list[dict[str, Any]] = []
        self._handler = handler

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.contexts)

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()
        snap = copy.deepcopy(context)
        with self._lock:
            self.contexts.append(snap)
        if self._handler is not None:
            return self._handler(snap, cancellation=cancellation)
        return ModelOutput(text="ok", usage={"calls": 1.0})


class _StubAppClient:
    """Minimal in-memory AppClient stub for testing deterministic `remind` through /App."""

    def __init__(self, participant_id: str = "agent_p") -> None:
        self.participant_id = participant_id
        self.connected = False
        self.sent_messages: list[dict[str, Any]] = []
        self._seq = 1

    def connect(self, on_event=None) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def ensure_dm(self, peer_id: str) -> dict[str, Any]:
        return {"thread": {"id": f"dm_{peer_id}"}}

    def send_talk_message(self, thread_id: str, **kwargs: Any) -> dict[str, Any]:
        if not self.connected:
            raise AppDisconnectedError("App disconnected")
        mid = f"m_{self._seq}"
        self._seq += 1
        msg = {"id": mid, "thread_id": thread_id, "text": kwargs.get("text", ""), "sender_id": self.participant_id}
        self.sent_messages.append(msg)
        return {"message": msg}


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
        args=args or {},
        reason="call",
        cause_id="test_call",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


class TestWorldLayer4(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_layer4_")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_runtime(
        self,
        subdir: str,
        *,
        model_backend=None,
        quota_policy: QuotaPolicy | None = None,
        initial_time: float = 10_000.0,
        app_client=None,
        initial_tree_nodes=None,
        extra_handlers=None,
        extra_agent_programs=None,
        connect_app: bool = False,
    ) -> AgentWorldRuntime:
        rt = AgentWorldRuntime(
            world_id=f"w4_{subdir}",
            root_dir=self.tmp_root / subdir,
            participant_id=f"p_{subdir}",
            app_client=app_client,
            model_backend=model_backend,
            quota_policy=quota_policy,
            initial_time=initial_time,
            initial_tree_nodes=initial_tree_nodes,
            extra_handlers=extra_handlers,
            extra_agent_programs=extra_agent_programs,
        )
        rt.start(connect_app=connect_app)
        self.addCleanup(rt.stop)
        return rt

    # ------------------------------------------------------------------
    # 6.3 Initial Agent object, minimal v2 seed tree, zero privilege hard nodes
    # ------------------------------------------------------------------

    def test_6_3_initial_agent_minimal_v2_seed_tree_and_no_privilege_nodes(self) -> None:
        rt = self._new_runtime("t63")

        # Top level strictly has /Agent and /App.
        top_names = sorted(obj.name for obj in rt.world.adjacent_objects(None))
        self.assertEqual(top_names, ["Agent", "App"])

        # /Agent contains ordinary child objects: 行为树, 黑板, 记忆.
        agent_id = rt.world.resolve_path("/Agent")
        child_names = {obj.name for obj in rt.world.adjacent_objects(agent_id)}
        self.assertEqual(child_names, {BEHAVIOR_TREE_OBJECT_NAME, BLACKBOARD_OBJECT_NAME, MEMORY_OBJECT_NAME})

        # /Agent/行为树 is driven directly by harness_agent.tree.reactions.Tree(profile="v2") with native Git.
        self.assertIsInstance(rt.behavior_tree, Tree)
        self.assertEqual(rt.behavior_tree.profile, "v2")
        self.assertFalse(rt.behavior_tree.use_dynamics)
        self.assertIsNone(rt.behavior_tree.dynamics)
        self.assertTrue((rt.behavior_tree.repo_dir / ".git").is_dir())
        self.assertTrue((rt.behavior_tree.repo_dir / "manifest.json").is_file())
        self.assertTrue((rt.behavior_tree.repo_dir / "nodes" / "root.json").is_file())

        # Counterexample: v2 seed tree contains ZERO legacy human-privilege hard nodes.
        seed_names = {n["name"] for n in V2_T_MIN_NODES}
        live_names = {n["name"] for n in rt.behavior_tree.data["nodes"]}
        self.assertEqual(seed_names, live_names)
        forbidden_privilege_nodes = {
            "owner_message",
            "desktop_yield",
            "owner_calendar_due",
            "approval_waiting",
            "sleep_entered",
        }
        self.assertTrue(live_names.isdisjoint(forbidden_privilege_nodes))
        # Only structural `root` is invariant='hard'; every other node is editable/wrappable/removable.
        hard_nodes = {n["name"] for n in rt.behavior_tree.data["nodes"] if n.get("invariant") == "hard"}
        self.assertEqual(hard_nodes, {"root"})

        # AST & vocabulary scan across all packages/agent/harness_agent/world/*.py.
        world_dir = _ROOT / "packages" / "agent" / "harness_agent" / "world"
        forbidden_literals = {"owner", "from_owner", "_owner"}
        forbidden_terms = ("\u9999", "\u723d", "\u4fe1\u606f\u7d20", "\u7ebf", "\u8dd1", "\u7269", "\u73a9\u5177")
        for py_file in sorted(world_dir.glob("*.py")):
            text = py_file.read_text(encoding="utf-8")
            for term in forbidden_terms:
                self.assertNotIn(term, text, f"Forbidden term {term!r} in {py_file.name}")
            tree = ast.parse(text, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(node.value, forbidden_literals, f"Forbidden literal in {py_file.name}:{node.lineno}")
                    if py_file.name != "execution.py":
                        self.assertNotEqual(node.value, "main", f"Forbidden 'main' literal in {py_file.name}:{node.lineno}")

    # ------------------------------------------------------------------
    # 7.1 Agent has zero kernel privilege (permissions, write isolation, locality)
    # ------------------------------------------------------------------

    def test_7_1_agent_no_kernel_privilege(self) -> None:
        rt = self._new_runtime("t71")

        # 1. Counterexample: if /Agent/行为树 revokes /Agent's permission, even /Agent itself is denied!
        rec, exc = _exec_as(
            rt,
            caller_path="/Agent/行为树",
            target_path="/Agent/行为树",
            program_name="修改自身权限",
            args={
                "permissions": PermissionPolicy(
                    default_read="deny",
                    default_execute="deny",
                    rules=(PermissionRule(operation="*", program="*", caller="/Agent", decision="deny"),),
                ).to_dict()
            },
        )
        self.assertIsNone(exc)
        self.assertEqual(rec.status, "ok")

        # /Agent attempting to read or mutate /Agent/行为树 or run 决策 MUST fail with PermissionDeniedError.
        _, exc_read = _exec_as(rt, caller_path="/Agent", target_path="/Agent/行为树", program_name="读树")
        self.assertIsInstance(exc_read, PermissionDeniedError)
        _, exc_add = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={"name": "blocked_leaf", "parent": "dispatch", "when": {"always": True}, "do": {"nothing": True}},
        )
        self.assertIsInstance(exc_add, PermissionDeniedError)
        with self.assertRaises(PermissionDeniedError):
            rt.tick_agent(trigger={"kind": "manual"}, raise_on_error=True)

        # 2. Counterexample: /Agent cannot directly mutate an external denied object.
        _, exc_create = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "Vault",
                "data": {"secret": "v1"},
                "programs": {
                    "write": ProgramSpec(
                        name="write",
                        mode="script",
                        source="ctx.write_data('secret', args.get('v'))\nresult = True\n",
                    ).to_dict()
                },
                "permissions": PermissionPolicy(default_read="deny", default_execute="deny").to_dict(),
            },
        )
        self.assertIsNone(exc_create)
        _, exc_vault = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Vault",
            program_name="write",
            args={"v": "hacked"},
        )
        self.assertIsInstance(exc_vault, PermissionDeniedError)
        self.assertEqual(rt.world.get_object_by_path("/Vault").data["secret"], "v1")

        # 3. Counterexample: /Agent cannot observe non-local signals beyond cutoff distance.
        # Create a 6-hop chain away from TOP: /Chain/h1/h2/h3/h4/h5/deep_leaf
        # With default decay=0.6 and s_base=0.2 (or unread=1.0), distance 6 -> 1.0 * 0.6^6 = 0.0466 < 0.05 cutoff!
        _, exc_c = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "Chain",
                "programs": {"add": ProgramSpec(name="add", mode="handler", handler="std.create_child").to_dict()},
            },
        )
        self.assertIsNone(exc_c)
        cur_path = "/Chain"
        for idx in range(1, 7):
            _, exc_h = _exec_as(
                rt,
                caller_path="/Agent",
                target_path=cur_path,
                program_name="add",
                args={
                    "name": f"h{idx}",
                    "data": {"unread": idx == 6},
                    "programs": {"add": ProgramSpec(name="add", mode="handler", handler="std.create_child").to_dict()},
                },
            )
            self.assertIsNone(exc_h)
            cur_path = f"{cur_path}/h{idx}"

        deep_id = rt.world.resolve_path(cur_path)
        agent_id = rt.world.resolve_path("/Agent")
        assert deep_id and agent_id
        self.assertNotIn(deep_id, rt.world.observe_local_field(agent_id).entries)

    # ------------------------------------------------------------------
    # 7.2 Agent free-form storage and child objects (no schema restrictions)
    # ------------------------------------------------------------------

    def test_7_2_agent_free_storage_and_child_objects(self) -> None:
        rt = self._new_runtime("t72")

        # 1. Arbitrary nested index & structured records inside /Agent/记忆.
        complex_index = {
            "inverted": {"urgent": ["ep_1", "ep_9"], "peer:alice": ["ep_1"]},
            "scores": [0.95, 0.12, {"nested": [1, True, None, "ok"]}],
            "graph": {"nodes": [{"id": "n1"}, {"id": "n2"}], "edges": [["n1", "n2"]]},
        }
        rec, exc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="写记录",
            args={"key": "custom_index", "value": complex_index, "tags": ["index", "graph"]},
        )
        self.assertIsNone(exc)
        self.assertTrue(rec.result["stored"])

        rec_r, exc_r = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "custom_index"},
        )
        self.assertIsNone(exc_r)
        self.assertTrue(rec_r.result["found"])
        self.assertEqual(rec_r.result["value"], complex_index)

        # 2. Self-authored executable script child object under /Agent and custom child under /Agent/记忆.
        rec_sc, exc_sc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建子对象",
            args={
                "name": "自写脚本",
                "data": {"note": "helper"},
                "programs": {
                    "double": ProgramSpec(
                        name="double",
                        mode="script",
                        source="result = int(args.get('n', 0)) * 2\n",
                    ).to_dict()
                },
                "permissions": PermissionPolicy(
                    default_read="deny",
                    default_execute="deny",
                    rules=(PermissionRule(operation="*", program="*", caller="/Agent", decision="allow"),),
                ).to_dict(),
            },
        )
        self.assertIsNone(exc_sc)
        self.assertEqual(rec_sc.result["path"], "/Agent/自写脚本")

        # Authorized /Agent call succeeds; unauthorized /App call is denied.
        rec_run, exc_run = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/自写脚本",
            program_name="double",
            args={"n": 21},
        )
        self.assertIsNone(exc_run)
        self.assertEqual(rec_run.result, 42)
        _, exc_denied = _exec_as(
            rt,
            caller_path="/App",
            target_path="/Agent/自写脚本",
            program_name="double",
            args={"n": 21},
        )
        self.assertIsInstance(exc_denied, PermissionDeniedError)

        # Custom child under /Agent/记忆 emits objective B3 spatial signal.
        rec_mc, exc_mc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="创建子对象",
            args={"name": "笔记卡片", "data": {"unread": True, "title": "note1"}},
        )
        self.assertIsNone(exc_mc)
        note_id = rec_mc.result["object_id"]
        mem_id = rt.world.resolve_path("/Agent/记忆")
        assert mem_id
        self.assertIn(note_id, rt.world.observe_field_at(mem_id).entries)

    # ------------------------------------------------------------------
    # 7.3 (Part 1) Oracle slot traceability, empty before, cleared after (all exit paths),
    #              and ModelOutput.calls strictly bounded by object permissions
    # ------------------------------------------------------------------

    def test_7_3_oracle_slot_traceability_empty_before_and_cleared_after(self) -> None:
        # 1. Empty before wake: when no inject leaf runs, Oracle sees entries == [].
        empty_seed = (
            {
                "name": "root",
                "parent": None,
                "order": 0.0,
                "kind": "parallel",
                "policy": "collect",
                "invariant": "hard",
                "when": {"always": True},
                "do": None,
            },
            {
                "name": "dispatch",
                "parent": "root",
                "order": 10.0,
                "kind": "selector",
                "invariant": "soft",
                "when": {"always": True},
                "do": None,
            },
            {
                "name": "bare_wake",
                "parent": "dispatch",
                "order": 10.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"fact": "trigger.kind", "is": "bare"},
                "do": {"wake": True},
            },
        )
        backend_empty = _RecordingOracleBackend()
        rt_empty = self._new_runtime("t73_empty", model_backend=backend_empty, initial_tree_nodes=empty_seed)
        res = rt_empty.tick_agent(trigger={"kind": "bare"}, raise_on_error=True)
        self.assertEqual(res["status"], SUCCESS)
        self.assertEqual(backend_empty.call_count, 1)
        self.assertEqual(backend_empty.contexts[0]["entries"], [])
        self.assertEqual(rt_empty.oracle_slots.active_slot_ids(), ())

        # 2. Full traceability: every entry seen by Oracle maps 1-to-1 to an explicit 写入上下文 execution record.
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t73_trace", model_backend=backend, quota_policy=QuotaPolicy(unit="calls", limit=10.0))
        tick_res = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        self.assertEqual(tick_res["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)
        seen_ctx = backend.contexts[0]
        self.assertGreaterEqual(len(seen_ctx["entries"]), 2)
        self.assertEqual(rt.oracle_slots.active_slot_ids(), ())

        records_by_id = {r.action_id: r for r in rt.world.execution_records()}
        for entry in seen_ctx["entries"]:
            aid = entry["action_id"]
            self.assertIn(aid, records_by_id)
            rec = records_by_id[aid]
            self.assertEqual(rec.target_path, "/Agent")
            self.assertEqual(rec.program_name, "写入上下文")
            self.assertEqual(rec.status, "ok")
            self.assertEqual(rec.args["slot_id"], seen_ctx["slot_id"])
            self.assertEqual(rec.args["key"], entry["key"])

        # Slot cannot be inspected or reused after wake (cleared_after == True).
        with self.assertRaises(ContextSlotError):
            rt.oracle_slots.inspect_slot(seen_ctx["slot_id"])
        self.assertTrue(rt.oracle_slots.invocation_records()[-1].cleared_after)

        # 3. Cleared after ALL exit paths: exception, quota exhausted, operator cancellation, and non-wake tick.
        # 3a. Backend exception
        def _boom(ctx, cancellation=None):
            raise RuntimeError("backend exploded")

        rt_err = self._new_runtime("t73_err", model_backend=_RecordingOracleBackend(_boom))
        res_err = rt_err.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"})
        self.assertEqual(rt_err.oracle_slots.active_slot_ids(), ())
        self.assertEqual(rt_err.oracle_slots.invocation_records()[-1].status, "failed")
        self.assertTrue(rt_err.oracle_slots.invocation_records()[-1].cleared_after)

        # 3b. Quota exhausted
        rt_quota = self._new_runtime(
            "t73_quota",
            model_backend=_RecordingOracleBackend(),
            quota_policy=QuotaPolicy(unit="calls", limit=0.0),
        )
        # Call 唤醒模型 directly to verify QuotaExhaustedError + slot cleanup.
        agent_id = rt_quota.world.resolve_path("/Agent")
        assert agent_id
        sid = rt_quota.oracle_slots.allocate_slot(agent_id)
        _, exc_q = _exec_as(
            rt_quota,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="唤醒模型",
            args={"slot_id": sid, "estimated_cost": 1.0},
        )
        self.assertIsInstance(exc_q, QuotaExhaustedError)
        self.assertEqual(rt_quota.oracle_slots.active_slot_ids(), ())
        self.assertEqual(rt_quota.oracle_slots.invocation_records()[-1].status, "quota_exhausted")

        # 3c. Operator cancellation
        started = threading.Event()

        def _slow(ctx, cancellation=None):
            started.set()
            while not cancellation.event.wait(0.01):
                pass
            cancellation.check()
            return ModelOutput(text="never")

        rt_cancel = self._new_runtime("t73_cancel", model_backend=_RecordingOracleBackend(_slow))
        agent_c_id = rt_cancel.world.resolve_path("/Agent")
        assert agent_c_id
        sid_c = rt_cancel.oracle_slots.allocate_slot(agent_c_id)
        cancel_errors: list[Any] = []

        def _worker():
            _, exc_c = _exec_as(
                rt_cancel,
                caller_path="/Agent",
                target_path="/Agent",
                program_name="唤醒模型",
                args={"slot_id": sid_c},
            )
            cancel_errors.append(exc_c)

        t = threading.Thread(target=_worker)
        t.start()
        self.assertTrue(started.wait(timeout=3.0))
        self.assertEqual(rt_cancel.cancel_model_execution(), 1)
        t.join(timeout=3.0)
        self.assertIsInstance(cancel_errors[0], ModelCancelledError)
        self.assertEqual(rt_cancel.oracle_slots.active_slot_ids(), ())
        self.assertEqual(rt_cancel.oracle_slots.invocation_records()[-1].status, "cancelled")

        # 3d. Tick that injects context but does NOT wake Oracle (no model configured -> wake fails / idle_noop runs).
        rt_nomodel = self._new_runtime("t73_nomodel", model_backend=None)
        res_nm = rt_nomodel.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"})
        self.assertEqual(res_nm["status"], SUCCESS)
        self.assertEqual(rt_nomodel.oracle_slots.active_slot_ids(), ())

        # 4. ModelOutput.calls strictly obey world object permissions (denied target bytes unchanged).
        def _try_forbidden(ctx, cancellation=None):
            return ModelOutput(
                text="trying forbidden write",
                calls=(ModelCall(path="/Protected", program_name="mutate", args={"v": "pwned"}),),
            )

        rt_perm = self._new_runtime("t73_perm", model_backend=_RecordingOracleBackend(_try_forbidden))
        _, exc_p = _exec_as(
            rt_perm,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "Protected",
                "data": {"v": "safe"},
                "programs": {
                    "mutate": ProgramSpec(
                        name="mutate",
                        mode="script",
                        source="ctx.write_data('v', args.get('v'))\nresult = True\n",
                    ).to_dict()
                },
                "permissions": PermissionPolicy(default_read="allow", default_execute="deny").to_dict(),
            },
        )
        self.assertIsNone(exc_p)
        before_val = rt_perm.world.get_object_by_path("/Protected").data["v"]
        sid_p = rt_perm.oracle_slots.allocate_slot(rt_perm.world.resolve_path("/Agent"))
        _, exc_wake = _exec_as(
            rt_perm,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="唤醒模型",
            args={"slot_id": sid_p},
        )
        self.assertIsInstance(exc_wake, PermissionDeniedError)
        self.assertEqual(rt_perm.world.get_object_by_path("/Protected").data["v"], before_val)
        self.assertEqual(rt_perm.oracle_slots.active_slot_ids(), ())

    # ------------------------------------------------------------------
    # 7.3 (Part 2) Concurrent wake slot isolation & zero implicit wake over 24h
    # ------------------------------------------------------------------

    def test_7_3_concurrent_wake_slot_isolation_and_zero_implicit_wake(self) -> None:
        # 1. Concurrent wake isolation with threading.Barrier(2): two simultaneous wakes on the SAME /Agent.
        barrier = threading.Barrier(2, timeout=5.0)
        observed_by_tag: dict[str, dict[str, Any]] = {}
        obs_lock = threading.Lock()

        def _barrier_oracle(ctx, cancellation=None):
            barrier.wait()
            entries = ctx["entries"]
            tag = entries[0]["content"]["blackboard"]["trigger"]["value"]["tag"]
            with obs_lock:
                observed_by_tag[tag] = copy.deepcopy(ctx)
            return ModelOutput(text=f"seen:{tag}", usage={"calls": 1.0})

        backend = _RecordingOracleBackend(_barrier_oracle)
        rt = self._new_runtime("t73_conc", model_backend=backend, quota_policy=QuotaPolicy(unit="calls", limit=10.0))
        errors: list[BaseException] = []
        results: dict[str, dict[str, Any]] = {}

        def _run_wake(tag: str) -> None:
            try:
                results[tag] = rt.tick_agent(
                    trigger={"kind": "local_field_changed", "source": "local_field", "tag": tag},
                    raise_on_error=True,
                )
            except BaseException as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_run_wake, args=("alpha",))
        t2 = threading.Thread(target=_run_wake, args=("beta",))
        t1.start()
        t2.start()
        t1.join(timeout=8.0)
        t2.join(timeout=8.0)

        self.assertEqual(errors, [])
        self.assertEqual(set(observed_by_tag.keys()), {"alpha", "beta"})
        self.assertNotEqual(observed_by_tag["alpha"]["slot_id"], observed_by_tag["beta"]["slot_id"])
        self.assertEqual(observed_by_tag["alpha"]["entries"][0]["content"]["blackboard"]["trigger"]["value"]["tag"], "alpha")
        self.assertEqual(observed_by_tag["beta"]["entries"][0]["content"]["blackboard"]["trigger"]["value"]["tag"], "beta")
        self.assertEqual(rt.oracle_slots.active_slot_ids(), ())

        # 2. Counterexample (zero implicit wake): remove all wake branches, advance clock 24h + emit signals -> 0 calls.
        backend_zero = _RecordingOracleBackend()
        rt_zero = self._new_runtime("t73_zero", model_backend=backend_zero, initial_time=100_000.0)
        for wake_name in ("wake_on_local_field", "wake_on_proactive_flip"):
            _, exc_rm = _exec_as(
                rt_zero,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="移除节点",
                args={"name": wake_name},
            )
            self.assertIsNone(exc_rm)
            self.assertIsNone(rt_zero.behavior_tree.node(wake_name))

        # Advance clock 24 full hours (24 x 3600s) and fire external events & local field changes.
        for hour in range(24):
            rt_zero.advance_clock(3600.0, raise_on_error=True)
            rt_zero.tick_agent(trigger={"kind": "clock"}, raise_on_error=True)
            if hour in (0, 12, 23):
                rt_zero.world.dispatch_event(
                    "app_external",
                    {
                        "capability": "talk",
                        "type": "talk.message.created",
                        "payload": {"peer_id": "alice", "id": f"msg_{hour}", "text": "hello", "unread": True},
                    },
                    raise_on_error=True,
                )

        self.assertEqual(rt_zero.clock.now(), 100_000.0 + 86_400.0)
        self.assertEqual(backend_zero.call_count, 0)
        self.assertEqual(rt_zero.oracle_slots.invocation_count(), 0)

    # ------------------------------------------------------------------
    # 8.1 Reuse existing `tree/` engine & textbook BT control flow
    # ------------------------------------------------------------------

    def test_8_1_reuse_existing_bt_engine_and_standard_control_flow(self) -> None:
        # Custom stateful counters via world object programs to test Sequence, Selector, Parallel,
        # RUNNING + preemption halt, Inverter, Cooldown (with WorldClock), Retry, ForceSuccess, Subtree.
        attempts = {"flaky": 0, "work_ticks": 0, "cool_hits": 0, "sub_hits": 0, "seq_steps": []}

        def h_flaky(ctx, args):
            attempts["flaky"] += 1
            if attempts["flaky"] < 2:
                raise BehaviorTreeError("transient fail")
            return {"ok": True}

        def h_work(ctx, args):
            attempts["work_ticks"] += 1
            if args.get("finish"):
                return {"bt_status": SUCCESS}
            return {"bt_status": RUNNING}

        def h_cool(ctx, args):
            attempts["cool_hits"] += 1
            return {"ok": True}

        def h_sub(ctx, args):
            attempts["sub_hits"] += 1
            return {"ok": True}

        def h_step(ctx, args):
            attempts["seq_steps"].append(args.get("label"))
            if args.get("fail"):
                raise BehaviorTreeError("step fail")
            return {"ok": True}

        seed = (
            {"name": "root", "parent": None, "order": 0.0, "kind": "parallel", "policy": "collect", "invariant": "hard", "when": {"always": True}, "do": None},
            {"name": "dispatch", "parent": "root", "order": 10.0, "kind": "selector", "invariant": "soft", "when": {"always": True}, "do": None},
            # 1. Preemption / RUNNING test: urgent_preempt precedes long_work in Selector.
            {"name": "urgent_preempt", "parent": "dispatch", "order": 10.0, "kind": "leaf", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "urgent"}, "do": {"nothing": True}},
            {"name": "long_work", "parent": "dispatch", "order": 20.0, "kind": "leaf", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "work"}, "do": {"skill": "/Agent:bt_work", "args": {"finish": {"$bb": "trigger.finish"}}}},
            # 2. Sequence test: step1 -> step2
            {"name": "seq_chain", "parent": "dispatch", "order": 30.0, "kind": "sequence", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "seq"}, "do": None},
            {"name": "seq_s1", "parent": "seq_chain", "order": 10.0, "kind": "leaf", "invariant": "soft", "when": {"always": True}, "do": {"skill": "/Agent:bt_step", "args": {"label": "s1", "fail": {"$bb": "trigger.fail_s1"}}}},
            {"name": "seq_s2", "parent": "seq_chain", "order": 20.0, "kind": "leaf", "invariant": "soft", "when": {"always": True}, "do": {"skill": "/Agent:bt_step", "args": {"label": "s2"}}},
            # 3. Parallel[all] & Parallel[any]
            {"name": "par_all", "parent": "dispatch", "order": 40.0, "kind": "parallel", "policy": "all", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "par_all"}, "do": None},
            {"name": "pa_ok", "parent": "par_all", "order": 10.0, "kind": "leaf", "invariant": "soft", "when": {"always": True}, "do": {"nothing": True}},
            {"name": "pa_fail", "parent": "par_all", "order": 20.0, "kind": "leaf", "invariant": "soft", "when": {"fact": "trigger.pass_second", "is": True}, "do": {"nothing": True}},
            {"name": "par_any", "parent": "dispatch", "order": 45.0, "kind": "parallel", "policy": "any", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "par_any"}, "do": None},
            {"name": "pany_fail", "parent": "par_any", "order": 10.0, "kind": "leaf", "invariant": "soft", "when": {"fact": "trigger.never", "is": True}, "do": {"nothing": True}},
            {"name": "pany_ok", "parent": "par_any", "order": 20.0, "kind": "leaf", "invariant": "soft", "when": {"always": True}, "do": {"nothing": True}},
            # 4. Decorators: Retry, Cooldown, Inverter, ForceSuccess, Subtree
            {"name": "retry_leaf", "parent": "dispatch", "order": 50.0, "kind": "leaf", "invariant": "soft", "decorator": {"retry": 3}, "when": {"fact": "trigger.mode", "is": "retry"}, "do": {"skill": "/Agent:bt_flaky"}},
            {"name": "cool_leaf", "parent": "dispatch", "order": 60.0, "kind": "leaf", "invariant": "soft", "decorator": {"cooldown": 30.0}, "when": {"fact": "trigger.mode", "is": "cooldown"}, "do": {"skill": "/Agent:bt_cool"}},
            {"name": "inv_gate", "parent": "dispatch", "order": 70.0, "kind": "selector", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "invert"}, "do": None},
            {"name": "inv_leaf", "parent": "inv_gate", "order": 10.0, "kind": "leaf", "invariant": "soft", "decorator": {"inverter": True}, "when": {"always": True}, "do": {"skill": "/Agent:bt_step", "args": {"label": "inv", "fail": True}}},
            {"name": "force_ok_gate", "parent": "dispatch", "order": 80.0, "kind": "selector", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "force_ok"}, "do": None},
            {"name": "force_ok_leaf", "parent": "force_ok_gate", "order": 10.0, "kind": "leaf", "invariant": "soft", "decorator": {"force_success": True}, "when": {"always": True}, "do": {"skill": "/Agent:bt_step", "args": {"label": "fok", "fail": True}}},
            {"name": "sub_target", "parent": "root", "order": 99.0, "kind": "leaf", "invariant": "soft", "when": {"fact": "trigger.mode", "is": "subtree"}, "do": {"skill": "/Agent:bt_sub"}},
            {"name": "sub_caller", "parent": "dispatch", "order": 90.0, "kind": "leaf", "invariant": "soft", "decorator": {"subtree": "sub_target"}, "when": {"fact": "trigger.mode", "is": "subtree"}, "do": None},
        )

        rt = self._new_runtime(
            "t81",
            initial_time=5_000.0,
            initial_tree_nodes=seed,
            extra_handlers={
                "test.flaky": h_flaky,
                "test.work": h_work,
                "test.cool": h_cool,
                "test.sub": h_sub,
                "test.step": h_step,
            },
            extra_agent_programs={
                "bt_flaky": ProgramSpec(name="bt_flaky", mode="handler", handler="test.flaky"),
                "bt_work": ProgramSpec(name="bt_work", mode="handler", handler="test.work"),
                "bt_cool": ProgramSpec(name="bt_cool", mode="handler", handler="test.cool"),
                "bt_sub": ProgramSpec(name="bt_sub", mode="handler", handler="test.sub"),
                "bt_step": ProgramSpec(name="bt_step", mode="handler", handler="test.step"),
            },
        )
        self.assertIsInstance(rt.behavior_tree, Tree)

        # RUNNING stays active across ticks, then gets halted by higher-priority Selector sibling!
        r1 = rt.tick_agent(trigger={"mode": "work", "finish": False}, raise_on_error=True)
        self.assertEqual(r1["status"], RUNNING)
        self.assertIn("long_work", rt.behavior_tree._running)
        r2 = rt.tick_agent(trigger={"mode": "urgent"}, raise_on_error=True)
        self.assertEqual(r2["status"], SUCCESS)
        self.assertIn("long_work", r2["halted"])
        self.assertNotIn("long_work", rt.behavior_tree._running)

        # Sequence: fails on s1 without running s2; succeeds running s1 -> s2 when s1 passes.
        attempts["seq_steps"].clear()
        rs_fail = rt.tick_agent(trigger={"mode": "seq", "fail_s1": True}, raise_on_error=True)
        self.assertEqual(rs_fail["status"], FAILURE)
        self.assertEqual(attempts["seq_steps"], ["s1"])
        attempts["seq_steps"].clear()
        rs_ok = rt.tick_agent(trigger={"mode": "seq", "fail_s1": False}, raise_on_error=True)
        self.assertEqual(rs_ok["status"], SUCCESS)
        self.assertEqual(attempts["seq_steps"], ["s1", "s2"])

        # Parallel[all] and Parallel[any]
        self.assertEqual(rt.tick_agent(trigger={"mode": "par_all", "pass_second": False}, raise_on_error=True)["status"], FAILURE)
        self.assertEqual(rt.tick_agent(trigger={"mode": "par_all", "pass_second": True}, raise_on_error=True)["status"], SUCCESS)
        self.assertEqual(rt.tick_agent(trigger={"mode": "par_any"}, raise_on_error=True)["status"], SUCCESS)

        # Retry decorator succeeds on 2nd attempt.
        r_retry = rt.tick_agent(trigger={"mode": "retry"}, raise_on_error=True)
        self.assertEqual(r_retry["status"], SUCCESS)
        self.assertEqual(attempts["flaky"], 2)

        # Cooldown decorator blocks within 30s and unblocks after WorldClock advances 31s.
        self.assertEqual(rt.tick_agent(trigger={"mode": "cooldown"}, raise_on_error=True)["status"], SUCCESS)
        self.assertEqual(attempts["cool_hits"], 1)
        self.assertEqual(rt.tick_agent(trigger={"mode": "cooldown"}, raise_on_error=True)["status"], FAILURE)
        self.assertEqual(attempts["cool_hits"], 1)
        rt.advance_clock(31.0, raise_on_error=True)
        self.assertEqual(rt.tick_agent(trigger={"mode": "cooldown"}, raise_on_error=True)["status"], SUCCESS)
        self.assertEqual(attempts["cool_hits"], 2)

        # Inverter flips FAILURE -> SUCCESS; ForceSuccess turns FAILURE -> SUCCESS; Subtree delegates.
        self.assertEqual(rt.tick_agent(trigger={"mode": "invert"}, raise_on_error=True)["status"], SUCCESS)
        self.assertEqual(rt.tick_agent(trigger={"mode": "force_ok"}, raise_on_error=True)["status"], SUCCESS)
        self.assertEqual(rt.tick_agent(trigger={"mode": "subtree"}, raise_on_error=True)["status"], SUCCESS)
        self.assertGreaterEqual(attempts["sub_hits"], 1)

    # ------------------------------------------------------------------
    # 8.2 Tree lives in storage, supports `wrap` local growth, native Git rollback & permissions
    # ------------------------------------------------------------------

    def test_8_2_tree_in_storage_wrap_growth_git_rollback_and_permissions(self) -> None:
        # Oracle will return ModelCalls that wrap `wake_on_local_field` and add a local exception branch!
        def _oracle_wrap(ctx, cancellation=None):
            return ModelOutput(
                text="growing local exception branch via wrap",
                calls=(
                    ModelCall(
                        path="/Agent/行为树",
                        program_name="包裹节点",
                        args={
                            "target": "wake_on_local_field",
                            "wrapper_name": "local_field_router",
                            "kind": "selector",
                            "about": "in-place wrapped router",
                        },
                    ),
                    ModelCall(
                        path="/Agent/行为树",
                        program_name="添加节点",
                        args={
                            "name": "ignore_noisy_tag",
                            "parent": "local_field_router",
                            "before": "wake_on_local_field",
                            "when": {"fact": "trigger.tag", "is": "noise"},
                            "do": {"nothing": True},
                        },
                    ),
                ),
            )

        backend = _RecordingOracleBackend(_oracle_wrap)
        rt = self._new_runtime("t82", model_backend=backend)

        # 1. Counterexample: unauthorized external caller (/App) cannot wrap/add/remove/revert /Agent/行为树.
        for prog, pargs in (
            ("包裹节点", {"target": "wake_on_local_field", "wrapper_name": "x"}),
            ("添加节点", {"name": "x", "parent": "dispatch", "when": {"always": True}, "do": {"nothing": True}}),
            ("移除节点", {"name": "idle_noop"}),
            ("回滚提交", {"commit_ref": "HEAD"}),
        ):
            _, exc_d = _exec_as(rt, caller_path="/App", target_path="/Agent/行为树", program_name=prog, args=pargs)
            self.assertIsInstance(exc_d, PermissionDeniedError)

        base_head = rt.behavior_tree.git_status()["head"]
        self.assertTrue(rt.behavior_tree.git_status()["clean"])

        # 2. Oracle-driven in-place `wrap` growth produces real Git commits and locally intercepts `noise`.
        r1 = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field", "tag": "first"}, raise_on_error=True)
        self.assertEqual(r1["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)
        self.assertIsNotNone(rt.behavior_tree.node("local_field_router"))
        self.assertEqual(rt.behavior_tree.node("wake_on_local_field")["parent"], "local_field_router")
        self.assertTrue(rt.behavior_tree.git_status()["clean"])

        # Now `tag == "noise"` is absorbed by `ignore_noisy_tag` (0 additional Oracle calls),
        # while `tag == "important"` still reaches `wake_on_local_field` (proving strictly local effect).
        r_noise = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field", "tag": "noise"}, raise_on_error=True)
        self.assertEqual(r_noise["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)

        # Stats file lives OUTSIDE the Git repo, so `git status` remains 100% clean after ticks!
        self.assertTrue(rt.behavior_tree.stats_path.is_file())
        self.assertFalse(str(rt.behavior_tree.stats_path).startswith(str(rt.behavior_tree.repo_dir)))
        self.assertTrue(rt.behavior_tree.git_status()["clean"])

        # 3. Native Git rollback (`回滚提交` and `重置版本`) restores pre-wrap behavior!
        log_res, exc_log = _exec_as(rt, caller_path="/Agent", target_path="/Agent/行为树", program_name="版本日志", args={"limit": 10})
        self.assertIsNone(exc_log)
        commits = log_res.result["log"]
        self.assertGreaterEqual(len(commits), 3)

        # Revert the latest commit (`ignore_noisy_tag`) -> noise is no longer absorbed.
        _, exc_rev = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": commits[0]["sha"]},
        )
        self.assertIsNone(exc_rev)
        self.assertIsNone(rt.behavior_tree.node("ignore_noisy_tag"))

        # Reset back to `base_head` -> restores original flat tree before wrap!
        _, exc_rst = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="重置版本",
            args={"ref": base_head},
        )
        self.assertIsNone(exc_rst)
        self.assertEqual(rt.behavior_tree.git_status()["head"], base_head)
        self.assertIsNone(rt.behavior_tree.node("local_field_router"))
        self.assertEqual(rt.behavior_tree.node("wake_on_local_field")["parent"], "dispatch")

        # 4. BT `skill` action can also invoke `/Agent/行为树:包裹节点` directly.
        _, exc_add_sk = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "skill_wrap_trigger",
                "parent": "dispatch",
                "before": "wake_on_local_field",
                "when": {"fact": "trigger.kind", "is": "grow_by_skill"},
                "do": {
                    "skill": "/Agent/行为树:包裹节点",
                    "args": {"target": "idle_noop", "wrapper_name": "skill_wrapped_idle", "kind": "selector"},
                },
            },
        )
        self.assertIsNone(exc_add_sk)
        r_sw = rt.tick_agent(trigger={"kind": "grow_by_skill"}, raise_on_error=True)
        self.assertEqual(r_sw["status"], SUCCESS)
        self.assertIsNotNone(rt.behavior_tree.node("skill_wrapped_idle"))
        self.assertEqual(rt.behavior_tree.node("idle_noop")["parent"], "skill_wrapped_idle")

        # 5. Counterexample: attempting to delete or wrap `root` fails with BehaviorTreeError and keeps Git clean.
        head_before_bad = rt.behavior_tree.git_status()["head"]
        _, exc_rm_root = _exec_as(rt, caller_path="/Agent", target_path="/Agent/行为树", program_name="移除节点", args={"name": "root"})
        self.assertIsInstance(exc_rm_root, BehaviorTreeError)
        _, exc_wrap_root = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="包裹节点",
            args={"target": "root", "wrapper_name": "bad_wrap"},
        )
        self.assertIsInstance(exc_wrap_root, BehaviorTreeError)
        self.assertEqual(rt.behavior_tree.git_status()["head"], head_before_bad)
        self.assertTrue(rt.behavior_tree.git_status()["clean"])

    # ------------------------------------------------------------------
    # 8.3 Six minimal orthogonal leaf actions & strict rejection of legacy extras
    # ------------------------------------------------------------------

    def test_8_3_six_minimal_orthogonal_actions_and_world_permissions(self) -> None:
        self.assertEqual(set(V2_ANSWERS), {"wake", "inject", "skill", "stop", "remind", "nothing"})

        # Counterexample: v2 validator rejects legacy `block_stop`, `body`, and arbitrary unknown keys.
        for bad_do in (
            {"block_stop": {"reason": "no"}},
            {"body": {"mood": "calm"}},
            {"custom_magic": True},
        ):
            with self.assertRaises(ValueError):
                check_answer(bad_do, profile="v2")

        app_stub = _StubAppClient()
        backend = _RecordingOracleBackend()
        rt = self._new_runtime(
            "t83",
            app_client=app_stub,
            model_backend=backend,
            connect_app=True,
        )

        # Trying to add legacy `block_stop` or `body` leaf into /Agent/行为树 raises BehaviorTreeError.
        for bad_name, bad_do in (("bad_bs", {"block_stop": True}), ("bad_body", {"body": {"mood": "calm"}})):
            _, exc_bad = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="添加节点",
                args={"name": bad_name, "parent": "dispatch", "when": {"always": True}, "do": bad_do},
            )
            self.assertIsInstance(exc_bad, BehaviorTreeError)

        # Create an allowed target object and a denied target object + a stop-hook object.
        _, exc_ok_obj = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "ToolBox",
                "data": {"runs": 0, "stopped": False},
                "programs": {
                    "ping": ProgramSpec(
                        name="ping",
                        mode="script",
                        source="n = ctx.read_data('runs', 0) + 1\nctx.write_data('runs', n)\nresult = {'runs': n}\n",
                    ).to_dict(),
                    "abort": ProgramSpec(
                        name="abort",
                        mode="script",
                        source="ctx.write_data('stopped', True)\nresult = {'stopped': True}\n",
                    ).to_dict(),
                },
            },
        )
        self.assertIsNone(exc_ok_obj)

        _, exc_deny_obj = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent",
            program_name="创建顶层对象",
            args={
                "name": "LockedBox",
                "data": {"secret": "top"},
                "programs": {
                    "ping": ProgramSpec(name="ping", mode="script", source="ctx.write_data('secret', 'x')\nresult = True\n").to_dict(),
                },
                "permissions": PermissionPolicy(default_read="deny", default_execute="deny").to_dict(),
            },
        )
        self.assertIsNone(exc_deny_obj)

        # Add leaves covering all 6 actions!
        nodes_to_add = [
            # skill allowed
            {"name": "act_skill_ok", "parent": "dispatch", "order": 10.0, "when": {"fact": "trigger.cmd", "is": "skill_ok"}, "do": {"skill": "/ToolBox:ping"}},
            # skill denied -> returns FAILURE
            {"name": "act_skill_denied", "parent": "dispatch", "order": 20.0, "when": {"fact": "trigger.cmd", "is": "skill_denied"}, "do": {"skill": "/LockedBox:ping"}},
            # inject reading denied object -> returns FAILURE
            {"name": "act_inject_denied", "parent": "dispatch", "order": 30.0, "when": {"fact": "trigger.cmd", "is": "inject_denied"}, "do": {"inject": {"key": "locked", "object_paths": ["/LockedBox"]}}},
            # stop halting running node & invoking world stop program
            {"name": "act_stop", "parent": "dispatch", "order": 40.0, "when": {"fact": "trigger.cmd", "is": "stop_now"}, "do": {"stop": {"path": "/ToolBox", "program": "abort"}}},
            # remind via /App/聊天 (zero model calls!)
            {"name": "act_remind", "parent": "dispatch", "order": 50.0, "when": {"fact": "trigger.cmd", "is": "remind_now"}, "do": {"remind": {"path": "/App/聊天", "program": "发一条消息", "args": {"participant_id": "alice", "text": "ping reminder"}}}},
            # nothing absorbs noise before wake
            {"name": "act_nothing", "parent": "dispatch", "order": 60.0, "when": {"fact": "trigger.cmd", "is": "absorb"}, "do": {"nothing": True}},
        ]
        for nspec in nodes_to_add:
            _, exc_a = _exec_as(rt, caller_path="/Agent", target_path="/Agent/行为树", program_name="添加节点", args=nspec)
            self.assertIsNone(exc_a, f"Failed to add {nspec['name']}: {exc_a}")

        # Test wake explicitly (1 Oracle call with traced inject context) before scoping wake to `cmd == "wake_now"`.
        calls_before_wake = backend.call_count
        r_wk = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
        self.assertEqual(r_wk["status"], SUCCESS)
        self.assertEqual(len(r_wk["invocations"]), 1)
        self.assertEqual(backend.call_count, calls_before_wake + 1)

        # Scope wake_on_local_field so background local_field_changed echoes from ToolBox/App mutations
        # do not trigger extra wakes while verifying zero-model-cost skill/stop/remind/nothing actions.
        _, exc_ed = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="修改节点",
            args={"name": "wake_on_local_field", "when": {"fact": "trigger.cmd", "is": "wake_now"}},
        )
        self.assertIsNone(exc_ed)

        # Test skill (allowed)
        r_sk = rt.tick_agent(trigger={"cmd": "skill_ok"}, raise_on_error=True)
        self.assertEqual(r_sk["status"], SUCCESS)
        self.assertEqual(rt.world.get_object_by_path("/ToolBox").data["runs"], 1)

        # Test skill (denied) -> falls through to idle_noop, LockedBox unchanged, last_error is permission_denied
        r_skd = rt.tick_agent(trigger={"cmd": "skill_denied"}, raise_on_error=True)
        self.assertEqual(rt.world.get_object_by_path("/LockedBox").data["secret"], "top")
        self.assertEqual(r_skd["last_error"]["code"], "permission_denied")

        # Test inject (denied object read) -> blocked by PermissionDeniedError
        r_injd = rt.tick_agent(trigger={"cmd": "inject_denied"}, raise_on_error=True)
        self.assertEqual(r_injd["last_error"]["code"], "permission_denied")

        # Test stop -> clears running node AND executes `/ToolBox:abort`
        rt.behavior_tree.mark_running("fake_running_leaf", True)
        r_st = rt.tick_agent(trigger={"cmd": "stop_now"}, raise_on_error=True)
        self.assertEqual(r_st["status"], SUCCESS)
        self.assertIn("fake_running_leaf", r_st["halted"])
        self.assertTrue(rt.world.get_object_by_path("/ToolBox").data["stopped"])

        # Test remind (App connected -> succeeds with 0 Oracle calls; App disconnected -> fails!)
        calls_before_remind = backend.call_count
        r_rem = rt.tick_agent(trigger={"cmd": "remind_now"}, raise_on_error=True)
        self.assertEqual(r_rem["status"], SUCCESS)
        self.assertEqual(r_rem["invocations"], [])
        self.assertEqual(backend.call_count, calls_before_remind)
        self.assertEqual(len(app_stub.sent_messages), 1)
        self.assertEqual(app_stub.sent_messages[0]["text"], "ping reminder")

        rt.disconnect_app()
        r_rem_disc = rt.tick_agent(trigger={"cmd": "remind_now"}, raise_on_error=True)
        self.assertEqual(r_rem_disc["last_error"]["code"], "app_disconnected")

        # Test nothing -> returns SUCCESS and absorbs without waking Oracle
        r_no = rt.tick_agent(trigger={"cmd": "absorb"}, raise_on_error=True)
        self.assertEqual(r_no["status"], SUCCESS)
        self.assertEqual(r_no["taken"][0]["node"], "act_nothing")
        self.assertEqual(backend.call_count, calls_before_remind)

    # ------------------------------------------------------------------
    # 8.4 Transparent 4-source blackboard, movement sync, anti-magic & locality enforcement
    # ------------------------------------------------------------------

    def test_8_4_transparent_blackboard_provenance_and_anti_magic(self) -> None:
        rt = self._new_runtime("t84", initial_time=20_000.0)

        # Write an explicit agent_state entry and sync observation.
        rec_ws, exc_ws = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="写入状态",
            args={"key": "focus_topic", "value": "layer4"},
        )
        self.assertIsNone(exc_ws)
        self.assertEqual(rec_ws.result["source"], "agent_state")

        rt.tick_agent(
            trigger={"kind": "app_event", "source": "app_event", "event_id": "ev_1", "capability": "talk"},
            app_event={"event_id": "ev_1", "capability": "talk", "type": "talk.message.created", "payload": {"text": "hi"}},
            raise_on_error=True,
        )

        # 1. Audit confirms every single blackboard entry belongs to the 4 valid sources with provenance.
        rec_aud, exc_aud = _exec_as(rt, caller_path="/Agent", target_path="/Agent/黑板", program_name="审计")
        self.assertIsNone(exc_aud)
        audit = rec_aud.result
        self.assertTrue(audit["all_valid"])
        self.assertEqual(set(audit["valid_sources"]), set(VALID_BLACKBOARD_SOURCES))
        seen_sources = {e["source"] for e in audit["entries"]}
        self.assertEqual(seen_sources, set(VALID_BLACKBOARD_SOURCES))
        for item in audit["entries"]:
            self.assertIn(item["source"], VALID_BLACKBOARD_SOURCES)
            self.assertTrue(item["provenance"])

        # 2. Move /Agent from TOP -> /App -> /App/聊天 and verify blackboard local_field updates to /App/聊天.
        _, exc_m1 = _exec_as(rt, caller_path="/Agent", target_path="/Agent", program_name="移动", args={"target": "App"})
        self.assertIsNone(exc_m1)
        _, exc_m2 = _exec_as(rt, caller_path="/Agent", target_path="/Agent", program_name="移动", args={"target": "聊天"})
        self.assertIsNone(exc_m2)
        rt.tick_agent(trigger={"kind": "manual"}, raise_on_error=True)

        rec_read, exc_read = _exec_as(rt, caller_path="/Agent", target_path="/Agent/黑板", program_name="读")
        self.assertIsNone(exc_read)
        self.assertEqual(rec_read.result["location_path"], "/App/聊天")
        self.assertEqual(rec_read.result["view"]["facts"]["location"]["path"], "/App/聊天")

        # 3. Counterexample 1 (magic value / illegal source / missing provenance): rejected with BlackboardError.
        _, exc_bad_src = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="写入状态",
            args={"key": "magic", "value": 999, "source": "hidden_magic"},
        )
        self.assertIsInstance(exc_bad_src, BlackboardError)

        _, exc_no_prov = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="写入状态",
            args={"key": "magic2", "value": 1, "provenance": {}},
        )
        self.assertIsInstance(exc_no_prov, BlackboardError)

        # 4. Counterexample 2 (non-local signal injection): rejected with BlackboardError.
        agent_id = rt.world.resolve_path("/Agent")
        assert agent_id
        real_field = rt.world.observe_local_field(agent_id).to_dict()
        forged_field = copy.deepcopy(real_field)
        forged_field["entries"]["obj_nonexistent_remote"] = {
            "source_id": "obj_nonexistent_remote",
            "received_strength": 0.9,
            "payload": {"kind": "object", "state": "unread", "revision": 1, "digest": "abc", "summary": {}},
        }
        _, exc_nonlocal = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="同步观测",
            args={"local_field": forged_field},
        )
        self.assertIsInstance(exc_nonlocal, BlackboardError)

        # Wrong location also rejected!
        wrong_loc_field = {"location": None, "entries": {}}
        _, exc_wrong_loc = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/黑板",
            program_name="同步观测",
            args={"local_field": wrong_loc_field},
        )
        self.assertIsInstance(exc_wrong_loc, BlackboardError)

    # ------------------------------------------------------------------
    # Group D (组合检验丁): Reused BT + 6 actions + wrap/Git + Oracle boundary closed loop
    # ------------------------------------------------------------------

    def test_group_d_reused_bt_six_actions_wrap_git_and_oracle_boundary(self) -> None:
        # 1. End-to-end flow: external message -> /App/聊天 -> B3 local_field_changed -> /Agent:on_local_field
        #    -> /Agent/黑板:同步观测 -> reused Tree(profile="v2") tick -> inject -> wake Oracle ->
        #    Oracle calls /Agent/行为树:包裹节点 (`wrap`) + adds `nothing` branch -> Git commit -> revert ->
        #    concurrent wakes isolated -> remove all wake branches + 24h clock advance => 0 Oracle calls.
        wrap_done = {"triggered": False}

        def _group_d_oracle(ctx, cancellation=None):
            if not wrap_done["triggered"]:
                wrap_done["triggered"] = True
                return ModelOutput(
                    text="wrap wake_on_local_field with a local filter",
                    calls=(
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="包裹节点",
                            args={
                                "target": "wake_on_local_field",
                                "wrapper_name": "msg_gate",
                                "kind": "selector",
                            },
                        ),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="添加节点",
                            args={
                                "name": "suppress_after_wrap",
                                "parent": "msg_gate",
                                "before": "wake_on_local_field",
                                "when": {"fact": "trigger.kind", "is": "local_field_changed"},
                                "do": {"nothing": True},
                            },
                        ),
                    ),
                )
            return ModelOutput(text="post-revert wake", usage={"calls": 1.0})

        backend = _RecordingOracleBackend(_group_d_oracle)
        rt = self._new_runtime(
            "group_d",
            model_backend=backend,
            quota_policy=QuotaPolicy(unit="calls", limit=20.0),
            initial_time=50_000.0,
        )
        self.assertIsInstance(rt.behavior_tree, Tree)
        initial_head = rt.behavior_tree.git_status()["head"]

        # Step A: External message enters /App/聊天 -> bubbles up via B3 local field -> wakes /Agent automatically!
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_d1", "text": "hello group d", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 1)
        self.assertEqual(rt.oracle_slots.active_slot_ids(), ())

        # Verify every context entry received by Oracle traces back to an explicit 写入上下文 execution record.
        first_ctx = backend.contexts[0]
        self.assertGreaterEqual(len(first_ctx["entries"]), 2)
        rec_map = {r.action_id: r for r in rt.world.execution_records()}
        for entry in first_ctx["entries"]:
            rec = rec_map[entry["action_id"]]
            self.assertEqual(rec.program_name, "写入上下文")
            self.assertEqual(rec.status, "ok")

        # Verify blackboard audit is 100% pure 4-source.
        aud_rec, aud_exc = _exec_as(rt, caller_path="/Agent", target_path="/Agent/黑板", program_name="审计")
        self.assertIsNone(aud_exc)
        self.assertTrue(aud_rec.result["all_valid"])

        # Step B: Verify Oracle's `wrap` + `nothing` branch took effect immediately and created clean Git commits.
        self.assertIsNotNone(rt.behavior_tree.node("msg_gate"))
        self.assertIsNotNone(rt.behavior_tree.node("suppress_after_wrap"))
        self.assertTrue(rt.behavior_tree.git_status()["clean"])

        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_d2", "text": "suppressed by wrapped branch", "unread": True},
            },
            raise_on_error=True,
        )
        # Suppressed by `suppress_after_wrap` -> still only 1 Oracle call!
        self.assertEqual(backend.call_count, 1)

        # Step C: Native Git revert restores waking behavior on next message.
        latest_sha = rt.behavior_tree.git_log(limit=1)[0]["sha"]
        _, exc_rev = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="回滚提交",
            args={"commit_ref": latest_sha},
        )
        self.assertIsNone(exc_rev)
        self.assertIsNone(rt.behavior_tree.node("suppress_after_wrap"))

        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_d3", "text": "wakes again after revert", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, 2)
        self.assertNotEqual(rt.behavior_tree.git_status()["head"], initial_head)

        # Step D: Concurrent wakes on the same /Agent remain strictly isolated and clear afterwards.
        conc_barrier = threading.Barrier(2, timeout=5.0)
        conc_seen: dict[str, str] = {}
        conc_lock = threading.Lock()

        def _conc_handler(ctx, cancellation=None):
            conc_barrier.wait()
            tag = ctx["entries"][0]["content"]["blackboard"]["trigger"]["value"]["tag"]
            with conc_lock:
                conc_seen[tag] = ctx["slot_id"]
            return ModelOutput(text=tag, usage={"calls": 1.0})

        backend._handler = _conc_handler
        conc_errs: list[BaseException] = []

        def _run_c(tag: str) -> None:
            try:
                rt.tick_agent(
                    trigger={"kind": "local_field_changed", "source": "local_field", "tag": tag},
                    raise_on_error=True,
                )
            except BaseException as exc:
                conc_errs.append(exc)

        th1 = threading.Thread(target=_run_c, args=("c1",))
        th2 = threading.Thread(target=_run_c, args=("c2",))
        th1.start()
        th2.start()
        th1.join(timeout=8.0)
        th2.join(timeout=8.0)
        self.assertEqual(conc_errs, [])
        self.assertEqual(set(conc_seen.keys()), {"c1", "c2"})
        self.assertNotEqual(conc_seen["c1"], conc_seen["c2"])
        self.assertEqual(rt.oracle_slots.active_slot_ids(), ())

        # Step E: Remove all wake branches, advance clock 24h -> 0 additional Oracle executions!
        calls_before_24h = backend.call_count
        for wake_name in ("wake_on_local_field", "wake_on_proactive_flip"):
            _, exc_rm_w = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/行为树",
                program_name="移除节点",
                args={"name": wake_name},
            )
            self.assertIsNone(exc_rm_w)
        for _ in range(24):
            rt.advance_clock(3600.0, raise_on_error=True)
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "payload": {"peer_id": "alice", "id": "m_d4", "text": "no wake branch left", "unread": True},
            },
            raise_on_error=True,
        )
        self.assertEqual(backend.call_count, calls_before_24h)


if __name__ == "__main__":
    unittest.main()
