"""Phase D1 verification tests: Behavior Tree path transparency, local_signal_objects fix,
and zero-cost `skill` -> /Agent/黑板 -> `when`/`inject`/`$bb`/`wake` same-tick relay.

Covers spec clauses 1.7, 5.4, 7.3, 8.2, 8.3, 8.4, and 9.3 (test matrix D1-T1..T7).
"""

from __future__ import annotations

import copy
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

from harness_agent.tree.reactions import FAILURE, SUCCESS
from harness_agent.world import (
    BLACKBOARD_OBJECT_NAME,
    AgentWorldRuntime,
    BlackboardError,
    ModelOutput,
    PermissionPolicy,
    PermissionRule,
    ProgramSpec,
)


from harness_agent.world.app_objects import build_app_handlers


class _RecordingOracleBackend:
    """Thread-safe test ModelBackend capturing pure-function context payloads."""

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
        cause_id="test_d1",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


def _create_child_object(
    rt: AgentWorldRuntime,
    parent_path: str,
    name: str,
    *,
    data: dict[str, Any] | None = None,
    programs: dict[str, ProgramSpec] | None = None,
    permissions: PermissionPolicy | None = None,
) -> str:
    """Create a child object under an /App/* capability container or previously created test child."""
    parent_id = rt.world.resolve_path(parent_path)
    assert parent_id is not None, f"Missing parent {parent_path!r}"
    parent_obj = rt.world.get_object(parent_id)
    progs: dict[str, Any] = {
        "_d1_mkchild": ProgramSpec(name="_d1_mkchild", mode="handler", handler="d1.mkchild").to_dict(),
        "_d1_rmchild": ProgramSpec(name="_d1_rmchild", mode="handler", handler="d1.rmchild").to_dict(),
        "_d1_set_data": ProgramSpec(name="_d1_set_data", mode="handler", handler="d1.set_data").to_dict(),
    }
    for k, v in (programs or {}).items():
        progs[k] = v.to_dict()
    if "_d1_mkchild" in parent_obj.programs:
        rec, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="_d1_mkchild",
            args={
                "name": name,
                "data": data or {},
                "programs": progs,
                "permissions": permissions.to_dict() if permissions is not None else None,
            },
        )
    else:
        rec, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="sync_event",
            args={
                "type": "_d1.mkchild",
                "name": name,
                "data": data or {},
                "programs": progs,
                "permissions": permissions.to_dict() if permissions is not None else None,
            },
        )
    assert exc is None, f"Failed to create child {parent_path}/{name}: {exc}"
    return str(rec.result["object_id"])


def _remove_child_object(rt: AgentWorldRuntime, parent_path: str, name: str) -> None:
    parent_id = rt.world.resolve_path(parent_path)
    assert parent_id is not None, f"Missing parent {parent_path!r}"
    parent_obj = rt.world.get_object(parent_id)
    if "_d1_rmchild" in parent_obj.programs:
        _, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="_d1_rmchild",
            args={"name": name},
        )
    else:
        _, exc = _exec_as(
            rt,
            caller_path=parent_path,
            target_path=parent_path,
            program_name="sync_event",
            args={"type": "_d1.rmchild", "name": name},
        )
    assert exc is None, f"Failed to remove child {parent_path}/{name}: {exc}"


def _set_object_data(rt: AgentWorldRuntime, obj_path: str, updates: dict[str, Any]) -> None:
    obj_id = rt.world.resolve_path(obj_path)
    assert obj_id is not None, f"Missing object {obj_path!r}"
    obj = rt.world.get_object(obj_id)
    if "_d1_set_data" in obj.programs:
        _, exc = _exec_as(
            rt,
            caller_path=obj_path,
            target_path=obj_path,
            program_name="_d1_set_data",
            args={"updates": updates},
        )
    else:
        _, exc = _exec_as(
            rt,
            caller_path=obj_path,
            target_path=obj_path,
            program_name="sync_event",
            args={"type": "_d1.set_data", "updates": updates},
        )
    assert exc is None, f"Failed to update data on {obj_path}: {exc}"


