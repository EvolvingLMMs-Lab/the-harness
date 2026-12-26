"""Offline regression tests for Issue #863:
1. WorkerSpace._observe() catching and translating worker/episode errors instead of
   dropping the reply and hanging until timeout.
2. SpaceEnvironment cooperative waits with Entry.cancel() and PyThreadState_SetAsyncExc.
"""

import threading
import time
import types
import unittest
from urllib.error import URLError

import helpers  # noqa: F401
from harness.core.contracts import Observation
from harness.runtime.execution.entries import Cancelled, Tree
from harness.runtime.reactive.rules import _raise_in
from harness.space.environment import ActionFailed, OBSERVE_TIMEOUT_SECONDS, SpaceEnvironment


class _StubEnv:
    def __init__(self, *, state_error=None, observe_error=None, reset_error=None, block_event=None):
        self.state_error = state_error
        self.observe_error = observe_error
        self.reset_error = reset_error
        self.block_event = block_event
        self.entered_block = threading.Event()

    def describe(self):
        return {
            "protocol_version": 1,
            "name": "stub",
            "kind": "workspace",
            "tools": [],
            "methods": ["profile", "state", "observe", "ping", "slow"],
        }

    def reset(self, task, seed):
        if self.reset_error is not None:
            raise self.reset_error
        return Observation("ep-1", 0, "ok", {"step": 0}, {})

    def call(self, name, **arguments):
        if name == "profile":
            return {"name": "stub", "kind": "workspace", "episode_id": "ep-1"}
        if name == "state":
            if self.block_event is not None:
                self.entered_block.set()
                self.block_event.wait(10.0)
            if self.state_error is not None:
                raise self.state_error
            return {"step": 0, "ended": False}
        if name == "observe":
            if self.block_event is not None:
                self.entered_block.set()
                self.block_event.wait(10.0)
            if self.observe_error is not None:
                raise self.observe_error
            return {"state": {"step": 0, "ended": False}, "images": {}}
        if name == "slow":
            if self.block_event is not None:
                self.entered_block.set()
                self.block_event.wait(10.0)
            return {"ok": True}
        if name == "ping":
            raise RuntimeError("boom in ping")
        raise ValueError(f"unknown {name}")


class WorkerSpaceObserveErrorTests(unittest.TestCase):
    def test_state_runtime_error_fails_fast_instead_of_timing_out(self):
        env = SpaceEnvironment.local(_StubEnv(state_error=RuntimeError("boom in state")), timeout=5.0)
        try:
            t0 = time.monotonic()
            with self.assertRaises(ActionFailed) as caught:
                env.call("state")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0, f"expected fast failure, took {elapsed:.2f}s")
            self.assertEqual(caught.exception.outcome.reason.code, "harness.error")
            self.assertIn("boom in state", str(caught.exception))
        finally:
            env.close()

    def test_observe_runtime_error_fails_fast(self):
        env = SpaceEnvironment.local(_StubEnv(observe_error=RuntimeError("boom in observe")), timeout=5.0)
        try:
            t0 = time.monotonic()
            with self.assertRaises(ActionFailed) as caught:
                env.call("observe", episode_id="ep-1")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0, f"expected fast failure, took {elapsed:.2f}s")
            self.assertEqual(caught.exception.outcome.reason.code, "harness.error")
            self.assertIn("boom in observe", str(caught.exception))
        finally:
            env.close()

    def test_observe_preserves_judged_error_codes(self):
        cases = [
            (PermissionError("denied"), "forbidden"),
            (ValueError("bad arg"), "harness.rejected"),
            (URLError("connection refused"), "harness.worker_unreachable"),
        ]
        for error, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                env = SpaceEnvironment.local(_StubEnv(state_error=error), timeout=5.0)
                try:
                    t0 = time.monotonic()
                    with self.assertRaises(ActionFailed) as caught:
                        env.call("state")
                    self.assertLess(time.monotonic() - t0, 2.0)
                    self.assertEqual(caught.exception.outcome.reason.code, expected_code)
                finally:
                    env.close()

    def test_observe_reset_error_fails_fast(self):
        env = SpaceEnvironment.local(_StubEnv(reset_error=RuntimeError("reset boom")), timeout=5.0)
        try:
            t0 = time.monotonic()
            with self.assertRaises(ActionFailed) as caught:
                env.call("state")
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertEqual(caught.exception.outcome.reason.code, "harness.error")
            self.assertIn("reset boom", str(caught.exception))
        finally:
            env.close()


