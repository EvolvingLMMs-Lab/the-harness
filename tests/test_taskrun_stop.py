"""A stop that reaches a message before the driver claims it ends that turn, and a turn that
ends without an answer gives no text (not the answer of the turn before)."""
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)

from harness.core.http import Preempted
from harness.runtime.decision.model import USAGE, ChatReply
from harness.sdk import TaskRun
from harness_agent.runtime.session import Interrupted, Session
from harness_agent.memory.state import Identity


def wait(event):
    assert event.wait(8), "barrier timed out"


class ScriptedStreamChat:
    """Deterministic streaming model that records every call (system, messages) and supports
    real RequestCancellation preemption and optional usage/pricing."""

    model = "scripted-single-brain"
    streams_text = True

    def __init__(self, replies, *, usage=None, provider=None, gate=None, reasoning=""):
        self.replies = list(replies)
        self.usage = dict(usage or USAGE)
        self.provider = provider
        self.gate = gate
        self.reasoning = reasoning
        self.calls = []
        self.cut = 0
        self._lock = threading.Lock()

    def complete(self, system, messages, on_text=None, *, cancellation=None):
        with self._lock:
            idx = len(self.calls)
            self.calls.append((system, messages))
        text = self.replies[min(idx, len(self.replies) - 1)]
        if self.reasoning and on_text is not None:
            on_text("reasoning", self.reasoning)
        half = max(1, len(text) // 2)
        for pos in range(0, len(text), 6):
            if self.gate is not None and pos >= half:
                while not self.gate.is_set():
                    if cancellation is not None and cancellation.event.wait(0.01):
                        self.cut += 1
                        raise Preempted()
                    time.sleep(0.01)
            if on_text is not None:
                on_text("text", text[pos:pos + 6])
        return ChatReply(text=text, usage=dict(self.usage), reasoning=self.reasoning)


class Job:
    def __init__(self, fn, *args):
        self.value = self.error = None

        def work():
            try:
                self.value = fn(*args)
            except BaseException as error:  # noqa: BLE001  (the caller's outcome)
                self.error = error

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def join(self):
        self.thread.join(8)
        assert not self.thread.is_alive(), "caller did not finish"


class Held(ScriptedStreamChat):
    """The scripted transport, holding each reply until the test releases it."""

    def __init__(self, replies):
        super().__init__(replies)
        self.started = [threading.Event() for _ in replies]
        self.release = [threading.Event() for _ in replies]
        self.count = 0

    def complete(self, system, messages, on_text=None, *, cancellation=None):
        i = self.count
        self.count += 1
        self.started[i].set()
        wait(self.release[i])
        return super().complete(system, messages, on_text=on_text, cancellation=cancellation)


class TaskRunStopTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name,
                                                "HARNESS_DATA": self.folder.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def session(self, chat, **kw):
        return Session(Identity(root=Path(self.folder.name) / "agents"), chat, **kw)

    def test_stop_before_the_driver_claims_a_message_calls_no_model(self):
        chat = ScriptedStreamChat(["Executed after stop", "second answer"])
        s = self.session(chat)
        # Hold the driver after it publishes IDLE, before it claims the inbox.
        set_status = TaskRun._set_status
        idle, proceed = threading.Event(), threading.Event()

        def published(run, status, **detail):
            set_status(run, status, **detail)
            if detail.get("reason") == "ready":
                idle.set()
                wait(proceed)

        try:
            with mock.patch.object(TaskRun, "_set_status", published):
                run = s._ensure_run()
                wait(idle)
                sent = threading.Event()
                original = run.send_message

                def observed(*a, **kw):
                    original(*a, **kw)
                    sent.set()

                run.send_message = observed
                user = Job(s.turn, "perform the requested work")
                wait(sent)
                self.assertEqual(run.status, "IDLE")
                s.interrupt()
                proceed.set()
                user.join()
            self.assertIsInstance(user.error, Interrupted)
            self.assertEqual(len(chat.calls), 0)
            self.assertEqual(s._turn_outcome[0], "interrupted")
            told = json.dumps(run.messages)
            self.assertIn("perform the requested work", told)
            # The stop is spent: the next message is answered.
            s.stopping = None
            self.assertEqual(s.turn("go on"), "Executed after stop")
            self.assertEqual(len(chat.calls), 1)
        finally:
            proceed.set()
            s.close()

    def test_interrupt_between_turns_with_nothing_queued_ends_nothing(self):
        chat = ScriptedStreamChat(["first", "second"])
        s = self.session(chat)
        try:
            self.assertEqual(s.turn("one"), "first")
            s._task_run.cancel()
            self.assertEqual(s.turn("two"), "second")
        finally:
            s.close()

    def test_a_turn_out_of_budget_gives_no_earlier_answer(self):
        s = self.session(ScriptedStreamChat(["old answer", "<wait>1</wait>"]), max_calls=1)
        try:
            self.assertEqual(s.turn("first"), "old answer")
            result = s.turn("second")
            self.assertEqual(s._turn_outcome, ("budget", None))
            self.assertIsNone(result)
        finally:
            s.close()

    def test_a_turn_closed_during_its_model_call_gives_no_earlier_answer(self):
        chat = Held(["old answer", "never delivered"])
        chat.release[0].set()
        s = self.session(chat)
        second = closing = None
        try:
            self.assertEqual(s.turn("first"), "old answer")
            second = Job(s.turn, "second")
            wait(chat.started[1])
            closing = Job(s.close)
            second.join()
            self.assertEqual(s._turn_outcome[0], "closed")
            self.assertIsNone(s._turn_outcome[1])
            self.assertIsNone(second.value)
        finally:
            chat.release[1].set()
            if closing is not None:
                closing.join()

    def test_an_acp_agent_reply_is_returned(self):
        class AcpRun:
            """An ACP conversation runner: it ends a turn with reason "reply"."""
            native_agent = True
            status = "IDLE"
            messages: list = []
            summary: dict = {}

            def __init__(self):
                self.closed = threading.Event()
                self.trace = mock.Mock()

            def run(self):
                ready.set()     # the runner is IDLE (a TaskRun says so through its trace)
                self.closed.wait(8)

            def send_message(self, text, **kwargs):
                self.on_turn_done("reply", "acp reply")

            def cancel(self, **kwargs):
                pass

            def close(self):
                self.closed.set()

        def build(directory, *, restore, **kwargs):
            return AcpRun(), (lambda: None), (lambda: None)

        s = self.session(ScriptedStreamChat([]), runner_factory=build)
        ready = s._ready_event
        try:
            self.assertEqual(s.turn("hello"), "acp reply")
        finally:
            s.close()
