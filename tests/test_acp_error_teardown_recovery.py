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


ACP_POISONED_SESSION_STUB = r'''
import json, os, pathlib, sys

log_path = pathlib.Path(sys.argv[1])
state_path = pathlib.Path(sys.argv[2])
pid = os.getpid()

def log(entry):
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"pid": pid, **entry}, ensure_ascii=False) + "\n")

def load_state():
    if state_path.is_file():
        return json.loads(state_path.read_text(encoding="utf-8"))
    return {"seq": 0, "poisoned": []}

def save_state(state):
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

log({"event": "started"})
INVALID_ARG_MSG = (
    "transport error (InvalidArgument, HTTP 400): Request contains an invalid argument.: "
    "INVALID_ARGUMENT (code 400): Request contains an invalid argument."
)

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

    if method == "initialize":
        log({"method": method})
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
        state = load_state()
        state["seq"] += 1
        sid = f"remote-sess-{state['seq']}"
        save_state(state)
        log({"method": method, "sid": sid})
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/resume":
        sid = params.get("sessionId")
        log({"method": method, "sid": sid})
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid, "configOptions": []}})
    elif method == "session/close":
        log({"method": method, "sid": params.get("sessionId")})
        send({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "session/prompt":
        sid = params["sessionId"]
        text = "\n".join(b.get("text", "") for b in params.get("prompt") or [] if b.get("type") == "text")
        has_ref = "[Earlier conversation reference]" in text
        state = load_state()
        log({"method": method, "sid": sid, "has_ref": has_ref, "text_head": text[:160]})

        if "ALWAYS_INVALID_400" in text:
            if sid not in state["poisoned"]:
                state["poisoned"].append(sid)
                save_state(state)
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": INVALID_ARG_MSG}})
            continue

        if "TOOL_THEN_POISON_400" in text:
            # Simulate a mid-turn 400 after a real tool call has already executed.
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-write-1",
                        "title": "write_file",
                        "kind": "edit",
                        "status": "completed",
                    },
                },
            })
            if sid not in state["poisoned"]:
                state["poisoned"].append(sid)
                save_state(state)
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": INVALID_ARG_MSG}})
            continue

        if sid in state["poisoned"] or "POISON_THIS_SESSION_400" in text:
            if sid not in state["poisoned"]:
                state["poisoned"].append(sid)
                save_state(state)
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_thought_chunk",
                        "content": {"type": "text", "text": "thinking before 400"},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32603, "message": INVALID_ARG_MSG}})
            continue

        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"ok:sid={sid}:ref={int(has_ref)}"},
                },
            },
        })
        send({
            "jsonrpc": "2.0",
            "id": ident,
            "result": {"stopReason": "end_turn", "usage": {"inputTokens": 12, "outputTokens": 6}},
        })
'''


class AcpPoisonedSessionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.stub = self.root / "acp_poison_stub.py"
        self.stub.write_text(ACP_POISONED_SESSION_STUB, encoding="utf-8")
        self.log_path = self.root / "poison_stub.jsonl"
        self.state_path = self.root / "poison_state.json"
        self.pool = SharedPeerPool()

    def tearDown(self):
        self.pool.close_all()
        self._tmp.cleanup()

    def _events(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        return [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _make_session(self, env_home: str, project_dir: Path):
        identity = Identity("default", create=True)
        chats = Chats(identity)
        created_runs: list[AcpConversationRun] = []

        def runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
            run = AcpConversationRun(
                _DummyConfig(),
                run_dir,
                [sys.executable, str(self.stub), str(self.log_path), str(self.state_path)],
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
        return sess, chats, created_runs

    def test_01_same_turn_recovery_when_resumed_session_is_poisoned_with_400(self):
        env_home = str(self.root / "home-same-turn")
        project_dir = self.root / "proj-same-turn"
        project_dir.mkdir()
        with mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            sess, chats, runs = self._make_session(env_home, project_dir)
            try:
                first = sess.turn("remember alpha-7")
                self.assertEqual(first, "ok:sid=remote-sess-1:ref=0")

                # Poison remote-sess-1 externally (simulating server-side corrupted trajectory)
                # and trigger a fresh turn without executed tools.
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                state["poisoned"].append("remote-sess-1")
                self.state_path.write_text(json.dumps(state), encoding="utf-8")

                recovered = sess.turn("status check?")
                self.assertEqual(recovered, "ok:sid=remote-sess-2:ref=1")

                # Persisted conversation.json must now point at remote-sess-2 (never remote-sess-1).
                saved = json.loads((runs[-1].directory / "conversation.json").read_text(encoding="utf-8"))
                self.assertEqual(saved["backend_session"]["id"], "remote-sess-2")

                prompt_events = [e for e in self._events() if e.get("method") == "session/prompt"]
                self.assertEqual(
                    [(e["sid"], e["has_ref"]) for e in prompt_events],
                    [
                        ("remote-sess-1", False),
                        ("remote-sess-1", False),
                        ("remote-sess-2", True),
                    ],
                )
            finally:
                sess.close()
                chats.close()

    def test_02_mid_turn_400_after_tools_does_not_repeat_side_effects_and_heals_next_turn(self):
        env_home = str(self.root / "home-mid-turn")
        project_dir = self.root / "proj-mid-turn"
        project_dir.mkdir()
        with mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            sess, chats, runs = self._make_session(env_home, project_dir)
            try:
                first = sess.turn("establish context")
                self.assertEqual(first, "ok:sid=remote-sess-1:ref=0")

                # Turn 2 executes a tool then fails with INVALID_ARGUMENT (code 400).
                # Must NOT silently re-run executed motions, and MUST purge poisoned remote-sess-1 on disk.
                with self.assertRaises(AcpError):
                    sess.turn("TOOL_THEN_POISON_400")

                prompts_after_fail = [e for e in self._events() if e.get("method") == "session/prompt"]
                self.assertEqual(
                    len(prompts_after_fail),
                    2,
                    f"turn with executed tools must not silently retry: {prompts_after_fail}",
                )
                saved = json.loads((runs[-1].directory / "conversation.json").read_text(encoding="utf-8"))
                self.assertNotIn("backend_session", saved)

                # Turn 3 must NOT call session/resume on poisoned remote-sess-1; it must open remote-sess-2
                # via session/new and seed [Earlier conversation reference].
                healed = sess.turn("what happened?")
                self.assertEqual(healed, "ok:sid=remote-sess-2:ref=1")
                resumes = [e for e in self._events() if e.get("method") == "session/resume"]
                self.assertEqual(resumes, [], f"must not resume poisoned session: {resumes}")
            finally:
                sess.close()
                chats.close()

    def test_03_bounded_retry_and_fail_fast_on_fresh_session(self):
        env_home = str(self.root / "home-bounded")
        project_dir = self.root / "proj-bounded"
        project_dir.mkdir()
        with mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home}):
            sess, chats, runs = self._make_session(env_home, project_dir)
            try:
                # Brand-new empty session hitting 400 on its very first prompt must fail fast (1 prompt only).
                with self.assertRaises(AcpError):
                    sess.turn("ALWAYS_INVALID_400")

                prompts_1 = [e for e in self._events() if e.get("method") == "session/prompt"]
                self.assertEqual(len(prompts_1), 1)
                saved_1 = json.loads((runs[-1].directory / "conversation.json").read_text(encoding="utf-8"))
                self.assertNotIn("backend_session", saved_1)

                # Establish a healthy session, then send a prompt that fails 400 on BOTH old and new sessions.
                ok = sess.turn("healthy turn")
                self.assertEqual(ok, "ok:sid=remote-sess-2:ref=0")

                with self.assertRaises(AcpError):
                    sess.turn("ALWAYS_INVALID_400")

                prompts_2 = [e for e in self._events() if e.get("method") == "session/prompt"]
                # 1 (initial fail) + 1 (healthy) + 1 (poisoned old sess-2) + 1 (single fresh retry sess-3) = 4
                self.assertEqual(len(prompts_2), 4, f"retry must be bounded to once: {prompts_2}")
                saved_2 = json.loads((runs[-1].directory / "conversation.json").read_text(encoding="utf-8"))
                self.assertNotIn("backend_session", saved_2)
            finally:
                sess.close()
                chats.close()

    def test_04_poisoned_session_predicate_excludes_auth_rate_limit_and_generic_errors(self):
        from harness_external_agents.conversation import _is_poisoned_session_error

        self.assertTrue(
            _is_poisoned_session_error(
                AcpError(
                    -32603,
                    "transport error (InvalidArgument, HTTP 400): Request contains an invalid argument.: "
                    "INVALID_ARGUMENT (code 400): Request contains an invalid argument.",
                )
            )
        )
        self.assertTrue(_is_poisoned_session_error(AcpError(-32603, "invalid_request_error: unexpected tool_use_id")))
        self.assertTrue(_is_poisoned_session_error(RuntimeError("HTTP 400: missing thought_signature")))

        # Must NOT misclassify auth, rate limit, model config, or generic internal errors.
        self.assertFalse(_is_poisoned_session_error(AcpError(AUTH_REQUIRED, "INVALID_ARGUMENT (code 400)")))
        self.assertFalse(_is_poisoned_session_error(AcpError(-32603, "HTTP 401 unauthorized invalid_argument")))
        self.assertFalse(_is_poisoned_session_error(AcpError(-32603, "HTTP 429 rate limit exceeded")))
        self.assertFalse(_is_poisoned_session_error(AcpError(-32603, "HTTP 400 model not found")))
        self.assertFalse(_is_poisoned_session_error(AcpError(-32603, "internal error on pid=123")))


if __name__ == "__main__":
    unittest.main()
