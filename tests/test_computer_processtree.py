"""Offline regression tests for packages/computer ProcessTree consolidation (#829 Phase 2)."""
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

COMPUTER_ROOT = Path(__file__).resolve().parents[1] / "packages" / "computer"
if str(COMPUTER_ROOT) not in sys.path:
    sys.path.insert(0, str(COMPUTER_ROOT))

from harness_computer.desktop import vm  # noqa: E402
from harness_computer.workspaces import Chrome, _stop_process  # noqa: E402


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


class TestComputerProcessTree(unittest.TestCase):
    def test_chrome_stop_terminates_descendant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "chrome_gc.pid"
            script = root / "chrome_dummy.py"
            _write_spawner(script, pid_file)
            proc = subprocess.Popen(
                [sys.executable, str(script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                start_new_session=os.name != "nt",
                **hidden_window_kwargs(),
            )
            chrome = Chrome(proc, "http://127.0.0.1:0", process_tree=ProcessTree(proc))
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                chrome.stop(seconds=0.2)
            self.assertTrue(_wait_pid_dead(gc_pid), f"Chrome.stop leaked grandchild {gc_pid}")
            self.assertTrue(proc.stdout.closed)

    def test_stop_process_sweeps_orphan_descendant_after_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "worker_gc.pid"
            script = root / "worker_dummy.py"
            _write_spawner(script, pid_file, exit_after_spawn=True)
            proc = subprocess.Popen(
                [sys.executable, str(script)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                start_new_session=os.name != "nt",
                **hidden_window_kwargs(),
            )
            tree = ProcessTree(proc)
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                proc.wait(timeout=5.0)
                self.assertTrue(pid_alive(gc_pid))
            finally:
                _stop_process(proc, seconds=1.0, tree=tree)
            self.assertTrue(_wait_pid_dead(gc_pid), f"_stop_process leaked orphan grandchild {gc_pid}")

    def test_vm_close_terminates_guard_descendant_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pid_file = root / "guard_gc.pid"
            script = root / "guard_dummy.py"
            _write_spawner(script, pid_file)
            guard = subprocess.Popen(
                [sys.executable, str(script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                start_new_session=os.name != "nt",
                **hidden_window_kwargs(),
            )
            machine = vm.VM(directory=root)
            machine._guard = guard
            machine._guard_tree = ProcessTree(guard)
            try:
                gc_pid = _wait_for_pid_file(pid_file)
                self.assertTrue(pid_alive(gc_pid))
                real_wait = guard.wait
                timed_out_once = False

                def _timeout_first_wait(timeout=None):
                    nonlocal timed_out_once
                    if not timed_out_once and timeout == 30:
                        timed_out_once = True
                        raise subprocess.TimeoutExpired("guard", 30)
                    return real_wait(timeout=timeout)

                with mock.patch.object(guard, "wait", side_effect=_timeout_first_wait):
                    machine.close()
            finally:
                if guard.poll() is None:
                    guard.kill()
                    guard.wait(timeout=5.0)
            self.assertTrue(_wait_pid_dead(gc_pid), f"VM.close leaked guard grandchild {gc_pid}")
            self.assertTrue(guard.stdout.closed)

    def test_end_qemu_graceful_quit_and_timeout_escalation(self):
        events: list[tuple[str, object]] = []

        class _FakeControl(vm.QMP):
            def __init__(self):
                pass

            def call(self, command, **_args):
                events.append(("qmp", command))
                return {}

            def close(self):
                events.append(("qmp_close", None))

        class _FakeTree(ProcessTree):
            def __init__(self):
                pass

            def __del__(self):
                pass

            def terminate(self, *, force=True, grace=0.5):
                events.append(("terminate", force))

            def close(self):
                events.append(("close", None))

        # 1) Graceful exit: QMP quit + wait(10) before ProcessTree sweep/close
        fake_proc = mock.Mock(spec=subprocess.Popen)
        fake_proc.wait.return_value = 0
        vm._end_qemu([_FakeControl(), fake_proc, _FakeTree()])
        self.assertEqual(
            events,
            [("qmp", "quit"), ("qmp_close", None), ("terminate", False), ("close", None)],
        )

        # 2) Timeout: escalates to force=True, then still closes handle without a duplicate terminate
        events.clear()
        fake_proc.wait.side_effect = subprocess.TimeoutExpired("qemu", 10)
        vm._end_qemu([_FakeControl(), fake_proc, _FakeTree()])
        self.assertEqual(
            events,
            [("qmp", "quit"), ("qmp_close", None), ("terminate", True), ("close", None)],
        )

    def test_tree_close_and_stdout_close_run_when_terminate_raises(self):
        class _RaisingTree(ProcessTree):
            def __init__(self):
                self.closed = False

            def __del__(self):
                pass

            def terminate(self, *, force=True, grace=0.5):
                raise OSError("simulated terminate failure")

            def close(self):
                self.closed = True

        # 1) _stop_process
        t1 = _RaisingTree()
        p1 = mock.Mock()
        p1.poll.return_value = 0
        with self.assertRaisesRegex(OSError, "simulated terminate failure"):
            _stop_process(p1, tree=t1)
        self.assertTrue(t1.closed)

        # 2) Chrome.stop
        t2 = _RaisingTree()
        p2 = mock.Mock()
        p2.wait.return_value = 0
        chrome = Chrome(p2, "http://127.0.0.1:0", process_tree=t2)
        with self.assertRaisesRegex(OSError, "simulated terminate failure"):
            chrome.stop(seconds=0.1)
        self.assertTrue(t2.closed)
        p2.stdout.close.assert_called_once()

        # 3) VM.close
        t3 = _RaisingTree()
        p3 = mock.Mock()
        p3.wait.return_value = 0
        machine = vm.VM()
        machine._guard = p3
        machine._guard_tree = t3
        with self.assertRaisesRegex(OSError, "simulated terminate failure"):
            machine.close()
        self.assertTrue(t3.closed)
        p3.stdout.close.assert_called_once()

        # 4) _end_qemu
        t4 = _RaisingTree()
        p4 = mock.Mock(spec=subprocess.Popen)
        p4.wait.return_value = 0
        with self.assertRaisesRegex(OSError, "simulated terminate failure"):
            vm._end_qemu([p4, t4])
        self.assertTrue(t4.closed)

    def test_concurrent_vm_close_only_closes_tree_once(self):
        entered = threading.Event()
        release = threading.Event()
        close_calls = 0

        class _BlockingTree(ProcessTree):
            def __init__(self):
                pass

            def __del__(self):
                pass

            def terminate(self, *, force=False, grace=0.5):
                entered.set()
                release.wait(timeout=5.0)

            def close(self):
                nonlocal close_calls
                close_calls += 1

        fake_guard = mock.Mock()
        fake_guard.wait.return_value = 0
        machine = vm.VM()
        machine._guard = fake_guard
        machine._guard_tree = _BlockingTree()

        first = threading.Thread(target=machine.close)
        first.start()
        self.assertTrue(entered.wait(timeout=5.0))

        second = threading.Thread(target=machine.close)
        second.start()
        second.join(timeout=2.0)
        self.assertFalse(second.is_alive())

        release.set()
        first.join(timeout=5.0)
        self.assertFalse(first.is_alive())
        self.assertEqual(close_calls, 1)


if __name__ == "__main__":
    unittest.main()
