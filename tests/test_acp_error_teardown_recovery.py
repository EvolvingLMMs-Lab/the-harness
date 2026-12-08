"""Regression tests for ACP turn-error teardown, Session._ensure_run() recovery, and ACP error classification."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(ROOT / "tests"),
    str(ROOT / "src"),
    str(ROOT / "packages" / "agent"),
    str(ROOT / "packages" / "external-agents"),
    str(ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401
from harness.sdk import Trace  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402
from harness_agent.places.chats import Chats  # noqa: E402
from harness_agent.runtime.session import Session  # noqa: E402
from harness_agent.tree.policy_compiler import (  # noqa: E402
    classify_error,
    classify_error_kind,
    is_error_recoverable,
)
from harness_external_agents.acp import AUTH_REQUIRED, AcpError  # noqa: E402
from harness_external_agents.acp_runtime import SharedPeerPool  # noqa: E402
from harness_external_agents.conversation import AcpConversationRun  # noqa: E402


ACP_ERROR_STUB = r'''
import json, os, sys

log_path = sys.argv[1]
pid = os.getpid()

def log(entry):
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"pid": pid, **entry}, ensure_ascii=False) + "\n")

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

log({"event": "started"})
counter = 0
poisoned = False

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    if "method" not in msg:
        continue
    method = msg["method"]
    params = msg.get("params") or {}
    ident = msg.get("id")
    log({"method": method})

    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": ident,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "loadSession": True,
                    "sessionCapabilities": {"resume": {}, "close": {}},
                },
            },
        })
    elif method == "session/new":
        counter += 1
        sid = f"sess-{pid}-{counter}"
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/resume":
        sid = params.get("sessionId")
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "session/prompt":
        sid = params["sessionId"]
        text = "\n".join(b.get("text", "") for b in params.get("prompt") or [] if b.get("type") == "text")
        if "FAIL_TURN" in text or "POISON_PROCESS" in text or poisoned:
            if "POISON_PROCESS" in text:
                poisoned = True
            send({
                "jsonrpc": "2.0",
                "id": ident,
                "error": {"code": -32603, "message": f"internal error on pid={pid}"},
            })
            continue
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"ok:pid={pid}:sid={sid}"},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": ident,
            "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 5}},
        })
'''


class _DummyConfig:
    provider = "acp"
    model = "default"
    thinking_effort = None


class _DummyModel:
    model = "default"
    images = False


class AcpErrorTeardownRecoveryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.stub = self.root / "acp_error_stub.py"
        self.stub.write_text(ACP_ERROR_STUB, encoding="utf-8")
        self.log_path = self.root / "stub.jsonl"
        self.pool = SharedPeerPool()

    def tearDown(self):
        self.pool.close_all()
        self._tmp.cleanup()

    def _stub_events(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _start_run(self, run: AcpConversationRun) -> threading.Thread:
        ready = threading.Event()

        def _on_trace(row):
            if row.get("event") == "state" and row.get("status") in ("IDLE", "ERROR", "FINISHED"):
                ready.set()

        run.trace.subscribe(_on_trace)
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(timeout=15), "ACP runner did not become ready")
        return thread

    def test_01_acp_run_exits_immediately_on_turn_error_and_tears_down_dedicated_peer(self):
        project_dir = self.root / "proj-err"
        project_dir.mkdir()
        run_dir = self.root / "run-err"

        run = AcpConversationRun(
            _DummyConfig(),
            run_dir,
            [sys.executable, str(self.stub), str(self.log_path)],
            cwd=project_dir,
            peer_pool=self.pool,
        )
        run.host_tools = {"ping": (lambda: {"ok": True}, "ping tool")}
        run.idle_hibernate_seconds = 300.0

        trace_states: list[dict] = []
        run.trace.subscribe(
            lambda row: trace_states.append(dict(row)) if row.get("event") == "state" else None
        )
        done_ev = threading.Event()
        outcomes: list[tuple[str, object]] = []
        run.on_turn_done = lambda reason, exc: (outcomes.append((reason, exc)), done_ev.set())

        thread = self._start_run(run)
        try:
            self.assertTrue(run._dedicated_peer)
            dedicated_shared = run._shared_peer
            self.assertIsNotNone(dedicated_shared)
            self.assertIsNotNone(run._tool_server)
            self.assertEqual(len(self.pool._peers), 1)

            started = time.monotonic()
            run.send_message("FAIL_TURN")
            self.assertTrue(done_ev.wait(timeout=10), "turn error callback did not fire")
            self.assertEqual(outcomes[0][0], "error")
            self.assertIsInstance(outcomes[0][1], AcpError)

            # Thread must exit promptly (< 2s), NOT wait 300s in idle hibernation.
            thread.join(timeout=2.0)
            elapsed = time.monotonic() - started
            self.assertFalse(
                thread.is_alive(),
                f"ACP error thread remained alive for {elapsed:.2f}s instead of tearing down immediately",
            )
            self.assertLess(elapsed, 2.0)
            self.assertEqual(run.status, "ERROR")
            self.assertTrue(
                any(row.get("status") == "ERROR" for row in trace_states),
                f"expected terminal ERROR state event, got {trace_states}",
            )
            # Teardown must have closed HostToolServer and released/closed the dedicated peer.
            self.assertIsNone(run._tool_server)
            self.assertIsNone(run._session_id)
            self.assertIsNone(run._shared_peer)
            self.assertEqual(len(self.pool._peers), 0)
            self.assertIsNone(dedicated_shared._peer)
        finally:
            if thread.is_alive():
                run.close()
                thread.join(timeout=5.0)

    def test_02_session_ensure_run_recovers_with_fresh_dedicated_peer_after_turn_error(self):
        env_home = str(self.root / "home-e2e")
        with mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            project_dir = self.root / "proj-e2e"
            project_dir.mkdir()
            created_runs: list[AcpConversationRun] = []

            def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                run = AcpConversationRun(
                    _DummyConfig(),
                    run_dir,
                    [sys.executable, str(self.stub), str(self.log_path)],
                    cwd=project_dir,
                    restore=restore,
                    authority=authority,
                    peer_pool=self.pool,
                )
                created_runs.append(run)
                return run, (lambda: None), (lambda: None)

            sess = Session(
                identity,
                _DummyModel(),
                session="main",
                chats=chats,
                runner_factory=runner_factory,
                idle_hibernate_seconds=300.0,
            )
            try:
                started = time.monotonic()
                with self.assertRaises(AcpError):
                    sess.turn("POISON_PROCESS")

                self.assertEqual(len(created_runs), 1)
                first_run = created_runs[0]
                self.assertEqual(first_run.status, "ERROR")

                # Second turn immediately after failure must tear down/wait for the damaged
                # dedicated peer and recover on a brand-new ACP peer process.
                reply = sess.turn("hello after error")
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 15.0)
                self.assertEqual(len(created_runs), 2)
                self.assertTrue(reply.startswith("ok:pid="), f"unexpected reply: {reply!r}")

                started_pids = [e["pid"] for e in self._stub_events() if e.get("event") == "started"]
                self.assertEqual(
                    len(started_pids),
                    2,
                    f"expected a fresh ACP peer subprocess on recovery, got started_pids={started_pids}",
                )
                self.assertNotEqual(started_pids[0], started_pids[1])
                self.assertIn(f"ok:pid={started_pids[1]}:", reply)
            finally:
                sess.close()
                chats.close()

    def test_03_session_ensure_run_closes_and_joins_alive_error_thread_before_new_run(self):
        env_home = str(self.root / "home-slow")
        with mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            identity = Identity("default", create=True)
            chats = Chats(identity)
            lifecycle: list[str] = []
            active_peer: dict[str, object] = {"instance": None}

            class _SlowTeardownRun:
                native_agent = True

                def __init__(self, run_id: int, run_dir: Path):
                    self.run_id = run_id
                    self.status = "STARTING"
                    self.trace = Trace(run_dir, append=run_dir.exists())
                    self.on_turn_done = None
                    self.on_live = None
                    self.host_tools = {}
                    self.action_guard = None
                    self.chat = None
                    self.turn_whose = "owner"
                    self.authority = "owner"
                    self.chat_mode = "auto"
                    self.shared_room = False
                    self.is_worker = False
                    self.allow_native_python = True
                    self.spending_source = None
                    self.system_extra = ""
                    self.turn_context = None
                    self.approval_handler = None
                    self.idle_hibernate_seconds = 300.0
                    self.messages: list[dict] = []
                    self.summary: dict[str, object] = {}
                    self._inbox: list[str] = []
                    self._wake = threading.Event()
                    self._close_ev = threading.Event()
                    self.close_called = False
                    self.peer_token = None

                def send_message(self, text: str, files=()):
                    self._inbox.append(text)
                    self._wake.set()

                def close(self):
                    self.close_called = True
                    lifecycle.append(f"run{self.run_id}_close_called")
                    self._close_ev.set()
                    self._wake.set()

                def run(self):
                    if active_peer["instance"] is None:
                        active_peer["instance"] = {"id": f"peer-{self.run_id}", "damaged": False}
                    self.peer_token = active_peer["instance"]
                    lifecycle.append(f"run{self.run_id}_acquired_{self.peer_token['id']}")
                    self.status = "IDLE"
                    self.trace.emit("state", status="IDLE", reason="ready")
                    try:
                        while not self._close_ev.is_set():
                            self._wake.wait(timeout=0.05)
                            self._wake.clear()
                            if not self._inbox:
                                continue
                            msg = self._inbox.pop(0)
                            if "TRIGGER_ERROR" in msg:
                                self.peer_token["damaged"] = True
                                self.status = "ERROR"
                                if callable(self.on_turn_done):
                                    self.on_turn_done("error", AcpError(-32603, "damaged peer"))
                                # Stay alive until close() is explicitly called (simulating a
                                # slow/stalled ERROR thread finishing teardown).
                                self._close_ev.wait(timeout=3.0)
                                time.sleep(0.15)
                                break
                            if self.peer_token["damaged"]:
                                self.status = "ERROR"
                                if callable(self.on_turn_done):
                                    self.on_turn_done("error", AcpError(-32603, "reused damaged peer"))
                                break
                            self.status = "IDLE"
                            if callable(self.on_turn_done):
                                self.on_turn_done("reply", f"healthy:{self.peer_token['id']}")
                    finally:
                        # Teardown releases the shared peer slot.
                        if active_peer["instance"] is self.peer_token:
                            active_peer["instance"] = None
                        lifecycle.append(f"run{self.run_id}_teardown_done")

            runs: list[_SlowTeardownRun] = []

            def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
                run_id = len(runs) + 1
                lifecycle.append(f"run{run_id}_created")
                run = _SlowTeardownRun(run_id, run_dir)
                runs.append(run)
                return run, (lambda: None), (lambda: None)

            sess = Session(
                identity,
                _DummyModel(),
                session="main",
                chats=chats,
                runner_factory=runner_factory,
                idle_hibernate_seconds=300.0,
            )
            try:
                with self.assertRaises(AcpError):
                    sess.turn("TRIGGER_ERROR")

                self.assertEqual(len(runs), 1)
                first_run = runs[0]
                first_thread = sess._task_thread
                self.assertIsNotNone(first_thread)
                self.assertTrue(first_thread.is_alive(), "test precondition: run1 thread still alive in ERROR")

                # Turn 2 must call old_run.close() and join old_thread BEFORE creating run 2.
                reply = sess.turn("RECOVER")
                self.assertEqual(reply, "healthy:peer-2")
                self.assertTrue(first_run.close_called)
                self.assertFalse(first_thread.is_alive())
                self.assertLess(
                    lifecycle.index("run1_teardown_done"),
                    lifecycle.index("run2_created"),
                    f"run2 was created before run1 finished teardown: {lifecycle}",
                )
            finally:
                sess.close()
                chats.close()

    def test_04_classify_error_kind_acp_error_categories(self):
        self.assertEqual(classify_error(AcpError(-32603, "internal error")), ("acp_error", True))
        self.assertTrue(is_error_recoverable("acp_error"))

        # AUTH_REQUIRED must remain non-recoverable auth_error.
        self.assertEqual(
            classify_error(AcpError(AUTH_REQUIRED, "authentication required")),
            ("auth_error", False),
        )
        self.assertEqual(classify_error(AcpError(AUTH_REQUIRED, "")), ("auth_error", False))

        # Higher-priority specific categories inside AcpError remain preserved.
        self.assertEqual(
            classify_error(AcpError(-32603, "maximum context length exceeded")),
            ("context_overflow", False),
        )

        # ACP transport / disconnected messages classify as privacy-safe recoverable acp_error.
        self.assertEqual(classify_error(RuntimeError("the ACP agent disconnected")), ("acp_error", True))
        self.assertEqual(classify_error(RuntimeError("the ACP connection ended")), ("acp_error", True))
        self.assertEqual(classify_error(RuntimeError("ACP session is not connected")), ("acp_error", True))
        self.assertEqual(classify_error(RuntimeError("ACP request failed (-32603): boom.")), ("acp_error", True))

        # Generic network error and unexpected exception remain unchanged.
        self.assertEqual(classify_error(ConnectionError("connection reset by peer")), ("network_error", True))
        self.assertEqual(classify_error(ValueError("unexpected")), ("exception", True))
        self.assertEqual(classify_error_kind(ValueError("unexpected")), "exception")


if __name__ == "__main__":
    unittest.main()
