"""Regression and contract tests for learning/consolidation anti-bloat fixes:
1. `audit_nodes_topology` Finding 9 (`unconditional_context_inject`) and `_when_is_unconditional`.
2. `consolidate_topology` `retire_skills` execution, rollback safety, `context_nodes` telemetry,
   and `DREAMS.md` logging.
3. API (`REVIEW` / `MEMORY_CONSOLIDATE` / `TOPOLOGY_CONSOLIDATE`) and ACP
   (`review_only` / `dream_only`) backend parity contracts.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (registers workspace package source paths)
from harness_agent.memory.learning import (
    MEMORY_CONSOLIDATE,
    REVIEW,
    TOPOLOGY_CONSOLIDATE,
)
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Job, Life
from harness_agent.tree.reactions import _when_is_unconditional, audit_nodes_topology


class ConsolidationAntiBloatTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self.identity = Identity("neon")
        self.life = Life(self.identity, orient_on_start=False)

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def _add_scoped(self, key: str, text: str) -> None:
        self.identity.remember(
            key,
            text,
            source="test",
            expected=self.identity.memory()["revision"],
            scope="scoped",
        )

    def _add_behavior(self, name: str, description: str, body: str) -> dict:
        res = self.life.learning.learn_skill(
            MAIN,
            {"name": name, "description": description, "body": body},
        )
        self.assertEqual(res.get("learned"), name, f"failed to learn {name}: {res}")
        return res

    # ------------------------------------------------------------------
    # (a) topology_audit Finding 9: unconditional_context_inject
    # ------------------------------------------------------------------
    def test_when_is_unconditional_helper(self):
        self.assertTrue(_when_is_unconditional(None))
        self.assertTrue(_when_is_unconditional({}))
        self.assertTrue(_when_is_unconditional({"always": True}))
        self.assertTrue(_when_is_unconditional({"all": [{"always": True}, {}]}))
        self.assertTrue(_when_is_unconditional({"any": [{"always": True}]}))
        self.assertTrue(_when_is_unconditional({"all": [{"any": [{"always": True}]}]}))

        self.assertFalse(_when_is_unconditional({"always": False}))
        self.assertFalse(_when_is_unconditional({"any": []}))
        self.assertFalse(_when_is_unconditional({"action": "ship_pr"}))
        self.assertFalse(_when_is_unconditional({"fact": "chat_place", "is": "repo_a"}))
        self.assertFalse(_when_is_unconditional({"all": [{"always": True}, {"action": "ship_pr"}]}))
        self.assertFalse(_when_is_unconditional({"any": [{"always": True}, {"fact": "chat_place", "is": "repo_a"}]}))

    def test_topology_audit_unconditional_context_inject_flags_and_exemptions(self):
        self._add_scoped("direct_bloat", "Direct always-on bloat rule")
        self._add_scoped("nested_bloat", "Nested always-on bloat rule")
        self._add_scoped("guarded_rule", "Properly guarded rule")
        self._add_scoped("direct_guarded_rule", "Directly place-guarded rule")
        self._add_scoped("owner_rule", "Owner authored rule")
        self._add_scoped("disabled_rule", "Disabled rule")
        self._add_scoped("shadow_rule", "Shadow stage rule")

        # 1. Direct unconditional custom inject leaf under context_assembly -> MUST flag
        # 2. Nested unconditional custom inject leaf under unconditional composite -> MUST flag
        # 3. Always-true leaf nested under concretely guarded composite -> MUST NOT flag
        # 4. Direct leaf with its own concrete guard -> MUST NOT flag
        # 5. Disabled leaf -> MUST NOT flag
        self.life.tree.evolve(
            authority="own",
            op="batch",
            ops=[
                {
                    "op": "add",
                    "name": "direct_always_inject",
                    "kind": "leaf",
                    "parent": "context_assembly",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["direct_bloat"]}},
                    "about": "direct unconditional inject",
                },
                {
                    "op": "add",
                    "name": "universal_context",
                    "kind": "parallel",
                    "policy": "collect",
                    "parent": "context_assembly",
                    "when": {"always": True},
                    "about": "unconditional wrapper",
                },
                {
                    "op": "add",
                    "name": "nested_always_inject",
                    "kind": "leaf",
                    "parent": "universal_context",
                    "when": {"all": [{"always": True}]},
                    "do": {"inject": {"memory": ["nested_bloat"]}},
                    "about": "nested unconditional inject",
                },
                {
                    "op": "add",
                    "name": "nested_always_inject_2",
                    "kind": "leaf",
                    "parent": "universal_context",
                    "when": {"always": True},
                    "do": {"inject": {"text": "extra always-on note"}},
                    "about": "second child so wrapper is not single-child",
                },
                {
                    "op": "add",
                    "name": "ctx_ship_pr",
                    "kind": "parallel",
                    "policy": "collect",
                    "parent": "context_assembly",
                    "when": {"action": "ship_pr"},
                    "about": "guarded action composite",
                },
                {
                    "op": "add",
                    "name": "guarded_child_always",
                    "kind": "leaf",
                    "parent": "ctx_ship_pr",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["guarded_rule"]}},
                    "about": "always leaf inside guarded composite",
                },
                {
                    "op": "add",
                    "name": "guarded_child_place",
                    "kind": "leaf",
                    "parent": "ctx_ship_pr",
                    "when": {"fact": "chat_place", "is": "repo_a"},
                    "do": {"inject": {"text": "place rule"}},
                    "about": "place guarded leaf",
                },
                {
                    "op": "add",
                    "name": "direct_place_guarded",
                    "kind": "leaf",
                    "parent": "context_assembly",
                    "when": {"fact": "chat_place", "is": "repo_a"},
                    "do": {"inject": {"memory": ["direct_guarded_rule"]}},
                    "about": "directly guarded leaf",
                },
                {
                    "op": "add",
                    "name": "disabled_always_inject",
                    "kind": "leaf",
                    "parent": "context_assembly",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["disabled_rule"]}},
                    "about": "disabled unconditional inject",
                },
            ],
        )
        self.life.tree.enable("disabled_always_inject", False, authority="own")

        # Owner-authored unconditional inject leaf -> MUST NOT flag
        self.life.tree.evolve(
            authority="owner",
            op="add",
            name="owner_always_inject",
            kind="leaf",
            parent="context_assembly",
            when={"always": True},
            do={"inject": {"memory": ["owner_rule"]}},
            about="owner pinned context",
            origin={"by": "owner"},
        )

        # Synthetic shadow-stage node check via pure audit_nodes_topology
        raw_nodes = self.life.tree._raw_nodes_map()
        raw_nodes["shadow_always_inject"] = {
            "name": "shadow_always_inject",
            "kind": "leaf",
            "parent": "context_assembly",
            "order": 999.0,
            "invariant": "soft",
            "enabled": True,
            "stage": "shadow",
            "when": {"always": True},
            "do": {"inject": {"memory": ["shadow_rule"]}},
            "origin": {"by": "agent"},
        }

        audit = audit_nodes_topology(raw_nodes)
        self.assertTrue(audit["has_findings"])
        flagged = {item["node"]: item for item in audit["unconditional_context_inject"]}

        # Flagged nodes
        self.assertEqual(
            set(flagged.keys()),
            {"direct_always_inject", "nested_always_inject", "nested_always_inject_2"},
        )
        self.assertEqual(flagged["direct_always_inject"]["parent"], "context_assembly")
        self.assertEqual(
            flagged["direct_always_inject"]["ancestor_chain"],
            ["root", "context_assembly", "direct_always_inject"],
        )
        self.assertEqual(flagged["direct_always_inject"]["inject_memories"], ["direct_bloat"])
        self.assertEqual(
            flagged["direct_always_inject"]["recommendation"],
            "add_concrete_guard_or_remove",
        )
        self.assertEqual(flagged["nested_always_inject"]["parent"], "universal_context")
        self.assertEqual(
            flagged["nested_always_inject"]["ancestor_chain"],
            ["root", "context_assembly", "universal_context", "nested_always_inject"],
        )
        self.assertEqual(flagged["nested_always_inject"]["inject_memories"], ["nested_bloat"])

        # Exempted nodes must NOT appear
        for exempted in (
            "guarded_child_always",
            "guarded_child_place",
            "direct_place_guarded",
            "owner_always_inject",
            "disabled_always_inject",
            "shadow_always_inject",
            "base_context",
            "wake_context",
        ):
            self.assertNotIn(exempted, flagged)

        # Removing the unconditional nodes clears unconditional_context_inject and has_findings
        self.life.tree.evolve(
            authority="own",
            op="batch",
            ops=[
                {"op": "remove", "name": "direct_always_inject"},
                {"op": "remove", "name": "nested_always_inject"},
                {"op": "remove", "name": "nested_always_inject_2"},
                {"op": "remove", "name": "universal_context"},
            ],
        )
        clean_audit = self.life.tree.topology_audit()
        self.assertEqual(clean_audit["unconditional_context_inject"], [])
        self.assertFalse(clean_audit["has_findings"])

    # ------------------------------------------------------------------
    # (b) consolidate_topology: retire_skills, rollback safety, context_nodes
    # ------------------------------------------------------------------
    def test_consolidate_topology_retires_skills_skips_protected_and_logs_dreams(self):
        self._add_behavior("one_off_narrow_fix", "Single-task fix", "Steps for one specific bug.")
        self._add_behavior("general_workflow", "General workflow", "Reusable cross-project steps.")
        self._add_scoped("general_rules", "Rules for general_workflow.")
        self.life.tree.evolve(
            authority="own",
            op="batch",
            ops=[
                {
                    "op": "add",
                    "name": "ctx_general_wf",
                    "kind": "leaf",
                    "parent": "context_assembly",
                    "when": {"action": "general_workflow"},
                    "do": {"inject": {"memory": ["general_rules"]}},
                    "about": "general_workflow context",
                },
                {
                    "op": "add",
                    "name": "ctx_narrow_bloat",
                    "kind": "leaf",
                    "parent": "context_assembly",
                    "when": {"always": True},
                    "do": {"inject": {"text": "narrow always-on note"}},
                    "about": "always-on bloat",
                },
            ],
        )

        asked_payloads: list[tuple[str, dict]] = []

        def fake_ask(system: str, user: str, chat: str):
            body = json.loads(user)
            asked_payloads.append((system, body))
            if system is TOPOLOGY_CONSOLIDATE:
                return {
                    "noop": False,
                    "skills": [
                        {
                            "name": "fresh_general_skill",
                            "description": "Newly admitted general skill",
                            "body": "Reusable body.",
                        }
                    ],
                    "retire_skills": [
                        "one_off_narrow_fix",
                        "builtin.curate_experience",
                        "builtin_custom",
                        "fresh_general_skill",
                        "nonexistent_skill",
                    ],
                    "tree_ops": [
                        {"op": "remove", "name": "ctx_narrow_bloat"},
                    ],
                }
            return {"propose": "nothing"}

        with mock.patch.object(self.life.learning, "_ask", side_effect=fake_ask):
            topo_res = self.life.learning.consolidate_topology(self.life.clock())

        self.assertEqual(len(asked_payloads), 1)
        _sys, payload = asked_payloads[0]
        behaviors_by_name = {b["name"]: b for b in payload["behaviors"]}
        self.assertIn("general_workflow", behaviors_by_name)
        self.assertEqual(behaviors_by_name["general_workflow"]["context_nodes"], 1)
        self.assertEqual(behaviors_by_name["general_workflow"]["uses"], 0)
        self.assertEqual(behaviors_by_name["one_off_narrow_fix"]["context_nodes"], 0)
        self.assertEqual(
            [f["node"] for f in payload["topology_audit"]["unconditional_context_inject"]],
            ["ctx_narrow_bloat"],
        )

        self.assertTrue(topo_res["refactored"])
        self.assertEqual(topo_res["skills"], ["fresh_general_skill"])
        self.assertEqual(topo_res["skills_retired"], ["one_off_narrow_fix"])
        self.assertIn("remove:ctx_narrow_bloat", topo_res["tree_ops"])

        remaining_names = {s["name"] for s in self.life.learning.skills()}
        self.assertNotIn("one_off_narrow_fix", remaining_names)
        self.assertIn("fresh_general_skill", remaining_names)
        self.assertIn("general_workflow", remaining_names)

        # Verify DREAMS.md logs `skills_retired=` when dream() runs a retirement
        self._add_behavior("another_one_off", "Another narrow skill", "One-off instructions.")

        def fake_dream_ask(system: str, user: str, chat: str):
            if system is TOPOLOGY_CONSOLIDATE:
                return {"noop": False, "retire_skills": ["another_one_off"]}
            return {"merge": [], "archive": [], "extract_context": []}

        with mock.patch.object(self.life.learning, "_ask", side_effect=fake_dream_ask):
            dream_res = self.life.learning.dream()

        self.assertEqual(dream_res["topology"]["skills_retired"], ["another_one_off"])
        dreams_text = (self.identity.directory / "DREAMS.md").read_text(encoding="utf-8")
        self.assertIn("skills_retired=another_one_off", dreams_text)

    def test_consolidate_topology_does_not_retire_skills_when_tree_ops_fail(self):
        self._add_behavior("skill_a", "Skill A", "Body A.")
        self._add_behavior("skill_b", "Skill B", "Body B.")

        def fake_ask(system: str, user: str, chat: str):
            return {
                "noop": False,
                "retire_skills": ["skill_a"],
                "tree_ops": [
                    # Invalid op: removing a non-existent node causes batch rollback -> tree_ok = False
                    {"op": "remove", "name": "does_not_exist_node_xyz"},
                ],
            }

        with mock.patch.object(self.life.learning, "_ask", side_effect=fake_ask):
            topo_res = self.life.learning.consolidate_topology(self.life.clock())

        self.assertEqual(topo_res["skills_retired"], [])
        self.assertFalse(topo_res["refactored"])
        remaining_names = {s["name"] for s in self.life.learning.skills()}
        self.assertIn("skill_a", remaining_names)

    # ------------------------------------------------------------------
    # (c) API & ACP parity contracts
    # ------------------------------------------------------------------
    def test_api_and_acp_parity_contracts(self):
        # 1. Direct-API prompts
        self.assertIn("unconditional_context_inject", TOPOLOGY_CONSOLIDATE)
        self.assertIn("retire_skills", TOPOLOGY_CONSOLIDATE)
        self.assertIn("one-off task results", REVIEW.lower())
        self.assertIn("single-task", REVIEW.lower())
        self.assertIn("context_assembly", REVIEW)
        self.assertIn("one-off task results", MEMORY_CONSOLIDATE.lower())
        self.assertIn("transient", MEMORY_CONSOLIDATE.lower())

        # 2. Seed a skill (with uses telemetry) and an unconditional context inject node
        self._add_behavior("narrow_zero_use", "Narrow unused behavior", "Narrow body.")
        self._add_scoped("always_on_mem", "Always on text")
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="uncond_leaf",
            kind="leaf",
            parent="context_assembly",
            when={"always": True},
            do={"inject": {"memory": ["always_on_mem"]}},
            about="unconditional leaf",
        )

        # 3. ACP dream_only parity: includes `uses`, `topology_audit.unconditional_context_inject`,
        #    and instructions referencing `unconditional_context_inject` and `life__forget_skill`.
        seen_dream = []
        fake_dream_sess = mock.Mock()
        fake_dream_sess.wake = lambda why, events, **kw: seen_dream.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_dream_sess):
            self.life._run(
                MAIN,
                Job(
                    "wake",
                    MAIN,
                    why=["quiet dreaming consolidation"],
                    whose="own",
                    review_only=True,
                    dream_only=True,
                ),
            )
        self.assertEqual(len(seen_dream), 1)
        dream_data = seen_dream[0]["data"]
        dream_instr = dream_data["instructions"]
        self.assertIn("unconditional_context_inject", dream_instr)
        self.assertIn("life__forget_skill", dream_instr)
        self.assertIn("one-off", dream_instr.lower())
        dream_skills = {s["name"]: s for s in dream_data["skills"]}
        self.assertIn("narrow_zero_use", dream_skills)
        self.assertIn("uses", dream_skills["narrow_zero_use"])
        self.assertEqual(dream_skills["narrow_zero_use"]["uses"], 0)
        self.assertEqual(
            [f["node"] for f in dream_data["topology_audit"]["unconditional_context_inject"]],
            ["uncond_leaf"],
        )

        # 4. ACP review_only parity: includes `topology_audit.unconditional_context_inject`
        #    and instructions matching REVIEW anti-bloat hygiene.
        seen_review = []
        fake_rev_sess = mock.Mock()
        fake_rev_sess.wake = lambda why, events, **kw: seen_review.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_rev_sess):
            self.life._run(
                MAIN,
                Job(
                    "wake",
                    MAIN,
                    why=["quiet learning review"],
                    whose="own",
                    review_only=True,
                ),
            )
        self.assertEqual(len(seen_review), 1)
        rev_data = seen_review[0]["data"]
        rev_instr = rev_data["instructions"]
        self.assertIn("unconditional_context_inject", rev_instr)
        self.assertIn("one-off", rev_instr.lower())
        self.assertIn("single-task", rev_instr.lower())
        self.assertIn("context_assembly", rev_instr)
        self.assertEqual(
            [f["node"] for f in rev_data["topology_audit"]["unconditional_context_inject"]],
            ["uncond_leaf"],
        )


if __name__ == "__main__":
    unittest.main()
