"""Regression tests for Tree.restore_node_snapshot stats indexing and _match_value/holds evaluation."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.tree.reactions import Tree, check_condition, holds


class TestTreeRestoreStatsAndMatchValue(unittest.TestCase):
    def test_match_value_conjuncts_multi_operator_dicts(self):
        cond = check_condition({"event": "metric.sample", "match": {"score": {"gte": 10, "lte": 20}}})
        self.assertTrue(holds(cond, {"event": {"kind": "metric.sample", "data": {"score": 15}}}))
        self.assertFalse(holds(cond, {"event": {"kind": "metric.sample", "data": {"score": -999}}}))
        self.assertFalse(holds(cond, {"event": {"kind": "metric.sample", "data": {"score": 25}}}))

        str_cond = check_condition({"event": "log", "match": {"msg": {"matches": "prod-*", "contains": "err"}}})
        self.assertTrue(holds(str_cond, {"event": {"kind": "log", "data": {"msg": "prod-api-error"}}}))
        self.assertFalse(holds(str_cond, {"event": {"kind": "log", "data": {"msg": "prod-api-ok"}}}))

    def test_ordered_comparisons_return_false_on_type_mismatch(self):
        ev_cond = check_condition({"event": "metric.sample", "match": {"score": {"gte": 10}}})
        self.assertFalse(holds(ev_cond, {"event": {"kind": "metric.sample", "data": {"score": "not-a-number"}}}))

        fact_cond = check_condition({"fact": "hour", "gte": 10})
        self.assertFalse(holds(fact_cond, {"facts": {"hour": "not-a-number"}}))

    def test_restore_node_snapshot_clears_and_restores_stats_without_corrupting_file(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            ident = SimpleNamespace(directory=Path(tmp))
            tree = Tree(ident)

            # 1. Removal path with clear_provenance=True must pop self._stats[name]
            tree.add(
                "demo_remove",
                kind="leaf",
                when={"event": "ping"},
                do={"wake": True},
                about="temp",
                authority="owner",
            )
            tree._stats["demo_remove"] = {"promoted_from": "shd-1", "first_fire_reported": True}
            tree._save_stats()

            tree.restore_node_snapshot("demo_remove", None, clear_provenance=True)
            disk = json.loads(tree.stats_path.read_text(encoding="utf-8"))
            self.assertNotIn("demo_remove", disk["nodes"])
            self.assertNotIn("nodes", disk["nodes"])

            # 2. Restore path with clear_provenance=True must strip provenance fields without injecting phantom "nodes"
            created = tree.add(
                "demo_restore",
                kind="leaf",
                when={"event": "ping"},
                do={"wake": True},
                about="v1",
                authority="owner",
            )
            before_snap = dict(created)
            tree._stats["demo_restore"] = {
                "hits": 3,
                "promoted_from": "shd-2",
                "promoted_by": "maintenance",
                "first_fire_reported": False,
            }
            tree._save_stats()

            tree.restore_node_snapshot("demo_restore", before_snap, clear_provenance=True)
            disk2 = json.loads(tree.stats_path.read_text(encoding="utf-8"))
            self.assertNotIn("nodes", disk2["nodes"])
            self.assertEqual(disk2["nodes"].get("demo_restore"), {"hits": 3})

            # 3. Restore path with provenance_before must restore provenance onto self._stats[name]
            tree.restore_node_snapshot(
                "demo_restore",
                before_snap,
                provenance_before={"promoted_from": "shd-prev", "first_fire_reported": True},
            )
            disk3 = json.loads(tree.stats_path.read_text(encoding="utf-8"))
            self.assertNotIn("nodes", disk3["nodes"])
            self.assertEqual(disk3["nodes"]["demo_restore"]["promoted_from"], "shd-prev")
            self.assertTrue(disk3["nodes"]["demo_restore"]["first_fire_reported"])


if __name__ == "__main__":
    unittest.main()
