"""Regression and contract tests for fast turn stop/interrupt responsiveness and SSOT stopping state."""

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
from harness.runtime.execution.kernel import Kernel, KernelDied
from harness.runtime.execution.noenv import NoEnvironment
from harness.runtime.task.run import TaskRun
from harness.runtime.decision.model import ChatReply


class _FakeKernel:
    """Deterministic kernel double simulating a long-blocking `start(..., grace)`."""

    def __init__(self, *, hang_on_cancel: bool = False):
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel_called = threading.Event()
        self.kill_called = threading.Event()
        self.hang_on_cancel = hang_on_cancel
        self.killed = False
        self.process = SimpleNamespace(poll=lambda: 1 if self.killed else None)

    def start(self, code, grace, timeout=None, *, name=None, announce=None):
        if announce is not None:
            announce(1)
        self.started.set()
        self.release.wait(timeout=max(0.1, float(grace)))
        if self.killed:
            raise KernelDied("kernel force-killed")
        return {"status": "running", "unit": "u-1", "cell": 1}

    def cancel(self, unit=None):
        self.cancel_called.set()
        if not self.hang_on_cancel:
            self.release.set()

    def kill(self):
        self.killed = True
        self.kill_called.set()
        self.release.set()

    def close(self):
        self.release.set()

    def load_library(self, *args, **kwargs):
        return {"status": "ok"}


class _ScriptedChat:
    """Minimal ChatModel-compatible object returning scripted replies."""

    model = "fake"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    def complete(self, system, messages, **kwargs):
        self.calls += 1
        item = self._replies.pop(0) if self._replies else ChatReply("done")
        return item() if callable(item) else item


class StopInterruptResponsivenessTests(unittest.TestCase):
    def test_kernel_cancel_wakes_grace_wait_immediately(self):
        """Real Kernel subprocess: op=cancel wakes waiting['done'].wait(grace) instead of waiting full grace."""
        kernel = Kernel(
            "harness.runtime.execution.noenv:NoSession",
            {"episode_id": "ep-1", "skills": [], "isolation": False},
        )
        try:
            t0 = time.monotonic()
            timer = threading.Timer(0.15, kernel.cancel)
            timer.start()
            try:
                result = kernel.start("import time\ntime.sleep(10)", grace=6.0, timeout=15.0)
            finally:
                timer.cancel()
            elapsed = time.monotonic() - t0
            # Before the fix, `kernel.start` blocked for the full 6.0s grace period.
            self.assertLess(elapsed, 2.5, f"kernel.start blocked too long after cancel(): {elapsed:.2f}s")
            self.assertIn(result["status"], ("running", "cancelled"))
        finally:
            kernel.close()

    def test_taskrun_cancel_immediately_cancels_kernel_and_force_handles_kernel_died(self):
        """TaskRun.cancel() invokes kernel.cancel() immediately; cancel(force=True) maps KernelDied to interrupted."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            from harness.sdk import TaskConfig
            cfg = TaskConfig(
                path=run_dir / "chat.toml",
                task="free",
                seeds=[0],
                embodiment="none",
                system_prompt="test",
                base_prompt="test",
                main={"model": "fake"},
                verifier={},
                runtime={
                    "turn_grace_seconds": 6.0,
                    "lazy_kernel": True,
                    "purpose": "optional",
                    "reflex_method": "optional",
                    "verifier": False,
                    "isolation": False,
                    "skills": [],
                },
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=10,
                max_wall_seconds=60.0,
            )
            # Case 1: graceful cancel while blocked in kernel.start(grace=6.0)
            fk = _FakeKernel(hang_on_cancel=False)
            chat = _ScriptedChat([
                ChatReply("<python>\nimport time; time.sleep(10)\n</python>"),
            ])
            done_evt = threading.Event()
            outcomes = []
            run = TaskRun(cfg, 0, run_dir, chat=chat, environment=NoEnvironment(), interactive=True, instruction="")
            run._ensure_kernel = lambda: run.kernel
            run.on_turn_done = lambda reason, res: (outcomes.append(reason), done_evt.set())
            t = threading.Thread(target=run.run, daemon=True)
            t.start()
            try:
                deadline = time.monotonic() + 5.0
                while run.status != "IDLE" and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(run.status, "IDLE")
                run.kernel = fk

                run.send_message("run slow command")
                self.assertTrue(fk.started.wait(timeout=5.0), f"kernel.start was not reached (outcomes={outcomes}, summary={run.summary})")
                t0 = time.monotonic()
                run.cancel()
                self.assertTrue(fk.cancel_called.wait(timeout=1.0), "TaskRun.cancel must call kernel.cancel() immediately")
                self.assertTrue(done_evt.wait(timeout=2.0), "turn did not settle after cancel")
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.5, f"graceful cancel waited for grace window: {elapsed:.2f}s")
                self.assertEqual(outcomes[-1], "interrupted", f"summary={run.summary}")

                # Case 2: force=True kills a wedged kernel and maps KernelDied cleanly to interrupted (not error)
                fk2 = _FakeKernel(hang_on_cancel=True)
                run.kernel = fk2
                chat._replies = [
                    ChatReply("<python>\nhang()\n</python>"),
                ]
                done_evt.clear()
                run.send_message("run wedged command")
                self.assertTrue(fk2.started.wait(timeout=5.0))
                run.cancel(force=False)
                self.assertTrue(fk2.cancel_called.wait(timeout=1.0))
                self.assertFalse(done_evt.wait(timeout=0.15), "wedged kernel should still be holding before force")

                t1 = time.monotonic()
                run.cancel(force=True)
                self.assertTrue(fk2.kill_called.wait(timeout=1.0), "cancel(force=True) must kill wedged kernel")
                self.assertTrue(done_evt.wait(timeout=2.0), "turn did not settle after force cancel")
                self.assertLess(time.monotonic() - t1, 1.5)
                self.assertEqual(outcomes[-1], "interrupted", f"summary={run.summary}")
                self.assertIsNone(run.kernel, "killed kernel reference must be cleared for clean recovery")
            finally:
                run.close()
                t.join(timeout=3.0)

if __name__ == "__main__":
    unittest.main()
