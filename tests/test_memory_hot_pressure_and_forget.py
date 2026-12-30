"""Regression & contract tests for hot-view pressure transparency, explicit forget not-found,
and private-only cross-chat memory management (forget & move).

Covers the 3 root causes reported on main @ 0132918b:
1. `hot_worst_view` recorded in `.state.json` / `memory_state_stats()`, surfaced in private
   `Session.remember()` and quiet dreaming payloads (prioritizing hottest view entries), and
   strictly omitted in shared rooms (L4 zero cross-chat leakage).
2. Explicit `forget` not-found: missing key or wrong chat/scope returns
   `{ok: False, deleted: False, not_found: True, error: ...}` with ZERO revision bump and
   ZERO file mutation (and private-only canonical address hints; zero leakage in shared rooms).
3. Private-only cross-chat `forget` and `remember(op="move")` via explicit `chat=`/`from_chat=`
   and canonical `"chat:<chat_id>:<key>"` addresses (with atomic BT pointer rebinding), dropping
   `hot_memory_ratio` below 0.75 to stop dreaming loops; hard-refused (`AuthorityRefusalError` /
   `WorkerPolicyError`) in shared rooms and workers without existence leakage.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import _LIFE_TOOL_METADATA
from harness_agent.memory.state import (
    AuthorityRefusalError,
    HOT_GLOBAL_CHARS,
    HOT_MEMORY_CHARS,
    Identity,
    compute_hot_view_pressure,
    compute_hot_view_pressure_detail,
)
from harness_agent.runtime.worker import WorkerPolicyError
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES, HostToolServer


class _FakeModel:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="ok", usage=dict(USAGE))


class MemoryHotPressureAndForgetTests(unittest.TestCase):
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

    def _make_life(self, name: str = "hot-forget-agent"):
        ident = Identity(name)
        life = Life(ident, model=lambda *a, **k: _FakeModel(), orient_on_start=False)
        life.identity.set_setting("proactive", "on")
        self._closables.append(life)
        return ident, life

    def _make_worker_session(self, ident: Identity, life: Life):
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="full")
        spawned = life.chat_action(
            MAIN,
            {
                "op": "open",
                "relation": "worker",
                "title": "Readonly Audit Worker",
                "mode": "plan",
            },
        )
        self.assertTrue(spawned.get("ok"), spawned)
        return life._session(spawned["chat"])

    # ── 1. hot_worst_view accuracy, private transparency, dreaming payload, & L4 confinement ──

    def test_01_hot_worst_view_transparency_and_shared_room_confinement(self):
        ident, life = self._make_life("hot-view-l4")
        life.levels[MAIN] = "owner"
        lounge_chat = "place-commons-room-lounge"
        agent_chat = "place-commons-room-agent"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        life.chats.ensure(agent_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")

        # Seed global hot (~1,800 chars) + #lounge chat hot (~6,450 chars -> worst view 8,250+/8,000 >= 1.0).
        ident.remember("glob_core", "G" * 1750, source=MAIN, scope="global")
        for i in range(4):
            ident.remember(
                f"lounge_note_{i}",
                f"L{i}_" + ("x" * 1600),
                source=lounge_chat,
                scope="chat",
                chat=lounge_chat,
            )

        # Real runtime memory_context() for Commons room chats gets the 8,000-char place budget.
        lounge_ctx = ident.memory_context(chat=lounge_chat, place="commons", private=False)
        self.assertEqual(lounge_ctx["stats"]["hot_limit"], HOT_MEMORY_CHARS)

        # Backwards-compatible 3-tuple matches detail helper.
        active_rows = ident._all_entries(archived=False)
        hc, hl, gh = compute_hot_view_pressure(active_rows)
        detail = compute_hot_view_pressure_detail(active_rows)
        self.assertEqual((hc, hl, gh), (detail["hot_chars"], detail["hot_limit"], detail["global_hot_chars"]))
        self.assertEqual(detail["worst_view"]["kind"], "place")
        self.assertEqual(detail["worst_view"]["chat"], lounge_chat)
        self.assertEqual(detail["worst_view"]["place"], "commons")
        self.assertEqual(detail["worst_view"]["limit"], HOT_MEMORY_CHARS)
        self.assertGreaterEqual(detail["worst_view"]["ratio"], 0.95)
        self.assertGreater(detail["worst_view"]["chat_chars"], 6000)

        # `.state.json` / `memory_state_stats()` persists `hot_worst_view`.
        stats = ident.memory_state_stats()
        self.assertIsInstance(stats.get("hot_worst_view"), dict)
        self.assertEqual(stats["hot_worst_view"]["chat"], lounge_chat)
        self.assertEqual(stats["hot_worst_view"]["kind"], "place")
        self.assertEqual(stats["hot_worst_view"]["place"], "commons")

        # Private `main` writing a small global/scoped note gets `hot_worst_view` pointing to #lounge!
        main_sess = life._session(MAIN)
        res_main = main_sess.remember("small_fact", "concise fact", scope="global")
        self.assertIn("hot_worst_view", res_main)
        self.assertEqual(res_main["hot_worst_view"]["chat"], lounge_chat)
        self.assertEqual(res_main["hot_worst_view"]["kind"], "place")
        self.assertEqual(res_main["hot_worst_view"]["place"], "commons")
        self.assertGreaterEqual(res_main["hot_worst_view"]["ratio"], 0.75)

        # Shared room (#agent) writing a chat memory MUST NOT receive `hot_worst_view` or leak #lounge!
        agent_sess = life._session(agent_chat)
        res_shared = agent_sess.remember("agent_note", "note in #agent", scope="chat")
        self.assertNotIn("hot_worst_view", res_shared)
        self.assertNotIn(lounge_chat, json.dumps(res_shared, ensure_ascii=False))

    def test_02_quiet_dream_payload_includes_hot_worst_view_and_prioritizes_worst_chat(self):
        ident, life = self._make_life("dream-worst-view")
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")

        # Seed 45 small entries in other chats so naive `[:40]` could truncate #lounge entries.
        for i in range(45):
            other_chat = f"chat-other-{i:02d}"
            ident.remember(f"tiny_{i:02d}", "ok", source=other_chat, scope="chat", chat=other_chat)
        # Seed #lounge entries (distinct bodies so Phase 2 exact-dedup retains all 4) driving peak hot pressure >= 0.75 of 8,000.
        for i in range(4):
            ident.remember(
                f"lounge_heavy_{i}",
                f"heavy_entry_{i}_" + (chr(ord("A") + i) * 1700),
                source=lounge_chat,
                scope="chat",
                chat=lounge_chat,
            )

        captured: list[dict] = []

        def _fake_submit_quiet_dream(**kwargs):
            captured.append(kwargs)
            return True

        life.learning._uses_acp_backend = lambda: True  # type: ignore[method-assign]
        life.submit_quiet_dream = _fake_submit_quiet_dream  # type: ignore[method-assign]
        life.learning.dream()

        self.assertEqual(len(captured), 1)
        payload = captured[0]
        self.assertIsInstance(payload.get("hot_worst_view"), dict)
        self.assertEqual(payload["hot_worst_view"]["kind"], "place")
        self.assertEqual(payload["hot_worst_view"]["place"], "commons")
        self.assertEqual(payload["hot_worst_view"]["chat"], lounge_chat)
        self.assertEqual(payload["hot_worst_view"]["limit"], HOT_MEMORY_CHARS)
        self.assertGreaterEqual(payload["hot_worst_view"]["ratio"], 0.75)
        hot_keys = {row["key"] for row in payload["hot_memories"]}
        for i in range(4):
            self.assertIn(f"lounge_heavy_{i}", hot_keys, "hottest chat entries must be prioritized in dream payload")

    # ── 2. Explicit forget not-found (NO silent success & NO revision bump on miss) ──

    def test_03_forget_not_found_returns_explicit_error_without_revision_bump(self):
        ident, life = self._make_life("forget-not-found")
        life.levels[MAIN] = "owner"
        lounge_chat = "place-commons-room-lounge"
        agent_chat = "place-commons-room-agent"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        life.chats.ensure(agent_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")

        ident.remember("lounge_only", "Chat memory in lounge", source=lounge_chat, scope="chat", chat=lounge_chat)
        ident.remember("main_chat_only", "Chat memory in main", source=MAIN, scope="chat", chat=MAIN)
        rev_before = ident.memory_revision()

        main_sess = life._session(MAIN)

        # (a) Missing key -> explicit not_found, revision UNCHANGED!
        miss = main_sess.forget("totally_missing_key")
        self.assertFalse(miss["ok"])
        self.assertFalse(miss["deleted"])
        self.assertTrue(miss["not_found"])
        self.assertIn("not found", miss["error"].lower())
        self.assertEqual(miss["revision"], rev_before)
        self.assertEqual(ident.memory_revision(), rev_before)

        # (b) Wrong chat scope (`scope="chat"` from main targeting #lounge's key) -> NOT found,
        #     file untouched, revision UNCHANGED, private error hints canonical address!
        wrong_chat = main_sess.forget("lounge_only", scope="chat")
        self.assertFalse(wrong_chat["ok"])
        self.assertFalse(wrong_chat["deleted"])
        self.assertTrue(wrong_chat["not_found"])
        self.assertEqual(wrong_chat["revision"], rev_before)
        self.assertEqual(ident.memory_revision(), rev_before)
        self.assertIn(f"chat:{lounge_chat}:lounge_only", wrong_chat["error"])
        self.assertIsNotNone(ident.recall_entry(f"chat:{lounge_chat}:lounge_only", chat=MAIN, private=True))

        # (c) Explicit `scope="global"` MUST NOT fall through and delete `chat:main:main_chat_only`!
        wrong_scope = main_sess.forget("main_chat_only", scope="global")
        self.assertFalse(wrong_scope["ok"])
        self.assertFalse(wrong_scope["deleted"])
        self.assertTrue(wrong_scope["not_found"])
        self.assertEqual(ident.memory_revision(), rev_before)
        self.assertIsNotNone(ident.recall_entry(f"chat:{MAIN}:main_chat_only", chat=MAIN, private=True))

        # (d) Shared room (#agent) calling `forget("lounge_only", scope="chat")` -> NOT found,
        #     revision UNCHANGED, and ZERO leakage of `lounge_chat` in the error string!
        agent_sess = life._session(agent_chat)
        shared_miss = agent_sess.forget("lounge_only", scope="chat")
        self.assertFalse(shared_miss["ok"])
        self.assertFalse(shared_miss["deleted"])
        self.assertTrue(shared_miss["not_found"])
        self.assertEqual(ident.memory_revision(), rev_before)
        self.assertNotIn(lounge_chat, shared_miss["error"])

    # ── 3. Private-only cross-chat forget & move (breaks dreaming loop + rebinds BT pointers) ──

    def test_04_private_cross_chat_forget_and_move_drops_hot_pressure_below_threshold(self):
        ident, life = self._make_life("cross-chat-manage")
        life.levels[MAIN] = "owner"
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")

        # Seed #lounge with 5 large chat-scoped memories (~6,600 chars) + global (~1,000 chars) -> ratio ~0.95 of 8,000.
        ident.remember("glob_base", "B" * 950, source=MAIN, scope="global")
        for i in range(1, 6):
            ident.remember(
                f"lounge_k{i}",
                f"body_{i}_" + ("Z" * 1300),
                source=lounge_chat,
                scope="chat",
                chat=lounge_chat,
            )

        # Mount `chat:<lounge>:lounge_k5` on a BT node so we verify atomic pointer rebinding on cross-chat move!
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_lounge_k5",
            "parent": "root",
            "kind": "leaf",
            "when": {"action": "lounge_act"},
            "do": {"inject": {"memory": [f"chat:{lounge_chat}:lounge_k5"]}},
        })

        facts_before = life.learning.blackboard_facts(1000.0)
        self.assertGreaterEqual(facts_before["hot_memory_ratio"], 0.75)

        main_sess = life._session(MAIN)

        # Attempting move without from_chat/canonical key gives helpful private canonical hint.
        with self.assertRaises(ValueError) as ctx:
            main_sess.remember(op="move", key="lounge_k4", scope="scoped")
        self.assertIn(f"chat:{lounge_chat}:lounge_k4", str(ctx.exception))

        # (a) Cross-chat forget via explicit `scope="chat", chat=...`
        r1 = main_sess.forget("lounge_k1", scope="chat", chat=lounge_chat)
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["deleted"])
        self.assertEqual(r1["address"], f"chat:{lounge_chat}:lounge_k1")
        self.assertIsNone(ident.recall_entry(f"chat:{lounge_chat}:lounge_k1", chat=MAIN, private=True))

        # (b) Cross-chat forget via `chat=...` alone (implies scope="chat")
        r2 = main_sess.forget("lounge_k2", chat=lounge_chat)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["deleted"])
        self.assertIsNone(ident.recall_entry(f"chat:{lounge_chat}:lounge_k2", chat=MAIN, private=True))

        # (c) Cross-chat forget via canonical address `"chat:<chat_id>:<key>"`
        r3 = main_sess.forget(f"chat:{lounge_chat}:lounge_k3")
        self.assertTrue(r3["ok"])
        self.assertTrue(r3["deleted"])
        self.assertIsNone(ident.recall_entry(f"chat:{lounge_chat}:lounge_k3", chat=MAIN, private=True))

        # (d) Cross-chat move via explicit `from_scope="chat", from_chat=...` -> `scoped`
        m4 = main_sess.remember(
            op="move",
            key="lounge_k4",
            from_scope="chat",
            from_chat=lounge_chat,
            scope="scoped",
        )
        self.assertTrue(m4["ok"])
        self.assertTrue(m4["moved"])
        self.assertEqual(m4["old_address"], f"chat:{lounge_chat}:lounge_k4")
        self.assertEqual(m4["new_address"], "scoped:lounge_k4")
        self.assertIsNone(ident.recall_entry(f"chat:{lounge_chat}:lounge_k4", chat=MAIN, private=True))
        self.assertIsNotNone(ident.recall_entry("scoped:lounge_k4", chat=MAIN, private=True))

        # (e) Cross-chat move via canonical address `"chat:<chat_id>:<key>"` -> `scoped` + atomic BT pointer rewrite!
        m5 = main_sess.remember(
            op="move",
            key=f"chat:{lounge_chat}:lounge_k5",
            scope="scoped",
        )
        self.assertTrue(m5["ok"])
        self.assertTrue(m5["moved"])
        self.assertEqual(m5["old_address"], f"chat:{lounge_chat}:lounge_k5")
        self.assertEqual(m5["new_address"], "scoped:lounge_k5")
        self.assertTrue(
            any(n["node"] == "ctx_lounge_k5" and n["to_address"] == "scoped:lounge_k5" for n in m5.get("rewritten_bt_nodes") or ()),
            f"expected BT pointer rewrite for ctx_lounge_k5, got {m5}",
        )
        asm = life.assemble_context(MAIN, {"name": "lounge_act", "verb": "lounge_act"})
        self.assertIn("body_5_", asm["rendered"])

        # Hot pressure is now well below 0.75 (only ~970 chars global remaining -> ratio < 0.30)!
        facts_after = life.learning.blackboard_facts(1000.0)
        self.assertLess(facts_after["hot_memory_ratio"], 0.35)
        self.assertEqual(ident.memory_state_stats()["hot_worst_view"]["kind"], "global")

    # ── 4. L4 Hard Boundary: shared rooms & workers refused fail-closed with zero existence oracle ──

    def test_05_shared_room_and_worker_cross_chat_forget_and_move_hard_refused(self):
        ident, life = self._make_life("l4-cross-chat-guard")
        lounge_chat = "place-commons-room-lounge"
        agent_chat = "place-commons-room-agent"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
        life.chats.ensure(agent_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")

        ident.remember("secret_lounge_note", "Sensitive lounge text", source=lounge_chat, scope="chat", chat=lounge_chat)
        ident.remember("main_chat_secret", "Private main chat text", source=MAIN, scope="chat", chat=MAIN)
        rev_before = ident.memory_revision()

        agent_sess = life._session(agent_chat)

        # Shared room (#agent) attempting cross-chat forget/move for EXISTING and NON-EXISTING keys
        # MUST raise AuthorityRefusalError identically (zero existence oracle!).
        for target_chat, target_key in (
            (lounge_chat, "secret_lounge_note"),
            (lounge_chat, "does_not_exist_xyz"),
            (MAIN, "main_chat_secret"),
            (MAIN, "does_not_exist_abc"),
        ):
            with self.assertRaises(AuthorityRefusalError) as e_f1:
                agent_sess.forget(target_key, scope="chat", chat=target_chat)
            with self.assertRaises(AuthorityRefusalError) as e_f2:
                agent_sess.forget(f"chat:{target_chat}:{target_key}")
            with self.assertRaises(AuthorityRefusalError) as e_m1:
                agent_sess.remember(op="move", key=target_key, from_scope="chat", from_chat=target_chat, scope="scoped")
            with self.assertRaises(AuthorityRefusalError) as e_m2:
                agent_sess.remember(op="move", key=f"chat:{target_chat}:{target_key}", scope="scoped")
            # Error text must be identical regardless of whether the target key exists.
            self.assertNotIn(target_key, str(e_f1.exception))
            self.assertNotIn(target_key, str(e_f2.exception))
            self.assertNotIn(target_key, str(e_m1.exception))
            self.assertNotIn(target_key, str(e_m2.exception))

        # Worker session hard-refused with WorkerPolicyError on both forget and move.
        wsess = self._make_worker_session(ident, life)
        with self.assertRaises(WorkerPolicyError):
            wsess.forget("secret_lounge_note", scope="chat", chat=lounge_chat)
        with self.assertRaises(WorkerPolicyError):
            wsess.forget(f"chat:{lounge_chat}:secret_lounge_note")
        with self.assertRaises(WorkerPolicyError):
            wsess.remember(op="move", key=f"chat:{lounge_chat}:secret_lounge_note", scope="scoped")

        # Revision and target entries completely untouched.
        self.assertEqual(ident.memory_revision(), rev_before)
        self.assertIsNotNone(ident.recall_entry(f"chat:{lounge_chat}:secret_lounge_note", chat=MAIN, private=True))
        self.assertIsNotNone(ident.recall_entry(f"chat:{MAIN}:main_chat_secret", chat=MAIN, private=True))

    # ── 5. MCP Tool Schema Contract (<= 1450 B, additionalProperties=False, new params exposed) ──

    def test_06_mcp_tool_schemas_expose_cross_chat_params_within_1450b(self):
        ident, life = self._make_life("mcp-schema-cap")
        sess = life._session(MAIN)
        srv = HostToolServer(sess._host_tools(), max_tool_schema_bytes=None)
        descs = {d["name"]: d for d in srv.list_descriptors()}

        for tool_name in ("life__remember", "life__forget", "life__recall"):
            self.assertIn(tool_name, descs)
            desc = descs[tool_name]
            self.assertFalse(desc["inputSchema"].get("additionalProperties", True))
            sz = len(json.dumps(desc, ensure_ascii=False).encode("utf-8"))
            self.assertLessEqual(sz, DEFAULT_MAX_TOOL_SCHEMA_BYTES, f"{tool_name} exceeded 1450 B ({sz} B)")

        self.assertIn("from_chat", descs["life__remember"]["inputSchema"]["properties"])
        self.assertIn("chat", descs["life__forget"]["inputSchema"]["properties"])
        self.assertIn("from_chat", _LIFE_TOOL_METADATA["remember"][1]["properties"])
        self.assertIn("chat", _LIFE_TOOL_METADATA["forget"][1]["properties"])

    # ── 6. hot_worst_view 4k vs 8k budget parity with memory_context() ──

    def test_07_hot_worst_view_matches_memory_context_4k_vs_8k_budgets(self):
        ident, life = self._make_life("hot-budget-parity")
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")

        # Opus live-test scenario: global ~3,900 chars + #lounge ~3,000 chars = ~6,900 chars.
        # In runtime memory_context(), #lounge has place="commons" -> 8,000 budget (86.25%, zero overflow).
        ident.remember("glob_1", "G" * 1920, source=MAIN, scope="global")
        ident.remember("glob_2", "H" * 1920, source=MAIN, scope="global")
        ident.remember("lounge_1", "L" * 1470, source=lounge_chat, scope="chat", chat=lounge_chat)
        ident.remember("lounge_2", "M" * 1470, source=lounge_chat, scope="chat", chat=lounge_chat)

        lounge_ctx = ident.memory_context(chat=lounge_chat, place="commons", private=False)
        self.assertEqual(lounge_ctx["stats"]["hot_limit"], HOT_MEMORY_CHARS)
        self.assertEqual(lounge_ctx.get("evicted_keys") or [], [])

        detail = compute_hot_view_pressure_detail(ident._all_entries(archived=False))
        # Worst view MUST be global (~3872/4000 = ~0.968), NOT a phantom #lounge 6846/4000 = 1.71!
        self.assertEqual(detail["worst_view"]["kind"], "global")
        self.assertIsNone(detail["worst_view"]["chat"])
        self.assertIsNone(detail["worst_view"]["place"])
        self.assertEqual(detail["worst_view"]["limit"], HOT_GLOBAL_CHARS)
        self.assertLess(detail["worst_view"]["ratio"], 1.0)
        self.assertGreater(detail["worst_view"]["ratio"], 0.90)

        # When #lounge grows past 8,000 combined (~8,400 chars), worst_view truthfully switches to #lounge (8,000 limit).
        ident.remember("lounge_3", "N" * 1550, source=lounge_chat, scope="chat", chat=lounge_chat)
        detail_over = compute_hot_view_pressure_detail(ident._all_entries(archived=False))
        self.assertEqual(detail_over["worst_view"]["kind"], "place")
        self.assertEqual(detail_over["worst_view"]["chat"], lounge_chat)
        self.assertEqual(detail_over["worst_view"]["place"], "commons")
        self.assertEqual(detail_over["worst_view"]["limit"], HOT_MEMORY_CHARS)
        self.assertGreater(detail_over["worst_view"]["ratio"], 1.0)

        # Contrast: an unattached no-place chat (`chat="chat-unattached"`, place=None) gets 4,000 budget.
        ident2, _life2 = self._make_life("hot-budget-noplace")
        unattached = "chat-unattached"
        ident2.remember("glob_small", "A" * 1680, source=MAIN, scope="global")
        ident2.remember("unatt_1", "U" * 1240, source=unattached, scope="chat", chat=unattached)
        ident2.remember("unatt_2", "V" * 1240, source=unattached, scope="chat", chat=unattached)
        ctx_unatt = ident2.memory_context(chat=unattached, place=None, private=True)
        self.assertEqual(ctx_unatt["stats"]["hot_limit"], HOT_GLOBAL_CHARS)
        detail_unatt = compute_hot_view_pressure_detail(ident2._all_entries(archived=False))
        self.assertEqual(detail_unatt["worst_view"]["kind"], "chat")
        self.assertEqual(detail_unatt["worst_view"]["chat"], unattached)
        self.assertIsNone(detail_unatt["worst_view"]["place"])
        self.assertEqual(detail_unatt["worst_view"]["limit"], HOT_GLOBAL_CHARS)
        self.assertGreater(detail_unatt["worst_view"]["ratio"], 1.0)

    # ── 7. move_memory() & promote_proposed_memory() preserve legacy recorded_at ──

    def test_08_move_and_promote_memory_preserve_legacy_recorded_at(self):
        ident, _life = self._make_life("legacy-recorded-at")
        mem_dir = ident.directory / "memory"
        mem_dir.mkdir(parents=True, exist_ok=True)

        # Legacy global entry: has `updated: 1700000123.5`, NO `provenance`, NO `recorded_at`.
        (mem_dir / "legacy_fact.md").write_text(
            "---\n"
            "key: legacy_fact\n"
            "scope: private\n"
            "visibility: shared\n"
            "source: main\n"
            "updated: 1700000123.5\n"
            "---\n"
            "Legacy remembered fact without recorded_at.\n",
            encoding="utf-8",
        )
        # Modern entry: has `provenance: own`, explicit `recorded_at: 1700000999.0`, newer `updated`.
        (mem_dir / "prov_fact.md").write_text(
            "---\n"
            "key: prov_fact\n"
            "scope: private\n"
            "visibility: shared\n"
            "provenance: own\n"
            "source: main\n"
            "recorded_at: 1700000999.0\n"
            "updated: 1700001500.0\n"
            "---\n"
            "Modern remembered fact with explicit recorded_at.\n",
            encoding="utf-8",
        )
        ident.self_heal_memory_index(reason="test_legacy_recorded_at")

        move_ts = 1796600000.0
        res_legacy = ident.move_memory("legacy_fact", from_scope="global", to_scope="scoped", now=move_ts)
        self.assertTrue(res_legacy["moved"])
        self.assertEqual(res_legacy["recorded_at"], 1700000123.5)
        recalled_legacy = ident.recall_entry("scoped:legacy_fact", chat=MAIN, private=True)
        self.assertIsNotNone(recalled_legacy)
        self.assertEqual(recalled_legacy["recorded_at"], 1700000123.5)
        self.assertEqual(recalled_legacy["updated"], move_ts)

        res_prov = ident.move_memory("prov_fact", from_scope="global", to_scope="scoped", now=move_ts)
        self.assertTrue(res_prov["moved"])
        self.assertEqual(res_prov["recorded_at"], 1700000999.0)
        recalled_prov = ident.recall_entry("scoped:prov_fact", chat=MAIN, private=True)
        self.assertIsNotNone(recalled_prov)
        self.assertEqual(recalled_prov["recorded_at"], 1700000999.0)
        self.assertEqual(recalled_prov["updated"], move_ts)

        # Also verify promote_proposed_memory() falls back to `updated` when proposed file omits `recorded_at`.
        prop_dir = mem_dir / "proposed"
        prop_dir.mkdir(parents=True, exist_ok=True)
        (prop_dir / "legacy_prop.md").write_text(
            "---\n"
            "key: legacy_prop\n"
            "scope: private\n"
            "visibility: shared\n"
            "status: proposed\n"
            "source: commons\n"
            "updated: 1700000456.25\n"
            "---\n"
            "Legacy proposed memory without recorded_at.\n",
            encoding="utf-8",
        )
        prom = ident.promote_proposed_memory("legacy_prop", approved_by="owner", now=move_ts)
        self.assertTrue(prom["promoted"])
        self.assertEqual(prom["recorded_at"], 1700000456.25)
        recalled_prom = ident.recall_entry("global:legacy_prop", chat=MAIN, private=True)
        self.assertIsNotNone(recalled_prom)
        self.assertEqual(recalled_prom["recorded_at"], 1700000456.25)


if __name__ == "__main__":
    unittest.main()
