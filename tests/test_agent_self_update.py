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
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from harness_app import update
from harness_external_agents.tool_bridge import HostToolServer


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _DummyChat:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class _RecordingChat:
    model = "fake-recording-model"

    def __init__(self, reply: str = "checked post-restart state"):
        self.reply = reply
        self.calls: list[dict] = []

    def complete(self, system, messages, **kwargs):
        from harness.runtime.decision.model import USAGE, ChatReply

        self.calls.append({"system": system, "messages": list(messages)})
        return ChatReply(text=self.reply, usage=dict(USAGE))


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

    def test_life_notify_self_update_resumed_deduplicates_identical_transitions(self):
        life = self._make_life("neon")
        submitted = []
        life._submit = lambda job, persist=True: submitted.append((job, persist))

        info1 = {
            "version": "0.88.0-dev.315",
            "from_version": "0.88.0-dev.307",
            "reason": "upgrade to dev.315",
        }
        self.assertTrue(life.notify_self_update_resumed(MAIN, info1))
        self.assertFalse(life.notify_self_update_resumed(MAIN, info1))

        self_updated_rows = [
            r for r in life.chats.read(MAIN)
            if r.get("event") == "life" and r.get("state") == "self_updated"
        ]
        self.assertEqual(len(self_updated_rows), 1)
        self.assertEqual(len(submitted), 1)
        ev = submitted[0][0].data["resume_events"][0]
        self.assertNotIn("instruction", ev)

        # Distinct version transition is still accepted.
        info2 = {
            "version": "0.88.0-dev.316",
            "from_version": "0.88.0-dev.315",
            "reason": "upgrade to dev.316",
        }
        self.assertTrue(life.notify_self_update_resumed(MAIN, info2))
        self.assertEqual(len(submitted), 2)

    def test_self_update_resume_renders_objective_metadata_and_stays_private_by_default(self):
        recorder = _RecordingChat("Verified post-restart state silently.")
        life = Life(
            Identity("neon-su-meta"),
            model=lambda *a, **k: recorder,
            orient_on_start=False,
        )
        life.start()
        self._lives.append(life)

        assemble_calls: list[tuple[dict, str]] = []
        orig_assemble = life.assemble_context

        def _spy_assemble(chat, action, **kwargs):
            assemble_calls.append((dict(action), str(kwargs.get("job_kind") or "")))
            return orig_assemble(chat, action, **kwargs)

        life.assemble_context = _spy_assemble

        info = {
            "version": "0.88.0-dev.315",
            "from_version": "0.88.0-dev.307",
            "reason": "install dev.315 fixes",
        }
        self.assertTrue(life.notify_self_update_resumed(MAIN, info))

        deadline = time.time() + 10.0
        while time.time() < deadline:
            rows = life.chats.read(MAIN)
            if any(r.get("event") in ("done", "reply") for r in rows):
                break
            time.sleep(0.05)

        self.assertEqual(len(recorder.calls), 1)
        self.assertTrue(assemble_calls, "Life.notes() must assemble context for self-update wake")
        self.assertEqual(assemble_calls[0][0].get("verb"), "wake")
        self.assertEqual(assemble_calls[0][1], "wake")
        flat = "\n".join(str(m.get("content") or "") for m in recorder.calls[0]["messages"])
        self.assertIn("[Wake: resumed after host restart]", flat)
        self.assertIn('"self_update": true', flat)
        self.assertIn("0.88.0-dev.315", flat)
        self.assertIn("0.88.0-dev.307", flat)
        self.assertIn("install dev.315 fixes", flat)
        self.assertNotIn('"instruction"', flat)
        self.assertNotIn("Verify your post-restart state", flat)

        rows = life.chats.read(MAIN)
        reply_rows = [r for r in rows if r.get("event") == "reply"]
        done_rows = [r for r in rows if r.get("event") == "done"]
        self.assertEqual(len(reply_rows), 0, "self-update autonomous wake must stay private by default")
        self.assertEqual(len(done_rows), 1)

    def test_interrupted_owner_restart_resume_renders_objective_metadata_and_keeps_direct_reply(self):
        recorder = _RecordingChat("Continued and finished the interrupted task.")
        life = Life(
            Identity("neon-owner-resume"),
            model=lambda *a, **k: recorder,
            orient_on_start=False,
        )
        life.start()
        self._lives.append(life)

        sess = life._session(MAIN)
        legacy_resume_event = {
            "kind": "resumed_after_restart",
            "scope": "life",
            "time": time.time(),
            "reason": "host restarted during turn",
            "interrupted_request": "finish the migration script",
            "instruction": "Legacy scripted instruction that must be stripped.",
        }
        ans = sess.wake(["resumed_after_restart"], [legacy_resume_event])
        self.assertEqual(ans, "Continued and finished the interrupted task.")
        self.assertEqual(len(recorder.calls), 1)
        flat = "\n".join(str(m.get("content") or "") for m in recorder.calls[0]["messages"])
        self.assertIn("[Wake: resumed after host restart]", flat)
        self.assertIn("host restarted during turn", flat)
        self.assertIn("finish the migration script", flat)
        self.assertNotIn('"instruction"', flat)
        self.assertNotIn("Legacy scripted instruction that must be stripped.", flat)

        reply_rows = [r for r in life.chats.read(MAIN) if r.get("event") == "reply"]
        self.assertEqual(len(reply_rows), 1)
        self.assertEqual(reply_rows[0]["text"], "Continued and finished the interrupted task.")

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

    def test_work_flushes_started_job_before_leaving_busy_and_prevents_spurious_interrupted_wake(self):
        recorder = _RecordingChat("All done, ready to restart.")
        life = Life(
            Identity("neon-settle-race"),
            model=lambda *a, **k: recorder,
            orient_on_start=False,
        )
        life.start()
        self._lives.append(life)
        server = _FakeServer(self.data_dir, lives={"neon-settle-race": life})

        observed: list[dict] = []
        orig_over = life._over
        orig_persist = life._persist
        persist_calls_during_over: list[int] = []
        in_over = [False]

        def _spy_persist():
            if in_over[0]:
                persist_calls_during_over.append(1)
            return orig_persist()

        def _spy_over(chat, job, *, notify: bool = True):
            disk_state = json.loads(life.state_path.read_text(encoding="utf-8")) if life.state_path.is_file() else {}
            observed.append(
                {
                    "chat": chat,
                    "job_id": job.id,
                    "in_busy": chat in life.busy,
                    "in_settling": chat in life._settling,
                    "in_current": chat in life.current,
                    "update_busy": update.busy(server),
                    "mem_queued_ids": set(life._queued.keys()),
                    "disk_started_rows": [r for r in (disk_state.get("queue") or []) if r.get("started")],
                    "disk_state_snapshot": disk_state,
                }
            )
            in_over[0] = True
            try:
                return orig_over(chat, job, notify=notify)
            finally:
                in_over[0] = False

        life._persist = _spy_persist
        life._over = _spy_over

        life.say(MAIN, "finish turn before self-update restart", wait=True)

        self.assertEqual(len(observed), 1)
        snap = observed[0]
        self.assertFalse(snap["in_busy"], "spy must observe state immediately after busy.discard(chat)")
        self.assertTrue(snap["in_settling"])
        self.assertTrue(snap["in_current"])
        self.assertEqual(
            snap["update_busy"],
            [{"identity": "neon-settle-race", "chat": MAIN}],
            "update.busy() must still block restart while Life._work is settling",
        )
        self.assertNotIn(
            snap["job_id"],
            snap["mem_queued_ids"],
            "finished job must be popped from life._queued before leaving busy",
        )
        self.assertEqual(
            snap["disk_started_rows"],
            [],
            "life-state.json must have zero started=True rows once chat leaves busy",
        )
        self.assertEqual(
            len(persist_calls_during_over),
            0,
            "idempotent _forget() inside _over() must not trigger a redundant disk write",
        )

        # Simulate an abrupt restart using the exact on-disk life-state.json observed right after busy.discard().
        life.close()
        self._lives.remove(life)
        life.state_path.write_text(json.dumps(snap["disk_state_snapshot"]), encoding="utf-8")

        restarted = Life(
            Identity("neon-settle-race"),
            model=lambda *a, **k: _RecordingChat("should not wake"),
            orient_on_start=False,
        )
        self.assertEqual(
            restarted._interrupted_on_boot,
            [],
            "restarting right after busy.discard must not see stale started=True rows",
        )
        recovered = restarted._recover_interrupted()
        self.assertEqual(
            recovered,
            [],
            "restarting right after busy.discard must not emit spurious interrupted wakes",
        )
        restarted.close()


if __name__ == "__main__":
    unittest.main()