def _d1_common_handlers() -> dict[str, Any]:
    base_app = build_app_handlers(lambda: None)

    def mkchild(ctx, args):
        oid = ctx.create_child(
            str(args["name"]),
            data=copy.deepcopy(args.get("data") or {}),
            programs=args.get("programs") or None,
            permissions=args.get("permissions"),
        )
        return {"object_id": oid, "path": f"{ctx.self_path}/{args['name']}"}

    def rmchild(ctx, args):
        removed = ctx.remove_child(str(args["name"]))
        return {"removed": list(removed)}

    def set_data(ctx, args):
        for k, v in (args.get("updates") or {}).items():
            ctx.write_data(str(k), copy.deepcopy(v))
        return {"updated": sorted((args.get("updates") or {}).keys())}

    def _wrap_sync(base_fn):
        def _handler(ctx, args):
            ev_type = args.get("type")
            if ev_type == "_d1.mkchild":
                return mkchild(ctx, args)
            if ev_type == "_d1.rmchild":
                return rmchild(ctx, args)
            if ev_type == "_d1.set_data":
                return set_data(ctx, args)
            return base_fn(ctx, args)

        return _handler

    handlers: dict[str, Any] = {
        "d1.mkchild": mkchild,
        "d1.rmchild": rmchild,
        "d1.set_data": set_data,
    }
    for key in (
        "app.talk.sync_event",
        "app.moments.sync_event",
        "app.calendar.sync_event",
        "app.tasks.sync_event",
    ):
        handlers[key] = _wrap_sync(base_app[key])
    return handlers


