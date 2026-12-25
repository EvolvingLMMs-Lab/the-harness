"""A task run: the context of a turn is not given twice as the clock goes on, its mode is changed while it runs and bounds what it is granted,
and every command of a workspace session goes through the approval of the host."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.task.run import TaskRun
from harness.sdk import NoEnvironment, TaskConfig
from harness_workspace.session import WorkspaceSession


def _minimal_config(run_dir: Path, *, runtime: dict | None = None, main: dict | None = None) -> TaskConfig:
    return TaskConfig(
        path=run_dir / "chat.toml",
        task="chat",
        seeds=[0],
        embodiment="none",
        system_prompt="",
        base_prompt="",
        main=main or {"model": "scripted"},
        verifier={},
        runtime={
            "purpose": "optional",
            "lazy_kernel": True,
            "verifier": False,
            "isolation": False,
            "skills": [],
            **(runtime or {}),
        },
        environment={"endpoint": "http://127.0.0.1:1"},
        max_model_calls=10,
        max_wall_seconds=120,
    )


class Part1PromptSkillsDedupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_taskrun_send_message_deduplicates_turn_context_across_clock_ticks(self):
        run_dir = self.root / "run-dedup"
        run = TaskRun(_minimal_config(run_dir), 0, run_dir,
                      environment=NoEnvironment(), interactive=True, confirmation="never")
        clock_holder = ["Current time: 2026-12-03 19:01 (Thu)"]
        body = "Connected places: harness-policy\n" + ("stable line\n" * 15)
        run.turn_context = lambda: f"{clock_holder[0]}\n\n{body}"

        captured = []
        run._put = lambda kind, priority, payload: captured.append((kind, payload))

        # Turn 1: full context emitted as separate turn_context notice; user message stays clean
        run.send_message("first message")
        self.assertEqual([k for k, _ in captured], ["turn_context", "message"])
        tctx1 = captured[0][1]
        self.assertIn("19:01", tctx1)
        self.assertIn("stable line", tctx1)
        self.assertEqual(captured[1][1][1], "first message")

        # Turn 2 (1 minute later, unchanged body): only 1-line clock update sent!
        captured.clear()
        clock_holder[0] = "Current time: 2026-12-03 19:02 (Thu)"
        run.send_message("second message")
        self.assertEqual([k for k, _ in captured], ["turn_context", "message"])
        tctx2 = captured[0][1]
        self.assertIn("19:02", tctx2)
        self.assertNotIn("stable line", tctx2)
        self.assertEqual(captured[1][1][1], "second message")

        # Turn 3 (same minute, unchanged body): no turn_context notice emitted at all
        captured.clear()
        run.send_message("third message")
        self.assertEqual([k for k, _ in captured], ["message"])
        self.assertEqual(captured[0][1][1], "third message")

        # Turn 4 (body changes): full updated context emitted again
        captured.clear()
        body = "Connected places: harness-policy\nNEW_CONTEXT_ITEM"
        clock_holder[0] = "Current time: 2026-12-03 19:03 (Thu)"
        run.send_message("fourth message")
        self.assertEqual([k for k, _ in captured], ["turn_context", "message"])
        tctx4 = captured[0][1]
        self.assertIn("NEW_CONTEXT_ITEM", tctx4)
        self.assertIn("19:03", tctx4)
        self.assertEqual(captured[1][1][1], "fourth message")

    def test_wake_context_falls_back_to_full_body_for_layout_changes_and_experience(self):
        directory = self.root / "wake-fallback"
        run = TaskRun(_minimal_config(directory), 0, directory, environment=NoEnvironment(), interactive=True)
        stable = "policy " * 100

        class Context:
            _pending_experience_has_delta = False

            def render(self):
                return f"Current time: now\n\n{stable}\n\n{self.value}"

        context = Context()
        run.turn_context = context.render
        captured = []
        run._put = lambda kind, priority, data: captured.append((kind, data))
        for value in ("first", "second\n\nextra", "third"):
            context.value = value
            run.send_message("wake", sender="internal")
            self.assertEqual(captured[-2], ("turn_context", context.render()))
        context._pending_experience_has_delta = True
        context.value = "ledger update"
        run.send_message("wake", sender="internal")
        self.assertEqual(captured[-2], ("turn_context", context.render()))

class Part2ModesPermissionsAndIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_taskrun_set_mode_updates_granted_and_gates_environments_and_agents(self):
        run_dir = self.root / "run-mode"
        run = TaskRun(_minimal_config(run_dir, runtime={"chat_mode": "auto", "authority": "owner"}),
                      0, run_dir, environment=NoEnvironment(), interactive=True, confirmation="never")
        run.programs.granted.add(("command", "pytest"))
        run.environments = types.SimpleNamespace(handle=lambda req: {"value": "ok"})
        run.agents = types.SimpleNamespace(handle=lambda conv, req: {"value": "ok"})

        answers = []
        run.kernel = types.SimpleNamespace(answer=lambda ident, payload: answers.append((ident, payload)))

        # Switch to plan mode -> clears granted cache, refuses environments & sub-agents.
        run.set_mode("plan")
        self.assertEqual(run.chat_mode, "plan")
        self.assertEqual(run.programs.granted, set())
        run._environment_request({"id": "e1", "action": "attach"})
        self.assertIn("Plan mode is read-only", answers[-1][1]["error"])

        ev = threading.Event()
        orig_answer = run.kernel.answer

        def _capture_agent(ident, payload):
            orig_answer(ident, payload)
            if ident == "a1":
                ev.set()

        run.kernel.answer = _capture_agent
        run._agents_request({"id": "a1", "action": "start"})
        self.assertTrue(ev.wait(5))
        self.assertIn("Plan mode is read-only", answers[-1][1]["error"])

        # Switch to full mode -> adds wildcard grant and allows environments again.
        run.set_mode("full")
        self.assertEqual(run.chat_mode, "full")
        self.assertIn("*", run.config.runtime.get("granted", []))
        run._environment_request({"id": "e2", "action": "attach"})
        self.assertEqual(answers[-1][1], {"value": "ok"})

        # Switch back to auto -> removes wildcard grant.
        run.set_mode("auto")
        self.assertNotIn("*", run.config.runtime.get("granted", []))

    def test_workspace_session_routes_all_run_and_start_commands_through_host_approval(self):
        seen_requests = []
        sess = object.__new__(WorkspaceSession)
        sess.episode_id = "ep-1"
        sess.state = {"step": 1}
        sess.sending = ["git push*"]
        sess.granted = set()
        sess._host_approval = True
        sess.env = types.SimpleNamespace(call=lambda *a, **kw: {"executed": True, "state": {"step": 2}, "result": {"status": "ok"}})

        def _approve(req):
            seen_requests.append(req)
            if "touch" in str((req.get("input") or {}).get("command", "")):
                return False, "Plan mode is read-only"
            return True, "allowed"

        sess._approve_action = _approve

        # Non-sending mutating command is now mediated and refused in plan mode!
        r1 = sess._tick({"type": "run", "command": ["touch", "foo.txt"], "cwd": "."}, action_id="a1")
        self.assertFalse(r1["executed"])
        self.assertEqual(r1["result"]["error"], "approval_required")
        self.assertIn("Plan mode is read-only", r1["result"]["message"])
        self.assertEqual(len(seen_requests), 1)
        self.assertEqual(seen_requests[0]["kind"], "execute")

        # Read-only command passes through approval and executes.
        r2 = sess._tick({"type": "run", "command": ["git", "status"], "cwd": "."}, action_id="a2")
        self.assertTrue(r2["executed"])
        self.assertEqual(len(seen_requests), 2)

        # Sending command explicitly tags effect="send".
        sess._tick({"type": "run", "command": ["git", "push", "origin", "main"], "cwd": "."}, action_id="a3")
        self.assertEqual(seen_requests[2].get("effect"), "send")


if __name__ == "__main__":
    unittest.main()
