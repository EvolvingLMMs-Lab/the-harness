"""Tests for unified Settings SSOT catalog, TUI parity, spending seconds accounting,
and atomic New Identity creation with selective cloning and initial settings."""

import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from harness import settings as core_settings, spending
from harness.runtime.decision.model import ChatReply
from harness.runtime.decision.thoughts import Thought
from harness.tui import settings as tui_settings, usage as tui_usage
from harness_agent import state


class SettingsCatalogSSOTTests(unittest.TestCase):
    def test_catalog_covers_all_shown_core_settings(self):
        cat = core_settings.catalog()
        pages = cat["pages"]
        page_ids = {p["id"] for p in pages}
        self.assertEqual([p["id"] for p in pages if p["scope"] == "global"],
                         ["general", "model", "safety", "integrations", "about"])
        self.assertEqual([p["id"] for p in pages if p["scope"] == "identity"],
                         ["profile", "budget", "usage", "channels", "learned"])

        desc = core_settings.described()
        for section, keys in desc.items():
            for key, item in keys.items():
                self.assertIn(item["page"], page_ids, f"{section}.{key} mapped to unknown page {item['page']}")
                self.assertIn("en", item["title"])
                self.assertIn("zh", item["title"])
                self.assertTrue(item["widget"])

    def test_tui_settings_consumes_ssot_catalog_and_bilingual_labels(self):
        self.assertEqual(tui_settings.ORDER, tuple(p["id"] for p in core_settings.CATALOG_PAGES))
        desc = core_settings.described()
        vals = core_settings.defaults()
        zh_rows = tui_settings.settings_rows(desc, vals, lang="zh")
        en_rows = tui_settings.settings_rows(desc, vals, lang="en")
        self.assertTrue(zh_rows and len(zh_rows) == len(en_rows))
        zh_lang_row = next(r for r in zh_rows if r["name"] == "general.language")
        en_lang_row = next(r for r in en_rows if r["name"] == "general.language")
        self.assertEqual(zh_lang_row["page"], "通用")
        self.assertEqual(en_lang_row["page"], "General")
        # Legacy page name alias keeps /permissions working
        perm_rows = tui_settings.settings_rows(desc, vals, pages=("Permissions and limits",), lang="en")
        self.assertTrue(any(r["name"] == "approvals.mode" for r in perm_rows))
        self.assertTrue(all(r["page_id"] == "safety" for r in perm_rows))

    def test_tui_sort_identities_matches_gui_order(self):
        rows = [
            {"id": "grok", "name": "grok", "last_active": 10},
            {"id": "claude", "name": "claude", "last_active": 50},
            {"id": "gemini", "name": "gemini", "last_active": 20, "current": True},
        ]
        ordered = tui_settings.sort_identities(rows, current_id="gemini")
        self.assertEqual([r["id"] for r in ordered], ["gemini", "claude", "grok"])


class TuiUsageParityTests(unittest.TestCase):
    def test_usage_rows_tabbed_folded_bilingual_and_clean_unpriced(self):
        by_chat = [
            {"chat": f"c{i}", "title": f"Chat {i}", "calls": 20 - i, "cost_usd": 0.0,
             "plan_usd": 0.0, "seconds": 0.0, "there": i != 1}
            for i in range(13)
        ]
        answer = {
            "start": "2026-11-23",
            "end": "2026-11-29",
            "cost_usd": 0.0,
            "plan_usd": 0.0,
            "seconds": 0.0,
            "calls": {"total": 50, "priced": 0, "plan": 50, "unpriced": 0},
            "days": [{"date": "2026-11-29", "cost_usd": 0.0, "calls": 50}],
            "by_chat": by_chat,
            "by_model": [{"model": "gemini-4", "basis": "plan", "cost_usd": 0.0, "plan_usd": 1.2, "calls": 50}],
            "by_task": [],
            "today": {"cost_usd": 0.0, "daily_budget": 10.0, "left_usd": 10.0, "own_usd": 0.0, "reserve": 2.0},
        }
        lines = tui_usage.rows(answer, "近 7 天", lang="zh", tab="by_chat", hide_deleted=True, limit=10)
        text = "\n".join(lines)
        self.assertIn("今日额度", text)
        self.assertIn("按对话 (12)", text)
        self.assertIn("还有 2 项", text)
        self.assertNotIn("Chat 1（已删）", text)
        self.assertNotIn("没有价格", text)
        self.assertIn("—", text)


