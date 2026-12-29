"""Engine contract tests for growing learned behaviors, multi-dimensional Behavior Tree
dynamic context composition (Parallel superposition + Selector overrides across action,
place, time, and audience), scope='scoped' cold memory, per-turn incremental dedup,
real inject telemetry, quiet_review multi-axis evolution, and dreaming fact/reflex splitting."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else "ok"
        return ChatReply(text=text, usage=dict(USAGE))


class BehaviorTreeDynamicContextTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _make_life(self, *, now_ref=None, review_replies=()):
        ident = Identity("default")
        ident.set_setting("proactive", "on")
        clock = (lambda: now_ref[0]) if now_ref is not None else time.time
        life = Life(ident, model=lambda *a, **k: _StubChat(), clock=clock, orient_on_start=False)
        if review_replies:
            rev = _StubChat(review_replies)
            life.review_model = lambda: rev
        return ident, life

    def test_01_scoped_cold_memory_zero_hot_tokens_and_l4_isolation(self):
        ident, life = self._make_life()
        try:
            # Store 1 concise project fact + 1 scoped cold rule
            ident.remember(
                "owner_blog",
                "Blog at https://example.me/, drafts in blog/drafts/.",
                source="main",
                expected=ident.memory()["revision"],
                scope="project",
                place="harness-policy",
            )
            ident.remember(
                "blog_style_rules",
                "ZERO em-dashes; target .chart.ed > svg.",
                source="main",
                expected=ident.memory()["revision"],
                scope="scoped",
            )
            ident.remember(
                "private_owner_secret_rule",
                "CONFIDENTIAL TOKEN DO NOT SHARE",
                source="main",
                expected=ident.memory()["revision"],
                scope="scoped",
                visibility="private",
            )

            # Hot memory_context MUST include the project fact and MUST NOT include scoped rules (0 bytes!)
            hot = ident.memory_context(chat="place-hp", place="harness-policy", private=True)
            hot_json = json.dumps(hot, ensure_ascii=False)
            self.assertIn("owner_blog", hot_json)
            self.assertNotIn("blog_style_rules", hot_json)
            self.assertNotIn("ZERO em-dashes", hot_json)
            self.assertEqual(hot["stats"]["scoped"], 2)

            # Mount a BT inject leaf referencing both shared and private scoped memories
            life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "ctx_blog_rules",
                    "parent": "root",
                    "kind": "leaf",
                    "about": "write_blog -> inject scoped style rules",
                    "when": {"action": "write_blog"},
                    "do": {"inject": {"memory": ["blog_style_rules", "private_owner_secret_rule"]}},
                },
            )
            life.chats.ensure("place-hp", kind="place", title="harness-policy", place="harness-policy")
            # Private chat invoking write_blog gets both scoped memories!
            ctx_priv = life.assemble_context("place-hp", {"name": "write_blog", "verb": "write_blog"}, record_use=True)
            self.assertIn("ZERO em-dashes", ctx_priv["rendered"])
            self.assertIn("CONFIDENTIAL TOKEN DO NOT SHARE", ctx_priv["rendered"])
            self.assertIn("ctx_blog_rules", ctx_priv["nodes"])
            self.assertEqual(life.tree.node("ctx_blog_rules")["uses"], 1)

            # Shared room invoking write_blog gets shared scoped rules, while visibility='private'
            # scoped memory stays strictly L4-blocked even when explicitly named by BT inject!
            life.chats.ensure("place-commons-lounge", kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
            ctx_shared = life.assemble_context("place-commons-lounge", {"name": "write_blog", "verb": "write_blog"})
            self.assertIn("ZERO em-dashes", ctx_shared["rendered"])
            self.assertNotIn("CONFIDENTIAL TOKEN DO NOT SHARE", ctx_shared["rendered"])
        finally:
            life.close()

    def test_02_non_code_behavior_learning_and_multidimensional_bt_composition(self):
        # 2026-12-03 23:15 local time (Thursday -> weekday=3, hour=23)
        late_ts = time.mktime((2026, 12, 3, 23, 15, 0, 0, 0, -1))
        morning_ts = time.mktime((2026, 12, 4, 10, 0, 0, 0, 0, -1))
        now = [late_ts]
        ident, life = self._make_life(now_ref=now)
        try:
            # 1. Agent learns a non-code universal behavior `write_blog` (no Python code required!)
            learned = life._learn_skill_action(
                "main",
                {
                    "name": "write_blog",
                    "description": "Draft or edit blog articles across any project.",
                    "body": "Structure around concrete examples and clear pacing.",
                },
            )
            self.assertEqual(learned.get("learned"), "write_blog")
            self.assertEqual(learned.get("kind"), "behavior")
            skill_rows = {r["name"]: r for r in life.learning.skills()}
            self.assertIn("write_blog", skill_rows)
            self.assertEqual(skill_rows["write_blog"]["uses"], 0)
            self.assertIn("write_blog", life.learning.notes("main", native_agent=True))

            # 2. Store cold scoped memories for different orthogonal dimensions
            for key, text in (
                ("repo_hp_arch", "HP_ARCH: keep four-layer structure"),
                ("late_night_quiet", "LATE_NIGHT: do not disturb owner after 22:00"),
                ("blog_global_voice", "BLOG_GLOBAL: zero em-dashes, natural first-person"),
                ("blog_hp_template", "BLOG_HP: bilingual HTML + .chart.ed > svg"),
                ("blog_fa_template", "BLOG_FA: markdown + YAML frontmatter"),
                ("blog_default_template", "BLOG_DEFAULT: plain markdown draft"),
                ("blog_late_draft_only", "BLOG_LATE: save draft locally, publish tomorrow"),
            ):
                ident.remember(key, text, source="main", expected=ident.memory()["revision"], scope="scoped")

            # 3. Compose multi-dimensional tree: Place + Time + nested Action (Parallel + Selector override)
            for spec in (
                {
                    "op": "add", "name": "ctx_place_hp", "parent": "root", "kind": "leaf",
                    "about": "harness-policy place -> repo architecture",
                    "when": {"fact": "chat_place", "is": "harness-policy"},
                    "do": {"inject": {"memory": ["repo_hp_arch"]}},
                },
                {
                    "op": "add", "name": "ctx_time_late", "parent": "root", "kind": "leaf",
                    "about": "late night -> quiet policy",
                    "when": {"all": [{"fact": "hour", "gte": 22}, {"fact": "chat_others", "is": False}]},
                    "do": {"inject": {"memory": ["late_night_quiet"]}},
                },
                {
                    "op": "add", "name": "ctx_write_blog", "parent": "root", "kind": "parallel", "policy": "collect",
                    "about": "write_blog action subtree",
                    "when": {"action": "write_blog"},
                },
                {
                    "op": "add", "name": "ctx_blog_global", "parent": "ctx_write_blog", "kind": "leaf",
                    "about": "universal blog voice",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["blog_global_voice"]}},
                },
                {
                    "op": "add", "name": "ctx_blog_place_override", "parent": "ctx_write_blog", "kind": "selector",
                    "about": "specific project blog template overrides default",
                    "when": {"always": True},
                },
                {
                    "op": "add", "name": "ctx_blog_hp", "parent": "ctx_blog_place_override", "kind": "leaf",
                    "about": "harness-policy blog template",
                    "when": {"fact": "chat_place", "is": "harness-policy"},
                    "do": {"inject": {"memory": ["blog_hp_template"]}},
                },
                {
                    "op": "add", "name": "ctx_blog_fa", "parent": "ctx_blog_place_override", "kind": "leaf",
                    "about": "forward-attention blog template",
                    "when": {"fact": "chat_place", "is": "forward-attention"},
                    "do": {"inject": {"memory": ["blog_fa_template"]}},
                },
                {
                    "op": "add", "name": "ctx_blog_default", "parent": "ctx_blog_place_override", "kind": "leaf",
                    "about": "default blog template",
                    "when": {"always": True},
                    "do": {"inject": {"memory": ["blog_default_template"]}},
                },
                {
                    "op": "add", "name": "ctx_blog_late", "parent": "ctx_write_blog", "kind": "leaf",
                    "about": "late-night blog draft only",
                    "when": {"fact": "hour", "gte": 22},
                    "do": {"inject": {"memory": ["blog_late_draft_only"]}},
                },
            ):
                res = life.tree_evolve("main", spec)
                self.assertNotIn("error", res, msg=f"tree_evolve failed for {spec['name']}: {res}")

            # 4. T0: Turn entry in harness-policy at 23:15 (coding task, NOT write_blog)
            life.chats.ensure("place-hp", kind="place", title="harness-policy", place="harness-policy")
            sess_hp = life._session("place-hp")
            sess_hp._turn_injected_nodes.clear()
            t0_notes = life.notes("place-hp", job_kind="owner", native_agent=True)
            self.assertIn("HP_ARCH", t0_notes)
            self.assertIn("LATE_NIGHT", t0_notes)
            # Zero blog context tokens on unrelated coding turn!
            for blog_tok in ("BLOG_GLOBAL", "BLOG_HP", "BLOG_FA", "BLOG_DEFAULT", "BLOG_LATE"):
                self.assertNotIn(blog_tok, t0_notes)

            # 5. T1: Mid-turn, agent invokes universal behavior `write_blog` in harness-policy at 23:15
            out_hp = life._run_skill_action("place-hp", {"name": "write_blog"})
            self.assertEqual(out_hp.get("end"), "done")
            self.assertEqual(out_hp.get("behavior"), "write_blog")
            sit_hp = out_hp.get("situated_context") or ""
            # Incremental superposition: ONLY newly matched blog dimensions injected (T0 place/time deduplicated!)
            self.assertNotIn("HP_ARCH", sit_hp)
            self.assertNotIn("LATE_NIGHT", sit_hp)
            self.assertIn("BLOG_GLOBAL", sit_hp)
            self.assertIn("BLOG_HP", sit_hp)
            self.assertIn("BLOG_LATE", sit_hp)
            # Selector override MUST suppress default & other projects!
            self.assertNotIn("BLOG_DEFAULT", sit_hp)
            self.assertNotIn("BLOG_FA", sit_hp)
            # Real usage recorded on both behavior and inject leaves
            self.assertEqual({r["name"]: r for r in life.learning.skills()}["write_blog"]["uses"], 1)
            self.assertEqual(life.tree.node("ctx_blog_hp")["uses"], 1)

            # Calling write_blog a second time in the SAME turn is deduplicated (no duplicate context spam)
            out_hp2 = life._run_skill_action("place-hp", {"name": "write_blog"})
            self.assertNotIn("situated_context", out_hp2)

            # 6. Switch to forward-attention at 10:00 AM -> SAME universal behavior `write_blog`!
            now[0] = morning_ts
            life.chats.ensure("place-fa", kind="place", title="forward-attention", place="forward-attention")
            life._session("place-fa")._turn_injected_nodes.clear()
            out_fa = life._run_skill_action("place-fa", {"name": "write_blog"})
            sit_fa = out_fa.get("situated_context") or ""
            self.assertIn("BLOG_GLOBAL", sit_fa)
            self.assertIn("BLOG_FA", sit_fa)
            self.assertNotIn("BLOG_HP", sit_fa)
            self.assertNotIn("BLOG_DEFAULT", sit_fa)
            self.assertNotIn("BLOG_LATE", sit_fa)

            # 7. Switch to a third repo with no specialized branch -> Selector hits fallback default!
            life.chats.ensure("place-other", kind="place", title="other-repo", place="other-repo")
            life._session("place-other")._turn_injected_nodes.clear()
            out_other = life._run_skill_action("place-other", {"name": "write_blog"})
            sit_other = out_other.get("situated_context") or ""
            self.assertIn("BLOG_GLOBAL", sit_other)
            self.assertIn("BLOG_DEFAULT", sit_other)
            self.assertNotIn("BLOG_HP", sit_other)
            self.assertNotIn("BLOG_FA", sit_other)

            # Objective time facts exposed on Blackboard
            facts = life._view(now=morning_ts)["facts"]
            self.assertEqual(facts["weekday"], 4)  # Friday
            self.assertFalse(facts["is_weekend"])
        finally:
            life.close()

    def test_03_tree_evolve_error_never_pushes_back_to_remember_and_quiet_review_multi_axis(self):
        ident, life = self._make_life()
        try:
            # Invalid tree_evolve MUST NOT advise falling back to remember()
            err = life.tree_evolve("main", {"op": "add", "name": "bad_node", "when": {}, "do": {}})
            self.assertIn("error", err)
            self.assertNotIn("remember it as a preference instead", err["error"])

            # quiet_review `take()` supports multi-item memory (fact + scoped), non-code behavior, and multi-node tree_evolve!
            proposal = {
                "memory": [
                    {"key": "owner_blog", "text": "Blog at https://example.me/", "scope": "project"},
                    {"key": "blog_rules_hp", "text": "No em-dashes; target .chart.ed > svg.", "scope": "scoped"},
                ],
                "skill": {
                    "name": "write_blog",
                    "description": "Write or revise blog articles",
                    "body": "Keep pacing concrete and natural.",
                },
                "tree_evolve": [
                    {
                        "op": "add",
                        "name": "ctx_blog_hp_review",
                        "parent": "root",
                        "kind": "leaf",
                        "about": "write_blog in harness-policy -> inject blog rules",
                        "when": {"all": [{"action": "write_blog"}, {"fact": "chat_place", "is": "harness-policy"}]},
                        "do": {"inject": {"memory": ["blog_rules_hp"]}},
                    }
                ],
            }
            res = life.learning.take("main", proposal, place="harness-policy", private=True)
            self.assertEqual(res["skill"]["learned"], "write_blog")
            self.assertEqual(res["tree_evolve"][0]["learned"], "ctx_blog_hp_review")
            hot = ident.memory_context(chat="place-hp", place="harness-policy", private=True)
            self.assertIn("owner_blog", hot.get("project") or {})
            self.assertNotIn("blog_rules_hp", json.dumps(hot))
        finally:
            life.close()

    def test_04_dreaming_extracts_mixed_hot_memory_into_fact_behavior_and_bt_node(self):
        mixed_text = (
            "Owner Sihan Xu's blog (https://sihanxu.me/, active draft at blog/building-autonomous-agents-films/) "
            "uses a bilingual static HTML template (base.css, post.css, post.js). Hard writing rules: "
            "(1) ZERO em-dashes in prose; (2) NO AI bold-prefix bullet lists; (3) light density + natural "
            "first-person rhythm tied to concrete examples; (4) write ZH & EN natively; (5) never leak internal "
            "refactor history; (6) weave Ghost Bot naturally; (7) preview via local http://127.0.0.1 + "
            "life__open_preview. CSS gotcha: post.js appends .zoom-btn > svg inside every .chart, so custom "
            "diagram rules must target .chart.ed > svg (direct child)."
        )
        dream_plan = json.dumps({
            "merge": [],
            "archive": [],
            "extract_context": [
                {
                    "from_key": "owner_blog_template_and_style",
                    "scope": "project",
                    "place": "harness-policy",
                    "fact_key": "owner_blog",
                    "fact_text": "Owner Sihan Xu's blog is at https://sihanxu.me/ (drafts in blog/building-autonomous-agents-films/, bilingual HTML template).",
                    "skill": {
                        "name": "write_blog",
                        "description": "Write or edit bilingual blog posts",
                        "body": "Keep writing natural, concrete, and paced.",
                    },
                    "scoped_memories": [
                        {
                            "key": "blog_rules_harness_policy",
                            "text": "ZERO em-dashes; no AI bold-prefix bullets; CSS custom diagrams must target .chart.ed > svg.",
                        }
                    ],
                    "tree_nodes": [
                        {
                            "op": "add",
                            "name": "ctx_blog_hp_dream",
                            "parent": "root",
                            "kind": "leaf",
                            "about": "write_blog in harness-policy -> inject blog style & CSS gotcha",
                            "when": {"all": [{"action": "write_blog"}, {"fact": "chat_place", "is": "harness-policy"}]},
                            "do": {"inject": {"memory": ["blog_rules_harness_policy"]}},
                        }
                    ],
                }
            ],
        })
        ident, life = self._make_life(review_replies=[dream_plan])
        try:
            ident.remember(
                "owner_blog_template_and_style",
                mixed_text,
                source="chat-1",
                expected=ident.memory()["revision"],
                scope="project",
                place="harness-policy",
            )
            res = life.learning.consolidate_memory(time.time())
            self.assertEqual(res.get("extracted"), ["owner_blog_template_and_style"])

            # Hot memory now contains ONLY the concise declarative fact (old mixed entry archived!)
            hot = ident.memory_context(chat="place-hp", place="harness-policy", private=True)
            hot_json = json.dumps(hot, ensure_ascii=False)
            self.assertIn("owner_blog", hot.get("project") or {})
            self.assertNotIn("owner_blog_template_and_style", hot.get("project") or {})
            self.assertNotIn(".chart.ed > svg", hot_json)

            # Invoking the learned `write_blog` behavior in harness-policy mounts the extracted rules!
            life.chats.ensure("place-hp", kind="place", title="harness-policy", place="harness-policy")
            out = life._run_skill_action("place-hp", {"name": "write_blog"})
            self.assertIn(".chart.ed > svg", out.get("situated_context") or "")
        finally:
            life.close()

    def test_05_agent_authored_nodes_in_owner_turn_remain_evolvable_by_own_authority(self):
        """Nodes authored by the agent via `life.tree_evolve` during an owner chat must be tagged
        `origin.by='agent'` (so background `own` dreaming/review can wrap/refactor them), while
        explicit `owner_reaction` rules remain `origin.by='owner'` and protected."""
        _ident, life = self._make_life()
        try:
            life.levels["main"] = "owner"
            added = life.tree_evolve("main", {
                "op": "add",
                "name": "agent_ctx_leaf",
                "parent": "root",
                "kind": "leaf",
                "when": {"action": "draft_doc"},
                "do": {"inject": {"text": "keep concise"}},
            })
            self.assertIn("added", added)
            self.assertEqual((added["added"].get("origin") or {}).get("by"), "agent")
            self.assertIn("agent_ctx_leaf", added.get("custom_context_tree") or "")

            # Background `own` authority MUST be allowed to wrap/refactor agent_ctx_leaf!
            wrapped = life.tree.evolve(
                authority="own",
                op="wrap",
                target="agent_ctx_leaf",
                name="draft_doc_ctx",
                kind="parallel",
                policy="collect",
                when={"action": "draft_doc"},
            )
            self.assertEqual(wrapped["name"], "draft_doc_ctx")
            self.assertEqual(life.tree.node("agent_ctx_leaf")["parent"], "draft_doc_ctx")

            # Explicit owner_reaction stays protected as `origin.by == "owner"`.
            owner_added = life.owner_reaction("main", {
                "name": "owner_hard_guard",
                "parent": "dispatch",
                "when": {"fact": "battery", "below": 10},
                "do": {"remind": "low battery"},
            })
            self.assertEqual((owner_added["added"].get("origin") or {}).get("by"), "owner")
            with self.assertRaises(ValueError):
                life.tree.evolve(authority="own", op="remove", name="owner_hard_guard")
        finally:
            life.close()

    def test_06_custom_context_tree_visible_in_notes_and_isolated_in_shared_spaces(self):
        """Custom Behavior Tree context subtrees appear compactly in `notes()` for private chats
        (0 lines when none exist) and NEVER leak into shared multi-participant spaces."""
        _ident, life = self._make_life()
        try:
            self.assertEqual(life.tree.describe_custom_context(), "")
            self.assertEqual(life.learning.notes("main"), "")

            life.tree_evolve("main", {
                "op": "add",
                "name": "ctx_secret_workflow",
                "parent": "root",
                "kind": "leaf",
                "when": {"action": "secret_workflow"},
                "do": {"inject": {"memory": ["secret_rules"]}},
            })
            notes_main = life.notes("main")
            self.assertIn("ctx_secret_workflow", notes_main)
            self.assertIn("secret_rules", notes_main)

            life.chats.ensure("place-commons-room-lounge", kind="place", title="Lounge", place="commons", thing="room:lounge")
            notes_shared = life.notes("place-commons-room-lounge")
            self.assertNotIn("ctx_secret_workflow", notes_shared)
            self.assertNotIn("secret_rules", notes_shared)
        finally:
            life.close()

    def test_07_atomic_batch_tree_evolve_and_learn_skill_supersedes(self):
        """`tree_evolve(op='batch', ops=[...])` atomically refactors a flat leaf into a nested
        Parallel + Selector subtree in one Git commit (and rolls back completely on invalid op);
        `learn_skill(..., supersedes=[...])` cleanly retires narrower superseded behaviors."""
        ident, life = self._make_life()
        try:
            life.learning.learn_skill("main", {"name": "narrow_a", "description": "Narrow A", "body": "A"})
            life.learning.learn_skill("main", {"name": "narrow_b", "description": "Narrow B", "body": "B"})
            gen = life.learning.learn_skill("main", {
                "name": "general_task",
                "description": "General task across projects",
                "body": "Follow mounted context rules.",
                "supersedes": ["narrow_a", "narrow_b"],
            })
            self.assertEqual(gen.get("learned"), "general_task")
            self.assertEqual(set(gen.get("superseded") or ()), {"narrow_a", "narrow_b"})
            skill_names = {s["name"] for s in life.learning.skills() if not s.get("archived")}
            self.assertIn("general_task", skill_names)
            self.assertNotIn("narrow_a", skill_names)
            self.assertNotIn("narrow_b", skill_names)

            for k, t in (
                ("universal_style", "UNIVERSAL_RULE_X"),
                ("alpha_override", "ALPHA_ONLY_Y"),
                ("beta_override", "BETA_ONLY_Z"),
            ):
                ident.remember(k, t, source="main", expected=ident.memory()["revision"], scope="scoped")

            # Seed one flat leaf, then refactor atomically into Parallel[collect] -> (universal + Selector(alpha, beta))
            life.tree_evolve("main", {
                "op": "add",
                "name": "flat_alpha_leaf",
                "parent": "root",
                "kind": "leaf",
                "when": {"action": "general_task"},
                "do": {"inject": {"memory": ["alpha_override"]}},
            })
            commits_before = len(life.tree.git.log(limit=50))
            res = life.tree_evolve("main", {
                "op": "batch",
                "ops": [
                    {"op": "wrap", "target": "flat_alpha_leaf", "name": "ctx_general_task", "kind": "parallel",
                     "policy": "collect", "when": {"action": "general_task"}, "target_when": {"fact": "chat_place", "is": "proj-a"}},
                    {"op": "wrap", "target": "flat_alpha_leaf", "name": "general_place_sel", "kind": "selector",
                     "when": {"always": True}},
                    {"op": "add", "name": "general_universal_leaf", "parent": "ctx_general_task", "before": "general_place_sel",
                     "kind": "leaf", "when": {"always": True}, "do": {"inject": {"memory": ["universal_style"]}}},
                    {"op": "add", "name": "flat_beta_leaf", "parent": "general_place_sel", "kind": "leaf",
                     "when": {"fact": "chat_place", "is": "proj-b"}, "do": {"inject": {"memory": ["beta_override"]}}},
                ],
            })
            self.assertNotIn("error", res, res)
            self.assertEqual(len(life.tree.git.log(limit=50)), commits_before + 1)

            # Verify atomic rollback on invalid batch (zero partial mutations)
            bad = life.tree_evolve("main", {
                "op": "batch",
                "ops": [
                    {"op": "add", "name": "should_not_persist", "parent": "ctx_general_task", "kind": "leaf",
                     "when": {"always": True}, "do": {"inject": {"text": "tmp"}}},
                    {"op": "remove", "name": "nonexistent_node_boom"},
                ],
            })
            self.assertIn("error", bad)
            self.assertIsNone(life.tree.node("should_not_persist"))

            # Verify superposition + place isolation on both places
            life.chats.ensure("place-a", kind="place", title="A", place="proj-a")
            life.chats.ensure("place-b", kind="place", title="B", place="proj-b")
            ctx_a = life._run_skill_action("place-a", {"name": "general_task"}).get("situated_context") or ""
            ctx_b = life._run_skill_action("place-b", {"name": "general_task"}).get("situated_context") or ""
            self.assertIn("UNIVERSAL_RULE_X", ctx_a)
            self.assertIn("ALPHA_ONLY_Y", ctx_a)
            self.assertNotIn("BETA_ONLY_Z", ctx_a)
            self.assertIn("UNIVERSAL_RULE_X", ctx_b)
            self.assertIn("BETA_ONLY_Z", ctx_b)
            self.assertNotIn("ALPHA_ONLY_Y", ctx_b)
        finally:
            life.close()

    def test_08_dreaming_consolidate_topology_factors_flat_leaves_into_nested_subtree(self):
        """`dream()` runs `consolidate_topology()` to unify overlapping narrow behaviors, split
        mixed scoped memories, and atomically refactor flat sibling leaves into Parallel + Selector."""
        topo_plan = json.dumps({
            "noop": False,
            "skills": [{
                "name": "author_article",
                "description": "Draft a technical article following mounted context rules.",
                "body": "Invoke before drafting; follow all mounted universal and project-specific rules.",
                "supersedes": ["author_alpha_article", "author_beta_article"],
            }],
            "scoped_memories": [
                {"key": "article_universal_style", "text": "UNIVERSAL_NO_DASH_RULE"},
                {"key": "article_alpha_format", "text": "ALPHA_HTML_RULE"},
                {"key": "article_beta_format", "text": "BETA_MARKDOWN_RULE"},
            ],
            "archive_scoped": ["alpha_mixed_rules", "beta_rules"],
            "tree_ops": [
                {"op": "remove", "name": "alpha_flat_ctx"},
                {"op": "remove", "name": "beta_flat_ctx"},
                {"op": "add", "name": "ctx_author_article", "kind": "parallel", "policy": "collect",
                 "parent": "root", "when": {"action": "author_article"}, "about": "author_article context"},
                {"op": "add", "name": "article_universal_leaf", "kind": "leaf", "parent": "ctx_author_article",
                 "when": {"always": True}, "do": {"inject": {"memory": ["article_universal_style"]}}},
                {"op": "add", "name": "article_place_overrides", "kind": "selector", "parent": "ctx_author_article",
                 "when": {"always": True}, "about": "project format overrides"},
                {"op": "add", "name": "article_alpha_leaf", "kind": "leaf", "parent": "article_place_overrides",
                 "when": {"fact": "chat_place", "is": "proj-alpha"}, "do": {"inject": {"memory": ["article_alpha_format"]}}},
                {"op": "add", "name": "article_beta_leaf", "kind": "leaf", "parent": "article_place_overrides",
                 "when": {"fact": "chat_place", "is": "proj-beta"}, "do": {"inject": {"memory": ["article_beta_format"]}}},
            ],
        })
        ident, life = self._make_life(review_replies=[topo_plan])
        try:
            life.learning.learn_skill("main", {"name": "author_alpha_article", "description": "Alpha article", "body": "Alpha"})
            life.learning.learn_skill("main", {"name": "author_beta_article", "description": "Beta article", "body": "Beta"})
            ident.remember("alpha_mixed_rules", "UNIVERSAL_NO_DASH_RULE + ALPHA_HTML_RULE",
                           source="main", expected=ident.memory()["revision"], scope="scoped")
            ident.remember("beta_rules", "BETA_MARKDOWN_RULE",
                           source="main", expected=ident.memory()["revision"], scope="scoped")
            life.levels["main"] = "owner"
            life.tree_evolve("main", {
                "op": "add", "name": "alpha_flat_ctx", "parent": "root", "kind": "leaf",
                "when": {"action": "author_alpha_article"}, "do": {"inject": {"memory": ["alpha_mixed_rules"]}},
            })
            life.tree_evolve("main", {
                "op": "add", "name": "beta_flat_ctx", "parent": "root", "kind": "leaf",
                "when": {"all": [{"action": "author_beta_article"}, {"fact": "chat_place", "is": "proj-beta"}]},
                "do": {"inject": {"memory": ["beta_rules"]}},
            })

            dream_res = life.learning.dream()
            topo = dream_res.get("topology") or {}
            self.assertTrue(topo.get("refactored"), topo)
            self.assertEqual(topo.get("skills"), ["author_article"])
            self.assertIsNotNone(life.tree.node("ctx_author_article"))
            self.assertEqual(life.tree.node("ctx_author_article")["kind"], "parallel")
            self.assertEqual(life.tree.node("article_place_overrides")["kind"], "selector")
            self.assertIsNone(life.tree.node("alpha_flat_ctx"))
            self.assertIsNone(life.tree.node("beta_flat_ctx"))

            # Verify unified behavior activates BOTH universal style AND exact project format on both places!
            life.chats.ensure("place-alpha", kind="place", title="Alpha", place="proj-alpha")
            life.chats.ensure("place-beta", kind="place", title="Beta", place="proj-beta")
            out_a = life._run_skill_action("place-alpha", {"name": "author_article"}).get("situated_context") or ""
            out_b = life._run_skill_action("place-beta", {"name": "author_article"}).get("situated_context") or ""
            self.assertIn("UNIVERSAL_NO_DASH_RULE", out_a)
            self.assertIn("ALPHA_HTML_RULE", out_a)
            self.assertNotIn("BETA_MARKDOWN_RULE", out_a)
            self.assertIn("UNIVERSAL_NO_DASH_RULE", out_b)
            self.assertIn("BETA_MARKDOWN_RULE", out_b)
            self.assertNotIn("ALPHA_HTML_RULE", out_b)
        finally:
            life.close()

    def test_09_review_and_dream_see_scoped_memories_and_run_topology_last(self):
        """Regression test: both `review(chat)` and `dream()`'s daily REVIEW must see existing
        `scoped_memories` and `custom_tree` (respecting L4 isolation on shared chats), and
        `dream()` must run daily REVIEW BEFORE `consolidate_topology()` so topology consolidation
        is always the final authoritative pass."""
        ident, life = self._make_life(review_replies=[])
        try:
            ident.remember("owner_blog_site", "Blog at https://example.me/",
                           source="main", expected=ident.memory()["revision"], scope="private")
            ident.remember("proj_alpha_chart_css", "Use direct child `.chart.ed > svg`.",
                           source="main", expected=ident.memory()["revision"], scope="scoped")
            life.learning.learn_skill("main", {"name": "write_blog", "description": "Write blog posts", "body": "Draft posts."})
            life.levels["main"] = "owner"
            life.tree_evolve("main", {
                "op": "add", "name": "alpha_css_ctx", "parent": "root", "kind": "leaf",
                "when": {"all": [{"action": "write_blog"}, {"fact": "chat_place", "is": "proj-alpha"}]},
                "do": {"inject": {"memory": ["proj_alpha_chart_css"]}},
            })
            life.tree_evolve("main", {
                "op": "add", "name": "beta_fmt_ctx", "parent": "root", "kind": "leaf",
                "when": {"all": [{"action": "write_blog"}, {"fact": "chat_place", "is": "proj-beta"}]},
                "do": {"inject": {"text": "Markdown only"}},
            })

            # 1. Private chat `review()` sees `scoped_memories` and `custom_tree`; shared chat does NOT (L4).
            life.chats.ensure("priv-chat", kind="new", title="Private", place="proj-alpha")
            life.chats.record("priv-chat", "said", text="remember css rule")
            life.chats.ensure("shared-chat", kind="place", title="Team", place="proj-alpha", thing="slack:#general")
            life.chats.record("shared-chat", "said", text="team message")

            seen_reviews: list[tuple[str, dict]] = []

            def _spy_ask(system, content, chat):
                seen_reviews.append((system, json.loads(content)))
                return {"propose": "nothing"}

            with mock.patch.object(life.learning, "_ask", side_effect=_spy_ask):
                life.learning.review("priv-chat")
                life.learning.review("shared-chat")

            self.assertEqual(len(seen_reviews), 2)
            priv_known = seen_reviews[0][1]["you_know"]
            shared_known = seen_reviews[1][1]["you_know"]
            self.assertTrue(
                any(m["key"] == "proj_alpha_chart_css" and ".chart.ed > svg" in m["text"]
                    for m in priv_known.get("scoped_memories") or ()),
                priv_known,
            )
            self.assertIn("alpha_css_ctx", priv_known.get("custom_tree") or "")
            self.assertNotIn("scoped_memories", shared_known)
            self.assertNotIn("custom_tree", shared_known)

            # 2. `dream()` passes `memory`, `scoped_memories`, and `custom_tree` to daily REVIEW,
            #    and runs daily REVIEW strictly BEFORE `consolidate_topology()`.
            now = life.clock()
            life.calendar.log(kind="turn", who="owner", title="Draft alpha blog", start=now - 120, end=now - 60, chat="priv-chat")
            life.calendar.log(kind="turn", who="owner", title="Draft beta blog", start=now - 50, end=now - 10, chat="priv-chat")

            dream_calls: list[tuple[str, dict]] = []

            def _spy_dream_ask(system, content, chat):
                tag = "topology" if "TOPOLOGY" in system.upper() or "auditing my learned behaviors" in system else "review"
                dream_calls.append((tag, json.loads(content)))
                return {"noop": True} if tag == "topology" else {"propose": "nothing"}

            with mock.patch.object(life.learning, "_ask", side_effect=_spy_dream_ask):
                life.learning.dream()

            self.assertEqual([tag for tag, _ in dream_calls], ["review", "topology"], dream_calls)
            daily_known = dream_calls[0][1]["you_know"]
            self.assertTrue(any(m["key"] == "owner_blog_site" for m in daily_known.get("memory") or ()), daily_known)
            self.assertTrue(
                any(m["key"] == "proj_alpha_chart_css" and ".chart.ed > svg" in m["text"]
                    for m in daily_known.get("scoped_memories") or ()),
                daily_known,
            )
            self.assertIn("alpha_css_ctx", daily_known.get("custom_tree") or "")

            # 3. ACP parity: quiet_learning_review wake event carries `scoped_memories` & `custom_tree`
            #    on private chats and withholds them on shared chats.
            from harness_agent.runtime.life import Job

            captured_events: list[dict] = []

            class _FakeSession:
                def wake(self, why, events, silent_only=False):
                    captured_events.extend(events)

            with mock.patch.object(life, "_session", return_value=_FakeSession()):
                life._run("priv-chat", Job("wake", "priv-chat", why=["quiet"], whose="own", node="quiet_review", review_only=True))
                life._run("shared-chat", Job("wake", "shared-chat", why=["quiet"], whose="own", node="quiet_review", review_only=True))

            self.assertEqual(len(captured_events), 2)
            priv_ev_data = captured_events[0]["data"]
            shared_ev_data = captured_events[1]["data"]
            self.assertTrue(
                any(m["key"] == "proj_alpha_chart_css" for m in priv_ev_data.get("scoped_memories") or ()),
                priv_ev_data,
            )
            self.assertIn("alpha_css_ctx", priv_ev_data.get("custom_tree") or "")
            self.assertNotIn("scoped_memories", shared_ev_data)
            self.assertNotIn("custom_tree", shared_ev_data)
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
