"""Regression & contract tests for the default Growing Behavior Tree growth protocol,
tick-time matched_path persistence, pure-read topology audit, and API+ACP dreaming/review alignment."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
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
    def __init__(self, start: float = 1_796_500_000.0):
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


class GrowingBehaviorTreeProtocolTests(unittest.TestCase):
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

    def test_01_editable_soft_leaf_default_local_wrap_atomic_and_dispatch_order(self):
        life = self._life()
        try:
            base = life.tree.evolve(
                authority="own",
                op="add",
                name="feed_handler",
                about="feed item -> wake",
                when={"event": "feed.new_item"},
                do={"wake": True},
                parent="awake_own",
                before="paced_own",
            )
            self.assertEqual(base["parent"], "awake_own")
            orig_order = float(base["order"])
            commits_before = len(life.tree.git_log(limit=50))

            # Default local insertion anchored on editable specific soft leaf -> atomic local_wrap
            refined = life.tree.evolve(
                authority="own",
                op="add",
                name="feed_noisy_mute",
                about="noisy feed -> nothing",
                when={"event": "feed.new_item", "place": "rss_noisy"},
                do={"nothing": True},
                anchor_leaf="feed_handler",
            )
            commits_after = len(life.tree.git_log(limit=50))
            self.assertEqual(commits_after, commits_before + 1, "local_wrap must land in ONE atomic git commit")
            self.assertTrue(life.tree.git_status()["clean"])

            self.assertEqual(refined.get("growth_mode"), "local_wrap")
            self.assertEqual(refined.get("wrapped_leaf"), "feed_handler")
            wrapper_name = refined.get("wrapper")
            self.assertTrue(wrapper_name)
            self.assertEqual(
                refined.get("ancestor_chain"),
                ["root", "dispatch", "awake_own", wrapper_name, "feed_noisy_mute"],
            )

            wrapper = life.tree.node(wrapper_name)
            old_leaf = life.tree.node("feed_handler")
            new_leaf = life.tree.node("feed_noisy_mute")
            self.assertIsNotNone(wrapper)
            self.assertEqual(wrapper["kind"], "selector")
            self.assertEqual(wrapper["parent"], "awake_own")
            self.assertEqual(float(wrapper["order"]), orig_order)
            self.assertEqual(new_leaf["parent"], wrapper_name)
            self.assertEqual(old_leaf["parent"], wrapper_name)
            self.assertLess(float(new_leaf["order"]), float(old_leaf["order"]))

            # Verify live Standard BT dispatch: narrower rule fires first, old leaf stays fallback
            base_facts = {
                "asleep": False, "paused": False, "pace_ok": True,
                "proactive_mode": "on", "learning_mode": "on",
                "chat_busy": False, "place_thread_busy": False,
            }
            noisy_res = life.tree.judge(
                {"event": {"kind": "feed.new_item", "scope": "world", "place": "rss_noisy", "data": {}},
                 "facts": base_facts, "now": 100.0},
                record_use=False,
            )
            self.assertEqual(noisy_res["node"], "feed_noisy_mute")
            self.assertIn("nothing", noisy_res["answer"])

            good_res = life.tree.judge(
                {"event": {"kind": "feed.new_item", "scope": "world", "place": "rss_good", "data": {}},
                 "facts": base_facts, "now": 101.0},
                record_use=False,
            )
            self.assertEqual(good_res["node"], "feed_handler")
            self.assertIn("wake", good_res["answer"])

            # End-to-end through Life.tree_evolve inferring anchor_leaf from chat's last matched leaf
            life._last_matched_leaf["main"] = "feed_noisy_mute"
            life._last_matched_path["main"] = life.tree.path_of("feed_noisy_mute")
            inferred = life.tree_evolve(
                "main",
                {
                    "op": "add",
                    "name": "feed_noisy_urgent",
                    "about": "urgent noisy feed -> wake",
                    "when": {"event": "feed.new_item", "place": "rss_noisy", "match": {"urgent": True}},
                    "do": {"wake": True},
                },
            )
            self.assertNotIn("error", inferred)
            self.assertEqual(inferred["added"]["growth_mode"], "local_wrap")
            self.assertEqual(inferred["added"]["wrapped_leaf"], "feed_noisy_mute")
            self.assertEqual(
                life.tree.node("feed_noisy_urgent")["parent"],
                life.tree.node("feed_noisy_mute")["parent"],
            )
        finally:
            life.close()

    def test_02_protected_hard_owner_and_fallback_leaves_never_wrapped_and_before_anchor(self):
        life = self._life()
        try:
            self.assertTrue(life.tree.is_fallback_leaf(life.tree.node("unhandled_world")))
            self.assertTrue(life.tree.is_fallback_leaf(life.tree.node("active_idle")))

            # 1. Catch-all fallback `unhandled_world` -> inserted before_anchor, never wrapped
            uw_parent_before = life.tree.node("unhandled_world")["parent"]
            r_uw = life.tree.evolve(
                authority="own",
                op="add",
                name="mute_repo_noise",
                about="repo noise -> nothing",
                when={"event": "folder.changed", "place": "repo1"},
                do={"nothing": True},
                anchor_leaf="unhandled_world",
            )
            self.assertEqual(r_uw.get("growth_mode"), "before_anchor")
            self.assertEqual(r_uw.get("anchor_leaf"), "unhandled_world")
            self.assertEqual(life.tree.node("unhandled_world")["parent"], uw_parent_before)
            self.assertEqual(r_uw["parent"], uw_parent_before)
            self.assertLess(float(r_uw["order"]), float(life.tree.node("unhandled_world")["order"]))
            self.assertEqual(
                r_uw.get("ancestor_chain"),
                [*life.tree.path_of(uw_parent_before), "mute_repo_noise"],
            )

            # 2. Catch-all fallback `active_idle` -> inserted before_anchor under paced_own, never wrapped
            ai_parent_before = life.tree.node("active_idle")["parent"]
            r_ai = life.tree.evolve(
                authority="own",
                op="add",
                name="night_quiet_idle",
                about="late night -> nothing",
                when={"all": [{"fact": "busy", "is": False}, {"fact": "hour", "gte": 23}]},
                do={"nothing": True},
                anchor_leaf="active_idle",
            )
            self.assertEqual(r_ai.get("growth_mode"), "before_anchor")
            self.assertEqual(life.tree.node("active_idle")["parent"], ai_parent_before)
            self.assertEqual(r_ai["parent"], ai_parent_before)
            self.assertLess(float(r_ai["order"]), float(life.tree.node("active_idle")["order"]))

            # 3. Owner-authored soft leaf -> NEVER wrapped; sibling inserted before it
            life.levels["main"] = "owner"
            owner_rule = life.owner_reaction(
                "main",
                {
                    "name": "owner_alert_rule",
                    "about": "owner alert -> wake",
                    "when": {"event": "ci.alert"},
                    "do": {"wake": True},
                    "under": "awake_own",
                    "before": "paced_own",
                },
            )
            self.assertNotIn("error", owner_rule)
            self.assertEqual((life.tree.node("owner_alert_rule").get("origin") or {}).get("by"), "owner")
            r_own = life.tree.evolve(
                authority="own",
                op="add",
                name="ci_alert_flaky_ignore",
                about="flaky ci alert -> nothing",
                when={"event": "ci.alert", "place": "sandbox"},
                do={"nothing": True},
                anchor_leaf="owner_alert_rule",
            )
            self.assertEqual(r_own.get("growth_mode"), "before_anchor")
            self.assertEqual(life.tree.node("owner_alert_rule")["parent"], "awake_own")
            self.assertEqual(r_own["parent"], "awake_own")
            self.assertLess(float(r_own["order"]), float(life.tree.node("owner_alert_rule")["order"]))

            # 4. Hard leaf `named` & `owner_message` -> NEVER wrapped, owner priority preserved
            r_named = life.tree.evolve(
                authority="own",
                op="add",
                name="custom_ping_rule",
                about="custom ping -> wake",
                when={"event": "custom.ping", "place": "p1"},
                do={"wake": True},
                anchor_leaf="named",
            )
            self.assertEqual(r_named.get("growth_mode"), "before_anchor")
            self.assertEqual(life.tree.node("named")["parent"], "dispatch")
            self.assertLess(float(r_named["order"]), float(life.tree.node("named")["order"]))

            r_om = life.tree.evolve(
                authority="own",
                op="add",
                name="after_owner_prefix_rule",
                about="custom note -> wake",
                when={"event": "custom.note", "place": "p1"},
                do={"wake": True},
                anchor_leaf="owner_message",
            )
            self.assertEqual(life.tree.node("owner_message")["parent"], "dispatch")
            self.assertGreater(
                float(r_om["order"]),
                float(life.tree.node("owner_message")["order"]),
                "soft node must NEVER preempt hard owner_message prefix",
            )
        finally:
            life.close()

    def test_03_fallback_narrowing_guard_rejects_unconstrained_in_evolve_and_preview(self):
        life = self._life()
        try:
            for bad_when in (
                {"always": True},
                {"event": "*"},
                {"event": "*", "match": {"scope": "world"}},
                {"all": [{"always": True}]},
                {"any": [{"event": "feed.new_item"}, {"event": "*"}]},
            ):
                with self.assertRaises(ValueError, msg=f"expected rejection for {bad_when}"):
                    life.tree.evolve(
                        authority="own",
                        op="add",
                        name="bad_broad_rule",
                        about="too broad",
                        when=bad_when,
                        do={"nothing": True},
                        anchor_leaf="unhandled_world",
                    )
                prev = life.tree_evolve(
                    "main",
                    {
                        "op": "preview",
                        "name": "bad_broad_rule",
                        "about": "too broad",
                        "when": bad_when,
                        "do": {"nothing": True},
                        "anchor_leaf": "unhandled_world",
                    },
                )
                self.assertFalse(prev.get("valid"), msg=f"preview must reject {bad_when}: {prev}")

            # Narrowed conditions MUST be accepted in both preview and evolve
            for idx, good_when in enumerate((
                {"event": "feed.new_item"},
                {"event": "*", "place": "repo_a"},
                {"event": "*", "match": {"feed_id": "rss1"}},
                {"fact": "chat_place", "is": "repo_a"},
            )):
                prev_ok = life.tree_evolve(
                    "main",
                    {
                        "op": "preview",
                        "name": f"good_narrow_{idx}",
                        "about": "narrowed",
                        "when": good_when,
                        "do": {"nothing": True},
                        "anchor_leaf": "unhandled_world",
                    },
                )
                self.assertTrue(prev_ok.get("valid"), msg=f"preview rejected valid {good_when}: {prev_ok}")
                self.assertEqual(prev_ok.get("growth_mode"), "before_anchor")
        finally:
            life.close()

    def test_04_tick_time_matched_path_persisted_survives_subsequent_tree_mutation(self):
        life = self._life()
        try:
            life.tree.evolve(
                authority="own",
                op="add",
                name="custom_feed_leaf",
                about="feed -> wake",
                when={"event": "feed.new_item"},
                do={"wake": True},
                parent="awake_own",
                before="paced_own",
            )
            ev = {"kind": "feed.new_item", "scope": "world", "place": "rss1", "data": {"title": "hello"}}
            view = life._view(ev, chat="main")
            taken = life.tree.judge(view, record_use=False)
            self.assertEqual(taken["node"], "custom_feed_leaf")
            expected_path = ["root", "dispatch", "awake_own", "custom_feed_leaf"]
            self.assertEqual(taken["path"], expected_path)

            # Capture wake job without executing background model loop
            captured_jobs = []
            orig_submit = life._submit
            life._submit = lambda job, persist=True: captured_jobs.append(job)
            try:
                life._answer("main", taken, ev, view=view)
            finally:
                life._submit = orig_submit

            self.assertEqual(len(captured_jobs), 1)
            job = captured_jobs[0]
            self.assertEqual(job.data.get("matched_path"), expected_path)
            self.assertEqual(life._last_matched_leaf.get("main"), "custom_feed_leaf")
            self.assertEqual(life._last_matched_path.get("main"), expected_path)

            # Mutate the tree BEFORE _record_wake_trace runs (wrap `custom_feed_leaf`)
            life.tree.evolve(
                authority="own",
                op="add",
                name="custom_feed_exception",
                about="exception -> nothing",
                when={"event": "feed.new_item", "place": "rss1"},
                do={"nothing": True},
                anchor_leaf="custom_feed_leaf",
            )
            # Live path of custom_feed_leaf has now changed!
            self.assertNotEqual(life.tree.path_of("custom_feed_leaf"), expected_path)

            # Record wake trace -> MUST persist the original tick-time matched_path!
            life._record_wake_trace("main", job, [ev], answer=None, start_seq=0, ended_silently=True)
            rows = life.compiler.trace.read()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].get("matched_path"), expected_path)

            # topology_audit consumes persisted matched_path directly
            topo = life.tree.topology_audit(recent_traces=rows)
            anchors = topo.get("recent_anchors") or []
            self.assertEqual(len(anchors), 1)
            self.assertEqual(anchors[0]["path"], expected_path)
            self.assertEqual(anchors[0]["leaf"], "custom_feed_leaf")
            self.assertEqual(anchors[0]["count"], 1)
            self.assertTrue(anchors[0]["still_present"])

            # Remove custom_feed_leaf -> persisted trace anchor still intact, still_present becomes False
            life.tree.evolve(authority="own", op="remove", name="custom_feed_leaf")
            topo2 = life.tree.topology_audit(recent_traces=life.compiler.trace.read())
            self.assertEqual(topo2["recent_anchors"][0]["path"], expected_path)
            self.assertFalse(topo2["recent_anchors"][0]["still_present"])
        finally:
            life.close()

    def test_05_explicit_placement_and_inject_leaves_backward_compatible(self):
        life = self._life()
        try:
            life.tree.evolve(
                authority="own",
                op="add",
                name="specific_leaf",
                about="specific -> wake",
                when={"event": "demo.ev"},
                do={"wake": True},
                parent="awake_own",
                before="paced_own",
            )
            # Explicit placement ignores anchor_leaf and never wraps
            exp = life.tree.evolve(
                authority="own",
                op="add",
                name="explicit_sibling",
                about="explicit -> nothing",
                when={"event": "demo.other"},
                do={"nothing": True},
                parent="awake_own",
                before="paced_own",
                anchor_leaf="specific_leaf",
            )
            self.assertEqual(exp.get("growth_mode"), "explicit")
            self.assertEqual(life.tree.node("specific_leaf")["parent"], "awake_own")
            self.assertEqual(exp.get("ancestor_chain"), ["root", "dispatch", "awake_own", "explicit_sibling"])

            # Inject leaf ignores anchor_leaf and routes to context_assembly
            inj = life.tree.evolve(
                authority="own",
                op="add",
                name="ctx_hint_leaf",
                about="ctx hint",
                when={"action": "respond"},
                do={"inject": {"text": "keep concise"}},
                anchor_leaf="specific_leaf",
            )
            self.assertEqual(inj.get("growth_mode"), "default_slot")
            self.assertEqual(inj["parent"], "context_assembly")
            self.assertEqual(life.tree.node("specific_leaf")["parent"], "awake_own")
            self.assertEqual(inj.get("ancestor_chain"), ["root", "context_assembly", "ctx_hint_leaf"])
        finally:
            life.close()

    def test_06_preview_evolve_parity_and_distill_anchor_alignment(self):
        life = self._life()
        try:
            life.tree.evolve(
                authority="own",
                op="add",
                name="feed_watcher",
                about="feed -> wake",
                when={"event": "feed.new_item"},
                do={"wake": True},
                parent="awake_own",
                before="paced_own",
            )
            # 1. Preview simulates local_wrap without mutating live tree
            prev = life.tree_evolve(
                "main",
                {
                    "op": "preview",
                    "name": "mute_feed_blog",
                    "about": "mute blog feed",
                    "when": {"event": "feed.new_item", "place": "blog_rss"},
                    "do": {"nothing": True},
                    "anchor_leaf": "feed_watcher",
                },
            )
            self.assertTrue(prev.get("valid"))
            self.assertEqual(prev.get("growth_mode"), "local_wrap")
            self.assertEqual(prev.get("wrapped_leaf"), "feed_watcher")
            self.assertTrue(prev.get("wrapper"))
            # Live tree untouched
            self.assertIsNone(life.tree.node("mute_feed_blog"))
            self.assertEqual(life.tree.node("feed_watcher")["parent"], "awake_own")

            # 2. PolicyCompiler.distill() uses persisted matched_path to local_wrap editable soft leaf
            for _ in range(3):
                life.compiler.trace.append({
                    "chat": "main",
                    "place": "blog_rss",
                    "trigger_node": "feed_watcher",
                    "matched_path": ["root", "dispatch", "awake_own", "feed_watcher"],
                    "event_kind": "feed.new_item",
                    "scope": "world",
                    "addressed": False,
                    "decision": "silent_done",
                })
            dist_res = life.compiler.distill()
            self.assertEqual(len(dist_res["compiled"]), 1)
            compiled_name = dist_res["compiled"][0]
            compiled_node = life.tree.node(compiled_name)
            watcher_node = life.tree.node("feed_watcher")
            self.assertEqual(compiled_node["parent"], watcher_node["parent"])
            self.assertNotEqual(watcher_node["parent"], "awake_own")
            self.assertLess(float(compiled_node["order"]), float(watcher_node["order"]))
        finally:
            life.close()

    def test_07_topology_audit_detectors_and_atomic_batch_lift_up(self):
        life = self._life()
        try:
            # Build shared parent + two sub-branches with duplicate inject leaves -> lift_candidate
            life.tree.evolve(
                authority="own",
                op="batch",
                ops=[
                    {"op": "add", "name": "ctx_proj", "kind": "parallel", "policy": "collect",
                     "parent": "context_assembly", "when": {"action": "ship_pr"}, "about": "ship_pr root"},
                    {"op": "add", "name": "branch_a", "kind": "selector",
                     "parent": "ctx_proj", "when": {"fact": "chat_place", "is": "repo_a"}, "about": "repo_a"},
                    {"op": "add", "name": "branch_b", "kind": "selector",
                     "parent": "ctx_proj", "when": {"fact": "chat_place", "is": "repo_b"}, "about": "repo_b"},
                    {"op": "add", "name": "leaf_a", "kind": "leaf", "parent": "branch_a",
                     "when": {"always": True}, "do": {"inject": {"memory": ["shared_rule"]}}, "about": "dup a"},
                    {"op": "add", "name": "leaf_b", "kind": "leaf", "parent": "branch_b",
                     "when": {"always": True}, "do": {"inject": {"memory": ["shared_rule"]}}, "about": "dup b"},
                ],
            )
            # Shadowed siblings inside a selector
            life.tree.evolve(
                authority="own",
                op="batch",
                ops=[
                    {"op": "add", "name": "shadow_sel", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "shadow test"},
                    {"op": "add", "name": "broad_ev", "kind": "leaf", "parent": "shadow_sel", "order": 100.0,
                     "when": {"event": "build.done"}, "do": {"nothing": True}, "about": "broad"},
                    {"op": "add", "name": "narrow_ev", "kind": "leaf", "parent": "shadow_sel", "order": 200.0,
                     "when": {"event": "build.done", "place": "repo_a"}, "do": {"wake": True}, "about": "narrow"},
                ],
            )
            # Single-child wrapper + flat sprawl (6 custom soft leaves under one parent)
            sprawl_ops = [
                {"op": "add", "name": "solo_wrap", "kind": "selector", "parent": "awake_own",
                 "before": "paced_own", "when": {"always": True}, "about": "solo"},
                {"op": "add", "name": "solo_child", "kind": "leaf", "parent": "solo_wrap",
                 "when": {"event": "solo.ev"}, "do": {"nothing": True}, "about": "only child"},
                {"op": "add", "name": "sprawl_hub", "kind": "selector", "parent": "awake_own",
                 "before": "paced_own", "when": {"always": True}, "about": "sprawl hub"},
            ] + [
                {"op": "add", "name": f"sprawl_leaf_{i}", "kind": "leaf", "parent": "sprawl_hub",
                 "when": {"event": f"sprawl.ev_{i}"}, "do": {"wake": True}, "about": f"sprawl {i}"}
                for i in range(6)
            ]
            life.tree.evolve(authority="own", op="batch", ops=sprawl_ops)

            audit = life.tree.topology_audit()
            self.assertTrue(audit["has_findings"])

            # 1. lift_candidates
            lifts = [c for c in audit["lift_candidates"] if c["lca"] == "ctx_proj"]
            self.assertEqual(len(lifts), 1)
            self.assertEqual(lifts[0]["nodes"], ["leaf_a", "leaf_b"])
            self.assertEqual(lifts[0]["count"], 2)
            self.assertEqual(lifts[0]["ancestor_chain"], ["root", "context_assembly", "ctx_proj"])

            # 2. shadowed_siblings
            shadows = [s for s in audit["shadowed_siblings"] if s["parent"] == "shadow_sel"]
            self.assertEqual(len(shadows), 1)
            self.assertEqual(shadows[0]["earlier"], "broad_ev")
            self.assertEqual(shadows[0]["shadowed"], "narrow_ev")

            # 3. single_child_wrappers
            solos = [w for w in audit["single_child_wrappers"] if w["node"] == "solo_wrap"]
            self.assertEqual(len(solos), 1)
            self.assertEqual(solos[0]["children"], ["solo_child"])

            # 4. flat_sprawl
            sprawls = [f for f in audit["flat_sprawl"] if f["parent"] == "sprawl_hub"]
            self.assertEqual(len(sprawls), 1)
            self.assertEqual(sprawls[0]["count"], 6)

            # Atomic batch lift-up resolves the lift_candidate to 0!
            life.tree.evolve(
                authority="own",
                op="batch",
                ops=[
                    {"op": "remove", "name": "leaf_a"},
                    {"op": "remove", "name": "leaf_b"},
                    {"op": "add", "name": "lifted_shared_rule", "kind": "leaf", "parent": "ctx_proj",
                     "when": {"always": True}, "do": {"inject": {"memory": ["shared_rule"]}},
                     "about": "lifted to ctx_proj"},
                ],
            )
            audit_after = life.tree.topology_audit()
            lifts_after = [c for c in audit_after["lift_candidates"] if c["lca"] == "ctx_proj"]
            self.assertEqual(lifts_after, [])
        finally:
            life.close()

    def test_08_audit_doctor_state_l4_privacy_api_acp_dreaming_and_mcp_schema_cap(self):
        from harness_agent.tree.migration import doctor
        from harness_agent.runtime.session import _LIFE_TOOL_METADATA

        life = self._life()
        try:
            # Create a degenerate single-child wrapper so topology_audit has actionable findings even with 0 behaviors
            life.tree.evolve(
                authority="own",
                op="batch",
                ops=[
                    {"op": "add", "name": "solo_box", "kind": "selector", "parent": "awake_own",
                     "before": "paced_own", "when": {"always": True}, "about": "solo box"},
                    {"op": "add", "name": "solo_leaf", "kind": "leaf", "parent": "solo_box",
                     "when": {"event": "solo.ping"}, "do": {"nothing": True}, "about": "solo leaf"},
                ],
            )
            life._last_matched_leaf["main"] = "solo_leaf"
            life._last_matched_path["main"] = ["root", "dispatch", "awake_own", "solo_box", "solo_leaf"]

            # 1. Tree.audit() preserves promoted/demoted and adds topology_audit
            ta = life.tree.audit()
            self.assertIn("promoted", ta)
            self.assertIn("demoted", ta)
            self.assertIn("topology_audit", ta)
            self.assertTrue(ta["topology_audit"]["has_findings"])

            # 2. migration.doctor() is strictly read-only and includes topology_audit
            head_before = life.tree.git.head_sha()
            doc = doctor(self.identity)
            self.assertEqual(life.tree.git.head_sha(), head_before)
            self.assertTrue(doc["git_clean"])
            self.assertIn("topology_audit", doc)
            self.assertTrue(doc["topology_audit"]["has_findings"])

            # 3. life__state: private includes topology_audit; shared room strictly omits/redacts it (L4)
            priv_state = life.state_snapshot("main")
            self.assertIn("topology_audit", priv_state)
            self.assertTrue(priv_state["topology_audit"]["has_findings"])

            life.places["commons"] = _FakeRoomPlace("commons")
            room_chat = "place-commons-room-lounge"
            life.chats.ensure(room_chat, kind="place", place="commons", thing="commons:lounge", title="#lounge")
            shared_state = life.state_snapshot(room_chat)
            self.assertNotIn("topology_audit", shared_state)
            if isinstance(shared_state.get("schema_health"), dict):
                self.assertNotIn("topology_audit", shared_state["schema_health"])

            # 4. Direct-API consolidate_topology triggers on topology_audit findings even with <2 behaviors
            asked_payloads = []
            orig_ask = life.learning._ask
            def _fake_ask(system, content, chat):
                asked_payloads.append((system, json.loads(content)))
                return {"noop": True}
            life.learning._ask = _fake_ask
            try:
                life.learning.consolidate_topology(life.clock())
            finally:
                life.learning._ask = orig_ask
            self.assertEqual(len(asked_payloads), 1, "consolidate_topology must trigger on topology_audit findings")
            sys_prompt, body = asked_payloads[0]
            self.assertIn("topology_audit", body)
            self.assertTrue(body["topology_audit"]["has_findings"])
            self.assertIn("lift_candidates", sys_prompt)

            # 5. ACP submit_quiet_dream & quiet_review parity
            dream_wakes = []
            review_wakes = []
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
            self.assertEqual(len(dream_jobs), 1, "ACP dream must schedule quiet_dream when topology_audit has findings")
            self.assertIsInstance(dream_jobs[0].data.get("topology_audit"), dict)
            self.assertTrue(dream_jobs[0].data["topology_audit"]["has_findings"])

            # Verify Life._run surfaces topology_audit in ACP dream_ev AND matched anchor in private quiet_review
            fake_sess = mock.MagicMock()
            fake_sess.wake.side_effect = lambda why, evs, silent_only=False: (
                dream_wakes.append(evs[0]) if evs and evs[0]["kind"] == "learning.consolidate_ready"
                else review_wakes.append(evs[0])
            )
            orig_session_fn = life._session
            life._session = lambda c: fake_sess
            try:
                life._run("main", dream_jobs[0])
                from harness_agent.runtime.life import Job
                rev_job_priv = Job("wake", "main", why=["quiet learning review"], whose="own",
                                   node="quiet_review", review_only=True)
                life._run("main", rev_job_priv)
                rev_job_shared = Job("wake", room_chat, why=["quiet learning review"], whose="own",
                                     node="quiet_review", review_only=True)
                life._run(room_chat, rev_job_shared)
            finally:
                life._session = orig_session_fn

            self.assertEqual(len(dream_wakes), 1)
            self.assertIn("topology_audit", dream_wakes[0]["data"])
            self.assertTrue(dream_wakes[0]["data"]["topology_audit"]["has_findings"])

            self.assertEqual(len(review_wakes), 2)
            priv_rev_data = review_wakes[0]["data"]
            shared_rev_data = review_wakes[1]["data"]
            self.assertEqual(priv_rev_data.get("last_matched_leaf"), "solo_leaf")
            self.assertEqual(
                priv_rev_data.get("last_matched_path"),
                ["root", "dispatch", "awake_own", "solo_box", "solo_leaf"],
            )
            self.assertNotIn("last_matched_leaf", shared_rev_data)
            self.assertNotIn("last_matched_path", shared_rev_data)

            # 6. MCP tree_evolve schema budget <= 1450B & additionalProperties=False
            desc, schema = _LIFE_TOOL_METADATA["tree_evolve"]
            encoded = json.dumps({"name": "tree_evolve", "description": desc, "inputSchema": schema})
            self.assertLessEqual(len(encoded.encode("utf-8")), 1450)
            self.assertIs(schema.get("additionalProperties"), False)
            self.assertIn("anchor_leaf", schema["properties"])
        finally:
            life.close()

    def test_09_nothing_reflex_preserves_last_matched_anchor(self):
        life = self._life()
        try:
            life.tree.evolve(
                authority="own",
                op="batch",
                ops=[
                    {
                        "op": "add",
                        "name": "feed_wake_leaf",
                        "about": "important feed -> wake",
                        "when": {"event": "feed.new_item", "place": "rss_good"},
                        "do": {"wake": True},
                        "parent": "awake_own",
                        "before": "paced_own",
                    },
                    {
                        "op": "add",
                        "name": "feed_browse_skip_excess",
                        "about": "excess feed -> nothing",
                        "when": {"event": "feed.new_item", "place": "rss_noisy"},
                        "do": {"nothing": True},
                        "parent": "awake_own",
                        "before": "paced_own",
                    },
                ],
            )
            good_ev = {"kind": "feed.new_item", "scope": "world", "place": "rss_good", "data": {"title": "signal"}}
            good_view = life._view(good_ev, chat="main")
            good_taken = life.tree.judge(good_view, record_use=False)
            self.assertEqual(good_taken["node"], "feed_wake_leaf")
            expected_good_path = ["root", "dispatch", "awake_own", "feed_wake_leaf"]
            self.assertEqual(good_taken["path"], expected_good_path)

            orig_submit = life._submit
            life._submit = lambda job, persist=True: None
            try:
                life._answer("main", good_taken, good_ev, view=good_view)
            finally:
                life._submit = orig_submit

            self.assertEqual(life._last_matched_leaf.get("main"), "feed_wake_leaf")
            self.assertEqual(life._last_matched_path.get("main"), expected_good_path)

            # Pure `{"nothing": True}` suppression reflex firing in _answer MUST NOT overwrite
            # _last_matched_leaf or _last_matched_path for target_chat.
            noisy_ev = {"kind": "feed.new_item", "scope": "world", "place": "rss_noisy", "data": {"title": "noise"}}
            noisy_view = life._view(noisy_ev, chat="main")
            noisy_taken = life.tree.judge(noisy_view, record_use=False)
            self.assertEqual(noisy_taken["node"], "feed_browse_skip_excess")
            self.assertEqual(noisy_taken["answer"], {"nothing": True})

            life._answer("main", noisy_taken, noisy_ev, view=noisy_view)
            self.assertEqual(
                life._last_matched_leaf.get("main"),
                "feed_wake_leaf",
                "pure nothing reflex must not overwrite _last_matched_leaf",
            )
            self.assertEqual(
                life._last_matched_path.get("main"),
                expected_good_path,
                "pure nothing reflex must not overwrite _last_matched_path",
            )
        finally:
            life.close()

    def test_10_nontree_wake_omits_stale_matched_path_while_tree_wake_persists(self):
        from harness_agent.runtime.life import Job

        life = self._life()
        try:
            life.tree.evolve(
                authority="own",
                op="add",
                name="feed_wake_leaf",
                about="important feed -> wake",
                when={"event": "feed.new_item", "place": "rss_good"},
                do={"wake": True},
                parent="awake_own",
                before="paced_own",
            )
            good_ev = {"kind": "feed.new_item", "scope": "world", "place": "rss_good", "data": {"title": "signal"}}
            good_view = life._view(good_ev, chat="main")
            good_taken = life.tree.judge(good_view, record_use=False)
            expected_good_path = ["root", "dispatch", "awake_own", "feed_wake_leaf"]
            self.assertEqual(good_taken["path"], expected_good_path)

            captured_jobs = []
            orig_submit = life._submit
            life._submit = lambda job, persist=True: captured_jobs.append(job)
            try:
                life._answer("main", good_taken, good_ev, view=good_view)
            finally:
                life._submit = orig_submit

            self.assertEqual(life._last_matched_path.get("main"), expected_good_path)

            # Non-tree wakes (node=None, no matched_path, e.g. chat.child_done / resumed_after_restart)
            # MUST NOT steal stale _last_matched_path[chat] into decision-trace.jsonl.
            for kind, why in (
                ("chat.child_done", ["child window completed"]),
                ("resumed_after_restart", ["resumed after restart"]),
            ):
                nontree_ev = {"kind": kind, "scope": "life", "data": {"source": kind}}
                nontree_job = Job("wake", "main", why=why, whose="own", node=None)
                life._record_wake_trace("main", nontree_job, [nontree_ev], answer=None, start_seq=0, ended_silently=True)

            rows = life.compiler.trace.read()
            self.assertEqual(len(rows), 2)
            for row, expected_kind in zip(rows, ("chat.child_done", "resumed_after_restart")):
                self.assertEqual(row.get("event_kind"), expected_kind)
                self.assertIsNone(row.get("trigger_node"))
                self.assertNotIn(
                    "matched_path",
                    row,
                    f"non-tree wake ({expected_kind}) must not inherit stale matched_path",
                )

            # Tree-routed wakes (node set) STILL persist accurate matched_path, both when
            # job carries tick-time matched_path and when falling back via cached path / tree.path_of.
            job_with_path = captured_jobs[0]
            life._record_wake_trace("main", job_with_path, [good_ev], answer=None, start_seq=0, ended_silently=True)
            job_node_only = Job("wake", "main", why=["tree wake"], whose="own", node="feed_wake_leaf")
            life._record_wake_trace("main", job_node_only, [good_ev], answer=None, start_seq=0, ended_silently=True)

            # Also verify fallback to tree.path_of(trigger_node) when cache has a different leaf
            life._last_matched_path["main"] = ["root", "dispatch", "unhandled_world"]
            job_node_uncached = Job("wake", "main", why=["tree wake"], whose="own", node="feed_wake_leaf")
            life._record_wake_trace("main", job_node_uncached, [good_ev], answer=None, start_seq=0, ended_silently=True)

            rows_after = life.compiler.trace.read()
            self.assertEqual(len(rows_after), 5)
            for idx in (2, 3, 4):
                self.assertEqual(rows_after[idx].get("trigger_node"), "feed_wake_leaf")
                self.assertEqual(rows_after[idx].get("matched_path"), expected_good_path)
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
