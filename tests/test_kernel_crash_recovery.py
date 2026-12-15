"""Regression tests for automatic recovery from unexpected Python KernelDied crashes."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
for rel in ("src", "tests"):
    p = str(ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

from harness.runtime.decision.model import ChatReply
from harness.runtime.execution.kernel import KernelDied
from harness.runtime.execution.noenv import NoEnvironment
from harness.runtime.task.run import TaskRun
from harness.sdk import TaskConfig


def _make_config(run_dir: Path, *, max_calls: int = 12) -> TaskConfig:
    return TaskConfig(
        path=run_dir / "chat.toml",
        task="free",
        seeds=[0],
        embodiment="none",
        system_prompt="test",
        base_prompt="test",
        main={"model": "fake"},
        verifier={},
        runtime={
            "turn_grace_seconds": 5.0,
            "lazy_kernel": True,
            "purpose": "optional",
            "reflex_method": "optional",
            "verifier": False,
            "isolation": False,
            "skills": [],
        },
        environment={"endpoint": "http://127.0.0.1:1"},
        max_model_calls=max_calls,
        max_wall_seconds=60.0,
    )


class _ScriptedChat:
    """Minimal ChatModel double recording messages seen on every call."""

    model = "fake"

    def __init__(self, replies, *, uses_native_tools: bool = True):
        self._replies = list(replies)
        self.uses_native_tools = uses_native_tools
        self.calls = 0
        self.seen_messages: list[list[dict]] = []

    def complete(self, system, messages, **kwargs):
        self.calls += 1
        self.seen_messages.append(json.loads(json.dumps(messages, default=str)))
        item = self._replies.pop(0) if self._replies else ChatReply("done")
        return item(messages) if callable(item) else item


def _python_tool_call(call_id: str, code: str) -> ChatReply:
    return ChatReply(
        "",
        tool_calls=[
            {
                "id": call_id,
                "type": "function",
                "function": {"name": "python", "arguments": json.dumps({"code": code})},
            }
        ],
    )


def _read_events(run_dir: Path) -> list[dict]:
    events_path = run_dir / "events.jsonl"
    if not events_path.is_file():
        return []
    return [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]


class _StubKernel:
    """Deterministic kernel stub that either raises KernelDied or succeeds."""

    def __init__(self, behavior, *, kernel_id: int):
        self._behavior = behavior
        self.kernel_id = kernel_id
        self._cell_seq = 0
        self.closed = False
        self.private = ()
        self.process = SimpleNamespace(poll=lambda: 1 if self.closed else None)
        self.loaded_phases: list[str] = []
        self._staged: dict[str, str] = {}

    def start(self, code, grace, timeout=None, *, name=None, announce=None):
        self._cell_seq += 1
        cell = self._cell_seq
        if announce is not None:
            announce(cell)
        if isinstance(self._behavior, Exception):
            raise self._behavior
        if callable(self._behavior):
            return self._behavior(code, cell)
        return {
            "status": "ok",
            "cell": cell,
            "stdout": f"ok:{self.kernel_id}:{code.strip()}\n",
            "seconds": 0.01,
        }

    def run(self, code, timeout=60):
        return {"status": "ok", "stdout": ""}

    def load_library(self, phase, entries=(), *, timeout=120):
        self.loaded_phases.append(phase)
        if phase == "prepare":
            self._staged = {item.key: item.revision for item, _ in entries}
        elif phase == "commit":
            return {"status": "ok", "active": dict(self._staged)}
        return {"status": "ok"}

    def cancel(self, unit=None):
        pass

    def close(self):
        self.closed = True


class KernelCrashRecoveryTests(unittest.TestCase):
    def test_native_tool_python_real_kernel_crash_auto_recovers(self):
        """Real Kernel subprocess exiting unexpectedly via os._exit(9) recovers cleanly on next python call."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            chat = _ScriptedChat(
                [
                    _python_tool_call("call_crash", "sentinel_var = 123\nimport os\nos._exit(9)"),
                    _python_tool_call("call_recover", "print('recovered_fresh', 'sentinel_var' in globals())"),
                    ChatReply("Task completed after kernel recovery."),
                ],
                uses_native_tools=True,
            )
            run = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat, environment=NoEnvironment(), instruction="test")
            summary = run.run()

            self.assertEqual(summary["status"], "finished", f"Expected finished, got summary={summary}")
            self.assertEqual(summary["cells"], 2)
            self.assertEqual(run._programs, {})
            self.assertEqual(run._units, {})

            # Second model call must see the KernelDied recovery feedback in the tool result.
            second_call_tools = [m["content"] for m in chat.seen_messages[1] if m.get("role") == "tool"]
            self.assertTrue(
                any("KernelDied:" in str(c) and "fresh" in str(c).lower() for c in second_call_tools),
                f"Missing KernelDied recovery tool message: {second_call_tools}",
            )

            # Third model call must see output from the fresh respawned kernel without old globals.
            third_call_tools = [m["content"] for m in chat.seen_messages[2] if m.get("role") == "tool"]
            self.assertTrue(
                any("recovered_fresh False" in str(c) for c in third_call_tools),
                f"Expected fresh kernel output, got: {third_call_tools}",
            )

            events = _read_events(run_dir)
            self.assertTrue(any(e.get("event") == "kernel_died" for e in events))
            recovered_events = [e for e in events if e.get("event") == "kernel_recovered"]
            self.assertEqual(len(recovered_events), 1)
            self.assertEqual(recovered_events[0].get("crashes"), 1)

    def test_native_tool_sigkill_minus_9_clears_units_and_requeues_active_library(self):
        """OOM SIGKILL (-9) closes dead kernel, drops dangling units, and re-enqueues active library entries."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            created: list[_StubKernel] = []
            fake_item = SimpleNamespace(
                key="skill/demo",
                revision="r1",
                dependencies=(),
                source=b"def demo():\n    '''Demo helper.'''\n    return 1\n",
                source_sha256="deadbeef",
                save=lambda d: None,
            )
            fake_row = {"origin": "hand"}

            def factory():
                idx = len(created) + 1
                behavior = KernelDied("Kernel exited with code -9") if idx == 1 else None
                k = _StubKernel(behavior, kernel_id=idx)
                created.append(k)
                return k

            def first_call(_messages):
                # Seed active library and a dangling unit entry before the crash happens.
                run._active_library[fake_item.key] = (fake_item, fake_row)
                run._units["u-dead"] = {"name": "program 1", "kind": "program", "cell": 1, "started": 0.0}
                return _python_tool_call("call_oom", "allocate_too_much()")

            chat = _ScriptedChat(
                [
                    first_call,
                    _python_tool_call("call_ok", "print('after_oom')"),
                    ChatReply("Recovered from OOM."),
                ],
                uses_native_tools=True,
            )
            run = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat, environment=NoEnvironment(), instruction="test")

            orig_ensure = run._ensure_kernel

            def patched_ensure():
                run._kernel_factory = factory
                return orig_ensure()

            run._ensure_kernel = patched_ensure
            summary = run.run()

            self.assertEqual(summary["status"], "finished", f"summary={summary}")
            self.assertEqual(len(created), 2)
            self.assertTrue(created[0].closed, "Dead kernel must be closed during recovery")
            self.assertEqual(run._programs, {})
            self.assertEqual(run._units, {})
            # Active library entry must have been re-queued and re-activated on the respawned kernel.
            self.assertIn("prepare", created[1].loaded_phases)
            self.assertIn("commit", created[1].loaded_phases)
            self.assertIn(fake_item.key, run._active_library)

            tool_msgs = [str(m.get("content") or "") for m in chat.seen_messages[1] if m.get("role") == "tool"]
            self.assertTrue(any("KernelDied: Kernel exited with code -9" in m for m in tool_msgs), tool_msgs)

    def test_xml_python_real_kernel_crash_auto_recovers(self):
        """XML <python> path recovers from unexpected KernelDied and respawns a fresh kernel on next turn."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            chat = _ScriptedChat(
                [
                    ChatReply("<python>\nimport os\nos._exit(9)\n</python>"),
                    ChatReply("<python>\nprint('xml_recovered_ok')\n</python>"),
                    ChatReply("Done after XML kernel recovery."),
                ],
                uses_native_tools=False,
            )
            run = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat, environment=NoEnvironment(), instruction="test")
            summary = run.run()

            self.assertEqual(summary["status"], "finished", f"Expected finished, got summary={summary}")
            self.assertEqual(summary["cells"], 2)

            second_user_texts = [
                json.dumps(m.get("content")) for m in chat.seen_messages[1] if m.get("role") == "user"
            ]
            self.assertTrue(
                any("KernelDied:" in t and "fresh" in t.lower() for t in second_user_texts),
                f"Expected KernelDied recovery notice in XML mode, got: {second_user_texts}",
            )
            third_user_texts = [
                json.dumps(m.get("content")) for m in chat.seen_messages[2] if m.get("role") == "user"
            ]
            self.assertTrue(
                any("xml_recovered_ok" in t for t in third_user_texts),
                f"Expected output from fresh kernel in XML mode, got: {third_user_texts}",
            )

            events = _read_events(run_dir)
            self.assertEqual(sum(1 for e in events if e.get("event") == "kernel_recovered"), 1)

    def test_bounded_consecutive_crashes_abort_and_success_resets_counter(self):
        """3 consecutive KernelDied crashes fail closed; an intervening success resets the crash budget."""
        # Part A: 3 consecutive crashes on native tools path -> status == "error"
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run_abort"
            created: list[_StubKernel] = []

            def always_crash():
                k = _StubKernel(KernelDied("Kernel exited with code -9"), kernel_id=len(created) + 1)
                created.append(k)
                return k

            chat = _ScriptedChat(
                [
                    _python_tool_call("c1", "boom()"),
                    _python_tool_call("c2", "boom()"),
                    _python_tool_call("c3", "boom()"),
                    ChatReply("Should never reach this reply."),
                ],
                uses_native_tools=True,
            )
            run = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat, environment=NoEnvironment(), instruction="test")
            orig_ensure = run._ensure_kernel

            def patched_ensure():
                run._kernel_factory = always_crash
                return orig_ensure()

            run._ensure_kernel = patched_ensure
            summary = run.run()

            self.assertEqual(summary["status"], "error", f"Expected error after 3 consecutive crashes: {summary}")
            self.assertIn("KernelDied", str(summary.get("error") or ""))
            self.assertEqual(len(created), 3)
            events = _read_events(run_dir)
            self.assertEqual(sum(1 for e in events if e.get("event") == "kernel_recovered"), 2)

        # Part B: 2 crashes -> 1 success (resets counter) -> 2 crashes -> 1 success -> finished
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run_reset"
            created_b: list[_StubKernel] = []
            call_idx = {"n": 0}
            per_call_plan = [
                KernelDied("Kernel exited with code -9"),
                KernelDied("Kernel exited with code -9"),
                "ok",
                KernelDied("Kernel exited with code -9"),
                KernelDied("Kernel exited with code -9"),
                "ok",
            ]

            def dynamic_factory():
                def _run(code, kid):
                    idx = call_idx["n"]
                    call_idx["n"] += 1
                    outcome = per_call_plan[idx]
                    if isinstance(outcome, Exception):
                        raise outcome
                    return {"status": "ok", "cell": kid, "stdout": f"ok_{idx}\n", "seconds": 0.01}

                k = _StubKernel(_run, kernel_id=len(created_b) + 1)
                created_b.append(k)
                return k

            chat_b = _ScriptedChat(
                [
                    _python_tool_call("c1", "step1()"),
                    _python_tool_call("c2", "step2()"),
                    _python_tool_call("c3", "step3()"),
                    _python_tool_call("c4", "step4()"),
                    _python_tool_call("c5", "step5()"),
                    _python_tool_call("c6", "step6()"),
                    ChatReply("All recovered across resets."),
                ],
                uses_native_tools=True,
            )
            run_b = TaskRun(_make_config(run_dir, max_calls=15), 0, run_dir, chat=chat_b, environment=NoEnvironment(), instruction="test")
            orig_ensure_b = run_b._ensure_kernel

            def patched_ensure_b():
                run_b._kernel_factory = dynamic_factory
                return orig_ensure_b()

            run_b._ensure_kernel = patched_ensure_b
            summary_b = run_b.run()

            self.assertEqual(summary_b["status"], "finished", f"Counter should have reset on success: {summary_b}")
            self.assertEqual(run_b._consecutive_kernel_crashes, 0)
            events_b = _read_events(run_dir)
            self.assertEqual(sum(1 for e in events_b if e.get("event") == "kernel_recovered"), 4)

        # Part C: 3 consecutive crashes on XML <python> path -> status == "error"
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run_xml_abort"
            created_c: list[_StubKernel] = []

            def always_crash_xml():
                k = _StubKernel(KernelDied("Kernel exited with code -9"), kernel_id=len(created_c) + 1)
                created_c.append(k)
                return k

            chat_c = _ScriptedChat(
                [
                    ChatReply("<python>\nboom()\n</python>"),
                    ChatReply("<python>\nboom()\n</python>"),
                    ChatReply("<python>\nboom()\n</python>"),
                    ChatReply("Should never reach this."),
                ],
                uses_native_tools=False,
            )
            run_c = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat_c, environment=NoEnvironment(), instruction="test")
            orig_ensure_c = run_c._ensure_kernel

            def patched_ensure_c():
                run_c._kernel_factory = always_crash_xml
                return orig_ensure_c()

            run_c._ensure_kernel = patched_ensure_c
            summary_c = run_c.run()

            self.assertEqual(summary_c["status"], "error", f"Expected error on 3rd XML crash: {summary_c}")
            self.assertIn("KernelDied", str(summary_c.get("error") or ""))
            self.assertEqual(len(created_c), 3)

    def test_shutdown_sigterm_on_closed_env_reraises_for_episode_end(self):
        """Eval SIGTERM shutdown (-15 with closed env) must not be swallowed by auto-recovery."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run_sigterm"
            env = NoEnvironment()
            env.closed = True
            created: list[_StubKernel] = []

            def sigterm_factory():
                k = _StubKernel(KernelDied("Kernel exited with code -15"), kernel_id=len(created) + 1)
                created.append(k)
                return k

            chat = _ScriptedChat(
                [
                    _python_tool_call("c_sigterm", "work()"),
                    ChatReply("Should not continue after env shutdown."),
                ],
                uses_native_tools=True,
            )
            run = TaskRun(_make_config(run_dir), 0, run_dir, chat=chat, environment=env, instruction="test")
            orig_ensure = run._ensure_kernel

            def patched_ensure():
                run._kernel_factory = sigterm_factory
                return orig_ensure()

            run._ensure_kernel = patched_ensure
            summary = run.run()

            # `_shutdown_ends_the_episode` converts KernelDied(-15) on a closed env into episode_ended.
            self.assertEqual(summary["status"], "episode_ended")
            self.assertEqual(chat.calls, 1)
            events = _read_events(run_dir)
            self.assertEqual(sum(1 for e in events if e.get("event") == "kernel_recovered"), 0)


if __name__ == "__main__":
    unittest.main()
