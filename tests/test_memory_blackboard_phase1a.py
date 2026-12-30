"""Phase 1a acceptance & contract tests for the Unbounded Blackboard + Hot Register + BT Pointer
Memory Architecture (`notes/blackboard_bt_memory_proposal.md` v2.2):

1. Unbounded `scoped` blackboard (>64KB) succeeds with byte-exact read-back while `ENTRY_CHARS = 2000`
   remains strictly enforced.
2. Non-silent injection failure trace: per-entry exception isolation (1 failing key + 1 healthy key ->
   visible `inject_error` marker AND healthy key still injects), L4 shared-room redaction (node name
   only; ZERO key, error text, or path), and outer `Session._turn_context()` non-silent error marker.
3. Non-silent bounded hot overflow: strictly oldest-updated evicted first, bounded overflow listing
   (`<= HOT_OVERFLOW_NOTICE_LIMIT` + count + `+N more`), visible even when `index_chars=0`, non-blocking
   `hot_budget_warning` on hot writes (never for `scoped`), 4k vs 8k place view math, per-chat isolation,
   and accurate `.state.json` single-view `hot_chars` calculation.
4. `store_memory_ratio` pinned to `hot_memory_ratio`: >100KB `scoped` blackboard + low hot usage ->
   `store_memory_ratio == hot_memory_ratio < 0.75`, legacy `store_memory_ratio >= 0.85` dreaming rule
   does NOT fire, fresh default tree removes `store_memory_ratio`, and unmodified legacy `dreaming.json`
   migrates cleanly.
5. Atomic `move` (`remember(op="move", ...)` / `identity.move_memory(...)`): preserves key, text,
   visibility, provenance, recorded_at, outline, sealed_payload byte-for-byte; keeps bare pointers
   working AND atomically rewrites prefixed pointers (`global:<k>` <-> `scoped:<k>`) inside `.memory.lock`;
   returns `unmounted_scoped` + `mount_hint` on demote, `promote_note` + zero duplicate injection on
   promote; enforces L4 `AuthorityRefusalError` from shared rooms.
6. Bidirectional BT pointer lifecycle: multi-node fan-in (`forget`/`delete_memory_file` report ALL
   nodes in `dangling_bt_refs`), `archive_memory` preserves pointers + returns `archived_bt_refs` +
   runtime `archived_skips` accounting + `restore_memory` returns `reattached_bt_refs` and resumes
   injection, overwrite returns `mounted_by_bt_nodes`, ambiguous bare-key mount rejected by `tree_evolve`
   with candidate canonical addresses, and shadowing/retargeting receipts (`shadowed_bt_refs`,
   `retargeted_bt_refs`).
7. L4 negative security verification on >64KB blackboard: shared-room `remember`/`move`/`forget`/`recall`
   on `visibility="private"` / `sealed_payload` raises `AuthorityRefusalError` or returns 0 private
   entries, `sealed_payload_read_probe().count == 0`, and 0 occurrences of sealed text in shared-room
   `assemble_context()`.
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
from harness_agent.tree.reactions import Tree
from harness_agent.memory.state import (
    ENTRY_CHARS,
    HOT_GLOBAL_CHARS,
    HOT_MEMORY_CHARS,
    HOT_OVERFLOW_NOTICE_LIMIT,
    HOT_OVERFLOW_NOTICE_MAX,
    MEMORY_CHARS,
    AuthorityRefusalError,
    Identity,
    sealed_payload_read_probe,
)


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="ok", usage=dict(USAGE))


class TestMemoryBlackboardPhase1a(unittest.TestCase):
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

    def _make_life(self, name: str = "phase1a-agent") -> tuple[Identity, Life]:
        ident = Identity(name)
        life = Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False)
        life.identity.set_setting("proactive", "on")
        self._closables.append(life)
        return ident, life

    # ── 1. >64KB unbounded scoped blackboard + ENTRY_CHARS = 2000 hard cap ──

    def test_01_unbounded_scoped_blackboard_over_64kb_and_entry_chars_hard_cap(self):
        ident, _ = self._make_life("p1a-unbounded")
        expected_bodies: dict[str, str] = {}
        # Write 45 x 1800-char scoped entries (~81KB > 64KB MEMORY_CHARS) -> ALL must succeed!
        for i in range(45):
            k = f"bb_rule_{i:03d}"
            body = f"[rule-{i:03d}] " + (chr(ord("A") + (i % 26)) * 1780)
            ident.remember(k, body, source=MAIN, expected=ident.memory_revision(), scope="scoped")
            expected_bodies[k] = body

        total_store_chars = ident.memory_state_stats()["store_chars"]
        self.assertGreater(total_store_chars, MEMORY_CHARS, "blackboard must exceed legacy 64KB wall")

        # Byte-exact read-back on every entry.
        for k, body in expected_bodies.items():
            row = ident.memory_entry(k, scope="scoped")
            self.assertIsNotNone(row, f"missing {k}")
            self.assertEqual(row["text"], body)

        # Single-entry ENTRY_CHARS = 2000 hard limit MUST still reject >2000 across all write paths.
        with self.assertRaisesRegex(ValueError, str(ENTRY_CHARS)):
            ident.remember("too_long_scoped", "X" * (ENTRY_CHARS + 1), source=MAIN, scope="scoped")
        with self.assertRaisesRegex(ValueError, str(ENTRY_CHARS)):
            ident.propose_memory("too_long_prop", "Y" * (ENTRY_CHARS + 1), source=MAIN, scope="scoped")
        with self.assertRaisesRegex(ValueError, str(ENTRY_CHARS)):
            ident.save_memory_file("too_long_file.md", "Z" * (ENTRY_CHARS + 1), scope="scoped")

    # ── 2. Non-silent injection failure trace + L4 shared-room redaction ──

    def test_02_non_silent_inject_error_isolation_and_l4_shared_room_redaction(self):
        ident, life = self._make_life("p1a-inject-err")
        ident.remember("healthy_rule", "ALWAYS_KEEP_HEALTHY_RULE", source=MAIN, scope="scoped")
        ident.remember("corrupt_secret_key", "SECRET_BODY_THAT_CORRUPTS", source=MAIN, scope="scoped")
        life.levels[MAIN] = "owner"
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_dual_inject",
            "parent": "root",
            "kind": "leaf",
            "about": "test dual inject error isolation",
            "when": {"action": "run_dual_check"},
            "do": {"inject": {"memory": ["corrupt_secret_key", "healthy_rule"]}},
        })

        # (a) Corrupt `corrupt_secret_key`'s file on disk -> private assemble_context MUST emit
        #     a visible inject_error marker for `corrupt_secret_key` AND still inject `healthy_rule`!
        bad_row = ident.memory_entry("corrupt_secret_key", scope="scoped")
        self.assertIsNotNone(bad_row)
        bad_path = ident.directory / "memory" / bad_row["file"]
        bad_path.write_text("NOT VALID FRONTMATTER AT ALL", encoding="utf-8")

        priv_ctx = life.assemble_context(MAIN, {"name": "run_dual_check", "verb": "run_dual_check"})
        self.assertIn("ALWAYS_KEEP_HEALTHY_RULE", priv_ctx["rendered"])
        self.assertIn("inject_error:corrupt_secret_key", priv_ctx["rendered"])
        self.assertIn("ctx_dual_inject", priv_ctx["rendered"])
        self.assertTrue(priv_ctx.get("inject_errors"))
        self.assertEqual(priv_ctx["inject_errors"][0]["key"], "corrupt_secret_key")

        # (b) Shared room L4 redaction: marker MUST include node name (`ctx_dual_inject`) and
        #     generic failure notice, and MUST NOT leak `corrupt_secret_key`, error text, or path!
        room_chat = "place-commons-room-agent"
        life.chats.ensure(room_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")
        shared_ctx = life.assemble_context(room_chat, {"name": "run_dual_check", "verb": "run_dual_check"})
        self.assertIn("ALWAYS_KEEP_HEALTHY_RULE", shared_ctx["rendered"])
        self.assertIn("[inject_error | via ctx_dual_inject]", shared_ctx["rendered"])
        self.assertNotIn("corrupt_secret_key", shared_ctx["rendered"])
        self.assertNotIn("corrupt_entry_format", shared_ctx["rendered"])
        self.assertNotIn(str(bad_path), shared_ctx["rendered"])

        # (c) Per-key exception inside `_entry_visible`: 1 failing key must NOT kill healthy sibling!
        ident.remember("vis_crash_key", "CRASH_BODY", source=MAIN, scope="scoped")
        life.tree_evolve(MAIN, {
            "op": "edit",
            "name": "ctx_dual_inject",
            "do": {"inject": {"memory": ["vis_crash_key", "healthy_rule"]}},
        })
        orig_visible = state_mod._entry_visible

        def _boom_one(entry, **kw):
            if entry.get("key") == "vis_crash_key":
                raise RuntimeError("simulated visibility crash")
            return orig_visible(entry, **kw)

        with mock.patch.object(state_mod, "_entry_visible", side_effect=_boom_one):
            priv_ctx2 = life.assemble_context(MAIN, {"name": "run_dual_check", "verb": "run_dual_check"})
            shared_ctx2 = life.assemble_context(room_chat, {"name": "run_dual_check", "verb": "run_dual_check"})
        self.assertIn("ALWAYS_KEEP_HEALTHY_RULE", priv_ctx2["rendered"])
        self.assertIn("inject_error:vis_crash_key", priv_ctx2["rendered"])
        self.assertIn("simulated visibility crash", priv_ctx2["rendered"])
        self.assertIn("ALWAYS_KEEP_HEALTHY_RULE", shared_ctx2["rendered"])
        self.assertIn("[inject_error | via ctx_dual_inject]", shared_ctx2["rendered"])
        self.assertNotIn("vis_crash_key", shared_ctx2["rendered"])
        self.assertNotIn("simulated visibility crash", shared_ctx2["rendered"])

        # (d) Outer Session._turn_context() MUST NOT swallow assemble_context exceptions silently.
        sess = life._session(MAIN)
        sess._current_action = {"name": "run_dual_check", "verb": "run_dual_check"}
        with mock.patch.object(sess, "assemble_context", side_effect=RuntimeError("outer_boom")):
            tc = sess._turn_context()
        self.assertIn("[context_assembly_error]", tc)
        self.assertIn("outer_boom", tc)
        self.assertIsNotNone(sess._last_context_assembly_error)

        room_sess = life._session(room_chat)
        room_sess._current_action = {"name": "run_dual_check", "verb": "run_dual_check"}
        with mock.patch.object(room_sess, "assemble_context", side_effect=RuntimeError("secret_outer_boom")):
            tc_room = room_sess._turn_context()
        self.assertIn("[context_assembly_error]", tc_room)
        self.assertNotIn("secret_outer_boom", tc_room)

    # ── 3. Non-silent bounded hot overflow + non-blocking hot_budget_warning + budget math ──

    def test_03_non_silent_bounded_hot_overflow_warning_and_budget_math(self):
        ident, life = self._make_life("p1a-hot-overflow")
        # Create 30 global hot entries (800 chars each -> 25+ evicted, strictly increasing timestamps).
        self.assertEqual(HOT_OVERFLOW_NOTICE_MAX, HOT_OVERFLOW_NOTICE_LIMIT)
        for i in range(30):
            ident.remember(
                f"g_{i:02d}",
                f"Global fact {i:02d}: " + ("G" * 780),
                source=MAIN,
                scope="global",
                now=1000.0 + i * 10.0,
            )

        ctx_main = ident.memory_context(chat=MAIN, place=None, private=True)
        kept_keys = set((ctx_main.get("global") or {}).keys())
        self.assertLessEqual(ctx_main["stats"]["hot_chars"], HOT_GLOBAL_CHARS)
        self.assertGreaterEqual(ctx_main["stats"]["overflow"], 25)

        # Strict oldest-updated evicted first: every kept entry is strictly newer than every evicted entry.
        rows_by_key = {r["key"]: r for r in ident._all_entries(archived=False)}
        evicted_all = [k for k in rows_by_key if k not in kept_keys]
        min_kept_ts = min(rows_by_key[k]["updated"] for k in kept_keys)
        max_evicted_ts = max(rows_by_key[k]["updated"] for k in evicted_all)
        self.assertGreater(min_kept_ts, max_evicted_ts, "strictly oldest-updated must be evicted first")

        # Overflow listing is strictly bounded by HOT_OVERFLOW_NOTICE_MAX (never blows up context!).
        self.assertEqual(len(ctx_main["evicted_keys"]), HOT_OVERFLOW_NOTICE_MAX)
        self.assertLessEqual(len(ctx_main.get("more") or []), HOT_OVERFLOW_NOTICE_MAX)
        self.assertEqual(ctx_main["stats"]["overflow_shown"], HOT_OVERFLOW_NOTICE_MAX)
        self.assertEqual(ctx_main["stats"]["overflow_omitted"], len(evicted_all) - HOT_OVERFLOW_NOTICE_MAX)
        self.assertIn(f"{len(evicted_all)} hot entries", ctx_main["overflow_notice"])
        self.assertIn(f"+{len(evicted_all) - HOT_OVERFLOW_NOTICE_MAX} more", ctx_main["overflow_notice"])

        # Even when index_chars=0 (empty `more`), overflow_notice & evicted_keys are STILL emitted!
        ctx_zero_idx = ident.memory_context(chat=MAIN, place=None, private=True, index_chars=0)
        self.assertNotIn("more", ctx_zero_idx)
        self.assertTrue(ctx_zero_idx.get("overflow_notice"))
        self.assertEqual(len(ctx_zero_idx["evicted_keys"]), HOT_OVERFLOW_NOTICE_LIMIT)

        # Turn prompt renders overflow_notice explicitly.
        sess_main = life._session(MAIN)
        tc_main = sess_main._turn_context()
        self.assertIn("overflow_notice", tc_main)

        # 4k vs 8k place view math: a global entry stubbed in 4k `main` can fit full-text in 8k `place` view!
        ident2, life2 = self._make_life("p1a-4k-vs-8k")
        for i in range(6):
            ident2.remember(f"glob_{i}", "X" * 850, source=MAIN, scope="global", now=2000.0 + i)
        # Total global ~5160 chars: overflows 4k main, fits completely inside 8k place!
        ctx_4k = ident2.memory_context(chat=MAIN, place=None, private=True)
        ctx_8k = ident2.memory_context(chat="place-hp", place="harness-policy", private=True)
        self.assertEqual(ctx_8k["stats"]["hot_limit"], HOT_MEMORY_CHARS)
        self.assertEqual(ctx_8k["stats"]["overflow"], 0)
        self.assertIn("glob_0", ctx_8k["global"])
        self.assertEqual(ctx_4k["stats"]["hot_limit"], HOT_GLOBAL_CHARS)
        self.assertGreater(ctx_4k["stats"]["overflow"], 0)
        self.assertNotIn("glob_0", ctx_4k["global"])
        self.assertIn("glob_0", ctx_4k["evicted_keys"])
        self.assertIn("glob_0", ctx_4k["overflow_notice"])

        # Non-blocking hot_budget_warning on session.remember() near 4k; NEVER warns or blocks for scoped!
        ident3, life3 = self._make_life("p1a-hot-warn")
        sess3 = life3._session(MAIN)
        for i in range(4):
            sess3.remember(f"near_{i}", "A" * 965, scope="global")
        # Now global is ~3916 chars; writing one more crosses 4000 -> MUST SUCCEED with hot_budget_warning!
        warn_res = sess3.remember("over_limit_fact", "B" * 250, scope="global")
        self.assertIn("hot_budget_warning", warn_res)
        w = warn_res["hot_budget_warning"]
        self.assertEqual(w["scope"], "global")
        self.assertGreater(w["used"], w["limit"])
        self.assertGreaterEqual(w["overflow_count"], 1)
        self.assertTrue(w["evicted_keys"])
        self.assertTrue(w["hint"])
        # Byte-exact write succeeded without truncation!
        self.assertEqual(ident3.memory_entry("over_limit_fact", scope="private")["text"], "B" * 250)

        # Scoped write NEVER emits hot_budget_warning!
        scoped_res = sess3.remember("cold_rule", "C" * 1500, scope="scoped")
        self.assertNotIn("hot_budget_warning", scoped_res)

        # Per-chat isolation & accurate `.state.json` hot_chars (6 chats x 1000 chars != 6000/4000!).
        ident4, _ = self._make_life("p1a-chat-isolation")
        for c in range(6):
            ident4.remember(f"note_{c}", "D" * 1000, source=f"chat-{c}", scope="chat", chat=f"chat-{c}")
        st4 = ident4.memory_state_stats()
        self.assertLess(st4["hot_chars"], 1200, f"hot_chars must not lump all chats together: {st4}")
        self.assertEqual(st4["hot_limit"], HOT_GLOBAL_CHARS)
        c0 = ident4.memory_context(chat="chat-0", place=None, private=True)
        self.assertEqual(set((c0.get("chat") or {}).keys()), {"note_0"})

    # ── 4. >100KB scoped blackboard -> store_memory_ratio == hot_memory_ratio < 0.75 (no dream loop) ──

    def test_04_store_memory_ratio_pinned_to_hot_over_100kb_blackboard(self):
        ident, life = self._make_life("p1a-100kb-ratio")
        now = 1_760_000_000.0
        life.clock = lambda: now

        # Write >100KB of scoped entries (60 x 1800 = 108KB) + 1 tiny global hot entry (100 chars).
        for i in range(60):
            ident.remember(f"big_scoped_{i:02d}", "S" * 1800, source=MAIN, scope="scoped")
        ident.remember("tiny_global", "T" * 100, source=MAIN, scope="global")
        self.assertGreater(ident.memory_state_stats()["store_chars"], 100_000)

        # Fresh default tree's `dreaming` node MUST NOT contain `store_memory_ratio`.
        dream_node = life.tree.node("dreaming")
        self.assertIsNotNone(dream_node)
        self.assertNotIn("store_memory_ratio", json.dumps(dream_node["when"]))

        # Even if a legacy custom tree explicitly keeps `store_memory_ratio >= 0.85`,
        # FACTS["store_memory_ratio"] == hot_memory_ratio < 0.75 -> dreaming MUST NOT fire!
        life.learning.consolidated()
        ident.remember("one_more_scoped", "Q" * 100, source=MAIN, scope="scoped")
        facts = life.learning.blackboard_facts(now)
        self.assertEqual(facts["store_memory_ratio"], facts["hot_memory_ratio"])
        self.assertLess(facts["hot_memory_ratio"], 0.1)
        self.assertLess(facts["store_memory_ratio"], 0.1)

        # Replace dreaming.json with a custom rule checking store_memory_ratio >= 0.85.
        dpath = life.tree.repo_dir / "nodes" / "dreaming.json"
        custom_dream = json.loads(dpath.read_text(encoding="utf-8"))
        custom_dream["when"] = {
            "all": [
                {"fact": "store_memory_ratio", "gte": 0.85},
                {"fact": "memory_delta_count", "gte": 1},
            ]
        }
        dpath.write_text(json.dumps(custom_dream), encoding="utf-8")
        life.tree = Tree(ident)
        self.assertFalse(life.learning.consolidate_ready(now))

    # ── 5. Atomic move: byte-exact preservation, bare + prefixed pointer rewrite, dedup, L4 ──

    def test_05_atomic_move_preserves_bare_and_prefixed_pointers_and_reconciles(self):
        ident, life = self._make_life("p1a-atomic-move")
        sess = life._session(MAIN)
        life.levels[MAIN] = "owner"

        # (a) Create global entry with full metadata + sealed_payload + outline.
        sess.remember(
            "deploy_guard",
            "Public summary of deploy guard",
            scope="global",
            visibility="private",
            outline="Deploy guard outline",
            sealed_payload="SECRET-DEPLOY-TOKEN-77",
        )
        before_row = ident.memory_entry("deploy_guard", scope="private")
        self.assertIsNotNone(before_row)
        orig_file = before_row["file"]
        orig_recorded = before_row["recorded_at"]

        # Mount TWO BT nodes: one with bare key, one with canonical prefixed address `global:deploy_guard`.
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_bare_deploy",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "check_bare_move"},
            "do": {"inject": {"memory": ["deploy_guard"]}},
        })
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_prefixed_deploy",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "check_prefixed_move"},
            "do": {"inject": {"memory": ["global:deploy_guard"]}},
        })

        # Atomically demote global -> scoped!
        move_res = sess.remember(op="move", key="deploy_guard", scope="scoped")
        self.assertTrue(move_res["ok"] and move_res["moved"])
        self.assertEqual(move_res["from_scope"], "global")
        self.assertEqual(move_res["to_scope"], "scoped")
        self.assertEqual(move_res["old_address"], "global:deploy_guard")
        self.assertEqual(move_res["new_address"], "scoped:deploy_guard")
        self.assertFalse(move_res["unmounted_scoped"])

        # Old file removed, new scoped file on disk, every metadata field preserved byte-for-byte!
        self.assertFalse((ident.directory / "memory" / orig_file).exists())
        after_row = ident.memory_entry("deploy_guard", scope="scoped")
        self.assertIsNotNone(after_row)
        self.assertEqual(after_row["text"], "Public summary of deploy guard")
        self.assertEqual(after_row["visibility"], "private")
        self.assertEqual(after_row["outline"], "Deploy guard outline")
        self.assertEqual(after_row["sealed_payload"], "SECRET-DEPLOY-TOKEN-77")
        self.assertEqual(after_row["provenance"], before_row["provenance"])
        self.assertEqual(after_row["recorded_at"], orig_recorded)

        # Prefixed BT node MUST have been atomically rewritten to `scoped:deploy_guard` and listed!
        rewritten = move_res["rewritten_bt_nodes"]
        self.assertEqual(len(rewritten), 1)
        self.assertEqual(rewritten[0]["node"], "ctx_prefixed_deploy")
        self.assertEqual(rewritten[0]["from_address"], "global:deploy_guard")
        self.assertEqual(rewritten[0]["to_address"], "scoped:deploy_guard")
        self.assertEqual(rewritten[0]["old_address"], "global:deploy_guard")
        self.assertEqual(rewritten[0]["new_address"], "scoped:deploy_guard")
        self.assertEqual(life.tree.node("ctx_prefixed_deploy")["do"]["inject"]["memory"], ["scoped:deploy_guard"])

        # BOTH bare and prefixed BT pointers resolve to the exact moved entry!
        asm_bare = life.assemble_context(MAIN, {"name": "check_bare_move", "verb": "check_bare_move"})
        asm_pref = life.assemble_context(MAIN, {"name": "check_prefixed_move", "verb": "check_prefixed_move"})
        self.assertIn("Public summary of deploy guard", asm_bare["rendered"])
        self.assertIn("Public summary of deploy guard", asm_pref["rendered"])

        # (b) Demoting an unmounted global entry to scoped returns `unmounted_scoped: True` + `mount_hint`.
        sess.remember("orphan_hot", "Needs a BT branch", scope="global")
        demote_res = sess.remember(op="move", key="orphan_hot", scope="scoped")
        self.assertTrue(demote_res["unmounted_scoped"])
        self.assertTrue(demote_res.get("mount_hint"))

        # (c) Promoting a BT-mounted scoped entry -> global returns `promote_note`, rewrites prefixed ref
        #     to `global:deploy_guard`, AND deduplicates so prompt renders it ONCE (zero double inject)!
        prom_res = sess.remember(op="move", key="deploy_guard", scope="global")
        self.assertTrue(prom_res["moved"])
        self.assertIn("promote_note", prom_res)
        self.assertIn("ctx_bare_deploy", prom_res["promote_note"])
        self.assertIn("ctx_prefixed_deploy", prom_res["promote_note"])
        self.assertEqual(life.tree.node("ctx_prefixed_deploy")["do"]["inject"]["memory"], ["global:deploy_guard"])

        # Turn context renders deploy_guard in hot slice, and assemble_context deduplicates BT inject!
        asm_dedup = life.assemble_context(MAIN, {"name": "check_bare_move", "verb": "check_bare_move"})
        self.assertIn("deploy_guard", asm_dedup.get("deduped_hot_keys") or [])
        self.assertNotIn("Public summary of deploy guard", asm_dedup["rendered"])
        sess._current_action = {"name": "check_bare_move", "verb": "check_bare_move"}
        tc = sess._turn_context()
        self.assertEqual(tc.count("Public summary of deploy guard"), 1)

        # (d) Shared room attempting `op="move"` on private/sealed entry -> AuthorityRefusalError!
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        room_sess = life._session(room_chat)
        with self.assertRaises(AuthorityRefusalError):
            room_sess.remember(op="move", key="deploy_guard", scope="scoped")
        self.assertIsNotNone(ident.memory_entry("deploy_guard", scope="private"))

    # ── 6. Bidirectional BT pointers: fan-in, archive/restore, overwrite, ambiguity, shadowing ──

    def test_06_bidirectional_bt_pointers_lifecycle_ambiguity_and_shadowing(self):
        ident, life = self._make_life("p1a-bt-lifecycle")
        sess = life._session(MAIN)
        life.levels[MAIN] = "owner"

        sess.remember("shared_rule", "Original shared rule body", scope="scoped")
        # Multi-node fan-in: 2 BT nodes point to the same key!
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_fanin_one",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "fanin_act"},
            "do": {"inject": {"memory": ["shared_rule"]}},
        })
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_fanin_two",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "fanin_act"},
            "do": {"inject": {"memory": ["scoped:shared_rule"]}},
        })

        # Overwrite returns BOTH mounted BT nodes!
        ow = sess.remember("shared_rule", "Updated shared rule body", scope="scoped")
        ow_nodes = {n["node"] for n in (ow.get("mounted_by_bt_nodes") or [])}
        self.assertEqual(ow_nodes, {"ctx_fanin_one", "ctx_fanin_two"})

        # Archive NEVER detaches BT pointers, returns BOTH nodes in `archived_bt_refs`,
        # runtime quietly skips & records `archived_skips` counter, and restore returns `reattached_bt_refs`!
        arch_res = ident.archive_memory("shared_rule", expected=ident.memory_revision(), scope="scoped")
        self.assertEqual({n["node"] for n in arch_res["archived_bt_refs"]}, {"ctx_fanin_one", "ctx_fanin_two"})
        self.assertIsNotNone(life.tree.node("ctx_fanin_one"))
        self.assertIsNotNone(life.tree.node("ctx_fanin_two"))

        asm_arch = life.assemble_context(MAIN, {"name": "fanin_act", "verb": "fanin_act"})
        self.assertNotIn("Updated shared rule body", asm_arch["rendered"])
        self.assertNotIn("inject_error", asm_arch["rendered"])
        self.assertTrue(asm_arch.get("archived_skips"))
        self.assertGreaterEqual(life._archived_skip_counts.get("scoped:shared_rule", 0), 1)

        rest_res = ident.restore_memory("shared_rule", expected=ident.memory_revision(), scope="scoped")
        self.assertEqual({n["node"] for n in rest_res["reattached_bt_refs"]}, {"ctx_fanin_one", "ctx_fanin_two"})
        asm_rest = life.assemble_context(MAIN, {"name": "fanin_act", "verb": "fanin_act"})
        self.assertIn("Updated shared rule body", asm_rest["rendered"])

        # Forget reports BOTH fan-in nodes in `dangling_bt_refs`!
        sess.memory = sess._load_memory()
        del_res = sess.forget("shared_rule", scope="scoped")
        self.assertEqual({n["node"] for n in del_res["dangling_bt_refs"]}, {"ctx_fanin_one", "ctx_fanin_two"})

        # Ambiguous bare key mount guard in tree_evolve!
        ident.remember("dup_key", "Global version", source=MAIN, scope="global")
        ident.remember("dup_key", "Project A version", source="ca", scope="project", place="proj-a")
        ambig = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_ambig",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "ambig_act"},
            "do": {"inject": {"memory": ["dup_key"]}},
        })
        self.assertIn("error", ambig)
        self.assertIn("global:dup_key", ambig["error"])
        self.assertIn("project:proj-a:dup_key", ambig["error"])

        # Disambiguating with explicit canonical prefix succeeds cleanly!
        disambig = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_disambig",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "ambig_act"},
            "do": {"inject": {"memory": ["project:proj-a:dup_key"]}},
        })
        self.assertNotIn("error", disambig)
        self.assertIn("added", disambig)

        # Silent shadowing & retargeting receipts on bare BT pointer!
        sess.remember("shadow_k", "Lower global body", scope="global")
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_shadow_watcher",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "shadow_act"},
            "do": {"inject": {"memory": ["shadow_k"]}},
        })
        # Creating higher-priority `scoped:shadow_k` shadows `global:shadow_k` -> MUST report `rebound_bt_refs`!
        sh_res = sess.remember("shadow_k", "Higher scoped body", scope="scoped")
        self.assertTrue(sh_res.get("rebound_bt_refs"), sh_res)
        self.assertEqual(sh_res["rebound_bt_refs"][0]["node"], "ctx_shadow_watcher")
        self.assertEqual(sh_res["rebound_bt_refs"][0]["key"], "shadow_k")
        self.assertEqual(sh_res["rebound_bt_refs"][0]["from_address"], "global:shadow_k")
        self.assertEqual(sh_res["rebound_bt_refs"][0]["to_address"], "scoped:shadow_k")
        self.assertTrue(sh_res.get("shadowed_bt_refs"), sh_res)

        # Archiving higher-priority `scoped:shadow_k` while lower-priority `global:shadow_k` is active
        # MUST skip & record `archived_skips` — NEVER silently fall through to `global:shadow_k`!
        ident.archive_memory("shadow_k", expected=ident.memory_revision(), scope="scoped")
        asm_no_fall = life.assemble_context(MAIN, {"name": "shadow_act", "verb": "shadow_act"})
        self.assertNotIn("Lower global body", asm_no_fall["rendered"])
        self.assertNotIn("Higher scoped body", asm_no_fall["rendered"])
        self.assertTrue(asm_no_fall.get("archived_skips"), asm_no_fall)
        self.assertEqual(asm_no_fall["archived_skips"][0]["address"], "scoped:shadow_k")

        # Restore `scoped:shadow_k`, then delete it -> MUST report `rebound_bt_refs` back to `global:shadow_k`!
        ident.restore_memory("shadow_k", expected=ident.memory_revision(), scope="scoped")
        sess.memory = sess._load_memory()
        rt_res = sess.forget("shadow_k", scope="scoped")
        self.assertTrue(rt_res.get("rebound_bt_refs"), rt_res)
        self.assertEqual(rt_res["rebound_bt_refs"][0]["node"], "ctx_shadow_watcher")
        self.assertEqual(rt_res["rebound_bt_refs"][0]["key"], "shadow_k")
        self.assertEqual(rt_res["rebound_bt_refs"][0]["from_address"], "scoped:shadow_k")
        self.assertEqual(rt_res["rebound_bt_refs"][0]["to_address"], "global:shadow_k")
        self.assertTrue(rt_res.get("retargeted_bt_refs"), rt_res)

    # ── 8. Promote deduplication checks FULL-TEXT rendered hot keys only (never folded stubs) ──

    def test_08_promote_dedup_checks_full_text_hot_only_not_stubbed_overflow(self):
        ident, life = self._make_life("p1a-dedup-fulltext")
        life.levels[MAIN] = "owner"
        # Oldest hot entry `stubbed_hot_rule` will be evicted into `more` stubs in 4k `main` view,
        # but fits full-text in an 8k `place` view!
        full_marker = "FULL_TEXT_STUBBED_HOT_RULE_9911"
        ident.remember(
            "stubbed_hot_rule",
            full_marker + " " + ("H" * 800),
            source=MAIN,
            scope="global",
            now=1000.0,
        )
        for i in range(5):
            ident.remember(
                f"newer_hot_{i}",
                f"Newer hot entry {i} " + ("N" * 850),
                source=MAIN,
                scope="global",
                now=2000.0 + i * 10.0,
            )

        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_stubbed_hot",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "check_stub_dedup"},
            "do": {"inject": {"memory": ["stubbed_hot_rule"]}},
        })

        # In 4k `main` view: `stubbed_hot_rule` is NOT in full-text `global`, only stubbed in `more` ->
        # BT inject MUST still deliver its full text (NOT deduplicate/drop it)!
        ctx_4k = ident.memory_context(chat=MAIN, place=None, private=True)
        self.assertNotIn("stubbed_hot_rule", ctx_4k.get("global") or {})
        self.assertIn("stubbed_hot_rule", ctx_4k.get("evicted_keys") or [])
        asm_4k = life.assemble_context(MAIN, {"name": "check_stub_dedup", "verb": "check_stub_dedup"})
        self.assertIn(full_marker, asm_4k["rendered"])
        self.assertNotIn("stubbed_hot_rule", asm_4k.get("deduped_hot_keys") or [])

        # In 8k `place` view: `stubbed_hot_rule` IS rendered in full in `global` ->
        # BT inject MUST deduplicate it so it appears ONCE in turn context!
        place_chat = "place-hp"
        life.chats.ensure(place_chat, kind="place", title="HP", place="harness-policy")
        ctx_8k = ident.memory_context(chat=place_chat, place="harness-policy", private=True)
        self.assertIn("stubbed_hot_rule", ctx_8k.get("global") or {})
        asm_8k = life.assemble_context(place_chat, {"name": "check_stub_dedup", "verb": "check_stub_dedup"})
        self.assertIn("stubbed_hot_rule", asm_8k.get("deduped_hot_keys") or [])
        self.assertNotIn(full_marker, asm_8k["rendered"])
        sess_8k = life._session(place_chat)
        sess_8k._current_action = {"name": "check_stub_dedup", "verb": "check_stub_dedup"}
        tc_8k = sess_8k._turn_context()
        self.assertEqual(tc_8k.count(full_marker), 1)

        # (1) Canonical address ref (`global:stubbed_hot_rule`) obeys the same full-text-only dedup rule:
        # injected in full when stubbed in 4k `main`, deduped when rendered in full in 8k `place`.
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_stubbed_hot_canon",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "check_stub_dedup_canon"},
            "do": {"inject": {"memory": ["global:stubbed_hot_rule"]}},
        })
        asm_4k_canon = life.assemble_context(MAIN, {"name": "check_stub_dedup_canon", "verb": "check_stub_dedup_canon"})
        self.assertIn(full_marker, asm_4k_canon["rendered"])
        self.assertNotIn("global:stubbed_hot_rule", asm_4k_canon.get("deduped_hot_keys") or [])
        asm_8k_canon = life.assemble_context(place_chat, {"name": "check_stub_dedup_canon", "verb": "check_stub_dedup_canon"})
        self.assertIn("global:stubbed_hot_rule", asm_8k_canon.get("deduped_hot_keys") or [])
        self.assertNotIn(full_marker, asm_8k_canon["rendered"])

        # (2) Chat-scope entry in a Commons room (`place-commons-room-lounge`, place="commons", 8k budget):
        # deduped when rendered in full, and still injected in full by BT when evicted into `more` stubs (>8k overflow).
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        chat_marker = "LOUNGE_CHAT_FULL_TEXT_MARKER_7733"
        ident.remember(
            "lounge_rule",
            chat_marker + " " + ("C" * 500),
            source=lounge_chat,
            scope="chat",
            chat=lounge_chat,
            now=900.0,
        )
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_lounge_chat_rule",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "check_lounge_dedup"},
            "do": {"inject": {"memory": [f"chat:{lounge_chat}:lounge_rule"]}},
        })
        # Currently global (~5,100 chars) + lounge_rule (~550 chars) fits inside 8k Commons room budget -> deduped!
        ctx_lounge_fit = ident.memory_context(chat=lounge_chat, place="commons", private=False)
        self.assertEqual(ctx_lounge_fit["stats"]["hot_limit"], 8000)
        self.assertIn("lounge_rule", ctx_lounge_fit.get("chat") or {})
        asm_lounge_fit = life.assemble_context(lounge_chat, {"name": "check_lounge_dedup", "verb": "check_lounge_dedup"})
        self.assertIn(f"chat:{lounge_chat}:lounge_rule", asm_lounge_fit.get("deduped_hot_keys") or [])
        self.assertNotIn(chat_marker, asm_lounge_fit["rendered"])

        # Add newer entries to push `lounge_rule` (oldest at now=900.0) past the 8k budget into `more` stubs ->
        # BT inject MUST deliver full text (NOT deduped)!
        for i in range(3):
            ident.remember(
                f"lounge_newer_{i}",
                f"Newer lounge note {i} " + ("W" * 1200),
                source=lounge_chat,
                scope="chat",
                chat=lounge_chat,
                now=3000.0 + i * 10.0,
            )
        ctx_lounge_over = ident.memory_context(chat=lounge_chat, place="commons", private=False)
        self.assertNotIn("lounge_rule", ctx_lounge_over.get("chat") or {})
        self.assertIn("lounge_rule", ctx_lounge_over.get("evicted_keys") or [])
        asm_lounge_over = life.assemble_context(lounge_chat, {"name": "check_lounge_dedup", "verb": "check_lounge_dedup"})
        self.assertIn(chat_marker, asm_lounge_over["rendered"])
        self.assertNotIn(f"chat:{lounge_chat}:lounge_rule", asm_lounge_over.get("deduped_hot_keys") or [])

    # ── 7. L4 negative security verification on >64KB blackboard ──

    def test_07_l4_negative_security_on_over_64kb_blackboard(self):
        ident, life = self._make_life("p1a-l4-64kb")
        life.levels[MAIN] = "owner"
        # Populate >64KB of shared scoped entries.
        for i in range(42):
            ident.remember(f"pub_bb_{i:02d}", f"Public entry {i}: " + ("P" * 1600), source=MAIN, scope="scoped")
        self.assertGreater(ident.memory_state_stats()["store_chars"], MEMORY_CHARS)

        # Add a visibility='private' entry AND a sealed_payload entry with coarse outline.
        ident.remember(
            "owner_private_vault",
            "PRIVATE-ONLY-SALARY-999999",
            source=MAIN,
            scope="scoped",
            visibility="private",
        )
        ident.remember(
            "owner_sealed_secret",
            "Owner has a medical appointment",
            source=MAIN,
            scope="scoped",
            visibility="private",
            outline="Owner has a scheduled personal appointment",
            sealed_payload="SEALED-HOSPITAL-DIAGNOSIS-XYZ",
        )

        # Mount both on a BT node firing in a shared room.
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_shared_l4_probe",
            "parent": "root",
            "kind": "leaf",
            "when": {"fact": "chat_others", "is": True},
            "do": {"inject": {"memory": ["owner_private_vault", "owner_sealed_secret", "pub_bb_00"]}},
        })
        room_sess = life._session(room_chat)

        with sealed_payload_read_probe() as probe:
            # Shared room MUST be refused on remember / move / forget targeting private or sealed entries!
            with self.assertRaises(AuthorityRefusalError):
                room_sess.remember("owner_private_vault", "hijack", scope="scoped")
            with self.assertRaises(AuthorityRefusalError):
                room_sess.remember("owner_sealed_secret", "hijack", scope="scoped")
            with self.assertRaises(AuthorityRefusalError):
                room_sess.remember(op="move", key="owner_private_vault", scope="global")
            with self.assertRaises(AuthorityRefusalError):
                room_sess.remember(op="move", key="owner_sealed_secret", scope="global")
            with self.assertRaises(AuthorityRefusalError):
                room_sess.forget("owner_private_vault", scope="scoped")
            with self.assertRaises(AuthorityRefusalError):
                room_sess.forget("owner_sealed_secret", scope="scoped")

            # Recall from shared room returns 0 private entries and 0 sealed text.
            hits_priv = ident.recall("SALARY", chat=room_chat, place="commons", private=False)
            self.assertEqual(hits_priv, [])
            hits_sealed = ident.recall("DIAGNOSIS", chat=room_chat, place="commons", private=False)
            self.assertEqual(hits_sealed, [])
            hits_outline = ident.recall("appointment", chat=room_chat, place="commons", private=False)
            self.assertNotIn("SEALED-HOSPITAL-DIAGNOSIS-XYZ", json.dumps(hits_outline, ensure_ascii=False))

            # assemble_context in shared room: 0 occurrences of sealed/private text, clean outline only, probe.count == 0!
            asm = life.assemble_context(room_chat, {"name": "wake", "verb": "wake"})
            self.assertNotIn("PRIVATE-ONLY-SALARY-999999", asm["rendered"])
            self.assertNotIn("SEALED-HOSPITAL-DIAGNOSIS-XYZ", asm["rendered"])
            self.assertIn("Owner has a scheduled personal appointment", asm["rendered"])
            self.assertIn("Public entry 0", asm["rendered"])
            self.assertEqual(probe.count, 0, f"shared room must NEVER read sealed_payload: {probe.events}")


if __name__ == "__main__":
    unittest.main()
