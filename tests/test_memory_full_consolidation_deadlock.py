"""Regression & contract tests for MemoryFullError background-learning crash and
the 4-layer consolidation deadlock:
1. `learning.take()` / `review()` catching `MemoryFullError` cleanly (zero MAIN error spam,
   `learning_rejected` + `memory_full=True`, `memory_store` visibility, private archive op).
2. `dream()` Phase 1 hitting `MemoryFullError` still executes Phase 2 (`consolidate_memory`)
   and Phase 3 (`consolidate_topology`).
3. `consolidate_memory()` at 99%+ capacity: executes `archive` before `merge`, handles
   chat-scope entries, pre-archives `sources` on `MemoryFullError` during `merge` / `extract_context`,
   and restores archived entries with zero data loss if write/tree admission still fails.
4. `consolidate_topology()` at 99%+ capacity: never drops pure `archive_scoped`, prioritizes
   unmounted/LRU scoped entries with `memory_store` stats, pre-archives `archive_scoped` on
   `MemoryFullError`, and rolls back cleanly if `tree_ops` fails.
5. Whole-store pressure fact `store_memory_ratio` (`used / MEMORY_CHARS`) in `FACTS`, O(1)
   `blackboard_facts()`, `dreaming` BT trigger (without infinite loop), legacy migration, and
   ACP `dream()` parity.
"""
from __future__ import annotations

import json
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
from harness_agent.memory import state as state_mod
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.tree.reactions import FACTS, Tree
from harness_agent.memory.state import Identity


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else '{"propose":"nothing"}'
        return ChatReply(text=text, usage=dict(USAGE))


def _store_json_size(ident: Identity) -> int:
    active = ident._all_entries(archived=False)
    return len(json.dumps({r["file"]: r["text"] for r in active}, ensure_ascii=False))


def _patch_store_cap(ident: Identity, cap: int):
    """Simulate a storage-layer `MemoryFullError` ceiling on `ident.remember` to exercise
    defensive catch & LIFO rollback paths after the 64KB character wall is removed."""
    orig_remember = ident.remember

    def _guarded(key, text=None, **kwargs):
        if text is not None:
            active = ident._all_entries(archived=False)
            proj = {r["file"]: r["text"] for r in active}
            proj[f"__probe_{key}"] = text
            used = len(json.dumps(proj, ensure_ascii=False))
            if used > cap:
                raise state_mod.MemoryFullError(
                    "memory capacity reached; consolidate or forget an entry",
                    used=used,
                    limit=cap,
                )
        return orig_remember(key, text, **kwargs)

    return mock.patch.object(ident, "remember", side_effect=_guarded)


