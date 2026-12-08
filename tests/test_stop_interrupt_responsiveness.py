"""Regression and contract tests for fast turn stop/interrupt responsiveness and SSOT stopping state."""

from __future__ import annotations

import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
for rel in ("src", "packages/agent", "packages/external-agents", "packages/workspace", "tests"):
    p = str(ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

import helpers  # noqa: F401
from harness.runtime.execution.kernel import DEFAULT_BOOTSTRAP, Kernel, KernelDied
from harness.runtime.execution.noenv import NoEnvironment
from harness.runtime.task.run import TaskRun
from harness.runtime.decision.model import ChatReply
from harness_agent.runtime.life import Life, Identity
from harness_agent.runtime.session import Session, Interrupted
from harness_external_agents.acp_runtime import SharedPeerPool
from harness_external_agents.conversation import AcpConversationRun


# Minimal ACP stub that intentionally ignores `session/cancel` on "wedge" prompts
# so we can deterministically verify cancel_timeout auto-recovery and force-stop.
WEDGED_ACP_STUB = r'''
import json, sys, threading

log_path = sys.argv[1]
counter = 0
sessions = {}

def log(entry):
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    method = msg.get("method")
    params = msg.get("params") or {}
    ident = msg.get("id")
    log({"method": method, "params": params})

    if method == "initialize":
        send({
            "jsonrpc": "2.0", "id": ident,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": {"sessionCapabilities": {"close": {}}},
            },
        })
    elif method == "session/new":
        counter += 1
        sid = f"wedged-{counter}"
        sessions[sid] = True
        send({"jsonrpc": "2.0", "id": ident, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        sid = params.get("sessionId")
        text = " ".join(b.get("text", "") for b in (params.get("prompt") or []) if b.get("type") == "text")
        if "HANG_FOREVER" in text:
            # Emit a running tool call update and NEVER resolve session/prompt even after session/cancel.
            send({
                "jsonrpc": "2.0", "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-hang-1",
                        "title": "Run ssh slow_cmd",
                        "kind": "execute",
                        "status": "in_progress",
                        "rawInput": {"command": "ssh host sleep 999"},
                    },
                },
            })
        else:
            send({
                "jsonrpc": "2.0", "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": f"recovered on {sid}"},
                    },
                },
            })
            send({"jsonrpc": "2.0", "id": ident, "result": {"stopReason": "end_turn"}})
    elif method == "session/close":
        if ident is not None:
            send({"jsonrpc": "2.0", "id": ident, "result": {}})
    elif method == "session/cancel":
        # Intentionally ignored to simulate a hung external CLI/subprocess.
        pass
'''


class _FakeKernel:
    """Deterministic kernel double simulating a long-blocking `start(..., grace)`."""

    def __init__(self, *, hang_on_cancel: bool = False):
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel_called = threading.Event()
        self.kill_called = threading.Event()
        self.hang_on_cancel = hang_on_cancel
        self.killed = False
        self.process = SimpleNamespace(poll=lambda: 1 if self.killed else None)

    def start(self, code, grace, timeout=None, *, name=None, announce=None):
        if announce is not None:
            announce(1)
        self.started.set()
        self.release.wait(timeout=max(0.1, float(grace)))
        if self.killed:
            raise KernelDied("kernel force-killed")
        return {"status": "running", "unit": "u-1", "cell": 1}

    def cancel(self, unit=None):
        self.cancel_called.set()
        if not self.hang_on_cancel:
            self.release.set()

    def kill(self):
        self.killed = True
        self.kill_called.set()
        self.release.set()

    def close(self):
        self.release.set()

    def load_library(self, *args, **kwargs):
        return {"status": "ok"}


class _ScriptedChat:
    """Minimal ChatModel-compatible object returning scripted replies."""

    model = "fake"

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    def complete(self, system, messages, **kwargs):
        self.calls += 1
        item = self._replies.pop(0) if self._replies else ChatReply("done")
        return item() if callable(item) else item


class StopInterruptResponsivenessTests(unittest.TestCase):
    def test_kernel_cancel_wakes_grace_wait_immediately(self):
        """Real Kernel subprocess: op=cancel wakes waiting['done'].wait(grace) instead of waiting full grace."""
        kernel = Kernel(
            "harness.runtime.execution.noenv:NoSession",
            {"episode_id": "ep-1", "skills": [], "isolation": False},
        )
        try:
            t0 = time.monotonic()
            timer = threading.Timer(0.15, kernel.cancel)
            timer.start()
            try:
                result = kernel.start("import time\ntime.sleep(10)", grace=6.0, timeout=15.0)
            finally:
                timer.cancel()
            elapsed = time.monotonic() - t0
            # Before the fix, `kernel.start` blocked for the full 6.0s grace period.
            self.assertLess(elapsed, 2.5, f"kernel.start blocked too long after cancel(): {elapsed:.2f}s")
            self.assertIn(result["status"], ("running", "cancelled"))
        finally:
            kernel.close()

    def test_taskrun_cancel_immediately_cancels_kernel_and_force_handles_kernel_died(self):
        """TaskRun.cancel() invokes kernel.cancel() immediately; cancel(force=True) maps KernelDied to interrupted."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            from harness.sdk import TaskConfig
            cfg = TaskConfig(
                path=run_dir / "chat.toml",
                task="free",
                seeds=[0],
                embodiment="none",
                system_prompt="test",
                base_prompt="test",
                main={"model": "fake"},
                verifier={},
                runtime={
                    "turn_grace_seconds": 6.0,
                    "lazy_kernel": True,
                    "purpose": "optional",
                    "reflex_method": "optional",
                    "verifier": False,
                    "isolation": False,
                    "skills": [],
                },
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=10,
                max_wall_seconds=60.0,
            )
            # Case 1: graceful cancel while blocked in kernel.start(grace=6.0)
            fk = _FakeKernel(hang_on_cancel=False)
            chat = _ScriptedChat([
                ChatReply("<python>\nimport time; time.sleep(10)\n</python>"),
            ])
            done_evt = threading.Event()
            outcomes = []
            run = TaskRun(cfg, 0, run_dir, chat=chat, environment=NoEnvironment(), interactive=True, instruction="")
            run._ensure_kernel = lambda: run.kernel
            run.on_turn_done = lambda reason, res: (outcomes.append(reason), done_evt.set())
            t = threading.Thread(target=run.run, daemon=True)
            t.start()
            try:
                deadline = time.monotonic() + 5.0
                while run.status != "IDLE" and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(run.status, "IDLE")
                run.kernel = fk

                run.send_message("run slow command")
                self.assertTrue(fk.started.wait(timeout=5.0), f"kernel.start was not reached (outcomes={outcomes}, summary={run.summary})")
                t0 = time.monotonic()
                run.cancel()
                self.assertTrue(fk.cancel_called.wait(timeout=1.0), "TaskRun.cancel must call kernel.cancel() immediately")
                self.assertTrue(done_evt.wait(timeout=2.0), "turn did not settle after cancel")
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.5, f"graceful cancel waited for grace window: {elapsed:.2f}s")
                self.assertEqual(outcomes[-1], "interrupted", f"summary={run.summary}")

                # Case 2: force=True kills a wedged kernel and maps KernelDied cleanly to interrupted (not error)
                fk2 = _FakeKernel(hang_on_cancel=True)
                run.kernel = fk2
                chat._replies = [
                    ChatReply("<python>\nhang()\n</python>"),
                ]
                done_evt.clear()
                run.send_message("run wedged command")
                self.assertTrue(fk2.started.wait(timeout=5.0))
                run.cancel(force=False)
                self.assertTrue(fk2.cancel_called.wait(timeout=1.0))
                self.assertFalse(done_evt.wait(timeout=0.15), "wedged kernel should still be holding before force")

                t1 = time.monotonic()
                run.cancel(force=True)
                self.assertTrue(fk2.kill_called.wait(timeout=1.0), "cancel(force=True) must kill wedged kernel")
                self.assertTrue(done_evt.wait(timeout=2.0), "turn did not settle after force cancel")
                self.assertLess(time.monotonic() - t1, 1.5)
                self.assertEqual(outcomes[-1], "interrupted", f"summary={run.summary}")
                self.assertIsNone(run.kernel, "killed kernel reference must be cleared for clean recovery")
            finally:
                run.close()
                t.join(timeout=3.0)

    def test_acp_conversation_run_cancel_timeout_and_force_recovery(self):
        """Wedged ACP agent ignoring session/cancel recovers via cancel_timeout and immediate force=True."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stub = root / "stub.py"
            stub.write_text(WEDGED_ACP_STUB, encoding="utf-8")
            log_path = root / "rpc.jsonl"
            cfg = SimpleNamespace(main={"backend": "acp", "agent": "acp:wedged-test", "model": "default"})
            pool = SharedPeerPool()
            run_dir = root / "run"
            cwd = root / "work"
            run = AcpConversationRun(
                cfg, run_dir, [sys.executable, str(stub), str(log_path)],
                cwd=cwd, peer_pool=pool,
            )
            run.cancel_timeout = 0.25
            ready = threading.Event()
            done = threading.Event()
            outcomes = []
            spans_ended = []

            def on_trace(row):
                if row.get("event") == "state" and row.get("status") == "IDLE":
                    ready.set()
                elif row.get("event") == "span_end":
                    spans_ended.append(row)

            run.trace.subscribe(on_trace)
            run.on_turn_done = lambda reason, res: (outcomes.append((reason, res)), done.set())
            th = threading.Thread(target=run.run, daemon=True)
            th.start()
            try:
                self.assertTrue(ready.wait(timeout=10.0), "ACP session did not reach IDLE")

                # 1. Cancel timeout auto-detaches wedged session and marks active tool interrupted
                run.send_message("HANG_FOREVER")
                deadline = time.monotonic() + 5.0
                while not run._active_tools and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(run._active_tools, "stub tool_call was not observed")

                t0 = time.monotonic()
                run.cancel()
                self.assertTrue(done.wait(timeout=3.0), "wedged ACP cancel did not recover on cancel_timeout")
                self.assertLess(time.monotonic() - t0, 2.0)
                self.assertEqual(outcomes[-1][0], "interrupted")
                self.assertTrue(any(r.get("status") == "interrupted" for r in spans_ended))

                # 2. Next turn transparently opens a fresh ACP session and succeeds
                done.clear()
                run.send_message("hello after recovery")
                self.assertTrue(done.wait(timeout=10.0), "follow-up turn after recovery did not complete")
                self.assertEqual(outcomes[-1][0], "reply")
                self.assertIn("recovered on wedged-2", str(outcomes[-1][1]))

                # 3. cancel(force=True) detaches immediately even with long cancel_timeout
                run.cancel_timeout = 30.0
                done.clear()
                run.send_message("HANG_FOREVER")
                deadline = time.monotonic() + 5.0
                while not run._active_tools and time.monotonic() < deadline:
                    time.sleep(0.02)
                t1 = time.monotonic()
                run.cancel(force=True)
                self.assertTrue(done.wait(timeout=2.0), "force cancel did not detach immediately")
                self.assertLess(time.monotonic() - t1, 1.0)
                self.assertEqual(outcomes[-1][0], "interrupted")
            finally:
                run.close()
                th.join(timeout=3.0)
                pool.close_all()

    def test_session_interrupt_aborts_startup_wait(self):
        """Session.interrupt() unblocks _ensure_run() while waiting on slow workspace/SSH startup."""
        with tempfile.TemporaryDirectory() as tmp:
            ident_dir = Path(tmp) / "ident"
            ident_dir.mkdir()
            chat_dir = ident_dir / "chats" / "main"
            chat_dir.mkdir(parents=True)
            unblock_prepare = threading.Event()
            closed = threading.Event()

            class _SlowRun:
                status = "STARTING"
                trace = SimpleNamespace(subscribe=lambda fn: None)
                def run(self):
                    unblock_prepare.wait(timeout=5.0)
                def close(self):
                    closed.set()
                    unblock_prepare.set()
                def cancel(self, *, force=False):
                    pass

            def slow_factory(run_dir, **kwargs):
                return _SlowRun(), lambda: unblock_prepare.wait(timeout=5.0), lambda: None

            identity = Identity("test-stop", root=Path(tmp))
            sess = Session(identity, None, runner_factory=slow_factory)
            sess.startup_timeout = 10.0

            err_box = []
            def start_runner():
                try:
                    sess._ensure_run()
                except BaseException as exc:
                    err_box.append(exc)

            th = threading.Thread(target=start_runner, daemon=True)
            th.start()
            # Wait until _task_run is installed and _ensure_run is blocked on _ready_event
            deadline = time.monotonic() + 3.0
            while sess._task_run is None and time.monotonic() < deadline:
                time.sleep(0.01)
            t0 = time.monotonic()
            sess.interrupt("owner stopped startup")
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive(), "_ensure_run stayed blocked after Session.interrupt()")
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertTrue(closed.is_set(), "startup run should be closed on interrupt")
            self.assertTrue(err_box and isinstance(err_box[0], Interrupted))

    def test_life_stop_exposes_stopping_state_wakes_sse_and_forwards_force(self):
        """Life.stop() exposes stopping in status()/stopping(), wakes chats.notify(), and forwards force."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-stop-life", root=Path(tmp))
            life = Life(identity)
            try:
                interrupts = []
                job = SimpleNamespace(id="j-1", kind="owner", stopped=None)
                fake_session = SimpleNamespace(
                    job=job,
                    stopping=None,
                    interrupt=lambda why, force=False: (
                        setattr(fake_session, "stopping", why),
                        interrupts.append((why, force)),
                    ),
                )
                life.current["main"] = job
                life.busy.add("main")
                life.sessions["main"] = fake_session

                # Observe chats.wait_change waking immediately on stop()
                woke = threading.Event()
                seen_before = life.chats.wait_change(0, timeout=0.0)
                def waiter():
                    after = life.chats.wait_change(seen_before, timeout=3.0)
                    if after != seen_before:
                        woke.set()
                wt = threading.Thread(target=waiter, daemon=True)
                wt.start()
                time.sleep(0.05)

                res = life.stop("main")
                self.assertEqual(res, {"stopped": True, "queued": 0, "held": False})
                self.assertTrue(woke.wait(timeout=1.0), "Life.stop() must wake SSE observers via chats.notify()")
                self.assertTrue(bool(life.stopping("main")))
                self.assertIn("main", life.status()["stopping"])
                self.assertEqual(interrupts[-1], ("the owner stopped it", False))

                # Force escalation forwards force=True and marks forced in response
                res_force = life.stop("main", force=True)
                self.assertEqual(res_force, {"stopped": True, "queued": 0, "held": False, "forced": True})
                self.assertEqual(interrupts[-1], ("the owner stopped it", True))
            finally:
                life.close()

    def test_tui_agent_chat_propagates_stopping_and_escalates_force(self):
        """TUI AgentChat propagates `stopping` from SSE frames and Chat escalates Esc after 3s."""
        import importlib
        tui_agent = importlib.import_module("harness.tui.agent")
        tui_chat = importlib.import_module("harness.tui.chat")

        # 1. AgentChat._apply_frame emits stopping=True and clears on idle
        ac = tui_agent.AgentChat(SimpleNamespace(), {"id": "neon", "name": "Neon"}, chat="main")
        ev1 = list(ac._apply_frame({"busy": True, "stopping": False, "records": []}, [0]))
        state1 = [e for e in ev1 if e.get("event") == "agent_state"]
        self.assertTrue(state1 and state1[-1]["status"] == "RUNNING" and state1[-1]["stopping"] is False)

        ev2 = list(ac._apply_frame({"busy": True, "stopping": True, "records": []}, [0]))
        state2 = [e for e in ev2 if e.get("event") == "agent_state"]
        self.assertTrue(state2 and state2[-1]["status"] == "RUNNING" and state2[-1]["stopping"] is True)

        ev3 = list(ac._apply_frame({"busy": False, "stopping": False, "records": []}, [0]))
        state3 = [e for e in ev3 if e.get("event") == "agent_state"]
        self.assertTrue(state3 and state3[-1]["status"] == "IDLE" and state3[-1]["stopping"] is False)

        # 2. TUI Chat._working shows "Stopping…" and upgrades hint after 3s
        calls = []
        fake_client = SimpleNamespace(post=lambda path, body: (calls.append((path, body)), {"stopped": True, "queued": 0, "held": False})[1])
        ac.client = fake_client
        ac.nudge = lambda: None
        c = tui_chat.Chat.__new__(tui_chat.Chat)
        c.conversation = ac
        c.status = "RUNNING"
        c.ask = None
        c.interrupted = False
        c.stopping_since = None
        c.force_stopped = False
        c.generation = 1
        c.live = None
        c.queue = {"held": False, "running": None, "queued": []}
        c.since = time.time()
        c.starting = None
        c.keymap = SimpleNamespace(key=lambda name: "Esc")
        c.app = SimpleNamespace(invalidate=lambda: None)
        c._controlled = lambda fn, gen: fn()
        c._later = lambda fn, *a: fn(*a)
        c._background = lambda fn, *a: fn(*a)

        c.interrupt()
        self.assertTrue(c.interrupted, "TUI must NOT clear interrupted right after HTTP /stop returns")
        self.assertEqual(calls, [("stop", {"chat": "main", "hold": False})])
        text_now = "".join(frag[1] for frag in c._working())
        self.assertIn("Stopping…", text_now)
        self.assertNotIn("force stop", text_now)

        # Duplicate Esc within 3s is ignored
        c.interrupt()
        self.assertEqual(len(calls), 1)

        # After 3s, hint offers force stop and second Esc sends force=True
        c.stopping_since = time.monotonic() - 3.5
        text_late = "".join(frag[1] for frag in c._working())
        self.assertIn("Esc to force stop", text_late)
        c.interrupt()
        self.assertEqual(calls[-1], ("stop", {"chat": "main", "hold": False, "force": True}))

    def test_life_stop_while_body_lock_held_bails_without_turn_or_releasing_other_lock(self):
        """Stop while waiting on a held desktop body lock bails to interrupted without calling session.turn."""
        from harness_agent.runtime.life import Job

        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-body-stop", root=Path(tmp))
            life = Life(identity)
            body_lock = threading.Lock()
            body_lock.acquire()  # held by another chat on the same desktop place
            try:
                life.chats.update("main", place="desktop-1")
                life.bodies["desktop-1"] = body_lock

                turn_calls = []
                fake_session = SimpleNamespace(
                    job=None,
                    stopping=None,
                    chat=None,
                    whose="owner",
                    authority="owner",
                    turn=lambda *a, **kw: turn_calls.append((a, kw)) or "should not run",
                    interrupt=lambda why, force=False: setattr(fake_session, "stopping", why),
                )
                life._session = lambda chat: fake_session
                life._model = lambda chat: SimpleNamespace(model="fake")

                job = Job("owner", "main", text="click something", queued=life.clock())
                life._submit(job)

                # Wait until _work enters the desktop lock wait
                deadline = time.monotonic() + 3.0
                while life.chats.meta("main").get("waiting") != "desktop" and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(life.chats.meta("main").get("waiting"), "desktop")

                t0 = time.monotonic()
                res = life.stop("main")
                self.assertTrue(res["stopped"])
                self.assertTrue(job.done.wait(timeout=2.0), "job stayed blocked on body lock after stop()")
                self.assertLess(time.monotonic() - t0, 1.0)
                self.assertEqual(job.result, {"interrupted": "the owner stopped it", "chat": "main"})
                self.assertEqual(turn_calls, [], "session.turn must not run when stopped while waiting on body lock")
                self.assertIsNone(life.chats.meta("main").get("waiting"), "waiting='desktop' must be cleared on bail")
                self.assertTrue(body_lock.locked(), "bailing before acquire must not release another holder's lock")
                records = life.chats.read("main")
                self.assertTrue(any(r.get("event") == "interrupted" and r.get("job") == job.id for r in records))
            finally:
                if body_lock.locked():
                    body_lock.release()
                life.close()

    def test_life_stop_before_bind_and_next_job_not_stuck_in_stopping(self):
        """Stop during _model() before bind bails cleanly; stale session.stopping never sticks the next job."""
        from harness_agent.runtime.life import Job

        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-bind-stale", root=Path(tmp))
            life = Life(identity)
            try:
                turn_calls = []
                in_model = threading.Event()
                release_model = threading.Event()

                class _FakeSession:
                    def __init__(self):
                        self.job = None
                        self.stopping = None
                        self.chat = None
                        self.whose = "owner"
                        self.authority = "owner"

                    def interrupt(self, why="stopped", *, force=False):
                        self.stopping = str(why or "stopped")

                    def turn(self, text, **kwargs):
                        turn_calls.append(text)
                        if self.stopping:
                            raise Interrupted(self.stopping)
                        return f"reply:{text}"

                fake_session = _FakeSession()
                life.sessions["main"] = fake_session
                life._session = lambda chat: fake_session

                model_calls = [0]
                def scripted_model(chat):
                    model_calls[0] += 1
                    if model_calls[0] == 1:
                        in_model.set()
                        release_model.wait(timeout=3.0)
                    return SimpleNamespace(model="fake")

                life._model = scripted_model

                # 1. Stop arrives during _model() before session.job is bound
                job1 = Job("owner", "main", text="first", queued=life.clock())
                life._submit(job1)
                self.assertTrue(in_model.wait(timeout=3.0))
                life.stop("main")
                release_model.set()
                self.assertTrue(job1.done.wait(timeout=2.0))
                self.assertEqual(job1.result, {"interrupted": "the owner stopped it", "chat": "main"})
                self.assertEqual(turn_calls, [], "session.turn must not run if stopped during _model()")

                # 2. Stale session.stopping from a previous/unbound job must NOT leak into Life.stopping()
                old_job = SimpleNamespace(id="old-job", stopped="stale")
                new_job = SimpleNamespace(id="new-job", stopped=None)
                fake_session.job = old_job
                fake_session.stopping = "stale"
                with life._ready:
                    life.current["main"] = new_job
                self.assertIsNone(life.stopping("main"), "Life.stopping must ignore stale session.stopping from an old job")
                with life._ready:
                    life.current.pop("main", None)

                # 3. Next real job runs cleanly and clears session.stopping in finally
                job2 = Job("owner", "main", text="second", queued=life.clock())
                life._submit(job2)
                self.assertTrue(job2.done.wait(timeout=3.0))
                self.assertEqual(job2.result, {"answer": "reply:second", "chat": "main"})
                self.assertEqual(turn_calls, ["second"])
                self.assertIsNone(fake_session.stopping, "session.stopping must be cleared after turn finishes")
                self.assertIsNone(fake_session.job, "session.job must be unbound after turn finishes")
                self.assertIsNone(life.stopping("main"))
            finally:
                life.close()

    def test_session_turn_aborts_before_open_user_event_and_checkpoint_when_stopping(self):
        """Session.turn() checks self.stopping immediately before _open(), user event, and make_checkpoint()."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("test-session-turn-stop", root=Path(tmp))
            sess = Session(identity, None)
            opened = []
            checkpoints = []
            orig_open = sess._open
            sess._open = lambda: (opened.append(True), orig_open())[1]
            sess.make_checkpoint = lambda: (checkpoints.append(True), "ckpt-1")[1]

            sess.interrupt("owner stopped before turn")
            with self.assertRaises(Interrupted) as ctx:
                sess.turn("hello world")
            self.assertIn("owner stopped before turn", str(ctx.exception))
            self.assertEqual(opened, [], "_open() must not run when session is already stopping")
            self.assertEqual(checkpoints, [], "make_checkpoint() must not run when session is already stopping")
            # No user event should have been persisted
            events_file = sess.directory / "events.jsonl"
            if events_file.exists():
                self.assertNotIn('"event": "user"', events_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
