"""Regression and contract tests for agent background startup isolation, deterministic
self-healing, real error surfacing, in-process background recovery, and Life-free
agent-assisted diagnosis."""
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

import helpers  # noqa: F401  (source paths)

from harness import extensions
from harness.host.server import HostServer
from harness.host.tasks import TaskHost
from harness.sdk import Problem
from harness_agent import host as agent_host
from harness_agent.memory import state
from harness_agent.runtime.life import Service
from harness_agent.runtime.recover import heal_identity, log_tail, recover_host


class _FakeLife:
    def __init__(self, ident):
        self.identity = ident
        self.alive = False

    def start(self):
        self.alive = True

    def attach_commons(self, space):
        self.commons = space

    def close(self):
        self.alive = False


class _DummyServer:
    def __init__(self, *, problems=None, restart_cb=None):
        self.background = {}
        self._problems = dict(problems or {})
        self._restart_cb = restart_cb

    def problems(self):
        return dict(self._problems)

    def restart_background(self, package_name=None):
        if self._restart_cb is not None:
            return self._restart_cb(package_name)
        return {"ok": package_name in self.background, "recovered": [], "background": list(self.background), "problems": self.problems()}


class AgentSelfHealingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.home_dir.mkdir(parents=True)
        self.data_dir.mkdir(parents=True)
        patch = mock.patch.dict(os.environ, {
            "HARNESS_HOME": str(self.home_dir),
            "HARNESS_DATA": str(self.data_dir),
        })
        patch.start()
        self.addCleanup(patch.stop)

    def test_heal_identity_quarantines_corrupt_json_and_stale_git_lock_without_touching_persona(self):
        ident = state.Identity("default")
        (ident.directory / "SOUL.md").write_text("# Soul\nkeep me\n", encoding="utf-8")
        (ident.directory / "life-state.json").write_text("{corrupt json", encoding="utf-8")
        git_dir = ident.directory / "tree" / ".git"
        git_dir.mkdir(parents=True, exist_ok=True)
        index_lock = git_dir / "index.lock"
        index_lock.write_text("stale", encoding="utf-8")

        actions = heal_identity(ident.directory)

        self.assertTrue(any("life-state.json" in a for a in actions), actions)
        self.assertTrue(any("index.lock" in a for a in actions), actions)
        self.assertFalse((ident.directory / "life-state.json").exists())
        backups = list(ident.directory.glob("life-state.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{corrupt json")
        self.assertFalse(index_lock.exists())
        self.assertEqual((ident.directory / "SOUL.md").read_text(encoding="utf-8"), "# Soul\nkeep me\n")

    def test_service_start_isolates_broken_identity_and_starts_healthy_ones(self):
        state.Identity("default")
        state.Identity("broken")

        service = Service(_DummyServer())

        def fake_make(ident):
            if ident.id == "broken":
                raise RuntimeError("corrupt custom plugin")
            return _FakeLife(ident)

        service.make = fake_make
        service.start()
        self.addCleanup(service.close)

        self.assertIn("default", service.lives)
        self.assertTrue(service.lives["default"].alive)
        self.assertNotIn("broken", service.lives)
        self.assertIn("broken", service.errors)
        self.assertIn("RuntimeError: corrupt custom plugin", service.errors["broken"])

    def test_service_start_self_heals_corrupt_state_and_retries_once(self):
        ident = state.Identity("default")
        corrupt = ident.directory / "life-state.json"
        corrupt.write_text("{bad", encoding="utf-8")

        service = Service(_DummyServer())
        attempts = []

        def fake_make(it):
            attempts.append(it.id)
            if (it.directory / "life-state.json").is_file():
                json.loads((it.directory / "life-state.json").read_text(encoding="utf-8"))
            return _FakeLife(it)

        service.make = fake_make
        service.start()
        self.addCleanup(service.close)

        self.assertEqual(attempts, ["default", "default"])
        self.assertIn("default", service.lives)
        self.assertNotIn("default", service.errors)
        self.assertTrue(list(ident.directory.glob("life-state.json.corrupt.*")))

    def test_life_error_surfaces_underlying_host_problem_reason(self):
        server = _DummyServer(problems={
            "agent": "agent 0.88.0 was skipped: its background service did not start (RuntimeError: disk full): the-harness install --update"
        })
        with self.assertRaises(Problem) as ctx:
            agent_host._life(server, {})
        self.assertEqual(ctx.exception.code, "no_life")
        self.assertIn("RuntimeError: disk full", str(ctx.exception))

    def test_host_server_restart_background_recovers_and_clears_problem(self):
        app = TaskHost(self.data_dir)
        self.addCleanup(app.close)
        server = HostServer(("127.0.0.1", 0), app)
        self.addCleanup(server.server_close)

        should_fail = {"flag": True}
        started = {"count": 0}

        class _ToggleService:
            def start(self):
                if should_fail["flag"]:
                    raise RuntimeError("transient boot error")
                started["count"] += 1

            def close(self):
                pass

            def keep_alive(self):
                return False

        pkg = types.SimpleNamespace(name="agent", version="0.88.0", path=self.root)
        mod = types.SimpleNamespace(background=lambda srv: _ToggleService())

        with mock.patch("harness.extensions.hosts", return_value=[(pkg, mod)]):
            server._start_background_package(pkg, mod)
            self.assertNotIn("agent", server.background)
            self.assertIn("agent", server.problems())

            should_fail["flag"] = False
            result = server.restart_background("agent")

        self.assertTrue(result["ok"])
        self.assertEqual(result["recovered"], ["agent"])
        self.assertIn("agent", server.background)
        self.assertNotIn("agent", server.problems())
        self.assertEqual(started["count"], 1)

    def test_recover_host_deterministic_heals_and_restarts_without_agent(self):
        ident = state.Identity("default")
        (ident.directory / "life-state.json").write_text("{broken", encoding="utf-8")

        def restart_cb(pkg):
            svc = Service(server)
            svc.make = lambda it: _FakeLife(it)
            svc.start()
            server.background["agent"] = svc
            server._problems.pop("agent", None)
            return {"ok": True, "recovered": ["agent"], "background": ["agent"], "problems": {}}

        server = _DummyServer(problems={"agent": "failed"}, restart_cb=restart_cb)
        called_agent = []
        result = recover_host(server, identity="default", diagnose=True, diagnose_fn=lambda *a, **k: called_agent.append(True))

        self.assertTrue(result["ok"])
        self.assertTrue(result["recovered"])
        self.assertEqual(result["mode"], "deterministic")
        self.assertEqual(called_agent, [])
        self.assertTrue(any("life-state.json" in h for h in result["healed"]))

    def test_recover_host_falls_back_to_agent_diagnosis_and_verifies_fix(self):
        state.Identity("default")
        logs = self.data_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "host.log").write_text("line1\nRuntimeError: broken custom config\n", encoding="utf-8")

        fixed = {"done": False}

        def restart_cb(pkg):
            if fixed["done"]:
                svc = Service(server)
                svc.make = lambda it: _FakeLife(it)
                svc.start()
                server.background["agent"] = svc
                server._problems.pop("agent", None)
                return {"ok": True, "recovered": ["agent"], "background": ["agent"], "problems": {}}
            return {"ok": False, "recovered": [], "background": [], "problems": server.problems()}

        server = _DummyServer(problems={"agent": "its background service did not start (RuntimeError: broken custom config)"}, restart_cb=restart_cb)

        seen_tail = []

        def fake_diagnose(srv, *, identity_id, problems, identity_errors, healed, tail):
            seen_tail.append(tail)
            fixed["done"] = True
            return "Fixed broken custom config and verified."

        result = recover_host(server, identity="default", diagnose=True, diagnose_fn=fake_diagnose)

        self.assertTrue(result["ok"])
        self.assertTrue(result["recovered"])
        self.assertEqual(result["mode"], "agent")
        self.assertIn("Fixed broken custom config", result["diagnosis"])
        self.assertIn("RuntimeError: broken custom config", seen_tail[0])

    def test_log_tail_reads_last_lines(self):
        logs = self.data_dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "host.log").write_text("\n".join(f"line-{i}" for i in range(10)), encoding="utf-8")
        self.assertEqual(log_tail(3, log_dir=logs), "line-7\nline-8\nline-9")


if __name__ == "__main__":
    unittest.main()
