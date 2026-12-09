"""Phase 2 acceptance & contract tests for the Unbounded Blackboard + Hot Register + BT Pointer
Memory Architecture (`notes/blackboard_bt_memory_proposal.md` v2.3):

1. `tree_evolve` write-time same-node & sibling echo:
   - `mounted_memory_summary` (active / archived / missing status) and `sibling_inject_summary`
     on `add`, `edit`, `wrap`, `move`, and `batch`.
   - Strict L4 shared-room redaction (private keys/paths/existence never leaked).
2. `assemble_context` runtime freshness & provenance badges:
   - Appends concise objective date/age + mapped provenance (`owner`/`agent`/`peer`) right after
     the intact `[key | via node]` prefix; zero hardcoded judgemental labels; L4-safe in shared rooms.
3. Prune / remove / disable `detached_memory_keys` receipt:
   - Reports ONLY memory keys with zero remaining effectively-enabled BT mounts (multi-node fan-in
     across bare & canonical addresses stays non-detached; disabling a parent composite also detects
     uniquely mounted descendants; blackboard `.md` files remain intact on disk).
4. Five-list `tree_memory_ledger`:
   - Reconciles `dangling`, `pointing_to_archived` (incl. archived-priority non-fallback),
     `never_triggered`, `hot_stale`, and `frequent_unmounted`.
   - Enforces L4 privacy (redacted in shared rooms, included in `life__state` in private chats only,
     and surfaced in `tree_audit()` + `dream()` / ACP quiet-dream payloads).
5. On-demand SQLite FTS5 search (`memory/.fts.sqlite`):
   - Lazy build on `recall(op="search")` (never created on writes alone), incremental sync across
     `remember`/`forget`/`move`, BM25 relevance ranking + prefix matching + exact CJK substring recall,
     zero bytes of `sealed_payload` or private body text indexed in `.fts.sqlite`, strict L4 shared-room
     isolation (`sealed_payload_read_probe().count == 0`), corrupt-DB self-heal, graceful fallback when
     FTS5 is unavailable, and clean Windows teardown (zero `WinError 32` lingering handles).
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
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
from harness_agent.memory.state import MEMORY_USE_THROTTLE, Identity, sealed_payload_read_probe


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="ok", usage=dict(USAGE))


class TestMemoryBlackboardPhase2(unittest.TestCase):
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

    def _make_life(self, name: str = "phase2-agent", *, now: float | None = None) -> tuple[Identity, Life]:
        ident = Identity(name)
        clock = (lambda: now) if now is not None else None
        life = Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False, **({"clock": clock} if clock else {}))
        life.identity.set_setting("proactive", "on")
        life.levels[MAIN] = "owner"
        self._closables.append(life)
        return ident, life

    # ── 1. tree_evolve write-time echo + L4 shared-room redaction ──

    def test_01_tree_evolve_write_time_echo_and_shared_room_l4_redaction(self):
        ident, life = self._make_life("p2-echo")
        ident.remember("pub_active", "Shared active checklist.", source=MAIN, scope="scoped", visibility="shared")
        ident.remember("pub_arch", "Shared archived checklist.", source=MAIN, scope="scoped", visibility="shared")
        ident.archive_memory("pub_arch", scope="scoped")
        ident.remember(
            "priv_secret_rule",
            "PRIVATE_SECRET_BODY_DO_NOT_LEAK",
            source=MAIN,
            scope="scoped",
            visibility="private",
            sealed_payload="TOP_SECRET_CRED_VALUE",
        )

        # Create a parent container + first sibling node.
        res_grp = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_echo_group",
            "parent": "root",
            "kind": "parallel",
            "policy": "collect",
            "about": "echo test group",
            "when": {"action": "echo_test"},
        })
        self.assertIn("added", res_grp)

        res_sib = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_echo_sib_a",
            "parent": "ctx_echo_group",
            "kind": "leaf",
            "about": "sibling A",
            "when": {"always": True},
            "do": {"inject": {"memory": ["pub_active", "priv_secret_rule"]}},
        })
        self.assertIn("mounted_memory_summary", res_sib)
        by_ref = {r["ref"]: r for r in res_sib["mounted_memory_summary"]}
        self.assertEqual(by_ref["pub_active"]["status"], "active")
        self.assertEqual(by_ref["priv_secret_rule"]["status"], "active")
        self.assertNotIn("sibling_inject_summary", res_sib)

        # Second sibling under same parent sees mounted statuses (active/archived/missing) + sibling A.
        res_sib_b = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_echo_sib_b",
            "parent": "ctx_echo_group",
            "kind": "leaf",
            "about": "sibling B",
            "when": {"always": True},
            "do": {"inject": {"memory": ["pub_active", "pub_arch", "nonexistent_k"]}},
        })
        by_ref_b = {r["ref"]: r for r in res_sib_b["mounted_memory_summary"]}
        self.assertEqual(by_ref_b["pub_active"]["status"], "active")
        self.assertEqual(by_ref_b["pub_arch"]["status"], "archived")
        self.assertEqual(by_ref_b["nonexistent_k"]["status"], "missing")
        self.assertTrue(res_sib_b.get("sibling_inject_summary"))
        sib_names = {s["node"] for s in res_sib_b["sibling_inject_summary"]}
        self.assertIn("ctx_echo_sib_a", sib_names)
        sib_a = next(s for s in res_sib_b["sibling_inject_summary"] if s["node"] == "ctx_echo_sib_a")
        self.assertIn("priv_secret_rule", sib_a["memory"])

        # Edit & batch also return write-time echo.
        res_edit = life.tree_evolve(MAIN, {
            "op": "edit",
            "name": "ctx_echo_sib_b",
            "do": {"inject": {"memory": ["pub_active"]}},
        })
        self.assertEqual([r["ref"] for r in res_edit["mounted_memory_summary"]], ["pub_active"])
        self.assertIn("ctx_echo_sib_a", {s["node"] for s in res_edit["sibling_inject_summary"]})

        res_batch = life.tree_evolve(MAIN, {
            "op": "batch",
            "ops": [
                {
                    "op": "add",
                    "name": "ctx_echo_sib_c",
                    "parent": "ctx_echo_group",
                    "kind": "leaf",
                    "about": "sibling C",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["pub_arch"]}},
                }
            ],
        })
        self.assertEqual(res_batch["mounted_memory_summary"][0]["ref"], "pub_arch")
        self.assertEqual(res_batch["mounted_memory_summary"][0]["status"], "archived")
        self.assertIn("ctx_echo_sib_a", {s["node"] for s in res_batch["sibling_inject_summary"]})

        # Shared-room L4 redaction: private key names MUST NOT leak in mounted_memory_summary OR sibling_inject_summary!
        room_chat = "place-commons-room-agent"
        life.chats.ensure(room_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")
        life.levels[room_chat] = "owner"
        res_shared = life.tree_evolve(room_chat, {
            "op": "edit",
            "name": "ctx_echo_sib_b",
            "do": {"inject": {"memory": ["pub_active", "priv_secret_rule"]}},
        })
        serialized = repr(res_shared)
        self.assertNotIn("priv_secret_rule", repr(res_shared.get("mounted_memory_summary")))
        self.assertNotIn("priv_secret_rule", repr(res_shared.get("sibling_inject_summary")))
        self.assertNotIn("PRIVATE_SECRET_BODY_DO_NOT_LEAK", serialized)
        self.assertNotIn("TOP_SECRET_CRED_VALUE", serialized)
        mounted_shared = res_shared["mounted_memory_summary"]
        self.assertTrue(any(r["ref"] == "pub_active" and r["status"] == "active" for r in mounted_shared))
        self.assertTrue(any(r["ref"] == "[redacted]" and r["status"] == "private_or_unavailable" for r in mounted_shared))
        sib_a_shared = next(s for s in res_shared["sibling_inject_summary"] if s["node"] == "ctx_echo_sib_a")
        self.assertIn("[redacted]", sib_a_shared["memory"])
        self.assertIn("pub_active", sib_a_shared["memory"])

    # ── 2. Runtime freshness & provenance badges in assemble_context ──

    def test_02_assemble_context_freshness_provenance_badges_and_l4_privacy(self):
        # Fixed reference time: 2026-12-06 12:00:00 UTC -> 1796558400.0
        now_ts = 1796558400.0
        old_ts = now_ts - 45 * 86400.0  # 2026-10-22 (45d old)
        ident, life = self._make_life("p2-badges", now=now_ts)

        ident.remember(
            "fresh_owner_rule",
            "Always run ruff before merge.",
            source="private-secret-chat-id-999",
            scope="scoped",
            visibility="shared",
            provenance="owner_verified",
            now=now_ts,
        )
        ident.remember(
            "old_peer_rule",
            "Peer benchmark note.",
            source="private-source-chat-777",
            scope="scoped",
            visibility="shared",
            provenance="peer",
            source_place="commons",
            now=old_ts,
        )
        ident.remember(
            "agent_own_rule",
            "Agent learned workflow.",
            source=MAIN,
            scope="scoped",
            visibility="shared",
            provenance="own",
            now=now_ts - 3 * 86400.0,
        )

        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_badge_probe",
            "parent": "root",
            "kind": "leaf",
            "about": "badge probe",
            "when": {"action": "badge_check"},
            "do": {"inject": {"memory": ["fresh_owner_rule", "old_peer_rule", "agent_own_rule"]}},
        })

        priv_ctx = life.assemble_context(MAIN, {"name": "badge_check", "verb": "badge_check"})
        rendered = priv_ctx["rendered"]
        # Existing `[key | via node]` prefix MUST stay intact!
        self.assertIn("[fresh_owner_rule | via ctx_badge_probe] (2026-12-06 | owner) Always run ruff before merge.", rendered)
        self.assertIn("[old_peer_rule | via ctx_badge_probe] (2026-10-22, 45d | peer) Peer benchmark note.", rendered)
        self.assertIn("[agent_own_rule | via ctx_badge_probe] (2026-12-03, 3d | agent) Agent learned workflow.", rendered)
        # Strictly objective factual tags: zero judgemental labels like "stale".
        self.assertNotIn("stale", rendered.lower())

        # Shared room L4 privacy: badge shows objective date + coarse role, NEVER private chat/source IDs or paths.
        room_chat = "place-commons-room-agent"
        life.chats.ensure(room_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")
        shared_ctx = life.assemble_context(room_chat, {"name": "badge_check", "verb": "badge_check"})
        s_rendered = shared_ctx["rendered"]
        self.assertIn("[fresh_owner_rule | via ctx_badge_probe] (2026-12-06 | owner)", s_rendered)
        self.assertIn("[old_peer_rule | via ctx_badge_probe] (2026-10-22, 45d | peer)", s_rendered)
        self.assertNotIn("private-secret-chat-id-999", s_rendered)
        self.assertNotIn("private-source-chat-777", s_rendered)

    # ── 3. Prune / remove / disable detached_memory_keys receipt + fan-in safety ──

    def test_03_detached_memory_keys_receipt_and_fan_in_safety(self):
        ident, life = self._make_life("p2-detach")
        ident.remember("shared_k", "Mounted by two nodes.", source=MAIN, scope="scoped")
        ident.remember("solo_k", "Mounted by one node only.", source=MAIN, scope="scoped")
        ident.remember("parent_child_k", "Mounted under composite.", source=MAIN, scope="scoped")

        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_a",
            "parent": "root",
            "kind": "leaf",
            "about": "mounts shared_k and solo_k",
            "when": {"action": "a_act"},
            "do": {"inject": {"memory": ["shared_k", "solo_k"]}},
        })
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_b",
            "parent": "root",
            "kind": "leaf",
            "about": "also mounts scoped:shared_k (canonical fan-in)",
            "when": {"action": "b_act"},
            "do": {"inject": {"memory": ["scoped:shared_k"]}},
        })

        # Disabling node_a detaches ONLY solo_k; shared_k is still mounted by node_b via scoped:shared_k!
        res_dis = life.tree_evolve(MAIN, {"op": "disable", "name": "node_a"})
        self.assertEqual(res_dis.get("detached_memory_keys"), ["solo_k"])
        # Blackboard entry remains intact on disk.
        self.assertIsNotNone(ident.memory_entry("solo_k", scope="scoped"))

        # Re-enable node_a and edit it to drop solo_k -> detached_memory_keys reports solo_k again.
        life.tree_evolve(MAIN, {"op": "enable", "name": "node_a"})
        res_edit = life.tree_evolve(MAIN, {
            "op": "edit",
            "name": "node_a",
            "do": {"inject": {"memory": ["shared_k"]}},
        })
        self.assertEqual(res_edit.get("detached_memory_keys"), ["solo_k"])

        # Removing node_b still leaves node_a mounting shared_k -> NOT detached!
        res_rm_b = life.tree_evolve(MAIN, {"op": "remove", "name": "node_b"})
        self.assertNotIn("detached_memory_keys", res_rm_b)

        # Removing node_a (last enabled mount of shared_k) -> detached_memory_keys reports shared_k!
        res_rm_a = life.tree_evolve(MAIN, {"op": "remove", "name": "node_a"})
        self.assertEqual(res_rm_a.get("detached_memory_keys"), ["shared_k"])
        self.assertIsNotNone(ident.memory_entry("shared_k", scope="scoped"))

        # Disabling a parent composite also detects uniquely mounted descendant keys!
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "comp_parent",
            "parent": "root",
            "kind": "parallel",
            "policy": "collect",
            "about": "composite parent",
            "when": {"action": "comp_act"},
        })
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "comp_child",
            "parent": "comp_parent",
            "kind": "leaf",
            "about": "composite child",
            "when": {"always": True},
            "do": {"inject": {"memory": ["parent_child_k"]}},
        })
        res_dis_parent = life.tree_evolve(MAIN, {"op": "disable", "name": "comp_parent"})
        self.assertEqual(res_dis_parent.get("detached_memory_keys"), ["parent_child_k"])

    # ── 4. Five-list tree_memory_ledger + life__state + dream payload + L4 ──

    def test_04_five_list_tree_memory_ledger_state_and_dream_integration(self):
        now_ts = 1796558400.0  # 2026-12-06 12:00 UTC
        old_ts = now_ts - 30 * 86400.0
        ident, life = self._make_life("p2-ledger", now=now_ts)

        # (1) Dangling ref: node_dangling -> "ghost_missing_key" (does not exist)
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_dangling",
            "parent": "root",
            "kind": "leaf",
            "about": "dangling pointer",
            "when": {"action": "act_dangling"},
            "do": {"inject": {"memory": ["ghost_missing_key"]}},
        })

        # (2) Pointing to archived (even when lower-priority global copy is active -> archived does NOT fall back!)
        ident.remember("arch_priority_key", "Active global fallback copy.", source=MAIN, scope="global", now=now_ts)
        ident.remember("arch_priority_key", "Higher priority scoped copy.", source=MAIN, scope="scoped", now=now_ts)
        ident.archive_memory("arch_priority_key", scope="scoped")
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_archived",
            "parent": "root",
            "kind": "leaf",
            "about": "archived pointer",
            "when": {"action": "act_arch"},
            "do": {"inject": {"memory": ["arch_priority_key"]}},
        })

        # (3) Never triggered vs triggered soft BT inject nodes
        ident.remember("active_ok_key", "Fresh active rule.", source=MAIN, scope="scoped", now=now_ts)
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_triggered",
            "parent": "root",
            "kind": "leaf",
            "about": "triggered node",
            "when": {"action": "act_triggered"},
            "do": {"inject": {"memory": ["active_ok_key"]}},
        })
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "node_never_used",
            "parent": "root",
            "kind": "leaf",
            "about": "never triggered node",
            "when": {"action": "act_never"},
            "do": {"inject": {"memory": ["active_ok_key"]}},
        })
        # Trigger node_triggered once with record_use=True so uses becomes 1.
        life.assemble_context(MAIN, {"name": "act_triggered", "verb": "act_triggered"}, record_use=True)

        # (4) Hot stale: updated 30d ago with 3 recorded uses (vs fresh entry with 3 uses -> NOT stale)
        ident.remember("old_hot_key", "Old frequently used note.", source=MAIN, scope="scoped", now=old_ts)
        old_hot_file = ident.memory_entry("old_hot_key", scope="scoped")["file"]
        fresh_ok_file = ident.memory_entry("active_ok_key", scope="scoped")["file"]
        for i in range(3):
            ts_use = now_ts - (3 - i) * MEMORY_USE_THROTTLE
            ident.record_memory_use([old_hot_file, fresh_ok_file], via="inject", now=ts_use)

        # (5) Frequent unmounted: active scoped entry recalled >= 2 times, NOT mounted on any enabled BT node
        ident.remember("unmounted_freq_key", "Frequently manually recalled scoped rule.", source=MAIN, scope="scoped", now=now_ts)
        unmounted_file = ident.memory_entry("unmounted_freq_key", scope="scoped")["file"]
        for i in range(2):
            ident.record_memory_use([unmounted_file], via="recall", now=now_ts - (2 - i) * MEMORY_USE_THROTTLE)
        # Also record >=2 recalls on mounted `active_ok_key` -> MUST NOT appear in frequent_unmounted!
        for i in range(2):
            ident.record_memory_use([fresh_ok_file], via="recall", now=now_ts + (i + 1) * MEMORY_USE_THROTTLE)

        ledger = life.tree_memory_ledger(MAIN, now=now_ts)
        self.assertEqual({r["ref"] for r in ledger["dangling"]}, {"ghost_missing_key"})
        self.assertEqual({r["ref"] for r in ledger["pointing_to_archived"]}, {"arch_priority_key"})
        never_nodes = {r["node"] for r in ledger["never_triggered"]}
        self.assertIn("node_never_used", never_nodes)
        self.assertNotIn("node_triggered", never_nodes)
        hot_stale_keys = {r["key"] for r in ledger["hot_stale"]}
        self.assertEqual(hot_stale_keys, {"old_hot_key"})
        self.assertNotIn("active_ok_key", hot_stale_keys)
        freq_unmounted_keys = {r["key"] for r in ledger["frequent_unmounted"]}
        self.assertEqual(freq_unmounted_keys, {"unmounted_freq_key"})
        self.assertNotIn("active_ok_key", freq_unmounted_keys)
        self.assertEqual(ledger["counts"]["dangling"], 1)
        self.assertEqual(ledger["counts"]["pointing_to_archived"], 1)
        self.assertEqual(ledger["counts"]["hot_stale"], 1)
        self.assertEqual(ledger["counts"]["frequent_unmounted"], 1)

        # L4 privacy boundary: shared room gets redacted empty ledger, and state_snapshot omits ledger!
        room_chat = "place-commons-room-agent"
        life.chats.ensure(room_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")
        shared_ledger = life.tree_memory_ledger(room_chat, now=now_ts)
        self.assertTrue(shared_ledger.get("redacted"))
        for k in ("dangling", "pointing_to_archived", "never_triggered", "hot_stale", "frequent_unmounted"):
            self.assertEqual(shared_ledger[k], [])
            self.assertEqual(shared_ledger["counts"][k], 0)

        priv_snap = life.state_snapshot(MAIN)
        self.assertIn("tree_memory_ledger", priv_snap)
        self.assertEqual({r["ref"] for r in priv_snap["tree_memory_ledger"]["dangling"]}, {"ghost_missing_key"})
        shared_snap = life.state_snapshot(room_chat)
        self.assertNotIn("tree_memory_ledger", shared_snap)

        # tree_audit() & dream() integration (both direct return & ACP quiet-dream job data).
        audit = life.tree_audit(MAIN)
        self.assertIn("memory_ledger", audit)
        self.assertEqual({r["key"] for r in audit["memory_ledger"]["frequent_unmounted"]}, {"unmounted_freq_key"})

        dream_res = life.learning.dream()
        self.assertIn("tree_memory_ledger", dream_res)
        self.assertEqual({r["key"] for r in dream_res["tree_memory_ledger"]["hot_stale"]}, {"old_hot_key"})

        # Verify submit_quiet_dream carries bounded tree_memory_ledger cleanly on MAINTENANCE
        # (decoupled from MAIN so foreground MAIN queue stays empty).
        from harness_agent.places.chats import MAINTENANCE

        self.assertTrue(life.submit_quiet_dream(tree_memory_ledger=ledger))
        self.assertEqual([j for j in life.queues.get(MAIN, ()) if j.data.get("dream_only")], [])
        queued = [j for j in life.queues.get(MAINTENANCE, ()) if j.data.get("dream_only")]
        self.assertTrue(queued)
        self.assertEqual(
            {r["key"] for r in queued[-1].data["tree_memory_ledger"]["frequent_unmounted"]},
            {"unmounted_freq_key"},
        )

    # ── 5. On-demand SQLite FTS5 search, CJK, BM25, L4 privacy, fallback & Windows teardown ──

    def test_05_on_demand_sqlite_fts5_search_cjk_bm25_l4_fallback_and_windows_teardown(self):
        # Use a dedicated TemporaryDirectory WITHOUT ignore_cleanup_errors to strictly prove
        # zero lingering SQLite file locks (`WinError 32`) on Windows teardown!
        with tempfile.TemporaryDirectory() as clean_dir:
            ident = Identity("p2-fts5", root=clean_dir)
            fts_path = ident.directory / "memory" / ".fts.sqlite"

            # (a) Lazy build: writes alone MUST NOT create `.fts.sqlite`.
            ident.remember(
                "db_pool_focused",
                "PostgreSQL connection pool tuning: connection pool size, connection pool idle timeout, connection pool health.",
                source=MAIN,
                scope="scoped",
                now=1000.0,
            )
            ident.remember(
                "general_ops_doc",
                ("Miscellaneous server runbook notes about DNS, TLS, backups, alerts, and metrics. " * 10)
                + "Mentioned connection pool once at the very end.",
                source=MAIN,
                scope="scoped",
                now=2000.0,  # newer timestamp so BM25 (not recency) must decide rank!
            )
            ident.remember(
                "deploy_playbook",
                "Zero-downtime deployment checklist for production releases.",
                source=MAIN,
                scope="scoped",
                now=1500.0,
            )
            ident.remember(
                "reimburse_cn",
                "差旅报销发票流程：请在周五前提交电子发票与行程单。",
                source=MAIN,
                scope="scoped",
                now=1600.0,
            )
            ident.remember(
                "gbt_arch_cn",
                "生长行为树指针架构支持无界黑板与按需全文检索。",
                source=MAIN,
                scope="scoped",
                now=1700.0,
            )
            # L4 private + sealed entries
            ident.remember(
                "secret_vault_key",
                "PRIVATE_BODY_SECRET_888",
                source=MAIN,
                scope="scoped",
                visibility="private",
                sealed_payload="ULTRA_SECRET_XYZ_999",
                now=1800.0,
            )
            ident.remember(
                "secret_with_outline",
                "PRIVATE_INNER_NOTE_777",
                source=MAIN,
                scope="scoped",
                visibility="private",
                outline="Public deployment summary alpha",
                sealed_payload="SEALED_TOKEN_ABC_555",
                now=1850.0,
            )

            self.assertFalse(fts_path.exists(), ".fts.sqlite must be built lazily on search, never on write")

            # (b) First search lazily creates `.fts.sqlite` and ranks dense BM25 match first!
            hits_bm25 = ident.recall("connection pool", chat=MAIN, private=True)
            self.assertTrue(fts_path.is_file(), ".fts.sqlite must exist after FTS5 search")
            self.assertGreaterEqual(len(hits_bm25), 2)
            self.assertEqual(
                hits_bm25[0]["key"],
                "db_pool_focused",
                f"BM25 should rank dense match ahead of newer noisy doc: {[(h['key'], h['score']) for h in hits_bm25]}",
            )

            # Prefix match via FTS5 ("deploy" -> "deployment")
            hits_prefix = ident.recall("deploy", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "deploy_playbook" for h in hits_prefix))

            # Special FTS5 operator syntax characters must never raise sqlite3.OperationalError.
            _ = ident.recall('foo-bar:baz (NOT OR "unbalanced)', chat=MAIN, private=True)

            # (c) Exact CJK substring recall (2-char unspaced CJK & multi-char Chinese phrases).
            hits_cjk_2 = ident.recall("发票", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "reimburse_cn" for h in hits_cjk_2))
            hits_cjk_long = ident.recall("生长行为树", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "gbt_arch_cn" for h in hits_cjk_long))

            # (d) L4 zero-leakage: `.fts.sqlite` bytes MUST contain ZERO sealed_payload OR private body text!
            raw_db_bytes = fts_path.read_bytes()
            for forbidden in (
                b"ULTRA_SECRET_XYZ_999",
                b"PRIVATE_BODY_SECRET_888",
                b"SEALED_TOKEN_ABC_555",
                b"PRIVATE_INNER_NOTE_777",
                b"secret_vault_key",
            ):
                self.assertNotIn(forbidden, raw_db_bytes, f"L4 violation: {forbidden!r} leaked into .fts.sqlite!")

            # Shared-room search: ZERO private hits, ZERO sealed_payload reads, public outline still searchable!
            with sealed_payload_read_probe() as probe:
                self.assertEqual(ident.recall("ULTRA_SECRET_XYZ_999", chat="room-a", place="commons", private=False), [])
                self.assertEqual(ident.recall("PRIVATE_BODY_SECRET_888", chat="room-a", place="commons", private=False), [])
                self.assertEqual(ident.recall("PRIVATE_INNER_NOTE_777", chat="room-a", place="commons", private=False), [])
                pub_outline_hits = ident.recall("Public deployment summary alpha", chat="room-a", place="commons", private=False)
                self.assertGreaterEqual(len(pub_outline_hits), 1)
                self.assertEqual(pub_outline_hits[0]["key"], "secret_with_outline")
                self.assertEqual(pub_outline_hits[0]["text"], "Public deployment summary alpha")
                self.assertNotIn("sealed_payload", pub_outline_hits[0])
                self.assertTrue(all(h["key"] != "secret_vault_key" for h in pub_outline_hits))
            self.assertEqual(probe.count, 0, "shared-room recall must never read sealed_payload")

            # Private-chat recall STILL finds private & sealed entries seamlessly!
            priv_sealed_hits = ident.recall("ULTRA_SECRET_XYZ_999", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "secret_vault_key" for h in priv_sealed_hits))

            # (e) Incremental sync after remember, move_memory, and delete_memory_file!
            ident.remember(
                "new_inc_key", "Incremental FTS sync verification token. 同步校验", source=MAIN, scope="scoped"
            )
            self.assertTrue(any(h["key"] == "new_inc_key" for h in ident.recall("verification token", chat=MAIN, private=True)))
            ident.move_memory("new_inc_key", from_scope="scoped", to_scope="global")
            moved_hits = ident.recall("verification token", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "new_inc_key" and h["scope"] == "global" for h in moved_hits))
            moved_row = ident.memory_entry("new_inc_key", scope="global")
            self.assertIsNotNone(moved_row)
            with closing(sqlite3.connect(fts_path)) as conn:
                match_cjk = "SELECT file_key FROM fts_cjk_index WHERE fts_cjk_index MATCH '同步'"
                self.assertEqual(conn.execute(match_cjk).fetchall(), [(f"core:{moved_row['file']}",)])
            ident.delete_memory_file(moved_row["file"])
            self.assertEqual(ident.recall("verification token", chat=MAIN, private=True), [])
            with closing(sqlite3.connect(fts_path)) as conn:
                self.assertEqual(conn.execute(match_cjk).fetchall(), [])

            # (f) Self-healing on corrupt `.fts.sqlite`
            fts_path.write_bytes(b"NOT A VALID SQLITE DATABASE FILE AT ALL!!!")
            healed_hits = ident.recall("生长行为树", chat=MAIN, private=True)
            self.assertTrue(any(h["key"] == "gbt_arch_cn" for h in healed_hits))

            # (g) Graceful automatic fallback when SQLite FTS5 is unavailable.
            with mock.patch.object(state_mod, "_sqlite_fts5_available", return_value=False):
                fb_hits = ident.recall("发票", chat=MAIN, private=True)
                self.assertTrue(any(h["key"] == "reimburse_cn" for h in fb_hits))
        # Exiting `with tempfile.TemporaryDirectory()` without `ignore_cleanup_errors` proves
        # zero open SQLite handles (`WinError 32`) on Windows!

    def test_cjk_bm25_ranks_dense_match_above_newer_weak_match(self):
        ident = Identity("p2-cjk-ranking", root=self.root)
        ident.remember("focused", "报销发票。" * 4, source=MAIN, scope="scoped", now=1000.0)
        ident.remember("weak", "报销发票。" + "通用办公指南。" * 20, source=MAIN, scope="scoped", now=2000.0)
        for index in range(3):
            ident.remember(f"unrelated_{index}", "办公指南", source=MAIN, scope="scoped")

        hits = ident.recall("报销发票", chat=MAIN)
        self.assertEqual([hit["key"] for hit in hits], ["focused", "weak"])
        self.assertGreater(hits[0]["score"], hits[1]["score"])

    def test_cjk_fts_ranks_single_char_bigram_and_late_phrase_term(self):
        ident = Identity("p2-cjk-terms", root=self.root)
        for key, body in (
            ("option", "选项：票。"),
            ("invoice", "提交电子发票"),
            ("workflow", "审批流程说明"),
            ("japanese", "日本語の手順"),
            ("korean", "한국어 안내"),
        ):
            ident.remember(key, body, source=MAIN, scope="scoped")

        for query, expected in (
            ("票", "option"),
            ("发票", "invoice"),
            ("请查找差旅报销电子发票提交审核归档流程", "workflow"),
            ("日本語版", "japanese"),
            ("한국어판", "korean"),
        ):
            with self.subTest(query=query), mock.patch.object(
                ident, "_score_and_format_recall_hit", wraps=ident._score_and_format_recall_hit
            ) as score:
                self.assertIn(expected, {hit["key"] for hit in ident.recall(query, chat=MAIN)})
                ranks = {call.args[0]["key"]: call.kwargs["bm25_raw"] for call in score.call_args_list}
                self.assertGreater(ranks[expected], 0.0)

    def test_mixed_query_accumulates_bm25_from_both_indexes(self):
        ident = Identity("p2-mixed-ranking", root=self.root)
        ident.remember("both", "Ghost Bot：暗色主题", source=MAIN, scope="scoped")
        ident.remember("english", "Ghost Bot setup details", source=MAIN, scope="scoped")
        ident.remember("chinese", "暗色主题", source=MAIN, scope="scoped")

        with mock.patch.object(ident, "_score_and_format_recall_hit", wraps=ident._score_and_format_recall_hit) as score:
            hits = ident.recall("Ghost Bot 暗色主题", chat=MAIN)

        self.assertEqual(hits[0]["key"], "both")
        self.assertEqual({hit["key"] for hit in hits}, {"both", "english", "chinese"})
        ranks = {call.args[0]["key"]: call.kwargs["bm25_raw"] for call in score.call_args_list}
        self.assertGreater(ranks["chinese"], 0.0)
        self.assertGreater(ranks["both"], max(ranks["english"], ranks["chinese"]))

    def test_fts_v1_upgrade_rebuilds_existing_documents(self):
        ident = Identity("p2-fts-migration", root=self.root)
        ident.remember("workflow", "发票审批流程", source=MAIN, scope="scoped")
        (entry,) = ident.load_memory_index()["entries"].values()
        file_key = f"core:{entry['file']}"
        fts_path = ident.directory / "memory" / ".fts.sqlite"
        with closing(sqlite3.connect(fts_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE fts_meta (k TEXT PRIMARY KEY, v TEXT);
                INSERT INTO fts_meta VALUES ('schema', '1');
                CREATE TABLE fts_docs (file_key TEXT PRIMARY KEY, tier TEXT NOT NULL, filename TEXT NOT NULL,
                    key TEXT NOT NULL, key_cf TEXT NOT NULL, body_cf TEXT NOT NULL, mtime REAL NOT NULL, updated REAL NOT NULL);
                CREATE VIRTUAL TABLE fts_index USING fts5(
                    file_key UNINDEXED, key, body, tokenize='unicode61 remove_diacritics 2');
                INSERT INTO fts_index VALUES ('orphan', 'legacy', 'stale');
            """)
            conn.execute(
                "INSERT INTO fts_docs VALUES (?, 'core', ?, 'workflow', 'workflow', 'stale', ?, ?)",
                (file_key, entry["file"], entry["mtime"], entry["updated"]),
            )

        self.assertEqual([hit["key"] for hit in ident.recall("发票 报销", chat=MAIN)], ["workflow"])
        with closing(sqlite3.connect(fts_path)) as conn:
            self.assertEqual(conn.execute("SELECT v FROM fts_meta WHERE k = 'schema'").fetchone(), ("2",))
            self.assertEqual(conn.execute("SELECT body_cf FROM fts_docs").fetchall(), [("发票审批流程",)])
            self.assertEqual(conn.execute("SELECT file_key FROM fts_index").fetchall(), [(file_key,)])
            self.assertEqual(
                conn.execute("SELECT file_key FROM fts_cjk_index WHERE fts_cjk_index MATCH '发票'").fetchall(),
                [(file_key,)],
            )

    def test_cjk_private_and_sealed_entries_without_outline_never_reach_fts(self):
        ident = Identity("p2-cjk-privacy", root=self.root)
        ident.remember("密钥凭证", "隐藏笔记", source=MAIN, scope="scoped", visibility="private")
        ident.remember("内部备忘", "保密材料", source=MAIN, scope="scoped", sealed_payload="机密口令")
        ident.archive_memory("内部备忘", scope="scoped")

        self.assertEqual(ident.recall("机密口令", chat="room-a", place="commons", private=False), [])
        self.assertEqual([hit["key"] for hit in ident.recall("机密口令", chat=MAIN)], ["内部备忘"])
        fts_path = ident.directory / "memory" / ".fts.sqlite"
        with closing(sqlite3.connect(fts_path)) as conn:
            for table in ("fts_docs", "fts_index", "fts_cjk_index"):
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,))

        raw_db = fts_path.read_bytes()
        for fragment in ("密钥", "隐藏", "内部", "保密", "机密"):
            self.assertNotIn(fragment.encode(), raw_db)


if __name__ == "__main__":
    unittest.main()
