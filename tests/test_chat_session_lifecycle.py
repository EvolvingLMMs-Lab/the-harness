"""Regression tests for chat session lifecycle: whitelist unread/updated, created, rewind, and atomic new_chat."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from harness.sdk import Problem, data
from harness_agent import host as agent_host
from harness_agent.chats import MAIN, Chats
from harness_agent.life import Life
from harness_agent.state import Identity


class ChatSessionLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.identity = Identity("default")
        self.chats = Chats(self.identity)

    def test_background_and_intermediate_events_do_not_mark_unread_or_bump_updated(self):
        main_row = next(r for r in self.chats.listing() if r["chat"] == MAIN)
        base_updated = main_row["updated"]
        base_created = main_row["created"]
        self.assertGreater(base_created, 0)
        self.assertAlmostEqual(base_updated, base_created, places=3)

        time.sleep(0.02)
        noisy = [
            ("life", {"state": "started"}),
            ("life", {"state": "stopped"}),
            ("dreamed", {"merged": 1}),
            ("deferred", {"reason": "idle"}),
            ("awake", {"reason": "reset"}),
            ("approval_answer", {"code": "abc", "accept": True}),
            ("queued", {"job": "j1"}),
            ("task_step", {"kind": "cell", "label": "run"}),
            ("action", {"verb": "task", "goal": "work"}),
            ("outcome", {"verb": "task", "end": "done"}),
            ("model_request", {"model": "m"}),
            ("model_reply", {"text": "x"}),
            ("checkpoint", {"target_seq": 1}),
            ("reaction", {"node": "dreaming", "about": "consolidate"}),
            ("learned", {"kind": "skill", "name": "s1", "evidence": "proposed"}),
            ("summary", {"text": "Since yesterday"}),
            ("event", {"kind": "agent.reset", "data": {"date": "2026-11-28"}}),
            ("event", {"kind": "folder.changed", "data": {"path": "a.py"}}),
            ("approval", {"code": "ap1", "in_chat": "chat-other"}),
        ]
        for ev, payload in noisy:
            self.chats.record(MAIN, ev, **payload)

        row = next(r for r in self.chats.listing() if r["chat"] == MAIN)
        self.assertEqual(row["unread"], 0)
        self.assertEqual(row["updated"], base_updated)

    def test_turn_boundaries_and_alerts_update_updated_and_unread_and_sort_order(self):
        older = self.chats.new("Older")
        time.sleep(0.02)
        newer = self.chats.new("Newer")

        older_row0 = next(r for r in self.chats.listing() if r["chat"] == older)
        newer_row0 = next(r for r in self.chats.listing() if r["chat"] == newer)
        self.assertLess(older_row0["created"], newer_row0["created"])

        # Intermediate tool steps in `older` must NOT bump it above `newer`
        time.sleep(0.02)
        self.chats.record(older, "task_step", kind="cell", label="step 1")
        self.chats.record(older, "action", verb="shell")
        ordered = [r["chat"] for r in self.chats.listing() if r["chat"] != MAIN]
        self.assertEqual(ordered, [newer, older])

        # User message in `older` bumps `updated` (not unread) and floats `older` to top
        time.sleep(0.02)
        self.chats.record(older, "user", text="revive", from_owner=True)
        older_row1 = next(r for r in self.chats.listing() if r["chat"] == older)
        self.assertEqual(older_row1["unread"], 0)
        self.assertGreater(older_row1["updated"], newer_row0["updated"])
        self.assertEqual(older_row1["created"], older_row0["created"])
        ordered = [r["chat"] for r in self.chats.listing() if r["chat"] != MAIN]
        self.assertEqual(ordered, [older, newer])

        # Reply in `newer` bumps both `updated` and `unread`
        time.sleep(0.02)
        self.chats.record(newer, "reply", text="done!")
        newer_row1 = next(r for r in self.chats.listing() if r["chat"] == newer)
        self.assertEqual(newer_row1["unread"], 1)
        self.assertGreater(newer_row1["updated"], older_row1["updated"])

        # External channel message increments unread and bumps updated
        place_chat = "place-qq-1"
        self.chats.ensure(place_chat, kind="place", title="Group", place="qq", thing="group:1")
        self.chats.record(place_chat, "event", kind="qq.message", data={"text": "hi"})
        place_row = next(r for r in self.chats.listing() if r["chat"] == place_chat)
        self.assertEqual(place_row["unread"], 1)

    def test_legacy_chat_without_meta_updated_ignores_trailing_bookkeeping(self):
        chat = self.chats.new("Legacy")
        meta_path = self.chats.folder(chat) / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["created"] = 1000.0
        meta.pop("updated", None)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

        events_path = self.chats.folder(chat) / "events.jsonl"
        rows = [
            {"seq": 1, "event": "user", "time": 2000.0, "text": "hi"},
            {"seq": 2, "event": "reply", "time": 2100.0, "text": "hello"},
            {"seq": 3, "event": "event", "time": 9000.0, "kind": "agent.reset"},
            {"seq": 4, "event": "dreamed", "time": 9100.0},
            {"seq": 5, "event": "life", "time": 9200.0, "state": "started"},
        ]
        events_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        row = next(r for r in self.chats.listing() if r["chat"] == chat)
        self.assertEqual(row["updated"], 2100.0)
        self.assertEqual(row["created"], 1000.0)

    def test_rewind_restores_updated_to_remaining_activity_time(self):
        chat = self.chats.new("Rewind me")
        u1 = self.chats.record(chat, "user", text="first", from_owner=True)
        r1 = self.chats.record(chat, "reply", text="answer 1")
        time.sleep(0.02)
        u2 = self.chats.record(chat, "user", text="second", from_owner=True)
        self.chats.record(chat, "reply", text="answer 2")

        self.chats.rewind(chat, u2["seq"])
        row = next(r for r in self.chats.listing() if r["chat"] == chat)
        self.assertAlmostEqual(row["updated"], r1["time"], places=3)
        self.assertEqual(row["unread"], 0)

        # Rewinding back to the first message falls back to `created`
        self.chats.rewind(chat, u1["seq"])
        row2 = next(r for r in self.chats.listing() if r["chat"] == chat)
        self.assertAlmostEqual(row2["updated"], row2["created"], places=3)

    def test_new_chat_endpoint_rolls_back_on_invalid_model_and_applies_valid_mode(self):
        life = Life(self.identity, tasks=lambda row=None: None)
        self.addCleanup(life.close)

        from types import SimpleNamespace
        srv = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda _ident: life)})
        before = set(life.chats.ids())
        with mock.patch.object(agent_host, "_identity", lambda body: self.identity):
            with self.assertRaises(Problem) as err:
                agent_host.new_chat(srv, {"identity": "default", "title": "Draft", "model": "nonexistent-model-xyz"})
            self.assertEqual(err.exception.code, "no_model")
            self.assertEqual(set(life.chats.ids()), before)

            created = agent_host.new_chat(srv, {"identity": "default", "title": "新对话", "title_source": "default", "mode": "plan"})
        chat_id = created["chat"]
        meta = life.chats.meta(chat_id)
        self.assertEqual(meta["mode"], "plan")
        self.assertEqual(meta["title_source"], "default")


if __name__ == "__main__":
    unittest.main()
