"""Fail-before / pass-after regression tests for atomic Life.stop() and zero ghost interruption."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
for rel in ("src", "packages/agent", "packages/external-agents", "packages/workspace", "tests"):
    p = str(ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

import helpers  # noqa: F401
from harness.tui import agent as tui_agent
from harness_agent.runtime.life import Identity, Job, Life
from harness_agent.runtime.session import Interrupted


class AtomicStopAndInterruptionTests(unittest.TestCase):
    def test_stop_atomically_purges_queued_wakes_and_releases_review_accounting_while_preserving_owner_messages(self):
        """Life.stop() cancels current job AND purges queued wake/review/dream jobs while keeping queued owner jobs."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-atomic-stop-purge", root=Path(tmp))
            life = Life(identity)
            try:
                interrupts = []
                running_job = Job("owner", "main", text="running turn", queued=life.clock())
                fake_session = SimpleNamespace(
                    job=running_job,
                    stopping=None,
                    interrupt=lambda why, force=False: (
                        setattr(fake_session, "stopping", why),
                        interrupts.append((why, force)),
                    ),
                )
                wake_job = Job("wake", "main", why=["folder.changed"], whose="own", queued=life.clock())
                review_job = Job(
                    "wake",
                    "main",
                    why=["quiet learning review"],
                    whose="own",
                    node="quiet_review",
                    review_only=True,
                )
                dream_job = Job(
                    "wake",
                    "main",
                    why=["quiet dreaming consolidation"],
                    whose="own",
                    node="dreaming",
                    review_only=True,
                    dream_only=True,
                )
                owner_queued = Job("owner", "main", text="follow up from owner", queued=life.clock())

                with life.learning._lock:
                    life.learning._reviewing += 2
                with life._lock:
                    life._queued[wake_job.id] = wake_job.to_dict()
                    life._queued[owner_queued.id] = owner_queued.to_dict()
                with life._ready:
                    life.current["main"] = running_job
                    life.busy.add("main")
                    life.sessions["main"] = fake_session
                    life.queues["main"] = [wake_job, review_job, owner_queued, dream_job]

                res = life.stop("main", hold=True)
                self.assertEqual(res, {"stopped": True, "queued": 1, "held": True})
                self.assertEqual(interrupts, [("the owner stopped it", False)])

                # Owner queued message stays intact and held; all wake/review/dream jobs are purged.
                with life._ready:
                    remaining = list(life.queues.get("main") or ())
                self.assertEqual(remaining, [owner_queued])
                self.assertIsNone(owner_queued.stopped)
                self.assertFalse(owner_queued.done.is_set())
                self.assertIn(owner_queued.id, life._queued)

                for qjob, expect_review in ((wake_job, False), (review_job, True), (dream_job, True)):
                    self.assertEqual(qjob.stopped, "the owner stopped it")
                    self.assertTrue(qjob.done.is_set())
                    self.assertNotIn(qjob.id, life._queued)
                    expected = {"interrupted": "the owner stopped it", "chat": "main"}
                    if expect_review:
                        expected["review_only"] = True
                    self.assertEqual(qjob.result, expected)

                self.assertEqual(life.learning._reviewing, 0, "purged review/dream wakes must release _reviewing")
            finally:
                life.close()

    def test_stop_during_race_window_without_current_job_purges_queued_wake_and_returns_stopped_true(self):
        """When current[chat] is None but a queued wake waits, stop() purges it, notifies SSE, and returns stopped=True."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-atomic-stop-race", root=Path(tmp))
            life = Life(identity)
            try:
                review_job = Job(
                    "wake",
                    "main",
                    why=["quiet learning review"],
                    whose="own",
                    node="quiet_review",
                    review_only=True,
                )
                with life.learning._lock:
                    life.learning._reviewing += 1
                with life._ready:
                    life.queues["main"] = [review_job]

                woke = threading.Event()
                seen_before = life.chats.wait_change(0, timeout=0.0)

                def waiter():
                    after = life.chats.wait_change(seen_before, timeout=3.0)
                    if after != seen_before:
                        woke.set()

                wt = threading.Thread(target=waiter, daemon=True)
                wt.start()
                time.sleep(0.05)

                res = life.stop("main")
                self.assertEqual(res, {"stopped": True, "queued": 0, "held": False})
                self.assertTrue(woke.wait(timeout=1.0), "stop() purging queued wake must wake SSE observers")
                self.assertTrue(review_job.done.is_set())
                self.assertEqual(
                    review_job.result,
                    {"interrupted": "the owner stopped it", "chat": "main", "review_only": True},
                )
                self.assertEqual(life.learning._reviewing, 0)
                with life._ready:
                    self.assertEqual(life.queues.get("main"), [])
            finally:
                life.close()

    def test_stopped_turn_does_not_chain_review_chat_quiet_or_route_waiting(self):
        """An interrupted turn must NOT call learning.turn_ended, emit chat_quiet, or re-route pending world events."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-no-zombie-chain", root=Path(tmp))
            life = Life(identity)
            try:
                life.alive = True
                in_turn = threading.Event()
                stopped_evt = threading.Event()

                class _BlockingSession:
                    def __init__(self):
                        self.job = None
                        self.stopping = None
                        self.chat = None
                        self.whose = "owner"
                        self.authority = "owner"

                    def interrupt(self, why="stopped", *, force=False):
                        self.stopping = str(why or "stopped")
                        stopped_evt.set()

                    def turn(self, text, **kwargs):
                        in_turn.set()
                        stopped_evt.wait(timeout=5.0)
                        raise Interrupted(self.stopping or "the owner stopped it")

                fake_session = _BlockingSession()
                life.sessions["main"] = fake_session
                life._session = lambda chat: fake_session
                life._model = lambda chat: SimpleNamespace(model="fake")

                turn_ended_calls = []
                settled_calls = []
                inbox_items = []
                life.learning.turn_ended = lambda *a, **kw: turn_ended_calls.append((a, kw))
                life._emit_turn_settled = lambda *a, **kw: settled_calls.append((a, kw))
                orig_put = life.inbox.put

                def spy_put(item, *a, **kw):
                    inbox_items.append(item)
                    return orig_put(item, *a, **kw)

                life.inbox.put = spy_put

                pending_world_ev = {
                    "scope": "world",
                    "own": False,
                    "kind": "folder.changed",
                    "place": "p1",
                    "data": {"file": "a.py"},
                }
                life.waiting["main"] = [pending_world_ev]

                # Create a 'new' chat too? Test on 'main' and also ensure 'new' chat doesn't emit chat_quiet.
                new_chat = life.chats.new("t1")
                life.sessions[new_chat] = fake_session
                life.waiting[new_chat] = [dict(pending_world_ev)]

                job = Job("owner", new_chat, text="do work", queued=life.clock())
                life._submit(job)
                self.assertTrue(in_turn.wait(timeout=3.0), "turn did not start")

                res = life.stop(new_chat)
                self.assertTrue(res["stopped"])
                self.assertTrue(job.done.wait(timeout=3.0), "interrupted turn did not finish")
                self.assertEqual(job.result, {"interrupted": "the owner stopped it", "chat": new_chat})

                self.assertEqual(turn_ended_calls, [], "interrupted turn must not call learning.turn_ended()")
                self.assertEqual(settled_calls, [], "interrupted turn must not call _emit_turn_settled()")
                self.assertNotIn(("route_waiting", new_chat), inbox_items, "interrupted turn must not re-route waiting")
                self.assertNotIn(("chat_quiet", new_chat), inbox_items, "interrupted turn must not emit chat_quiet")
                self.assertEqual(len(life.waiting.get(new_chat) or ()), 1, "pending world events must stay safely queued")
            finally:
                life.close()

    def test_record_interrupted_marks_silent_zero_output_wake_and_structured_reason_codes(self):
        """Silent zero-output wakes get silent=True + reason_code; visible/partial/owner turns stay non-silent."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-silent-interrupt", root=Path(tmp))
            life = Life(identity)
            try:
                # 1. review_only wake -> silent=True + reason_code='owner_stopped'
                j_rev = Job("wake", "main", why=["quiet learning review"], review_only=True)
                j_rev.started = life.clock()
                life._record_interrupted("main", j_rev, "the owner stopped it")
                rec_rev = [r for r in life.chats.read("main") if r.get("job") == j_rev.id][-1]
                self.assertTrue(rec_rev.get("silent") is True)
                self.assertEqual(rec_rev.get("reason_code"), "owner_stopped")

                # 2. regular wake with only turn_started + woken + read-only inspection -> silent=True
                j_wake_silent = Job("wake", "main", why=["folder.changed"], whose="own")
                j_wake_silent.started = life.clock()
                life.chats.record("main", "turn_started", job=j_wake_silent.id, whose="own")
                life.chats.record("main", "woken", why=["folder.changed"])
                life.chats.record("main", "action", verb="state", args={})
                life.chats.record("main", "outcome", verb="state", end="done")
                life._record_interrupted("main", j_wake_silent, "the owner stopped it")
                rec_ws = [r for r in life.chats.read("main") if r.get("job") == j_wake_silent.id and r.get("event") == "interrupted"][-1]
                self.assertTrue(rec_ws.get("silent") is True)
                self.assertEqual(rec_ws.get("reason_code"), "owner_stopped")

                # 3. regular wake with partial written text -> NOT silent
                j_wake_written = Job("wake", "main", why=["folder.changed"], whose="own")
                j_wake_written.started = life.clock()
                life.chats.record("main", "turn_started", job=j_wake_written.id, whose="own")
                life._record_interrupted("main", j_wake_written, "the owner stopped it", written="Partial draft")
                rec_ww = [r for r in life.chats.read("main") if r.get("job") == j_wake_written.id and r.get("event") == "interrupted"][-1]
                self.assertFalse(rec_ww.get("silent", False))
                self.assertEqual(rec_ww.get("text"), "Partial draft")
                self.assertEqual(rec_ww.get("reason_code"), "owner_stopped")

                # 4. regular wake with visible non-quiet action -> NOT silent
                j_wake_vis = Job("wake", "main", why=["folder.changed"], whose="own")
                j_wake_vis.started = life.clock()
                life.chats.record("main", "turn_started", job=j_wake_vis.id, whose="own")
                life.chats.record("main", "action", verb="write_file", args={"path": "a.txt"})
                life._record_interrupted("main", j_wake_vis, "the owner stopped it")
                rec_wv = [r for r in life.chats.read("main") if r.get("job") == j_wake_vis.id and r.get("event") == "interrupted"][-1]
                self.assertFalse(rec_wv.get("silent", False))
                self.assertEqual(rec_wv.get("reason_code"), "owner_stopped")

                # 5. owner turn with zero output -> NOT silent
                j_owner = Job("owner", "main", text="hi")
                j_owner.started = life.clock()
                life.chats.record("main", "turn_started", job=j_owner.id, whose="owner")
                life._record_interrupted("main", j_owner, "the owner stopped it")
                rec_own = [r for r in life.chats.read("main") if r.get("job") == j_owner.id and r.get("event") == "interrupted"][-1]
                self.assertFalse(rec_own.get("silent", False))
                self.assertEqual(rec_own.get("reason_code"), "owner_stopped")

                # 6. Structured reason_code mapping for host_quit, unexpected_shutdown, reaction_stopped, and custom
                for raw, expected_code in (
                    ("the host quit", "host_quit"),
                    ("interrupted by unexpected shutdown", "unexpected_shutdown"),
                    ("the reaction battery_low stopped it", "reaction_stopped"),
                    ("custom operator abort", None),
                ):
                    j = Job("owner", "main", text="x")
                    life._record_interrupted("main", j, raw)
                    rec = [r for r in life.chats.read("main") if r.get("job") == j.id and r.get("event") == "interrupted"][-1]
                    self.assertEqual(rec.get("reason_code"), expected_code, f"reason={raw!r}")
            finally:
                life.close()


class TuiSilentInterruptedTests(unittest.TestCase):
    def test_tui_omits_silent_interrupted_and_formats_reason_codes(self):
        # Silent zero-output background interruption produces zero lines.
        self.assertEqual(
            tui_agent.lines({
                "event": "interrupted",
                "silent": True,
                "reason": "the owner stopped it",
                "reason_code": "owner_stopped",
            }),
            [],
        )

        # Silent wake + silent interrupted folds completely away in hidden background mode.
        folded = tui_agent.fold_quiet_records(
            [
                {"seq": 1, "event": "woken", "why": ["quiet learning review"]},
                {
                    "seq": 2,
                    "event": "interrupted",
                    "silent": True,
                    "reason": "the owner stopped it",
                    "reason_code": "owner_stopped",
                },
            ],
            mode="hidden",
        )
        self.assertEqual(folded, [])

        # Owner-stopped non-silent record never leaks raw "the owner stopped it".
        owner_hist = tui_agent.lines({
            "event": "interrupted",
            "reason": "the owner stopped it",
            "reason_code": "owner_stopped",
            "history": True,
        })
        self.assertEqual(len(owner_hist), 1)
        self.assertEqual(owner_hist[0][0], "⎿  Interrupted")
        self.assertNotIn("the owner stopped it", owner_hist[0][0])

        # Known structured reason_codes render cleanly.
        host_quit = tui_agent.lines({
            "event": "interrupted",
            "reason": "the host quit",
            "reason_code": "host_quit",
            "history": True,
        })
        self.assertEqual(host_quit[0][0], "⎿  Interrupted (host stopped)")

        unexpected = tui_agent.lines({
            "event": "interrupted",
            "reason": "interrupted by unexpected shutdown",
            "reason_code": "unexpected_shutdown",
            "history": True,
        })
        self.assertEqual(unexpected[0][0], "⎿  Interrupted (unexpected shutdown)")


if __name__ == "__main__":
    unittest.main()
