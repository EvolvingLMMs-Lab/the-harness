"""Contract tests for context window occupancy vs cumulative turn billing tokens across
Session, Life.context(), overview, and TUI."""

from __future__ import annotations

import gc
import json
import os
import sqlite3
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.tui import control as tui_control
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import Session
from harness_agent.memory.state import Identity
from harness_app import overview as app_overview


class ContextOccupancyContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env_home = str(self.root / "home")
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home})
        self._env.start()
        self.addCleanup(self._env.stop)
        self.identity = Identity("default", create=True)
        self.life = Life(self.identity)
        self.addCleanup(self.life.close)
        self.chats = self.life.chats

    def _session(self, chat_id: str, *, native_agent: bool = False, model: str = "gemini-4-neon") -> Session:
        sess = Session(
            self.identity,
            SimpleNamespace(model=model, backend="acp" if native_agent else "openai"),
            session=chat_id,
            chats=self.chats,
        )
        sess._task_run = SimpleNamespace(native_agent=native_agent, messages=[])
        return sess

    def test_external_acp_context_uses_reported_occupancy_and_option_a_breakdown(self):
        sess = self._session("acp-reported", native_agent=True)
        self.life.sessions["acp-reported"] = sess

        # Mid-turn live usage_update from ACP agent
        sess._on_trace({
            "event": "context_update",
            "context_tokens": 95000,
            "context_window": 1048576,
            "source": "reported",
        })
        self.assertEqual(sess.state["context"]["context_tokens"], 95000)
        self.assertEqual(sess.state["context"]["window"], 1048576)

        # Turn completes with huge cumulative multi-step billing tokens (13.93M) and real occupancy (142k).
        sess._on_trace({
            "event": "model_reply",
            "text": "done",
            "usage": {
                "input_tokens": 13933816,
                "output_tokens": 60496,
                "context_tokens": 142000,
                "context_window": 1048576,
                "multi_step": True,
            },
        })

        ctx = self.life.context("acp-reported")
        self.assertTrue(ctx["external"])
        self.assertEqual(ctx["source"], "reported")
        self.assertEqual(ctx["context_tokens"], 142000)
        self.assertEqual(ctx["total_used"], 142000)
        self.assertEqual(ctx["window"], 1048576)
        self.assertEqual(ctx["breakdown"], {"used": 142000, "free_space": 1048576 - 142000})
        self.assertNotIn("system_tools", ctx["breakdown"])
        self.assertNotIn("system_prompt", ctx["breakdown"])
        self.assertNotIn("messages", ctx["breakdown"])
        self.assertNotIn("autocompact_buffer", ctx["breakdown"])
        self.assertIn("details", ctx)

        # Summary, overview, and TUI all agree on the exact same 142,000 occupancy (never 13.93M).
        summary = self.life.context_summary("acp-reported")
        self.assertEqual(summary["context_tokens"], 142000)
        self.assertEqual(app_overview._read_context_summary(self.life, "acp-reported")["context_tokens"], 142000)
        tui_ctx = tui_control.context({"context": ctx})
        self.assertEqual(tui_ctx["tokens"], 142000)
        self.assertEqual(tui_ctx["window"], 1048576)

    def test_external_acp_without_usage_update_stays_unknown_instead_of_cumulative(self):
        sess = self._session("acp-no-used", native_agent=True)
        self.life.sessions["acp-no-used"] = sess

        sess._on_trace({
            "event": "model_reply",
            "text": "done",
            "usage": {
                "input_tokens": 850000,
                "output_tokens": 12000,
                "context_window": 1048576,
                "multi_step": True,
            },
        })

        ctx = self.life.context("acp-no-used")
        self.assertTrue(ctx["external"])
        self.assertEqual(ctx["source"], "unknown")
        self.assertIsNone(ctx["context_tokens"])
        self.assertIsNone(ctx["total_used"])
        self.assertEqual(ctx["window"], 1048576)
        self.assertEqual(ctx["breakdown"], {"used": None, "free_space": None})
        self.assertIsNone(tui_control.context({"context": ctx}))

    def test_legacy_corrupted_acp_state_on_disk_self_heals(self):
        chat_id = "chat-legacy-acp"
        sdir = self.identity.directory / "sessions" / chat_id
        (sdir / "run").mkdir(parents=True, exist_ok=True)
        # Reproduce exact persisted state from pre-fix multi-step ACP session (13.93M > 1.05M window).
        (sdir / "state.json").write_text(
            json.dumps({
                "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "ok"}],
                "context": {
                    "input_tokens": 13933816,
                    "output_tokens": 60496,
                    "window": 1048576,
                    "model": "gemini-4-neon",
                    "time": 1795996100.0,
                },
            }),
            encoding="utf-8",
        )
        (sdir / "run" / "conversation.json").write_text(
            json.dumps({"backend_session": {"agent": "acp:antigravity", "id": "sid-1", "window": 1048576}}),
            encoding="utf-8",
        )

        ctx = self.life.context(chat_id)
        self.assertTrue(ctx["external"])
        self.assertEqual(ctx["source"], "unknown")
        self.assertIsNone(ctx["context_tokens"])
        self.assertIsNone(ctx["total_used"])
        self.assertEqual(ctx["window"], 1048576)
        self.assertNotIn("messages", ctx["breakdown"])

        summary = self.life.context_summary(chat_id)
        self.assertIsNone(summary["context_tokens"])
        self.assertEqual(summary["window"], 1048576)
        self.assertIsNone(tui_control.context({"context": ctx}))

    def test_native_task_run_keeps_full_category_breakdown(self):
        sess = self._session("native-chat", native_agent=False, model="claude-sonnet")
        self.life.sessions["native-chat"] = sess
        sess._on_trace({
            "event": "model_reply",
            "text": "hello",
            "usage": {"input_tokens": 48000, "output_tokens": 500, "context_window": 200000},
        })

        ctx = self.life.context("native-chat")
        self.assertFalse(ctx["external"])
        self.assertEqual(ctx["source"], "reported")
        self.assertEqual(ctx["context_tokens"], 48000)
        self.assertEqual(ctx["total_used"], 48000)
        self.assertIn("messages", ctx["breakdown"])
        self.assertIn("system_tools", ctx["breakdown"])
        self.assertIn("system_prompt", ctx["breakdown"])
        self.assertIn("autocompact_buffer", ctx["breakdown"])
        self.assertEqual(tui_control.context({"context": ctx})["tokens"], 48500)


