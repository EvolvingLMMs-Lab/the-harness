"""The conversation controls every frontend draws from: the reply while it is written, the
queue of the owner's messages (edit, remove, clear, send now, hold and resume), stopping the
turn in progress, and the list of chats (rename, pin, archive, delete, search). Through the
host's /api/agent routes, harness.sdk.Agent and harness agent, on one life."""
import threading
from unittest import mock

import helpers  # noqa: F401  (source paths)


from test_agent_frontends import Base


class Tasks:
    """A task that runs until it is cancelled."""

    def __init__(self):
        self.cancelled = threading.Event()
        self.submitted = threading.Event()

    def submit(self, goal, *, library=None):
        self.submitted.set()
        return "run-1"

    def observe(self, run, after=-1):
        self.cancelled.wait(20)
        return {"run": run, "after": 3, "status": "ended", "answer": "", "summary": {"status": "cancelled"}}

    def cancel(self, run):
        self.cancelled.set()


class ControlTests(Base):
    def life(self, model, tasks=None):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from test_agent_frontends import FakeHost

        life = Life(Identity("default"), model=lambda: model, tasks=lambda row: tasks or Tasks())
        life.start()
        self.lives.append(life)
        self.host = FakeHost(life)
        mock.patch("harness_agent.frontends.connect", lambda: self.host).start()
        return life

    def test_an_action_that_is_no_reply_shows_no_text(self):
        from harness_agent.runtime.session import reply_so_far

        self.assertIsNone(reply_so_far("<py"))
        self.assertIsNone(reply_so_far("<python>\nprint(1)\n</python>"))
        self.assertIsNone(reply_so_far("<done>quiet</done>"))
        self.assertEqual(reply_so_far("Hello 你好 😀"), "Hello 你好 😀")
