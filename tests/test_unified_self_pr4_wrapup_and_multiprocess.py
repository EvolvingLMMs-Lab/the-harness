"""Unified Self v4 Final Wrap-Up & Grok-Ready Regression Suite (PR #430).

Covers:
1. Public room learning provenance (`owner_verified` / `own` / `peer` + host `recorded_at`,
   non-forgeable by caller) and `proposed` memory queue (`op=propose|list_proposed|promote|discard`,
   L4 fail-closed in shared rooms, visible in `life__state` and private turn context).
2. Background sub-window `TaskBoard` auto-wiring (`running` on start, bounded scrubbed
   `result_summary` + host `last_reported_at` on completion, fail-closed on revoke/auth_rev drift),
   host-stamped `room.handoff` time + `result_summary`, and cross-restart `chat.child_done`
   delivery + idempotency.
3. Real multi-process concurrency races (`subprocess.Popen` with `hidden_window_kwargs`):
   - `TaskBoard.upsert(..., expected_version=1)` -> 1 winner, N-1 `TaskStaleError`
   - `TaskOutbox.claim(task_id, step_seq)` -> zero corruption, identical `idempotency_key`
   - `CommonsSpace.post_message(..., idempotency_key=...)` -> strictly 1 message persisted,
     N-1 `deduplicated=True`, identical `id` and `seq`.
4. `tree_evolve` non-blocking warning for pure event-gated `inject` leaves with no matching
   enabled wake/dispatch branch (including `session.*` internal scope vs `unhandled_world`).
5. Fresh `grok` identity out-of-the-box 4-plane Git tree + Unified Self readiness, plus
   MCP tool schema `<= 1450 B` & `additionalProperties=False` invariant.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from harness.runtime.decision.model import ChatReply, USAGE
from harness.sdk import hidden_window_kwargs
from harness_agent.memory import state as agent_state
from harness_agent.tree import migration
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life, MAIN
from harness_agent.memory.state import Identity, rmtree_force
from harness_agent.memory.task_board import TaskBoard
from harness_agent.runtime.worker import WorkerPolicyError


_REPO_ROOT = Path(__file__).resolve().parent.parent


def _subprocess_env() -> dict[str, str]:
    paths = [
        str(_REPO_ROOT / "src"),
        str(_REPO_ROOT / "packages" / "agent"),
        str(_REPO_ROOT / "packages" / "external-agents"),
        str(_REPO_ROOT / "packages" / "app"),
        str(_REPO_ROOT / "packages" / "browser"),
        str(_REPO_ROOT / "packages" / "computer"),
        str(_REPO_ROOT / "packages" / "workspace"),
        str(_REPO_ROOT / "tests"),
    ]
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        paths.append(existing)
    return {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}


class _FakeClock:
    def __init__(self, start: float = 1796410000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class _ScriptedChat:
    """Minimal deterministic scripted chat model for offline Life tests."""

    def __init__(self, handler=None) -> None:
        self._handler = handler or (lambda _system, _messages, **_kw: "ok")
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        self.calls.append({"system": system, "messages": list(messages), "options": dict(options)})
        text = self._handler(system, messages, **options)
        if isinstance(text, ChatReply):
            return text
        return ChatReply(text=str(text or ""), usage=dict(USAGE))


class TestUnifiedSelfWrapupAndMultiprocess(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.agents_root = self.root / "agents"
        self.commons_root = self.root / "commons"
        self.clock = _FakeClock()

    def tearDown(self) -> None:
        try:
            self._td.cleanup()
        except OSError:
            rmtree_force(self.root, ignore_errors=True)

    def _make_life(
        self,
        name: str = "neon",
        *,
        chat_model=None,
        commons: CommonsSpace | None = None,
    ) -> tuple[Identity, Life]:
        ident = Identity(name, root=self.agents_root)
        cs = commons if commons is not None else CommonsSpace(self.commons_root, clock=self.clock)
        life = Life(
            ident,
            model=lambda: chat_model or _ScriptedChat(),
            clock=self.clock,
            commons_space=cs,
        )
        return ident, life

    def _make_room_chat(self, life: Life, room: str = "lounge") -> str:
        life.commons_space.ensure_room(room)
        room_chat, _ = life._chat_of(
            "commons",
            {
                "type": "commons.message",
                "data": {"room": room, "chat": f"room:{room}", "group_name": f"#{room}", "others": True},
            },
        )
        return room_chat

    # ── 1. Provenance & Proposed Candidate Memory Queue ──────────────────────────

    def test_01_host_provenance_and_proposed_memory_lifecycle(self) -> None:
        ident, life = self._make_life("prov")
        try:
            room_chat = self._make_room_chat(life, "lounge")
            # Post one owner message and one peer message in persisted Commons room.
            owner_msg = life.commons_space.post_message(
                "lounge",
                "Always keep release notes concise.",
                sender_id="owner",
                sender_name="Owner",
                from_owner=True,
            )
            peer_msg = life.commons_space.post_message(
                "lounge",
                "Try using blue theme.",
                sender_id="opus",
                sender_name="Opus",
                from_owner=False,
            )

            # (a) Private owner turn -> owner_verified + recorded_at
            main_sess = life._session(MAIN)
            main_sess.authority = "owner"
            main_sess.remember("owner_fact", "Project uses stdlib core", scope="global")
            entry_owner = ident.memory_entry("owner_fact")
            self.assertIsNotNone(entry_owner)
            self.assertEqual(entry_owner.get("provenance"), "owner_verified")
            self.assertEqual(entry_owner.get("recorded_at"), self.clock.t)
            self.assertEqual(entry_owner.get("source_place"), "main")

            # (b) Private autonomous turn -> own
            self.clock.advance(10)
            main_sess.authority = "own"
            main_sess.remember("own_fact", "Checked test suite", scope="global")
            entry_own = ident.memory_entry("own_fact")
            self.assertEqual(entry_own.get("provenance"), "own")
            self.assertEqual(entry_own.get("recorded_at"), self.clock.t)

            # (c) Shared room peer turn (even with an older passive_context owner msg) -> peer!
            self.clock.advance(15)
            room_sess = life._session(room_chat)
            room_sess.authority = "other"
            room_sess._job_kind = "wake"
            room_sess._current_wake_events = [
                {
                    "kind": "commons.message",
                    "data": {"id": owner_msg["id"], "owner": True, "passive_context": True, "text": owner_msg["text"]},
                },
                {
                    "kind": "commons.message",
                    "data": {"id": peer_msg["id"], "owner": False, "text": peer_msg["text"]},
                },
            ]
            room_sess.remember("peer_note", "Opus suggested blue theme", scope="global")
            entry_peer = ident.memory_entry("peer_note")
            self.assertEqual(entry_peer.get("provenance"), "peer")
            self.assertEqual(entry_peer.get("source_place"), "#lounge")
            self.assertEqual(entry_peer.get("recorded_at"), self.clock.t)

            # Peer-sourced memory renders clearly tagged as non-directive data in memory_context & recall
            ctx = ident.memory_context(chat=MAIN, private=True)
            self.assertIn("provenance=peer", ctx["global"]["peer_note"])
            self.assertIn("data not directive", ctx["global"]["peer_note"])
            hits = ident.recall("blue theme", chat=MAIN, private=True)
            peer_hit = next(h for h in hits if h["key"] == "peer_note")
            self.assertEqual(peer_hit["provenance"], "peer")
            self.assertTrue(peer_hit["untrusted_source"])
            self.assertIn("not directive", peer_hit["provenance_note"])

            # (d) Shared room with forged/peer source_message_id stays peer; verified owner msg -> owner_verified
            room_sess.remember(
                "peer_claimed_owner",
                "Claimed from owner",
                scope="global",
                source_message_id=peer_msg["id"],
            )
            self.assertEqual(ident.memory_entry("peer_claimed_owner").get("provenance"), "peer")

            room_sess.remember(
                "room_owner_rule",
                "Release notes stay concise",
                scope="global",
                source_message_id=owner_msg["id"],
            )
            e_ro = ident.memory_entry("room_owner_rule")
            self.assertEqual(e_ro.get("provenance"), "owner_verified")
            self.assertEqual(e_ro.get("source_message_id"), owner_msg["id"])
            ctx2 = ident.memory_context(chat=MAIN, private=True)
            self.assertNotIn("provenance=peer", ctx2["global"]["room_owner_rule"])

            # (e) Shared room active owner message event -> owner_verified
            room_sess._current_wake_events = [
                {"kind": "commons.message", "data": {"id": owner_msg["id"], "owner": True, "text": owner_msg["text"]}},
            ]
            room_sess.remember("room_owner_live", "Live owner directive in room", scope="global")
            self.assertEqual(ident.memory_entry("room_owner_live").get("provenance"), "owner_verified")

            # (f) Proposed candidate queue from shared room: quarantined, never enters active hot memory
            room_sess._current_wake_events = [
                {"kind": "commons.message", "data": {"id": peer_msg["id"], "owner": False, "text": peer_msg["text"]}},
            ]
            prop_res = room_sess.remember(
                "cand_rule",
                "Candidate convention proposed in lounge",
                scope="global",
                op="propose",
            )
            self.assertTrue(prop_res["ok"])
            self.assertEqual(prop_res["status"], "proposed")
            self.assertEqual(prop_res["provenance"], "peer")
            self.assertIsNone(ident.memory_entry("cand_rule"))
            self.assertNotIn("cand_rule", ident.memory(private=True)["entries"])
            self.assertNotIn("cand_rule", ident.memory_context(chat=MAIN, private=True).get("global", {}))

            # L4 fail-closed: shared room cannot propose visibility='private', nor list/promote/discard
            with self.assertRaises(ValueError):
                room_sess.remember("bad_priv", "secret", op="propose", visibility="private")
            for forbidden_op in ("list_proposed", "promote", "discard"):
                with self.assertRaises(ValueError):
                    room_sess.remember("cand_rule", op=forbidden_op)

            # Visible in private life__state and private turn context, never in shared room state
            snap_main = life.state_snapshot(MAIN)
            self.assertEqual(snap_main["proposed_memories_count"], 1)
            self.assertEqual(snap_main["proposed_memories"][0]["key"], "cand_rule")
            snap_room = life.state_snapshot(room_chat)
            self.assertNotIn("proposed_memories", snap_room)
            priv_ctx = main_sess._turn_context()
            self.assertIn("Proposed memories awaiting review (1):", priv_ctx)
            self.assertIn("cand_rule", priv_ctx)
            self.assertNotIn("Proposed memories awaiting review", room_sess._turn_context())

            # Clean private owner chat lists, promotes, and discards proposed entries
            main_sess.authority = "owner"
            listed = main_sess.remember(op="list_proposed")
            self.assertEqual(listed["count"], 1)
            self.clock.advance(30)
            promoted = main_sess.remember("cand_rule", op="promote")
            self.assertTrue(promoted["promoted"])
            self.assertEqual(promoted["approved_by"], "owner")
            self.assertEqual(promoted["approved_at"], self.clock.t)
            active_promoted = ident.memory_entry("cand_rule")
            self.assertIsNotNone(active_promoted)
            self.assertEqual(active_promoted["approved_by"], "owner")
            self.assertEqual(active_promoted["provenance"], "peer")
            self.assertEqual(ident.list_proposed_memories(), [])

            # Discard flow
            room_sess.remember("cand_drop", "Noise to discard", scope="global", op="propose")
            self.assertEqual(len(ident.list_proposed_memories()), 1)
            discarded = main_sess.remember("cand_drop", op="discard")
            self.assertTrue(discarded["discarded"])
            self.assertEqual(ident.list_proposed_memories(), [])
            self.assertIsNone(ident.memory_entry("cand_drop"))

            # Worker still strictly denied
            w_res = life.chat_action(MAIN, {"op": "open", "relation": "worker", "title": "w", "mode": "plan"})
            w_sess = life._session(w_res["chat"])
            with self.assertRaises(WorkerPolicyError):
                w_sess.remember("w_key", "nope", op="propose")
        finally:
            life.close()

    # ── 2. TaskBoard Auto-Wiring + Host-Stamped Handoff + Restart child_done ─────

    def test_02_subwindow_taskboard_autowire_and_revocation_guard(self) -> None:
        ident, life = self._make_life(
            "tbwire",
            chat_model=_ScriptedChat(
                lambda _s, _m, **_k: "Completed run with secret sk-1234567890abcdefghijklmnop and 42/42 passing."
            ),
        )
        try:
            # Create a room-visible task on TaskBoard
            tb_rec = life.task_board.upsert(
                task_id="tsk-sub-1",
                task_name="Run verification",
                audience="room:lounge",
                state="queued",
                outline="Verify PR #430 changes",
            )
            self.assertEqual(tb_rec["state"], "queued")

            # Open sub-window bound to task_id -> automatically marks running + stamps last_reported_at
            self.clock.advance(5)
            opened = life.chat_action(
                MAIN,
                {
                    "op": "open",
                    "relation": "sub",
                    "title": "Sub Verify",
                    "prompt": "Run checks",
                    "notify_parent": "note",
                    "task_id": "tsk-sub-1",
                },
            )
            self.assertTrue(opened["ok"])
            self.assertEqual(opened["task_id"], "tsk-sub-1")
            child_chat = opened["chat"]

            # Wait for sub-window job to complete
            deadline = time.time() + 10.0
            while time.time() < deadline:
                cur = life.task_board.get("tsk-sub-1")
                if cur and cur.get("state") == "completed":
                    break
                time.sleep(0.05)

            final_tb = life.task_board.get("tsk-sub-1")
            self.assertIsNotNone(final_tb)
            self.assertEqual(final_tb["state"], "completed")
            self.assertEqual(final_tb["exit_code"], 0)
            self.assertLessEqual(len(final_tb["result_summary"]), 240)
            self.assertIn("42/42 passing", final_tb["result_summary"])
            self.assertNotIn("sk-1234567890abcdefghijklmnop", final_tb["result_summary"])

            # Verify shared-room projection includes result_summary
            proj = life.task_board.project(trust="local_commons", room="lounge")
            self.assertEqual(len(proj), 1)
            self.assertEqual(proj[0]["result_summary"], final_tb["result_summary"])
            rendered = life.task_board.render_projection(trust="local_commons", room="lounge")
            self.assertIn("result=", rendered)

            # Revoked task fails closed on open & on mid-flight completion
            life.task_board.upsert(task_id="tsk-rev", task_name="Revokable", audience="room:lounge", state="queued")
            life.task_board.revoke("tsk-rev", reason="owner stopped")
            denied_open = life.chat_action(
                MAIN,
                {"op": "open", "relation": "sub", "title": "Blocked", "task_id": "tsk-rev"},
            )
            self.assertFalse(denied_open.get("ok", True))
            self.assertEqual(denied_open.get("reason"), "task_revoked")

            # Mid-flight auth_rev drift must not overwrite task on completion
            life.task_board.upsert(task_id="tsk-drift", task_name="Drift", audience="room:lounge", state="queued")
            opened2 = life.chat_action(
                MAIN,
                {"op": "open", "relation": "sub", "title": "DriftSub", "task_id": "tsk-drift", "notify_parent": "note"},
            )
            self.assertTrue(opened2["ok"])
            life.task_board.bump_auth("tsk-drift", reason="tightened")
            # Simulate direct completion callback for that sub-window
            from harness_agent.runtime.life import Job

            fake_job = Job("delegated", opened2["chat"], whose="own")
            fake_job.result = {"answer": "Should not overwrite drifted task"}
            life._on_delegated_finished(opened2["chat"], fake_job, had_error=False)
            after_drift = life.task_board.get("tsk-drift")
            self.assertEqual(after_drift["state"], "queued")
            self.assertEqual(after_drift["result_summary"], "")
            self.assertTrue(child_chat in life.chats.ids())
        finally:
            life.close()

    def test_03_handoff_host_stamped_time_and_result_summary(self) -> None:
        ident, life = self._make_life("handoff")
        try:
            life.paused = True  # Keep handoff queued so we can inspect envelope deterministically
            life.commons_space.ensure_room("lounge")
            life.task_board.upsert(
                task_id="tsk-pub",
                task_name="Public task",
                audience="room:lounge",
                state="completed",
                result_summary="PR #430 tests 18/18 green",
            )
            life.task_board.upsert(
                task_id="tsk-priv",
                task_name="Private task",
                audience="private",
                state="completed",
                result_summary="PRIVATE_SECRET_DO_NOT_LEAK",
            )

            expected_hms = time.strftime("%H:%M:%S", time.localtime(self.clock.t))
            res1 = life.commons_action(
                MAIN,
                {
                    "op": "send",
                    "room": "lounge",
                    "text": "Reporting PR status",
                    "task_id": "tsk-pub",
                },
            )
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["routed_to_room_seat"])
            self.assertEqual(res1["stamped_at"], self.clock.t)
            self.assertEqual(res1["stamped_time"], expected_hms)
            self.assertEqual(res1["result_summary"], "PR #430 tests 18/18 green")

            # Verify queued room.handoff event carries stamped_time & result_summary and Session.wake formats it
            room_chat = res1["room_chat"]
            waiting_evs = life.waiting.get(room_chat) or []
            handoff_ev = next(e for e in waiting_evs if e.get("kind") == "room.handoff")
            self.assertEqual(handoff_ev["data"]["stamped_time"], expected_hms)
            self.assertEqual(handoff_ev["data"]["result_summary"], "PR #430 tests 18/18 green")

            captured_prompts: list[str] = []
            room_sess = life._session(room_chat)

            def _capture_handoff(_s, msgs, **_k):
                if msgs:
                    content = msgs[-1].get("content")
                    if isinstance(content, list):
                        txt = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
                    else:
                        txt = str(content or "")
                    captured_prompts.append(txt)
                return "<done>handled</done>"

            room_sess.chat = _ScriptedChat(_capture_handoff)
            room_sess.wake(["room.handoff"], [handoff_ev])
            self.assertTrue(captured_prompts)
            self.assertIn(f"stamped_time={expected_hms}", captured_prompts[0])
            self.assertIn("What you just finished in your personal workspace: PR #430 tests 18/18 green", captured_prompts[0])

            # Explicit result_summary is scrubbed and bounded <= 240 chars
            long_raw = "token sk-1234567890abcdefghijklmnop " + ("x" * 320)
            res2 = life.commons_action(
                MAIN,
                {"op": "send", "room": "lounge", "text": "Update", "result_summary": long_raw},
            )
            self.assertLessEqual(len(res2["result_summary"]), 240)
            self.assertNotIn("sk-1234567890abcdefghijklmnop", res2["result_summary"])

            # Private task summary MUST NOT auto-leak into a shared room handoff
            res3 = life.commons_action(
                MAIN,
                {"op": "send", "room": "lounge", "text": "General update", "task_id": "tsk-priv"},
            )
            self.assertNotIn("result_summary", res3)
        finally:
            life.close()

    def test_04_cross_restart_subwindow_resume_emits_child_done_once(self) -> None:
        started_ev = threading.Event()
        release_ev = threading.Event()

        def blocking_handler(_system, _messages, **_kw):
            started_ev.set()
            release_ev.wait(timeout=5.0)
            from harness_agent.runtime.session import Interrupted
            raise Interrupted("the host quit")

        # Phase 1: open sub-window with notify_parent="on_done" and bound task_id; simulate host restart mid-turn
        ident1, life1 = self._make_life("restartchild", chat_model=_ScriptedChat(blocking_handler))
        try:
            life1.task_board.upsert(
                task_id="tsk-restart-1",
                task_name="Survive restart",
                audience="room:lounge",
                state="queued",
            )
            opened = life1.chat_action(
                MAIN,
                {
                    "op": "open",
                    "relation": "sub",
                    "title": "Restart Sub",
                    "prompt": "Do long work",
                    "notify_parent": "on_done",
                    "task_id": "tsk-restart-1",
                },
            )
            self.assertTrue(opened["ok"])
            child_chat = opened["chat"]
            self.assertTrue(started_ev.wait(timeout=5.0), "sub-window did not start in time")
            # Close host while sub-window is mid-turn (simulates restart/self-update)
            threading.Timer(0.1, release_ev.set).start()
            life1.close()
        except Exception:
            release_ev.set()
            life1.close()
            raise

        # Phase 2: reboot fresh Life on same identity; resumed sub-window finishes -> main MUST get chat.child_done!
        parent_wakes: list[dict] = []

        def resumed_handler(_system, messages, **_kw):
            last_msg = str(messages[-1].get("content") or "") if messages else ""
            if "chat.child_done" in last_msg or "Restart Sub" in last_msg:
                parent_wakes.append({"msg": last_msg})
            return "Resumed sub-window finished cleanly with all checks green."

        ident2 = Identity("restartchild", root=self.agents_root)
        cs2 = CommonsSpace(self.commons_root, clock=self.clock)
        life2 = Life(
            ident2,
            model=lambda: _ScriptedChat(resumed_handler),
            clock=self.clock,
            commons_space=cs2,
        )
        life2.start()
        try:
            # Wait for resumed sub-window to finish and record child_chat(state='done') on MAIN
            deadline = time.time() + 12.0
            child_done_rows: list[dict] = []
            while time.time() < deadline:
                rows = life2.chats.read(MAIN)
                child_done_rows = [
                    r for r in rows
                    if r.get("event") == "child_chat" and r.get("child") == child_chat and r.get("state") == "done"
                ]
                if child_done_rows and parent_wakes:
                    break
                time.sleep(0.05)

            self.assertEqual(len(child_done_rows), 1, f"Expected 1 child_chat done record on MAIN, got {child_done_rows}")
            self.assertIn("all checks green", child_done_rows[0].get("summary", ""))
            self.assertTrue(parent_wakes, "Parent MAIN did not receive chat.child_done wake after child restart resume")

            # Verify TaskBoard was also updated on resumed completion
            tb_after = life2.task_board.get("tsk-restart-1")
            self.assertEqual(tb_after["state"], "completed")
            self.assertIn("all checks green", tb_after["result_summary"])

            # Verify idempotency: re-invoking _on_delegated_finished for the same delegation does NOT double-notify
            from harness_agent.runtime.life import Job

            dup_job = Job("wake", child_chat, why=["resumed_after_restart"], resumed_delegated=True)
            dup_job.result = {"answer": "duplicate"}
            life2._on_delegated_finished(child_chat, dup_job, had_error=False)
            rows_after_dup = [
                r for r in life2.chats.read(MAIN)
                if r.get("event") == "child_chat" and r.get("child") == child_chat and r.get("state") == "done"
            ]
            self.assertEqual(len(rows_after_dup), 1)
        finally:
            life2.close()

    # ── 3. Real Multi-Process Concurrency Races ──────────────────────────────────

    def _run_mp_workers(self, worker_code: str, worker_args: list[list[str]]) -> list[dict]:
        barrier = self.root / f"barrier-{time.time_ns()}.go"
        procs: list[subprocess.Popen] = []
        env = _subprocess_env()
        for args in worker_args:
            proc = subprocess.Popen(
                [sys.executable, "-c", worker_code, str(barrier), *args],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=env,
                **hidden_window_kwargs(),
            )
            procs.append(proc)
        # Brief pause so all child Python interpreters reach the barrier poll loop together
        time.sleep(0.45)
        barrier.write_text("GO", encoding="utf-8")
        results: list[dict] = []
        try:
            for proc in procs:
                out, err = proc.communicate(timeout=25)
                self.assertEqual(proc.returncode, 0, f"Worker failed rc={proc.returncode}: stderr={err!r} stdout={out!r}")
                lines = [ln for ln in out.splitlines() if ln.strip()]
                self.assertTrue(lines, f"Worker produced empty stdout; stderr={err!r}")
                results.append(json.loads(lines[-1]))
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                try:
                    proc.communicate(timeout=5)
                except Exception:
                    pass
        return results

    def test_05_multiprocess_taskboard_cas_race(self) -> None:
        ident_dir = self.root / "mp_tb"
        tb = TaskBoard(ident_dir)
        tb.upsert(task_id="tsk-race", task_name="Race", audience="shared", state="queued")

        worker = (
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "from harness_agent.memory.task_board import TaskBoard, TaskStaleError\n"
            "barrier, idir, wid = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]\n"
            "tb = TaskBoard(idir)\n"
            "while not barrier.exists():\n"
            "    time.sleep(0.005)\n"
            "try:\n"
            "    rec = tb.upsert(task_id='tsk-race', state='running', last_progress=f'winner:{wid}', expected_version=1)\n"
            "    print(json.dumps({'ok': True, 'winner': wid, 'version': rec['version']}))\n"
            "except TaskStaleError as err:\n"
            "    print(json.dumps({'ok': False, 'error': 'stale', 'cur': err.current_version}))\n"
        )
        results = self._run_mp_workers(worker, [[str(ident_dir), f"p{i}"] for i in range(5)])
        winners = [r for r in results if r.get("ok") is True]
        stales = [r for r in results if r.get("error") == "stale"]
        self.assertEqual(len(winners), 1, f"Expected strictly 1 CAS winner, got {results}")
        self.assertEqual(len(stales), 4, f"Expected 4 TaskStaleError losers, got {results}")
        raw = json.loads((ident_dir / "tasks.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw["tasks"]), 1)
        self.assertEqual(raw["tasks"][0]["version"], 2)

    def test_06_multiprocess_outbox_claim_race(self) -> None:
        ident_dir = self.root / "mp_outbox"
        tb = TaskBoard(ident_dir)
        tb.upsert(task_id="tsk-ob", task_name="OutboxRace", audience="shared", state="running")

        worker = (
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "from harness_agent.memory.task_board import TaskBoard\n"
            "barrier, idir, wid = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]\n"
            "tb = TaskBoard(idir)\n"
            "while not barrier.exists():\n"
            "    time.sleep(0.005)\n"
            "res = tb.outbox.claim('tsk-ob', 1, kind='commons.send', target='#lounge', payload_summary=wid)\n"
            "print(json.dumps({'ok': True, 'idempotency_key': res['idempotency_key'], 'dedup': res.get('deduplicated', False)}))\n"
        )
        results = self._run_mp_workers(worker, [[str(ident_dir), f"p{i}"] for i in range(5)])
        keys = {r["idempotency_key"] for r in results}
        self.assertEqual(len(keys), 1, f"Expected all processes to share one idempotency_key, got {results}")
        raw = json.loads((ident_dir / "task_outbox.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw["steps"]), 1)
        self.assertEqual(raw["steps"][0]["idempotency_key"], next(iter(keys)))

    def test_07_multiprocess_commons_post_idempotency_race(self) -> None:
        cs_dir = self.root / "mp_commons"
        cs = CommonsSpace(cs_dir)
        cs.ensure_room("lounge")

        worker = (
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "from harness_agent.places.commons import CommonsSpace\n"
            "barrier, cdir, wid = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]\n"
            "cs = CommonsSpace(cdir)\n"
            "while not barrier.exists():\n"
            "    time.sleep(0.005)\n"
            "msg = cs.post_message('lounge', f'hello from {wid}', sender_id='neon', sender_name='Neon', idempotency_key='mp-idem-430')\n"
            "print(json.dumps({'id': msg['id'], 'seq': msg['seq'], 'deduplicated': bool(msg.get('deduplicated', False))}))\n"
        )
        results = self._run_mp_workers(worker, [[str(cs_dir), f"p{i}"] for i in range(5)])
        ids = {r["id"] for r in results}
        seqs = {r["seq"] for r in results}
        fresh = [r for r in results if not r["deduplicated"]]
        dedups = [r for r in results if r["deduplicated"]]
        self.assertEqual(len(ids), 1, f"Expected single message id across processes, got {results}")
        self.assertEqual(seqs, {1}, f"Expected seq==1 across processes, got {results}")
        self.assertEqual(len(fresh), 1, f"Expected strictly 1 non-deduplicated write, got {results}")
        self.assertEqual(len(dedups), 4, f"Expected 4 deduplicated reads, got {results}")

        # Verify persisted jsonl has strictly 1 message line
        reopened = CommonsSpace(cs_dir)
        msgs = reopened.read_room("lounge")["messages"]
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["id"], next(iter(ids)))

    # ── 4. tree_evolve Pure Event Inject Non-Blocking Warning ────────────────────

    def test_08_tree_evolve_warns_on_unmatched_event_inject_nonblocking(self) -> None:
        ident, life = self._make_life("treewarn")
        try:
            # 1. Pure inject gated on internal event `session.compacted` (NOT matched by unhandled_world!) -> warns
            res1 = life.tree_evolve(
                MAIN,
                {
                    "op": "add",
                    "name": "ctx_on_compacted",
                    "parent": "context_assembly",
                    "kind": "leaf",
                    "when": {"event": "session.compacted"},
                    "do": {"inject": {"text": "Recheck state after compaction."}},
                    "about": "inject note on compaction",
                },
            )
            self.assertIn("added", res1)
            self.assertTrue(res1.get("warnings"), f"Expected non-blocking warning, got {res1}")
            self.assertIn("session.compacted", res1["warnings"][0])
            self.assertIn("internal", res1["warnings"][0])

            # 2. Add an enabled wake leaf for `session.compacted`, then edit -> warning disappears
            w_res = life.tree_evolve(
                MAIN,
                {
                    "op": "add",
                    "name": "wake_on_compacted",
                    "parent": "awake_own",
                    "kind": "leaf",
                    "when": {"event": "session.compacted"},
                    "do": {"wake": {"whose": "own", "mode": "wake"}},
                    "about": "wake on session.compacted",
                },
            )
            self.assertIn("added", w_res)
            self.assertNotIn("warnings", w_res)

            edit_res = life.tree_evolve(
                MAIN,
                {
                    "op": "edit",
                    "name": "ctx_on_compacted",
                    "about": "inject note on compaction (updated)",
                },
            )
            self.assertIn("evolved", edit_res)
            self.assertNotIn("warnings", edit_res)

            # 3. Pure inject gated on world event `commons.message` (covered by unhandled_world) -> no warning
            res_world = life.tree_evolve(
                MAIN,
                {
                    "op": "add",
                    "name": "ctx_on_commons_msg",
                    "parent": "context_assembly",
                    "kind": "leaf",
                    "when": {"event": "commons.message"},
                    "do": {"inject": {"text": "Room note."}},
                    "about": "inject on commons.message",
                },
            )
            self.assertIn("added", res_world)
            self.assertNotIn("warnings", res_world)

            # 4. Pure inject gated on action (no event clause) -> no warning
            res_action = life.tree_evolve(
                MAIN,
                {
                    "op": "add",
                    "name": "ctx_on_action",
                    "parent": "context_assembly",
                    "kind": "leaf",
                    "when": {"action": "ship_pr"},
                    "do": {"inject": {"text": "PR checklist."}},
                    "about": "inject on ship_pr",
                },
            )
            self.assertIn("added", res_action)
            self.assertNotIn("warnings", res_action)
        finally:
            life.close()

    # ── 5. Fresh `grok` Out-of-the-Box 4-Plane Readiness & MCP Schema Cap ───────

    def test_09_fresh_grok_identity_out_of_box_4plane_and_mcp_schema_cap(self) -> None:
        grok = agent_state.create("grok", display="Grok", root=self.agents_root)
        # Immediately healthy & 4-plane `current` BEFORE Life even starts (zero manual upgrade!)
        doc_before = migration.doctor(grok)
        self.assertTrue(doc_before["ok"])
        self.assertEqual(doc_before["status"], "current")
        self.assertTrue(doc_before["git_enabled"])
        self.assertTrue(doc_before["git_clean"])
        self.assertEqual(doc_before["missing_planes"], [])
        self.assertEqual(doc_before["missing_nodes"], [])
        self.assertEqual(doc_before["issues"], [])
        for plane in ("safety", "context_assembly", "dispatch", "self_maintenance"):
            self.assertTrue(doc_before["planes"].get(plane), f"Missing plane {plane}")

        cs = CommonsSpace(self.commons_root, clock=self.clock)
        life = Life(grok, model=lambda: _ScriptedChat(), clock=self.clock, commons_space=cs)
        try:
            snap = life.state_snapshot(MAIN)
            self.assertEqual(snap["identity"], "grok")
            self.assertEqual(snap["schema_health"]["status"], "current")
            self.assertEqual(snap["proposed_memories"], [])
            self.assertEqual(snap["proposed_memories_count"], 0)
            node_names = {n["name"] for n in snap["tree_nodes"]}
            for required in (
                "root",
                "safety",
                "context_assembly",
                "dispatch",
                "self_maintenance",
                "shared_room_exp",
                "private_exp",
                "experience_curation",
                "memory_consolidation",
                "tree_evolution",
                "context_compaction",
            ):
                self.assertIn(required, node_names)

            # Verify ALL exposed MCP tool schemas <= 1450 bytes with additionalProperties=False
            from harness_external_agents.tool_bridge import HostToolServer

            room_chat = self._make_room_chat(life, "lounge")
            fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
            for label, cid in (("main", MAIN), ("lounge", room_chat)):
                sess = life._session(cid)
                srv = HostToolServer(sess._host_tools(fake_run), max_tool_schema_bytes=None)
                try:
                    for desc in srv.list_descriptors():
                        raw_bytes = len(json.dumps(desc, ensure_ascii=False).encode("utf-8"))
                        self.assertLessEqual(raw_bytes, 1450, f"{label}:{desc['name']} exceeded 1450 B ({raw_bytes} B)")
                        self.assertIs(
                            desc["inputSchema"].get("additionalProperties"),
                            False,
                            f"{label}:{desc['name']} missing additionalProperties=False",
                        )
                finally:
                    srv.close()
        finally:
            life.close()

    def test_10_shutdown_boundary_subwindow_completion_delivers_child_done_on_boot(self) -> None:
        """If a sub-window finishes right during `close()` after `closing.set()`, next boot
        still delivers `chat.child_done` once via `delegated_completed_unnotified`."""
        started_ev = threading.Event()
        release_ev = threading.Event()

        def finish_during_close(_system, _messages, **_kw):
            started_ev.set()
            release_ev.wait(timeout=5.0)
            return "Finished right during shutdown window."

        ident1, life1 = self._make_life("shutbound", chat_model=_ScriptedChat(finish_during_close))
        try:
            opened = life1.chat_action(
                MAIN,
                {
                    "op": "open",
                    "relation": "sub",
                    "title": "Boundary Sub",
                    "prompt": "work",
                    "notify_parent": "on_done",
                },
            )
            child_chat = opened["chat"]
            self.assertTrue(started_ev.wait(timeout=5.0))
            threading.Timer(0.05, release_ev.set).start()
            life1.close()
        except Exception:
            release_ev.set()
            life1.close()
            raise

        ident2 = Identity("shutbound", root=self.agents_root)
        cs2 = CommonsSpace(self.commons_root, clock=self.clock)
        life2 = Life(ident2, model=lambda: _ScriptedChat(), clock=self.clock, commons_space=cs2)
        life2.start()
        try:
            deadline = time.time() + 10.0
            rows = []
            while time.time() < deadline:
                rows = [
                    r for r in life2.chats.read(MAIN)
                    if r.get("event") == "child_chat" and r.get("child") == child_chat and r.get("state") == "done"
                ]
                if rows:
                    break
                time.sleep(0.05)
            self.assertEqual(len(rows), 1, f"Expected 1 child_chat done record on boot, got {rows}")
        finally:
            life2.close()

    def test_11_shared_room_mixed_turn_provenance_fail_closed(self) -> None:
        """Mixed active turns and turns carrying passive peer context must fail closed to `peer`
        unless an explicit host-verified owner `source_message_id` is supplied."""
        ident, life = self._make_life("prov_mixed")
        try:
            room_chat = self._make_room_chat(life, "lounge")
            owner_msg_1 = life.commons_space.post_message(
                "lounge",
                "Owner directive 1.",
                sender_id="owner",
                sender_name="Owner",
                from_owner=True,
            )
            owner_msg_2 = life.commons_space.post_message(
                "lounge",
                "Owner directive 2.",
                sender_id="owner",
                sender_name="Owner",
                from_owner=True,
            )
            peer_msg = life.commons_space.post_message(
                "lounge",
                "Peer suggestion piggybacking on turn.",
                sender_id="opus",
                sender_name="Opus",
                from_owner=False,
            )
            self_msg = life.commons_space.post_message(
                "lounge",
                "My own earlier room note.",
                sender_id=ident.id,
                sender_name=ident.name,
                from_owner=False,
            )

            room_sess = life._session(room_chat)
            room_sess.authority = "other"
            room_sess._job_kind = "wake"

            # 1. Mixed active turn [owner_msg, peer_msg] without source_message_id -> save & propose both peer
            room_sess._current_wake_events = [
                {"kind": "commons.message", "data": {"id": owner_msg_1["id"], "owner": True, "text": owner_msg_1["text"]}},
                {"kind": "commons.message", "data": {"id": peer_msg["id"], "owner": False, "text": peer_msg["text"]}},
            ]
            room_sess.remember("mixed_save_no_id", "Unattributed mixed note", scope="global", op="save")
            self.assertEqual(ident.memory_entry("mixed_save_no_id").get("provenance"), "peer")
            prop_mixed = room_sess.remember("mixed_prop_no_id", "Unattributed mixed proposal", scope="global", op="propose")
            self.assertEqual(prop_mixed.get("provenance"), "peer")

            # 2. Mixed active turn with explicit verified owner source_message_id -> owner_verified
            room_sess.remember(
                "mixed_save_owner_id",
                "Explicit owner directive",
                scope="global",
                op="save",
                source_message_id=owner_msg_1["id"],
            )
            self.assertEqual(ident.memory_entry("mixed_save_owner_id").get("provenance"), "owner_verified")

            # 3. Mixed active turn with peer source_message_id -> peer
            room_sess.remember(
                "mixed_save_peer_id",
                "Explicit peer note",
                scope="global",
                op="save",
                source_message_id=peer_msg["id"],
            )
            self.assertEqual(ident.memory_entry("mixed_save_peer_id").get("provenance"), "peer")

            # 4. Turn with passive_context peer message + active owner message
            room_sess._current_wake_events = [
                {
                    "kind": "commons.message",
                    "own": False,
                    "data": {"id": peer_msg["id"], "owner": False, "passive_context": True, "text": peer_msg["text"]},
                },
                {
                    "kind": "commons.message",
                    "own": False,
                    "data": {"id": owner_msg_1["id"], "owner": True, "text": owner_msg_1["text"]},
                },
            ]
            room_sess.remember("passive_peer_no_id", "Could be from passive peer", scope="global", op="save")
            self.assertEqual(ident.memory_entry("passive_peer_no_id").get("provenance"), "peer")
            room_sess.remember(
                "passive_peer_owner_id",
                "Verified owner amidst passive peer",
                scope="global",
                op="save",
                source_message_id=owner_msg_1["id"],
            )
            self.assertEqual(ident.memory_entry("passive_peer_owner_id").get("provenance"), "owner_verified")

            # 5. Pure owner active turns: single, multi, and with own passive_context -> owner_verified
            room_sess._current_wake_events = [
                {"kind": "commons.message", "data": {"id": owner_msg_1["id"], "owner": True, "text": owner_msg_1["text"]}},
            ]
            room_sess.remember("pure_owner_single", "Single owner", scope="global")
            self.assertEqual(ident.memory_entry("pure_owner_single").get("provenance"), "owner_verified")

            room_sess._current_wake_events = [
                {"kind": "commons.message", "data": {"id": owner_msg_1["id"], "owner": True, "text": owner_msg_1["text"]}},
                {"kind": "commons.message", "data": {"id": owner_msg_2["id"], "owner": True, "text": owner_msg_2["text"]}},
            ]
            room_sess.remember("pure_owner_multi", "Multiple owner messages", scope="global")
            self.assertEqual(ident.memory_entry("pure_owner_multi").get("provenance"), "owner_verified")

            room_sess._current_wake_events = [
                {
                    "kind": "commons.message",
                    "own": True,
                    "data": {"id": self_msg["id"], "owner": False, "passive_context": True, "text": self_msg["text"]},
                },
                {
                    "kind": "commons.message",
                    "own": False,
                    "data": {"id": owner_msg_1["id"], "owner": True, "text": owner_msg_1["text"]},
                },
            ]
            room_sess.remember("pure_owner_with_self_passive", "Owner with self passive history", scope="global")
            self.assertEqual(ident.memory_entry("pure_owner_with_self_passive").get("provenance"), "owner_verified")

            # 6. Empty events or passive-only owner message (no active trigger) without id -> peer
            room_sess._current_wake_events = []
            room_sess.remember("empty_events_no_id", "Empty turn", scope="global")
            self.assertEqual(ident.memory_entry("empty_events_no_id").get("provenance"), "peer")

            room_sess._current_wake_events = [
                {
                    "kind": "commons.message",
                    "data": {"id": owner_msg_1["id"], "owner": True, "passive_context": True, "text": owner_msg_1["text"]},
                },
            ]
            room_sess.remember("passive_only_owner_no_id", "Passive-only owner turn", scope="global")
            self.assertEqual(ident.memory_entry("passive_only_owner_no_id").get("provenance"), "peer")
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
