"""Contract tests for Behavior Tree bilingual display labels SSOT across host, GUI, and TUI."""
from __future__ import annotations

import json
import pathlib
import tempfile
import unittest

from harness.tui import library
from harness_agent.tree.reactions import Tree
from harness_agent.runtime.session import _LIFE_TOOL_METADATA
from harness_agent.memory.state import Identity
from harness_agent.tree.tree_git import (
    BUILTIN_NODE_LABELS,
    SEED_NODE_NAMES,
    node_display_label,
)


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class BehaviorTreeNodeLabelsSSOTTests(unittest.TestCase):
    def test_every_seed_builtin_node_has_clean_bilingual_labels(self):
        missing = sorted(SEED_NODE_NAMES - set(BUILTIN_NODE_LABELS))
        self.assertEqual(missing, [], f"Builtin nodes missing from BUILTIN_NODE_LABELS: {missing}")
        forbidden = ("(Parallel)", "(Selector)", "(Sequence)", "Plane 2", "Plane 4", "L4 ")
        for name in sorted(SEED_NODE_NAMES):
            entry = BUILTIN_NODE_LABELS[name]
            self.assertIsInstance(entry, dict)
            zh = str(entry.get("zh") or "").strip()
            en = str(entry.get("en") or "").strip()
            self.assertTrue(zh, f"{name}: empty zh label")
            self.assertTrue(en, f"{name}: empty en label")
            for bad in forbidden:
                self.assertNotIn(bad, zh, f"{name} zh contains forbidden jargon {bad!r}")
                self.assertNotIn(bad, en, f"{name} en contains forbidden jargon {bad!r}")

    def test_compiled_nodes_get_structured_bilingual_labels(self):
        sil = node_display_label({
            "name": "auto_silence_folder_changed",
            "about": "compiled silence filter for folder.changed in harness-policy",
            "origin": {"compiler": "policy_compiler"},
        })
        self.assertEqual(sil, {
            "zh": "静默过滤 · folder.changed (harness-policy)",
            "en": "Silence filter · folder.changed (harness-policy)",
        })

        sk = node_display_label({
            "name": "auto_git_sync_and_cleanup_harness_policy",
            "about": "compiled skill reflex git_sync_and_cleanup for folder.changed in harness-policy",
            "origin": {"compiler": "policy_compiler"},
        })
        self.assertEqual(sk, {
            "zh": "自动技能 · git_sync_and_cleanup (folder.changed · harness-policy)",
            "en": "Auto skill · git_sync_and_cleanup (folder.changed · harness-policy)",
        })

    def test_custom_nodes_and_owner_renames_honor_custom_about(self):
        custom = node_display_label({
            "name": "ctx_ship_pr",
            "about": "ship_pr -> mount repo PR rules",
            "origin": {"by": "agent"},
        })
        self.assertIsNone(custom)

        # Upgraded on-disk soft builtin node with older English about & evidence=None still gets SSOT label
        legacy_builtin = node_display_label({
            "name": "base_context",
            "invariant": "soft",
            "evidence": None,
            "about": "private cognitive entry -> assemble lightweight places, norms & tree outline",
        })
        self.assertEqual(legacy_builtin, BUILTIN_NODE_LABELS["base_context"])

        # Explicit owner custom rename overrides SSOT label
        renamed = node_display_label({
            "name": "active_idle",
            "invariant": "soft",
            "evidence": "owner",
            "about": "夜间自主探索",
        })
        self.assertIsNone(renamed)

        # Saving the localized SSOT label itself preserves bilingual switching
        saved_localized = node_display_label({
            "name": "active_idle",
            "invariant": "soft",
            "evidence": "owner",
            "about": BUILTIN_NODE_LABELS["active_idle"]["zh"],
        })
        self.assertEqual(saved_localized, BUILTIN_NODE_LABELS["active_idle"])

    def test_tree_full_and_level_emit_ssot_labels_and_tui_consumes_them(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            identity = Identity("demo", root=pathlib.Path(tmp))
            identity.directory.mkdir(parents=True, exist_ok=True)
            tree = Tree(identity)
            full = tree.full()
            by_name = {}

            def collect(nodes):
                for n in nodes:
                    by_name[n["name"]] = n
                    collect(n.get("children") or [])

            collect(full["nodes"])
            for key in ("root", "context_assembly", "self_maintenance", "experience_curation", "commons_etiquette"):
                self.assertIn(key, by_name)
                self.assertEqual(by_name[key].get("label"), BUILTIN_NODE_LABELS[key])

            lvl = tree.level(["root"])
            lvl_names = {n["name"]: n for n in lvl["nodes"]}
            self.assertEqual(lvl_names["context_assembly"].get("label"), BUILTIN_NODE_LABELS["context_assembly"])
            self.assertEqual(lvl_names["self_maintenance"].get("label"), BUILTIN_NODE_LABELS["self_maintenance"])

            rows_zh = library.tree_rows(lvl, lang="zh")
            rows_en = library.tree_rows(lvl, lang="en")
            self.assertTrue(any("上下文装配" in r for r in rows_zh))
            self.assertTrue(any("自主维护" in r for r in rows_zh))
            self.assertTrue(any("Context assembly" in r for r in rows_en))
            self.assertTrue(any("Self-maintenance" in r for r in rows_en))

    def test_desktop_frontends_share_i18n_treeNodeLabel_without_duplicate_catalog(self):
        custom_js = (REPO_ROOT / "packages/app/ui/static/js/customizations.js").read_text(encoding="utf-8")
        learned_js = (REPO_ROOT / "packages/app/ui/static/js/pages/learned.js").read_text(encoding="utf-8")
        self.assertNotIn("BUILTIN_LABELS", custom_js)
        self.assertIn("treeNodeLabel", custom_js)
        self.assertIn("treeNodeLabel", learned_js)
        self.assertIn('placeholder="low_battery_stop"', custom_js)

    def test_tree_evolve_schema_stays_within_mcp_descriptor_budget(self):
        desc, schema = _LIFE_TOOL_METADATA["tree_evolve"]
        encoded = json.dumps({"name": "tree_evolve", "description": desc, "inputSchema": schema})
        self.assertLessEqual(len(encoded.encode("utf-8")), 1450)


if __name__ == "__main__":
    unittest.main()
