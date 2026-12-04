"""Regression tests for Wave 4 TUI polish, generation guards, scopes, task_step, and copy alignment."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import helpers  # noqa: F401
from harness.tui import agent as life, connectors
from harness.tui.chat import Chat


class _StubHost:
    def __init__(self, records=None, diff_reply=None):
        self.records = list(records or [])
        self.diff_reply = diff_reply or {"folder": "/repo", "branch": "main", "files": []}
        self.posts = []

    def get(self, path):
        if path.startswith("/api/agent/chat?"):
            return {"records": list(self.records), "meta": {}}
        if path.startswith("/api/app/place_changes?"):
            return dict(self.diff_reply)
        return {}

    def post(self, path, body=None):
        self.posts.append((path, dict(body or {})))
        if path == "/api/agent/approvals":
            req_id = body.get("id") or body.get("code")
            return {"id": req_id, "state": "approved" if body.get("accept") else "rejected",
                    "handled_elsewhere": False, "scope": body.get("scope")}
        if path == "/api/agent/new_chat":
            return {"chat": "chat-new"}
        if path == "/api/agent/compact":
            return {"compacted": False}
        return {"ok": True}


def _bare_chat(**attrs):
    chat = Chat.__new__(Chat)
    chat.generation = 1
    chat.status = "IDLE"
    chat.level = "ask_each"
    chat.exec_mode = "auto"
    chat.model = "claude-sonnet"
    chat.model_effort = None
    chat.model_options = None
    chat.identity = {"id": "default", "name": "Default"}
    chat.host = None
    chat.conversation = None
    chat.start = None
    chat.ask = None
    chat.live = None
    chat.queue = {"held": False, "running": None, "queued": []}
    chat.context = None
    chat.since = None
    chat.seen = []
    chat.answers = []
    chat.interrupted = False
    chat.answered = False
    chat.last_sent = None
    chat.starting = None
    chat.pending_artifacts = {}
    chat.task_step = None
    chat._last_task_step = None
    chat.lanes = SimpleNamespace(add=lambda _r: None)
    chat.notes = []
    chat.problems = []
    chat.printed = []
    chat.switched = []
    chat.note = lambda text, style="dim": chat.notes.append((text, style))
    chat.problem = lambda error, lead="": chat.problems.append((error, lead))
    chat._print = lambda *items: chat.printed.extend(items)
    chat._later = lambda fn, *args: fn(*args)
    chat._switch = lambda host, cid, title=None: chat.switched.append((cid, title))
    chat.app = SimpleNamespace(invalidate=lambda: None)
    chat.keymap = SimpleNamespace(key=lambda action: "esc" if action == "chat:cancel" else "shift+tab" if action == "chat:cycleMode" else None,
                                  of=lambda _action: [])
    for key, value in attrs.items():
        setattr(chat, key, value)
    return chat


class TaskStepRenderingTests(unittest.TestCase):
    def test_lines_formats_think_and_seconds(self):
        cell = life.lines({"event": "task_step", "kind": "cell", "number": 3, "code": "git status", "status": "ok", "seconds": 1.25})
        self.assertEqual(cell, [("  ✓ #3 git status · 1.2s", "dim")])

        skill = life.lines({"event": "task_step", "kind": "skill", "label": "run_tests", "ok": True, "seconds": 0.4})
        self.assertEqual(skill, [("  ✓ run_tests (400ms)", "dim")])

        think_live = life.lines({"event": "task_step", "kind": "think", "call": 2, "model": "anthropic/claude-sonnet"})
        self.assertEqual(think_live, [("  · Thinking #2 · claude-sonnet", "dim")])

        think_hist = life.lines({"event": "task_step", "kind": "think", "call": 2, "model": "anthropic/claude-sonnet", "history": True})
        self.assertEqual(think_hist, [])

    def test_live_task_step_updates_working_bar_and_deduplicates_scrollback(self):
        host = _StubHost()
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")
        chat = _bare_chat(conversation=conv, status="RUNNING", since=time.time())

        # Live think goes to status line without printing to scrollback.
        chat._agent_show({"event": "task_step", "kind": "think", "call": 1, "model": "anthropic/claude-sonnet"})
        self.assertEqual(chat.printed, [])
        self.assertIn("Thinking #1", chat.task_step)
        working_text = "".join(t for _, t in chat._working())
        self.assertIn("Thinking #1", working_text)

        # Repeated identical live task_step events are deduplicated in scrollback.
        step = {"event": "task_step", "kind": "status", "label": "Running tests"}
        chat._agent_show(step)
        chat._agent_show(step)
        self.assertEqual(len(chat.printed), 1)

        # Distinct cell step prints with seconds, and turn end clears task_step.
        chat._agent_show({"event": "task_step", "kind": "cell", "number": 1, "code": "pytest", "status": "ok", "seconds": 2.3})
        self.assertEqual(len(chat.printed), 2)
        self.assertIn("2.3s", chat.printed[-1].plain)

        chat._agent_show({"event": "reply", "text": "Done"})
        self.assertIsNone(chat.task_step)
        self.assertIsNone(chat._last_task_step)


class HistoricalInterruptedTests(unittest.TestCase):
    def test_historical_interrupted_omits_live_prompt(self):
        hist = life.lines({"event": "interrupted", "reason": "stopped", "text": "Partial", "history": True})
        self.assertEqual(hist[0], ("answer", "Partial"))
        self.assertEqual(hist[1][0], "⎿  Interrupted")
        self.assertNotIn("What should it do instead?", hist[1][0])
        self.assertNotIn("Continue", hist[1][0])

        hist_resumable_old = life.lines({"event": "interrupted", "reason": "host quit", "resumable_run": True, "history": True})
        self.assertEqual(hist_resumable_old[0][0], "⎿  Interrupted (host quit)")

        tail_resumable = life.lines({"event": "interrupted", "reason": "host quit", "resumable_run": True,
                                     "history": True, "is_latest": True})
        self.assertIn("Continue", tail_resumable[0][0])

    def test_records_only_marks_trailing_interrupted_as_latest(self):
        records = [
            {"seq": 1, "event": "user", "text": "hi"},
            {"seq": 2, "event": "interrupted", "reason": "stopped", "resumable_run": True},
            {"seq": 3, "event": "user", "text": "next"},
            {"seq": 4, "event": "reply", "text": "ok"},
        ]
        host = _StubHost(records=records)
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")
        stop = threading.Event()
        stop.set()
        emitted = list(conv.records(stop))
        intr = [r for r in emitted if r.get("event") == "interrupted"]
        self.assertEqual(len(intr), 1)
        self.assertFalse(intr[0].get("is_latest", False))

        # When interrupted is the latest shown record, is_latest is True.
        host2 = _StubHost(records=[{"seq": 1, "event": "user", "text": "hi"},
                                   {"seq": 2, "event": "interrupted", "reason": "stopped", "resumable_run": True},
                                   {"seq": 3, "event": "checkpoint"}])
        conv2 = life.AgentChat(host2, {"id": "default", "name": "Default"}, "main")
        emitted2 = list(conv2.records(stop))
        intr2 = [r for r in emitted2 if r.get("event") == "interrupted"]
        self.assertEqual(len(intr2), 1)
        self.assertTrue(intr2[0].get("is_latest"))


class ApproveScopeTests(unittest.TestCase):
    def test_confirm_preserves_valid_scopes_and_rejects_invalid(self):
        host = _StubHost()
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")

        for req_id, remember, expected in (("apr_000000000001", None, "once"), ("apr_000000000002", "once", "once"), ("apr_000000000003", "step", "once"),
                                           ("apr_000000000004", "session", "session"), ("apr_000000000005", "always", "always")):
            conv.pending[req_id] = {"id": req_id, "state": "waiting"}
            conv.confirm(True, remember=remember, request_id=req_id)
        posted = [(body["id"], body["scope"]) for path, body in host.posts if path == "/api/agent/approvals"]
        self.assertEqual(posted, [("apr_000000000001", "once"), ("apr_000000000002", "once"), ("apr_000000000003", "once"), ("apr_000000000004", "session"), ("apr_000000000005", "always")])

        conv.pending["apr_000000000006"] = {"id": "apr_000000000006", "state": "waiting"}
        with self.assertRaises(ValueError):
            conv.confirm(True, remember="bogus", request_id="apr_000000000006")

    def test_dispatch_approve_parses_scope_and_reason(self):
        host = _StubHost()
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")
        conv.pending["apr_000000000009"] = {"id": "apr_000000000009", "state": "waiting"}
        chat = _bare_chat(conversation=conv, ask={"request_id": "apr_000000000009", "options": [("once", "Allow once")]})
        chat._asked = lambda _a: setattr(chat, "ask", None)
        done = threading.Event()
        orig_bg = chat._background

        def sync_bg(fn, *args):
            fn(*args)
            done.set()

        chat._background = sync_bg
        chat.submit("/approve always safe repo")
        self.assertTrue(done.is_set())
        self.assertEqual(host.posts[-1], ("/api/agent/approvals", {"identity": "default", "id": "apr_000000000009",
                                                                   "accept": True, "reason": "safe repo", "scope": "always"}))


class GenerationGuardTests(unittest.TestCase):
    def test_background_error_suppressed_after_generation_change(self):
        chat = _bare_chat(generation=5)
        started = threading.Event()
        proceed = threading.Event()

        def failing():
            started.set()
            proceed.wait(2)
            raise RuntimeError("stale boom")

        chat._background(failing)
        self.assertTrue(started.wait(2))
        chat.generation = 6
        proceed.set()
        time.sleep(0.05)
        self.assertEqual(chat.problems, [])

    def test_stale_callbacks_in_commands_skip_ui_mutations(self):
        gate = threading.Event()
        entered = threading.Event()

        class BlockingHost(_StubHost):
            def post(self, path, body=None):
                entered.set()
                gate.wait(2)
                return super().post(path, body)

            def get(self, path):
                entered.set()
                gate.wait(2)
                return super().get(path)

        host = BlockingHost()
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")
        chat = _bare_chat(conversation=conv, generation=10)

        # /mode stale note suppressed
        chat.do_mode("plan")
        self.assertTrue(entered.wait(2))
        chat.generation = 11
        gate.set()
        time.sleep(0.05)
        self.assertEqual(chat.notes, [])

        # /clear stale switch suppressed
        entered.clear()
        gate.clear()
        chat.do_clear("")
        self.assertTrue(entered.wait(2))
        chat.generation = 12
        gate.set()
        time.sleep(0.05)
        self.assertEqual(chat.switched, [])

        # /diff stale print suppressed
        entered.clear()
        gate.clear()
        chat.do_diff("")
        self.assertTrue(entered.wait(2))
        chat.generation = 13
        gate.set()
        time.sleep(0.05)
        self.assertEqual(chat.printed, [])


class ConnectorsAndStatusAndFirstTests(unittest.TestCase):
    def test_connectors_listing_handles_unexpected_signed_in_values(self):
        rows, _, _ = connectors.listing({
            "channels": None,
            "mcp": {"servers": []},
            "acp": {"agents": [
                {"id": "a1", "name": "Weird", "source": "found", "state": "connected", "signed_in": "unknown"},
                {"id": "a2", "name": "NoHint", "source": "found", "state": "connected", "signed_in": False},
            ]},
            "skills": None,
        })
        joined = "\n".join(rows)
        self.assertIn("Weird", joined)
        self.assertIn("not signed in", joined)
        self.assertIn("the-harness --identity ID", joined)

    def test_status_lines_shows_execution_mode_in_agent_mode(self):
        host = _StubHost()
        conv = life.AgentChat(host, {"id": "default", "name": "Default"}, "main")
        conv.mode = "plan"
        chat = _bare_chat(conversation=conv, host=None)
        chat._host = lambda start=False: None
        lines = chat._status_lines()
        self.assertTrue(any("Mode" in line and "plan" in line and "/mode" in line for line in lines), lines)
        self.assertFalse(any("Approvals" in line for line in lines), lines)

    def test_first_preferences_step_respects_explicit_identity_scope(self):
        from harness import settings
        from harness.tui import first

        if "agent" not in settings.SCHEMA:
            self.skipTest("agent package not active")

        saved_identity = {}

        class FakeIdentity:
            def set_setting(self, key, value, section_name="agent"):
                saved_identity[f"{section_name}.{key}"] = value

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            answers = iter(["10", "2", "100", "14"])
            with mock.patch.object(first, "prompt", side_effect=lambda *_a, **_k: next(answers)),                     mock.patch.object(first, "select", return_value=2),                     mock.patch.object(first, "say"):
                first.preferences_step(directory, identity=FakeIdentity())
            self.assertEqual(saved_identity["agent.daily_budget"], 10.0)
            self.assertEqual(saved_identity["agent.reserve"], 2.0)
            self.assertEqual(saved_identity["agent.daily_calls"], 100)
            self.assertEqual(saved_identity["agent.proactive"], "on")
            self.assertEqual(saved_identity["agent.keep_days"], 14)
            # Global config.toml should NOT be silently overwritten for identity-scoped keys when identity is given.
            self.assertEqual(settings.Settings(directory).get()["agent"]["daily_budget"], 0.0)


if __name__ == "__main__":
    unittest.main()
