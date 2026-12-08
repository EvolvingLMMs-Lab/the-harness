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
from harness_agent.places.chats import MAIN, Chats
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity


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

    def test_place_chat_has_turns_tracks_real_turns_and_legacy_state_not_passive_events(self):
        place_chat = "place-demo-proj"
        self.chats.ensure(place_chat, kind="place", title="demo-proj", place="demo-proj")
        row0 = next(r for r in self.chats.listing() if r["chat"] == place_chat)
        self.assertFalse(row0["has_turns"])
        base_updated = row0["updated"]

        # Passive folder.changed events must keep has_turns=False, unread=0, and updated unchanged
        time.sleep(0.02)
        self.chats.record(place_chat, "event", quiet=True, kind="folder.changed", place="demo-proj", data={"path": "a.py"})
        row1 = next(r for r in self.chats.listing() if r["chat"] == place_chat)
        self.assertFalse(row1["has_turns"])
        self.assertEqual(row1["unread"], 0)
        self.assertEqual(row1["updated"], base_updated)

        # Silent autonomous completion (`done`) marks has_turns=True without marking unread
        self.chats.record(place_chat, "done", note="checked repo, nothing to report")
        row2 = next(r for r in self.chats.listing() if r["chat"] == place_chat)
        self.assertTrue(row2["has_turns"])
        self.assertEqual(row2["unread"], 0)

        # Autonomous reply keeps has_turns=True and marks unread + updates activity time
        time.sleep(0.02)
        self.chats.record(place_chat, "reply", text="Found a regression in tests")
        row3 = next(r for r in self.chats.listing() if r["chat"] == place_chat)
        self.assertTrue(row3["has_turns"])
        self.assertEqual(row3["unread"], 1)
        self.assertGreater(row3["updated"], base_updated)

        # Legacy place chat with existing state.json (but no meta.has_turns) also reports has_turns=True
        legacy_chat = "place-legacy-proj"
        self.chats.ensure(legacy_chat, kind="place", title="legacy-proj", place="legacy-proj")
        (self.chats.folder(legacy_chat) / "state.json").write_text("{}", encoding="utf-8")
        legacy_row = next(r for r in self.chats.listing() if r["chat"] == legacy_chat)
        self.assertTrue(legacy_row["has_turns"])


    def test_app_rules_and_place_endpoints_support_draft_place_scope_without_weakening_id_check(self):
        from types import SimpleNamespace
        from harness_app import host as app_host

        proj_a = Path(self.tmp.name) / "proj-a"
        proj_a.mkdir()
        (proj_a / "AGENTS.md").write_text("# Project A rules\n", encoding="utf-8")
        (proj_a / "hello.txt").write_text("hello world\n", encoding="utf-8")

        life = Life(self.identity, tasks=lambda row=None: None)
        self.addCleanup(life.close)
        life.places["proj-a"] = SimpleNamespace(
            row={"id": "proj-a", "kind": "folder", "title": "folder · proj-a", "folder": str(proj_a)}, close=lambda: None
        )
        srv = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda _ident: life)})

        # Security boundary: passing UI sentinel "__draft__" as chat must still be rejected.
        with self.assertRaisesRegex(ValueError, "identity/session IDs"):
            app_host.rules(srv, {"identity": "default", "chat": "__draft__"})

        # 1. Loose draft (no chat, no place): succeeds with global + persona files only.
        loose = app_host.rules(srv, {"identity": "default"})
        self.assertIsNone(loose["project"])
        self.assertIsNone(loose["place"])
        self.assertTrue(any(f["scope"] == "global" and f["name"] == "AGENTS.md" for f in loose["files"]))
        self.assertFalse(any(f["scope"] == "project" for f in loose["files"]))

        # 2. Project draft (no chat, explicit registered place): resolves project rules and supports writes.
        scoped = app_host.rules(srv, {"identity": "default", "place": "proj-a"})
        self.assertEqual(scoped["project"], "proj-a")
        self.assertEqual(scoped["place"], "proj-a")
        proj_rules = {f["name"]: f for f in scoped["files"] if f["scope"] == "project"}
        self.assertIn("AGENTS.md", proj_rules)
        self.assertIn("Project A rules", proj_rules["AGENTS.md"]["text"])

        app_host.rules(srv, {
            "identity": "default",
            "place": "proj-a",
            "scope": "project",
            "file": "AGENTS.md",
            "text": "# Updated A\n",
        })
        self.assertEqual((proj_a / "AGENTS.md").read_text(encoding="utf-8"), "# Updated A\n")

        # Editing a memory belonging to another project while in proj-a draft must NOT overwrite its place.
        saved_b = self.identity.save_memory_file("note_b.md", "Project B note", scope="project", place="proj-b")
        self.assertEqual(saved_b["place"], "proj-b")
        raw_b = (self.identity.directory / "memory" / "note_b.md").read_text(encoding="utf-8")
        app_host.rules(srv, {
            "identity": "default",
            "place": "proj-a",
            "scope": "memory",
            "file": "note_b.md",
            "text": raw_b.replace("Project B note", "Project B note edited"),
        })
        after_b = (self.identity.directory / "memory" / "note_b.md").read_text(encoding="utf-8")
        self.assertIn('place: "proj-b"', after_b)
        self.assertNotIn("proj-a", after_b)

        # 3. Workspace helpers (place_tree, place_file, place_search, place_changes) resolve explicit place.
        tree = app_host.place_tree(srv, {"identity": "default", "place": "proj-a"})
        self.assertEqual(tree["folder"], "proj-a")
        self.assertIn("hello.txt", [e["name"] for e in tree["entries"]])

        f_read = app_host.place_file(srv, {"identity": "default", "place": "proj-a", "path": "hello.txt"})
        self.assertIn("hello world", f_read["text"])

        found = app_host.place_search(srv, {"identity": "default", "place": "proj-a", "q": "hello"})
        self.assertEqual(found["folder"], "proj-a")
        self.assertTrue(any(m["path"] == "hello.txt" for m in found["matches"]))

        changes = app_host.place_changes(srv, {"identity": "default", "place": "proj-a"})
        self.assertEqual(changes["folder"], "proj-a")
        self.assertEqual(changes["worktree"], {"is_worktree": False})

    def test_session_startup_timeout_closes_run_and_releases_waiting_driver(self):
        import threading
        from harness_agent.runtime.session import Session

        closed = threading.Event()
        released = threading.Event()

        class HangingRun:
            status = "STARTING"
            _closing = False
            trace = type("T", (), {"subscribe": lambda self, fn: None})()

            def close(self):
                self._closing = True
                closed.set()

            def run(self):
                pass

        hanging = HangingRun()

        def factory(run_dir, **kwargs):
            def prepare_env():
                # Simulate workspaces.acquire(..., cancelled=lambda: run._closing) waiting for a slot.
                closed.wait(5.0)
                if hanging._closing:
                    raise RuntimeError("cancelled")

            def release_env():
                released.set()

            return hanging, prepare_env, release_env

        sess = Session(self.identity, chat=object(), runner_factory=factory)
        sess.startup_timeout = 0.15
        with self.assertRaisesRegex(RuntimeError, "timed out starting chat brain"):
            sess._ensure_run()
        self.assertTrue(closed.is_set(), "startup timeout must close the hanging TaskRun")
        self.assertTrue(released.wait(2.0), "waiting driver must exit and release resources after timeout")
        self.assertIsNotNone(sess._task_thread)
        sess._task_thread.join(2.0)
        self.assertFalse(sess._task_thread.is_alive())
        self.assertIsNone(sess._task_run)

    def test_non_message_events_and_silent_wakes_never_mark_unread_or_block_opened(self):
        chat = self.chats.new("Quiet BG")
        base_updated = next(r for r in self.chats.listing() if r["chat"] == chat)["updated"]
        time.sleep(0.02)

        # Non-message world/telemetry events and silent wakes must NOT bump unread or updated.
        self.chats.record(chat, "event", kind="desktop.active", data={"window": "Code"})
        self.chats.record(chat, "event", kind="world.idle", data={"idle_seconds": 600})
        self.chats.record(chat, "woken", why=["active_idle"])
        self.chats.record(chat, "task_step", kind="skill", skill="read", ok=True)
        self.chats.record(chat, "done", note="nothing to report")
        self.chats.record(chat, "error", quiet=True, error="background learning retry")

        row = next(r for r in self.chats.listing() if r["chat"] == chat)
        self.assertEqual(row["unread"], 0)
        self.assertEqual(row["updated"], base_updated)

        # A real reply marks unread=1, and subsequent silent wakes must NOT prevent opened(through=reply_seq)
        # from clearing unread=0!
        reply_row = self.chats.record(chat, "reply", text="Ready for review")
        self.assertEqual(self.chats.meta(chat)["unread"], 1)
        self.chats.record(chat, "woken", why=["active_idle"])
        self.chats.record(chat, "task_step", kind="skill", skill="run", ok=True)
        self.chats.record(chat, "done", note="quiet check after reply")
        self.chats.opened(chat, through=reply_row["seq"])
        self.assertEqual(self.chats.meta(chat)["unread"], 0)


if __name__ == "__main__":
    unittest.main()
