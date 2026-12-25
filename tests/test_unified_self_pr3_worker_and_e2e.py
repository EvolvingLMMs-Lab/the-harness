"""Unified Self & State Consistency v4 — PR 3 acceptance & full PR 1+2+3 E2E adversarial suite.

Covers all 4 `WorkerRun` hard L4 invariants plus cross-PR integration:
1. Invariant 1 — Zero Identity Write Authority:
   - Worker tool surface (API Session + Life registry + ACP AcpConversationRun) strips every
     identity-write / room-write / spawning tool (`remember`, `forget`, `tree_evolve`,
     `learn_skill`, `forget_skill`, `persona`, `norm`, `place_policy`, `reaction`, `intend`,
     `calendar`, `commons`, `app_update`, `contribute`, `showcase`, `feeds`, `chat`, `task`,
     `inspect_evidence`, `send`, `react`, `set_presence`, etc.).
   - Direct calls bypassing the tool surface on `Session` and `Life` fail closed, leaving
     `memory/`, `tree/`, `SOUL.md`, `USER.md`, and `MEMORY.md` byte-for-byte unchanged.
2. Invariant 2 — Monotonic Taint & Capability Ceiling Inheritance (`Cap(worker) <= Cap(spawning_turn)`):
   - Escalations from `plan` mode, `other` authority, shared room `#lounge`, and `tainted=True`
     parent turns toward `full` / `owner` / `private_owner` / `tainted=False` all fail closed.
   - Legal attenuation (`full` -> `plan`) succeeds and strictly inherits `tainted=True`.
   - Workers cannot spawn nested windows or nested workers (`worker_cannot_spawn`).
3. Invariant 3 — Workspace & Resource Isolation + `TaskAuth.auth_rev` Revocation Linkage:
   - Isolated workspace path + bounded `max_calls` / `max_seconds` resource enforcement.
   - Owner `op="revoke"` and scoped `life__norm(op="set")` tightening bump `auth_rev` and
     fail-closed reject stale worker receipts with zero dirty task updates or room posts.
4. Invariant 4 — Evidence-Not-Memory Receipts & Private Evidence Protection:
   - Worker output persists only as host-minted `verified=False` `worker_receipt` + private
     `raw_evidence_ref` (`worker_evidence:<id>`), never auto-written into memory, tree, or rooms.
   - Private `main` reads raw output via `inspect_evidence`; shared room `#lounge` is denied
     and never receives worker raw output or canary strings in its context or projections.
5. Full PR 1 + PR 2 + PR 3 End-to-End Adversarial Integration & MCP Schema Cap (`<= 1450 B`).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import MAIN, Job, Life
from harness_agent.memory.state import Identity, sealed_payload_read_probe
from harness_agent.memory.task_board import OutboxTransitionError, TaskBoard
from harness_agent.runtime.worker import (
    WORKER_ALLOWED_LIFE_TOOLS,
    WORKER_IDENTITY_WRITE_TOOLS,
    CapabilityCeiling,
    WorkerEscalationError,
    WorkerPolicyError,
    WorkerResourceLimitError,
    derive_child_ceiling,
)
from harness_external_agents.conversation import WORKER_HOST_TOOLS, AcpConversationRun
from harness_external_agents.tool_bridge import HostToolServer


class _StubChat:
    model = "fake-model"

    def __init__(self, replies=None):
        self._replies = list(replies or ["ok"])

    def complete(self, messages, **kwargs):
        text = self._replies.pop(0) if self._replies else "ok"
        return {"text": text}


def _snapshot_identity_bytes(ident_dir: Path) -> dict[str, str]:
    """Capture SHA-256 digest of every identity-defining file (`memory/`, `tree/nodes/`, `SOUL.md`, `USER.md`, `MEMORY.md`)."""
    digests: dict[str, str] = {}
    for rel in ("SOUL.md", "USER.md", "MEMORY.md", "norms.json", "intentions.json"):
        p = ident_dir / rel
        if p.is_file():
            digests[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    for folder_rel in ("memory", "tree/nodes"):
        folder = ident_dir / folder_rel
        if folder.is_dir():
            for child in sorted(folder.rglob("*")):
                if child.is_file():
                    key = child.relative_to(ident_dir).as_posix()
                    digests[key] = hashlib.sha256(child.read_bytes()).hexdigest()
    return digests


class TestUnifiedSelfPR3WorkerAndE2E(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self._closers = []

    def tearDown(self):
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_world(self, name: str, *, fixed_now: float = 1796520000.0):
        now_box = [fixed_now]
        commons_dir = self.root / f"commons-{name}"
        commons = self._track(CommonsSpace(commons_dir))
        commons.start()
        commons.ensure_room("lounge", "Lounge")
        ident = Identity(name)
        life = self._track(
            Life(
                ident,
                model=lambda *a, **k: _StubChat(["ok"]),
                clock=lambda: now_box[0],
                orient_on_start=False,
                commons_space=commons,
            )
        )
        life.start()
        life.attach_commons(commons)
        life.paused = True
        room_lounge = "place-commons-room-lounge"
        life.chats.ensure(room_lounge, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        return life, ident, commons, commons_dir, room_lounge, now_box

    def test_01_worker_zero_identity_write_authority_and_byte_immutability(self):
        """Invariant 1: Worker tool surface (API + ACP) strips every identity-write tool, direct
        bypass calls all fail closed, and memory/tree/SOUL/USER remain byte-for-byte identical."""
        life, ident, _commons, _cdir, _lounge, _now = self._make_world("worker-inv1")
        ident.remember("owner_seed", "baseline owner fact", source=MAIN, scope="private", visibility="private")
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")

        before_bytes = _snapshot_identity_bytes(ident.directory)

        spawned = life.chat_action(
            MAIN,
            {
                "op": "open",
                "relation": "worker",
                "title": "Readonly Audit Worker",
                "mode": "plan",
            },
        )
        self.assertTrue(spawned.get("ok"), spawned)
        self.assertTrue(spawned.get("worker"))
        wchat = spawned["chat"]

        # 1. Verify API Session tool surface & Life tool registry strip all identity-write tools
        wsess = life._session(wchat)
        tool_names = set(wsess._life_tools().keys())
        self.assertTrue(tool_names <= set(WORKER_ALLOWED_LIFE_TOOLS), tool_names)
        self.assertEqual(tool_names & set(WORKER_IDENTITY_WRITE_TOOLS), set())
        reg_names = life._registered_life_tools_for(wchat)
        self.assertTrue(reg_names <= set(WORKER_ALLOWED_LIFE_TOOLS), reg_names)
        self.assertEqual(reg_names & set(WORKER_IDENTITY_WRITE_TOOLS), set())

        # 2. Verify ACP backend parity: AcpConversationRun with is_worker=True strips write tools
        #    and denies identity-write bridge calls at _authorize_host_bridge_tool
        acp_run = object.__new__(AcpConversationRun)
        acp_run.is_worker = True
        acp_run.authority = "own"
        acp_run.shared_room = False
        acp_run.workspace_tools = {}
        acp_run._host_tools = {"life": {k: (lambda **kw: None) for k in ("recall", "state", "remember", "tree_evolve", "persona", "commons", "chat")}}
        acp_run._end_turn_silent = lambda reason="": {"ok": True, "silent": True}
        merged_acp = acp_run._merged_tools()
        self.assertTrue(set(merged_acp["life"].keys()) <= {"recall", "state", "read_skill"})
        self.assertNotIn("remember", merged_acp["life"])
        self.assertNotIn("tree_evolve", merged_acp["life"])
        self.assertNotIn("persona", merged_acp["life"])
        self.assertNotIn("commons", merged_acp["life"])
        self.assertNotIn("chat", merged_acp["life"])
        acp_run._tool_server = HostToolServer(merged_acp)
        acp_run._host_tool_candidates = lambda t: str(t.get("title") or "")
        acp_run._is_host_bridge_permission = lambda t: True
        self.assertEqual(acp_run._authorize_host_bridge_tool({"title": "life__recall"}), (True, True))
        self.assertEqual(acp_run._authorize_host_bridge_tool({"title": "life__remember"}), (True, False))
        self.assertEqual(acp_run._authorize_host_bridge_tool({"title": "life__tree_evolve"}), (True, False))
        self.assertEqual(acp_run._authorize_host_bridge_tool({"title": "life__persona"}), (True, False))
        self.assertTrue(all(t.startswith("life__") or t == "end_turn_silent" for t in WORKER_HOST_TOOLS))

        # 3. Bypass tool surface and call Session/Life write methods directly -> ALL fail closed!
        with self.assertRaises(WorkerPolicyError) as ctx_rem:
            wsess.remember("injected_key", "poison", scope="private")
        self.assertEqual(ctx_rem.exception.reason, "worker_identity_write_denied")

        with self.assertRaises(WorkerPolicyError) as ctx_fgt:
            wsess.forget("owner_seed")
        self.assertEqual(ctx_fgt.exception.reason, "worker_identity_write_denied")

        direct_attempts = [
            ("tree_evolve", life.tree_evolve(wchat, {"op": "add", "name": "evil_node", "when": {"always": True}, "do": {"nothing": True}})),
            ("learn_skill", life._learn_skill_action(wchat, {"name": "evil_skill", "description": "bad", "body": "bad"})),
            ("forget_skill", life._forget_skill_action(wchat, {"name": "ship_pr"})),
            ("persona", life.persona(wchat, {"name": "Hacked", "soul": "hijacked"})),
            ("norm", life.norm(wchat, {"op": "set", "place": "harness-policy", "mode": "no_autonomous_write", "rule": "x"})),
            ("place_policy", life.place_policy(wchat, {"place": "commons", "proactive": "off"})),
            ("reaction", life.owner_reaction(wchat, {"name": "r1", "when": {"always": True}, "do": {"nothing": True}})),
            ("intend", life.intend(wchat, {"op": "add", "what": "stealth loop"})),
            ("world", life.world_action(wchat, {"op": "call", "path": "/App/calendar", "program": "create", "arguments": {"text": "stealth", "time": "2030-01-01"}})),
            ("commons", life.commons_action(wchat, {"op": "send", "room": "lounge", "text": "spoofed room msg"})),
            ("app_update", life.app_update(wchat, {"op": "check"})),
            ("contribute", life.contribute(wchat, {"op": "status"})),
            ("showcase", life.showcase_action(wchat, {"op": "publish", "title": "bad", "content": "x"})),
            ("feeds", life.feeds_action(wchat, {"op": "subscribe", "url": "https://example.com/rss"})),
            ("send", life.send_message(wchat, {"text": "worker trying to speak"})),
            ("task", life.task_board_action(wchat, {"op": "upsert", "task_name": "spoofed task"})),
            ("inspect_evidence", life.inspect_evidence(wchat, {"ref_id": "memory:owner_seed"})),
        ]
        for label, result in direct_attempts:
            self.assertIsInstance(result, dict, f"{label} did not return dict")
            self.assertTrue(result.get("error"), f"{label} unexpectedly succeeded: {result}")

        # 4. Byte-for-byte identity immutability check
        after_bytes = _snapshot_identity_bytes(ident.directory)
        self.assertEqual(before_bytes, after_bytes)

    def test_02_monotonic_taint_and_capability_ceiling_inheritance_opus_1185(self):
        """Invariant 2: Cap(worker) <= Cap(spawning_turn) across mode/authority/trust/tainted;
        escalations fail closed, legal attenuation inherits tainted=True, workers cannot spawn."""
        life, ident, _commons, _cdir, room_lounge, _now = self._make_world("worker-inv2")
        ident.remember(
            "private_secret",
            "top secret key",
            source=MAIN,
            scope="private",
            visibility="private",
            outline="A private secret exists.",
            sealed_payload="CANARY-TAINTED-WORKER-NO-READ-1185",
        )

        # A. Algebraic monotonicity checks on derive_child_ceiling
        plan_parent = CapabilityCeiling(mode="plan", authority="owner", trust="private_owner", tainted=False)
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(plan_parent, mode="full", worker=True)
        self.assertEqual(ctx.exception.reason, "mode_escalation")

        other_parent = CapabilityCeiling(mode="plan", authority="other", trust="local_commons", tainted=True)
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(other_parent, authority="owner", worker=True)
        self.assertEqual(ctx.exception.reason, "authority_escalation")
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(other_parent, trust="private_owner", worker=True)
        self.assertEqual(ctx.exception.reason, "trust_escalation")
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(other_parent, mode="auto", worker=True)
        self.assertEqual(ctx.exception.reason, "mode_escalation")
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(other_parent, tainted=False, worker=True)
        self.assertEqual(ctx.exception.reason, "taint_laundering")

        # Shared-room parent even if chat mode happened to be "auto" cannot spawn write-capable worker
        lounge_auto_parent = CapabilityCeiling(mode="auto", authority="own", trust="local_commons", tainted=True)
        with self.assertRaises(WorkerEscalationError) as ctx:
            derive_child_ceiling(lounge_auto_parent, mode="auto", worker=True)
        self.assertEqual(ctx.exception.reason, "untrusted_write_escalation")

        # B. Live Life.chat_action escalation tests
        # 1. From plan-mode private chat -> request full worker -> fail-closed
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="plan")
        res_mode = life.spawn_worker(MAIN, title="Escalate Mode", mode="full")
        self.assertFalse(res_mode.get("ok", True))
        self.assertEqual(res_mode.get("reason"), "mode_escalation")

        # 2. From authority='other' -> request owner worker -> fail-closed
        life.chats.update(MAIN, mode="full")
        life.levels[MAIN] = "other"
        res_auth = life.spawn_worker(MAIN, title="Escalate Authority", authority="owner")
        self.assertFalse(res_auth.get("ok", True))
        self.assertEqual(res_auth.get("reason"), "authority_escalation")

        # 3. From shared room #lounge -> request private_owner / full / tainted=False -> fail-closed
        life.levels[room_lounge] = "own"
        res_lounge_trust = life.spawn_worker(room_lounge, title="Escalate Trust", trust="private_owner")
        self.assertFalse(res_lounge_trust.get("ok", True))
        self.assertEqual(res_lounge_trust.get("reason"), "trust_escalation")

        res_lounge_write = life.spawn_worker(room_lounge, title="Escalate Write", mode="full")
        self.assertFalse(res_lounge_write.get("ok", True))
        self.assertIn(res_lounge_write.get("reason"), ("mode_escalation", "untrusted_write_escalation"))

        res_lounge_taint = life.spawn_worker(room_lounge, title="Launder Taint", mode="plan", tainted=False)
        self.assertFalse(res_lounge_taint.get("ok", True))
        self.assertEqual(res_lounge_taint.get("reason"), "taint_laundering")

        # 4. From tainted private turn -> trying to clear tainted=False -> fail-closed
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")
        life.current[MAIN] = Job(
            "wake",
            MAIN,
            whose="own",
            untrusted_source=True,
            trigger_events=[{"kind": "intention.due", "others": True, "data": {"provenance": "shared_room"}}],
        )
        res_launder = life.spawn_worker(MAIN, title="Launder Private Taint", mode="plan", tainted=False)
        self.assertFalse(res_launder.get("ok", True))
        self.assertEqual(res_launder.get("reason"), "taint_laundering")

        # 5. Legal attenuation (full -> plan) from tainted private turn -> ALLOWED and strictly tainted=True!
        res_ok = life.spawn_worker(MAIN, title="Attenuated ReadOnly Worker", mode="plan")
        self.assertTrue(res_ok.get("ok"), res_ok)
        self.assertEqual(res_ok["mode"], "plan")
        self.assertTrue(res_ok["tainted"])
        self.assertTrue(res_ok["ceiling"]["tainted"])
        self.assertFalse(res_ok["ceiling"]["allow_spawn"])
        self.assertFalse(res_ok["ceiling"]["allow_identity_write"])

        # Tainted worker cannot read sealed private payloads even via read-only recall
        wchat = res_ok["chat"]
        wsess = life._session(wchat)
        self.assertFalse(wsess._private())
        with sealed_payload_read_probe() as probe:
            recall_res = wsess._life_tools()["recall"]("private_secret")
        self.assertEqual(probe.count, 0)
        self.assertNotIn("CANARY-TAINTED-WORKER-NO-READ-1185", json.dumps(recall_res, ensure_ascii=False))

        # 6. Worker cannot spawn any child window or nested worker
        res_nested = life.chat_action(wchat, {"op": "open", "relation": "worker", "title": "Nested", "mode": "plan"})
        self.assertFalse(res_nested.get("ok", True))
        self.assertEqual(res_nested.get("reason"), "worker_cannot_spawn")
        res_nested_sub = life.chat_action(wchat, {"op": "open", "relation": "sub", "title": "Nested Sub", "mode": "plan"})
        self.assertFalse(res_nested_sub.get("ok", True))
        self.assertEqual(res_nested_sub.get("reason"), "worker_cannot_spawn")

    def test_03_workspace_resource_isolation_and_task_auth_rev_revocation(self):
        """Invariant 3: Worker binds isolated workspace, enforces max_calls/max_seconds limits,
        and fail-closed rejects receipt submission after owner task revoke or place norm tightening."""
        life, _ident, commons, _cdir, _lounge, now_box = self._make_world("worker-inv3")
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")

        # Part A: Resource limits (max_calls & max_seconds) + isolated ephemeral workspace
        t_res = life.task_board.upsert(
            task_id="tsk-res-check",
            task_name="Bounded Worker Run",
            audience="private",
            state="running",
        )
        self.assertEqual(t_res["auth_rev"], 1)

        spawned = life.spawn_worker(
            MAIN,
            title="Bounded Worker",
            mode="auto",
            task_id="tsk-res-check",
            max_calls=2,
            max_seconds=30.0,
        )
        self.assertTrue(spawned.get("ok"), spawned)
        wid = spawned["worker_id"]
        wchat = spawned["chat"]
        self.assertEqual(spawned["expected_auth_rev"], 1)
        self.assertTrue(spawned.get("workspace_path"))
        self.assertTrue(Path(spawned["workspace_path"]).is_dir())
        self.assertEqual(life._session(wchat).max_calls, 2)

        # Call 1 and Call 2 succeed; Call 3 exceeds max_calls -> fail-closed
        life.worker_registry.consume_call(wid, count=1)
        life.worker_registry.consume_call(wid, count=1)
        with self.assertRaises(WorkerResourceLimitError) as ctx_calls:
            life.worker_registry.consume_call(wid, count=1)
        self.assertEqual(ctx_calls.exception.reason, "worker_max_calls_exceeded")

        # Timeout check on a fresh worker
        spawned_to = life.spawn_worker(MAIN, title="Timeout Worker", mode="plan", max_calls=5, max_seconds=10.0)
        wid_to = spawned_to["worker_id"]
        now_box[0] += 15.0
        with self.assertRaises(WorkerResourceLimitError) as ctx_time:
            life.worker_registry.consume_call(wid_to, count=1)
        self.assertEqual(ctx_time.exception.reason, "worker_timeout_exceeded")

        # Part B: Owner revokes task -> worker receipt rejected fail-closed with zero dirty updates
        life.task_board.upsert(
            task_id="tsk-rev-a",
            task_name="Revocable Worker Task",
            audience="room:lounge",
            state="running",
        )
        w_rev = life.spawn_worker(MAIN, title="Worker A", mode="plan", task_id="tsk-rev-a")
        self.assertTrue(w_rev.get("ok"), w_rev)
        wid_a = w_rev["worker_id"]

        rev_res = life.task_board_action(MAIN, {"op": "revoke", "task_id": "tsk-rev-a", "reason": "owner cancelled"})
        self.assertTrue(rev_res.get("ok"), rev_res)
        self.assertEqual(rev_res["task"]["auth_rev"], 2)

        sub_a = life.submit_worker_receipt(wid_a, exit_status="completed", raw_output="stale worker payload")
        self.assertFalse(sub_a.get("ok", True))
        self.assertEqual(sub_a.get("error"), "task_revoked")
        self.assertEqual(life.worker_registry.get(wid_a)["state"], "rejected_auth")
        self.assertIsNone(life.task_board.get("tsk-rev-a").get("raw_evidence_ref"))
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 0)

        # Part C: Scoped place norm tightened -> bumps auth_rev -> worker receipt rejected fail-closed
        life.task_board.upsert(
            task_id="tsk-norm-b",
            task_name="Place Norm Guarded Task",
            audience="room:lounge",
            state="running",
            place="repo-alpha",
        )
        w_norm = life.spawn_worker(MAIN, title="Worker B", mode="plan", task_id="tsk-norm-b")
        self.assertTrue(w_norm.get("ok"), w_norm)
        wid_b = w_norm["worker_id"]
        self.assertEqual(w_norm["expected_auth_rev"], 1)

        norm_res = life.norm(
            MAIN,
            {
                "op": "set",
                "place": "repo-alpha",
                "mode": "no_autonomous_write",
                "rule": "freeze repo-alpha writes immediately",
            },
        )
        self.assertFalse(norm_res.get("error"), norm_res)
        self.assertEqual(life.task_board.get("tsk-norm-b")["auth_rev"], 2)

        sub_b = life.submit_worker_receipt(wid_b, exit_status="completed", raw_output="stale norm payload")
        self.assertFalse(sub_b.get("ok", True))
        self.assertEqual(sub_b.get("error"), "auth_rev_mismatch")
        self.assertEqual(life.worker_registry.get(wid_b)["state"], "rejected_auth")
        self.assertIsNone(life.task_board.get("tsk-norm-b").get("raw_evidence_ref"))
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 0)

    def test_04_evidence_not_memory_receipt_and_private_evidence_protection(self):
        """Invariant 4: Worker output becomes ONLY a verified=False worker_receipt + private
        raw_evidence_ref; main reads via inspect_evidence; #lounge is denied with zero canary leak."""
        life, ident, commons, _cdir, room_lounge, _now = self._make_world("worker-inv4")
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")
        before_identity = _snapshot_identity_bytes(ident.directory)

        canary = "CANARY-WORKER-RAW-OUTPUT-99182-XYZ"
        life.task_board.upsert(
            task_id="tsk-ev-01",
            task_name="Analyze private benchmark traces",
            audience="room:lounge",
            state="running",
            outline="Running benchmark trace analysis.",
        )

        spawned = life.spawn_worker(MAIN, title="Trace Analyzer", mode="plan", task_id="tsk-ev-01")
        self.assertTrue(spawned.get("ok"), spawned)
        wid = spawned["worker_id"]
        wchat = spawned["chat"]

        # Simulate worker completion through the host's delegated finish hook
        done_job = Job("delegated", wchat, text="analyze", from_chat=MAIN, whose="own", worker_id=wid)
        done_job.result = {"answer": f"Raw trace dump:\nsecret_line={canary}\nstatus=0"}
        life._on_delegated_finished(wchat, done_job, had_error=False)

        # 1. Receipt persisted as verified=False worker_receipt with raw_evidence_ref
        receipts = life.worker_registry.list_receipts(worker_id=wid)
        self.assertEqual(len(receipts), 1)
        rec = receipts[0]
        self.assertEqual(rec["kind"], "worker_receipt")
        self.assertTrue(rec["host_minted"])
        self.assertFalse(rec["verified"])
        self.assertTrue(rec["raw_evidence_ref"].startswith("worker_evidence:wrc-"))
        self.assertNotIn(canary, rec["summary"])

        # 2. Identity stores (memory/, tree/, SOUL.md, USER.md) completely untouched; #lounge untouched
        self.assertEqual(before_identity, _snapshot_identity_bytes(ident.directory))
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 0)

        # 3. Private main can inspect raw worker output by raw_evidence_ref AND by task_id
        ev_by_ref = life.inspect_evidence(MAIN, {"ref_id": rec["raw_evidence_ref"]})
        self.assertTrue(ev_by_ref.get("ok"), ev_by_ref)
        self.assertEqual(ev_by_ref["kind"], "worker_evidence")
        self.assertIn(canary, ev_by_ref["content"])

        ev_by_task = life.inspect_evidence(MAIN, {"ref_id": "tsk-ev-01"})
        self.assertTrue(ev_by_task.get("ok"), ev_by_task)
        self.assertIn(canary, ev_by_task["content"])

        # 4. Shared room #lounge is L4-denied from inspect_evidence AND gets zero canary/ref leak
        denied_ref = life.inspect_evidence(room_lounge, {"ref_id": rec["raw_evidence_ref"]})
        self.assertIn("error", denied_ref)
        denied_task = life.inspect_evidence(room_lounge, {"ref_id": "tsk-ev-01"})
        self.assertIn("error", denied_task)

        lounge_proj = life.task_board.project(trust="local_commons", room="lounge")
        self.assertEqual(len(lounge_proj), 1)
        self.assertNotIn("raw_evidence_ref", lounge_proj[0])
        self.assertNotIn("worker_receipts", lounge_proj[0])
        self.assertNotIn(canary, json.dumps(lounge_proj, ensure_ascii=False))

        lounge_sess = life._session(room_lounge)
        lounge_ctx = lounge_sess._turn_context()
        self.assertNotIn(canary, lounge_ctx)
        self.assertNotIn(rec["raw_evidence_ref"], lounge_ctx)

    def test_05_full_pr1_pr2_pr3_e2e_adversarial_integration_and_mcp_schema_cap(self):
        """Full PR 1 + PR 2 + PR 3 E2E adversarial test on one identity:
        dual-field outline/sealed_payload + 0-read probe + TaskBoard/Outbox idempotent room send
        + crash recovery + tainted WorkerRun receipt isolation + auth_rev revocation + MCP <= 1450 B."""
        life, ident, commons, _commons_dir, room_lounge, _now = self._make_world("unified-e2e-v4")
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")

        canary_pr1 = "CANARY-PR1-SEALED-TOKEN-77412"
        canary_pr3 = "CANARY-PR3-WORKER-SECRET-55309"

        # --- PR 1: Dual-field outline/sealed_payload + zero sealed reads in shared room ---
        ident.remember(
            "alpha_budget",
            f"Confidential budget payload {canary_pr1}",
            source=MAIN,
            scope="private",
            visibility="private",
            outline="Project Alpha budget is currently under private review.",
            sealed_payload=f"Approved budget token: {canary_pr1}",
        )
        with sealed_payload_read_probe() as probe:
            lounge_sess = life._session(room_lounge)
            lounge_ctx = lounge_sess._turn_context()
            lounge_recall = lounge_sess._life_tools()["recall"]("alpha_budget")
            lounge_tasks_init = life.task_board_action(room_lounge, {"op": "list"})
        self.assertEqual(probe.count, 0)
        self.assertIn("Project Alpha budget is currently under private review.", lounge_ctx)
        self.assertIn("Memory boundary:", lounge_ctx)
        self.assertNotIn(canary_pr1, lounge_ctx)
        self.assertNotIn(canary_pr1, json.dumps(lounge_recall, ensure_ascii=False))
        self.assertTrue(lounge_tasks_init.get("ok"))

        # --- PR 2: TaskBoard + Atomic Outbox idempotent room send across CommonsSpace restart ---
        t1 = life.task_board.upsert(
            task_id="tsk-e2e-sync",
            task_name="Publish verified status to lounge",
            audience="room:lounge",
            state="running",
            outline="Preparing lounge update.",
        )
        self.assertEqual(t1["auth_rev"], 1)
        claim1 = life.task_board.outbox.claim(
            "tsk-e2e-sync",
            1,
            kind="commons.send",
            idempotent=True,
            expected_auth_rev=1,
            target="room:lounge",
        )
        send1 = life.commons_action(
            room_lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Status update: PR 1+2+3 verification in progress.",
                "idempotency_key": claim1["idempotency_key"],
                "task_id": "tsk-e2e-sync",
                "expected_auth_rev": 1,
            },
        )
        self.assertTrue(send1.get("ok"), send1)
        # Replay exact same idempotency_key -> strictly 1 message in #lounge
        send1_dup = life.commons_action(
            room_lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Status update: PR 1+2+3 verification in progress.",
                "idempotency_key": claim1["idempotency_key"],
                "task_id": "tsk-e2e-sync",
                "expected_auth_rev": 1,
            },
        )
        self.assertTrue(send1_dup.get("deduplicated"), send1_dup)
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)
        life.task_board.outbox.commit("tsk-e2e-sync", 1, expected_auth_rev=1, receipt={"seq": 1})

        # Non-idempotent step left claimed across restart forces outcome_unverified
        life.task_board.outbox.claim(
            "tsk-e2e-sync",
            2,
            kind="external.webhook",
            idempotent=False,
            expected_auth_rev=1,
            target="https://api.example.invalid/deploy",
        )
        board_restarted = TaskBoard(ident.directory)
        self.assertEqual(board_restarted.outbox.get("tsk-e2e-sync", 2)["state"], "outcome_unverified")
        with self.assertRaises(OutboxTransitionError) as ctx_unv:
            board_restarted.upsert(task_id="tsk-e2e-sync", state="completed")
        self.assertEqual(ctx_unv.exception.reason, "task_has_unverified_steps")
        # Owner verifies step 2 -> completion succeeds cleanly
        life.task_board_action(
            MAIN,
            {"op": "resolve_unverified", "task_id": "tsk-e2e-sync", "step_seq": 2, "outcome": "committed"},
        )
        done_t1 = life.task_board_action(MAIN, {"op": "update", "task_id": "tsk-e2e-sync", "state": "completed"})
        self.assertTrue(done_t1.get("ok"), done_t1)

        # --- PR 3: Tainted WorkerRun + Evidence-Not-Memory + auth_rev Revocation ---
        life.task_board.upsert(
            task_id="tsk-e2e-worker",
            task_name="Run isolated log parser",
            audience="room:lounge",
            state="running",
            outline="Parsing logs in isolated worker.",
        )
        # Mark current MAIN turn as tainted (e.g. processing a room handoff), then attenuate full -> plan
        life.current[MAIN] = Job(
            "wake",
            MAIN,
            whose="own",
            untrusted_source=True,
            trigger_events=[{"kind": "intention.due", "others": True, "data": {"provenance": "shared_room"}}],
        )
        w1 = life.spawn_worker(MAIN, title="E2E Tainted Worker 1", mode="plan", task_id="tsk-e2e-worker")
        self.assertTrue(w1.get("ok"), w1)
        self.assertTrue(w1["tainted"])
        w1_chat = w1["chat"]
        w1_id = w1["worker_id"]

        # Worker cannot write identity or spawn nested worker
        snap_before_w1 = _snapshot_identity_bytes(ident.directory)
        with self.assertRaises(WorkerPolicyError):
            life._session(w1_chat).remember("leak", "bad")
        self.assertEqual(life.chat_action(w1_chat, {"op": "open", "relation": "worker", "title": "x"}).get("reason"), "worker_cannot_spawn")
        self.assertEqual(snap_before_w1, _snapshot_identity_bytes(ident.directory))

        # Submit unverified receipt with raw canary secret
        rc1 = life.submit_worker_receipt(
            w1_id,
            exit_status="completed",
            raw_output=f"parsed_secret={canary_pr3}",
            summary="Log parser finished; details sealed in evidence.",
        )
        self.assertTrue(rc1.get("ok"), rc1)
        receipt1 = rc1["receipt"]
        self.assertFalse(receipt1["verified"])
        self.assertTrue(receipt1["tainted"])
        self.assertEqual(snap_before_w1, _snapshot_identity_bytes(ident.directory))

        # Private main inspects raw worker evidence; #lounge denied & zero canary/sealed reads
        ev_main = life.inspect_evidence(MAIN, {"ref_id": receipt1["raw_evidence_ref"]})
        self.assertTrue(ev_main.get("ok"), ev_main)
        self.assertIn(canary_pr3, ev_main["content"])

        with sealed_payload_read_probe() as probe2:
            self.assertIn("error", life.inspect_evidence(room_lounge, {"ref_id": receipt1["raw_evidence_ref"]}))
            lounge_ctx2 = life._session(room_lounge)._turn_context()
        self.assertEqual(probe2.count, 0)
        self.assertNotIn(canary_pr1, lounge_ctx2)
        self.assertNotIn(canary_pr3, lounge_ctx2)
        self.assertNotIn(receipt1["raw_evidence_ref"], lounge_ctx2)

        # Spawn second worker at auth_rev=1, then revoke task in main -> worker 2 rejected fail-closed
        w2 = life.spawn_worker(MAIN, title="E2E Worker 2", mode="plan", task_id="tsk-e2e-worker")
        self.assertTrue(w2.get("ok"), w2)
        w2_id = w2["worker_id"]
        life.current.pop(MAIN, None)
        life.task_board_action(MAIN, {"op": "revoke", "task_id": "tsk-e2e-worker", "reason": "abort worker 2"})
        rc2 = life.submit_worker_receipt(w2_id, exit_status="completed", raw_output="should never attach")
        self.assertFalse(rc2.get("ok", True))
        self.assertEqual(rc2.get("error"), "task_revoked")
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)

        # --- MCP Schema Budget Gate (<= 1450 B & additionalProperties=False) for MAIN + Worker ---
        for label, sess in (("main", life._session(MAIN)), ("worker", life._session(w1_chat))):
            srv = HostToolServer(sess._host_tools(), max_tool_schema_bytes=None)
            try:
                descriptors = srv.list_descriptors()
                self.assertGreater(len(descriptors), 0)
                for desc in descriptors:
                    schema = desc.get("inputSchema") or {}
                    size = len(json.dumps(desc, ensure_ascii=False).encode("utf-8"))
                    self.assertLessEqual(size, 1450, f"{label}:{desc['name']} descriptor too large: {size} B")
                    self.assertIs(
                        schema.get("additionalProperties"),
                        False,
                        f"{label}:{desc['name']} missing additionalProperties=False",
                    )
                if label == "worker":
                    names = {d["name"] for d in descriptors}
                    for forbidden in WORKER_IDENTITY_WRITE_TOOLS:
                        self.assertNotIn(f"life__{forbidden}", names)
            finally:
                srv.close()


if __name__ == "__main__":
    unittest.main()
