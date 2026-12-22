"""A `turn.settled` that arrives while other work holds the agent is kept, not dropped.

Room #845/#886 (astra's barrier reproduction of `test_initial_orientation_isolation::test_04`): the owner's
dialogue turn settles while `main` is busy with another wake (or a wake is queued). `_handle_turn_settled`
used to clear the pending flag and return, so `thought_momentum` never fired once that work finished:
no later turn re-raised the event, because a wake that does no substantive work does not settle.

Here a real wake holds `main` on a gated model call, the settled event is handled while it is busy, and
the gate is released. The follow-up must fire through the real job-finish path.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"),
           str(_ROOT / "packages" / "app"), str(_ROOT / "packages" / "external-agents")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life


class _GatedChat:
    """Answers `<done>quiet</done>` (no substantive work, so the wake itself never settles); the call
    numbered `hold_call` waits until `gate` is set."""

    model = "stub-offline"

    def __init__(self, hold_call: int) -> None:
        self.calls = 0
        self.hold_call = hold_call
        self.entered = threading.Event()
        self.gate = threading.Event()

    def complete(self, system, messages, **_kw):
        self.calls += 1
        if self.calls == self.hold_call:
            self.entered.set()
            self.gate.wait(10.0)
        return ChatReply(text="<done>quiet</done>", usage=dict(USAGE))


def _wait_for(predicate, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


class TurnSettledRequeueTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {"HARNESS_DATA": str(root / "data"),
                                                 "HARNESS_HOME": str(root / "home")})
        self._env.start()
        self.now = [datetime(2026, 12, 7, 10, 30).timestamp()]
        self.chat = _GatedChat(hold_call=1)
        self.life = Life(Identity("settle-probe"), model=lambda *a, **k: self.chat, clock=lambda: self.now[0])
        self.life.blank_llm_fn = lambda *_a, **_k: ""
        self.life._idle_settled = False
        self.life.start()

    def tearDown(self) -> None:
        self.chat.gate.set()
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def momentum(self) -> list:
        return [r for r in self.life.chats.read(MAIN)
                if r.get("event") == "reaction" and r.get("node") == "thought_momentum"]

    def test_settled_while_busy_fires_after_the_work_finishes(self) -> None:
        life = self.life
        life.wake(MAIN, "probe", whose="own")
        self.assertTrue(self.chat.entered.wait(10.0), "the holding wake never reached the model")
        self.assertIn(MAIN, life.busy)
        # The owner's dialogue turn settles now, while main is held by the wake.
        life._emit_turn_settled(MAIN, "dialogue")
        self.assertTrue(_wait_for(lambda: not life._pending_turn_settled), "settled event never handled")
        self.assertEqual(self.momentum(), [])  # held back while busy, as before
        self.chat.gate.set()
        self.assertTrue(_wait_for(lambda: bool(self.momentum())),
                        "thought_momentum never fired after the busy wake finished: the event was dropped")

    def test_a_newer_settle_replaces_the_held_one(self) -> None:
        life = self.life
        life.wake(MAIN, "probe", whose="own")
        self.assertTrue(self.chat.entered.wait(10.0))
        life._emit_turn_settled(MAIN, "dialogue")
        self.assertTrue(_wait_for(lambda: not life._pending_turn_settled))
        life._emit_turn_settled(MAIN, "send")  # a newer turn settles before the held one is re-raised
        self.assertTrue(_wait_for(lambda: not life._pending_turn_settled))
        self.chat.gate.set()
        self.assertTrue(_wait_for(lambda: bool(self.momentum())))
        self.assertTrue(_wait_for(lambda: not life.busy and not life._queued))
        self.assertEqual(len(self.momentum()), 1, self.momentum())  # one follow-up, not one per settle


if __name__ == "__main__":
    unittest.main()
