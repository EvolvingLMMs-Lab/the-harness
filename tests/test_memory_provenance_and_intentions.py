"""Regression and contract tests for Module 3 (PR D1):
1. Per-key concurrent memory protection, 2,000-char limit with actual/limit error, and
   dreaming change receipt + `chat` scope coverage.
2. Memory <-> Behavior Tree bidirectional provenance SSOT across `assemble_context`
   (`[key | via node]`), `life__recall` (`why_loaded`, `mounted_by`), and App `/api/app/rules`.
3. Idempotent `life__intend(op="complete", id=...)` for auto-consumed one-shot intentions
   (including across restarts).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.memory.state import ENTRY_CHARS, Identity
from harness_app import host as app_host


class _FakeModel:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class TestMemoryProvenanceAndIntentions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self._lives: list[Life] = []

    def tearDown(self):
        for life in self._lives:
            try:
                life.close()
            except Exception:
                pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _make_life(self, name: str = "neon", *, clock=None) -> Life:
        life = Life(
            Identity(name),
            model=lambda *a, **k: _FakeModel(),
            orient_on_start=False,
            **(dict(clock=clock) if clock is not None else {}),
        )
        life.start()
        self._lives.append(life)
        return life

    def test_per_key_concurrency_and_2000_char_limit_with_actual_over_limit(self):
        self.assertEqual(ENTRY_CHARS, 2000)
        ident = Identity("neon")
        rev0 = ident.memory_revision()

        # Session A writes key_a; Session B writes unrelated key_b using stale rev0 -> succeeds!
        ident.remember("key_a", "alpha", source="s-a", expected=rev0)
        ident.remember("key_b", "beta", source="s-b", expected=rev0)
        entries = ident.memory()["entries"]
        self.assertEqual(entries["key_a"]["text"], "alpha")
        self.assertEqual(entries["key_b"]["text"], "beta")

        # Stale overwrite on the SAME key_a still conflicts and preserves alpha.
        with self.assertRaisesRegex(ValueError, "memory changed"):
            ident.remember("key_a", "stale", source="s-b", expected=rev0)
        self.assertEqual(ident.memory()["entries"]["key_a"]["text"], "alpha")

        # Stale archive on key_a also conflicts, while archiving unrelated key_c at its current rev works.
        with self.assertRaisesRegex(ValueError, "memory changed"):
            ident.archive_memory("key_a", expected=rev0)

        # 2,000-character body succeeds; 2,001-character body fails with explicit actual/limit.
        cur_rev = ident.memory_revision()
        ident.remember("exact_2000", "a" * 2000, source="s-a", expected=cur_rev)
        self.assertEqual(len(ident.memory()["entries"]["exact_2000"]["text"]), 2000)

        with self.assertRaisesRegex(ValueError, r"2001/2000"):
            ident.remember("too_long", "b" * 2001, source="s-a", expected=ident.memory_revision())

    def test_dreaming_covers_chat_scope_and_returns_structured_receipt(self):
        life = self._make_life("neon")
        ident = life.identity

        # Create chat-scope memories (including an exact duplicate + long chat entry).
        ident.remember("room_note_1", "Shared room convention: keep updates under 3 lines.", source="c1", expected=0, scope="chat", chat="room-lounge")
        ident.remember("room_note_dup", "Shared room convention: keep updates under 3 lines.", source="c1", expected=0, scope="chat", chat="room-lounge")
        ident.remember("room_note_2", "Room discussion summary " + ("x" * 520), source="c1", expected=0, scope="chat", chat="room-lounge")

        # _known_memories() without a chat filter MUST still see chat-scope entries.
        hot_known, _ = life.learning._known_memories(private=True)
        self.assertTrue(any(m["key"] == "room_note_1" and m["scope"] == "chat" for m in hot_known), hot_known)

        # Mock LLM consolidation call to verify payload includes chat scope and receipt records merge/move/archive.
        seen_payloads: list[dict] = []

        def fake_ask(system, content, chat):
            if "consolidating my active memory entries" in system:
                req = json.loads(content)
                seen_payloads.append(req)
                return {
                    "merge": [],
                    "archive": [],
                    "extract_context": [
                        {
                            "from_key": "room_note_2",
                            "scope": "chat",
                            "chat": "room-lounge",
                            "fact_key": "room_note_2_fact",
                            "fact_text": "Short room summary.",
                            "scoped_memories": [{"key": "room_lounge_style", "text": "Detailed room guidelines."}],
                            "tree_nodes": [
                                {
                                    "op": "add",
                                    "name": "ctx_room_lounge_style",
                                    "kind": "leaf",
                                    "parent": "root",
                                    "when": {"action": "room_chat"},
                                    "do": {"inject": {"memory": ["room_lounge_style"]}},
                                    "about": "mount room guidelines",
                                }
                            ],
                        }
                    ],
                }
            return {}

        life.learning._ask = fake_ask
        life.learning._uses_acp_backend = lambda: False

        dream_res = life.learning.dream()
        self.assertTrue(seen_payloads, "consolidate_memory should have inspected chat-scope entries")
        sent_keys = {e["key"]: e for e in seen_payloads[0]["entries"]}
        self.assertIn("room_note_2", sent_keys)
        self.assertEqual(sent_keys["room_note_2"]["scope"], "chat")
        self.assertEqual(sent_keys["room_note_2"]["chat"], "room-lounge")

        receipt = dream_res["memory_receipt"]
        self.assertTrue(any(a["key"] in ("room_note_1", "room_note_dup") for a in receipt["archived"]), receipt)
        self.assertTrue(any(m["from"] == "room_note_2" and "room_lounge_style" in m["to_scoped"] for m in receipt["moved"]), receipt)
        self.assertNotEqual(receipt["summary"], "no changes")
        self.assertEqual(life.learning.state.get("last_dream_receipt"), receipt)
        dreams_md = (ident.directory / "DREAMS.md").read_text(encoding="utf-8")
        self.assertIn("Memory moved:", dreams_md)
        self.assertIn("Memory receipt:", dreams_md)

    def test_memory_bt_bidirectional_provenance_ssot_across_context_recall_and_app_api(self):
        life = self._make_life("neon")
        ident = life.identity

        # 1. Global hot memory, mounted scoped memory, and unmounted scoped memory.
        ident.remember("owner_pref", "Owner prefers concise answers.", source=MAIN, expected=0, scope="private")
        ident.remember("pr_hygiene_rule", "Always create worktrees under personal workspace.", source=MAIN, expected=0, scope="scoped")
        ident.remember("orphan_scoped_note", "Unmounted cold note for testing.", source=MAIN, expected=0, scope="scoped")
        ident.remember("chat_local_note", "Local thread note.", source=MAIN, expected=0, scope="chat", chat=MAIN)

        evolved = life.tree_evolve(
            MAIN,
            {
                "op": "add",
                "name": "ctx_pr_hygiene",
                "kind": "leaf",
                "parent": "root",
                "when": {"action": "ship_pr"},
                "do": {"inject": {"memory": ["pr_hygiene_rule"]}},
                "about": "ship_pr -> mount PR worktree hygiene",
            },
        )
        self.assertNotIn("error", evolved, evolved)

        # 2. assemble_context renders `[key | via node_name]`.
        assembled = life.assemble_context(MAIN, {"name": "ship_pr"})
        self.assertIn("[pr_hygiene_rule | via ctx_pr_hygiene]", assembled["rendered"])
        self.assertEqual(assembled["memory_sources"].get("pr_hygiene_rule"), ["ctx_pr_hygiene"])

        # 3. life__recall returns `why_loaded` and `mounted_by` from the same SSOT.
        sess = life._session(MAIN)
        tools = sess._life_tools()
        r_mounted = tools["recall"](query="pr_hygiene_rule")["matches"][0]
        self.assertEqual(r_mounted["why_loaded"], "bt_on_demand")
        self.assertEqual(len(r_mounted["mounted_by"]), 1)
        self.assertEqual(r_mounted["mounted_by"][0]["node"], "ctx_pr_hygiene")
        self.assertIn("ship_pr", r_mounted["mounted_by"][0]["when"])

        r_unmounted = tools["recall"](query="orphan_scoped_note")["matches"][0]
        self.assertEqual(r_unmounted["why_loaded"], "unmounted_scoped")
        self.assertEqual(r_unmounted["mounted_by"], [])

        r_hot = tools["recall"](query="owner_pref")["matches"][0]
        self.assertEqual(r_hot["why_loaded"], "always_hot:global")
        self.assertEqual(r_hot["mounted_by"], [])

        r_chat = tools["recall"](query="chat_local_note")["matches"][0]
        self.assertEqual(r_chat["why_loaded"], "always_hot:chat")

        # 4. App /api/app/rules exposes the exact same SSOT provenance fields for the Memory UI.
        server = SimpleNamespace(background={"agent": SimpleNamespace(lives={"neon": life}, life=lambda _n: life)})
        with unittest.mock.patch.object(
            app_host,
            "_identity_row",
            return_value={"id": "neon", "folder": str(ident.directory), "current": True},
        ):
            rules_resp = app_host.rules(server, {"identity": "neon", "chat": MAIN})
        by_title = {f["title"]: f for f in rules_resp["files"] if f.get("scope") == "memory"}
        self.assertEqual(by_title["pr_hygiene_rule"]["why_loaded"], "bt_on_demand")
        self.assertEqual(by_title["pr_hygiene_rule"]["mounted_by"][0]["node"], "ctx_pr_hygiene")
        self.assertEqual(by_title["orphan_scoped_note"]["why_loaded"], "unmounted_scoped")
        self.assertEqual(by_title["owner_pref"]["why_loaded"], "always_hot:global")
        self.assertEqual(by_title["chat_local_note"]["why_loaded"], "always_hot:chat")

    def test_one_shot_intention_complete_is_idempotent_including_across_restart(self):
        now = [1_800_000_000.0]
        life = self._make_life("neon", clock=lambda: now[0])

        added = life.intend(MAIN, {"op": "add", "what": "check build", "kind": "act", "in_minutes": 1})
        self.assertIn("intended", added)
        iid = added["intended"]["id"]

        # Advance clock past due -> auto-consumes the one-shot intention.
        now[0] += 120.0
        life._intentions_due(now[0])
        self.assertFalse(any(r.get("id") == iid for r in life.intentions))

        # First complete right after firing succeeds cleanly (no error).
        c1 = life.intend(MAIN, {"op": "complete", "id": iid})
        self.assertEqual(c1, {"complete": iid})

        # Second complete on already-consumed one-shot ID -> idempotent ok + already_completed=True.
        c2 = life.intend(MAIN, {"op": "complete", "id": iid})
        self.assertTrue(c2.get("ok"), c2)
        self.assertTrue(c2.get("already_completed"), c2)
        self.assertEqual(c2.get("complete"), iid)

        # After closing and restarting Life from disk -> STILL idempotent even without _fired_intentions!
        life.close()
        self._lives.remove(life)
        life2 = self._make_life("neon", clock=lambda: now[0])
        c3 = life2.intend(MAIN, {"op": "complete", "id": iid})
        self.assertTrue(c3.get("ok"), c3)
        self.assertTrue(c3.get("already_completed"), c3)

        # Unknown bogus ID still returns an error.
        bogus = life2.intend(MAIN, {"op": "complete", "id": "i_never_existed"})
        self.assertIn("error", bogus)

    def test_fired_intentions_persist_across_restart_with_50_cap_and_idempotent_complete(self):
        now = [1_800_000_000.0]
        life = self._make_life("neon", clock=lambda: now[0])

        # Add two one-shot intentions and let them auto-consume without completing before restart.
        a1 = life.intend(MAIN, {"op": "add", "what": "finish release check", "kind": "act", "in_minutes": 1})
        a2 = life.intend(MAIN, {"op": "add", "what": "follow up later", "note": "keep note", "kind": "act", "in_minutes": 1})
        id_complete = a1["intended"]["id"]
        id_replan = a2["intended"]["id"]

        now[0] += 120.0
        life._intentions_due(now[0])
        self.assertEqual(life.intentions, [])

        # Persisted life-state.json contains minimal summaries under `fired_intentions`.
        saved_state = json.loads((life.identity.directory / "life-state.json").read_text(encoding="utf-8"))
        fired_ids = [r["id"] for r in saved_state.get("fired_intentions", [])]
        self.assertIn(id_complete, fired_ids)
        self.assertIn(id_replan, fired_ids)

        # Simulate desktop restart without completing prior to close.
        life.close()
        self._lives.remove(life)
        life2 = self._make_life("neon", clock=lambda: now[0])

        # Completing an already-fired one-shot intention after restart returns idempotent ok + already_completed=True.
        res_done = life2.intend(MAIN, {"op": "complete", "id": id_complete})
        self.assertTrue(res_done.get("ok"), res_done)
        self.assertTrue(res_done.get("already_completed"), res_done)
        self.assertEqual(res_done.get("complete"), id_complete)

        # Re-planning a restored fired intention across restart also succeeds cleanly without leaking `_restored`.
        res_upd = life2.intend(MAIN, {"op": "update", "id": id_replan, "in_minutes": 10})
        self.assertIn("updated", res_upd, res_upd)
        self.assertEqual(res_upd["updated"]["what"], "follow up later")
        self.assertEqual(res_upd["updated"]["note"], "keep note")
        self.assertNotIn("_restored", res_upd["updated"])

        # Cap check: firing > 50 one-shot intentions keeps only the latest 50 in life-state.json.
        for idx in range(55):
            now[0] += 1.0
            added = life2.intend(MAIN, {"op": "add", "what": f"batch-{idx}", "kind": "act", "in_minutes": 0})
            self.assertIn("intended", added)
        now[0] += 60.0
        life2._intentions_due(now[0])
        saved_after = json.loads((life2.identity.directory / "life-state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved_after.get("fired_intentions", [])), 50)


if __name__ == "__main__":
    unittest.main()
