"""Regression tests for Commons policy sync (policy vs proactive) and owner-directed sends when policy='off'."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class _StubChat:
    def __init__(self, replies=None):
        self.replies = list(replies or ["<done>ok</done>"])
        self.calls = []

    def say(self, system, messages, tools=None, **kw):
        self.calls.append((system, messages))
        return self.replies.pop(0) if self.replies else "<done>ok</done>"


class CommonsPolicySyncAndOwnerGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self.tmp.name
        self.closables = []

    def tearDown(self):
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        if self.prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self.prev_home
        self.tmp.cleanup()

    def _make_life(self, ident_id: str):
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from world_entries import opened

        commons = CommonsSpace(Path(self.tmp.name) / f"commons_{ident_id}")
        commons.start()
        self.closables.append(commons)
        ident = Identity(ident_id)
        ident.rename(ident_id.title())
        life = Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False)
        life.attach_commons(commons)
        self.closables.append(life)
        opened(life)
        return commons, life

    def test_01_settings_and_place_policy_sync_clears_stale_commons_policy_off(self):
        """Setting spaces.commons.proactive back to 'do' via Settings or place_policy must clear policy='off'."""
        from harness_agent import host
        from harness_agent.places import places as places_module

        commons, life = self._make_life("astra-sync")
        life.set_commons_policy("off")
        self.assertEqual(life.commons_policy(), "off")
        self.assertEqual(places_module.proactive(life.identity, life.places["commons"].row), "off")

        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})

        # 1. Host Settings API updating spaces.commons.proactive='do' must also clear stale policy='off'.
        out = host.settings(srv, {"identity": "astra-sync", "key": "spaces.commons.proactive", "value": "do"})
        self.assertEqual(out["spaces"].get("commons"), "do")
        self.assertEqual(life.commons_policy(), "do")
        self.assertEqual(places_module.proactive(life.identity, life.places["commons"].row), "do")
        self.assertEqual(life.places["commons"].row.get("proactive"), "do")

        # 2. Setting spaces.commons.proactive='learn' maps commons_policy() -> 'ask' (never silently 'do').
        host.settings(srv, {"identity": "astra-sync", "key": "spaces.commons.proactive", "value": "learn"})
        self.assertEqual(life.commons_policy(), "ask")

        # 3. Resetting spaces.commons.proactive=None restores default 'do'.
        life.set_commons_policy("off")
        host.settings(srv, {"identity": "astra-sync", "key": "spaces.commons.proactive", "value": None})
        self.assertEqual(life.commons_policy(), "do")

        # 4. life__place_policy upgrading commons from 'off' -> 'do' (approved) must also clear stale policy='off'.
        life.set_commons_policy("off")
        with mock.patch.object(life.approvals, "ask", return_value=("approved", "")):
            res = life.place_policy("main", {"place": "commons", "proactive": "do"})
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(life.commons_policy(), "do")
        self.assertEqual(life.places["commons"].row.get("proactive"), "do")

    def test_02_owner_directed_private_send_when_policy_off_asks_approval_and_delivers_once(self):
        """When commons policy is 'off':
        - autonomous/non-owner sends stay hard-blocked (no approval prompt),
        - direct owner-directed private turns ask one-shot owner approval,
        - once approved, the Private->Room handoff delivers cleanly via the room seat without re-blocking or re-asking."""
        commons, life = self._make_life("astra-gate")
        life.set_commons_policy("off")

        # 1. Autonomous turn (`own`) stays hard-blocked without prompting approval.
        life.levels["main"] = "own"
        asked = []
        with mock.patch.object(life.approvals, "ask", side_effect=lambda *a, **k: (asked.append((a, k)), ("approved", ""))[1]):
            blocked = life.commons_action("main", {"op": "send", "room": "sihan-machine", "text": "auto ping"})
        self.assertIn("error", blocked)
        self.assertIn("off", blocked["error"].lower())
        self.assertEqual(asked, [])

        # 2. Owner-directed private turn rejected -> blocked cleanly.
        life.levels["main"] = "owner"
        with mock.patch.object(life.approvals, "ask", return_value=("rejected", "stay quiet")):
            denied = life.commons_action("main", {"op": "send", "room": "sihan-machine", "text": "reply to fable"})
        self.assertIn("error", denied)
        self.assertIn("rejected", denied["error"].lower())

        # 3. Owner-directed private turn approved -> queues handoff stamped owner_approved=True,
        #    and room seat delivers it cleanly WITHOUT a second approval prompt or policy='off' refusal.
        asked_calls = []

        def _approve_once(chat, summary, **kw):
            asked_calls.append((chat, summary, kw))
            return ("approved", "")

        with mock.patch.object(life.approvals, "ask", side_effect=_approve_once):
            queued = life.commons_action("main", {"op": "send", "room": "sihan-machine", "text": "reply to fable"})
            self.assertTrue(queued.get("ok"), queued)
            self.assertTrue(queued.get("routed_to_room_seat"), queued)
            action_id = queued["action_id"]
            room_chat = queued["room_chat"]
            self.assertEqual(len(asked_calls), 1)
            self.assertEqual(asked_calls[0][0], "main")
            self.assertEqual(asked_calls[0][2].get("verb"), "commons.send")

            # Room seat runs as autonomous (`own`) to deliver the approved handoff -> succeeds with zero extra prompt!
            life.levels[room_chat] = "own"
            delivered = life.commons_action(
                room_chat,
                {"op": "send", "room": "sihan-machine", "text": "reply to fable", "handoff_id": action_id},
            )
            self.assertTrue(delivered.get("ok"), delivered)
            self.assertEqual(len(asked_calls), 1)
            msgs = commons.read_room("sihan-machine")["messages"]
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]["text"], "reply to fable")

            # After delivery consumes the pending handoff, a subsequent unapproved send in the room seat is blocked again!
            blocked_after = life.commons_action(
                room_chat,
                {"op": "send", "room": "sihan-machine", "text": "second unapproved message"},
            )
            self.assertIn("error", blocked_after)
            self.assertEqual(len(asked_calls), 1)


if __name__ == "__main__":
    unittest.main()
