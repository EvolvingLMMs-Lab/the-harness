"""Regression tests for uniform `name`/`target` alias resolution across `tree_evolve`
single-op, `batch`, and `preview` (edit/move/enable/disable/remove), while preserving
distinct `wrap(target, name)` and `add(name)` semantics."""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401

from test_agent_life import NoTasks, Recorder


class _Clock:
    def __init__(self, start: float = 1_796_600_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class TreeEvolveTargetAliasTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name},
        )
        self.env.start()
        from harness_agent.memory.state import Identity

        self.identity = Identity("default")

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def _life(self):
        from harness_agent.runtime.life import Life

        life = Life(
            self.identity,
            model=lambda: Recorder([]),
            tasks=lambda row: NoTasks(),
            clock=_Clock(),
        )
        life.start()
        life.levels["main"] = "own"
        return life

    def _seed_leaf(self, life, name: str = "ship_pr_note", about: str = "initial about"):
        res = life.tree_evolve("main", {
            "op": "add",
            "name": name,
            "parent": "awake_own",
            "before": "paced_own",
            "when": {"event": "ci.finished", "place": "repo"},
            "do": {"nothing": True},
            "about": about,
        })
        self.assertIn("added", res, res)
        return res["added"]

    def test_single_op_edit_disable_enable_move_remove_accept_target_alias(self):
        life = self._life()
        try:
            self._seed_leaf(life, "alpha_rule", about="v1")
            self._seed_leaf(life, "beta_rule", about="beta")

            # edit via target (the exact bug: previously failed with "no node ''")
            edited = life.tree_evolve("main", {
                "op": "edit",
                "target": "alpha_rule",
                "about": "v2 via target",
            })
            self.assertNotIn("error", edited, edited)
            self.assertEqual(edited["evolved"]["name"], "alpha_rule")
            self.assertEqual(edited["evolved"]["about"], "v2 via target")
            self.assertEqual(life.tree.node("alpha_rule")["about"], "v2 via target")

            # disable via target
            disabled = life.tree_evolve("main", {
                "op": "disable",
                "target": "alpha_rule",
            })
            self.assertNotIn("error", disabled, disabled)
            self.assertFalse(life.tree.node("alpha_rule")["enabled"])

            # enable via target
            enabled = life.tree_evolve("main", {
                "op": "enable",
                "target": "alpha_rule",
            })
            self.assertNotIn("error", enabled, enabled)
            self.assertTrue(life.tree.node("alpha_rule")["enabled"])

            # move via target
            moved = life.tree_evolve("main", {
                "op": "move",
                "target": "alpha_rule",
                "after": "beta_rule",
            })
            self.assertNotIn("error", moved, moved)
            self.assertGreater(
                float(life.tree.node("alpha_rule")["order"]),
                float(life.tree.node("beta_rule")["order"]),
            )

            # remove via target — also verifies learned chat record captures removed node name
            removed = life.tree_evolve("main", {
                "op": "remove",
                "target": "alpha_rule",
            })
            self.assertNotIn("error", removed, removed)
            self.assertEqual(removed["evolved"], {"removed": "alpha_rule"})
            self.assertIsNone(life.tree.node("alpha_rule"))

            learned = [
                r for r in life.chats.read("main")
                if r.get("event") == "learned" and r.get("op") == "remove"
            ]
            self.assertTrue(learned, "expected learned record for remove")
            self.assertEqual(learned[-1]["name"], "alpha_rule")
        finally:
            life.close()

    def test_batch_and_preview_accept_target_alias_identically_to_name(self):
        life = self._life()
        try:
            self._seed_leaf(life, "ctx_a", about="a-v1")
            self._seed_leaf(life, "ctx_b", about="b-v1")

            # preview single-op edit with target
            prev = life.tree_evolve("main", {
                "op": "preview",
                "preview_op": "edit",
                "target": "ctx_a",
                "about": "a-preview",
            })
            self.assertTrue(prev.get("preview"), prev)
            self.assertTrue(prev.get("valid"), prev)
            self.assertTrue(prev.get("invariant_ok"), prev)
            # preview must not mutate live tree
            self.assertEqual(life.tree.node("ctx_a")["about"], "a-v1")

            # preview batch with target aliases
            prev_batch = life.tree_evolve("main", {
                "op": "preview",
                "preview_op": "batch",
                "ops": [
                    {"op": "edit", "target": "ctx_a", "about": "a-batch-preview"},
                    {"op": "disable", "target": "ctx_b"},
                ],
            })
            self.assertTrue(prev_batch.get("valid"), prev_batch)
            self.assertTrue(life.tree.node("ctx_b")["enabled"])

            # real batch with mixed name & target aliases across edit/move/disable/enable/remove
            res = life.tree_evolve("main", {
                "op": "batch",
                "ops": [
                    {"op": "edit", "target": "ctx_a", "about": "a-v2"},
                    {"op": "disable", "target": "ctx_a"},
                    {"op": "enable", "target": "ctx_a"},
                    {"op": "move", "target": "ctx_a", "after": "ctx_b"},
                    {"op": "remove", "target": "ctx_b"},
                ],
            })
            self.assertNotIn("error", res, res)
            self.assertEqual(life.tree.node("ctx_a")["about"], "a-v2")
            self.assertTrue(life.tree.node("ctx_a")["enabled"])
            self.assertIsNone(life.tree.node("ctx_b"))
        finally:
            life.close()

    def test_wrap_preserves_target_vs_name_and_add_requires_name(self):
        life = self._life()
        try:
            self._seed_leaf(life, "leaf_one", about="one")

            # add with only target (no name) must fail cleanly instead of aliasing target -> name
            bad_add = life.tree_evolve("main", {
                "op": "add",
                "target": "should_not_exist",
                "parent": "awake_own",
                "before": "paced_own",
                "when": {"event": "ci.finished", "place": "repo"},
                "do": {"nothing": True},
            })
            self.assertIn("error", bad_add, bad_add)
            self.assertIsNone(life.tree.node("should_not_exist"))

            # wrap without target must fail
            bad_wrap = life.tree_evolve("main", {
                "op": "wrap",
                "name": "wrapper_without_target",
                "kind": "selector",
            })
            self.assertIn("error", bad_wrap, bad_wrap)

            # wrap with target (existing) and name (new composite wrapper) succeeds distinctly
            wrapped = life.tree_evolve("main", {
                "op": "wrap",
                "target": "leaf_one",
                "name": "leaf_group",
                "kind": "selector",
                "about": "grouped leaf",
            })
            self.assertNotIn("error", wrapped, wrapped)
            self.assertEqual(wrapped["evolved"]["name"], "leaf_group")
            self.assertEqual(wrapped["evolved"]["kind"], "selector")
            self.assertEqual(life.tree.node("leaf_one")["parent"], "leaf_group")
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
