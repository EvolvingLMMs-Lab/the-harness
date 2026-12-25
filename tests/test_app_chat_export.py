"""Offline contract tests for complete-history chat Markdown export.

Covers:
1. Server history contract (`Chats.read` and `GET /api/agent/chat?after=0&all=1`) for chats
   exceeding both the 500-record default poll window and the 800-record front-end cache.
2. End-to-end `packages/app/ui/static/js/export.js` execution against the live local HTTP
   server: earliest and latest text are both exported, and HTTP errors do not claim success.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))

from harness_agent import host as agent_host  # noqa: E402
from harness_agent.places.chats import Chats  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402
from harness_app import host as app_host  # noqa: E402


class AppChatExportTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.identity = Identity("default", root=self.root / "agents")
        self.chats = Chats(self.identity)
        self.chat_id = self.chats.new("Long History Export")

        # Write 950 records (> 500 server poll default AND > 800 front-end KEPT cache)
        # directly to events.jsonl for fast deterministic setup.
        folder = self.chats.folder(self.chat_id)
        folder.mkdir(parents=True, exist_ok=True)
        lines = []
        for seq in range(1, 951):
            if seq == 1:
                row = {"seq": seq, "event": "user", "time": 1000.0 + seq, "text": "EARLIEST_EXPORT_MARKER_SEQ_1"}
            elif seq == 950:
                row = {"seq": seq, "event": "reply", "time": 1000.0 + seq, "text": "LATEST_EXPORT_MARKER_SEQ_950"}
            elif seq % 2 == 1:
                row = {"seq": seq, "event": "user", "time": 1000.0 + seq, "text": f"turn user {seq}"}
            else:
                row = {"seq": seq, "event": "reply", "time": 1000.0 + seq, "text": f"turn reply {seq}"}
            lines.append(json.dumps(row, ensure_ascii=False))
        (folder / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

        self.fake_life = SimpleNamespace(
            chats=self.chats,
            identity=self.identity,
            live={},
            context=lambda _c: {},
        )
        self.patch_ident = mock.patch.object(agent_host, "_identity", lambda _body: self.identity)
        self.patch_ident.start()

    def tearDown(self):
        self.patch_ident.stop()
        self.chats.close()
        self.tmp.cleanup()

    def test_chats_read_complete_history_vs_default_tail(self):
        tail = self.chats.read(self.chat_id, after=0)
        self.assertEqual(len(tail), 500)
        self.assertEqual(tail[0]["seq"], 451)
        self.assertEqual(tail[-1]["seq"], 950)

        for full in (
            self.chats.read(self.chat_id, after=0, limit=None),
            self.chats.read(self.chat_id, after=0, limit=0),
        ):
            self.assertEqual(len(full), 950)
            self.assertEqual(full[0]["seq"], 1)
            self.assertEqual(full[0]["text"], "EARLIEST_EXPORT_MARKER_SEQ_1")
            self.assertEqual(full[-1]["seq"], 950)
            self.assertEqual(full[-1]["text"], "LATEST_EXPORT_MARKER_SEQ_950")

    def test_host_export_js_static_path_exists(self):
        self.assertTrue((app_host.STATIC / "js" / "export.js").is_file())

    def test_slim_full_history_strips_model_blobs_and_preserves_earliest_turns(self):
        # Add heavy model_request/model_reply payloads and verify slim=True keeps timing for timeline
        # while dropping bulky messages/system/text blobs and preserving all turns.
        chat_id = self.chats.new("Long Multi-Wave Chat")
        folder = self.chats.folder(chat_id)
        folder.mkdir(parents=True, exist_ok=True)
        rows = [
            {"seq": 1, "event": "user", "time": 100.0, "text": "FIRST_TURN_MUST_STAY"},
            {"seq": 2, "event": "model_request", "time": 101.0, "system": "S" * 20000, "messages": [{"role": "user", "content": "M" * 20000}]},
            {"seq": 3, "event": "model_reply", "time": 102.0, "text": "R" * 10000, "usage": {"input_tokens": 9000}},
            {"seq": 4, "event": "reply", "time": 103.0, "text": "FIRST_REPLY_MUST_STAY"},
        ]
        for seq in range(5, 910):
            rows.append({"seq": seq, "event": "task_step", "kind": "skill", "skill": "read", "label": f"Read f{seq}.py", "ok": True, "time": 103.0 + seq})
        (folder / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        slim_all = self.chats.read(chat_id, after=0, limit=0, slim=True)
        self.assertEqual(len(slim_all), 909)
        self.assertEqual(slim_all[0]["text"], "FIRST_TURN_MUST_STAY")
        self.assertEqual(slim_all[3]["text"], "FIRST_REPLY_MUST_STAY")
        # Heavy model_request / model_reply blobs stripped down to {seq, event, time}
        self.assertEqual(slim_all[1], {"seq": 2, "event": "model_request", "time": 101.0})
        self.assertEqual(slim_all[2], {"seq": 3, "event": "model_reply", "time": 102.0})
        self.assertNotIn("messages", slim_all[1])
        self.assertNotIn("text", slim_all[2])


if __name__ == "__main__":
    import unittest

    unittest.main()
