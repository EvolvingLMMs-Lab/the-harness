"""Regression tests for AcpConversationRun._resolve_permission enforcing bridge_allowed for worker sessions."""
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "external-agents")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_external_agents.conversation import AcpConversationRun


class TestAcpWorkerPermissionGate(unittest.TestCase):
    def _make_run(self, *, is_worker: bool, authority: str = "owner", shared_room: bool = False):
        run = AcpConversationRun.__new__(AcpConversationRun)
        run._lock = threading.Lock()
        run.is_worker = is_worker
        run.authority = authority
        run.shared_room = shared_room
        run._turn_refusals = []
        run._seen_tool_calls = {}
        run._pending_permissions = set()
        run._replies = []
        run._reply_permission = lambda identifier, option_id: run._replies.append((identifier, option_id))
        return run

    def _permission_params(self, title: str, call_id: str = "tc-1") -> dict:
        return {
            "toolCallId": call_id,
            "toolCall": {
                "toolCallId": call_id,
                "title": title,
                "kind": "other",
            },
            "options": [
                {"optionId": "allow_once", "kind": "allow_once"},
                {"optionId": "reject_once", "kind": "reject_once"},
            ],
        }

    def test_worker_session_rejects_disallowed_host_bridge_tool(self):
        run = self._make_run(is_worker=True, authority="owner", shared_room=False)
        self.assertFalse(run._is_restricted_session())

        run._resolve_permission("req-1", self._permission_params("mcp__harness-host__life__remember"))

        self.assertEqual(run._replies, [("req-1", "reject_once")])
        self.assertEqual(len(run._turn_refusals), 1)
        self.assertIn("read-only host tools", run._turn_refusals[0]["reason"])

    def test_worker_session_allows_whitelisted_readonly_host_bridge_tool(self):
        run = self._make_run(is_worker=True, authority="owner", shared_room=False)

        run._resolve_permission("req-2", self._permission_params("mcp__harness-host__life__recall"))

        self.assertEqual(run._replies, [("req-2", "allow_once")])
        self.assertEqual(run._turn_refusals, [])

    def test_non_worker_owner_session_still_allows_host_bridge_tool(self):
        run = self._make_run(is_worker=False, authority="owner", shared_room=False)

        run._resolve_permission("req-3", self._permission_params("mcp__harness-host__life__remember"))

        self.assertEqual(run._replies, [("req-3", "allow_once")])
        self.assertEqual(run._turn_refusals, [])


if __name__ == "__main__":
    unittest.main()
