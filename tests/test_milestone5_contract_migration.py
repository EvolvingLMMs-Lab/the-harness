"""Milestone 5, contract-driven tree self-check and upgrade.

The upgrade no longer recognises old builtins by remembered values. The target of a required
plane node is its current seed definition; what the platform last wrote is read from the tree's
own Git history. These tests use made-up "old" values on purpose: nothing here or in the module
knows any past seed.

(a) A tree whose builtins the platform wrote under an older contract, with a custom node and an
    owner-edited builtin, upgrades on boot: untouched builtins become the target, the owner's
    edit is carried over clause by clause, the custom node is byte-identical, and the next boot
    changes nothing. When the target moves again the same tree follows it.
(b) Edits that collide with the contract are found, kept or merged minimally, and reported per
    node with their source and a field diff; static pacing an author put inside the competition
    is reported and left alone.
(c) A rewrite of a custom node that changes dispatch is refused with the tree untouched, and a
    failure after the swap restores every byte.
(d) The backup verifies and `rollback` returns the pre-upgrade bytes.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401

from harness_agent.memory import state
from harness_agent.tree import migration
from harness_agent.tree.reactions import Tree, check_condition, holds
from harness_agent.tree.tree_git import _run_git, write_node_file

MAINT = "evolution_blank_maintenance"
PROBE = "cognitive_world_probe"
ROOM = {"fact": "chat_place", "is": "study"}
OLD_GATE = {"fact": "chat_quiet_seconds", "gte": 4242}


def _tree_bytes(identity) -> dict[str, str]:
    tree_dir = identity.directory / "tree"
    files = [tree_dir / "manifest.json", *sorted((tree_dir / "nodes").glob("*.json"))]
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}


def _view(facts: dict, event: str = "") -> dict:
    return {"event": {"kind": event, "scope": "world", "data": {}, "own": False}, "facts": facts, "now": 1.0}


class ContractMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name})
        patch.start()
        self.addCleanup(patch.stop)

    def _old_platform_tree(self, name: str):
        """A tree whose maintenance and probe builtins were written by the platform under an
        older contract (system-authored commit), plus one custom leaf."""
        ident = state.create(name)
        tree = Tree(ident)
        tree_dir = ident.directory / "tree"
        target = migration._CANONICAL_ALL_BY_NAME
        old_maint = json.loads(json.dumps(target[MAINT]))
        old_maint["decorator"] = {"cooldown": 777.0}
        gated = next(c for c in old_maint["when"]["any"] if "all" in c)
        gated["all"] = [c for c in gated["all"] if c.get("fact") != "chat_quiet_seconds"] + [OLD_GATE]
        old_probe = json.loads(json.dumps(target[PROBE]))
        old_probe.pop("tags", None)
        write_node_file(tree_dir, old_maint)
        write_node_file(tree_dir, old_probe)
        tree.git.commit_all("seed layer of an older release", author="system")
        tree = Tree(ident)
        tree.add("custom_ping_quiet", when={"event": "world.custom_ping"}, do={"nothing": True},
                 about="agent-grown leaf", parent="awake_own", authority="own")
        return ident, old_maint

    def _owner_adds_room(self, ident) -> None:
        tree = Tree(ident)
        when = json.loads(json.dumps(tree.node(MAINT)["when"]))
        next(c for c in when["any"] if "all" in c)["all"].append(ROOM)
        tree.edit(MAINT, when=when, authority="owner")

    # (a) -----------------------------------------------------------------------------------
    def test_fresh_tree_has_nothing_to_change(self) -> None:
        ident = state.create("m5-fresh")
        Tree(ident)
        doc = migration.doctor(ident)
        self.assertEqual((doc["status"], doc["outdated_nodes"], doc["contract_findings"]), ("current", [], []))
        self.assertIsNone(migration.auto_upgrade_if_eligible(ident))

    def test_old_platform_tree_upgrades_on_boot_and_keeps_the_owner_edit(self) -> None:
        ident, _old = self._old_platform_tree("m5-boot")
        self._owner_adds_room(ident)
        custom_before = (ident.directory / "tree" / "nodes" / "custom_ping_quiet.json").read_bytes()

        doc = migration.doctor(ident)
        self.assertEqual(doc["status"], "upgrade_available")
        by_node = {f["node"]: f for f in doc["contract_findings"]}
        self.assertEqual((by_node[PROBE]["source"], by_node[PROBE]["action"]), ("builtin", "replace"))
        self.assertEqual((by_node[MAINT]["source"], by_node[MAINT]["action"]), ("owner", "merge"))

        report = migration.auto_upgrade_if_eligible(ident)
        self.assertTrue(report and report.get("ok"), report)
        tree = Tree(ident)
        target = migration._CANONICAL_ALL_BY_NAME
        # untouched builtin: exactly the target
        self.assertEqual(
            {f: tree.node(PROBE).get(f) for f in migration._CONTRACT_FIELDS},
            {f: target[PROBE].get(f) for f in migration._CONTRACT_FIELDS},
        )
        # owner-edited builtin: contract applied around the edit
        maint = tree.node(MAINT)
        gated = next(c for c in maint["when"]["any"] if "all" in c)["all"]
        self.assertIn(ROOM, gated)
        self.assertNotIn(OLD_GATE, gated)
        self.assertEqual(maint.get("decorator"), target[MAINT].get("decorator"))
        target_gated = next(c for c in target[MAINT]["when"]["any"] if "all" in c)["all"]
        self.assertCountEqual([c for c in gated if c != ROOM], target_gated)
        # custom node untouched, each change reported with its source and a field diff
        self.assertEqual((ident.directory / "tree" / "nodes" / "custom_ping_quiet.json").read_bytes(), custom_before)
        diffs = {d["node"]: d for d in report["node_diffs"]}
        self.assertEqual(diffs[MAINT]["source"], "owner")
        self.assertEqual(diffs[MAINT]["fields"]["decorator"]["before"], {"cooldown": 777.0})
        self.assertIn("when", diffs[MAINT]["fields"])
        self.assertTrue(migration.doctor(ident)["verified_backups"])
        # history still says: platform wrote the node, then the owner edited it
        log = _run_git(ident.directory / "tree", "log", "-2", "--format=%an|%s", "--", f"nodes/{MAINT}.json").stdout
        self.assertEqual(log.splitlines()[0].split("|")[0], "Owner")
        self.assertTrue(log.splitlines()[1].split("|")[1].startswith("upgrade:"))
        # so the next boot finds nothing to do and the owner's clause is still there
        self.assertEqual(migration.doctor(ident)["status"], "current")
        self.assertIsNone(migration.auto_upgrade_if_eligible(ident))
        self.assertIn(ROOM, next(c for c in Tree(ident).node(MAINT)["when"]["any"] if "all" in c)["all"])

    def test_the_same_tree_follows_the_target_when_the_seed_drops_its_static_gates(self) -> None:
        ident, _old = self._old_platform_tree("m5-follow")
        self._owner_adds_room(ident)
        self.assertTrue(migration.auto_upgrade_if_eligible(ident)["ok"])
        # The seed moves on: no quiet gate and no cooldown on maintenance, no static drive
        # threshold and no refractory on the probe. The migration is given no numbers.
        target = migration._CANONICAL_ALL_BY_NAME
        new_maint = json.loads(json.dumps(target[MAINT]))
        new_maint.pop("decorator", None)
        gated = next(c for c in new_maint["when"]["any"] if "all" in c)
        gated["all"] = [c for c in gated["all"] if c.get("fact") != "chat_quiet_seconds"]
        new_probe = json.loads(json.dumps(target[PROBE]))
        new_probe.pop("decorator", None)
        new_probe["when"]["all"] = [c for c in new_probe["when"]["all"] if "drive_gte" not in c]
        with mock.patch.dict(migration._CANONICAL_ALL_BY_NAME, {MAINT: new_maint, PROBE: new_probe}):
            report = migration.auto_upgrade_if_eligible(ident)
            self.assertTrue(report and report.get("ok"), report)
            tree = Tree(ident)
            self.assertEqual(tree.node(PROBE)["when"], new_probe["when"])
            self.assertIsNone(tree.node(PROBE).get("decorator"))
            maint = tree.node(MAINT)
            self.assertIsNone(maint.get("decorator"))
            self.assertNotIn("chat_quiet_seconds", json.dumps(maint["when"]))
            when = check_condition(maint["when"])
            facts = {"settled_unmaintained_episodes": 1, "asleep": False, "learning_mode": "on",
                     "busy": False, "has_pending_work": False}
            # the owner's room still bounds the situational branch, with the old gate gone
            self.assertTrue(holds(when, _view({**facts, "chat_place": "study"})))
            self.assertFalse(holds(when, _view({**facts, "chat_place": "lounge"})))
            self.assertEqual(migration.doctor(ident)["status"], "current")
            # the probe now answers world events ahead of the generic wake: reported, not refused
            self.assertGreater(report["behavior_changes"][PROBE]["newly_fires"], 0)
            self.assertIn("unhandled_world", report["behavior_consequences"])
        source = Path(migration.__file__).read_text(encoding="utf-8")
        self.assertNotIn("chat_quiet_seconds", source)
        self.assertFalse(hasattr(migration, "_is_upgradable_builtin_placeholder"))

    # (b) -----------------------------------------------------------------------------------
    def test_colliding_edits_are_found_kept_or_merged_minimally(self) -> None:
        ident, _old = self._old_platform_tree("m5-collide")
        tree = Tree(ident)
        # the agent re-paced the maintenance node itself and dropped a tag set on nothing else
        tree.edit(MAINT, decorator={"cooldown": 55.0}, authority="own")
        tree.add("paced_custom", when={"all": [{"event": "world.idle"}, {"drive_gte": 1.4}]},
                 do={"wake": True}, decorator={"refractory": 900.0}, about="agent's own paced branch",
                 parent="paced_own", authority="own")
        report = migration.upgrade(ident, dry_run=False)
        findings = {(f["node"], f["reason"]): f for f in report["contract_findings"]}
        maint = findings[(MAINT, "seed_contract")]
        self.assertEqual((maint["source"], maint["action"]), ("agent", "merge"))
        self.assertIn("decorator", maint["kept_fields"])
        self.assertIn("when", maint["fields"])       # the contract's part went in
        tree = Tree(ident)
        self.assertEqual(tree.node(MAINT)["decorator"], {"cooldown": 55.0})   # the agent's part stayed
        self.assertNotIn(OLD_GATE, next(c for c in tree.node(MAINT)["when"]["any"] if "all" in c)["all"])
        static = findings[("paced_custom", "static_gate_in_competition")]
        self.assertEqual((static["action"], sorted(static["gates"])), ("keep", ["drive_gte", "refractory"]))
        self.assertEqual(tree.node("paced_custom")["decorator"], {"refractory": 900.0})
        self.assertNotIn("paced_custom", report["updated_nodes"])

    def test_condition_merge_keeps_what_was_added_and_refuses_what_it_cannot_separate(self) -> None:
        base = {"any": [{"event": "e"}, {"all": [{"fact": "a", "gte": 1}, {"fact": "q", "gte": 9}]}]}
        target = {"any": [{"event": "e"}, {"all": [{"fact": "a", "gte": 1}]}]}
        wrapped = {"all": [{"fact": "room", "is": "x"}, base]}
        self.assertEqual(migration._merge_condition(wrapped, base, target),
                         {"all": [{"fact": "room", "is": "x"}, target]})
        inner = {"any": [{"event": "e"}, {"all": [{"fact": "a", "gte": 1}, {"fact": "q", "gte": 9}, {"fact": "room", "is": "x"}]}]}
        self.assertEqual(migration._merge_condition(inner, base, target),
                         {"any": [{"event": "e"}, {"all": [{"fact": "a", "gte": 1}, {"fact": "room", "is": "x"}]}]})
        removed_one = {"any": [{"all": [{"fact": "a", "gte": 1}, {"fact": "q", "gte": 9}]}]}   # edit dropped the event branch
        self.assertEqual(migration._merge_condition(removed_one, base, target), {"any": [{"all": [{"fact": "a", "gte": 1}]}]})
        rewritten = {"event": "something.else"}                                              # no shared structure
        self.assertIs(migration._merge_condition(rewritten, base, target), migration._NO_MERGE)

    # (c) -----------------------------------------------------------------------------------
    def test_a_rewrite_that_changes_dispatch_is_refused_and_an_equivalent_one_is_recorded(self) -> None:
        ident, _old = self._old_platform_tree("m5-gate")
        before = _tree_bytes(ident)
        head = Tree(ident).git.head_sha()

        def widen(name, node, _ctx):
            if name == "custom_ping_quiet":
                return {**node, "when": {"event": ["world.custom_ping", "intention.due"]}}
            return None

        with self.assertRaises(ValueError) as caught:
            migration.upgrade(ident, dry_run=False, adapters=[widen])
        self.assertIn("adapter rewrite changes dispatch", str(caught.exception))
        self.assertEqual(_tree_bytes(ident), before)
        self.assertEqual(Tree(ident).git.head_sha(), head)
        self.assertFalse((ident.directory / migration._UPGRADE_PENDING_NAME).exists())

        def same_meaning(name, node, _ctx):
            if name == "custom_ping_quiet":
                return {**node, "when": {"all": [{"event": "world.custom_ping"}]}}
            return None

        report = migration.upgrade(ident, dry_run=False, adapters=[same_meaning])
        self.assertEqual(report["adapted_nodes"], ["custom_ping_quiet"])
        diff = next(d for d in report["node_diffs"] if d["node"] == "custom_ping_quiet")
        self.assertEqual((diff["source"], diff["action"]), ("agent", "adapt"))
        self.assertEqual(diff["fields"]["when"]["after"], {"all": [{"event": "world.custom_ping"}]})

    def test_a_failure_after_the_swap_restores_every_byte(self) -> None:
        ident, _old = self._old_platform_tree("m5-atomic")
        self._owner_adds_room(ident)
        before = _tree_bytes(ident)
        head = Tree(ident).git.head_sha()
        real = migration.TreeGitRepo.commit_all

        def fail_on_reapply(repo, message, **kw):
            if message.startswith("reapply"):
                raise RuntimeError("disk full")
            return real(repo, message, **kw)

        with mock.patch.object(migration.TreeGitRepo, "commit_all", fail_on_reapply):
            with self.assertRaises(RuntimeError):
                migration.upgrade(ident, dry_run=False)
        self.assertEqual(_tree_bytes(ident), before)
        self.assertEqual(Tree(ident).git.head_sha(), head)
        self.assertFalse((ident.directory / migration._UPGRADE_PENDING_NAME).exists())
        self.assertEqual(migration.doctor(ident)["status"], "upgrade_available")

    # (d) -----------------------------------------------------------------------------------
    def test_backup_verifies_and_rollback_returns_the_old_bytes(self) -> None:
        ident, _old = self._old_platform_tree("m5-rollback")
        self._owner_adds_room(ident)
        before = _tree_bytes(ident)
        report = migration.upgrade(ident, dry_run=False)
        self.assertNotEqual(_tree_bytes(ident), before)
        self.assertIn(report["backup_id"], migration.doctor(ident)["verified_backups"])
        back = migration.rollback(ident, report["backup_id"])
        self.assertTrue(back.get("ok"), back)
        self.assertEqual(_tree_bytes(ident), before)


if __name__ == "__main__":
    unittest.main()
