"""Regression tests for Kernel descendant/orphan process-tree cleanup on kill() and close()."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for rel in ("src", "tests"):
    p = str(ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

from harness.core import procs
from harness.core.procs import pid_alive
from harness.runtime.execution import kernel as kernel_mod
from harness.runtime.execution.kernel import Kernel, KernelDied

PLAIN_BOOTSTRAP = "harness.runtime.execution.kernel:PlainSession"
WIN32_CREATE_NO_WINDOW = 0x08000000


def _force_kill_pid(pid: int) -> None:
    """Last-resort test cleanup so failed runs never leak sleeping child processes."""
    if not pid or pid <= 0 or not pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            timeout=5,
            check=False,
            **procs.hidden_window_kwargs(),
        )
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _wait_for_file_pid(path: Path, timeout: float = 10.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            raw = path.read_text(encoding="utf-8").strip()
            if raw.isdigit():
                return int(raw)
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for child PID in {path}")


def _wait_until_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return not pid_alive(pid)


def _start_permissive_kernel(cwd: str) -> Kernel:
    """Start a real PlainSession Kernel that approves program subprocess requests."""
    holder: dict[str, Kernel] = {}

    def on_span(message: dict) -> None:
        if isinstance(message, dict) and message.get("op") == "note" and message.get("kind") == "program":
            k = holder.get("kernel")
            if k is not None and "id" in message:
                k.answer(message["id"], {"value": "session"})

    k = Kernel(PLAIN_BOOTSTRAP, {}, cwd=cwd, start_timeout=30.0, on_span=on_span)
    holder["kernel"] = k
    return k


class KernelProcessTreeCleanupRealTests(unittest.TestCase):
    def test_kernel_kill_terminates_grandchild_process(self):
        """Calling kernel.kill() must terminate descendant processes spawned by a cell."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "child.pid"
            k = _start_permissive_kernel(tmp)
            child_pid = 0
            try:
                res = k.run(
                    (
                        "import subprocess, sys\n"
                        "from pathlib import Path\n"
                        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                        f"Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                        "print('spawned', p.pid)\n"
                    ),
                    timeout=15.0,
                )
                self.assertEqual(res["status"], "ok", res)
                child_pid = _wait_for_file_pid(pid_file)
                self.assertTrue(pid_alive(child_pid), f"Expected child {child_pid} to be alive before kill()")

                k.kill()
                self.assertTrue(
                    _wait_until_dead(child_pid, timeout=5.0),
                    f"Grandchild PID {child_pid} survived kernel.kill()",
                )
            finally:
                try:
                    k.close()
                finally:
                    _force_kill_pid(child_pid)

    def test_kernel_close_terminates_lingering_grandchild_process(self):
        """Calling normal kernel.close() must reap lingering descendant processes."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "child.pid"
            k = _start_permissive_kernel(tmp)
            child_pid = 0
            try:
                res = k.run(
                    (
                        "import subprocess, sys\n"
                        "from pathlib import Path\n"
                        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                        f"Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                        "print('spawned', p.pid)\n"
                    ),
                    timeout=15.0,
                )
                self.assertEqual(res["status"], "ok", res)
                child_pid = _wait_for_file_pid(pid_file)
                self.assertTrue(pid_alive(child_pid), f"Expected child {child_pid} to be alive before close()")

                k.close()
                self.assertTrue(
                    _wait_until_dead(child_pid, timeout=5.0),
                    f"Grandchild PID {child_pid} survived kernel.close()",
                )
            finally:
                _force_kill_pid(child_pid)

    def test_kernel_close_after_unexpected_crash_terminates_orphan_grandchild(self):
        """Even if the kernel crashes via os._exit(9), closing it must reap orphaned descendants."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "orphan.pid"
            k = _start_permissive_kernel(tmp)
            child_pid = 0
            try:
                with self.assertRaises(KernelDied):
                    k.run(
                        (
                            "import os, subprocess, sys\n"
                            "from pathlib import Path\n"
                            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                            f"Path({str(pid_file)!r}).write_text(str(p.pid), encoding='utf-8')\n"
                            "os._exit(9)\n"
                        ),
                        timeout=15.0,
                    )
                child_pid = _wait_for_file_pid(pid_file)
                self.assertTrue(pid_alive(child_pid), f"Expected orphan {child_pid} to be alive right after crash")

                k.close()
                self.assertTrue(
                    _wait_until_dead(child_pid, timeout=5.0),
                    f"Orphan PID {child_pid} survived kernel.close() after kernel crash",
                )
            finally:
                _force_kill_pid(child_pid)

    def test_kernel_close_terminates_reparented_great_grandchild(self):
        """A great-grandchild whose intermediate parent exited early must still be reaped on close()."""
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "great_grandchild.pid"
            k = _start_permissive_kernel(tmp)
            gg_pid = 0
            try:
                inner = (
                    "import subprocess, sys; "
                    "from pathlib import Path; "
                    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                    "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                    f"Path({str(pid_file)!r}).write_text(str(g.pid), encoding='utf-8')"
                )
                res = k.run(
                    (
                        "import subprocess, sys\n"
                        f"mid = subprocess.Popen([sys.executable, '-c', {inner!r}], "
                        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
                        "mid.wait(timeout=10)\n"
                        "print('mid_exited', mid.returncode)\n"
                    ),
                    timeout=15.0,
                )
                self.assertEqual(res["status"], "ok", res)
                gg_pid = _wait_for_file_pid(pid_file)
                self.assertTrue(pid_alive(gg_pid), f"Expected great-grandchild {gg_pid} to be alive")

                k.close()
                self.assertTrue(
                    _wait_until_dead(gg_pid, timeout=5.0),
                    f"Reparented great-grandchild PID {gg_pid} survived kernel.close()",
                )
            finally:
                _force_kill_pid(gg_pid)


