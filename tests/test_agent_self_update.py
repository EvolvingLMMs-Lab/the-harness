"""Regression and contract tests for L4-controlled autonomous desktop self-update (`app.agent_self_update`
and `life__app_update`)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as core_settings
from harness.settings import Settings
from harness_agent.runtime.life import Life
from harness_app import update


class _FakeServer:
    def __init__(self, directory: Path, lives: dict | None = None, running: bool = False):
        self.app = SimpleNamespace(directory=Path(directory), settings=Settings(directory))
        self.background = {"agent": SimpleNamespace(lives=lives if lives is not None else {})}
        self._running = running

    def running(self) -> bool:
        return self._running


class TestAgentSelfUpdate(unittest.TestCase):
    def setUp(self):
        update.reset()
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self._lives: list[Life] = []

    def tearDown(self):
        update.reset()
        for life in self._lives:
            try:
                life.close()
            except Exception:
                pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _set_self_update(self, enabled: bool) -> None:
        val = "true" if enabled else "false"
        (self.data_dir / "config.toml").write_text(
            f"[app]\nagent_self_update = {val}\n",
            encoding="utf-8",
        )

    def _shell(self, server, *, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235"):
        return update.update(
            server,
            {
                "action": "shell",
                "state": {"phase": phase, "version": version, "current": current, "os": "windows"},
            },
        )

    def test_setting_ssot_declared_default_false_and_in_about_page(self):
        app_toml = _ROOT / "packages" / "app" / "settings.toml"
        with mock.patch("harness.paths.find", return_value=[app_toml]):
            spec = core_settings.SCHEMA["app"]["agent_self_update"]
            self.assertIs(spec.default, False)
            self.assertEqual(spec.kind, "bool")
            self.assertEqual(spec.applies, "now")
            self.assertEqual(core_settings.page_of("app", "agent_self_update", spec), "about")
            self.assertEqual(core_settings.widget_of("app", "agent_self_update", spec), "toggle")

        js_text = (_ROOT / "packages" / "app" / "ui" / "static" / "js" / "update.js").read_text(encoding="utf-8")
        self.assertIn("setting('app.agent_self_update')", js_text)

    def test_guardrail_1_requires_owner_opt_in_and_cancels_if_disabled_mid_wait(self):
        life_stub = SimpleNamespace(alive=True, busy={"main"}, facts={"owner_active": False})
        server = _FakeServer(self.data_dir, lives={"neon": life_stub})
        self._shell(server, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235")

        # Default False: status & check work, restart is refused.
        st = update.agent_update(server, op="status", identity="neon", chat="main")
        self.assertTrue(st["ok"])
        self.assertFalse(st["agent_self_update"])

        chk = update.agent_update(server, op="check", identity="neon", chat="main")
        self.assertTrue(chk["ok"])
        self.assertEqual(self._shell(server)["requests"], ["check"])

        refused = update.agent_update(server, op="restart", identity="neon", chat="main")
        self.assertFalse(refused["ok"])
        self.assertIn("agent_self_update", refused["error"])
        self.assertIsNone(self._shell(server)["restart"])

        # Enable, queue while busy, then disable before idle -> pending restart must cancel.
        self._set_self_update(True)
        queued = update.agent_update(server, op="restart", identity="neon", chat="main", reason="test")
        self.assertTrue(queued["ok"])
        self.assertTrue(queued["queued"])
        self.assertIs(queued["interrupt"], False)

        self._set_self_update(False)
        life_stub.busy = set()
        self.assertIsNone(self._shell(server)["restart"])
        self.assertIsNone(update.view(server)["restart"])

    def test_guardrail_2_requires_verified_ready_shell_phase(self):
        server = _FakeServer(self.data_dir)
        self._set_self_update(True)

        # Shell absent.
        res = update.agent_update(server, op="restart", identity="neon", chat="main")
        self.assertFalse(res["ok"])
        self.assertEqual(res["phase"], "unavailable")

        for phase in ("checking", "downloading", "latest", "error", "off"):
            self._shell(server, phase=phase)
            res = update.agent_update(server, op="restart", identity="neon", chat="main")
            self.assertFalse(res["ok"], f"phase={phase} must not allow restart")
            self.assertEqual(res["phase"], phase)

    def test_guardrail_3_waits_for_both_busy_and_owner_active_then_writes_guard(self):
        now = time.time()
        life_stub = SimpleNamespace(
            alive=True,
            busy={"place-harness-policy"},
            facts={"owner_active": True, "desktop_input_seen": now},
            clock=lambda: now,
        )
        server = _FakeServer(self.data_dir, lives={"neon": life_stub}, running=True)
        self._set_self_update(True)
        self._shell(server, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235")

        res = update.agent_update(
            server,
            op="restart",
            identity="neon",
            chat="place-harness-policy",
            reason="install bootstrap build",
        )
        self.assertTrue(res["ok"])
        self.assertIs(res["interrupt"], False)

        # Busy chat blocks handoff.
        self.assertIsNone(self._shell(server)["restart"])
        # Running host session blocks handoff.
        life_stub.busy = set()
        self.assertIsNone(self._shell(server)["restart"])
        # Active physical owner input blocks handoff.
        server._running = False
        self.assertIsNone(self._shell(server)["restart"])

        # Once owner is no longer active, shell receives non-interrupting restart & guard is written.
        life_stub.facts["owner_active"] = False
        reply = self._shell(server)
        self.assertEqual(
            reply["restart"],
            {"chat": "place-harness-policy", "view": None, "interrupt": False},
        )
        # Handed over exactly once.
        self.assertIsNone(self._shell(server)["restart"])

        guard_path = self.data_dir / update.GUARD_FILE
        self.assertTrue(guard_path.is_file())
        guard = json.loads(guard_path.read_text(encoding="utf-8"))
        self.assertEqual(guard["target_version"], "0.88.0-dev.236")
        self.assertEqual(guard["from_version"], "0.88.0-dev.235")
        self.assertEqual(guard["attempts"], 1)
        self.assertEqual(guard["identity"], "neon")
        self.assertEqual(guard["chat"], "place-harness-policy")
        self.assertEqual(guard["reason"], "install bootstrap build")

    def test_version_comparison_handles_dev_builds_and_releases(self):
        self.assertTrue(update._version_reached("0.88.0-dev.236", "0.88.0-dev.236"))
        self.assertTrue(update._version_reached("0.88.0-dev.237", "0.88.0-dev.236"))
        self.assertFalse(update._version_reached("0.88.0-dev.235", "0.88.0-dev.236"))
        self.assertTrue(update._version_reached("0.88.0", "0.88.0-dev.236"))
        self.assertTrue(update._version_reached("0.89.0", "0.88.0"))
        self.assertFalse(update._version_reached("0.88.0", "0.89.0"))

    def test_concurrent_reconcile_self_update_guard_notifies_exactly_once(self):
        self._set_self_update(True)
        guard_path = self.data_dir / update.GUARD_FILE
        guard_path.write_text(
            json.dumps(
                {
                    "target_version": "0.88.0-dev.315",
                    "from_version": "0.88.0-dev.307",
                    "attempts": 1,
                    "identity": "neon",
                    "chat": "main",
                    "reason": "install dev.315",
                    "pid": -1,
                }
            ),
            encoding="utf-8",
        )

        notify_calls: list[tuple[str, dict, bool]] = []

        def _fake_notify(chat, info):
            # Callback must execute strictly after update._lock is released.
            acquired = update._lock.acquire(blocking=False)
            if acquired:
                update._lock.release()
            notify_calls.append((chat, dict(info), acquired))
            return True

        life_stub = SimpleNamespace(alive=True, notify_self_update_resumed=_fake_notify)
        server = _FakeServer(self.data_dir, lives={"neon": life_stub})

        orig_read = update._read_guard

        def _slow_read(srv):
            data = orig_read(srv)
            time.sleep(0.05)
            return data

        barrier = threading.Barrier(2)
        results: list = []

        def _worker():
            barrier.wait(timeout=5.0)
            results.append(update.reconcile_self_update_guard(server, current_version="0.88.0-dev.315"))

        with mock.patch.object(update, "_read_guard", side_effect=_slow_read):
            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

        self.assertEqual(len(notify_calls), 1, f"expected exactly 1 notify call, got {len(notify_calls)}")
        self.assertTrue(notify_calls[0][2], "update._lock must not be held during notify_self_update_resumed callback")
        self.assertEqual(sum(1 for r in results if r is not None), 1)
        self.assertFalse(guard_path.exists())

    def test_concurrent_reconcile_circuit_breaker_trips_exactly_once(self):
        self._set_self_update(True)
        guard_path = self.data_dir / update.GUARD_FILE
        guard_path.write_text(
            json.dumps(
                {
                    "target_version": "0.88.0-dev.315",
                    "from_version": "0.88.0-dev.307",
                    "attempts": update.MAX_FAILED_ATTEMPTS,
                    "identity": "neon",
                    "chat": "main",
                    "reason": "second failed boot",
                    "pid": -1,
                }
            ),
            encoding="utf-8",
        )

        trip_calls: list[tuple[dict, bool]] = []

        def _fake_tripped(info):
            acquired = update._lock.acquire(blocking=False)
            if acquired:
                update._lock.release()
            trip_calls.append((dict(info), acquired))

        life_stub = SimpleNamespace(alive=True, notify_self_update_tripped=_fake_tripped)
        server = _FakeServer(self.data_dir, lives={"neon": life_stub})

        orig_read = update._read_guard

        def _slow_read(srv):
            data = orig_read(srv)
            time.sleep(0.05)
            return data

        barrier = threading.Barrier(2)
        results: list = []

        def _worker():
            barrier.wait(timeout=5.0)
            results.append(update.reconcile_self_update_guard(server, current_version="0.88.0-dev.307"))

        with mock.patch.object(update, "_read_guard", side_effect=_slow_read):
            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)

        self.assertEqual(len(trip_calls), 1, f"expected exactly 1 trip call, got {len(trip_calls)}")
        self.assertTrue(trip_calls[0][1], "update._lock must not be held during notify_self_update_tripped callback")
        self.assertEqual(sum(1 for r in results if r is not None), 1)
        self.assertFalse(update.agent_self_update_enabled(server))
        self.assertFalse(guard_path.exists())

    def test_busy_blocks_idle_restart_during_settling_current_or_started_queued_job(self):
        life_stub = SimpleNamespace(
            alive=True,
            busy=set(),
            _settling={"main"},
            current={},
            _queued={},
            facts={"owner_active": False},
        )
        server = _FakeServer(self.data_dir, lives={"neon": life_stub})
        self._set_self_update(True)
        self._shell(server, phase="ready", version="0.88.0-dev.320", current="0.88.0-dev.319")

        queued = update.agent_update(
            server,
            op="restart",
            identity="neon",
            chat="main",
            reason="install dev.320",
        )
        self.assertTrue(queued["ok"])
        self.assertEqual(queued["waiting_for"]["busy"], [{"identity": "neon", "chat": "main"}])

        # 1. Chat in `_settling` blocks idle restart even though `busy` is empty.
        self.assertEqual(update.busy(server), [{"identity": "neon", "chat": "main"}])
        self.assertIsNone(self._shell(server)["restart"])

        # 2. Chat in `current` blocks idle restart even though `busy` and `_settling` are empty.
        life_stub._settling = set()
        life_stub.current = {"main": SimpleNamespace(id="j1")}
        self.assertEqual(update.busy(server), [{"identity": "neon", "chat": "main"}])
        self.assertIsNone(self._shell(server)["restart"])

        # 3. Started row in `_queued` blocks idle restart even when `busy`, `_settling`, and `current` are empty.
        life_stub.current = {}
        life_stub._queued = {
            "j1": {"id": "j1", "chat": "main", "started": True},
            "j2": {"id": "j2", "chat": "place-other", "started": False},
        }
        self.assertEqual(update.busy(server), [{"identity": "neon", "chat": "main"}])
        self.assertIsNone(self._shell(server)["restart"])

        # Deduplicates chats appearing across multiple active sources.
        life_stub.busy = {"main"}
        life_stub._settling = {"main"}
        life_stub.current = {"main": SimpleNamespace(id="j1")}
        self.assertEqual(update.busy(server), [{"identity": "neon", "chat": "main"}])

        # Once all active/settling/started state clears, idle restart dispatches cleanly.
        life_stub.busy = set()
        life_stub._settling = set()
        life_stub.current = {}
        life_stub._queued = {"j2": {"id": "j2", "chat": "place-other", "started": False}}
        self.assertEqual(update.busy(server), [])
        reply = self._shell(server)
        self.assertEqual(reply["restart"], {"chat": "main", "view": None, "interrupt": False})

if __name__ == "__main__":
    unittest.main()