class TestMemoryFullConsolidationDeadlock(unittest.TestCase):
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

    def _make_life(self, name="memfull-agent", review_replies=()):
        ident = Identity(name)
        stub = _StubChat(review_replies)
        life = Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False)
        life.review_model = lambda: stub
        life.identity.set_setting("proactive", "on")
        self._closables.append(life)
        return ident, life, stub

    def test_01_review_and_take_memory_full_no_error_spam(self):
        ident, life, stub = self._make_life(
            "mf-review",
            review_replies=[
                json.dumps({"memory": {"key": "overflow_fact", "text": "x" * 200, "scope": "global"}}),
            ],
        )
        ident.remember("existing_a", "a" * 300, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("existing_b", "b" * 300, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        used = _store_json_size(ident)

        life.chats.record(MAIN, "said", text="remember this new overflow fact")

        with mock.patch.object(state_mod, "MEMORY_CHARS", used + 15), _patch_store_cap(ident, used + 15):
            life.learning._quietly(life.learning.review, MAIN)
            direct = life.learning.take(
                MAIN,
                {"propose": "memory", "key": "overflow_fact_2", "text": "y" * 200, "scope": "global"},
            )

        self.assertEqual(direct.get("propose"), "nothing")
        self.assertTrue(direct.get("memory_full"), direct)

        main_rows = life.chats.read(MAIN, limit=50)
        errors = [r for r in main_rows if r.get("event") == "error"]
        self.assertEqual(errors, [], f"MemoryFullError must not spam MAIN with error events: {errors}")

        rejected = [r for r in main_rows if r.get("event") == "learning_rejected" and r.get("kind") == "memory"]
        self.assertGreaterEqual(len(rejected), 2, main_rows)
        self.assertEqual(rejected[0].get("name"), "overflow_fact")

        # Verify review() exposed memory_store occupancy to the reviewer prompt.
        self.assertEqual(len(stub.calls), 1)
        req_payload = json.loads(stub.calls[0][1][0]["content"])
        mstore = req_payload["you_know"].get("memory_store")
        self.assertIsInstance(mstore, dict, req_payload["you_know"])
        self.assertEqual(mstore["used"], used)
        self.assertEqual(mstore["limit"], used + 15)
        self.assertGreater(mstore["ratio"], 0.95)

        # Optional archive op works in private scope and is refused in shared scope.
        denied_shared = life.learning.take(
            "shared-room",
            {"propose": "memory", "op": "archive", "key": "existing_a", "scope": "global"},
            private=False,
        )
        self.assertEqual(denied_shared.get("propose"), "nothing")
        self.assertIsNotNone(ident.memory_entry("existing_a", scope="private"))

        arch_ok = life.learning.take(
            MAIN,
            {"propose": "memory", "op": "archive", "key": "existing_a", "scope": "global", "reason": "stale"},
            private=True,
        )
        self.assertEqual(arch_ok.get("archived"), "existing_a")
        self.assertIsNone(ident.memory_entry("existing_a", scope="private"))

    def test_02_dream_phase1_memory_full_still_runs_phase2_and_phase3(self):
        ident, life, _ = self._make_life("mf-dream-phases")
        now = 1_750_000_000.0
        life.clock = lambda: now

        # Seed chat-scoped (including one >= 500 chars so hot consolidation engages) and scoped entries.
        for i in range(5):
            ident.remember(
                f"chat_note_{i}",
                f"note {i} " + ("c" * (520 if i == 0 else 120)),
                source="room-1",
                expected=ident.memory()["revision"],
                scope="chat",
                chat="room-1",
            )
        ident.remember("unused_scoped_1", "s" * 200, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        ident.remember("keep_scoped_2", "k" * 100, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        used = _store_json_size(ident)

        # Record 2 turns so Phase 1 daily REVIEW executes.
        life.calendar.log(kind="turn", who="owner", title="turn 1", start=now - 600, end=now - 540, chat=MAIN)
        life.calendar.log(kind="turn", who="owner", title="turn 2", start=now - 300, end=now - 240, chat=MAIN)

        call_order: list[str] = []

        def _fake_ask(system, content, chat):
            if "consolidating my active memory entries" in system:
                call_order.append("consolidate_memory")
                req = json.loads(content)
                self.assertIn("memory_store", req["you_know"])
                return {
                    "archive": [{"key": "chat_note_0", "scope": "chat", "chat": "room-1", "reason": "resolved"}],
                    "merge": [],
                    "extract_context": [],
                }
            if "auditing my learned behaviors" in system:
                call_order.append("consolidate_topology")
                return {
                    "noop": False,
                    "archive_scoped": ["unused_scoped_1"],
                }
            call_order.append("daily_review")
            req = json.loads(content)
            self.assertIn("memory_store", req["you_know"])
            return {"memory": {"key": "daily_overflow", "text": "d" * 300, "scope": "global"}}

        with mock.patch.object(life.learning, "_ask", side_effect=_fake_ask):
            with mock.patch.object(state_mod, "MEMORY_CHARS", used + 15), _patch_store_cap(ident, used + 15):
                result = life.learning.dream()

        self.assertEqual(call_order, ["daily_review", "consolidate_memory", "consolidate_topology"])
        self.assertTrue(result["proposal"]["memory"].get("memory_full"))
        self.assertIn("chat_note_0", result["memory"]["archived"])
        self.assertIsNone(ident.memory_entry("chat_note_0", scope="chat", chat="room-1"))
        self.assertTrue(result["topology"]["refactored"])
        self.assertEqual(result["topology"]["scoped_archived"], ["unused_scoped_1"])
        self.assertIsNone(ident.memory_entry("unused_scoped_1", scope="scoped"))

        main_rows = life.chats.read(MAIN, limit=50)
        self.assertEqual([r for r in main_rows if r.get("event") == "error"], [])

    def test_03_consolidate_memory_at_capacity_archive_first_merge_extract_and_rollback(self):
        # Part A: archive executes BEFORE merge at 99.9% full; and merge without archive
        # pre-archives sources before writing `into`.
        ident, life, _ = self._make_life("mf-cons-mem")
        now = 1_750_000_000.0
        life.clock = lambda: now

        ident.remember("obsolete_entry", "o" * 520, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("dup_1", "a" * 250, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("dup_2", "b" * 250, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("anchor_1", "x" * 100, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("anchor_2", "y" * 100, source=MAIN, expected=ident.memory()["revision"], scope="private")
        used_a = _store_json_size(ident)

        # Merge WITHOUT any archive op when storage cap is tight (only 10 chars free, merged text is 300 chars < 500 freed).
        plan_merge_only = {
            "archive": [],
            "merge": [{"into": "dup_merged", "scope": "private", "from": ["dup_1", "dup_2"], "text": "m" * 300}],
            "extract_context": [],
        }
        with mock.patch.object(life.learning, "_ask", return_value=plan_merge_only):
            with _patch_store_cap(ident, used_a + 10):
                res_a = life.learning.consolidate_memory(now)

        self.assertEqual(res_a["merged"], ["dup_merged"])
        self.assertIsNotNone(ident.memory_entry("dup_merged", scope="private"))
        self.assertEqual(ident.memory_entry("dup_merged", scope="private")["text"], "m" * 300)
        self.assertIsNone(ident.memory_entry("dup_1", scope="private"))
        self.assertIsNone(ident.memory_entry("dup_2", scope="private"))

        # Part B: archive-first frees space for a merge that adds a net new entry alongside archive.
        used_b = _store_json_size(ident)
        plan_archive_then_merge = {
            "archive": [{"key": "obsolete_entry", "scope": "private", "reason": "obsolete"}],
            "merge": [{"into": "anchors_combined", "scope": "private", "from": ["anchor_1", "anchor_2"], "text": "k" * 350}],
            "extract_context": [],
        }
        with mock.patch.object(life.learning, "_ask", return_value=plan_archive_then_merge):
            with _patch_store_cap(ident, used_b + 10):
                res_b = life.learning.consolidate_memory(now)

        self.assertIn("obsolete_entry", res_b["archived"])
        self.assertEqual(res_b["merged"], ["anchors_combined"])
        self.assertIsNone(ident.memory_entry("obsolete_entry", scope="private"))
        self.assertIsNotNone(ident.memory_entry("anchors_combined", scope="private"))

        # Part C: Rollback safety — if merged `into` STILL overflows even after archiving `sources`,
        # `sources` MUST be restored cleanly with zero data loss.
        ident.remember("keep_src_1", "p" * 180, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("keep_src_2", "q" * 180, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("pad_1", "r" * 520, source=MAIN, expected=ident.memory()["revision"], scope="private")
        ident.remember("pad_2", "s" * 100, source=MAIN, expected=ident.memory()["revision"], scope="private")
        used_c = _store_json_size(ident)

        plan_overflow_merge = {
            "archive": [],
            "merge": [{"into": "way_too_large", "scope": "private", "from": ["keep_src_1", "keep_src_2"], "text": "Z" * 700}],
            "extract_context": [],
        }
        with mock.patch.object(life.learning, "_ask", return_value=plan_overflow_merge):
            with _patch_store_cap(ident, used_c + 10):
                res_c = life.learning.consolidate_memory(now)

        self.assertEqual(res_c["merged"], [])
        self.assertIsNone(ident.memory_entry("way_too_large", scope="private"))
        self.assertIsNotNone(ident.memory_entry("keep_src_1", scope="private"), "keep_src_1 must be restored on overflow")
        self.assertIsNotNone(ident.memory_entry("keep_src_2", scope="private"), "keep_src_2 must be restored on overflow")
        self.assertEqual(ident.memory_entry("keep_src_1", scope="private")["text"], "p" * 180)
        self.assertEqual(ident.memory_entry("keep_src_2", scope="private")["text"], "q" * 180)

        # Part D: extract_context at tight storage cap succeeds by pre-archiving from_key,
        # and rolls back cleanly if tree_nodes fails admission.
        ident.remember("mixed_playbook", "M" * 600, source=MAIN, expected=ident.memory()["revision"], scope="private")
        used_d = _store_json_size(ident)

        # D1: tree node invalid -> rollback restores mixed_playbook and removes extracted scoped entry.
        plan_extract_bad_tree = {
            "archive": [],
            "merge": [],
            "extract_context": [{
                "from_key": "mixed_playbook",
                "scope": "private",
                "fact_key": "mixed_fact",
                "fact_text": "short fact",
                "scoped_memories": [{"key": "extracted_rules_bad", "text": "R" * 250}],
                "tree_nodes": [{"op": "add", "name": "bad_leaf", "parent": "nonexistent_parent", "kind": "leaf",
                                "when": {"always": True}, "do": {"inject": {"memory": ["extracted_rules_bad"]}}}],
            }],
        }
        with mock.patch.object(life.learning, "_ask", return_value=plan_extract_bad_tree):
            with _patch_store_cap(ident, used_d + 10):
                res_d1 = life.learning.consolidate_memory(now)

        self.assertEqual(res_d1["extracted"], [])
        self.assertIsNone(ident.memory_entry("extracted_rules_bad", scope="scoped"))
        self.assertIsNotNone(ident.memory_entry("mixed_playbook", scope="private"))
        self.assertEqual(ident.memory_entry("mixed_playbook", scope="private")["text"], "M" * 600)

        # D2: valid tree node -> succeeds at tight storage cap!
        life.learning.learn_skill(MAIN, {"name": "deploy_app", "description": "Deploy", "body": "Run deploy."})
        plan_extract_ok = {
            "archive": [],
            "merge": [],
            "extract_context": [{
                "from_key": "mixed_playbook",
                "scope": "private",
                "fact_key": "mixed_fact",
                "fact_text": "short fact",
                "scoped_memories": [{"key": "extracted_rules_ok", "text": "R" * 250}],
                "tree_nodes": [{"op": "add", "name": "ctx_deploy_rules", "parent": "root", "kind": "leaf",
                                "when": {"action": "deploy_app"}, "do": {"inject": {"memory": ["extracted_rules_ok"]}},
                                "about": "deploy_app -> mount extracted rules"}],
            }],
        }
        with mock.patch.object(life.learning, "_ask", return_value=plan_extract_ok):
            with _patch_store_cap(ident, used_d + 10):
                res_d2 = life.learning.consolidate_memory(now)

        self.assertEqual(res_d2["extracted"], ["mixed_playbook"])
        self.assertIsNotNone(ident.memory_entry("extracted_rules_ok", scope="scoped"))
        self.assertIsNotNone(ident.memory_entry("mixed_fact", scope="private"))
        self.assertIsNone(ident.memory_entry("mixed_playbook", scope="private"))

    def test_04_consolidate_topology_at_capacity_pure_archive_split_and_rollback(self):
        ident, life, _ = self._make_life("mf-cons-topo")
        now = 1_750_000_000.0
        life.clock = lambda: now

        life.learning.learn_skill(MAIN, {"name": "ship_code", "description": "Ship code", "body": "Ship."})
        ident.remember("mounted_big", "B" * 500, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        ident.remember("orphan_stale", "U" * 220, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        # Record a real use for mounted_big so orphan_stale is strictly colder + unmounted.
        mounted_file = next(r["file"] for r in ident._all_entries(archived=False) if r["key"] == "mounted_big")
        ident.record_memory_use([mounted_file], via="inject", now=now - 3600)

        life.levels[MAIN] = "owner"
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_ship_code",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "ship_code"},
            "do": {"inject": {"memory": ["mounted_big"]}},
            "about": "ship_code -> mount mounted_big",
        })

        # Part A: pure archive_scoped is NOT dropped, and payload includes memory_store + provenance/LRU order.
        seen_payloads: list[dict] = []

        def _pure_archive_ask(system, content, chat):
            seen_payloads.append(json.loads(content))
            return {"noop": False, "archive_scoped": ["orphan_stale"]}

        with mock.patch.object(life.learning, "_ask", side_effect=_pure_archive_ask):
            res_a = life.learning.consolidate_topology(now)

        self.assertTrue(res_a["refactored"], res_a)
        self.assertEqual(res_a["scoped_archived"], ["orphan_stale"])
        self.assertIsNone(ident.memory_entry("orphan_stale", scope="scoped"))

        self.assertEqual(len(seen_payloads), 1)
        p0 = seen_payloads[0]
        self.assertIn("memory_store", p0)
        scoped_rows = p0["scoped_memories"]
        self.assertEqual([r["key"] for r in scoped_rows], ["orphan_stale", "mounted_big"])
        self.assertEqual(scoped_rows[0]["why_loaded"], "unmounted_scoped")
        self.assertEqual(scoped_rows[0]["mounted_by"], 0)
        self.assertEqual(scoped_rows[1]["why_loaded"], "bt_on_demand")
        self.assertEqual(scoped_rows[1]["mounted_by"], 1)

        # Part B: Rollback when tree_ops fails after pre-archiving archive_scoped at 99.9% full.
        ident.remember("filler_scoped", "F" * 150, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        used_b = _store_json_size(ident)

        bad_tree_plan = {
            "noop": False,
            "scoped_memories": [
                {"key": "split_a", "text": "A" * 180},
                {"key": "split_b", "text": "B" * 180},
            ],
            "archive_scoped": ["mounted_big"],
            "tree_ops": [
                {"op": "edit", "name": "does_not_exist_node", "about": "boom"},
            ],
        }
        with mock.patch.object(life.learning, "_ask", return_value=bad_tree_plan):
            with mock.patch.object(state_mod, "MEMORY_CHARS", used_b + 10):
                res_b = life.learning.consolidate_topology(now)

        self.assertFalse(res_b["refactored"], res_b)
        self.assertEqual(res_b["scoped_archived"], [])
        self.assertEqual(res_b["scoped_updated"], [])
        self.assertIsNone(ident.memory_entry("split_a", scope="scoped"))
        self.assertIsNone(ident.memory_entry("split_b", scope="scoped"))
        self.assertIsNotNone(ident.memory_entry("mounted_big", scope="scoped"), "mounted_big must be restored on tree failure")
        self.assertEqual(ident.memory_entry("mounted_big", scope="scoped")["text"], "B" * 500)

        # Part C: Split + archive succeeds cleanly at 99.9% full when tree_ops is valid.
        good_split_plan = {
            "noop": False,
            "scoped_memories": [
                {"key": "split_a", "text": "A" * 180},
                {"key": "split_b", "text": "B" * 180},
            ],
            "archive_scoped": ["mounted_big"],
            "tree_ops": [
                {
                    "op": "edit",
                    "name": "ctx_ship_code",
                    "do": {"inject": {"memory": ["split_a", "split_b"]}},
                },
            ],
        }
        with mock.patch.object(life.learning, "_ask", return_value=good_split_plan):
            with mock.patch.object(state_mod, "MEMORY_CHARS", used_b + 10):
                res_c = life.learning.consolidate_topology(now)

        self.assertTrue(res_c["refactored"], res_c)
        self.assertEqual(res_c["scoped_updated"], ["split_a", "split_b"])
        self.assertEqual(res_c["scoped_archived"], ["mounted_big"])
        self.assertIsNotNone(ident.memory_entry("split_a", scope="scoped"))
        self.assertIsNotNone(ident.memory_entry("split_b", scope="scoped"))
        self.assertIsNone(ident.memory_entry("mounted_big", scope="scoped"))
        self.assertEqual(life.tree.node("ctx_ship_code")["do"], {"inject": {"memory": ["split_a", "split_b"]}})

    def test_05_store_memory_ratio_fact_trigger_no_loop_migration_and_acp_parity(self):
        self.assertIn("store_memory_ratio", FACTS)

        ident, life, _ = self._make_life("mf-pressure")
        now = 1_750_000_000.0
        life.clock = lambda: now

        # Fill ONLY `scoped` entries (> 64KB): hot_memory_ratio == 0.0 AND store_memory_ratio == 0.0
        # (pinned to hot_memory_ratio so large unbounded scoped blackboards never trigger dreaming).
        ident.remember("sc_1", "a" * 400, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        ident.remember("sc_2", "b" * 400, source=MAIN, expected=ident.memory()["revision"], scope="scoped")
        life.learning.consolidated()

        # O(1) idle check: must NOT scan `_all_entries` when revision unchanged!
        with mock.patch.object(type(ident), "_all_entries", side_effect=AssertionError("should not scan")):
            facts0 = life.learning.blackboard_facts(now)
        self.assertEqual(facts0["hot_memory_ratio"], 0.0)
        self.assertEqual(facts0["store_memory_ratio"], facts0["hot_memory_ratio"])
        self.assertEqual(facts0["memory_delta_count"], 0)
        self.assertFalse(life.learning.consolidate_ready(now))

        # Filling hot memory >= 75% (3000+ of 4000) with memory_delta_count >= 1 triggers dreaming once,
        # and resets cleanly after consolidated() (zero loop).
        for idx in range(4):
            ident.remember(f"hot_p_{idx}", "h" * 800, source=MAIN, expected=ident.memory()["revision"], scope="private")
        facts1 = life.learning.blackboard_facts(now)
        self.assertGreaterEqual(facts1["hot_memory_ratio"], 0.75)
        self.assertEqual(facts1["store_memory_ratio"], facts1["hot_memory_ratio"])
        self.assertGreaterEqual(facts1["memory_delta_count"], 1)
        self.assertTrue(life.learning.consolidate_ready(now))

        life.learning.consolidated()
        self.assertFalse(life.learning.consolidate_ready(now))

        # Migration: previous unmodified default dreaming.json (with store_memory_ratio >= 0.85)
        # upgrades cleanly to remove store_memory_ratio while preserving hot_memory_ratio & enabled=False.
        ident_prev = Identity("mf-mig-prev")
        tree_prev = Tree(ident_prev)
        dpath = tree_prev.repo_dir / "nodes" / "dreaming.json"
        prev_default = json.loads(dpath.read_text(encoding="utf-8"))
        prev_default["when"] = {
            "any": [
                {"all": [
                    {"not": {"fact": "desktop_input_active", "is": True}},
                    {"not": {"fact": "owner_active", "is": True}},
                    {"event": "learning.consolidate_ready"},
                ]},
                {"all": [
                    {"not": {"fact": "desktop_input_active", "is": True}},
                    {"not": {"fact": "owner_active", "is": True}},
                    {"fact": "busy", "is": False},
                    {"not": {"fact": "has_pending_work", "is": True}},
                    {"fact": "dreaming", "is": False},
                    {"any": [
                        {"fact": "substantive_turns_since_dream", "gte": 12},
                        {"fact": "memory_delta_count", "gte": 5},
                        {"all": [
                            {"fact": "hot_memory_ratio", "gte": 0.75},
                            {"fact": "memory_delta_count", "gte": 1},
                        ]},
                        {"all": [
                            {"fact": "store_memory_ratio", "gte": 0.85},
                            {"fact": "memory_delta_count", "gte": 1},
                        ]},
                    ]},
                ]},
            ]
        }
        prev_default["enabled"] = False
        dpath.write_text(json.dumps(prev_default), encoding="utf-8")
        migrated = Tree(ident_prev).node("dreaming")
        self.assertNotIn("store_memory_ratio", json.dumps(migrated["when"]))
        self.assertIn("hot_memory_ratio", json.dumps(migrated["when"]))
        self.assertFalse(migrated["enabled"], "migration must preserve user enabled=False")

        # ACP parity: dream() schedules submit_quiet_dream on hot_memory_ratio >= 0.75,
        # and does NOT falsely schedule on a single scoped entry with 0 hot entries.
        ident_acp = Identity("mf-acp")
        life_acp = Life(ident_acp, model=lambda *a, **k: _StubChat(), orient_on_start=False)
        self._closables.append(life_acp)
        life_acp.identity.set_setting("proactive", "on")
        for idx in range(4):
            ident_acp.remember(f"hot_acp_{idx}", "s" * 800, source=MAIN, expected=ident_acp.memory()["revision"], scope="private")
        scheduled: list[dict] = []

        def _fake_submit_dream(**kwargs):
            scheduled.append(kwargs)
            return True

        with mock.patch.object(life_acp.learning, "_uses_acp_backend", return_value=True):
            with mock.patch.object(life_acp, "submit_quiet_dream", side_effect=_fake_submit_dream):
                res_acp = life_acp.learning.dream()

        self.assertTrue(res_acp.get("acp_dream_scheduled"), res_acp)
        self.assertEqual(len(scheduled), 1)


if __name__ == "__main__":
    unittest.main()