class _FakePipe:
    def __init__(self, lines: list[bytes] | None = None):
        self._lines = list(lines or [])
        self.written: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    def readline(self, limit: int = -1) -> bytes:
        return self._lines.pop(0) if self._lines else b""

    def __iter__(self):
        while self._lines:
            yield self._lines.pop(0)


class _FakeProcess:
    def __init__(self, pid: int, stdout_lines: list[bytes], *, initially_alive: bool = True):
        self.pid = pid
        self.stdin = _FakePipe()
        self.stdout = _FakePipe(stdout_lines)
        self._alive = initially_alive
        self.killed = False
        self.waited = 0

    def poll(self):
        return None if self._alive else 0

    def kill(self):
        self.killed = True
        self._alive = False

    def wait(self, timeout=None):
        self.waited += 1
        self._alive = False
        return 0


class KernelProcessTreeUnitTests(unittest.TestCase):
    def test_posix_kernel_spawns_new_session_and_kill_signals_process_group(self):
        captured: dict = {}
        ready_line = (json.dumps({"status": "ready", "names": []}) + "\n").encode()
        fake_proc = _FakeProcess(42424, [ready_line])

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return fake_proc

        killpg_calls: list[tuple[int, int]] = []
        sigkill = getattr(signal, "SIGKILL", 9)

        with (
            mock.patch.object(kernel_mod.os, "name", "posix"),
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(kernel_mod.subprocess, "Popen", side_effect=fake_popen),
            mock.patch.object(procs.os, "getpgrp", return_value=100, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=lambda pg, sig: killpg_calls.append((pg, sig)), create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
        ):
            k = Kernel(PLAIN_BOOTSTRAP, {}, cwd=tempfile.gettempdir(), env={})
            self.assertTrue(captured["kwargs"].get("start_new_session"))
            self.assertNotIn("creationflags", captured["kwargs"])

            k.kill()
            self.assertIn((42424, sigkill), killpg_calls)

            # Even when the leader already exited before kill(), killpg must still reap the group.
            killpg_calls.clear()
            fake_proc._alive = False
            k.kill()
            self.assertIn((42424, sigkill), killpg_calls)
            k.close()

    def test_posix_close_reaps_orphans_sigterm_fast_path_and_sigkill_escalation(self):
        sigterm = getattr(signal, "SIGTERM", 15)
        sigkill = getattr(signal, "SIGKILL", 9)

        # Case A: no survivors -> SIGTERM raises ProcessLookupError -> no SIGKILL, no sleep.
        fake_proc = _FakeProcess(51515, [], initially_alive=False)
        calls_a: list[tuple[int, int]] = []

        def killpg_empty(pg, sig):
            calls_a.append((pg, sig))
            raise ProcessLookupError

        with (
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(procs.os, "getpgrp", return_value=100, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=killpg_empty, create=True),
            mock.patch.object(procs.signal, "SIGTERM", sigterm, create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
            mock.patch.object(procs.time, "sleep") as sleep_mock,
        ):
            tree = procs.ProcessTree(fake_proc, own_process_group=True)
            tree.terminate(force=False, grace=0.2)
            self.assertEqual(calls_a, [(51515, sigterm)])
            sleep_mock.assert_not_called()

        # Case B: cooperative survivor exits after SIGTERM -> no SIGKILL sent.
        calls_coop: list[tuple[int, int]] = []

        def killpg_coop(pg, sig):
            calls_coop.append((pg, sig))
            if sig == 0:
                raise ProcessLookupError

        with (
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(procs.os, "getpgrp", return_value=100, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=killpg_coop, create=True),
            mock.patch.object(procs.signal, "SIGTERM", sigterm, create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
        ):
            tree = procs.ProcessTree(fake_proc, own_process_group=True)
            tree.terminate(force=False, grace=0.2)
            self.assertEqual(calls_coop, [(51515, sigterm), (51515, 0)])

        # Case C: stubborn survivor ignores SIGTERM -> escalates to SIGKILL after grace.
        calls_b: list[tuple[int, int]] = []

        def killpg_stubborn(pg, sig):
            calls_b.append((pg, sig))

        with (
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(procs.os, "getpgrp", return_value=100, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=killpg_stubborn, create=True),
            mock.patch.object(procs.signal, "SIGTERM", sigterm, create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
        ):
            tree = procs.ProcessTree(fake_proc, own_process_group=True)
            tree.terminate(force=False, grace=0.05)
            self.assertEqual(calls_b[0], (51515, sigterm))
            self.assertEqual(calls_b[-1], (51515, sigkill))

        # Case D: safety guard -> never signal the host's own process group.
        calls_c: list[tuple[int, int]] = []
        with (
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(procs.os, "getpgrp", return_value=51515, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=lambda pg, sig: calls_c.append((pg, sig)), create=True),
            mock.patch.object(procs.signal, "SIGTERM", sigterm, create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
        ):
            tree = procs.ProcessTree(fake_proc, own_process_group=True)
            tree.terminate(force=True)
            tree.terminate(force=False)
            self.assertEqual(calls_c, [])

    def test_windows_job_fallback_uses_taskkill_with_create_no_window(self):
        fake_proc = _FakeProcess(61616, [], initially_alive=True)
        captured: dict = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            fake_proc._alive = False
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with (
            mock.patch.object(procs.os, "name", "nt"),
            mock.patch.object(procs, "_attach_windows_job", return_value=None),
            mock.patch.object(procs.subprocess, "run", side_effect=fake_run),
        ):
            tree = procs.ProcessTree(fake_proc, own_process_group=False)
            tree.terminate(force=True)
            self.assertEqual(captured["cmd"], ["taskkill", "/F", "/T", "/PID", "61616"])
            self.assertTrue(captured["kwargs"].get("creationflags", 0) & WIN32_CREATE_NO_WINDOW)

            # Once already exited with no job handle, close-time sweep does not spawn taskkill.
            captured.clear()
            tree.terminate(force=False)
            self.assertEqual(captured, {})

    def test_managed_kernel_stops_admission_and_reaps_process_tree(self):
        ready_line = (json.dumps({"status": "ready", "names": []}) + "\n").encode()
        fake_proc = _FakeProcess(72727, [ready_line])
        captured: dict = {}
        killpg_calls: list[tuple[int, int]] = []
        sigkill = getattr(signal, "SIGKILL", 9)

        class _FakeAdmission:
            def __init__(self):
                self.stopped = 0

            def options(self):
                return {"operations": ()}

            def stop(self):
                self.stopped += 1

        admission = _FakeAdmission()

        @contextmanager
        def launcher(_options):
            yield ["fake-bwrap", "--", "python"], (9,)

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return fake_proc

        with (
            mock.patch.object(kernel_mod.os, "name", "posix"),
            mock.patch.object(procs.os, "name", "posix"),
            mock.patch.object(kernel_mod.subprocess, "Popen", side_effect=fake_popen),
            mock.patch.object(procs.os, "getpgrp", return_value=100, create=True),
            mock.patch.object(procs.os, "killpg", side_effect=lambda pg, sig: killpg_calls.append((pg, sig)), create=True),
            mock.patch.object(procs.signal, "SIGKILL", sigkill, create=True),
        ):
            k = Kernel(PLAIN_BOOTSTRAP, {}, env={}, managed=admission, managed_launcher=launcher)
            self.assertTrue(captured["kwargs"].get("start_new_session"))
            self.assertEqual(captured["kwargs"].get("pass_fds"), (9,))
            k.close()
            self.assertGreaterEqual(admission.stopped, 1)
            self.assertIn((72727, sigkill), killpg_calls)


if __name__ == "__main__":
    unittest.main()
