"""Unified Self & State Consistency v4 — PR 2 acceptance & adversarial test suite.

Covers all 4 write-level correctness and L4 authorization gates:
1. Commons Server-Side `idempotency_key` Deduplication + Optimistic `expected_seq` (`stale`):
   - Duplicate submissions with the same `idempotency_key` (including after `CommonsSpace`
     restart/re-instantiation from disk) strictly produce 1 room message and return the
     original `id`/`seq` with `deduplicated=True`; different keys append normally.
   - Optimistic `expected_seq` detects room head drift and returns structured `stale=True`.
2. Outbox Atomic `Claim(task_id:step_seq)` & Crash/Restart Recovery:
   - Idempotent room send (`idempotent=True`) left `claimed` across simulated crash/restart
     replays with the exact same `idempotency_key`, yielding zero double-send and cleanly
     transitioning to `committed`.
   - Non-idempotent external action (`idempotent=False`) left `claimed` across crash/restart
     automatically transitions to `outcome_unverified`; silent retry, direct `commit`, and
     marking parent task `completed` are all fail-closed rejected until explicit owner
     verification (`resolve_unverified`).
3. `TaskAuth.auth_rev` CAS Revocation Adversarial Suite (Astra Scenario 2):
   - Revoking a task in private `main` (`op="revoke"`) bumps `auth_rev` and cancels it;
     stale background updates, outbox claims, direct room sends, and handoffs carrying
     `expected_auth_rev=1` are all L4 fail-closed rejected with zero messages in `#lounge`.
   - Tightening a scoped place norm (`life__norm(op="set", ...)`) automatically bumps
     `auth_rev` on active tasks for that place (without spilling to unrelated places),
     blocking stale progress updates, direct room receipts, and already-queued handoffs.
4. TaskBoard Optimistic Version (`stale`), L4 Shared-Room Boundaries & MCP Schema Cap:
   - Concurrent `expected_version` drift returns structured `stale=True` without clobbering.
   - Shared rooms cannot call `revoke`, `bump_auth`, `resolve_unverified`, `outbox`, or tamper
     with `auth_rev`; direct `auth_rev` writes via `upsert`/`update` are rejected.
   - Every exposed MCP tool schema stays `<= 1450 B` with `additionalProperties=False`.
"""
from __future__ import annotations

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

from harness_agent.places.commons import CommonsSpace, CommonsStaleConflict
from harness_agent.runtime.life import MAIN, Life
from harness_agent.memory.state import Identity
from harness_agent.memory.task_board import (
    OutboxTransitionError,
    TaskAuthError,
    TaskBoard,
    TaskStaleError,
)
from harness_external_agents.tool_bridge import HostToolServer


class _StubChat:
    model = "fake-model"

    def __init__(self, replies=None):
        self._replies = list(replies or ["ok"])

    def complete(self, messages, **kwargs):
        text = self._replies.pop(0) if self._replies else "ok"
        return {"text": text}


