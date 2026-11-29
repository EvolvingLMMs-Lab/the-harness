"""Regression tests verifying removal of arbitrary hardcoded limits in interactive workflows:
- limits.max_steps / limits.max_minutes / approvals.timeout_minutes default to 0 (unlimited)
- TaskRun and delegation honor 0 as unlimited model calls and wall time
- WorkerPool defaults to unlimited workspaces (0)
- Approvals with timeout=0 wait indefinitely without auto-expiring
- Terminal _prune never kills live idle user terminals while still reaping exited ones
- Attachment/image byte limits share one SSOT constant
"""

import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

from harness import settings as core_settings
from harness.host.workers import LIMITS as WORKER_LIMITS, WorkerPool
from harness.runtime.task import delegation
from harness.runtime.task.run import TaskRun
from harness_agent import approvals as agent_approvals, chats, session
from harness_app import terminal as app_terminal


class FirstPrinciplesLimitsTests(unittest.TestCase):
    def test_interactive_defaults_are_unbounded_zero(self):
        defaults = core_settings.defaults()
        self.assertEqual(defaults["limits"]["max_steps"], 0)
        self.assertEqual(defaults["limits"]["max_minutes"], 0)
        self.assertEqual(defaults["approvals"]["timeout_minutes"], 0)
        self.assertGreaterEqual(defaults["limits"]["agent_depth"], 2)
        self.assertGreaterEqual(defaults["instructions"]["max_bytes"], 65536)
        self.assertEqual(WORKER_LIMITS["workspaces"], 0)

    def test_worker_pool_default_unlimited_allows_more_than_four_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = WorkerPool(Path(tmp), launch=lambda worker, log: setattr(worker, "endpoint", f"http://127.0.0.1/{worker.id}"))
            pool._stop = lambda worker: None
            acquired = [pool.acquire(f"run-{i}", "browser") for i in range(6)]
            self.assertEqual(len(acquired), 6)
            self.assertEqual(len(pool.held()), 6)
            for i in range(6):
                pool.release(f"run-{i}")

    def test_task_run_and_delegation_honor_unlimited_zero_budget(self):
        fake = SimpleNamespace(
            config=SimpleNamespace(max_model_calls=0, max_wall_seconds=0, max_cost_usd=None, runtime={}),
            _iterations=150,
            _turn_began=time.perf_counter() - 7200,
            _waited=0.0,
            summary={"cost_usd": 0.0},
            agents_usage={"cost_usd": 0.0},
        )
        fake.seconds_left = lambda: TaskRun.seconds_left(fake)
        self.assertTrue(math.isinf(TaskRun.seconds_left(fake)))
        self.assertEqual(TaskRun._cell_timeout(fake), 3600.0)
        self.assertTrue(TaskRun._within_budget(fake))

        rem = delegation.left(fake)
        self.assertIsNone(rem["calls"])
        self.assertTrue(math.isinf(rem["seconds"]))

        agents = delegation.Agents(place=SimpleNamespace(kinds=("project",), why_not=""), max_depth=2)
        child_budget = agents._budget(fake, {})
        self.assertEqual(child_budget["calls"], 0)
        self.assertEqual(child_budget["seconds"], 0.0)
        bounded = agents._budget(fake, {"calls": 10, "seconds": 30})
        self.assertEqual(bounded["calls"], 10)
        self.assertEqual(bounded["seconds"], 30.0)

    def test_approvals_zero_timeout_never_auto_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock = [1000.0]
            life = SimpleNamespace(
                identity=SimpleNamespace(id="test", directory=Path(tmp), name="test"),
                clock=lambda: clock[0],
                chats=SimpleNamespace(record=lambda *a, **kw: None),
                stopping=lambda chat: None,
                closing=threading.Event(),
                tell=lambda *a, **kw: None,
                channels=None,
                places={},
            )
            approvals = agent_approvals.Approvals(life)
            result = {}

            def worker():
                result["ans"] = approvals.ask("main", "Run build", verb="run", timeout=0)

            t = threading.Thread(target=worker)
            t.start()
            # Wait until request is registered, advance clock by 5 hours: must stay waiting!
            deadline = time.time() + 3.0
            while not approvals.pending() and time.time() < deadline:
                time.sleep(0.02)
            pending = approvals.pending()
            self.assertEqual(len(pending), 1)
            self.assertIsNone(pending[0]["expires"])
            clock[0] += 18000.0
            time.sleep(0.15)
            self.assertEqual(len(approvals.pending()), 1)
            approvals.answer(pending[0]["code"], True)
            t.join(timeout=3.0)
            self.assertEqual(result["ans"][0], "approved")

    def test_terminal_prune_keeps_live_idle_sessions_and_reaps_exited(self):
        class FakeTerm:
            def __init__(self, sid, alive, touched):
                self.id = sid
                self.alive = alive
                self.touched = touched
                self.closed = False

            def close(self):
                self.closed = True

        live_idle = FakeTerm("live-1", alive=True, touched=time.time() - 7200)
        dead_old = FakeTerm("dead-1", alive=False, touched=time.time() - 120)
        with app_terminal._LOCK:
            saved = dict(app_terminal._SESSIONS)
            app_terminal._SESSIONS.clear()
            app_terminal._SESSIONS["live-1"] = live_idle
            app_terminal._SESSIONS["dead-1"] = dead_old
            try:
                app_terminal._prune()
                self.assertIn("live-1", app_terminal._SESSIONS)
                self.assertFalse(live_idle.closed)
                self.assertNotIn("dead-1", app_terminal._SESSIONS)
                self.assertTrue(dead_old.closed)
            finally:
                app_terminal._SESSIONS.clear()
                app_terminal._SESSIONS.update(saved)

    def test_attachment_and_image_size_cap_share_ssot(self):
        self.assertEqual(session.IMAGE_BYTES, chats.ATTACHMENT_BYTES)


if __name__ == "__main__":
    unittest.main()