class SpaceEnvironmentCooperativeCancelTests(unittest.TestCase):
    def test_entry_cancel_interrupts_blocked_state_within_grace_window(self):
        release = threading.Event()
        stub = _StubEnv(block_event=release)
        env = SpaceEnvironment.local(stub, timeout=10.0)
        tree = Tree(types.SimpleNamespace(_ticker=types.SimpleNamespace(channels=())))
        try:
            entry = tree.spawn(lambda: env.call("state"), name="blocked-state")
            self.assertTrue(stub.entered_block.wait(3.0), "worker did not enter blocked state")

            t0 = time.monotonic()
            state = entry.cancel(timeout=2.0)
            elapsed = time.monotonic() - t0

            self.assertEqual(state["status"], "cancelled")
            self.assertFalse(entry.running)
            self.assertFalse(entry.thread.is_alive())
            self.assertLess(elapsed, 1.5, f"entry.cancel took {elapsed:.2f}s instead of exiting promptly")
        finally:
            release.set()
            env.close()

    def test_entry_cancel_interrupts_blocked_act_and_attempt(self):
        for mode in ("act", "attempt"):
            with self.subTest(mode=mode):
                release = threading.Event()
                stub = _StubEnv(block_event=release)
                env = SpaceEnvironment.local(stub, timeout=10.0)
                tree = Tree(types.SimpleNamespace(_ticker=types.SimpleNamespace(channels=())))
                try:
                    if mode == "act":
                        fn = lambda: env.call("slow")  # noqa: E731
                    else:
                        fn = lambda: env.attempt("workspace.slow", timeout=10.0)  # noqa: E731
                    entry = tree.spawn(fn, name=f"blocked-{mode}")
                    self.assertTrue(stub.entered_block.wait(3.0), f"worker did not enter blocked {mode}")

                    t0 = time.monotonic()
                    state = entry.cancel(timeout=2.0)
                    elapsed = time.monotonic() - t0

                    self.assertEqual(state["status"], "cancelled")
                    self.assertFalse(entry.running)
                    self.assertFalse(entry.thread.is_alive())
                    self.assertLess(elapsed, 1.5)
                    self.assertEqual(env._waiting, {})
                finally:
                    release.set()
                    env.close()

    def test_async_exception_interrupts_blocked_state_without_entry(self):
        release = threading.Event()
        stub = _StubEnv(block_event=release)
        env = SpaceEnvironment.local(stub, timeout=10.0)
        outcome = {}

        def worker():
            t0 = time.monotonic()
            try:
                env.call("state")
            except BaseException as exc:
                outcome["exc"] = exc
                outcome["elapsed"] = time.monotonic() - t0

        try:
            t = threading.Thread(target=worker, daemon=True)
            t.start()
            self.assertTrue(stub.entered_block.wait(3.0), "worker did not enter blocked state")

            t_cancel = time.monotonic()
            _raise_in(t.ident, Cancelled)
            t.join(timeout=2.0)
            elapsed_since_cancel = time.monotonic() - t_cancel

            self.assertFalse(t.is_alive(), "thread stayed blocked after _raise_in(Cancelled)")
            self.assertIsInstance(outcome.get("exc"), Cancelled)
            self.assertLess(elapsed_since_cancel, 1.5)
        finally:
            release.set()
            env.close()

    def test_observe_timeout_is_bounded_and_respects_smaller_timeout(self):
        env_default = SpaceEnvironment.local(_StubEnv(), timeout=600.0)
        env_short = SpaceEnvironment.local(_StubEnv(), timeout=2.5)
        try:
            self.assertEqual(env_default._observe_timeout(), OBSERVE_TIMEOUT_SECONDS)
            self.assertEqual(env_short._observe_timeout(), 2.5)
            env_default.observe_timeout = 12.0
            self.assertEqual(env_default._observe_timeout(), 12.0)
        finally:
            env_default.close()
            env_short.close()

    def test_precancelled_entry_does_not_dispatch_rpc(self):
        calls = []

        class _RecordingStub(_StubEnv):
            def call(self, name, **arguments):
                calls.append(name)
                return super().call(name, **arguments)

        env = SpaceEnvironment.local(_RecordingStub(), timeout=5.0)
        tree = Tree(types.SimpleNamespace(_ticker=types.SimpleNamespace(channels=())))
        ready = threading.Event()
        proceed = threading.Event()
        outcomes = {}

        def run():
            ready.set()
            proceed.wait(3.0)
            try:
                env.call("slow")
            except Cancelled as exc:
                outcomes["act"] = exc
            try:
                env.attempt("workspace.slow", timeout=5.0)
            except Cancelled as exc:
                outcomes["attempt"] = exc

        try:
            entry = tree.spawn(run, name="precancelled")
            self.assertTrue(ready.wait(3.0))
            entry._cancel.set()
            proceed.set()
            entry.thread.join(timeout=3.0)
            self.assertFalse(entry.thread.is_alive())
            self.assertIsInstance(outcomes.get("act"), Cancelled)
            self.assertIsInstance(outcomes.get("attempt"), Cancelled)
            self.assertNotIn("slow", calls)
            self.assertEqual(env._waiting, {})
        finally:
            env.close()


if __name__ == "__main__":
    unittest.main()
