"""Stopping a chat while its workspace starts or while it compacts, and a workspace that
fails to start: the chat ends the turn, makes no model call it was told not to make, and is
free for the next message."""
import os
import tempfile
import threading
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)

from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from test_agent_life import Recorder, wait_for


class SessionStopTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name,
                                                "HARNESS_DATA": self.folder.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    @staticmethod
    def with_prepare(session, prepare):
        def build(directory, *, restore, **kwargs):
            run, _, release = session._build_local_run(restore)
            return run, prepare, release

        session.runner_factory = build

    def test_stop_while_workspace_starts_sends_nothing(self):
        model = Recorder(["fixture reply"])
        life = Life(Identity("stopstartup"), model=lambda: model)
        session = life._session("main")
        preparing, resume = threading.Event(), threading.Event()

        def prepare():
            preparing.set()
            resume.wait(5)

        self.with_prepare(session, prepare)
        life.start()
        try:
            life.say("main", "hello")
            self.assertTrue(preparing.wait(5))
            self.assertTrue(life.stop("main")["stopped"])
            resume.set()
            wait_for(lambda: "main" not in life.current, seconds=5)
            self.assertEqual(len(model.seen), 0)
            events = [r["event"] for r in life.chats.read("main")]
            self.assertIn("interrupted", events)
            self.assertNotIn("main", life.busy)
        finally:
            resume.set()
            life.close()

    def test_workspace_failure_ends_the_turn_with_an_error(self):
        model = Recorder(["fixture reply"])
        life = Life(Identity("failedstart"), model=lambda: model)
        session = life._session("main")

        def prepare():
            raise OSError("workspace unavailable")

        self.with_prepare(session, prepare)
        life.start()
        try:
            life.say("main", "hello")
            wait_for(lambda: "main" not in life.current, seconds=5)
            self.assertNotIn("main", life.busy)
            self.assertEqual(len(model.seen), 0)
            errors = [r for r in life.chats.read("main") if r["event"] == "error"]
            self.assertEqual(len(errors), 1)
            self.assertIn("workspace unavailable", str(errors[0]))
            # Once the workspace starts again, the chat answers the next message.
            self.with_prepare(session, lambda: None)
            answer = life.say("main", "again", wait=True, timeout=5)["answer"]
            self.assertEqual(answer, "fixture reply")
        finally:
            session._turn_event.set()   # never leave a waiting turn behind on the base code
            life.close()

    def test_stop_during_compaction_keeps_history(self):
        entered, resume = threading.Event(), threading.Event()

        class Model(Recorder):
            def complete(self, system, messages, **kwargs):
                if system.startswith("Summarize this dialogue"):
                    entered.set()
                    resume.wait(5)
                return super().complete(system, messages, **kwargs)

        model = Model(["first reply", "second reply", "fixture summary"])
        life = Life(Identity("compactstop"), model=lambda: model)
        life.start()
        try:
            for prompt in ("first message", "second message"):
                self.assertTrue(life.say("main", prompt, wait=True, timeout=5)["answer"])
            session = life.sessions["main"]
            before = list(session._task_run.messages)
            life.compact("main", wait=False)
            self.assertTrue(entered.wait(5))
            self.assertTrue(life.stop("main")["stopped"])
            resume.set()
            wait_for(lambda: "main" not in life.current, seconds=5)
            compacted = [r for r in life.chats.read("main") if r["event"] == "compacted"]
            self.assertEqual(compacted, [])
            self.assertEqual(session._task_run.messages, before)
            self.assertFalse(session.state.get("summary"))
        finally:
            resume.set()
            life.close()

    def test_late_driver_of_a_replaced_run_leaves_the_replacement_alone(self):
        answering, answer = threading.Event(), threading.Event()

        class Model(Recorder):
            def complete(self, system, messages, **kwargs):
                answering.set()
                answer.wait(5)
                return super().complete(system, messages, **kwargs)

        model = Model(["fixture reply"])
        life = Life(Identity("latedriver"), model=lambda: model)
        session = life._session("main")
        first_started, first_release = threading.Event(), threading.Event()
        calls = []

        def build(directory, *, restore, **kwargs):
            run, _, release = session._build_local_run(restore)
            calls.append(run)
            if len(calls) == 1:
                def prepare():
                    first_started.set()
                    first_release.wait(5)
                    raise OSError("late workspace failure")
                return run, prepare, release
            return run, (lambda: None), release

        session.runner_factory = build
        session.startup_timeout = 0.3
        try:
            with self.assertRaises(RuntimeError):
                session._ensure_run()   # the first start times out and is replaced later
            self.assertTrue(first_started.is_set())
            result = {}

            def turn():
                try:
                    result["answer"] = session.turn("hello")
                except Exception as error:
                    result["error"] = error

            thread = threading.Thread(target=turn, daemon=True)
            thread.start()
            self.assertTrue(answering.wait(5))
            first_release.set()     # the first run's driver ends while the second run answers
            wait_for(lambda: not any(t.name == "brain-main" and t.is_alive() and t is not session._task_thread
                                     for t in threading.enumerate()), seconds=5)
            answer.set()
            thread.join(5)
            self.assertNotIn("error", result)
            self.assertEqual(result.get("answer"), "fixture reply")
        finally:
            first_release.set()
            answer.set()
            session._turn_event.set()
            life.close()
