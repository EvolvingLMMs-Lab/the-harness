"""Regression and contract tests for L4-controlled autonomous desktop self-update (`app.agent_self_update`
and `life__app_update`)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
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
from harness_agent.chats import MAIN
from harness_agent.life import Life
from harness_agent.state import Identity
from harness_app import update
from harness_external_agents.tool_bridge import HostToolServer


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _DummyChat:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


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

    def _make_life(self, name: str = "neon", *, app_update_handler=None) -> Life:
        life = Life(
            Identity(name),
            model=lambda *a, **k: _DummyChat(),
            orient_on_start=False,
            app_update_handler=app_update_handler,
        )
        life.start()
        self._lives.append(life)
        return life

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

    def test_mcp_tool_schema_compact_and_private_scope_only(self):
        server = _FakeServer(self.data_dir)
        life = self._make_life(
            "neon",
            app_update_handler=lambda **kw: update.agent_update(server, **kw),
        )
        server.background["agent"].lives["neon"] = life

        # Private main chat exposes life__app_update under 800 B.
        sess = life._session(MAIN)
        fake_run = SimpleNamespace(browser_acquirer=lambda: None, native_agent=False)
        srv = HostToolServer(sess._host_tools(fake_run))
        try:
            descs = {d["name"]: d for d in srv.list_descriptors()}
        finally:
            srv.close()
        self.assertIn("life__app_update", descs)
        self.assertLess(_byte_len(descs["life__app_update"]), 800)

        # authority == "other" hides life__app_update.
        sess.authority = "other"
        self.assertNotIn("app_update", sess._life_tools())
        life.levels[MAIN] = "other"
        denied_other = life.app_update(MAIN, {"op": "status"})
        self.assertIn("error", denied_other)
        life.levels.pop(MAIN, None)

        # Shared Commons room hides life__app_update AND refuses direct calls.
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", place="commons", thing="room:lounge", title="Commons · lounge")
        room_sess = life._session(room_chat)
        self.assertNotIn("app_update", room_sess._life_tools())
        denied_room = life.app_update(room_chat, {"op": "restart"})
        self.assertIn("error", denied_room)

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

    def test_guardrail_4_post_restart_success_clears_guard_and_wakes_chat(self):
        self._set_self_update(True)
        guard_path = self.data_dir / update.GUARD_FILE
        guard_path.write_text(
            json.dumps(
                {
                    "target_version": "0.88.0-dev.236",
                    "from_version": "0.88.0-dev.235",
                    "attempts": 1,
                    "identity": "neon",
                    "chat": "place-harness-policy",
                    "reason": "Phase 0 bootstrap",
                    "pid": -1,
                }
            ),
            encoding="utf-8",
        )

        life = self._make_life("neon")
        submitted = []
        life._submit = lambda job, persist=True: submitted.append((job, persist))
        server = _FakeServer(self.data_dir, lives={"neon": life})

        # Simulate new process boot where shell reports running version == target_version.
        self._shell(server, phase="latest", version="", current="0.88.0-dev.236")

        self.assertFalse(guard_path.exists())
        self.assertEqual(len(submitted), 1)
        job, persist = submitted[0]
        self.assertTrue(persist)
        self.assertEqual(job.kind, "wake")
        self.assertEqual(job.chat, "place-harness-policy")
        self.assertEqual(job.data["why"], ["resumed_after_restart"])
        self.assertEqual(job.data["whose"], "own")
        resume_events = job.data["resume_events"]
        self.assertEqual(len(resume_events), 1)
        self.assertTrue(resume_events[0]["self_update"])
        self.assertEqual(resume_events[0]["version"], "0.88.0-dev.236")
        self.assertEqual(resume_events[0]["from_version"], "0.88.0-dev.235")

    def test_guardrail_4_circuit_breaker_trips_after_two_failed_restarts(self):
        self._set_self_update(True)
        life = self._make_life("neon")
        server = _FakeServer(self.data_dir, lives={"neon": life})
        guard_path = self.data_dir / update.GUARD_FILE

        # Attempt 1: dispatched, then simulated reboot STILL on old version -> stays enabled with attempts=1.
        guard_path.write_text(
            json.dumps(
                {
                    "target_version": "0.88.0-dev.236",
                    "from_version": "0.88.0-dev.235",
                    "attempts": 1,
                    "identity": "neon",
                    "chat": "main",
                    "reason": "first try",
                    "pid": -1,
                }
            ),
            encoding="utf-8",
        )
        res1 = update.reconcile_self_update_guard(server, current_version="0.88.0-dev.235")
        self.assertEqual(res1["status"], "failed_attempt")
        self.assertEqual(res1["attempts"], 1)
        self.assertTrue(update.agent_self_update_enabled(server))
        self.assertTrue(guard_path.is_file())

        # Attempt 2: agent queues restart again -> shell hands off -> guard now has attempts=2.
        update.reset()
        self._shell(server, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235")
        q2 = update.agent_update(server, op="restart", identity="neon", chat="main", reason="second try")
        self.assertTrue(q2["ok"])
        reply2 = self._shell(server, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235")
        self.assertIsNotNone(reply2["restart"])
        self.assertEqual(json.loads(guard_path.read_text(encoding="utf-8"))["attempts"], 2)

        # Simulate reboot #2 STILL on old version (different pid -> force via reset + pid=-1).
        g = json.loads(guard_path.read_text(encoding="utf-8"))
        g["pid"] = -1
        guard_path.write_text(json.dumps(g), encoding="utf-8")
        update.reset()
        self._shell(server, phase="ready", version="0.88.0-dev.236", current="0.88.0-dev.235")

        # Circuit breaker must have auto-disabled app.agent_self_update, cleared guard, and alerted owner in main!
        self.assertFalse(update.agent_self_update_enabled(server))
        self.assertFalse(guard_path.exists())
        main_rows = life.chats.read(MAIN)
        self.assertTrue(
            any(r.get("event") == "life" and r.get("state") == "self_update_circuit_breaker" for r in main_rows)
        )
        self.assertTrue(
            any(r.get("event") == "reminder" and "automatically turned off" in str(r.get("text") or "") for r in main_rows)
        )
        # Subsequent autonomous restart attempt is refused.
        refused = update.agent_update(server, op="restart", identity="neon", chat="main")
        self.assertFalse(refused["ok"])


if __name__ == "__main__":
    unittest.main()
