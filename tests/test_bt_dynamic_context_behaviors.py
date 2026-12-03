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
from harness_agent.life import Life
from harness_agent.state import Identity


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

            # Hot memory_context MUST include the project fact and MUST NOT include scoped rules (0 bytes!)
            hot = ident.memory_context(chat="place-hp", place="harness-policy", private=True)
            hot_json = json.dumps(hot, ensure_ascii=False)
            self.assertIn("owner_blog", hot_json)
            self.assertNotIn("blog_style_rules", hot_json)
            self.assertNotIn("ZERO em-dashes", hot_json)
            self.assertEqual(hot["stats"]["scoped"], 1)

            # Mount a BT inject leaf referencing the scoped memory
            life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "ctx_blog_rules",
                    "parent": "root",
                    "kind": "leaf",
                    "about": "write_blog -> inject scoped style rules",
                    "when": {"action": "write_blog"},
                    "do": {"inject": {"memory": ["blog_style_rules"]}},
                },
            )
            life.chats.ensure("place-hp", kind="place", title="harness-policy", place="harness-policy")
            # Private chat invoking write_blog gets the scoped memory!
            ctx_priv = life.assemble_context("place-hp", {"name": "write_blog", "verb": "write_blog"}, record_use=True)
            self.assertIn("ZERO em-dashes", ctx_priv["rendered"])
            self.assertIn("ctx_blog_rules", ctx_priv["nodes"])
            self.assertEqual(life.tree.node("ctx_blog_rules")["uses"], 1)

            # Shared room invoking write_blog MUST NOT leak private scoped memory (L4)!
            life.chats.ensure("place-commons-lounge", kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
            ctx_shared = life.assemble_context("place-commons-lounge", {"name": "write_blog", "verb": "write_blog"})
            self.assertNotIn("ZERO em-dashes", ctx_shared["rendered"])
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


if __name__ == "__main__":
    unittest.main()
