"""End-to-end regression and contract tests for Commons & shared-space ergonomics,
unified tool/permission boundaries, exact reaction targeting, muted-place gating,
cross-window self-continuity, pre-send freshness guard, trusted local Commons memory,
sidebar bystander quietness, and quiet_review reliability on new windows."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import Chats
from harness_agent.runtime.session import Session
from harness_agent.memory.state import Identity


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else "<done>ok</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class CommonsErgonomicsAndSafetyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def test_06_local_trusted_commons_vs_external_group_memory_boundaries(self):
        ident = Identity("neon-mem")
        chats = self._track(Chats(ident))
        ident.remember(
            "owner_secret_key", "CONFIDENTIAL-999",
            source="main", expected=ident.memory()["revision"], scope="global", visibility="private",
        )

        # Local trusted Commons room session
        commons_sess = self._track(Session(
            ident, _StubChat(), session="place-commons-room-lounge", chats=chats,
            place={"id": "commons", "title": "Commons · #Lounge", "verbs": {}, "others": True},
            bound_place="commons",
        ))
        commons_sess.authority = "other"
        commons_sess._open()
        tools = commons_sess._life_tools()

        # 1. Shared global / scoped memory can graduate out of local trusted Commons.
        tools["remember"]("owner_invoice_rule", "Use YYYY/Category naming", scope="global")
        self.assertIn("owner_invoice_rule", ident.memory(private=True)["entries"])
        self.assertEqual(ident.memory(private=True)["entries"]["owner_invoice_rule"]["visibility"], "shared")

        # 2. Writing visibility='private' from any shared room is explicitly rejected (no silent invisibility).
        with self.assertRaisesRegex(ValueError, "visibility='private'"):
            tools["remember"]("bad_priv", "secret", scope="chat", visibility="private")

        # 3. Overwriting or removing an existing visibility='private' entry from Commons is blocked (L4).
        with self.assertRaisesRegex(ValueError, "private/sealed memory"):
            tools["remember"]("owner_secret_key", "tampered", scope="global")
        with self.assertRaisesRegex(ValueError, "private/sealed memory"):
            tools["forget"]("owner_secret_key", scope="global")

        # 4. External untrusted group chat stays strictly locked to scope='chat'.
        ext_sess = self._track(Session(
            ident, _StubChat(), session="place-slack-grp", chats=chats,
            place={"id": "slack", "title": "Slack · #random", "verbs": {}, "others": True},
            bound_place="slack",
        ))
        ext_sess.authority = "other"
        ext_sess._open()
        ext_tools = ext_sess._life_tools()
        with self.assertRaisesRegex(ValueError, "only be remembered for this chat"):
            ext_tools["remember"]("injected_rule", "evil", scope="global")

if __name__ == "__main__":
    unittest.main()
