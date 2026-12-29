"""Regression & contract tests for CDL Protocol Phase 3:
1. Dual-Index Growth at fallback (wrap editable same-`achieves` sibling into Selector narrower-first,
   join dedicated goal Selector, insert before protected sibling without mutating it, fallback guard,
   and 100% explicit-placement backward compatibility).
2. `PolicyCompiler.distill()` requiring real `check_status == "achieved"` for skills with `check`
   (rejecting bare `done`/`none`, `unachieved`, `pending`, `check_disputed`) while keeping
   unchecked skills 100% backward-compatible, plus dual-index placement alignment.
3. Deterministic CDL topology health audit (`same_goal_scattered`, `effect_conflict` in BT
   `Sequence` & sequential skill `steps`, `check_health_warnings` -> `check_needs_repair`) across
   `Tree.topology_audit()`, `Tree.audit()`, read-only `migration.doctor()`, CLI `doctor`,
   `life__state` (private full / shared room L4 redacted), API `dream`/`consolidate_topology`/
   `review`, and ACP `dream`/`quiet_review` (private full / shared room L4 redacted).
4. Compact L1 goal-aware skill listing (`achieves`) across both API and ACP prompt builders.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401
from test_agent_life import NoTasks, Recorder


class _Clock:
    def __init__(self, start: float = 1_796_600_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class _FakeRoomPlace:
    def __init__(self, pid: str = "commons"):
        self.id = pid
        self.kind = "space"
        self.online = True
        self.row = {"id": pid, "kind": "space", "title": "Commons", "proactive": "do"}

    def close(self) -> None:
        pass


_PASS_CHECK = (
    "import sys\n"
    "sys.exit(0)\n"
)


class TestCdlPhase3GrowthAndAudit(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": str(self.root / "home"), "HARNESS_DATA": str(self.root / "data")},
        )
        self._env.start()
        from harness_agent.memory.state import Identity

        self.identity = Identity("default")

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _life(self, *, clock=None, chat=None):
        from harness_agent.runtime.life import Life

        life = Life(
            self.identity,
            model=lambda: (chat or Recorder([])),
            tasks=lambda row: NoTasks(),
            clock=clock or _Clock(),
            orient_on_start=False,
        )
        life.start()
        return life

    def _add_exec_skill(
        self,
        life,
        name: str,
        *,
        description: str = "test executable skill",
        achieves: str | None = None,
        params: dict | None = None,
        assert_pre: list | None = None,
        effects: list[str] | None = None,
        check: dict | None = None,
        check_code: str | None = None,
        steps: dict | None = None,
    ) -> dict:
        spec = {
            "name": name,
            "description": description,
            "body": f"# {name}\n\nExecutable test skill.",
            "code": f"def main(event=None, **args):\n    return {{'ok': True, 'skill': {name!r}, 'args': args}}\n",
            "test": f"import {name}\nres = {name}.main(event={{'kind': 'test'}})\nassert res['ok'] is True\n",
        }
        if achieves is not None:
            spec["achieves"] = achieves
        if params is not None:
            spec["params"] = params
        if assert_pre is not None:
            spec["assert_pre"] = assert_pre
        if effects is not None:
            spec["effects"] = effects
        if check is not None:
            spec["check"] = check
        if check_code is not None:
            spec["check_code"] = check_code
        if steps is not None:
            spec["steps"] = steps
        res = life.learning.learn_skill("main", spec)
        self.assertTrue(res.get("learned"), f"failed to learn skill {name}: {res}")
        return res

    # 1. Dual-Index Growth at fallback (editable sibling -> Selector narrower-first, join, preview, guard)
    def test_01_dual_index_fallback_wraps_editable_same_achieves_narrower_first(self):
        life = self._life()
        try:
            self._add_exec_skill(
                life,
                "merge_pr_general",
                achieves="pr.merged(repo, branch)",
                params={"repo": "string", "branch": "string"},
            )
            self._add_exec_skill(
                life,
                "merge_pr_fast",
                achieves="PR.MERGED(r, b)",
                params={"r": "string", "b": "string"},
            )
            self._add_exec_skill(
                life,
                "merge_pr_urgent",
                achieves="pr.merged(repo, branch)",
                params={"repo": "string", "branch": "string"},
            )

            # Mount broader general rule under awake_own
            base = life.tree.evolve(
                authority="own",
                op="add",
                name="rule_merge_general",
                about="ci.passed -> merge_pr_general",
                when={"event": "ci.passed"},
                do={"skill": "merge_pr_general"},
                parent="awake_own",
                before="paced_own",
                skills={r["name"]: r for r in life.learning.skills()},
            )
            self.assertEqual(base["parent"], "awake_own")
            commits_before = len(life.tree.git_log(limit=50))

            # Preview dual-index growth anchored to fallback `unhandled_world` (no live mutation)
            life._last_matched_leaf["main"] = "unhandled_world"
            prev = life.tree_evolve(
                "main",
                {
                    "op": "preview",
                    "preview_op": "add",
                    "name": "rule_merge_fast",
                    "about": "ci.passed in repo_fast -> merge_pr_fast",
                    "when": {"event": "ci.passed", "place": "repo_fast"},
                    "do": {"skill": "merge_pr_fast"},
                },
            )
            self.assertTrue(prev.get("valid"))
            self.assertEqual(prev.get("growth_mode"), "goal_wrap")
            self.assertEqual(prev.get("goal_sibling"), "rule_merge_general")
            self.assertEqual(prev.get("achieves"), "PR.MERGED(r, b)")
            self.assertIsNone(life.tree.node("rule_merge_fast"), "preview must not mutate live tree")

            # Fallback-narrowing guard MUST still reject bare always/wildcard even with same achieves
            bad_res = life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "rule_merge_too_broad",
                    "when": {"event": "*"},
                    "do": {"skill": "merge_pr_fast"},
                },
            )
            self.assertIn("error", bad_res)
            self.assertIsNone(life.tree.node("rule_merge_too_broad"))

            # Real dual-index add at fallback -> atomic Selector wrapping narrower new leaf first
            added = life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "rule_merge_fast",
                    "about": "ci.passed in repo_fast -> merge_pr_fast",
                    "when": {"event": "ci.passed", "place": "repo_fast"},
                    "do": {"skill": "merge_pr_fast"},
                },
            )
            self.assertIn("added", added)
            row = added["added"]
            self.assertEqual(row.get("growth_mode"), "goal_wrap")
            self.assertEqual(row.get("goal_sibling"), "rule_merge_general")
            wrapper_name = row.get("wrapper")
            self.assertTrue(wrapper_name)
            self.assertEqual(len(life.tree.git_log(limit=50)), commits_before + 1)
            self.assertTrue(life.tree.git_status()["clean"])

            wrapper = life.tree.node(wrapper_name)
            self.assertEqual(wrapper["kind"], "selector")
            self.assertEqual(wrapper["parent"], "awake_own")
            new_leaf = life.tree.node("rule_merge_fast")
            old_leaf = life.tree.node("rule_merge_general")
            self.assertEqual(new_leaf["parent"], wrapper_name)
            self.assertEqual(old_leaf["parent"], wrapper_name)
            self.assertLess(float(new_leaf["order"]), float(old_leaf["order"]))

            # Live judge routes narrow repo_fast to merge_pr_fast and other places to merge_pr_general
            v_fast = life._view({"kind": "ci.passed", "scope": "world", "place": "repo_fast", "data": {}})
            v_other = life._view({"kind": "ci.passed", "scope": "world", "place": "repo_other", "data": {}})
            self.assertEqual(life.tree.judge(v_fast, record_use=False)["node"], "rule_merge_fast")
            self.assertEqual(life.tree.judge(v_other, record_use=False)["node"], "rule_merge_general")

            # 3rd same-achieves leaf joins the dedicated goal Selector without redundant nesting
            third = life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "rule_merge_urgent",
                    "when": {"event": "ci.passed", "place": "repo_fast", "match": {"priority": "urgent"}},
                    "do": {"skill": "merge_pr_urgent"},
                },
            )
            third_row = third["added"]
            self.assertEqual(third_row.get("growth_mode"), "goal_selector_join")
            self.assertEqual(third_row.get("wrapper"), wrapper_name)
            self.assertEqual(life.tree.node("rule_merge_urgent")["parent"], wrapper_name)
            self.assertLess(
                float(life.tree.node("rule_merge_urgent")["order"]),
                float(life.tree.node("rule_merge_fast")["order"]),
            )

            # Reverse narrowness test: existing leaf is narrower than newly added fallback leaf
            self._add_exec_skill(life, "deploy_narrow", achieves="svc.deployed(env)")
            self._add_exec_skill(life, "deploy_broad", achieves="svc.deployed(env)")
            life.tree.evolve(
                authority="own",
                op="add",
                name="rule_deploy_narrow",
                when={"event": "deploy.ready", "place": "prod", "match": {"tier": "hotfix"}},
                do={"skill": "deploy_narrow"},
                parent="awake_own",
                before="paced_own",
                skills={r["name"]: r for r in life.learning.skills()},
            )
            broad_res = life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "rule_deploy_broad",
                    "when": {"event": "deploy.ready", "place": "prod"},
                    "do": {"skill": "deploy_broad"},
                },
            )["added"]
            self.assertEqual(broad_res.get("growth_mode"), "goal_wrap")
            d_wrap = broad_res.get("wrapper")
            self.assertEqual(life.tree.node("rule_deploy_narrow")["parent"], d_wrap)
            self.assertEqual(life.tree.node("rule_deploy_broad")["parent"], d_wrap)
            self.assertLess(
                float(life.tree.node("rule_deploy_narrow")["order"]),
                float(life.tree.node("rule_deploy_broad")["order"]),
                "narrower existing sibling must stay before broader new leaf inside Selector",
            )
            v_hotfix = life._view({"kind": "deploy.ready", "scope": "world", "place": "prod", "data": {"tier": "hotfix"}})
            self.assertEqual(life.tree.judge(v_hotfix, record_use=False)["node"], "rule_deploy_narrow")
        finally:
            life.close()

    # 2. Protected same-achieves sibling preservation + no-match fallback + explicit placement compat
    def test_02_dual_index_fallback_preserves_protected_sibling_and_explicit_compat(self):
        life = self._life()
        try:
            self._add_exec_skill(life, "triage_owner_skill", achieves="ticket.triaged(id)")
            self._add_exec_skill(life, "triage_agent_skill", achieves="ticket.triaged(id)")
            self._add_exec_skill(life, "unique_goal_skill", achieves="report.archived(id)")
            skills_map = {r["name"]: r for r in life.learning.skills()}

            # Owner-authored protected leaf inside `awake_own` Selector
            owner_leaf = life.tree.evolve(
                authority="owner",
                op="add",
                name="owner_triage_rule",
                when={"event": "ticket.opened"},
                do={"skill": "triage_owner_skill"},
                parent="awake_own",
                before="paced_own",
                skills=skills_map,
                origin={"by": "owner"},
            )
            orig_owner_parent = owner_leaf["parent"]
            orig_owner_order = float(owner_leaf["order"])

            # Agent adds a same-achieves rule anchored at fallback `unhandled_world`
            life._last_matched_leaf["main"] = "unhandled_world"
            agent_added = life.tree.evolve(
                authority="own",
                op="add",
                name="agent_triage_urgent",
                when={"event": "ticket.opened", "match": {"sev": "p0"}},
                do={"skill": "triage_agent_skill"},
                anchor_leaf="unhandled_world",
                skills=skills_map,
            )
            self.assertEqual(agent_added.get("growth_mode"), "goal_before_protected")
            self.assertEqual(agent_added.get("goal_sibling"), "owner_triage_rule")
            self.assertEqual(agent_added["parent"], orig_owner_parent)
            self.assertLess(float(agent_added["order"]), orig_owner_order)

            # Owner leaf MUST remain completely untouched (not wrapped, same parent & order)
            after_owner = life.tree.node("owner_triage_rule")
            self.assertEqual(after_owner["parent"], orig_owner_parent)
            self.assertEqual(float(after_owner["order"]), orig_owner_order)
            self.assertEqual((after_owner.get("origin") or {}).get("by"), "owner")

            # No same-achieves sibling -> standard PR #490 before_anchor on unhandled_world
            no_match = life.tree.evolve(
                authority="own",
                op="add",
                name="rule_unique_report",
                when={"event": "report.ready", "place": "docs"},
                do={"skill": "unique_goal_skill"},
                anchor_leaf="unhandled_world",
                skills=skills_map,
            )
            self.assertEqual(no_match.get("growth_mode"), "before_anchor")
            self.assertEqual(no_match["parent"], life.tree.node("unhandled_world")["parent"])
            self.assertLess(float(no_match["order"]), float(life.tree.node("unhandled_world")["order"]))

            # Explicit parent/before placement remains 100% backward-compatible (bypasses dual-index)
            explicit_res = life.tree.evolve(
                authority="own",
                op="add",
                name="explicit_triage_rule",
                when={"event": "ticket.opened", "place": "sandbox"},
                do={"skill": "triage_agent_skill"},
                parent="dispatch",
                before="named",
                skills=skills_map,
            )
            self.assertEqual(explicit_res.get("growth_mode"), "explicit")
            self.assertEqual(explicit_res["parent"], "dispatch")
        finally:
            life.close()

    # 3. PolicyCompiler.distill() requires check_status == "achieved" + dual-index alignment
    def test_03_distill_requires_check_status_achieved_and_aligns_dual_index(self):
        life = self._life()
        try:
            self._add_exec_skill(
                life,
                "checked_release",
                achieves="release.published(pkg)",
                check={"kind": "program", "script": "check.py"},
                check_code=_PASS_CHECK,
            )
            self._add_exec_skill(
                life,
                "checked_release_alt",
                achieves="release.published(pkg)",
                check={"kind": "program", "script": "check.py"},
                check_code=_PASS_CHECK,
            )
            self._add_exec_skill(
                life,
                "legacy_unchecked",
                description="skill without CDL check",
            )

            # Mount checked_release_alt as an editable soft leaf to verify dual-index alignment in distill()
            life.tree.evolve(
                authority="own",
                op="add",
                name="rule_release_alt",
                when={"event": "release.manual"},
                do={"skill": "checked_release_alt"},
                parent="awake_own",
                before="paced_own",
                skills={r["name"]: r for r in life.learning.skills()},
            )

            # Append non-achieved traces for checked_release: bare done (`none`), `unachieved`, `pending`, `check_disputed`
            for status in ("none", "none", "none", "unachieved", "unachieved", "pending", "pending", "check_disputed", "check_disputed"):
                life.compiler.trace.append({
                    "time": life.clock(),
                    "chat": "main",
                    "place": "pkg_repo",
                    "trigger_node": "unhandled_world",
                    "matched_path": ["root", "dispatch", "awake_own", "paced_own", "unhandled_world"],
                    "event_kind": "release.requested",
                    "decision": "acted",
                    "skills_used": ["checked_release"],
                    "check_status": status,
                })

            # Append 2 bare-done (`none`) traces for unchecked legacy skill -> MUST still distill
            for _ in range(2):
                life.compiler.trace.append({
                    "time": life.clock(),
                    "chat": "main",
                    "place": "pkg_repo",
                    "trigger_node": "unhandled_world",
                    "event_kind": "legacy.ping",
                    "decision": "acted",
                    "skills_used": ["legacy_unchecked"],
                    "check_status": "none",
                })

            res1 = life.compiler.distill()
            self.assertIn("auto_legacy_unchecked_pkg_repo", res1["compiled"])
            self.assertNotIn("auto_checked_release_pkg_repo", res1["compiled"])
            self.assertIsNone(life.tree.node("auto_checked_release_pkg_repo"))

            # Mixed precision check: 2 achieved + 2 unachieved (50% < 80%) on another event -> rejected by replay_check
            for status in ("achieved", "achieved", "unachieved", "unachieved"):
                life.compiler.trace.append({
                    "time": life.clock(),
                    "chat": "main",
                    "place": "flaky_repo",
                    "trigger_node": "unhandled_world",
                    "event_kind": "release.flaky",
                    "decision": "acted",
                    "skills_used": ["checked_release"],
                    "check_status": status,
                })
            res_flaky = life.compiler.distill()
            self.assertNotIn("auto_checked_release_flaky_repo", res_flaky["compiled"])
            self.assertTrue(
                any(r["name"] == "auto_checked_release_flaky_repo" for r in res_flaky["rejected"]),
                f"expected low-achieve-precision rejection, got {res_flaky}",
            )

            # Now clean event stream with 2 `achieved` + 1 `pending` (pending stays out of denominator!) -> MUST distill
            # AND dual-index align into a shared Selector with `rule_release_alt`!
            for status in ("achieved", "achieved", "pending"):
                life.compiler.trace.append({
                    "time": life.clock(),
                    "chat": "main",
                    "place": "clean_repo",
                    "trigger_node": "unhandled_world",
                    "matched_path": ["root", "dispatch", "awake_own", "paced_own", "unhandled_world"],
                    "event_kind": "release.clean",
                    "decision": "acted",
                    "skills_used": ["checked_release"],
                    "check_status": status,
                })
            res2 = life.compiler.distill()
            self.assertIn("auto_checked_release_clean_repo", res2["compiled"])
            distilled_node = life.tree.node("auto_checked_release_clean_repo")
            alt_node = life.tree.node("rule_release_alt")
            self.assertIsNotNone(distilled_node)
            self.assertEqual(
                distilled_node["parent"],
                alt_node["parent"],
                "distilled same-achieves skill must dual-index wrap with existing same-achieves sibling",
            )
            parent_sel = life.tree.node(distilled_node["parent"])
            self.assertEqual(parent_sel["kind"], "selector")
            self.assertNotEqual(parent_sel["name"], "awake_own")
        finally:
            life.close()

    # 4. Deterministic CDL topology audit findings: same_goal_scattered, effect_conflict, check_health_warnings
    def test_04_topology_audit_cdl_findings_scattered_conflict_and_check_health(self):
        life = self._life()
        try:
            # A. Two skills sharing same achieves mounted across different branches -> same_goal_scattered
            self._add_exec_skill(life, "sync_a", achieves="repo.synced(name)")
            self._add_exec_skill(life, "sync_b", achieves="repo.synced(name)")

            # B. Sequential effect conflicts (both BT Sequence and composite skill steps)
            self._add_exec_skill(
                life,
                "dirty_step",
                effects=["git_clean.clean = false"],
            )
            self._add_exec_skill(
                life,
                "restore_clean_step",
                effects=["git_clean.clean = true"],
            )
            self._add_exec_skill(
                life,
                "release_step",
                assert_pre=[{"kind": "observe", "verb": "git_clean", "expect": {"clean": True}}],
            )
            self._add_exec_skill(
                life,
                "close_pr_step",
                effects=["pr.state = CLOSED"],
            )
            self._add_exec_skill(
                life,
                "merge_pr_step",
                assert_pre=[{"kind": "observe", "verb": "read_pr_status", "expect": {"state": "OPEN"}}],
            )
            self._add_exec_skill(
                life,
                "ci_fail_step",
                effects=["ci.state = FAILED"],
            )
            self._add_exec_skill(
                life,
                "workflow_conflict_skill",
                steps={"sequential": [{"skill": "close_pr_step"}, {"skill": "merge_pr_step"}]},
            )
            self._add_exec_skill(
                life,
                "workflow_unrelated_prefix",
                steps={"sequential": [{"skill": "ci_fail_step"}, {"skill": "merge_pr_step"}]},
            )

            skills_map = {r["name"]: r for r in life.learning.skills()}

            # Build tree with scattered same-goal leaves AND a conflicting BT Sequence
            life.tree.evolve(
                authority="own",
                op="batch",
                skills=skills_map,
                ops=[
                    {"op": "add", "name": "branch_left", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "branch left"},
                    {"op": "add", "name": "branch_right", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "branch right"},
                    {"op": "add", "name": "leaf_sync_a", "kind": "leaf", "parent": "branch_left",
                     "when": {"event": "repo.push", "place": "a"}, "do": {"skill": "sync_a"}, "about": "sync a"},
                    {"op": "add", "name": "leaf_sync_b", "kind": "leaf", "parent": "branch_right",
                     "when": {"event": "repo.push", "place": "b"}, "do": {"skill": "sync_b"}, "about": "sync b"},
                    {"op": "add", "name": "seq_deploy", "kind": "sequence", "parent": "awake_own",
                     "before": "paced_own", "when": {"event": "deploy.go"}, "about": "deploy sequence"},
                    {"op": "add", "name": "seq_dirty", "kind": "leaf", "parent": "seq_deploy",
                     "when": {"always": True}, "do": {"skill": "dirty_step"}, "about": "dirty"},
                    {"op": "add", "name": "seq_release", "kind": "leaf", "parent": "seq_deploy",
                     "when": {"always": True}, "do": {"skill": "release_step"}, "about": "release"},
                ],
            )

            # C. check_health_warnings threshold cases:
            #    - disputed >= 2 (count threshold) -> warn
            #    - disputed=1, checked=1 (50% > 25%, denom=2) -> warn
            #    - disputed=1, checked=3 (25%, not > 25%, count < 2) -> NO warn
            #    - disputed=1, checked=0 (denom=1 < 2, count < 2) -> NO warn
            skills_with_checks = {
                **skills_map,
                "chk_count_warn": {
                    "name": "chk_count_warn", "archived": False, "achieves": "job.done(id)",
                    "check": {"kind": "program", "script": "check.py"},
                    "check_disputed": 2, "checked": 10,
                },
                "chk_ratio_warn": {
                    "name": "chk_ratio_warn", "archived": False,
                    "check": {"kind": "observe", "verb": "status"},
                    "check_disputed": 1, "checked": 1,
                },
                "chk_boundary_ok": {
                    "name": "chk_boundary_ok", "archived": False,
                    "check_disputed": 1, "checked": 3,
                },
                "chk_single_ok": {
                    "name": "chk_single_ok", "archived": False,
                    "check_disputed": 1, "checked": 0,
                },
            }

            audit = life.tree.topology_audit(skills=skills_with_checks)
            self.assertTrue(audit["has_findings"])

            # Verify same_goal_scattered
            scattered = audit["same_goal_scattered"]
            self.assertEqual(len(scattered), 1)
            self.assertEqual(scattered[0]["achieves"], "repo.synced(name)")
            self.assertEqual(scattered[0]["nodes"], ["leaf_sync_a", "leaf_sync_b"])
            self.assertEqual(scattered[0]["skills"], ["sync_a", "sync_b"])
            self.assertEqual(scattered[0]["recommendation"], "group_in_selector_or_consolidate")

            # Verify effect_conflict (BOTH bt_sequence AND skill_steps, ZERO false positive on unrelated prefix)
            conflicts = audit["effect_conflict"]
            sources = {(c["source"], c["container"], c["earlier_skill"], c["later_skill"]) for c in conflicts}
            self.assertIn(("bt_sequence", "seq_deploy", "dirty_step", "release_step"), sources)
            self.assertIn(("skill_steps", "workflow_conflict_skill", "close_pr_step", "merge_pr_step"), sources)
            self.assertNotIn(("skill_steps", "workflow_unrelated_prefix", "ci_fail_step", "merge_pr_step"), sources)

            # Verify check_health_warnings
            warns = {w["skill"]: w for w in audit["check_health_warnings"]}
            self.assertEqual(set(warns.keys()), {"chk_count_warn", "chk_ratio_warn"})
            self.assertTrue(warns["chk_count_warn"]["check_needs_repair"])
            self.assertEqual(warns["chk_count_warn"]["recommendation"], "check_needs_repair")
            self.assertEqual(warns["chk_count_warn"]["action"], "repair_check_do_not_demote_skill")
            self.assertEqual(warns["chk_ratio_warn"]["dispute_ratio"], 0.5)

            # Now group scattered leaves into one Selector AND insert restoring step in seq_deploy -> both clear!
            life.tree.evolve(
                authority="own",
                op="batch",
                skills=skills_map,
                ops=[
                    {"op": "move", "name": "leaf_sync_b", "parent": "branch_left"},
                    {"op": "add", "name": "seq_restore", "kind": "leaf", "parent": "seq_deploy",
                     "before": "seq_release", "when": {"always": True}, "do": {"skill": "restore_clean_step"},
                     "about": "restore clean"},
                ],
            )
            audit_after = life.tree.topology_audit(skills=skills_map)
            self.assertEqual(audit_after["same_goal_scattered"], [])
            bt_conflicts_after = [c for c in audit_after["effect_conflict"] if c["source"] == "bt_sequence"]
            self.assertEqual(bt_conflicts_after, [])
        finally:
            life.close()

    # 5. End-to-end propagation: read-only doctor + CLI, life__state (L4 privacy), API dream/review, ACP dream/quiet_review
    def test_05_propagation_doctor_state_l4_privacy_api_and_acp_dream_quiet_review(self):
        from harness_agent.tree.migration import doctor
        from harness_agent.runtime.life import Job

        life = self._life()
        try:
            self._add_exec_skill(life, "goal_s1", achieves="artifact.published(id)")
            self._add_exec_skill(life, "goal_s2", achieves="artifact.published(id)")
            self._add_exec_skill(life, "step_break", effects=["git_clean.clean = false"])
            self._add_exec_skill(
                life,
                "step_need_clean",
                assert_pre=[{"kind": "observe", "verb": "git_clean", "expect": {"clean": True}}],
            )
            self._add_exec_skill(
                life,
                "buggy_check_prog",
                achieves="cache.warmed(env)",
                check={"kind": "program", "script": "check.py"},
                check_code=_PASS_CHECK,
            )

            # Record 2 unachieved runs and dispute both -> check_disputed == 2 -> check_health_warnings
            for _ in range(2):
                life.learning.record_skill_use("buggy_check_prog", True, check_status="unachieved", has_check=True)
                disp = life.learning.record_check_dispute("buggy_check_prog", reason="verified via read-only observe")
                self.assertTrue(disp.get("ok"))

            skills_map = {r["name"]: r for r in life.learning.skills()}
            life.tree.evolve(
                authority="own",
                op="batch",
                skills=skills_map,
                ops=[
                    {"op": "add", "name": "grp_1", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "grp 1"},
                    {"op": "add", "name": "grp_2", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "grp 2"},
                    {"op": "add", "name": "pub_1", "kind": "leaf", "parent": "grp_1",
                     "when": {"event": "art.a"}, "do": {"skill": "goal_s1"}, "about": "pub 1"},
                    {"op": "add", "name": "pub_2", "kind": "leaf", "parent": "grp_2",
                     "when": {"event": "art.b"}, "do": {"skill": "goal_s2"}, "about": "pub 2"},
                    {"op": "add", "name": "seq_bad", "kind": "sequence", "parent": "awake_own",
                     "before": "paced_own", "when": {"event": "build.go"}, "about": "seq bad"},
                    {"op": "add", "name": "seq_b1", "kind": "leaf", "parent": "seq_bad",
                     "when": {"always": True}, "do": {"skill": "step_break"}, "about": "break"},
                    {"op": "add", "name": "seq_b2", "kind": "leaf", "parent": "seq_bad",
                     "when": {"always": True}, "do": {"skill": "step_need_clean"}, "about": "need"},
                ],
            )

            def _assert_all_three_cdl_findings(ta: dict, where: str) -> None:
                self.assertIsInstance(ta, dict, f"{where}: topology_audit missing")
                self.assertTrue(ta.get("has_findings"), f"{where}: has_findings must be True")
                self.assertEqual(len(ta.get("same_goal_scattered") or []), 1, f"{where}: same_goal_scattered")
                self.assertEqual(len(ta.get("effect_conflict") or []), 1, f"{where}: effect_conflict")
                warns = ta.get("check_health_warnings") or []
                self.assertTrue(
                    any(w.get("skill") == "buggy_check_prog" and w.get("check_needs_repair") for w in warns),
                    f"{where}: check_health_warnings missing buggy_check_prog: {warns}",
                )

            # 1. migration.doctor() is read-only and returns all 3 CDL findings
            head_before = life.tree.git.head_sha()
            doc = doctor(self.identity)
            self.assertEqual(life.tree.git.head_sha(), head_before)
            self.assertTrue(doc["git_clean"])
            _assert_all_three_cdl_findings(doc.get("topology_audit"), "migration.doctor")

            # 2. life__state: private exposes full CDL audit; shared room strictly redacts/omits (L4)
            priv_state = life.state_snapshot("main")
            _assert_all_three_cdl_findings(priv_state.get("topology_audit"), "life__state(private)")
            _assert_all_three_cdl_findings(
                (priv_state.get("schema_health") or {}).get("topology_audit"),
                "life__state(private).schema_health",
            )
            priv_skill_row = next(s for s in priv_state["skills"] if s["name"] == "buggy_check_prog")
            self.assertTrue(priv_skill_row.get("check_needs_repair"))
            self.assertEqual(priv_skill_row.get("achieves"), "cache.warmed(env)")

            life.places["commons"] = _FakeRoomPlace("commons")
            room_chat = "place-commons-room-lounge"
            life.chats.ensure(room_chat, kind="place", place="commons", thing="commons:lounge", title="#lounge")
            shared_state = life.state_snapshot(room_chat)
            self.assertNotIn("topology_audit", shared_state)
            if isinstance(shared_state.get("schema_health"), dict):
                self.assertNotIn("topology_audit", shared_state["schema_health"])
            shared_skill_row = next(s for s in shared_state["skills"] if s["name"] == "buggy_check_prog")
            self.assertNotIn("check_needs_repair", shared_skill_row)

            # 3. API consolidate_topology() receives all 3 CDL findings + updated prompt instructions
            api_topo_calls = []
            orig_ask = life.learning._ask
            def _capture_ask(system, content, chat):
                api_topo_calls.append((system, json.loads(content), chat))
                return {"noop": True}
            life.learning._ask = _capture_ask
            try:
                life.learning.consolidate_topology(life.clock())
            finally:
                life.learning._ask = orig_ask
            self.assertEqual(len(api_topo_calls), 1)
            sys_prompt, body, _ = api_topo_calls[0]
            _assert_all_three_cdl_findings(body.get("topology_audit"), "API consolidate_topology")
            self.assertIn("same_goal_scattered", sys_prompt)
            self.assertIn("effect_conflict", sys_prompt)
            self.assertIn("check_health_warnings", sys_prompt)

            # 4. API Learning.review() exposes topology_audit in private chat, omits in shared room
            api_rev_calls = []
            life.learning._ask = lambda s, c, ch: (api_rev_calls.append((ch, json.loads(c))), {"propose": "nothing"})[1]
            try:
                life.chats.record("main", "say", text="hello")
                life.chats.record(room_chat, "say", text="hello room")
                life.learning.review("main")
                life.learning.review(room_chat)
            finally:
                life.learning._ask = orig_ask
            self.assertEqual(len(api_rev_calls), 2)
            _assert_all_three_cdl_findings(api_rev_calls[0][1]["you_know"].get("topology_audit"), "API review(private)")
            self.assertNotIn("topology_audit", api_rev_calls[1][1]["you_know"])

            # 5. ACP dream() + submit_quiet_dream + quiet_review parity + shared-room L4 redaction
            orig_uses_acp = life.learning._uses_acp_backend
            life.learning._uses_acp_backend = lambda: True
            submitted_jobs = []
            orig_submit = life._submit
            life._submit = lambda job, persist=True: submitted_jobs.append(job)
            try:
                life.learning.dream()
            finally:
                life.learning._uses_acp_backend = orig_uses_acp
                life._submit = orig_submit

            dream_jobs = [j for j in submitted_jobs if j.data.get("dream_only")]
            self.assertEqual(len(dream_jobs), 1)
            _assert_all_three_cdl_findings(dream_jobs[0].data.get("topology_audit"), "ACP submit_quiet_dream")

            dream_wakes = []
            review_wakes = []
            fake_sess = mock.MagicMock()
            fake_sess.wake.side_effect = lambda why, evs, silent_only=False: (
                dream_wakes.append(evs[0]) if evs and evs[0]["kind"] == "learning.consolidate_ready"
                else review_wakes.append(evs[0])
            )
            orig_session_fn = life._session
            life._session = lambda c: fake_sess
            try:
                life._run("main", dream_jobs[0])
                life._run("main", Job("wake", "main", why=["quiet learning review"], whose="own",
                                      node="quiet_review", review_only=True))
                life._run(room_chat, Job("wake", room_chat, why=["quiet learning review"], whose="own",
                                         node="quiet_review", review_only=True))
            finally:
                life._session = orig_session_fn

            self.assertEqual(len(dream_wakes), 1)
            _assert_all_three_cdl_findings(dream_wakes[0]["data"].get("topology_audit"), "ACP dream_ev")
            self.assertIn("same_goal_scattered", dream_wakes[0]["data"]["instructions"])
            self.assertIn("check_health_warnings", dream_wakes[0]["data"]["instructions"])

            self.assertEqual(len(review_wakes), 2)
            _assert_all_three_cdl_findings(review_wakes[0]["data"].get("topology_audit"), "ACP quiet_review(private)")
            self.assertNotIn("topology_audit", review_wakes[1]["data"], "shared-room quiet_review must omit topology_audit")
        finally:
            life.close()

    # 6. L1 Goal-Aware Skill Listing (API & ACP prompt builders parity + shared-room privacy)
    def test_06_l1_goal_aware_skill_listing_api_and_acp_parity(self):
        life = self._life()
        try:
            self._add_exec_skill(
                life,
                "ship_pr_clean",
                description="Verify and merge a clean PR.",
                achieves="pr.merged_and_synced(repo, branch)",
            )
            self._add_exec_skill(
                life,
                "plain_helper",
                description="Simple utility without achieves.",
            )

            # Direct learning.notes parity (API native_agent=False vs ACP native_agent=True)
            api_notes = life.learning.notes("main", native_agent=False)
            acp_notes = life.learning.notes("main", native_agent=True)
            for label, txt in (("API", api_notes), ("ACP", acp_notes)):
                self.assertIn(
                    "- ship_pr_clean: Verify and merge a clean PR. [program | achieves: pr.merged_and_synced(repo, branch)]",
                    txt,
                    f"{label} notes missing compact achieves annotation",
                )
                self.assertIn(
                    "- plain_helper: Simple utility without achieves. [program]",
                    txt,
                    f"{label} notes must keep non-achieves skills compact without bloat",
                )
                self.assertNotIn("plain_helper: Simple utility without achieves. [program | achieves", txt)

            # End-to-end Session._turn_context() for API vs ACP + shared room isolation
            sess = life._session("main")
            with mock.patch.object(sess, "_uses_native_tools", return_value=False):
                ctx_api = sess._turn_context()
            sess._task_run = types.SimpleNamespace(native_agent=True, _system_prompt_delivery=None)
            try:
                with mock.patch.object(sess, "_uses_native_tools", return_value=True):
                    ctx_acp = sess._turn_context()
            finally:
                sess._task_run = None
            self.assertIn("achieves: pr.merged_and_synced(repo, branch)", ctx_api)
            self.assertIn("achieves: pr.merged_and_synced(repo, branch)", ctx_acp)

            life.places["commons"] = _FakeRoomPlace("commons")
            room_chat = "place-commons-room-lounge"
            life.chats.ensure(room_chat, kind="place", place="commons", thing="commons:lounge", title="#lounge")
            shared_sess = life._session(room_chat)
            shared_sess._task_run = types.SimpleNamespace(native_agent=True, _system_prompt_delivery=None)
            try:
                with mock.patch.object(shared_sess, "_uses_native_tools", return_value=True):
                    ctx_shared = shared_sess._turn_context()
            finally:
                shared_sess._task_run = None
            self.assertNotIn("pr.merged_and_synced(repo, branch)", ctx_shared)
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
