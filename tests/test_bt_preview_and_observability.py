"""Regression and contract tests for Behavior Tree dry-run preview, wake observability,
actionable validation error vocabulary, and objective memory `chars`/`limit` previews."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.chats import MAIN
from harness_agent.memory.learning import MAX_MEMORY_ENTRY_CHARS
from harness_agent.runtime.life import Job, Life
from harness_agent.tree.reactions import FACTS
from harness_agent.memory.state import ENTRY_CHARS, Identity
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES, HostToolServer


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _DummyChat:
    model = "fake-model"

    def complete(self, system, messages, **kwargs):
        return type("Reply", (), {"text": '{"propose": "nothing"}', "usage": {}, "seconds": 0.01})()


class _FakePlace:
    def __init__(self, pid: str, kind: str = "folder"):
        self.id = pid
        self.kind = kind
        self.row = {"id": pid, "kind": kind, "title": pid}

    def close(self):
        return None


class TestBTPreviewAndObservability(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self.now = 1_796_400_000.0
        self.identity = Identity("neon")
        self.life = Life(
            self.identity,
            model=lambda *a, **k: _DummyChat(),
            clock=lambda: self.now,
            orient_on_start=False,
        )
        self.life.places["repo"] = _FakePlace("repo", kind="folder")
        self.life.places["commons"] = _FakePlace("commons", kind="space")

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def test_preview_add_replays_traces_with_zero_disk_or_git_mutation(self):
        # Seed traces: 3 recent folder.changed, 1 recent commons.message, 1 recent owner.message, 1 old trace (>72h)
        for i in range(3):
            self.life.compiler.trace.append({
                "time": self.now - (i + 1) * 600,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "unhandled_world",
                "event_kind": "folder.changed",
                "scope": "world",
                "addressed": False,
                "decision": "silent_done",
            })
        self.life.compiler.trace.append({
            "time": self.now - 300,
            "chat": MAIN,
            "place": "commons",
            "trigger_node": "unhandled_world",
            "event_kind": "commons.message",
            "scope": "world",
            "addressed": False,
            "decision": "silent_done",
        })
        self.life.compiler.trace.append({
            "time": self.now - 120,
            "chat": MAIN,
            "place": None,
            "trigger_node": "owner_message",
            "event_kind": "owner.message",
            "scope": "owner",
            "addressed": True,
            "decision": "replied",
        })
        # Outside 72h window (100h ago)
        self.life.compiler.trace.append({
            "time": self.now - 100 * 3600,
            "chat": MAIN,
            "place": "repo",
            "trigger_node": "unhandled_world",
            "event_kind": "folder.changed",
            "scope": "world",
            "addressed": False,
            "decision": "silent_done",
        })

        head_before = self.life.tree.git.head_sha()
        log_before = len(self.life.tree.git_log(50))
        nodes_before = sorted(p.name for p in (self.life.tree.repo_dir / "nodes").glob("*.json"))
        stats_before = (
            self.life.tree.stats_path.read_text(encoding="utf-8")
            if self.life.tree.stats_path.exists()
            else None
        )

        res = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "name": "mute_repo_folder_changed",
                "about": "mute routine folder changes in repo",
                "when": {"event": "folder.changed", "place": "repo"},
                "do": {"nothing": True},
                "parent": "paced_own",
                "before": "unhandled_world",
            },
        )

        self.assertTrue(res["preview"])
        self.assertTrue(res["valid"])
        self.assertTrue(res["invariant_ok"])
        self.assertEqual(res["preview_op"], "add")
        self.assertEqual(res["window_hours"], 72)
        self.assertEqual(res["replayed_events"], 5)
        self.assertEqual(res["changed_count"], 3)
        self.assertEqual(res["newly_absorbed_count"], 3)
        self.assertEqual(res["newly_woken_count"], 0)
        self.assertEqual(res["newly_skill_count"], 0)
        self.assertEqual(res["owner_events_affected"], 0)
        self.assertTrue(res["owner_message_protected"])
        self.assertEqual(res["rollback_op"], "git_revert")
        self.assertEqual(len(res["changes"]), 3)
        first = res["changes"][0]
        self.assertEqual(first["event"], "folder.changed")
        self.assertEqual(first["place"], "repo")
        self.assertEqual(first["before_node"], "unhandled_world")
        self.assertEqual(first["before_action"], "wake")
        self.assertEqual(first["after_node"], "mute_repo_folder_changed")
        self.assertEqual(first["after_action"], "nothing")
        self.assertIsInstance(first["time"], str)

        # Verify 100% zero side effects on disk, git, stats, and in-memory live tree
        self.assertIsNone(self.life.tree.node("mute_repo_folder_changed"))
        self.assertEqual(self.life.tree.git.head_sha(), head_before)
        self.assertEqual(len(self.life.tree.git_log(50)), log_before)
        self.assertTrue(self.life.tree.git_status()["clean"])
        nodes_after = sorted(p.name for p in (self.life.tree.repo_dir / "nodes").glob("*.json"))
        self.assertEqual(nodes_after, nodes_before)
        stats_after = (
            self.life.tree.stats_path.read_text(encoding="utf-8")
            if self.life.tree.stats_path.exists()
            else None
        )
        self.assertEqual(stats_after, stats_before)

    def test_preview_canary_empty_traces_batch_and_invariant_rejection(self):
        head_before = self.life.tree.git.head_sha()

        # 1. Empty traces still run deterministic owner.message canary
        empty_res = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "preview_op": "batch",
                "ops": [
                    {
                        "op": "add",
                        "name": "ctx_group_preview",
                        "kind": "parallel",
                        "policy": "collect",
                        "parent": "root",
                        "when": {"action": "ship_pr"},
                    },
                    {
                        "op": "add",
                        "name": "ctx_leaf_preview",
                        "parent": "ctx_group_preview",
                        "when": {"always": True},
                        "do": {"inject": {"text": "check diff"}},
                    },
                ],
                "window_hours": 24,
            },
        )
        self.assertTrue(empty_res["preview"])
        self.assertTrue(empty_res["valid"])
        self.assertTrue(empty_res["invariant_ok"])
        self.assertEqual(empty_res["preview_op"], "batch")
        self.assertEqual(empty_res["window_hours"], 24)
        self.assertEqual(empty_res["replayed_events"], 0)
        self.assertEqual(empty_res["changed_count"], 0)
        self.assertEqual(empty_res["owner_events_affected"], 0)
        self.assertTrue(empty_res["owner_message_protected"])
        self.assertIsNone(self.life.tree.node("ctx_group_preview"))

        # 2. Invariant-breaking candidate is rejected cleanly with actionable hints
        self.life.levels[MAIN] = "own"
        bad_res = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "preview_op": "remove",
                "name": "owner_message",
            },
        )
        self.assertTrue(bad_res["preview"])
        self.assertFalse(bad_res["valid"])
        self.assertFalse(bad_res["invariant_ok"])
        self.assertIn("error", bad_res)
        self.assertIn("repo", bad_res["valid_places"])
        self.assertEqual(bad_res["valid_facts"], list(FACTS))
        self.assertIn("dispatch", bad_res["parent_nodes"])

        # 3. MCP bridge returns structured invalid preview JSON instead of dropping fields
        sess = self.life._session(MAIN)
        host_tools = sess._host_tools(type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})())
        srv = HostToolServer(host_tools)
        try:
            mcp_res = srv.invoke("life__tree_evolve", {"op": "preview", "preview_op": "remove", "name": "owner_message"})
            self.assertTrue(mcp_res["ok"])
            parsed = json.loads(mcp_res["text"])
            self.assertTrue(parsed["preview"])
            self.assertFalse(parsed["valid"])
            self.assertFalse(parsed["invariant_ok"])
            self.assertIn("parent_nodes", parsed)
        finally:
            srv.close()

        self.assertEqual(self.life.tree.git.head_sha(), head_before)
        self.assertTrue(self.life.tree.git_status()["clean"])

    def test_mcp_tree_evolve_schema_stays_under_cap_with_preview_fields(self):
        sess = self.life._session(MAIN)
        host_tools = sess._host_tools(type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})())
        srv_capped = HostToolServer(host_tools)
        srv_raw = HostToolServer(host_tools, max_tool_schema_bytes=None)
        try:
            capped = {d["name"]: d for d in srv_capped.list_descriptors()}
            raw = {d["name"]: d for d in srv_raw.list_descriptors()}
        finally:
            srv_capped.close()
            srv_raw.close()

        raw_desc = raw["life__tree_evolve"]
        capped_desc = capped["life__tree_evolve"]
        self.assertLessEqual(_byte_len(raw_desc), DEFAULT_MAX_TOOL_SCHEMA_BYTES)
        self.assertLessEqual(_byte_len(capped_desc), DEFAULT_MAX_TOOL_SCHEMA_BYTES)
        props = capped_desc["inputSchema"]["properties"]
        self.assertIn("preview", props["op"]["enum"])
        self.assertIn("preview_op", props)
        self.assertIn("window_hours", props)

    def test_recent_wake_summary_and_private_vs_shared_review_and_dreaming(self):
        for i in range(4):
            self.life.compiler.trace.append({
                "time": self.now - (10 - i) * 60,
                "chat": MAIN,
                "place": "commons",
                "trigger_node": "unhandled_world",
                "event_kind": "commons.message",
                "scope": "world",
                "decision": "silent_done",
            })
        for i in range(2):
            self.life.compiler.trace.append({
                "time": self.now - (5 - i) * 60,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "unhandled_world",
                "event_kind": "folder.changed",
                "scope": "world",
                "decision": "silent_done",
            })
        self.life.compiler.trace.append({
            "time": self.now - 30,
            "chat": MAIN,
            "place": "repo",
            "trigger_node": "named",
            "event_kind": "chat.message",
            "scope": "world",
            "decision": "replied",
        })

        summary = self.life.compiler.recent_wake_summary(limit=15)
        self.assertEqual(len(summary["recent_wakes"]), 7)
        self.assertEqual(
            set(summary["recent_wakes"][0].keys()),
            {"time", "event", "place", "node", "decision"},
        )
        self.assertEqual(
            summary["repeat_patterns"],
            [
                {"event": "commons.message", "place": "commons", "decision": "silent_done", "count": 4},
                {"event": "folder.changed", "place": "repo", "decision": "silent_done", "count": 2},
            ],
        )

        # 1. Private quiet_learning_review includes recent_wakes & repeat_patterns
        seen_private = []
        fake_sess = mock.Mock()
        fake_sess.wake = lambda why, events, **kw: seen_private.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_sess):
            self.life._run(MAIN, Job("wake", MAIN, why=["quiet learning review"], whose="own", review_only=True))
        self.assertEqual(len(seen_private), 1)
        self.assertEqual(seen_private[0]["data"]["repeat_patterns"], summary["repeat_patterns"])
        self.assertEqual(len(seen_private[0]["data"]["recent_wakes"]), 7)

        # 2. Private quiet_dreaming_consolidation includes recent_wakes & repeat_patterns
        seen_dream = []
        fake_dream = mock.Mock()
        fake_dream.wake = lambda why, events, **kw: seen_dream.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_dream):
            self.life._run(
                MAIN,
                Job("wake", MAIN, why=["quiet dreaming consolidation"], whose="own", review_only=True, dream_only=True),
            )
        self.assertEqual(len(seen_dream), 1)
        self.assertEqual(seen_dream[0]["data"]["repeat_patterns"], summary["repeat_patterns"])
        self.assertEqual(len(seen_dream[0]["data"]["recent_wakes"]), 7)

        # 3. Shared chat quiet_learning_review MUST NOT leak recent_wakes or repeat_patterns (L4)
        self.life.chats.ensure("shared-room", kind="place", title="Shared", place="commons", thing="group:42")
        seen_shared = []
        fake_shared = mock.Mock()
        fake_shared.wake = lambda why, events, **kw: seen_shared.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_shared):
            self.life._run(
                "shared-room",
                Job("wake", "shared-room", why=["quiet learning review"], whose="own", review_only=True),
            )
        self.assertEqual(len(seen_shared), 1)
        self.assertNotIn("recent_wakes", seen_shared[0]["data"])
        self.assertNotIn("repeat_patterns", seen_shared[0]["data"])

        # 4. HTTP backend parity: review() includes wake summary for private chat, excludes for shared
        self.life.chats.record(MAIN, "owner", text="hello")
        self.life.chats.record("shared-room", "owner", text="hi room")
        captured_contents = []

        def _fake_ask(system, content, chat):
            captured_contents.append((chat, json.loads(content)))
            return {"propose": "nothing"}

        with mock.patch.object(self.life.learning, "_ask", side_effect=_fake_ask):
            self.life.learning.review(MAIN)
            self.life.learning.review("shared-room")
        by_chat = dict(captured_contents)
        self.assertEqual(by_chat[MAIN]["you_know"]["repeat_patterns"], summary["repeat_patterns"])
        self.assertIn("recent_wakes", by_chat[MAIN]["you_know"])
        self.assertNotIn("recent_wakes", by_chat["shared-room"]["you_know"])
        self.assertNotIn("repeat_patterns", by_chat["shared-room"]["you_know"])

    def test_tree_evolve_validation_error_returns_live_vocabulary_and_respects_l4(self):
        self.life.compiler.trace.append({
            "time": self.now - 60,
            "chat": MAIN,
            "place": "repo",
            "event_kind": "folder.changed",
            "scope": "world",
            "decision": "silent_done",
        })
        self.life.learning.learn_skill(
            MAIN,
            {"name": "ship_pr", "description": "Ship a clean PR", "body": "Run tests first.", "code": "def main(event=None, **args):\n    return dict(shipped=True)\n", "test": "assert main() == dict(shipped=True)\n"},
        )

        err = self.life.tree_evolve(
            MAIN,
            {"op": "add", "name": "bad_rule", "parent": "missing_parent", "when": {"always": True}, "do": {"nothing": True}},
        )
        self.assertIn("error", err)
        self.assertEqual(err["valid_places"], ["commons", "repo"])
        self.assertIn("folder.changed", err["observed_events"])
        self.assertIn("ship_pr", err["valid_skills"])
        self.assertEqual(err["valid_facts"], list(FACTS))
        for expected_parent in ("root", "safety", "dispatch", "awake_own", "paced_own"):
            self.assertIn(expected_parent, err["parent_nodes"])

        # Shared chat ("other" authority) MUST NOT receive private live vocabulary
        self.life.levels["shared-room"] = "other"
        other_err = self.life.tree_evolve(
            "shared-room",
            {"op": "add", "name": "bad_rule", "when": {"always": True}, "do": {"nothing": True}},
        )
        self.assertIn("error", other_err)
        self.assertNotIn("valid_places", other_err)
        self.assertNotIn("observed_events", other_err)
        self.assertNotIn("valid_skills", other_err)
        self.assertNotIn("parent_nodes", other_err)

    def test_known_memories_includes_exact_chars_and_limit_even_when_truncated(self):
        long_hot = "H" * 850
        long_scoped = "S" * 1200
        chat_note = "C" * 450
        self.identity.remember(
            "hot_fact",
            long_hot,
            source="test",
            expected=self.identity.memory()["revision"],
            scope="private",
        )
        self.identity.remember(
            "scoped_guide",
            long_scoped,
            source="test",
            expected=self.identity.memory()["revision"],
            scope="scoped",
        )
        self.identity.remember(
            "room_note",
            chat_note,
            source="test",
            expected=self.identity.memory()["revision"],
            scope="chat",
            chat="shared-room",
        )

        # 1. Private chat view
        hot_priv, scoped_priv = self.life.learning._known_memories(chat=MAIN, place=None, private=True)
        hot_row = next(r for r in hot_priv if r["key"] == "hot_fact")
        scoped_row = next(r for r in scoped_priv if r["key"] == "scoped_guide")
        self.assertEqual(hot_row["chars"], 850)
        self.assertEqual(hot_row["limit"], ENTRY_CHARS)
        self.assertEqual(hot_row["limit"], MAX_MEMORY_ENTRY_CHARS)
        self.assertEqual(len(hot_row["text"]), 300)
        self.assertEqual(scoped_row["chars"], 1200)
        self.assertEqual(scoped_row["limit"], ENTRY_CHARS)
        self.assertEqual(len(scoped_row["text"]), 600)

        # 2. Global all-entries view (chat=None)
        hot_all, scoped_all = self.life.learning._known_memories(chat=None, private=True)
        hot_all_row = next(r for r in hot_all if r["key"] == "hot_fact")
        self.assertEqual(hot_all_row["chars"], 850)
        self.assertEqual(hot_all_row["limit"], ENTRY_CHARS)
        scoped_all_row = next(r for r in scoped_all if r["key"] == "scoped_guide")
        self.assertEqual(scoped_all_row["chars"], 1200)
        self.assertEqual(scoped_all_row["limit"], ENTRY_CHARS)

        # 3. Shared chat view preserves L4 isolation AND exposes chars/limit on chat entries
        hot_shared, scoped_shared = self.life.learning._known_memories(chat="shared-room", place=None, private=False)
        self.assertEqual(scoped_shared, [])
        self.assertEqual([r["key"] for r in hot_shared], ["room_note"])
        self.assertEqual(hot_shared[0]["chars"], 450)
        self.assertEqual(hot_shared[0]["limit"], ENTRY_CHARS)
        self.assertEqual(len(hot_shared[0]["text"]), 300)


if __name__ == "__main__":
    unittest.main()