class TestWorldPhaseD1(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_phase_d1_")
        self.tmp_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _new_runtime(
        self,
        subdir: str,
        *,
        model_backend=None,
        initial_tree_nodes=None,
        extra_handlers: Mapping[str, Any] | None = None,
        extra_agent_programs: Mapping[str, ProgramSpec | dict[str, Any]] | None = None,
    ) -> AgentWorldRuntime:
        handlers = _d1_common_handlers()
        if extra_handlers:
            handlers.update(extra_handlers)
        rt = AgentWorldRuntime(
            world_id=f"d1_{subdir}",
            root_dir=self.tmp_root / subdir,
            participant_id=f"p_{subdir}",
            model_backend=model_backend,
            initial_time=20_000.0,
            initial_tree_nodes=initial_tree_nodes,
            extra_handlers=handlers,
            extra_agent_programs=extra_agent_programs,
        )
        rt.start(connect_app=False)
        self.addCleanup(rt.stop)
        return rt

    # ------------------------------------------------------------------
    # D1-T1: Local field path transparency, state indices, & removed_paths
    # ------------------------------------------------------------------

    def test_d1_t1_local_field_path_transparency_and_state_indices(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t1", model_backend=backend)

        # Create an unread peer object directly at /App/聊天/peer_a, plus active and alert objects.
        peer_id = _create_child_object(
            rt,
            "/App/聊天",
            "peer_a",
            data={"kind": "conversation", "unread": True, "status": "unread", "title": "Peer A"},
        )
        active_id = _create_child_object(
            rt,
            "/App/任务",
            "task_run",
            data={"kind": "task", "status": "active"},
        )
        alert_id = _create_child_object(
            rt,
            "/App/日历",
            "alarm_due",
            data={"kind": "calendar_event", "status": "alert", "alert": True},
        )

        # Trigger an explicit local_field_changed decision for /App/聊天/peer_a.
        field = rt.world.observe_local_field(rt.world.resolve_path("/Agent")).to_dict()
        self.assertIn(peer_id, field["entries"])
        peer_entry = copy.deepcopy(field["entries"][peer_id])

        rt.tick_agent(
            trigger={
                "kind": "local_field_changed",
                "source": "local_field",
                "delta": {
                    "location": field["location"],
                    "previous_location": field["location"],
                    "moved": False,
                    "added": [peer_entry],
                    "updated": [],
                    "removed": [],
                },
            },
            raise_on_error=True,
        )

        rec_read, exc_read = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="读",
        )
        self.assertIsNone(exc_read)
        bb_entries = rec_read.result["entries"]
        lf_val = bb_entries["local_field"]["value"]
        trig_val = bb_entries["trigger"]["value"]

        self.assertEqual(lf_val["entries"][peer_id]["source_path"], "/App/聊天/peer_a")
        self.assertIn("/App/聊天/peer_a", lf_val["paths"])
        self.assertIn("/App/聊天/peer_a", lf_val["changed_paths"])
        self.assertIn("/App/聊天/peer_a", lf_val["unread_paths"])
        self.assertIn("/App/聊天/peer_a", trig_val["changed_paths"])
        self.assertEqual(trig_val["delta"]["added"][0]["source_path"], "/App/聊天/peer_a")

        by_path_peer = lf_val["by_path"]["/App/聊天/peer_a"]
        self.assertEqual(by_path_peer["source_id"], peer_id)
        self.assertEqual(by_path_peer["source_path"], "/App/聊天/peer_a")
        self.assertEqual(by_path_peer["state"], "unread")
        self.assertEqual(by_path_peer["kind"], "conversation")
        self.assertGreater(by_path_peer["received_strength"], 0.0)
        self.assertIn("digest", by_path_peer)
        self.assertIn("revision", by_path_peer)

        self.assertIn("/App/任务/task_run", lf_val["active_paths"])
        self.assertIn("/App/日历/alarm_due", lf_val["alert_paths"])
        self.assertEqual(lf_val["entries"][active_id]["source_path"], "/App/任务/task_run")
        self.assertEqual(lf_val["entries"][alert_id]["source_path"], "/App/日历/alarm_due")

        # Audit confirms all entries strictly obey clause 8.4 four legal sources.
        rec_audit, exc_audit = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="审计",
        )
        self.assertIsNone(exc_audit)
        self.assertTrue(rec_audit.result["all_valid"])

        # Remove /App/聊天/peer_a and verify removed_paths resolves from previous verified local_field snapshot.
        _remove_child_object(rt, "/App/聊天", "peer_a")
        rec_after_rm, exc_after_rm = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="读",
        )
        self.assertIsNone(exc_after_rm)
        lf_after_rm = rec_after_rm.result["entries"]["local_field"]["value"]
        self.assertNotIn("/App/聊天/peer_a", lf_after_rm["paths"])
        self.assertIn("/App/聊天/peer_a", lf_after_rm["removed_paths"])

    # ------------------------------------------------------------------
    # D1-T2: Locality anti-peeking & anti-spoofing counterexamples
    # ------------------------------------------------------------------

    def test_d1_t2_locality_anti_peeking_and_path_anti_spoofing(self) -> None:
        rt = self._new_runtime("t2")

        # Build a deep chain beyond A1 cutoff (s_base=0.20, decay=0.60, cutoff=0.05 => max_hops=2).
        # Distance from root "/" to /App/聊天/d1/d2/d3/d4/far_secret is 7 hops -> strictly non-local.
        cur_path = "/App/聊天"
        for seg in ("d1", "d2", "d3", "d4", "far_secret"):
            far_id = _create_child_object(
                rt,
                cur_path,
                seg,
                data={"kind": "secret_box", "secret": "hidden"},
            )
            cur_path = f"{cur_path}/{seg}"

        agent_id = rt.world.resolve_path("/Agent")
        actual_field = rt.world.observe_local_field(agent_id).to_dict()
        self.assertNotIn(far_id, actual_field["entries"])

        # Counterexample 1a: stuffing non-local far_id into local_field.entries MUST fail with non_local_signal.
        forged_field = copy.deepcopy(actual_field)
        forged_field["entries"][far_id] = {
            "source_id": far_id,
            "received_strength": 0.5,
            "payload": {"kind": "secret_box", "state": "idle", "revision": 1, "digest": "abc", "summary": {}},
        }
        _, exc_non_local = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="同步观测",
            args={"local_field": forged_field},
        )
        self.assertIsInstance(exc_non_local, BlackboardError)
        self.assertEqual(exc_non_local.code, "non_local_signal")

        # Counterexample 1b: stuffing non-local far_id into trigger.delta.added MUST also fail with non_local_signal.
        _, exc_delta_non_local = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="同步观测",
            args={
                "local_field": actual_field,
                "trigger": {
                    "kind": "local_field_changed",
                    "source": "local_field",
                    "delta": {
                        "added": [{"source_id": far_id, "received_strength": 0.5, "payload": {}}],
                        "updated": [],
                        "removed": [],
                    },
                },
            },
        )
        self.assertIsInstance(exc_delta_non_local, BlackboardError)
        self.assertEqual(exc_delta_non_local.code, "non_local_signal")

        # Counterexample 1c (calibration): stuffing non-local far_id into trigger.delta.removed MUST NOT leak its path.
        rec_rm_probe, exc_rm_probe = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="同步观测",
            args={
                "local_field": actual_field,
                "trigger": {
                    "kind": "local_field_changed",
                    "source": "local_field",
                    "delta": {
                        "added": [],
                        "updated": [],
                        "removed": [far_id],
                    },
                },
            },
        )
        self.assertIsNone(exc_rm_probe)
        self.assertEqual(rec_rm_probe.result["entries"]["local_field"]["value"]["removed_paths"], [])
        self.assertNotIn("far_secret", str(rec_rm_probe.result))

        # Counterexample 2: forged source_path="/App/伪造" and forged changed_paths on a valid local source_id
        # MUST be overwritten by authoritative canonical_path.
        chat_id = rt.world.resolve_path("/App/聊天")
        self.assertIn(chat_id, actual_field["entries"])
        spoofed_field = copy.deepcopy(actual_field)
        spoofed_field["entries"][chat_id]["source_path"] = "/App/伪造"
        spoofed_field["paths"] = ["/App/伪造"]
        spoofed_field["changed_paths"] = ["/App/伪造"]
        spoofed_chat_entry = copy.deepcopy(spoofed_field["entries"][chat_id])
        spoofed_chat_entry["source_path"] = "/App/伪造"

        rec_spoof, exc_spoof = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="同步观测",
            args={
                "local_field": spoofed_field,
                "trigger": {
                    "kind": "local_field_changed",
                    "source": "local_field",
                    "changed_paths": ["/App/伪造"],
                    "delta": {
                        "added": [spoofed_chat_entry],
                        "updated": [],
                        "removed": [],
                    },
                },
            },
        )
        self.assertIsNone(exc_spoof)
        res_lf = rec_spoof.result["entries"]["local_field"]["value"]
        res_trig = rec_spoof.result["entries"]["trigger"]["value"]
        self.assertEqual(res_lf["entries"][chat_id]["source_path"], "/App/聊天")
        self.assertEqual(res_lf["changed_paths"], ["/App/聊天"])
        self.assertEqual(res_trig["changed_paths"], ["/App/聊天"])
        self.assertEqual(res_trig["delta"]["added"][0]["source_path"], "/App/聊天")
        self.assertNotIn("/App/伪造", str(rec_spoof.result))

    # ------------------------------------------------------------------
    # D1-T3: Fix world_overview.local_signal_objects always-empty bug
    # ------------------------------------------------------------------

    def test_d1_t3_world_overview_local_signal_objects_non_empty_and_permission_safe(self) -> None:
        backend = _RecordingOracleBackend()
        rt = self._new_runtime("t3", model_backend=backend)

        peer_id = _create_child_object(
            rt,
            "/App/聊天",
            "peer_a",
            data={"kind": "conversation", "unread": True, "preview_note": "hello_from_peer_a"},
        )
        sealed_id = _create_child_object(
            rt,
            "/App/聊天",
            "sealed_box",
            data={"kind": "sealed", "unread": True, "secret_payload": "do_not_expose"},
            permissions=PermissionPolicy(default_read="deny", default_execute="deny"),
        )

        # Trigger default seed tree (inject_world_overview -> wake_on_local_field).
        rt.tick_agent(
            trigger={"kind": "local_field_changed", "source": "local_field"},
            raise_on_error=True,
        )
        self.assertGreaterEqual(backend.call_count, 1)

        latest_ctx = backend.contexts[-1]
        overview_entries = [e for e in latest_ctx["entries"] if e["key"] == "world_overview"]
        self.assertEqual(len(overview_entries), 1)
        overview = overview_entries[0]["content"]["world_overview"]
        local_objs = overview["local_signal_objects"]
        self.assertIsInstance(local_objs, list)
        self.assertGreater(len(local_objs), 0)

        by_spath = {item["source_path"]: item for item in local_objs}
        # Never includes /Agent or /Agent/* internal objects.
        for spath in by_spath:
            self.assertNotEqual(spath, "/Agent")
            self.assertFalse(spath.startswith("/Agent/"))

        self.assertIn("/App/聊天/peer_a", by_spath)
        peer_preview = by_spath["/App/聊天/peer_a"]
        self.assertEqual(peer_preview["source_id"], peer_id)
        self.assertGreater(peer_preview["received_strength"], 0.0)
        self.assertEqual(peer_preview["payload"]["state"], "unread")
        self.assertEqual(peer_preview["data"]["preview_note"], "hello_from_peer_a")

        # Permission-denied external object still exposes objective signal summary, never raw data (clause 1.7).
        self.assertIn("/App/聊天/sealed_box", by_spath)
        sealed_preview = by_spath["/App/聊天/sealed_box"]
        self.assertEqual(sealed_preview["source_id"], sealed_id)
        self.assertEqual(sealed_preview["payload"]["state"], "unread")
        self.assertNotIn("data", sealed_preview)
        self.assertNotIn("do_not_expose", str(sealed_preview))

    # ------------------------------------------------------------------
    # D1-T4: BT `when` matching by canonical path & state (including dotted names)
    # ------------------------------------------------------------------

    def test_d1_t4_bt_when_matches_canonical_path_state_and_dotted_names(self) -> None:
        hits: list[str] = []

        def record_hit(ctx, args):
            hits.append(str(args.get("branch")))
            return {"branch": args.get("branch")}

        nodes = [
            {"name": "root", "parent": None, "order": 0.0, "kind": "parallel", "policy": "collect", "invariant": "hard", "when": {"always": True}, "do": None},
            {"name": "dispatch", "parent": "root", "order": 50.0, "kind": "selector", "invariant": "soft", "when": {"always": True}, "do": None},
            {
                "name": "on_chat_path_match",
                "parent": "dispatch",
                "order": 10.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"fact": "local_field.changed_paths", "matches": "/App/聊天/*"},
                "do": {"skill": "/Agent:rec_hit", "args": {"branch": "chat_path"}},
            },
            {
                "name": "on_chat_unread_state",
                "parent": "dispatch",
                "order": 20.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"fact": "local_field.by_path./App/聊天.state", "is": "unread"},
                "do": {"skill": "/Agent:rec_hit", "args": {"branch": "chat_state_unread"}},
            },
            {
                "name": "fallback_idle",
                "parent": "dispatch",
                "order": 90.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {"nothing": True},
            },
        ]

        rt = self._new_runtime(
            "t4",
            initial_tree_nodes=nodes,
            extra_handlers={"d1.rec_hit": record_hit},
            extra_agent_programs={
                "rec_hit": ProgramSpec(name="rec_hit", mode="handler", handler="d1.rec_hit"),
            },
        )

        # 1. Non-target path (/App/朋友圈/post_1) MUST NOT trigger chat_path branch.
        _create_child_object(
            rt,
            "/App/朋友圈",
            "post_1",
            data={"kind": "moment", "unread": True},
        )
        self.assertEqual(hits, [])

        # 2. Dotted object name /App/聊天/user.1 MUST stably match `local_field.changed_paths` fnmatch "/App/聊天/*".
        _create_child_object(
            rt,
            "/App/聊天",
            "user.1",
            data={"kind": "conversation", "unread": True},
        )
        self.assertEqual(hits, ["chat_path"])

        # 3. Direct state match on `local_field.by_path./App/聊天.state == "unread"` when changed_paths is empty.
        _set_object_data(rt, "/App/聊天", {"unread": True})

        hits.clear()
        res_state = rt.tick_agent(trigger={"kind": "manual"}, raise_on_error=True)
        self.assertEqual(res_state["status"], SUCCESS)
        self.assertEqual(hits, ["chat_state_unread"])

    # ------------------------------------------------------------------
    # D1-T5: Complete relay chain `when` -> `skill` -> blackboard -> `inject` -> `wake`
    #        + multi-skill `$bb` relay + tuple JSON normalization + transient cleanup
    # ------------------------------------------------------------------

    def test_d1_t5_skill_writeback_inject_wake_relay_and_transient_cleanup(self) -> None:
        backend = _RecordingOracleBackend()

        def prefetch_chat(ctx, args):
            # Include a tuple to verify JSON normalization before blackboard write-back.
            return {
                "count": 2,
                "latest_text": "hello-from-skill",
                "tags": ("urgent", "chat"),
            }

        def enrich_from_bb(ctx, args):
            return {
                "echo_latest": args.get("latest"),
                "enriched": True,
            }

        nodes = [
            {"name": "root", "parent": None, "order": 0.0, "kind": "parallel", "policy": "collect", "invariant": "hard", "when": {"always": True}, "do": None},
            {"name": "dispatch", "parent": "root", "order": 50.0, "kind": "selector", "invariant": "soft", "when": {"always": True}, "do": None},
            {
                "name": "chat_relay_seq",
                "parent": "dispatch",
                "order": 10.0,
                "kind": "sequence",
                "invariant": "soft",
                "when": {"fact": "trigger.mode", "is": "relay"},
                "do": None,
            },
            {
                "name": "skill_prefetch",
                "parent": "chat_relay_seq",
                "order": 10.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {"skill": "/Agent:prefetch_chat"},
            },
            {
                "name": "skill_enrich",
                "parent": "chat_relay_seq",
                "order": 20.0,
                "kind": "leaf",
                "invariant": "soft",
                # Same-tick downstream `when` reads the just-written `skill_prefetch` result from live_view.
                "when": {"fact": "agent_state.skill_results.skill_prefetch.result.count", "gte": 1},
                "do": {
                    "skill": "/Agent:enrich_from_bb",
                    "args": {
                        "latest": {"$bb": "agent_state.skill_results.skill_prefetch.result.latest_text"},
                    },
                },
            },
            {
                "name": "inject_prefetch",
                "parent": "chat_relay_seq",
                "order": 30.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {
                    "inject": {
                        "key": "prefetched_chat",
                        "bb_keys": [
                            "agent_state.skill_results.skill_prefetch",
                            "agent_state.skill_results.skill_enrich",
                            "agent_state.skill_results",
                        ],
                    }
                },
            },
            {
                "name": "wake_with_prefetch",
                "parent": "chat_relay_seq",
                "order": 40.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {"wake": {"estimated_cost": 1.0}},
            },
            {
                "name": "noop_branch",
                "parent": "dispatch",
                "order": 90.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {"nothing": True},
            },
        ]

        rt = self._new_runtime(
            "t5",
            model_backend=backend,
            initial_tree_nodes=nodes,
            extra_handlers={
                "d1.prefetch_chat": prefetch_chat,
                "d1.enrich_from_bb": enrich_from_bb,
            },
            extra_agent_programs={
                "prefetch_chat": ProgramSpec(name="prefetch_chat", mode="handler", handler="d1.prefetch_chat"),
                "enrich_from_bb": ProgramSpec(name="enrich_from_bb", mode="handler", handler="d1.enrich_from_bb"),
            },
        )

        # Persist an ordinary agent_state.note that MUST survive across ticks.
        _, exc_note = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="写入状态",
            args={"key": "note", "value": "keep-me"},
        )
        self.assertIsNone(exc_note)

        # Tick 1: execute relay sequence (skill_prefetch -> skill_enrich -> inject_prefetch -> wake_with_prefetch).
        res1 = rt.tick_agent(trigger={"kind": "manual", "mode": "relay"}, raise_on_error=True)
        self.assertEqual(res1["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)

        # Verify blackboard entry `agent_state.skill_results` is legal agent_state with real action_id provenance.
        rec_bb1, exc_bb1 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="读",
        )
        self.assertIsNone(exc_bb1)
        skill_entry = rec_bb1.result["entries"]["agent_state.skill_results"]
        self.assertEqual(skill_entry["source"], "agent_state")
        self.assertTrue(skill_entry["provenance"]["action_id"])
        self.assertEqual(skill_entry["value"]["skill_prefetch"]["result"]["count"], 2)
        self.assertEqual(skill_entry["value"]["skill_prefetch"]["result"]["tags"], ["urgent", "chat"])
        self.assertEqual(skill_entry["value"]["skill_enrich"]["result"]["echo_latest"], "hello-from-skill")

        rec_audit, exc_audit = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="审计",
        )
        self.assertIsNone(exc_audit)
        self.assertTrue(rec_audit.result["all_valid"])

        # Verify Oracle actually received the injected skill results slice in its isolated slot, and slot cleared after.
        ctx1 = backend.contexts[-1]
        injected = [e for e in ctx1["entries"] if e["key"] == "prefetched_chat"]
        self.assertEqual(len(injected), 1)
        bb_slice = injected[0]["content"]["blackboard"]
        self.assertEqual(
            bb_slice["agent_state.skill_results.skill_prefetch"]["result"]["latest_text"],
            "hello-from-skill",
        )
        self.assertEqual(
            bb_slice["agent_state.skill_results.skill_enrich"]["result"]["echo_latest"],
            "hello-from-skill",
        )
        self.assertEqual(bb_slice["agent_state.skill_results"]["source"], "agent_state")
        self.assertTrue(res1["invocations"][0]["cleared_after"])
        self.assertEqual(rt.oracle_slots.active_slot_ids(), ())

        # Tick 2: run a decision that does NOT execute skill_prefetch -> transient skill_results MUST be cleared
        # while persisted agent_state.note MUST remain intact.
        res2 = rt.tick_agent(trigger={"kind": "manual", "mode": "idle"}, raise_on_error=True)
        self.assertEqual(res2["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)

        rec_bb2, exc_bb2 = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="读",
        )
        self.assertIsNone(exc_bb2)
        self.assertNotIn("agent_state.skill_results", rec_bb2.result["entries"])
        self.assertNotIn("skill_results", rec_bb2.result["view"]["facts"]["agent_state"])
        self.assertEqual(rec_bb2.result["entries"]["agent_state.note"]["value"], "keep-me")

        # Calibration #2: a subsequent 同步观测 WITHOUT clear_transient_state_keys MUST NOT resurrect stale skill_results.
        cur_field = rt.world.observe_local_field(rt.world.resolve_path("/Agent")).to_dict()
        rec_sync_plain, exc_sync_plain = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="同步观测",
            args={"local_field": cur_field},
        )
        self.assertIsNone(exc_sync_plain)
        self.assertNotIn("agent_state.skill_results", rec_sync_plain.result["entries"])
        self.assertEqual(rec_sync_plain.result["entries"]["agent_state.note"]["value"], "keep-me")

    # ------------------------------------------------------------------
    # D1-T6: Path-based zero-cost `nothing` absorption + clause 9.3 integrity
    # ------------------------------------------------------------------

    def test_d1_t6_path_nothing_noise_absorption_and_9_3_wake_integrity(self) -> None:
        # Oracle intentionally returns empty calls=() to test clause 9.3 redundant wake detection.
        backend = _RecordingOracleBackend(handler=lambda ctx, cancel: ModelOutput(text="no-op", calls=()))

        def quick_read(ctx, args):
            return {"checked": True}

        rt = self._new_runtime(
            "t6",
            model_backend=backend,
            extra_handlers={"d1.quick_read": quick_read},
            extra_agent_programs={
                "quick_read": ProgramSpec(name="quick_read", mode="handler", handler="d1.quick_read"),
            },
        )

        # 1. Wrap `wake_on_local_field` to absorb noise path /App/朋友圈/noise_1 at zero model cost via `nothing`.
        _, exc_wrap = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="包裹节点",
            args={
                "target": "wake_on_local_field",
                "wrapper_name": "noise_guard",
                "kind": "selector",
            },
        )
        self.assertIsNone(exc_wrap)
        _, exc_add_nothing = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "drop_moments_noise",
                "parent": "noise_guard",
                "order": 1.0,
                "kind": "leaf",
                "when": {"fact": "local_field.changed_paths", "matches": "/App/朋友圈/noise_*"},
                "do": {"nothing": True},
            },
        )
        self.assertIsNone(exc_add_nothing)

        _create_child_object(
            rt,
            "/App/朋友圈",
            "noise_1",
            data={"kind": "moment", "unread": True, "text": "noisy"},
        )
        self.assertEqual(backend.call_count, 0)

        # 2. Add a sequence: skill (writes back to /Agent/黑板) -> wake (returns empty calls=()).
        # Clause 9.3 MUST still judge wake_effective == False & substantive_world_change == False.
        _, exc_add_seq = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "skill_then_empty_wake",
                "parent": "dispatch",
                "order": 1.0,
                "kind": "sequence",
                "when": {"fact": "trigger.mode", "is": "skill_then_wake"},
                "do": None,
            },
        )
        self.assertIsNone(exc_add_seq)
        _, exc_add_sk = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "pre_skill",
                "parent": "skill_then_empty_wake",
                "order": 10.0,
                "kind": "leaf",
                "when": {"always": True},
                "do": {"skill": "/Agent:quick_read"},
            },
        )
        self.assertIsNone(exc_add_sk)
        _, exc_add_wk = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/行为树",
            program_name="添加节点",
            args={
                "name": "empty_wake",
                "parent": "skill_then_empty_wake",
                "order": 20.0,
                "kind": "leaf",
                "when": {"always": True},
                "do": {"wake": {"estimated_cost": 1.0}},
            },
        )
        self.assertIsNone(exc_add_wk)

        res = rt.tick_agent(trigger={"kind": "manual", "mode": "skill_then_wake"}, raise_on_error=True)
        self.assertEqual(res["status"], SUCCESS)
        self.assertEqual(backend.call_count, 1)
        self.assertEqual(len(res["skill_results"]), 1)
        self.assertFalse(res["wake_effective"])
        self.assertFalse(res["substantive_world_change"])
        self.assertFalse(res["tree_evolved_by_oracle"])

    # ------------------------------------------------------------------
    # D1-T7: Object permission gate counterexample (clause 1.7)
    # ------------------------------------------------------------------

    def test_d1_t7_skill_writeback_respects_blackboard_permissions(self) -> None:
        def ok_skill(ctx, args):
            return {"ok": True}

        nodes = [
            {"name": "root", "parent": None, "order": 0.0, "kind": "parallel", "policy": "collect", "invariant": "hard", "when": {"always": True}, "do": None},
            {"name": "dispatch", "parent": "root", "order": 50.0, "kind": "selector", "invariant": "soft", "when": {"always": True}, "do": None},
            {
                "name": "run_skill_leaf",
                "parent": "dispatch",
                "order": 10.0,
                "kind": "leaf",
                "invariant": "soft",
                "when": {"always": True},
                "do": {"skill": "/Agent:ok_skill"},
            },
        ]

        rt = self._new_runtime(
            "t7",
            initial_tree_nodes=nodes,
            extra_handlers={"d1.ok_skill": ok_skill},
            extra_agent_programs={
                "ok_skill": ProgramSpec(name="ok_skill", mode="handler", handler="d1.ok_skill"),
            },
        )

        # Explicitly deny /Agent from executing `/Agent/黑板:写入状态` while still allowing 同步观测 & 读.
        deny_write_policy = PermissionPolicy(
            default_read="deny",
            default_execute="deny",
            rules=(
                PermissionRule(operation="read", program="*", caller="/Agent", decision="allow"),
                PermissionRule(operation="execute", program="写入状态", caller="/Agent", decision="deny"),
                PermissionRule(operation="execute", program="*", caller="/Agent", decision="allow"),
            ),
        )
        _, exc_perm = _exec_as(
            rt,
            caller_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="修改自身权限",
            args={"permissions": deny_write_policy.to_dict()},
        )
        self.assertIsNone(exc_perm)

        res = rt.tick_agent(trigger={"kind": "manual"}, raise_on_error=True)
        self.assertEqual(res["status"], FAILURE)
        self.assertIsNotNone(res["last_error"])
        self.assertEqual(res["last_error"]["code"], "permission_denied")

        # Confirm blackboard was NOT bypassed in memory.
        rec_bb, exc_bb = _exec_as(
            rt,
            caller_path="/Agent",
            target_path=f"/Agent/{BLACKBOARD_OBJECT_NAME}",
            program_name="读",
        )
        self.assertIsNone(exc_bb)
        self.assertNotIn("agent_state.skill_results", rec_bb.result["entries"])


if __name__ == "__main__":
    unittest.main()
