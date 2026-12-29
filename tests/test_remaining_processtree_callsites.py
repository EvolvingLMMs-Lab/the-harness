"""Offline regression tests for remaining ProcessTree call sites (#829 Phase 2)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.core.procs import ProcessTree, hidden_window_kwargs, pid_alive
from harness.host import login
from harness.services.mcp_stdio import StdioServer
from harness.space.environment import _stop as stop_space_child
from harness_external_agents.acp import Peer
from harness_workspace.worker import Process as WorkspaceProcess


def _wait_for_pid_file(path: Path, timeout: float = 5.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            if text.isdigit():
                return int(text)
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for PID file {path}")


def _wait_pid_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return not pid_alive(pid)


def _write_spawner(script: Path, pid_file: Path, *, exit_after_spawn: bool = False) -> None:
    body = (
        "import subprocess, sys, time\n"
        f"pid_file = {str(pid_file)!r}\n"
        "gc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "open(pid_file, 'w', encoding='utf-8').write(str(gc.pid))\n"
    )
    if not exit_after_spawn:
        body += "time.sleep(60)\n"
    script.write_text(body, encoding="utf-8")


class _DummyEvidence:
    def reserve(self, _count: int) -> None:
        pass

    def record(self, *_args, **_kwargs) -> str:
        return "ref"


class TestRemainingProcessTreeCallsites(unittest.TestCase):
    def test_mcp_stdio_stop_terminates_descendant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "mcp_gc.pid"
            script = root / "mcp_dummy.py"
            _write_spawner(script, pid_file)
            server = StdioServer([sys.executable, str(script)], env={}, log=root / "mcp.log")
            server._start()
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                server.stop()
            self.assertTrue(_wait_pid_dead(gc_pid), f"StdioServer leaked grandchild {gc_pid}")

    def test_acp_peer_close_terminates_descendant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "acp_gc.pid"
            script = root / "acp_dummy.py"
            _write_spawner(script, pid_file)
            peer = Peer([sys.executable, str(script)], cwd=str(root), receive=lambda _m: None, lost=lambda _p: None)
            peer.start()
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                peer.close()
            self.assertTrue(_wait_pid_dead(gc_pid), f"ACP Peer leaked grandchild {gc_pid}")

    def test_workspace_worker_stop_terminates_descendant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "worker_gc.pid"
            script = root / "worker_dummy.py"
            _write_spawner(script, pid_file)
            proc = WorkspaceProcess(
                [sys.executable, str(script)],
                cwd=root,
                environment=dict(os.environ),
                timeout=30.0,
                directory=root,
                evidence=_DummyEvidence(),
                identity={},
                scope="local",
            )
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                proc.stop("cancelled")
                proc.done.wait(timeout=10.0)
            self.assertIsNone(proc.cleanup_error)
            self.assertTrue(_wait_pid_dead(gc_pid), f"Workspace Process leaked grandchild {gc_pid}")

    def test_space_environment_stop_sweeps_orphan_descendant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "env_gc.pid"
            script = root / "env_dummy.py"
            _write_spawner(script, pid_file, exit_after_spawn=True)
            child = subprocess.Popen(
                [sys.executable, str(script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                start_new_session=os.name != "nt",
                **hidden_window_kwargs(),
            )
            tree = ProcessTree(child)
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                stop_space_child(child, tree)
            self.assertTrue(_wait_pid_dead(gc_pid), f"SpaceEnvironment _stop leaked orphan grandchild {gc_pid}")

    def test_host_login_run_sweeps_orphan_descendant_on_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "login_gc.pid"
            script = root / "login_dummy.py"
            _write_spawner(script, pid_file, exit_after_spawn=True)

            real_popen = subprocess.Popen

            def fake_host_popen(_cmd, **kwargs):
                return real_popen([sys.executable, str(script)], **kwargs)

            with (
                mock.patch.dict(os.environ, {"HARNESS_DATA": str(root), "HARNESS_HOME": str(root / "home")}),
                mock.patch("harness.host._reachable", return_value=None),
                mock.patch.object(login.signal, "signal"),
                mock.patch.object(login.subprocess, "Popen", side_effect=fake_host_popen),
            ):
                code = login.run()

            self.assertEqual(code, 0)
            gc_pid = _wait_for_pid_file(pid_file)
            self.assertTrue(_wait_pid_dead(gc_pid), f"host.login.run leaked orphan grandchild {gc_pid}")

    def test_host_login_sigterm_escalates_stubborn_child_and_restores_handler(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            previous_handler = object()
            signal_calls: list[tuple[object, object]] = []
            captured_handler: list[object] = []
            tree_events: list[tuple[str, object]] = []

            def fake_signal(sig, handler):
                signal_calls.append((sig, handler))
                if len(signal_calls) == 1:
                    captured_handler.append(handler)
                    return previous_handler
                return handler

            class _StubbornChild:
                pid = 424242

                def __init__(self):
                    self.wait_calls = 0
                    self.terminated = False

                def wait(self, timeout=None):
                    self.wait_calls += 1
                    if self.wait_calls == 1:
                        captured_handler[0](None, None)
                        raise subprocess.TimeoutExpired("host", timeout)
                    if self.wait_calls == 2:
                        raise subprocess.TimeoutExpired("host", timeout)
                    return -15

                def terminate(self):
                    self.terminated = True

            class _FakeTree:
                def __init__(self, _child):
                    pass

                def terminate(self, *, force=True, grace=0.5):
                    tree_events.append(("terminate", force))

                def close(self):
                    tree_events.append(("close", None))

            child = _StubbornChild()
            with (
                mock.patch.dict(os.environ, {"HARNESS_DATA": str(root), "HARNESS_HOME": str(root / "home")}),
                mock.patch("harness.host._reachable", return_value=None),
                mock.patch("harness.host.read_address", return_value=None),
                mock.patch.object(login.signal, "signal", side_effect=fake_signal),
                mock.patch.object(login.subprocess, "Popen", return_value=child),
                mock.patch.object(login, "ProcessTree", _FakeTree),
            ):
                code = login.run()

            self.assertEqual(code, -15)
            self.assertIn(("terminate", True), tree_events)
            self.assertEqual(tree_events[-1], ("close", None))
            self.assertEqual(signal_calls[-1][1], previous_handler)

    def test_mcp_stdio_concurrent_stop_does_not_race_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            server = StdioServer([sys.executable, "-c", "pass"], env={}, log=root / "mcp.log")
            entered = threading.Event()
            release = threading.Event()
            close_calls = 0

            class _FakeProcess:
                def __init__(self):
                    self.stdin = mock.Mock()
                    self.stdout = mock.Mock()
                    self.terminate_called = False
                    self.kill_called = False

                def poll(self):
                    return None

                def terminate(self):
                    self.terminate_called = True

                def kill(self):
                    self.kill_called = True

            class _BlockingTree:
                def terminate(self, *, force=False, grace=5.0):
                    entered.set()
                    release.wait(timeout=5.0)

                def close(self):
                    nonlocal close_calls
                    close_calls += 1

            fake_proc = _FakeProcess()
            server.process = fake_proc
            server._process_tree = _BlockingTree()

            first = threading.Thread(target=server.stop)
            first.start()
            self.assertTrue(entered.wait(timeout=5.0))

            second = threading.Thread(target=server.stop)
            second.start()
            second.join(timeout=2.0)
            self.assertFalse(second.is_alive(), "concurrent stop() should return immediately without blocking")
            self.assertFalse(fake_proc.terminate_called, "concurrent stop() must not race-kill during grace period")
            self.assertFalse(fake_proc.kill_called)

            release.set()
            first.join(timeout=5.0)
            self.assertFalse(first.is_alive())
            self.assertEqual(close_calls, 1)

    def test_tree_close_runs_when_terminate_raises(self):
        class _RaisingTree:
            def __init__(self):
                self.closed = False

            def terminate(self, *, force=True, grace=0.5):
                raise OSError("simulated terminate failure")

            def close(self):
                self.closed = True

        # 1) SpaceEnvironment._stop
        env_tree = _RaisingTree()
        fake_env_child = mock.Mock()
        fake_env_child.wait.return_value = 0
        with self.assertRaisesRegex(OSError, "simulated terminate failure"):
            stop_space_child(fake_env_child, env_tree)
        self.assertTrue(env_tree.closed, "SpaceEnvironment._stop leaked tree handle")
        fake_env_child.stdout.close.assert_called_once()

        # 2) ACP Peer.close
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            peer = Peer([sys.executable, "-c", "import time; time.sleep(60)"], cwd=str(root),
                        receive=lambda _m: None, lost=lambda _p: None)
            real_tree = peer._process_tree
            acp_tree = _RaisingTree()
            peer._process_tree = acp_tree
            try:
                with self.assertRaisesRegex(OSError, "simulated terminate failure"):
                    peer.close()
                self.assertTrue(acp_tree.closed, "ACP Peer.close leaked tree handle")
            finally:
                real_tree.terminate(force=True)
                real_tree.close()
                if peer.process.stdin:
                    peer.process.stdin.close()
                if peer.process.stdout:
                    peer.process.stdout.close()

        # 3) Workspace Process._kill_group
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = WorkspaceProcess(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                cwd=root,
                environment=dict(os.environ),
                timeout=30.0,
                directory=root,
                evidence=_DummyEvidence(),
                identity={},
                scope="local",
            )
            real_tree = proc._process_tree
            worker_tree = _RaisingTree()
            with proc.lock:
                proc._process_tree = worker_tree
            try:
                proc._kill_group()
                self.assertTrue(worker_tree.closed, "Workspace Process._kill_group leaked tree handle")
                self.assertIn("simulated terminate failure", proc.cleanup_error or "")
            finally:
                with proc.lock:
                    proc._process_tree = real_tree
                proc.stop("cancelled")
                proc.done.wait(timeout=10.0)


if __name__ == "__main__":
    unittest.main()
