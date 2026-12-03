"""Regression and contract tests for Skill proof/entrypoint/promotion chain and PolicyCompiler."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401

from test_agent_life import NoTasks, Recorder


class Clock:
    def __init__(self, start=1_700_000_000.0):
        self.now = float(start)

    def __call__(self):
        return self.now


class SkillAndPolicyCompilerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        from harness_agent.state import Identity

        self.identity = Identity("default")

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def _life(self, chat=None, clock=None):
        from harness_agent.life import Life

        life = Life(self.identity, model=lambda: (chat or Recorder([])), tasks=lambda row: NoTasks(),
                    clock=clock or Clock())
        life.start()
        return life

    def test_learn_skill_writes_revision_bound_proof_eligible_for_taskrun(self):
        from harness.runtime.learning.library import Library, eligible

        life = self._life()
        try:
            res = life.learning.learn_skill("main", {
                "name": "count_lines",
                "description": "Count lines in text",
                "body": "Counts newline-delimited lines.",
                "code": "def count_lines(event=None, text=''):\n    return {'lines': len(str(text).splitlines())}\n",
                "test": "assert count_lines(text='a\\nb')['lines'] == 2\n",
            })
            self.assertEqual(res["learned"], "count_lines")
            lib = Library(self.identity.library, ("notes", "skills", "reactive"), "provisional")
            snap = lib.capture()
            index = lib.index()
            entry = next(e for e in snap.entries if e.key == "skills/count_lines.py")
            row = index["skills/count_lines.py"]
            self.assertEqual(row["proof"]["revision"], entry.revision)
            self.assertTrue(eligible(entry, row, ("skills",), "provisional"))
        finally:
            life.close()

    def test_run_skill_supports_named_entrypoint_ast_readonly_gate_promotion_and_escalate(self):
        clock = Clock()
        life = self._life(clock=clock)
        try:
            proj = Path(self.folder.name) / "repo"
            proj.mkdir()
            life.connect("folder", id="repo", title="Repo", folder=str(proj), proactive="learn")

            # 1. Skill named after itself (no `main` function) that is strictly read-only
            res = life.learning.learn_skill("main", {
                "name": "inspect_event",
                "description": "Read-only event inspector",
                "body": "Inspects an event without writing.",
                "code": (
                    "def inspect_event(event):\n"
                    "    if (event.get('data') or {}).get('alert'):\n"
                    "        return {'escalate': 'critical alert detected'}\n"
                    "    return {'ok': True}\n"
                ),
                "test": "assert inspect_event({'data': {}})['ok'] is True\n",
            })
            self.assertEqual(res["learned"], "inspect_event")

            # 2. Skill that writes a file -> MUST be refused in default read-only (`learn`) folder
            res_w = life.learning.learn_skill("main", {
                "name": "write_file_skill",
                "description": "Writes a file",
                "body": "Writes a temp file.",
                "code": (
                    "def write_file_skill(event):\n"
                    "    open('out.txt', 'w').write('x')\n"
                    "    return {'written': True}\n"
                ),
                "test": "assert callable(write_file_skill)\n",
            })
            self.assertEqual(res_w["learned"], "write_file_skill")

            refused_ro = life.run_skill("place-repo", "write_file_skill", {}, {"kind": "folder.changed"}, {"node": "n_w"})
            self.assertEqual(refused_ro["end"], "refused")
            self.assertIn("read-only", refused_ro["reason"])

            # 3. Read-only skill executes in `learn` folder and promotes on verified use (Axiom F7)
            woken = []
            life.wake = lambda c, why, **kw: woken.append((c, why, kw.get("node")))
            for _ in range(5):
                out = life.run_skill("place-repo", "inspect_event", {}, {"kind": "folder.changed", "data": {}},
                                     {"node": "n_ro"})
                self.assertEqual(out["end"], "done")
            skill_row = next(r for r in life.learning.skills() if r["name"] == "inspect_event")
            self.assertEqual(skill_row["uses"], 5)
            self.assertEqual(skill_row["evidence"], "effective")

            # 4. On-demand escalation routes through the Behavior Tree (respecting BT Cooldown decorators,
            #    with zero hidden Python SKILL_ESCALATE_COOLDOWN dict)
            life.tree.evolve(authority="owner", op="edit", name="unhandled_world", decorator={"cooldown": 60.0})
            out_esc1 = life.run_skill("place-repo", "inspect_event", {}, {"kind": "folder.changed", "data": {"alert": True}},
                                      {"node": "n_ro"})
            self.assertEqual(out_esc1["end"], "done")
            out_esc2 = life.run_skill("place-repo", "inspect_event", {}, {"kind": "folder.changed", "data": {"alert": True}},
                                      {"node": "n_ro"})
            self.assertEqual(out_esc2["end"], "done")
            self.assertEqual(len(woken), 1)
            self.assertIn("critical alert detected", woken[0][1])

            clock.now += 61.0
            life.run_skill("place-repo", "inspect_event", {}, {"kind": "folder.changed", "data": {"alert": True}},
                           {"node": "n_ro"})
            self.assertEqual(len(woken), 2)

            # 5. Place with proactive="off" refuses skill execution
            life.place_policy("main", {"place": "repo", "proactive": "off"})
            refused_off = life.run_skill("place-repo", "inspect_event", {}, {"kind": "folder.changed"}, {"node": "n_ro"})
            self.assertEqual(refused_off["end"], "refused")
            self.assertIn("off", refused_off["reason"])
        finally:
            life.close()

    def test_policy_compiler_replay_precision_gate_and_deterministic_distillation(self):
        from harness_agent.policy_compiler import replay_check

        # Replay gate rejects low precision and negative feedback
        traces_mixed = [
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done"},
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "replied"},
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done"},
        ]
        g_low = replay_check({"event": "folder.changed", "place": "repo"}, {"nothing": True}, traces_mixed)
        self.assertFalse(g_low["ok"])  # 2/3 = 66.7% < 80%

        traces_neg = [
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done"},
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done"},
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done"},
            {"event_kind": "folder.changed", "place": "repo", "scope": "world", "decision": "silent_done",
             "feedback": "negative"},
        ]
        g_neg = replay_check({"event": "folder.changed", "place": "repo"}, {"nothing": True}, traces_neg)
        self.assertFalse(g_neg["ok"])
        self.assertEqual(g_neg["negative_feedback"], 1)

        # End-to-end deterministic distillation in Life
        life = self._life()
        try:
            proj = Path(self.folder.name) / "repo2"
            proj.mkdir()
            life.connect("folder", id="repo2", title="Repo2", folder=str(proj))

            # Seed 3 consistent silent_done wakes on (repo2, folder.changed) -> compiles nothing filter
            for i in range(3):
                life.compiler.trace.append({
                    "chat": "place-repo2",
                    "place": "repo2",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "folder.changed",
                    "scope": "world",
                    "addressed": False,
                    "decision": "silent_done",
                })

            # Seed an own_test skill + 2 acted wakes using it on (repo2, ci.finished) -> compiles skill reflex
            life.learning.learn_skill("main", {
                "name": "parse_ci",
                "description": "Parse CI output",
                "body": "Parses CI output.",
                "code": "def parse_ci(event):\n    return {'parsed': True}\n",
                "test": "assert parse_ci({})['parsed'] is True\n",
            })
            for _ in range(2):
                life.compiler.trace.append({
                    "chat": "place-repo2",
                    "place": "repo2",
                    "place_kind": "folder",
                    "trigger_node": "unhandled_world",
                    "event_kind": "ci.finished",
                    "scope": "world",
                    "addressed": False,
                    "decision": "acted",
                    "skills_used": ["parse_ci"],
                })

            # Frozen mode performs zero mutations
            self.identity.set_setting("mode", "frozen", "learning")
            frozen_res = life.compiler.distill()
            self.assertTrue(frozen_res.get("frozen"))
            self.assertEqual(frozen_res["compiled"], [])

            # Review-first compiles nodes disabled (enabled=False) for owner approval
            self.identity.set_setting("mode", "review_first", "learning")
            rf_res = life.compiler.distill()
            self.assertEqual(len(rf_res["compiled"]), 2)
            for node_name in rf_res["compiled"]:
                node = life.tree.node(node_name)
                self.assertIsNotNone(node)
                self.assertEqual(node["parent"], "awake_own")
                self.assertLess(node["order"], life.tree.node("paced_own")["order"])
                self.assertFalse(node["enabled"])

            # Multi-axis decoupled review output stores memory AND evolves tree in one call
            self.identity.set_setting("mode", "on", "learning")
            multi = life.learning.take("main", {
                "memory": {"key": "repo2_lang", "text": "Python 3.11", "scope": "global"},
                "tree_evolve": {
                    "op": "add",
                    "name": "notice_release",
                    "about": "release tag -> wake",
                    "when": {"event": "git.tag", "place": "repo2"},
                    "do": {"wake": True},
                    "parent": "awake_own",
                    "before": "paced_own",
                },
            })
            self.assertEqual(multi["memory"]["learned"], "repo2_lang")
            self.assertEqual(multi["tree_evolve"]["learned"], "notice_release")
            self.assertTrue(life.tree.node("notice_release")["enabled"])
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