class ChatsLifecycleTests(unittest.TestCase):
    def test_database_handle_released_after_close(self):
        for kind in ("chats", "life"):
            with self.subTest(owner=kind), tempfile.TemporaryDirectory() as tmp:
                identity = Identity("cleanup", root=tmp)
                owner = Chats(identity) if kind == "chats" else Life(identity, orient_on_start=False)
                chats = owner if kind == "chats" else owner.chats
                try:
                    chats.record("main", "user", text="fixture", from_owner=True)
                    connection = chats._db()
                    path = chats.db_path
                    self.assertTrue(path.is_file())
                finally:
                    owner.close()
                with self.assertRaises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")
                # On Windows, unlink also checks that SQLite has released the OS handle.
                path.unlink()
                self.assertFalse(path.exists())

    def test_dropped_life_without_close_still_closes_chats_connection(self):
        """Dropping a `Life` the caller no longer references (without calling `.close()`)
        must not leave its chats.db connection open: `Life.__init__` must not plant a
        callback on `identity` (`_mount_index_provider`) that keeps the whole `Life` --
        and its open SQLite handle -- alive for as long as `identity` itself is alive."""
        with tempfile.TemporaryDirectory() as tmp:
            identity = Identity("cleanup-dropped-life", root=tmp)
            life = Life(identity, orient_on_start=False)
            connection = life.chats._db()
            del life
            gc.collect()
            with self.assertRaises(
                sqlite3.ProgrammingError,
                msg="chats.db connection stayed open after Life was dropped",
            ):
                connection.execute("SELECT 1")


if __name__ == "__main__":
    unittest.main()
