"""Regression and contract tests guarding Behavior Tree `do.skill` nodes against
non-program instruction-only behaviors (`SKILL.md` without `program.py`), internal-event
skill auto-compilation, and repeated runtime refusal loops."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401

from test_agent_life import NoTasks, Recorder


class _Clock:
    def __init__(self, start: float = 1_796_400_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class BehaviorSkillGuardTests(unittest.TestCase):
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

    def _life(self, chat=None, clock=None):
        from harness_agent.runtime.life import Life

        life = Life(
            self.identity,
            model=lambda: (chat or Recorder([])),
            tasks=lambda row: NoTasks(),
            clock=clock or _Clock(),
        )
        life.start()
        return life

    def _connect_repo(self, life, place_id: str = "repo") -> Path:
        proj = Path(self.folder.name) / place_id
        proj.mkdir(parents=True, exist_ok=True)
        life.connect("folder", id=place_id, title=place_id.title(), folder=str(proj), proactive="do")
        return proj

    def _learn_behavior(self, life, name: str = "audit_proof_transfer") -> None:
        res = life.learning.learn_skill("main", {
            "name": name,
            "description": "Audit proof transfer steps carefully.",
            "body": "1. Verify hypotheses.\n2. Check boundary assumptions.",
        })
        self.assertEqual(res.get("learned"), name)
        self.assertEqual(res.get("kind"), "behavior")
        # Manual activation promotes origin.json evidence to "effective" (the live Astra path)
        manual = life.run_skill("main", name, {}, None, {"manual": True})
        self.assertEqual(manual.get("end"), "done")
        srow = next(r for r in life.learning.skills() if r["name"] == name)
        self.assertEqual(srow["evidence"], "effective")
        self.assertTrue(srow["instructions_only"])

    def _learn_program(self, life, name: str = "parse_ci") -> None:
        res = life.learning.learn_skill("main", {
            "name": name,
            "description": "Parse CI output deterministically.",
            "body": "Parses CI payloads.",
            "code": "def main(event=None, **args):\n    return {'parsed': True}\n",
            "test": "assert main()['parsed'] is True\n",
        })
        self.assertEqual(res.get("learned"), name)
        self.assertEqual(res.get("kind"), "program")

    def test_1_behavior_skill_rejected_by_tree_evolve_add_edit_batch_and_preview(self):
        life = self._life()
        try:
            self._connect_repo(life, "repo")
            self._learn_behavior(life, "audit_proof_transfer")

            # Seed an existing valid soft leaf so we can test op="edit" too
            life.levels["main"] = "own"
            seeded = life.tree_evolve("main", {
                "op": "add",
                "name": "repo_noop",
                "parent": "awake_own",
                "before": "paced_own",
                "when": {"event": "ci.finished", "place": "repo"},
                "do": {"nothing": True},
                "about": "initial noop",
            })
            self.assertIn("added", seeded, seeded)

            for authority in ("own", "owner"):
                life.levels["main"] = authority

                # op=add must reject instruction-only behavior
                add_res = life.tree_evolve("main", {
                    "op": "add",
                    "name": f"bad_add_{authority}",
                    "parent": "awake_own",
                    "before": "paced_own",
                    "when": {"event": "ci.finished", "place": "repo"},
                    "do": {"skill": "audit_proof_transfer"},
                    "about": "broken skill reflex",
                })
                self.assertIn("error", add_res, add_res)
                self.assertIn("program.py", add_res["error"])
                self.assertIn("inject", add_res["error"])
                self.assertIsNone(life.tree.node(f"bad_add_{authority}"))
                # valid_skills hint must not advertise instruction-only behaviors
                self.assertNotIn("audit_proof_transfer", add_res.get("valid_skills") or [])

                # op=edit must reject switching an existing node to an instruction-only behavior
                edit_res = life.tree_evolve("main", {
                    "op": "edit",
                    "name": "repo_noop",
                    "do": {"skill": "audit_proof_transfer"},
                })
                self.assertIn("error", edit_res, edit_res)
                self.assertIn("program.py", edit_res["error"])
                self.assertIn("inject", edit_res["error"])
                self.assertEqual(life.tree.node("repo_noop")["do"], {"nothing": True})

                # op=batch must reject instruction-only behavior in both add and edit ops
                batch_add = life.tree_evolve("main", {
                    "op": "batch",
                    "ops": [{
                        "op": "add",
                        "name": f"bad_batch_{authority}",
                        "parent": "awake_own",
                        "before": "paced_own",
                        "when": {"event": "ci.finished", "place": "repo"},
                        "do": {"skill": "audit_proof_transfer"},
                    }],
                })
                self.assertIn("error", batch_add, batch_add)
                self.assertIn("program.py", batch_add["error"])
                self.assertIsNone(life.tree.node(f"bad_batch_{authority}"))

                batch_edit = life.tree_evolve("main", {
                    "op": "batch",
                    "ops": [{
                        "op": "edit",
                        "name": "repo_noop",
                        "do": {"skill": "audit_proof_transfer"},
                    }],
                })
                self.assertIn("error", batch_edit, batch_edit)
                self.assertIn("program.py", batch_edit["error"])
                self.assertEqual(life.tree.node("repo_noop")["do"], {"nothing": True})

                # op=preview must also report invalid for instruction-only behavior
                prev_res = life.tree_evolve("main", {
                    "op": "preview",
                    "preview_op": "add",
                    "name": f"bad_prev_{authority}",
                    "parent": "awake_own",
                    "before": "paced_own",
                    "when": {"event": "ci.finished", "place": "repo"},
                    "do": {"skill": "audit_proof_transfer"},
                })
                self.assertFalse(prev_res.get("valid", True), prev_res)
                self.assertIn("program.py", prev_res.get("error", ""))
        finally:
            life.close()

    def test_2_executable_program_skill_still_accepted_by_tree_evolve_and_distill(self):
        life = self._life()
        try:
            self._connect_repo(life, "repo")
            self._learn_program(life, "parse_ci")

            # Verify skills() stamps executable metadata truthfully
            srow = next(r for r in life.learning.skills() if r["name"] == "parse_ci")
            self.assertFalse(srow.get("instructions_only", False))
            self.assertEqual(srow.get("kind"), "program")

            # Direct tree_evolve add succeeds
            life.levels["main"] = "own"
            added = life.tree_evolve("main", {
                "op": "add",
                "name": "manual_parse_ci",
                "parent": "awake_own",
                "before": "paced_own",
                "when": {"event": "build.done", "place": "repo"},
                "do": {"skill": "parse_ci"},
                "about": "run parse_ci on build.done",
            })
            self.assertIn("added", added, added)
            self.assertEqual(life.tree.node("manual_parse_ci")["do"], {"skill": "parse_ci"})

            # Compiler distill compiles executable program skill on non-internal world event
            for _ in range(2):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "ci.finished",
                    "scope": "world",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["parse_ci"],
                })
            distilled = life.compiler.distill()
            self.assertIn("auto_parse_ci_repo", distilled["compiled"])
            self.assertEqual(life.tree.node("auto_parse_ci_repo")["do"], {"skill": "parse_ci"})
        finally:
            life.close()

    def test_3_distill_skips_behavior_skills_and_internal_events(self):
        life = self._life()
        try:
            self._connect_repo(life, "repo")
            self._learn_behavior(life, "audit_proof_transfer")
            self._learn_program(life, "parse_ci")

            # 1. Effective behavior skill used repeatedly on a world event -> MUST NOT compile
            for _ in range(3):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "proof.updated",
                    "scope": "world",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["audit_proof_transfer"],
                })

            # 2. Executable program skill used repeatedly on internal turn.settled -> MUST NOT compile
            for _ in range(3):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "turn_settled",
                    "event_kind": "turn.settled",
                    "scope": "internal",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["parse_ci"],
                })

            # 3. Positive control: executable program skill on non-internal world event -> MUST compile
            for _ in range(2):
                life.compiler.trace.append({
                    "chat": "place-repo",
                    "place": "repo",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "ci.finished",
                    "scope": "world",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["parse_ci"],
                })

            distilled = life.compiler.distill()
            self.assertEqual(distilled["compiled"], ["auto_parse_ci_repo"])
            self.assertIsNone(life.tree.node("auto_audit_proof_transfer_repo"))
            # Confirm no node in tree targets audit_proof_transfer or turn.settled with parse_ci
            for node in life.tree.data["nodes"]:
                do = node.get("do") or {}
                when = node.get("when") or {}
                self.assertNotEqual(do.get("skill"), "audit_proof_transfer")
                if do.get("skill") == "parse_ci":
                    self.assertNotEqual(when.get("event"), "turn.settled")
        finally:
            life.close()

    def test_4_preexisting_broken_bt_skill_node_demotes_immediately_on_first_refusal(self):
        life = self._life()
        try:
            self._connect_repo(life, "repo")
            self._learn_behavior(life, "audit_proof_transfer")

            # Simulate a pre-existing legacy broken node already committed to tree/nodes/
            # (bypassing skills map just as legacy versions did)
            life.tree.evolve(
                authority="own",
                op="add",
                name="legacy_broken_behavior",
                parent="awake_own",
                before="paced_own",
                when={"event": "proof.updated", "place": "repo"},
                do={"skill": "audit_proof_transfer"},
                about="legacy broken behavior skill node",
            )
            self.assertTrue(life.tree.node("legacy_broken_behavior")["enabled"])

            ev1 = {
                "kind": "proof.updated",
                "scope": "world",
                "place": "repo",
                "time": life.clock(),
                "seq": 101,
                "addressed": False,
                "data": {},
            }
            taken1 = life.tree.judge(life._view(ev1, chat="place-repo"))
            self.assertIsNotNone(taken1)
            self.assertEqual(taken1["node"], "legacy_broken_behavior")

            ok1 = life._answer("place-repo", taken1, ev1)
            self.assertFalse(ok1)

            # Immediately demoted & disabled on the 1st refusal (NOT after 3!)
            node_after = life.tree.node("legacy_broken_behavior")
            self.assertFalse(node_after["enabled"])
            self.assertEqual(node_after["evidence"], "proposed")

            # Persisted chat log has clean outcome (no internal marker) + demoted learned event
            records = life.chats.read("place-repo")
            outcomes = [r for r in records if r.get("event") == "outcome" and r.get("node") == "legacy_broken_behavior"]
            self.assertEqual(len(outcomes), 1)
            self.assertEqual(outcomes[0]["end"], "refused")
            self.assertNotIn("_permanent_skill_error", outcomes[0])
            demoted_events = [
                r for r in records
                if r.get("event") == "learned"
                and r.get("name") == "legacy_broken_behavior"
                and r.get("evidence") == "demoted"
            ]
            self.assertEqual(len(demoted_events), 1)

            # Attempting to re-enable the demoted instruction-only behavior node via tree_evolve
            # (both standalone enable and batch enable) MUST be rejected.
            life.levels["main"] = "own"
            reenable = life.tree_evolve("main", {"op": "enable", "name": "legacy_broken_behavior"})
            self.assertIn("error", reenable, reenable)
            self.assertIn("program.py", reenable["error"])
            self.assertFalse(life.tree.node("legacy_broken_behavior")["enabled"])

            batch_reenable = life.tree_evolve("main", {
                "op": "batch",
                "ops": [{"op": "enable", "name": "legacy_broken_behavior"}],
            })
            self.assertIn("error", batch_reenable, batch_reenable)
            self.assertIn("program.py", batch_reenable["error"])
            self.assertFalse(life.tree.node("legacy_broken_behavior")["enabled"])

            # A 2nd matching event MUST NOT fire legacy_broken_behavior again
            ev2 = {**ev1, "seq": 102}
            taken2 = life.tree.judge(life._view(ev2, chat="place-repo"))
            self.assertNotEqual((taken2 or {}).get("node"), "legacy_broken_behavior")
        finally:
            life.close()

    def test_5_tree_audit_and_dream_proactively_demote_broken_skill_nodes(self):
        life = self._life()
        try:
            self._connect_repo(life, "repo")
            self._learn_behavior(life, "audit_proof_transfer")
            self._learn_program(life, "parse_ci")
            self._learn_program(life, "old_archived")

            # Archive old_archived via library archive path
            src_py = self.identity.library / "skills" / "old_archived.py"
            arch_dir = self.identity.library / "archive" / "skills"
            arch_dir.mkdir(parents=True, exist_ok=True)
            src_py.rename(arch_dir / "old_archived.py")
            (life.learning.skills_root / "old_archived" / "program.py").unlink(missing_ok=True)
            (life.learning.skills_root / "old_archived" / "SKILL.md").unlink(missing_ok=True)

            # Inject pre-existing broken + healthy nodes directly (simulating pre-fix tree)
            for name, ev_kind, skill_name in (
                ("broken_behavior_node", "ev.beh", "audit_proof_transfer"),
                ("broken_deleted_node", "ev.del", "ghost_deleted_skill"),
                ("broken_archived_node", "ev.arch", "old_archived"),
                ("healthy_program_node", "ev.ok", "parse_ci"),
            ):
                life.tree.evolve(
                    authority="own",
                    op="add",
                    name=name,
                    parent="awake_own",
                    before="paced_own",
                    when={"event": ev_kind, "place": "repo"},
                    do={"skill": skill_name},
                    about=name,
                )

            skills_map = {r["name"]: r for r in life.learning.skills()}
            audited = life.tree.audit(skills=skills_map)

            self.assertEqual(
                set(audited["demoted"]),
                {"broken_behavior_node", "broken_deleted_node", "broken_archived_node"},
            )
            self.assertFalse(life.tree.node("broken_behavior_node")["enabled"])
            self.assertFalse(life.tree.node("broken_deleted_node")["enabled"])
            self.assertFalse(life.tree.node("broken_archived_node")["enabled"])
            # Healthy program skill and builtin seed nodes stay enabled
            self.assertTrue(life.tree.node("healthy_program_node")["enabled"])
            self.assertTrue(life.tree.node("dreaming")["enabled"])
            self.assertTrue(life.tree.node("quiet_review")["enabled"])

            # Re-enable broken_behavior_node and verify learning.dream() also self-heals it
            life.tree.evolve(authority="own", op="enable", name="broken_behavior_node")
            self.assertTrue(life.tree.node("broken_behavior_node")["enabled"])
            dream_res = life.learning.dream()
            self.assertIn("broken_behavior_node", dream_res["tree_audit"]["demoted"])
            self.assertFalse(life.tree.node("broken_behavior_node")["enabled"])
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
