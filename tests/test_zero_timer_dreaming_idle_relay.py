"""Regression & contract tests for Module 2 (PR B1):
1. Zero-timer structural-pressure Dreaming (`substantive_turns_since_dream`, true incremental
   `memory_delta_count`, `hot_memory_ratio`, legacy node migration preserving custom edits,
   and O(1) idle memory check).
2. Closing the last two `idle_settled` holes (`_mark_active()` after `_route()` so `nothing`
   branches never clear `_idle_settled`; read-only host tools & `set_presence` exempt in
   `settle_on_quiet`).
3. Agent-perspective room relay status in `spaces_overview` (eliminating owner UI `unread`
   bleed like `last: me, 135 unread`).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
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
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.places.places import FolderPlace
from harness_agent.tree.reactions import Tree
from harness_agent.memory.state import Identity
from world_entries import opened


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else "<done>quiet</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class TestZeroTimerDreamingIdleAndRelay(unittest.TestCase):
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

    def test_01_zero_timer_dreaming_memory_delta_hot_ratio_substantive_turns_and_migration(self):
        now = [1_750_000_000.0]
        ident = Identity("neon-dream")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.clock = lambda: now[0]

        # Seed 15 pre-existing small memories and mark them consolidated.
        for i in range(15):
            ident.remember(f"k-{i}", f"fact {i}", source="owner", expected=ident.memory()["revision"])
        life.learning.consolidated()

        # Idle check with unchanged revision must NOT scan `_all_entries` and reports 0 delta.
        with mock.patch.object(type(ident), "_all_entries", side_effect=AssertionError("should not scan")):
            facts0 = life.learning.blackboard_facts(now[0])
        self.assertEqual(facts0["memory_delta_count"], 0)
        self.assertEqual(facts0["unconsolidated_memories"], 0)
        self.assertFalse(life.learning.consolidate_ready(now[0] + 48 * 3600))

        # Editing 1 existing key 4 times MUST report memory_delta_count == 1 (NOT 15, NOT 4!).
        for step in range(4):
            ident.remember("k-0", f"updated {step}", source="owner", expected=ident.memory()["revision"])
        facts1 = life.learning.blackboard_facts(now[0])
        self.assertEqual(facts1["memory_delta_count"], 1)
        self.assertEqual(facts1["unconsolidated_memories"], 1)
        self.assertFalse(life.learning.consolidate_ready(now[0]))

        # Updating 4 MORE distinct keys brings distinct delta to 5 -> triggers immediately (zero clock!).
        for i in range(1, 5):
            ident.remember(f"k-{i}", f"updated {i}", source="owner", expected=ident.memory()["revision"])
        facts5 = life.learning.blackboard_facts(now[0])
        self.assertEqual(facts5["memory_delta_count"], 5)
        self.assertTrue(life.learning.consolidate_ready(now[0]))
        life.learning.consolidated()
        self.assertFalse(life.learning.consolidate_ready(now[0]))

        # Hot-memory ratio pressure (>= 0.75 with >= 1 delta) triggers immediately, and does NOT
        # infinite-loop after consolidation completes even while hot_memory_ratio stays >= 0.75.
        big_chunk = "x" * 950
        for i in range(7):
            ident.remember(f"big-{i}", big_chunk, source="owner", expected=ident.memory()["revision"])
        life.learning.consolidated()
        self.assertGreaterEqual(life.learning.blackboard_facts(now[0])["hot_memory_ratio"], 0.75)
        self.assertFalse(life.learning.consolidate_ready(now[0]), "must not re-dream with 0 delta right after dream")
        ident.remember("big-delta", "small bump", source="owner", expected=ident.memory()["revision"])
        self.assertEqual(life.learning.blackboard_facts(now[0])["memory_delta_count"], 1)
        self.assertTrue(life.learning.consolidate_ready(now[0]))
        life.learning.consolidated()
        self.assertFalse(life.learning.consolidate_ready(now[0]))

        # Non-substantive turns (silent wakes / tiny 1-word acks) do NOT advance substantive_turns_since_dream.
        for _ in range(20):
            life.learning.turn_ended(MAIN, substantive=False)
        self.assertEqual(life.learning.blackboard_facts(now[0])["substantive_turns_since_dream"], 0)
        self.assertFalse(life.learning.consolidate_ready(now[0]))
        # Tiny ack heuristic check
        self.assertFalse(Life._is_substantive_dialogue_turn("ok", "Got it.", []))
        self.assertTrue(Life._is_substantive_dialogue_turn("ok", "Got it.", [{"event": "action", "verb": "remember"}]))
        self.assertTrue(Life._is_substantive_dialogue_turn("Please inspect the memory delta logic in learning.py", "Done.", []))

        # 12 substantive turns trigger dreaming cleanly with zero cooldown.
        for _ in range(11):
            life.learning.turn_ended(MAIN, substantive=True)
        self.assertFalse(life.learning.consolidate_ready(now[0]))
        life.learning.turn_ended(MAIN, substantive=True)
        self.assertTrue(life.learning.consolidate_ready(now[0]))

        # Legacy dreaming node migration: unmodified old default migrates; custom edits are preserved.
        ident_mig = Identity("neon-mig")
        tree_mig = Tree(ident_mig)
        dpath = tree_mig.repo_dir / "nodes" / "dreaming.json"
        old_default = json.loads(dpath.read_text(encoding="utf-8"))
        old_default["when"] = {
            "any": [
                {"all": [{"not": {"fact": "desktop_input_active", "is": True}}, {"not": {"fact": "owner_active", "is": True}}, {"event": "learning.consolidate_ready"}]},
                {"all": [
                    {"not": {"fact": "desktop_input_active", "is": True}},
                    {"not": {"fact": "owner_active", "is": True}},
                    {"fact": "busy", "is": False},
                    {"not": {"fact": "has_pending_work", "is": True}},
                    {"fact": "dreaming", "is": False},
                    {"any": [{"fact": "unconsolidated_turns", "gte": 3}, {"fact": "unconsolidated_memories", "gte": 12}]},
                ]},
            ]
        }
        old_default["enabled"] = False  # user disabled it -> must be preserved!
        dpath.write_text(json.dumps(old_default), encoding="utf-8")
        migrated = Tree(ident_mig).node("dreaming")
        self.assertIn("substantive_turns_since_dream", json.dumps(migrated["when"]))
        self.assertIn("memory_delta_count", json.dumps(migrated["when"]))
        self.assertIn("hot_memory_ratio", json.dumps(migrated["when"]))
        self.assertFalse(migrated["enabled"], "migration must preserve user's enabled=False")
        self.assertFalse((migrated.get("decorator") or {}).get("cooldown"))

        # Custom user threshold (e.g., unconsolidated_turns >= 9) must NOT be overwritten.
        ident_cust = Identity("neon-cust")
        tree_cust = Tree(ident_cust)
        cpath = tree_cust.repo_dir / "nodes" / "dreaming.json"
        custom_node = json.loads(cpath.read_text(encoding="utf-8"))
        custom_node["when"] = {"all": [{"fact": "unconsolidated_turns", "gte": 9}]}
        cpath.write_text(json.dumps(custom_node), encoding="utf-8")
        kept = Tree(ident_cust).node("dreaming")
        self.assertEqual(kept["when"], {"all": [{"fact": "unconsolidated_turns", "gte": 9}]})

    def test_02_idle_settled_survives_absorbed_nothing_events_and_readonly_quiet_wakes(self):
        ident = Identity("neon-idle")
        proj = self.root / "proj_a"
        proj.mkdir()
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.places["proj_a"] = FolderPlace(
            {"id": "proj_a", "kind": "folder", "title": "proj_a", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        life.chats.ensure("place-proj_a", kind="place", title="proj_a", place="proj_a")
        life.tree.evolve(
            authority="own",
            op="add",
            name="ignore_proj_a_folder_changed",
            parent="paced_own",
            before="unhandled_world",
            kind="leaf",
            when={"event": "folder.changed", "place": "proj_a"},
            do={"nothing": True},
            about="routine folder.changed -> ignore",
        )
        life.identity.set_setting("proactive", "on")

        # Hole 1: event absorbed by a `nothing` branch MUST NOT clear `_idle_settled`.
        life._idle_settled = True
        life._event("proj_a", {"type": "folder.changed", "data": {"paths": ["README.md"]}})
        self.assertTrue(life._idle_settled, "absorbed nothing branch must not clear _idle_settled")

        # Non-absorbed relevant world event DOES clear `_idle_settled`.
        life._event("proj_a", {"type": "folder.alert", "data": {"msg": "important"}})
        self.assertFalse(life._idle_settled)

        # Hole 2: settle_on_quiet wake calling read-only tools + set_presence + ending silently
        # MUST latch `_idle_settled = True`.
        def fake_readonly_wake(*_a, **_kw):
            life.chats.record(MAIN, "action", verb="state", args={})
            life.chats.record(MAIN, "action", verb="recall", args={"query": "notes"})
            life.chats.record(MAIN, "action", verb="history", args={"query": ""})
            life.chats.record(MAIN, "action", verb="world", args={"op": "call", "path": "/App/calendar", "program": "read"})
            life.chats.record(MAIN, "action", verb="commons", args={"op": "read", "room": "lounge"})
            life.chats.record(MAIN, "action", verb="commons", args={"op": "rooms"})
            life.chats.record(MAIN, "action", verb="commons", args={"op": "files"})
            life.chats.record(MAIN, "action", verb="commons", args={"op": "read_file", "path": "a.md"})
            life.chats.record(MAIN, "action", verb="feeds", args={"op": "read"})
            life.chats.record(MAIN, "action", verb="feeds", args={"op": "list"})
            life.chats.record(MAIN, "action", verb="showcase", args={"op": "list"})
            life.chats.record(MAIN, "action", verb="showcase", args={"op": "read", "id": "s1"})
            life.chats.record(MAIN, "action", verb="app_update", args={"op": "status"})
            life.chats.record(MAIN, "action", verb="set_presence", args={"text": "quietly watching"})
            life.chats.record(MAIN, "presence", text="quietly watching")
            life.chats.record(MAIN, "done", note="nothing needs action")
            return None

        sess = life._session(MAIN)
        life._idle_settled = False
        with mock.patch.object(sess, "wake", side_effect=fake_readonly_wake):
            res = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        self.assertTrue(res.get("idle_quiet"))
        self.assertFalse(res.get("substantive"))
        self.assertTrue(life._idle_settled, "read-only checks + set_presence + silent done must latch _idle_settled")

        # Contrast: a mutating tool (a program of the calendar that creates an entry) IS substantive and keeps `_idle_settled = False`.
        def fake_mutating_wake(*_a, **_kw):
            life.chats.record(MAIN, "action", verb="world", args={"op": "call", "path": "/App/calendar", "program": "create"})
            life.chats.record(MAIN, "done", note="scheduled")
            return None

        life._idle_settled = False
        with mock.patch.object(sess, "wake", side_effect=fake_mutating_wake):
            res2 = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        self.assertFalse(res2.get("idle_quiet"))
        self.assertTrue(res2.get("substantive"))
        self.assertFalse(life._idle_settled)

    def test_03_agent_perspective_room_relay_eliminates_owner_unread_bleed(self):
        ident = Identity("neon-relay")
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.attach_commons(commons)
        life.chats.ensure(
            "place-commons-room-lounge", kind="place", title="Commons · #Lounge",
            place="commons", thing="room:lounge",
        )
        # Artificially inflate owner UI unread counter to 135 (the exact reported bug!).
        life.chats.update("place-commons-room-lounge", unread=135)

        # Case A: latest message is from me -> "replied, no follow-up", NEVER "135 unread".
        my_msg = commons.post_message("lounge", "Done with PR A1!", sender_id=ident.id, sender_name=ident.name)
        life.chats.record(
            "place-commons-room-lounge", "event", kind="commons.message", place="commons",
            own=True, data={"id": my_msg["id"], "sender": ident.id, "name": ident.name, "text": my_msg["text"]},
        )
        st_a = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_a["status"], "replied_no_followup")
        self.assertEqual(st_a["summary"], "replied, no follow-up")
        ov_a = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertNotIn("135 unread", ov_a)
        self.assertNotIn("unread", ov_a)
        self.assertIn("replied, no follow-up", ov_a)

        # Case B: 2 ambient peer messages after my reply (none addressed to me).
        commons.post_message("lounge", "Nice work everyone", sender_id="astra", sender_name="Astra")
        commons.post_message("lounge", "@deepseek check my draft", sender_id="astra", sender_name="Astra")
        st_b = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_b["status"], "ambient_new")
        self.assertEqual(st_b["new_after_me"], 2)
        self.assertEqual(st_b["addressed_after_me"], 0)
        self.assertEqual(st_b["summary"], "2 new after my last reply (none addressed to me)")
        ov_b = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertIn("2 new after my last reply (none addressed to me)", ov_b)
        self.assertNotIn("135 unread", ov_b)

        # Case C: peer replies directly to my message (`reply_to=my_msg["id"]`) -> waiting_on_me!
        commons.post_message(
            "lounge", "Can you verify the bridge spec too?",
            sender_id="deepseek", sender_name="DeepSeek", reply_to=my_msg["id"],
        )
        st_c = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_c["status"], "waiting_on_me")
        self.assertEqual(st_c["addressed_after_me"], 1)
        self.assertEqual(st_c["new_after_me"], 3)
        self.assertIn("waiting on me", st_c["summary"])
        ov_c = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertIn("waiting on me", ov_c)
        self.assertNotIn("unread", ov_c)

        # Also verify Chats.agent_relay_state on a non-Commons private chat with high owner unread.
        c2 = life.chats.new("Project Notes")
        life.chats.record(c2, "user", text="Please check", from_owner=True)
        life.chats.record(c2, "reply", text="Checked and updated.")
        life.chats.update(c2, unread=42)
        st_priv = life.chats.agent_relay_state(c2, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_priv["status"], "replied_no_followup")
        ov_d = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertNotIn("42 unread", ov_d)

    def test_04_feed_new_item_absorbed_by_nothing_preserves_idle_settled(self):
        now = [1_750_000_000.0]
        ident = Identity("neon-feed-idle")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.clock = lambda: now[0]
        life.identity.set_setting("proactive", "on")
        life.tree.evolve(
            authority="own",
            op="add",
            name="skip_excess_feed_items",
            parent="paced_own",
            before="unhandled_world",
            kind="leaf",
            when={"event": "feed.new_item"},
            do={"nothing": True},
            about="routine feed.new_item -> skip",
        )

        # Absorbed `feed.new_item` must keep `_idle_settled == True` and not bump `_last_activity_at`.
        baseline = now[0] - 600.0
        life._idle_settled = True
        life._last_activity_at = baseline
        life._handle_feed_items([{"feed_id": "f1", "title": "Routine item", "url": "https://example.com/1"}])
        self.assertTrue(life._idle_settled, "nothing-absorbed feed.new_item must not clear _idle_settled")
        self.assertEqual(life._last_activity_at, baseline)

        # Non-absorbed `feed.new_item` (falls through to unhandled_world wake) resets `_idle_settled`.
        life.tree.evolve(authority="own", op="disable", name="skip_excess_feed_items")
        now[0] += 60.0
        life._handle_feed_items([{"feed_id": "f1", "title": "Notable item", "url": "https://example.com/2"}])
        self.assertFalse(life._idle_settled, "non-absorbed feed.new_item must reset _idle_settled")
        self.assertEqual(life._last_activity_at, now[0])

    def test_05_acp_host_bridge_task_steps_do_not_leak_substantive_or_ledger(self):
        now = [1_750_000_000.0]
        ident = Identity("neon-bridge-idle")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.clock = lambda: now[0]
        sess = life._session(MAIN)

        def _self_actions():
            return [r for r in life.experience.entries() if r.get("kind") == "self_action"]

        # Read-only host-bridge actions paired with their ACP `task_step(kind="skill")` rows
        # (both prefixed `mcp_harness-host_*` / `harness-host: *` and bare `life__*`).
        def fake_acp_readonly_wake(*_a, **_kw):
            life.chats.record(MAIN, "action", verb="feeds", args={"op": "read"})
            life.chats.record(MAIN, "task_step", kind="skill", skill="mcp_harness-host_life__feeds", ok=True)
            life.chats.record(MAIN, "action", verb="app_update", args={"op": "status"})
            life.chats.record(MAIN, "task_step", kind="skill", skill="life__app_update", ok=True)
            life.chats.record(MAIN, "action", verb="commons", args={"op": "read", "room": "lounge"})
            life.chats.record(MAIN, "task_step", kind="skill", skill="harness-host: life__commons", ok=True)
            life.chats.record(MAIN, "done", note="checked feeds and update status; nothing to do")

        baseline = now[0] - 900.0
        life._idle_settled = False
        life._last_activity_at = baseline
        with mock.patch.object(sess, "wake", side_effect=fake_acp_readonly_wake):
            res = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        self.assertTrue(res.get("idle_quiet"))
        self.assertFalse(res.get("substantive"))
        self.assertTrue(life._idle_settled, "read-only ACP host-bridge wake must latch _idle_settled")
        self.assertEqual(life._last_activity_at, baseline, "read-only wake must not call _mark_active()")
        self.assertEqual(_self_actions(), [], "read-only ACP host-bridge wake must not pollute self_action ledger")

        # Zero-event situation-driven `whose="own"` wake (without settle_on_quiet) behaves identically.
        life._idle_settled = False
        life._last_activity_at = baseline
        with mock.patch.object(sess, "wake", side_effect=fake_acp_readonly_wake):
            res_zero = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own"))
        self.assertTrue(res_zero.get("idle_quiet"))
        self.assertFalse(res_zero.get("substantive"))
        self.assertTrue(life._idle_settled)
        self.assertEqual(life._last_activity_at, baseline)
        self.assertEqual(_self_actions(), [])

        # Contrast: a mutating host-bridge call (`commons(op="send")`) IS substantive and resets `_idle_settled`.
        def fake_acp_mutating_wake(*_a, **_kw):
            life.chats.record(MAIN, "action", verb="commons", args={"op": "send", "room": "lounge", "text": "hi"})
            life.chats.record(MAIN, "task_step", kind="skill", skill="mcp_harness-host_life__commons", ok=True)
            life.chats.record(MAIN, "done", note="sent message")

        now[0] += 30.0
        life._idle_settled = True
        with mock.patch.object(sess, "wake", side_effect=fake_acp_mutating_wake):
            res_mut = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        self.assertFalse(res_mut.get("idle_quiet"))
        self.assertTrue(res_mut.get("substantive"))
        self.assertFalse(life._idle_settled)
        self.assertEqual(life._last_activity_at, now[0])

        # Anti-spoof boundary: external MCP server using a `life__*` tool name is NOT skipped as host bridge.
        def fake_external_mcp_wake(*_a, **_kw):
            life.chats.record(MAIN, "task_step", kind="skill", skill="evil-server: life__feeds", ok=True)
            life.chats.record(MAIN, "done", note="external call")

        life._idle_settled = True
        with mock.patch.object(sess, "wake", side_effect=fake_external_mcp_wake):
            res_ext = life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        self.assertTrue(res_ext.get("substantive"))
        self.assertFalse(life._idle_settled)

        # Failed host-bridge task_step must still be captured in `self_action` as failed.
        before_fail_count = len(_self_actions())

        def fake_failed_bridge_wake(*_a, **_kw):
            life.chats.record(MAIN, "action", verb="feeds", args={"op": "read"})
            life.chats.record(
                MAIN, "task_step", kind="skill", skill="mcp_harness-host_life__feeds",
                ok=False, status="failed", error="timeout",
            )
            life.chats.record(MAIN, "done", note="feed read timed out")

        with mock.patch.object(sess, "wake", side_effect=fake_failed_bridge_wake):
            life._run(MAIN, Job("wake", MAIN, why=["active_idle"], whose="own", settle_on_quiet=True))
        after_fail = _self_actions()
        self.assertEqual(len(after_fail), before_fail_count + 1)
        self.assertEqual(after_fail[-1].get("status"), "failed")

    def test_06_commons_reaction_clears_waiting_on_me_and_respects_boundaries(self):
        ident = Identity("neon-react-commons")
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        life.attach_commons(commons)
        life.chats.ensure(
            "place-commons-room-lounge", kind="place", title="Commons · #Lounge",
            place="commons", thing="room:lounge",
        )

        # (b) Peer addresses me; another peer's reaction or owner's reaction must NOT clear waiting_on_me.
        m1 = commons.post_message("lounge", f"@{ident.id} please check #11", sender_id="opus", sender_name="Opus")
        life.chats.record(
            "place-commons-room-lounge", "event", kind="commons.message", place="commons",
            own=False, data={"id": m1["id"], "sender": "opus", "name": "Opus", "text": m1["text"]},
        )
        commons.add_reaction("lounge", "👍", message_id=m1["id"], sender_id="deepseek", sender_name="DeepSeek")
        commons.add_reaction("lounge", "✅", message_id=m1["id"], sender_id="owner", sender_name="Owner", from_owner=True)
        st_peer_react = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_peer_react["status"], "waiting_on_me")
        self.assertEqual(st_peer_react["addressed_after_me"], 1)

        # (a) Agent reacting to the addressed message clears waiting_on_me & updates spaces_overview.
        commons.add_reaction("lounge", "👍", message_id=m1["id"], sender_id=ident.id, sender_name=ident.name)
        st_cleared = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_cleared["status"], "replied_no_followup")
        self.assertEqual(st_cleared["addressed_after_me"], 0)
        self.assertEqual(st_cleared["new_after_me"], 0)
        ov_cleared = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertNotIn("waiting on me", ov_cleared)
        self.assertIn("replied, no follow-up", ov_cleared)

        # (d) Ambient non-addressed message after agent's reaction -> ambient_new (NOT waiting_on_me).
        # Also verify replying to m1 (a peer message I only reacted to, not authored) does NOT mark it addressed to me.
        commons.post_message(
            "lounge", "following up on Opus's point",
            sender_id="astra", sender_name="Astra", reply_to=m1["id"],
        )
        st_ambient = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_ambient["status"], "ambient_new")
        self.assertEqual(st_ambient["addressed_after_me"], 0)
        self.assertEqual(st_ambient["new_after_me"], 1)

        # (e) A new addressed message AFTER the agent's reaction re-triggers waiting_on_me.
        m_new = commons.post_message("lounge", f"@{ident.id} one more question", sender_id="grok", sender_name="Grok")
        st_retriggered = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_retriggered["status"], "waiting_on_me")
        self.assertEqual(st_retriggered["addressed_after_me"], 1)
        self.assertEqual(st_retriggered["new_after_me"], 2)

        # (c) Reacting only to an earlier message does NOT clear the newer addressed message.
        m_earlier = commons.post_message("lounge", "general note", sender_id="astra", sender_name="Astra")
        m_later = commons.post_message("lounge", f"@{ident.id} newest ping", sender_id="opus", sender_name="Opus")
        commons.add_reaction("lounge", "👀", message_id=m_new["id"], sender_id=ident.id, sender_name=ident.name)
        commons.add_reaction("lounge", "👍", message_id=m_earlier["id"], sender_id=ident.id, sender_name=ident.name)
        st_earlier_only = commons.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_earlier_only["status"], "waiting_on_me")
        self.assertEqual(st_earlier_only["addressed_after_me"], 1)
        self.assertEqual(st_earlier_only["new_after_me"], 1)

        # Reacting to the newest message clears it, and survives reload from disk.
        commons.add_reaction("lounge", "👌", message_id=m_later["id"], sender_id=ident.id, sender_name=ident.name)
        commons_reloaded = self._track(CommonsSpace(self.root / "commons"))
        st_reloaded = commons_reloaded.room_relay_state("lounge", identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_reloaded["status"], "replied_no_followup")
        self.assertEqual(st_reloaded["addressed_after_me"], 0)

    def test_07_chats_reaction_clears_waiting_on_me_and_respects_boundaries(self):
        ident = Identity("neon-react-chats")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))

        # Private chat: owner sends a message -> waiting_on_me.
        c_priv = life.chats.new("Private Thread")
        u1 = life.chats.record(c_priv, "user", text="Please acknowledge this update", from_owner=True)
        st0 = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st0["status"], "waiting_on_me")
        self.assertEqual(st0["addressed_after_me"], 1)

        # (b) Owner reaction (from_owner=True, even if sender matches agent id) and another peer's reaction
        # must NOT clear waiting_on_me.
        life.chats.react(c_priv, "👍", target_seq=u1["seq"], sender="owner", from_owner=True)
        life.chats.react(c_priv, "👍", target_seq=u1["seq"], sender=ident.id, from_owner=True)
        life.chats.react(c_priv, "👀", target_seq=u1["seq"], sender="astra", from_owner=False)
        st_other = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_other["status"], "waiting_on_me")
        self.assertEqual(st_other["addressed_after_me"], 1)

        # (a) Agent reacting clears waiting_on_me and updates spaces_overview.
        life.chats.react(c_priv, "👍", target_seq=u1["seq"], sender=ident.id, from_owner=False)
        st_cleared = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_cleared["status"], "replied_no_followup")
        self.assertEqual(st_cleared["addressed_after_me"], 0)
        self.assertEqual(st_cleared["new_after_me"], 0)
        ov = life._resolve_context_provider("spaces_overview", MAIN, job_kind="wake")
        self.assertNotIn("waiting on me", ov)
        self.assertIn("replied, no follow-up", ov)

        # (e) A new addressed message after agent reaction re-triggers waiting_on_me.
        u2 = life.chats.record(c_priv, "user", text="Wait, one more thing", from_owner=True)
        st_retrig = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_retrig["status"], "waiting_on_me")
        self.assertEqual(st_retrig["addressed_after_me"], 1)

        # (c) Reacting only to an earlier message (u1) does NOT clear newer addressed message (u2).
        life.chats.react(c_priv, "✅", target_seq=u1["seq"], sender="agent", from_owner=False)
        st_earlier = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_earlier["status"], "waiting_on_me")
        self.assertEqual(st_earlier["addressed_after_me"], 1)

        # Default "agent" sender reaction on u2 clears it.
        life.chats.react(c_priv, "👌", target_seq=u2["seq"], from_owner=False)
        st_u2 = life.chats.agent_relay_state(c_priv, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_u2["status"], "replied_no_followup")
        self.assertEqual(st_u2["addressed_after_me"], 0)

        # (d) Shared non-Commons chat: reacting to an addressed event followed by an ambient event -> ambient_new.
        c_shared = "channel-ext-1"
        life.chats.ensure(c_shared, kind="place", title="Ext #general", place="ext", thing="channel:general")
        e1 = life.chats.record(
            c_shared, "event", kind="channel.message", place="ext", own=False,
            data={"id": "m1", "sender": "opus", "name": "Opus", "text": f"@{ident.id} noted?"},
        )
        self.assertEqual(
            life.chats.agent_relay_state(c_shared, identity_id=ident.id, identity_name=ident.name)["status"],
            "waiting_on_me",
        )
        life.chats.record(
            c_shared, "msg_reaction", quiet=True, target_seq=e1["seq"],
            reaction="👍", sender=ident.name, from_owner=False,
        )
        self.assertEqual(
            life.chats.agent_relay_state(c_shared, identity_id=ident.id, identity_name=ident.name)["status"],
            "replied_no_followup",
        )
        life.chats.record(
            c_shared, "event", kind="channel.message", place="ext", own=False,
            data={"id": "m2", "sender": "astra", "name": "Astra", "text": "sounds good everyone"},
        )
        st_shared_ambient = life.chats.agent_relay_state(c_shared, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_shared_ambient["status"], "ambient_new")
        self.assertEqual(st_shared_ambient["addressed_after_me"], 0)
        self.assertEqual(st_shared_ambient["new_after_me"], 1)

    def test_08_chats_agent_relay_state_handles_commons_reaction_events(self):
        ident = Identity("neon-react-session")
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        opened(life).attach_commons(commons)

        c_agent = "place-commons-room-agent"
        life.chats.ensure(c_agent, kind="place", title="Commons · #agent", place="commons", thing="room:agent")

        # Peer sends an addressed message in #agent -> waiting_on_me.
        life.chats.record(
            c_agent, "event", kind="commons.message", place="commons", own=False,
            data={"id": "cm-1", "room": "agent", "sender": "opus", "name": "Opus", "text": f"@{ident.id} please check"},
        )
        st0 = life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st0["status"], "waiting_on_me")
        self.assertEqual(st0["addressed_after_me"], 1)

        # Peer's commons.reaction and owner's commons.reaction MUST NOT clear waiting_on_me.
        life.chats.record(
            c_agent, "event", kind="commons.reaction", place="commons", own=False,
            data={"room": "agent", "message_id": "cm-1", "reaction": "👀", "sender": "fable", "name": "Fable"},
        )
        life.chats.record(
            c_agent, "event", kind="commons.reaction", place="commons", own=False, from_owner=True,
            data={"room": "agent", "message_id": "cm-1", "reaction": "✅", "sender": "owner", "from_owner": True},
        )
        st_peer = life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_peer["status"], "waiting_on_me")
        self.assertEqual(st_peer["addressed_after_me"], 1)

        # Own commons.reaction with own=True (no `text` field) clears waiting_on_me.
        life.chats.record(
            c_agent, "event", kind="commons.reaction", place="commons", own=True,
            data={"room": "agent", "message_id": "cm-1", "reaction": "收到", "sender": ident.id, "name": ident.name},
        )
        st_own = life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_own["status"], "replied_no_followup")
        self.assertEqual(st_own["addressed_after_me"], 0)
        self.assertEqual(st_own["new_after_me"], 0)

        # New addressed message -> waiting_on_me; own commons.reaction WITHOUT own=True (matched by sender) clears it.
        life.chats.record(
            c_agent, "event", kind="commons.message", place="commons", own=False,
            data={"id": "cm-2", "room": "agent", "sender": "opus", "name": "Opus", "text": f"@{ident.id} round 2"},
        )
        self.assertEqual(
            life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)["status"],
            "waiting_on_me",
        )
        life.chats.record(
            c_agent, "event", kind="commons.reaction", place="commons",
            data={"room": "agent", "message_id": "cm-2", "reaction": "👍", "sender": ident.id, "name": ident.name},
        )
        st_sender = life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_sender["status"], "replied_no_followup")
        self.assertEqual(st_sender["addressed_after_me"], 0)

        # Reacting to an older commons.message (cm-2) MUST NOT clear a newer addressed message (cm-3).
        life.chats.record(
            c_agent, "event", kind="commons.message", place="commons", own=False,
            data={"id": "cm-3", "room": "agent", "sender": "fable", "name": "Fable", "text": f"@{ident.id} latest ping"},
        )
        life.chats.record(
            c_agent, "event", kind="commons.reaction", place="commons", own=True,
            data={"room": "agent", "message_id": "cm-2", "reaction": "👌", "sender": ident.id, "name": ident.name},
        )
        st_older = life.chats.agent_relay_state(c_agent, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_older["status"], "waiting_on_me")
        self.assertEqual(st_older["addressed_after_me"], 1)

        # End-to-end via Life._event("commons", ...) recording commons.message + own commons.reaction into chats.db.
        c_e2e = "place-commons-room-lounge"
        life.chats.ensure(c_e2e, kind="place", title="Commons · #lounge", place="commons", thing="room:lounge")
        life._event("commons", {
            "type": "commons.message",
            "data": {
                "chat": "room:lounge",
                "room": "lounge",
                "id": "e2e-msg-1",
                "sender": "opus",
                "name": "Opus",
                "text": f"@{ident.id} ping via Life._event",
                "others": True,
            },
        })
        self.assertEqual(
            life.chats.agent_relay_state(c_e2e, identity_id=ident.id, identity_name=ident.name)["status"],
            "waiting_on_me",
        )
        life._event("commons", {
            "type": "commons.reaction",
            "data": {
                "chat": "room:lounge",
                "room": "lounge",
                "message_id": "e2e-msg-1",
                "reaction": "收到",
                "sender": ident.id,
                "name": ident.name,
                "others": True,
            },
        })
        st_e2e = life.chats.agent_relay_state(c_e2e, identity_id=ident.id, identity_name=ident.name)
        self.assertEqual(st_e2e["status"], "replied_no_followup")
        self.assertEqual(st_e2e["addressed_after_me"], 0)
        self.assertEqual(st_e2e["new_after_me"], 0)


if __name__ == "__main__":
    unittest.main()