class SpendingSecondsBugFixTests(unittest.TestCase):
    def test_thought_complete_records_elapsed_seconds_when_reply_omits_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            account = spending.Account(Path(tmp))
            chat = SimpleNamespace(model="gemini-4-neon", plan=True, prices=None, base_url=None)

            def fake_invoke(_thought):
                return ChatReply("ok", usage={"input_tokens": 10, "output_tokens": 5}, seconds=0.0)

            thought = Thought(
                "dialogue", "user", chat, "sys", [{"role": "user", "content": "hi"}],
                timeout=10, invoke=fake_invoke, account=account,
                source={"kind": "chat", "id": "chat-1", "whose": "owner"},
            )
            thought.complete()
            calls = account.calls()
            self.assertEqual(len(calls), 1)
            self.assertIn("seconds", calls[0])
            self.assertIsInstance(calls[0]["seconds"], float)


class AtomicIdentityCreationTests(unittest.TestCase):
    def test_create_with_selective_clone_initial_settings_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "agents"
            prev_home = os.environ.get("HARNESS_DATA_DIR")
            os.environ["HARNESS_DATA_DIR"] = tmp
            try:
                src = state.Identity("base", root=root)
                (src.directory / "SOUL.md").write_text("# Soul\nBase persona\n", encoding="utf-8")
                src.remember("fav_lang", "Python", source="test", expected=src.memory()["revision"])

                # Clone with memory=True + initial settings
                created = state.create(
                    "coder",
                    display="Code Helper",
                    source="base",
                    root=root,
                    clone={"persona": True, "skills": True, "memory": True},
                    settings={"agent.model": "openai/gpt-5", "agent.daily_budget": 12.5,
                              "agent.daily_calls": 200, "agent.proactive": "learn_only"},
                )
                self.assertEqual(created.name, "Code Helper")
                self.assertIn("Base persona", (created.directory / "SOUL.md").read_text(encoding="utf-8"))
                self.assertIn("fav_lang", created.memory()["entries"])
                eff = created.own()
                self.assertEqual(eff["agent.model"], "openai/gpt-5")
                self.assertEqual(eff["agent.daily_budget"], 12.5)
                self.assertEqual(eff["agent.daily_calls"], 200)
                self.assertEqual(eff["agent.proactive"], "learn_only")
                info = created.to_dict()
                self.assertEqual(info["model"], "openai/gpt-5")
                self.assertEqual(info["daily_budget"], 12.5)
                self.assertGreater(info["last_active"], 0)

                # Clone with persona=False, memory=False + starter soul
                fresh = state.create(
                    "fresh",
                    display="Fresh",
                    source="base",
                    root=root,
                    clone={"persona": False, "skills": False, "memory": False},
                    soul="Focus strictly on code review.",
                )
                self.assertNotIn("Base persona", (fresh.directory / "SOUL.md").read_text(encoding="utf-8"))
                self.assertIn("Focus strictly on code review.", (fresh.directory / "SOUL.md").read_text(encoding="utf-8"))
                self.assertNotIn("fav_lang", fresh.memory()["entries"])

                # Invalid initial setting fails upfront and leaves no partial directory
                with self.assertRaises(state.IdentityError):
                    state.create("broken", root=root, settings={"agent.daily_budget": -5})
                self.assertFalse((root / "broken").exists())
                self.assertFalse((root / ".keys" / "broken.json").exists())
            finally:
                if prev_home is None:
                    os.environ.pop("HARNESS_DATA_DIR", None)
                else:
                    os.environ["HARNESS_DATA_DIR"] = prev_home


if __name__ == "__main__":
    unittest.main()