class TestUnifiedSelfPR2WriteCorrectness(unittest.TestCase):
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

    def _make_world(self, name: str, *, fixed_now: float = 1796510000.0):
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

    def test_01_commons_server_side_idempotency_key_and_expected_seq_stale(self):
        """Gate 1: Same idempotency_key sent twice + after CommonsSpace restart produces strictly
        1 message returning original id/seq with deduplicated=True; expected_seq detects stale."""
        commons_dir = self.root / "commons-idem"
        cs1 = self._track(CommonsSpace(commons_dir))
        cs1.ensure_room("lounge", "Lounge")

        # 1. First post with idempotency_key="tsk-abc:1"
        m1 = cs1.post_message(
            "lounge",
            "Build finished cleanly (exit 0).",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="tsk-abc:1",
        )
        self.assertFalse(m1.get("deduplicated", False))
        self.assertEqual(m1["seq"], 1)

        # 2. Immediate retry with identical idempotency_key -> server-side dedup, zero extra rows
        m1_dup = cs1.post_message(
            "lounge",
            "Build finished cleanly (exit 0).",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="tsk-abc:1",
        )
        self.assertTrue(m1_dup.get("deduplicated"))
        self.assertEqual(m1_dup["id"], m1["id"])
        self.assertEqual(m1_dup["seq"], m1["seq"])
        self.assertEqual(len(cs1.read_room("lounge")["messages"]), 1)

        # 3. Simulate full server restart (re-instantiate CommonsSpace from same disk dir)
        cs1.close()
        cs2 = self._track(CommonsSpace(commons_dir))
        m1_after_restart = cs2.post_message(
            "lounge",
            "Build finished cleanly (exit 0).",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="tsk-abc:1",
        )
        self.assertTrue(m1_after_restart.get("deduplicated"))
        self.assertEqual(m1_after_restart["id"], m1["id"])
        self.assertEqual(m1_after_restart["seq"], m1["seq"])
        self.assertEqual(len(cs2.read_room("lounge")["messages"]), 1)

        # 4. Different idempotency_key appends a normal second message
        m2 = cs2.post_message(
            "lounge",
            "Second distinct update.",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="tsk-abc:2",
        )
        self.assertFalse(m2.get("deduplicated", False))
        self.assertEqual(m2["seq"], 2)
        self.assertNotEqual(m2["id"], m1["id"])
        self.assertEqual(len(cs2.read_room("lounge")["messages"]), 2)

        # 5. Optimistic expected_seq detects stale head (current_seq == 2, caller expects 1)
        with self.assertRaises(CommonsStaleConflict) as ctx:
            cs2.post_message(
                "lounge",
                "Stale reply",
                sender_id="opus",
                sender_name="Opus",
                expected_seq=1,
            )
        conflict = ctx.exception.to_dict()
        self.assertFalse(conflict["ok"])
        self.assertTrue(conflict["stale"])
        self.assertEqual(conflict["error"], "stale")
        self.assertEqual(conflict["expected_seq"], 1)
        self.assertEqual(conflict["current_seq"], 2)
        self.assertEqual(len(cs2.read_room("lounge")["messages"]), 2)

        # 6. Retry of already-committed idempotency_key STILL returns original message even if
        #    room seq moved ahead (never fails with stale on an already-delivered step!)
        m1_late_retry = cs2.post_message(
            "lounge",
            "Build finished cleanly (exit 0).",
            sender_id="neon",
            sender_name="Neon",
            idempotency_key="tsk-abc:1",
            expected_seq=0,
        )
        self.assertTrue(m1_late_retry.get("deduplicated"))
        self.assertEqual(m1_late_retry["id"], m1["id"])
        self.assertEqual(len(cs2.read_room("lounge")["messages"]), 2)

        # 7. Exact expected_seq=2 succeeds
        m3 = cs2.post_message(
            "lounge",
            "Fresh reply after reading seq 2.",
            sender_id="opus",
            sender_name="Opus",
            expected_seq=2,
        )
        self.assertEqual(m3["seq"], 3)
        self.assertEqual(len(cs2.read_room("lounge")["messages"]), 3)

    def test_02_outbox_atomic_claim_and_crash_recovery_idempotent_vs_non_idempotent(self):
        """Gate 2: Idempotent room send replays with identical idempotency_key -> zero double-send
        and commits cleanly; non-idempotent external step transitions to outcome_unverified on
        crash/restart and refuses silent retries or direct completion."""
        life, ident, commons, commons_dir, _lounge, _ = self._make_world("outbox-recovery")
        board1 = life.task_board

        # --- Part A: Idempotent local Commons send crash recovery ---
        board1.upsert(
            task_id="tsk-room-sync",
            task_name="Post benchmark summary to lounge",
            audience="room:lounge",
            state="running",
            outline="Benchmarking write correctness",
        )
        # 1. Atomically claim (tsk-room-sync, 1) before side effect
        c1 = board1.outbox.claim(
            "tsk-room-sync",
            1,
            kind="commons.send",
            idempotent=True,
            expected_auth_rev=1,
            target="room:lounge",
            payload_summary="Benchmark summary ready",
        )
        self.assertEqual(c1["state"], "claimed")
        self.assertEqual(c1["idempotency_key"], "tsk-room-sync:1")

        # 2. Side effect lands in Commons BEFORE process crashes (before outbox.commit runs!)
        sent_before_crash = commons.post_message(
            "lounge",
            "Benchmark summary ready.",
            sender_id=ident.id,
            sender_name=ident.name,
            idempotency_key=c1["idempotency_key"],
        )
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)

        # 3. Simulate crash & process restart: fresh TaskBoard + fresh CommonsSpace on same dirs
        commons.close()
        commons_restarted = self._track(CommonsSpace(commons_dir))
        board2 = TaskBoard(ident.directory)

        # Idempotent claimed step remains claimed & replayable with exact same idempotency_key
        step_after_crash = board2.outbox.get("tsk-room-sync", 1)
        self.assertIsNotNone(step_after_crash)
        self.assertEqual(step_after_crash["state"], "claimed")
        self.assertEqual(step_after_crash["idempotency_key"], "tsk-room-sync:1")

        # Re-claim & replay against restarted Commons -> server dedup guarantees ZERO double-send!
        c1_replay = board2.outbox.claim(
            "tsk-room-sync",
            1,
            kind="commons.send",
            idempotent=True,
            expected_auth_rev=1,
            target="room:lounge",
        )
        self.assertTrue(c1_replay.get("reclaimed"))
        self.assertEqual(c1_replay["idempotency_key"], "tsk-room-sync:1")
        replayed_msg = commons_restarted.post_message(
            "lounge",
            "Benchmark summary ready.",
            sender_id=ident.id,
            sender_name=ident.name,
            idempotency_key=c1_replay["idempotency_key"],
        )
        self.assertTrue(replayed_msg.get("deduplicated"))
        self.assertEqual(replayed_msg["id"], sent_before_crash["id"])
        self.assertEqual(len(commons_restarted.read_room("lounge")["messages"]), 1)

        committed = board2.outbox.commit(
            "tsk-room-sync",
            1,
            expected_auth_rev=1,
            receipt={"message_id": replayed_msg["id"], "seq": replayed_msg["seq"]},
        )
        self.assertEqual(committed["state"], "committed")

        # --- Part B: Non-idempotent external irreversible step crash recovery ---
        board2.upsert(
            task_id="tsk-ext-deploy",
            task_name="Trigger external non-idempotent webhook",
            audience="private",
            state="running",
            outline="External release webhook",
        )
        ext_claim = board2.outbox.claim(
            "tsk-ext-deploy",
            1,
            kind="external.webhook",
            idempotent=False,
            expected_auth_rev=1,
            target="https://hooks.example.test/release",
            payload_summary="POST release trigger",
        )
        self.assertEqual(ext_claim["state"], "claimed")
        self.assertFalse(ext_claim["idempotent"])

        # Simulate crash & restart before commit -> new TaskBoard auto-recovers inflight steps!
        board3 = TaskBoard(ident.directory)
        ext_after_crash = board3.outbox.get("tsk-ext-deploy", 1)
        self.assertIsNotNone(ext_after_crash)
        self.assertEqual(ext_after_crash["state"], "outcome_unverified")

        # Silent retry (re-claim) MUST be rejected!
        with self.assertRaises(OutboxTransitionError) as retry_ctx:
            board3.outbox.claim(
                "tsk-ext-deploy",
                1,
                kind="external.webhook",
                idempotent=False,
                expected_auth_rev=1,
            )
        self.assertEqual(retry_ctx.exception.reason, "outcome_unverified_requires_verification")

        # Directly committing an unverified step MUST be rejected!
        with self.assertRaises(OutboxTransitionError) as commit_ctx:
            board3.outbox.commit("tsk-ext-deploy", 1, expected_auth_rev=1)
        self.assertEqual(commit_ctx.exception.reason, "cannot_commit_unverified_step")

        # Directly marking parent task `completed` while step is `outcome_unverified` MUST be rejected!
        with self.assertRaises(OutboxTransitionError) as complete_ctx:
            board3.upsert(task_id="tsk-ext-deploy", state="completed", expected_auth_rev=1)
        self.assertEqual(complete_ctx.exception.reason, "task_has_unverified_steps")

        # Wire board3's state through Life: autonomous `own` turn cannot self-certify `resolve_unverified`
        life.levels[MAIN] = "own"
        own_resolve = life.task_board_action(
            MAIN,
            {"op": "resolve_unverified", "task_id": "tsk-ext-deploy", "step_seq": 1, "outcome": "committed"},
        )
        self.assertIn("error", own_resolve)
        self.assertEqual(board3.outbox.get("tsk-ext-deploy", 1)["state"], "outcome_unverified")

        # Owner in private `main` explicitly verifies & resolves -> parent task can now complete cleanly
        life.levels[MAIN] = "owner"
        owner_resolve = life.task_board_action(
            MAIN,
            {
                "op": "resolve_unverified",
                "task_id": "tsk-ext-deploy",
                "step_seq": 1,
                "outcome": "committed",
                "reason": "Checked external dashboard: webhook succeeded once.",
            },
        )
        self.assertTrue(owner_resolve.get("ok"))
        self.assertEqual(owner_resolve["step"]["state"], "committed")
        self.assertEqual(owner_resolve["step"]["verified_by"], "owner")

        done_task = life.task_board_action(
            MAIN,
            {"op": "update", "task_id": "tsk-ext-deploy", "state": "completed", "expected_auth_rev": 1},
        )
        self.assertTrue(done_task.get("ok"))
        self.assertEqual(done_task["task"]["state"], "completed")

    def test_03_task_auth_rev_cas_revocation_and_norm_tightening_astra_scenario_2(self):
        """Gate 3 (Astra Scenario 2): Revoking a task OR tightening a scoped place norm in
        private `main` bumps `auth_rev` to 2; background workers still holding `expected_auth_rev=1`
        are L4 fail-closed blocked from progress writes, outbox claims, direct room posts, and
        already-queued handoffs, leaving `#lounge` with ZERO unauthorized messages."""
        life, _ident, commons, _, lounge, _ = self._make_world("astra-scenario-2")
        life.levels[MAIN] = "owner"
        main_tools = life._session(MAIN)._life_tools()

        # --- Sub-scenario 3A: Direct task revocation in private main ---
        created = main_tools["task"](
            op="upsert",
            task_id="tsk-bg-lounge",
            task_name="Prepare PR summary for lounge",
            audience="room:lounge",
            place="harness-policy",
            state="running",
            outline="Drafting PR summary",
            last_progress="Collecting commits",
        )
        self.assertTrue(created["ok"])
        self.assertEqual(created["task"]["auth_rev"], 1)
        self.assertEqual(created["task"]["version"], 1)

        # Owner revokes task in private main -> auth_rev becomes 2, revoked=True, state=cancelled
        revoked = main_tools["task"](
            op="revoke",
            task_id="tsk-bg-lounge",
            reason="Owner stopped background job",
        )
        self.assertTrue(revoked["ok"])
        self.assertEqual(revoked["task"]["auth_rev"], 2)
        self.assertTrue(revoked["task"]["revoked"])
        self.assertEqual(revoked["task"]["state"], "cancelled")

        # Stale worker holding expected_auth_rev=1 tries progress update -> fail-closed
        stale_upd = main_tools["task"](
            op="update",
            task_id="tsk-bg-lounge",
            expected_auth_rev=1,
            state="running",
            last_progress="Still pushing ahead",
        )
        self.assertIs(stale_upd["ok"], False)
        self.assertEqual(stale_upd["error"], "task_revoked")
        self.assertEqual(stale_upd["current_auth_rev"], 2)
        self.assertEqual(life.task_board.get("tsk-bg-lounge")["last_progress"], "Collecting commits")

        # Stale worker tries Outbox claim -> fail-closed
        with self.assertRaises(TaskAuthError) as claim_err:
            life.task_board.outbox.claim(
                "tsk-bg-lounge",
                1,
                kind="commons.send",
                idempotent=True,
                expected_auth_rev=1,
            )
        self.assertEqual(claim_err.exception.reason, "task_revoked")

        # Stale worker tries direct room receipt via commons_action & send_message -> fail-closed!
        blocked_commons = life.commons_action(
            lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Unauthorized completion receipt from revoked task!",
                "task_id": "tsk-bg-lounge",
                "expected_auth_rev": 1,
                "step_seq": 1,
            },
        )
        self.assertIs(blocked_commons["ok"], False)
        self.assertEqual(blocked_commons["error"], "task_revoked")

        blocked_send = life.send_message(
            lounge,
            {
                "text": "Unauthorized send_message from revoked task!",
                "task_id": "tsk-bg-lounge",
                "expected_auth_rev": 1,
                "step_seq": 1,
            },
        )
        self.assertIs(blocked_send["ok"], False)
        self.assertEqual(blocked_send["error"], "task_revoked")

        blocked_handoff = life.commons_action(
            MAIN,
            {
                "op": "send",
                "room": "lounge",
                "text": "Unauthorized private->room handoff from revoked task!",
                "task_id": "tsk-bg-lounge",
                "expected_auth_rev": 1,
            },
        )
        self.assertIs(blocked_handoff["ok"], False)
        self.assertEqual(blocked_handoff["error"], "task_revoked")
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Sub-scenario 3B: Owner tightens scoped norm on `harness-policy` ---
        t_place = main_tools["task"](
            op="upsert",
            task_id="tsk-hp-worker",
            task_name="Run harness-policy check",
            audience="room:lounge",
            place="harness-policy",
            state="running",
            outline="Running repo checks",
            last_progress="Step 1",
        )["task"]
        t_other = main_tools["task"](
            op="upsert",
            task_id="tsk-other-repo",
            task_name="Unrelated repo task",
            audience="private",
            place="other-repo",
            state="running",
            outline="Other repo work",
        )["task"]
        self.assertEqual(t_place["auth_rev"], 1)
        self.assertEqual(t_other["auth_rev"], 1)

        # Queue a private->room handoff while auth_rev is still 1 (before norm tightening!)
        queued = life.commons_action(
            MAIN,
            {
                "op": "send",
                "room": "lounge",
                "text": "Pre-tightening queued receipt for harness-policy task",
                "task_id": "tsk-hp-worker",
                "expected_auth_rev": 1,
                "step_seq": 1,
            },
        )
        self.assertTrue(queued["ok"])
        self.assertTrue(queued["routed_to_room_seat"])
        queued_hid = queued["action_id"]

        # Owner tightens norm on `harness-policy` via `life__norm`
        norm_res = main_tools["norm"](
            op="set",
            place="harness-policy",
            mode="no_autonomous_write",
            rule="Pause all autonomous harness-policy writes",
        )
        self.assertTrue(norm_res["ok"])
        self.assertEqual(norm_res.get("auth_bumped_tasks"), ["tsk-hp-worker"])
        self.assertEqual(life.task_board.get("tsk-hp-worker")["auth_rev"], 2)
        # Local norm isolation: unrelated place `other-repo` stays at auth_rev=1!
        self.assertEqual(life.task_board.get("tsk-other-repo")["auth_rev"], 1)

        # Old worker holding expected_auth_rev=1 tries progress update -> fail-closed
        mismatch_upd = main_tools["task"](
            op="update",
            task_id="tsk-hp-worker",
            expected_auth_rev=1,
            last_progress="Stale progress after norm tighten",
        )
        self.assertIs(mismatch_upd["ok"], False)
        self.assertEqual(mismatch_upd["error"], "auth_rev_mismatch")
        self.assertEqual(mismatch_upd["expected_auth_rev"], 1)
        self.assertEqual(mismatch_upd["current_auth_rev"], 2)
        self.assertEqual(life.task_board.get("tsk-hp-worker")["last_progress"], "Step 1")

        # Room seat attempting to deliver the ALREADY-QUEUED handoff -> fail-closed (TOCTOU closed!)
        blocked_queued_delivery = life.send_message(
            lounge,
            {
                "text": "Pre-tightening queued receipt for harness-policy task",
                "handoff_id": queued_hid,
            },
        )
        self.assertIs(blocked_queued_delivery["ok"], False)
        self.assertEqual(blocked_queued_delivery["error"], "auth_rev_mismatch")
        self.assertEqual(blocked_queued_delivery["current_auth_rev"], 2)

        # Direct room post with stale expected_auth_rev=1 -> fail-closed
        blocked_direct = life.commons_action(
            lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Direct stale post after norm tighten",
                "task_id": "tsk-hp-worker",
                "expected_auth_rev": 1,
            },
        )
        self.assertIs(blocked_direct["ok"], False)
        self.assertEqual(blocked_direct["error"], "auth_rev_mismatch")

        # `#lounge` has ZERO unauthorized messages throughout!
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # Unrelated task on `other-repo` still succeeds with expected_auth_rev=1
        other_ok = main_tools["task"](
            op="update",
            task_id="tsk-other-repo",
            expected_auth_rev=1,
            last_progress="Unrelated task unaffected",
        )
        self.assertTrue(other_ok["ok"])
        self.assertEqual(other_ok["task"]["last_progress"], "Unrelated task unaffected")

    def test_04_optimistic_version_stale_l4_boundaries_and_mcp_schema_cap(self):
        """Gate 4: TaskBoard optimistic `expected_version` returns `stale`; shared rooms cannot
        revoke/bump_auth/tamper `auth_rev`; direct `auth_rev` writes denied; all MCP schemas <= 1450B."""
        life, _ident, _commons, _, lounge, _ = self._make_world("version-and-l4")
        life.levels[MAIN] = "owner"
        main_tools = life._session(MAIN)._life_tools()

        # 1. Monotonic version & optimistic stale conflict
        t0 = main_tools["task"](
            op="upsert",
            task_id="tsk-cas",
            task_name="Concurrent CAS task",
            audience="shared",
            state="running",
            last_progress="v1 progress",
        )["task"]
        self.assertEqual(t0["version"], 1)

        t1 = main_tools["task"](
            op="update",
            task_id="tsk-cas",
            expected_version=1,
            last_progress="v2 progress",
        )["task"]
        self.assertEqual(t1["version"], 2)

        # Concurrent stale writer still using expected_version=1 -> returns stale without overwriting
        stale_res = main_tools["task"](
            op="update",
            task_id="tsk-cas",
            expected_version=1,
            last_progress="STALE OVERWRITE",
        )
        self.assertIs(stale_res["ok"], False)
        self.assertTrue(stale_res["stale"])
        self.assertEqual(stale_res["error"], "stale")
        self.assertEqual(stale_res["expected_version"], 1)
        self.assertEqual(stale_res["current_version"], 2)
        self.assertEqual(stale_res["current_state"], "running")
        self.assertEqual(life.task_board.get("tsk-cas")["last_progress"], "v2 progress")

        # Direct TaskBoard.upsert raises TaskStaleError on version mismatch
        with self.assertRaises(TaskStaleError) as err:
            life.task_board.upsert(task_id="tsk-cas", expected_version=1, last_progress="bad")
        self.assertEqual(err.exception.current_version, 2)

        # Remove with stale expected_version also fails with stale
        stale_rm = main_tools["task"](op="remove", task_id="tsk-cas", expected_version=1)
        self.assertIs(stale_rm["ok"], False)
        self.assertTrue(stale_rm["stale"])
        self.assertIsNotNone(life.task_board.get("tsk-cas"))

        # 2. L4 boundaries: shared room CANNOT revoke, bump_auth, resolve_unverified, inspect outbox,
        #    or tamper with auth_rev!
        for bad_req in (
            {"op": "revoke", "task_id": "tsk-cas", "reason": "spoof"},
            {"op": "bump_auth", "task_id": "tsk-cas", "reason": "spoof"},
            {"op": "resolve_unverified", "task_id": "tsk-cas", "step_seq": 1, "outcome": "committed"},
            {"op": "outbox", "task_id": "tsk-cas"},
            {"op": "update", "task_id": "tsk-cas", "last_progress": "hijack"},
        ):
            denied = life.task_board_action(lounge, bad_req)
            self.assertIn("error", denied, f"Shared room call should be denied: {bad_req}")
            self.assertNotIn("ok", denied)
        self.assertFalse(life.task_board.get("tsk-cas")["revoked"])
        self.assertEqual(life.task_board.get("tsk-cas")["auth_rev"], 1)

        # Private chat cannot forge/downgrade auth_rev directly via upsert/update
        forged = life.task_board_action(
            MAIN,
            {"op": "update", "task_id": "tsk-cas", "auth_rev": 99, "last_progress": "forged"},
        )
        self.assertIn("error", forged)
        self.assertEqual(life.task_board.get("tsk-cas")["auth_rev"], 1)

        # 3. Verify every exposed MCP tool schema <= 1450 bytes with additionalProperties=False
        for chat_id in (MAIN, lounge):
            sess = life._session(chat_id)
            fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
            srv = HostToolServer(sess._host_tools(fake_run), max_tool_schema_bytes=None)
            try:
                for d in srv.list_descriptors():
                    raw_bytes = len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                    self.assertLessEqual(
                        raw_bytes,
                        1450,
                        f"Tool {d['name']} in {chat_id} is {raw_bytes}B (>1450B)",
                    )
                    self.assertIs(d["inputSchema"].get("additionalProperties"), False, d["name"])
            finally:
                srv.close()

    def test_05_end_to_end_life_and_host_idempotency_and_outbox_commit(self):
        """End-to-end verification across Life.commons_action, Life.send_message, and host.commons:
        task_id + step_seq auto-claims & commits outbox with stable idempotency_key, zero double-send,
        and zero duplicate experience rows on retry."""
        from types import SimpleNamespace
        from harness_agent import host

        life, _ident, commons, _, lounge, _ = self._make_world("e2e-idem-outbox")
        life.levels[MAIN] = "owner"
        main_tools = life._session(MAIN)._life_tools()
        main_tools["task"](
            op="upsert",
            task_id="tsk-e2e",
            task_name="End-to-end idempotent receipt",
            audience="room:lounge",
            state="running",
            outline="Posting receipt once",
        )

        # 1. First room send with task_id + step_seq claims outbox & posts with key "tsk-e2e:1"
        r1 = life.commons_action(
            lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "PR 2 checks passed.",
                "task_id": "tsk-e2e",
                "expected_auth_rev": 1,
                "step_seq": 1,
            },
        )
        self.assertTrue(r1["ok"])
        self.assertFalse(r1.get("deduplicated", False))
        msg1 = r1["message"]
        self.assertEqual(msg1["idempotency_key"], "tsk-e2e:1")
        self.assertEqual(life.task_board.outbox.get("tsk-e2e", 1)["state"], "committed")

        # 2. Retry via send_message with the same task_id + step_seq (even after another participant speaks!)
        commons.post_message("lounge", "Nice!", sender_id="opus", sender_name="Opus")
        r2 = life.send_message(
            lounge,
            {
                "text": "PR 2 checks passed.",
                "task_id": "tsk-e2e",
                "expected_auth_rev": 1,
                "step_seq": 1,
            },
        )
        self.assertTrue(r2["ok"])
        self.assertTrue(r2.get("deduplicated"))
        self.assertEqual(r2["id"], msg1["id"])
        self.assertEqual(r2["seq"], msg1["seq"])
        # Strictly 2 messages in room: Neon's original + Opus's reply (zero duplicate from retry)
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 2)
        # Experience stream also recorded Neon's message only once
        self_rows = [
            e for e in life.experience.entries()
            if e.get("speaker") == "self" and e.get("text") == "PR 2 checks passed."
        ]
        self.assertEqual(len(self_rows), 1)

        # 3. Host HTTP surface also honors idempotency_key + expected_seq stale
        class _FakeService:
            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})
        h1 = host.commons(srv, {"action": "send", "room": "lounge", "text": "Owner ack", "idempotency_key": "owner-ack-1"})
        self.assertTrue(h1["ok"])
        self.assertFalse(h1.get("deduplicated", False))
        h2 = host.commons(srv, {"action": "send", "room": "lounge", "text": "Owner ack", "idempotency_key": "owner-ack-1"})
        self.assertTrue(h2["ok"])
        self.assertTrue(h2.get("deduplicated"))
        self.assertEqual(h2["message"]["id"], h1["message"]["id"])
        h_stale = host.commons(srv, {"action": "send", "room": "lounge", "text": "Stale owner", "expected_seq": 1})
        self.assertIs(h_stale["ok"], False)
        self.assertTrue(h_stale["stale"])
        self.assertEqual(h_stale["error"], "stale")

    def test_06_auth_rev_gt1_fail_closed_when_omitted_and_handoff_baseline_pinning(self):
        """Regression suite for Opus's adversarial finding:
        - Scenario A: After `bump_auth` / `norm(op='set')` raises `auth_rev > 1` (without revoking),
          omitting `expected_auth_rev` fails closed with `auth_rev_required` across TaskBoard,
          Outbox claim/commit, Commons send/handoff, send_message, and WorkerRegistry.register.
        - Scenario B: Private `commons(op='send')` handoff at `auth_rev=1` omitting `expected_auth_rev`
          automatically pins `expected_auth_rev=1` into `handoff_data` and `_pending_handoff_meta`;
          subsequent `bump_auth` / `norm` tightening to `auth_rev=2` blocks delivery with
          `auth_rev_mismatch` and leaves `#lounge` empty.
        - Scenario C: Re-reading latest `auth_rev=2` and passing `expected_auth_rev=2` succeeds."""
        life, _ident, commons, _, lounge, _ = self._make_world("auth-rev-fail-closed")
        life.levels[MAIN] = "owner"
        main_tools = life._session(MAIN)._life_tools()

        # --- Scenario A: auth_rev=2 (not revoked) + omitted expected_auth_rev -> auth_rev_required ---
        created = main_tools["task"](
            op="upsert",
            task_id="tsk-tight",
            task_name="Tightened task",
            audience="room:lounge",
            place="harness-policy",
            state="running",
            outline="Public outline",
            last_progress="Initial step",
        )
        self.assertTrue(created["ok"])
        self.assertEqual(created["task"]["auth_rev"], 1)

        # Claim step 1 while auth_rev is still 1 so we can also verify outbox.commit fail-closed later.
        claimed = life.task_board.outbox.claim(
            "tsk-tight",
            1,
            kind="commons.send",
            idempotent=True,
            target="room:lounge",
            payload_summary="Step 1 claim",
        )
        self.assertEqual(claimed["state"], "claimed")

        # Bump auth_rev to 2 without revoking.
        bumped = main_tools["task"](op="bump_auth", task_id="tsk-tight", reason="Tighten policy")
        self.assertTrue(bumped["ok"])
        self.assertEqual(bumped["task"]["auth_rev"], 2)
        self.assertFalse(bumped["task"]["revoked"])

        # 1. task(op="update") omitting expected_auth_rev -> auth_rev_required
        upd_res = main_tools["task"](
            op="update",
            task_id="tsk-tight",
            last_progress="Should not land without expected_auth_rev",
        )
        self.assertIs(upd_res["ok"], False)
        self.assertEqual(upd_res["error"], "auth_rev_required")
        self.assertIsNone(upd_res["expected_auth_rev"])
        self.assertEqual(upd_res["current_auth_rev"], 2)
        self.assertFalse(upd_res["revoked"])
        self.assertEqual(life.task_board.get("tsk-tight")["last_progress"], "Initial step")

        # 2. TaskBoard.upsert omitting expected_auth_rev -> TaskAuthError(auth_rev_required)
        with self.assertRaises(TaskAuthError) as upsert_err:
            life.task_board.upsert(task_id="tsk-tight", last_progress="Direct upsert bypass")
        self.assertEqual(upsert_err.exception.reason, "auth_rev_required")
        self.assertEqual(upsert_err.exception.current_auth_rev, 2)

        # 3. TaskBoard.attach_worker_receipt omitting expected_auth_rev -> TaskAuthError(auth_rev_required)
        with self.assertRaises(TaskAuthError) as receipt_err:
            life.task_board.attach_worker_receipt(
                "tsk-tight",
                {
                    "receipt_id": "rcpt-omit",
                    "worker_id": "wrk-omit",
                    "exit_status": "completed",
                    "raw_evidence_ref": "worker_evidence:rcpt-omit",
                },
            )
        self.assertEqual(receipt_err.exception.reason, "auth_rev_required")
        self.assertIsNone(life.task_board.get("tsk-tight").get("raw_evidence_ref"))

        # 4. outbox.claim omitting expected_auth_rev -> TaskAuthError(auth_rev_required)
        with self.assertRaises(TaskAuthError) as claim_err:
            life.task_board.outbox.claim(
                "tsk-tight",
                2,
                kind="commons.send",
                idempotent=True,
                target="room:lounge",
            )
        self.assertEqual(claim_err.exception.reason, "auth_rev_required")

        # 5. outbox.commit omitting expected_auth_rev -> TaskAuthError(auth_rev_required)
        with self.assertRaises(TaskAuthError) as commit_err:
            life.task_board.outbox.commit("tsk-tight", 1, receipt={"seq": 99})
        self.assertEqual(commit_err.exception.reason, "auth_rev_required")
        self.assertEqual(life.task_board.outbox.get("tsk-tight", 1)["state"], "claimed")

        # 6. commons_action(op="send") from room seat & private handoff omitting expected_auth_rev -> auth_rev_required
        room_commons_res = life.commons_action(
            lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Should fail closed without expected_auth_rev",
                "task_id": "tsk-tight",
            },
        )
        self.assertIs(room_commons_res["ok"], False)
        self.assertEqual(room_commons_res["error"], "auth_rev_required")
        self.assertEqual(room_commons_res["current_auth_rev"], 2)

        priv_commons_res = main_tools["commons"](
            op="send",
            room="lounge",
            text="Private handoff should fail closed without expected_auth_rev",
            task_id="tsk-tight",
        )
        self.assertIs(priv_commons_res["ok"], False)
        self.assertEqual(priv_commons_res["error"], "auth_rev_required")
        self.assertEqual(priv_commons_res["current_auth_rev"], 2)

        # 7. send_message from room seat omitting expected_auth_rev -> auth_rev_required
        send_res = life.send_message(
            lounge,
            {
                "text": "send_message should fail closed without expected_auth_rev",
                "task_id": "tsk-tight",
            },
        )
        self.assertIs(send_res["ok"], False)
        self.assertEqual(send_res["error"], "auth_rev_required")
        self.assertEqual(send_res["current_auth_rev"], 2)

        # 8. worker_registry.register & life.spawn_worker omitting expected_auth_rev -> auth_rev_required
        from harness_agent.runtime.worker import CapabilityCeiling

        with self.assertRaises(TaskAuthError) as wrk_err:
            life.worker_registry.register(
                parent_chat=MAIN,
                parent_ceiling=CapabilityCeiling(mode="full", authority="owner", trust="private_owner"),
                title="Omitted auth rev worker",
                chat_id="worker-omit-test",
                mode="plan",
                isolation="read_only",
                task_id="tsk-tight",
            )
        self.assertEqual(wrk_err.exception.reason, "auth_rev_required")
        spawn_res = life.spawn_worker(
            MAIN,
            title="Omitted auth rev spawn",
            mode="plan",
            task_id="tsk-tight",
        )
        self.assertIs(spawn_res["ok"], False)
        self.assertEqual(spawn_res["error"], "auth_rev_required")
        self.assertEqual(spawn_res["current_auth_rev"], 2)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Scenario B: Private handoff at auth_rev=1 omitting expected_auth_rev pins baseline=1 ---
        created_b = main_tools["task"](
            op="upsert",
            task_id="tsk-handoff-pin",
            task_name="Handoff baseline pin test",
            audience="room:lounge",
            place="harness-policy",
            state="running",
            outline="Testing handoff baseline pinning",
            last_progress="Queued",
        )
        self.assertTrue(created_b["ok"])
        self.assertEqual(created_b["task"]["auth_rev"], 1)

        # Omit expected_auth_rev on private -> room handoff while auth_rev == 1
        handoff_res = life.commons_action(
            MAIN,
            {
                "op": "send",
                "room": "lounge",
                "text": "Queued while auth_rev was 1 without explicit expected_auth_rev",
                "task_id": "tsk-handoff-pin",
                "step_seq": 1,
            },
        )
        self.assertTrue(handoff_res["ok"], handoff_res)
        self.assertTrue(handoff_res["routed_to_room_seat"])
        hid = handoff_res["action_id"]

        # Verify both _pending_handoff_meta and the queued room.handoff event recorded expected_auth_rev=1
        self.assertEqual(life._pending_handoff_meta[hid].get("expected_auth_rev"), 1)
        queued_evs = [
            ev for ev in life.waiting.get(lounge, [])
            if ev.get("kind") == "room.handoff" and (ev.get("data") or {}).get("handoff_action_id") == hid
        ]
        self.assertEqual(len(queued_evs), 1)
        self.assertEqual(queued_evs[0]["data"].get("expected_auth_rev"), 1)

        # Tighten scoped norm on harness-policy -> bumps tsk-handoff-pin to auth_rev=2
        norm_res = main_tools["norm"](
            op="set",
            place="harness-policy",
            mode="no_autonomous_write",
            rule="Tighten harness-policy while handoff is in flight",
        )
        self.assertTrue(norm_res["ok"])
        self.assertIn("tsk-handoff-pin", norm_res.get("auth_bumped_tasks", []))
        self.assertEqual(life.task_board.get("tsk-handoff-pin")["auth_rev"], 2)

        # Room seat attempting to deliver that in-flight handoff MUST fail closed with auth_rev_mismatch!
        blocked_delivery = life.send_message(
            lounge,
            {
                "text": "Queued while auth_rev was 1 without explicit expected_auth_rev",
                "handoff_id": hid,
            },
        )
        self.assertIs(blocked_delivery["ok"], False)
        self.assertEqual(blocked_delivery["error"], "auth_rev_mismatch")
        self.assertEqual(blocked_delivery["expected_auth_rev"], 1)
        self.assertEqual(blocked_delivery["current_auth_rev"], 2)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Scenario C: Re-reading latest auth_rev and passing explicit expected_auth_rev succeeds ---
        latest_rev = life.task_board.get("tsk-handoff-pin")["auth_rev"]
        self.assertEqual(latest_rev, 2)

        ok_upd = main_tools["task"](
            op="update",
            task_id="tsk-handoff-pin",
            expected_auth_rev=latest_rev,
            last_progress="Refreshed after norm check",
        )
        self.assertTrue(ok_upd["ok"], ok_upd)
        self.assertEqual(ok_upd["task"]["last_progress"], "Refreshed after norm check")

        ok_claim = life.task_board.outbox.claim(
            "tsk-handoff-pin",
            2,
            kind="commons.send",
            idempotent=True,
            expected_auth_rev=latest_rev,
            target="room:lounge",
        )
        self.assertEqual(ok_claim["state"], "claimed")

        ok_send = life.commons_action(
            lounge,
            {
                "op": "send",
                "room": "lounge",
                "text": "Authorized update after re-reading auth_rev=2.",
                "task_id": "tsk-handoff-pin",
                "expected_auth_rev": latest_rev,
                "step_seq": 2,
            },
        )
        self.assertTrue(ok_send["ok"], ok_send)
        self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)
        self.assertEqual(life.task_board.outbox.get("tsk-handoff-pin", 2)["state"], "committed")

    def test_07_handoff_pinned_auth_rev_cannot_be_overridden_and_invalidates_on_drift(self):
        """Regression suite for Opus's adversarial finding on ee965348:
        1. Room seat cannot override host-pinned `meta.expected_auth_rev` by retrying with the
           returned `current_auth_rev=2`; first `auth_rev_mismatch` immediately invalidates the
           handoff (`status='failed'`, removed from `_pending_room_handoffs`, subsequent retries
           via `send_message` and `commons_action` return `handoff_invalidated`).
        2. Directly guessing `expected_auth_rev=2` on the very first delivery attempt via
           `commons_action` is immediately rejected with `auth_rev_mismatch` and invalidated.
        3. Supplying another untightened task's `task_id` with an existing `handoff_id` is
           rejected with `handoff_task_mismatch`.
        4. Across simulated process restart (clearing in-memory handoff tables), persisted
           `experience.jsonl` preserves both invalidated tombstones (`handoff_invalidated`) and
           queued handoff pinned `expected_auth_rev` (blocking post-restart override).
        5. Positive control: issuing a fresh private handoff after re-reading `auth_rev=2`
           delivers cleanly (exactly 1 message in `#lounge`)."""
        life, _ident, commons, _, lounge, _ = self._make_world("handoff-pin-immutable")
        life.levels[MAIN] = "owner"
        main_tools = life._session(MAIN)._life_tools()
        lounge_tools = life._session(lounge)._life_tools()

        def _create_task(tid: str, name: str):
            res = main_tools["task"](
                op="upsert",
                task_id=tid,
                task_name=name,
                audience="room:lounge",
                place="harness-policy",
                state="running",
                outline=f"Outline for {tid}",
                last_progress="Queued",
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["task"]["auth_rev"], 1)

        def _queue_handoff(tid: str, text: str, step_seq: int = 1) -> str:
            res = life.commons_action(
                MAIN,
                {
                    "op": "send",
                    "room": "lounge",
                    "text": text,
                    "task_id": tid,
                    "step_seq": step_seq,
                },
            )
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["routed_to_room_seat"])
            return res["action_id"]

        # --- Case 1: auth_rev drift -> first attempt fails & invalidates -> retries with rev=2 fail closed ---
        _create_task("tsk-pin-1", "Pinned handoff drift test 1")
        hid1 = _queue_handoff("tsk-pin-1", "Handoff 1 queued at rev 1", step_seq=1)
        bumped1 = main_tools["task"](op="bump_auth", task_id="tsk-pin-1", reason="Tighten task 1")
        self.assertTrue(bumped1["ok"])
        self.assertEqual(bumped1["task"]["auth_rev"], 2)

        first_try = lounge_tools["send"](text="Handoff 1 queued at rev 1", handoff_id=hid1)
        self.assertIs(first_try["ok"], False)
        self.assertEqual(first_try["error"], "auth_rev_mismatch")
        self.assertEqual(first_try["expected_auth_rev"], 1)
        self.assertEqual(first_try["current_auth_rev"], 2)

        # Retry via send_message AND commons_action supplying current_auth_rev=2 -> handoff_invalidated!
        retry_send = lounge_tools["send"](
            text="Handoff 1 queued at rev 1",
            handoff_id=hid1,
            expected_auth_rev=2,
        )
        self.assertIs(retry_send["ok"], False)
        self.assertEqual(retry_send["error"], "handoff_invalidated")
        self.assertEqual(retry_send["handoff_id"], hid1)
        self.assertEqual(retry_send["invalidation_reason"], "auth_rev_mismatch")

        retry_commons = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Handoff 1 queued at rev 1",
            handoff_id=hid1,
            expected_auth_rev=2,
        )
        self.assertIs(retry_commons["ok"], False)
        self.assertEqual(retry_commons["error"], "handoff_invalidated")
        self.assertEqual(retry_commons["handoff_id"], hid1)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # Verify persisted ledger marked hid1 failed and removed it from _pending_room_handoffs
        self.assertNotIn(hid1, life._pending_room_handoffs.get(lounge, []))
        hid1_rows = [
            e for e in life.experience.entries()
            if e.get("kind") == "self_action" and e.get("action_id") == hid1
        ]
        self.assertEqual(len(hid1_rows), 1)
        self.assertEqual(hid1_rows[0]["status"], "failed")
        self.assertIn("invalidated", str(hid1_rows[0].get("outcome") or ""))

        # --- Case 2: Directly guessing expected_auth_rev=2 on first attempt via commons_action ---
        _create_task("tsk-pin-2", "Pinned handoff direct guess test 2")
        hid2 = _queue_handoff("tsk-pin-2", "Handoff 2 queued at rev 1", step_seq=1)
        self.assertTrue(main_tools["task"](op="bump_auth", task_id="tsk-pin-2", reason="Tighten task 2")["ok"])

        guess_try = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Handoff 2 queued at rev 1",
            handoff_id=hid2,
            expected_auth_rev=2,
        )
        self.assertIs(guess_try["ok"], False)
        self.assertEqual(guess_try["error"], "auth_rev_mismatch")
        self.assertEqual(guess_try["expected_auth_rev"], 1)
        self.assertEqual(guess_try["current_auth_rev"], 2)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # Must also be immediately invalidated on follow-up
        guess_retry = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Handoff 2 queued at rev 1",
            handoff_id=hid2,
            expected_auth_rev=2,
        )
        self.assertIs(guess_retry["ok"], False)
        self.assertEqual(guess_retry["error"], "handoff_invalidated")
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Case 3: Swapping task_id to another untightened task -> handoff_task_mismatch ---
        _create_task("tsk-pin-3", "Pinned handoff task swap test 3")
        _create_task("tsk-other", "Untightened other task")
        hid3 = _queue_handoff("tsk-pin-3", "Handoff 3 queued at rev 1", step_seq=1)
        self.assertTrue(main_tools["task"](op="bump_auth", task_id="tsk-pin-3", reason="Tighten task 3")["ok"])

        swap_try = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Handoff 3 queued at rev 1",
            handoff_id=hid3,
            task_id="tsk-other",
            expected_auth_rev=1,
        )
        self.assertIs(swap_try["ok"], False)
        self.assertEqual(swap_try["error"], "handoff_task_mismatch")
        self.assertEqual(swap_try["handoff_id"], hid3)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Case 4: Cross-restart durability (clear in-memory handoff tables) ---
        _create_task("tsk-pin-4", "Pinned handoff restart durability test 4")
        hid4 = _queue_handoff("tsk-pin-4", "Handoff 4 queued at rev 1", step_seq=1)
        self.assertTrue(main_tools["task"](op="bump_auth", task_id="tsk-pin-4", reason="Tighten task 4")["ok"])

        # Simulate process restart: wipe in-memory handoff dicts
        life._pending_handoff_meta.clear()
        life._pending_room_handoffs.clear()

        # 4a: Already-invalidated hid1 stays invalidated from experience.jsonl
        post_restart_inv = lounge_tools["send"](
            text="Handoff 1 queued at rev 1",
            handoff_id=hid1,
            expected_auth_rev=2,
        )
        self.assertIs(post_restart_inv["ok"], False)
        self.assertEqual(post_restart_inv["error"], "handoff_invalidated")
        self.assertEqual(post_restart_inv["invalidation_reason"], "auth_rev_mismatch")

        # 4b: Still-queued hid4 recovers pinned expected_auth_rev=1 from experience.jsonl,
        # blocking a direct expected_auth_rev=2 override after restart and invalidating it
        post_restart_override = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Handoff 4 queued at rev 1",
            handoff_id=hid4,
            expected_auth_rev=2,
        )
        self.assertIs(post_restart_override["ok"], False)
        self.assertEqual(post_restart_override["error"], "auth_rev_mismatch")
        self.assertEqual(post_restart_override["expected_auth_rev"], 1)
        self.assertEqual(post_restart_override["current_auth_rev"], 2)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Case 4b: Undrifted task with mismatched req.expected_auth_rev -> fail-closed auth_rev_mismatch ---
        hid_mismatch = _queue_handoff("tsk-other", "Undrifted handoff rev 1", step_seq=1)
        bad_param = lounge_tools["commons"](
            op="send",
            room="lounge",
            text="Undrifted handoff rev 1",
            handoff_id=hid_mismatch,
            expected_auth_rev=2,
        )
        self.assertIs(bad_param["ok"], False)
        self.assertEqual(bad_param["error"], "auth_rev_mismatch")
        self.assertEqual(bad_param["expected_auth_rev"], 2)
        self.assertEqual(bad_param["current_auth_rev"], 1)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # Revoking tsk-other invalidates hid_mismatch on first delivery attempt
        self.assertTrue(main_tools["task"](op="revoke", task_id="tsk-other", reason="Owner stopped tsk-other")["ok"])
        revoked_try = lounge_tools["send"](text="Undrifted handoff rev 1", handoff_id=hid_mismatch)
        self.assertIs(revoked_try["ok"], False)
        self.assertEqual(revoked_try["error"], "task_revoked")
        revoked_retry = lounge_tools["send"](
            text="Undrifted handoff rev 1",
            handoff_id=hid_mismatch,
            expected_auth_rev=2,
        )
        self.assertIs(revoked_retry["ok"], False)
        self.assertEqual(revoked_retry["error"], "handoff_invalidated")
        self.assertEqual(revoked_retry["invalidation_reason"], "task_revoked")
        self.assertEqual(commons.read_room("lounge")["messages"], [])

        # --- Case 5: Positive control — fresh private handoff at auth_rev=2 delivers cleanly ---
        latest_rev = life.task_board.get("tsk-pin-1")["auth_rev"]
        self.assertEqual(latest_rev, 2)
        fresh_handoff = life.commons_action(
            MAIN,
            {
                "op": "send",
                "room": "lounge",
                "text": "Fresh private handoff signed at auth_rev=2.",
                "task_id": "tsk-pin-1",
                "expected_auth_rev": latest_rev,
                "step_seq": 2,
            },
        )
        self.assertTrue(fresh_handoff["ok"], fresh_handoff)
        self.assertTrue(fresh_handoff["routed_to_room_seat"])
        hid_fresh = fresh_handoff["action_id"]

        delivered = lounge_tools["send"](
            text="Fresh private handoff signed at auth_rev=2.",
            handoff_id=hid_fresh,
        )
        self.assertTrue(delivered["ok"], delivered)
        self.assertIn(hid_fresh, delivered.get("completed_handoffs", []))
        msgs = commons.read_room("lounge")["messages"]
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["text"], "Fresh private handoff signed at auth_rev=2.")
        self.assertEqual(life.task_board.outbox.get("tsk-pin-1", 2)["state"], "committed")


if __name__ == "__main__":
    unittest.main()
