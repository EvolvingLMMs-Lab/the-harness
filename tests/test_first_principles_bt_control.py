"""Contract & regression tests for first-principles Behavior Tree control:
1. Zero Python hidden control gates (`OWNER_IDLE_SECONDS`, `SKILL_ESCALATE_COOLDOWN`,
   `_work()` hidden `pace` kill-switch, `world_coalesced` envelope forgery, node-name switches).
2. Zero non-first-principles fixed-duration timer priors on seed BT nodes (`active_idle` 10s,
   `quiet_review` 120s, `dreaming` 300s/900s/43200s, `unhandled_world` 120s cooldown) and in
   learning/memory (`ARCHIVE_DAYS = 30`, `RECALL_HALF_LIFE_DAYS = 30`, zombie constants).
3. Unified canonical `Tree.tick(root, B)` for `judge_situations` (Sequence / Inverter / Selector)
   and P1 cleanups (point calendar entries without `until`, `stale_hours` default 0).
"""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401
import harness  # noqa: F401
from harness_agent.memory import learning as learning_mod
from harness_agent.runtime import life as life_mod
from harness_agent.memory import state as state_mod
from harness_agent.runtime.life import MAIN, Life
from harness_agent.memory.state import Identity


class _Clock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class _SilentModel:
    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return {"text": ""}


class FirstPrinciplesBTControlTests(unittest.TestCase):
    def _make_life(self, *, clock: _Clock | None = None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        ident = Identity("fp", root=root)
        clk = clock or _Clock()
        life = Life(ident, model=lambda *_a, **_kw: _SilentModel(), clock=clk)
        self.addCleanup(lambda: life.chats.close() if hasattr(life.chats, "close") else None)
        return life, ident, clk

    def test_owner_chat_does_not_trip_desktop_hardware_input_or_300s_lock(self):
        life, _ident, clk = self._make_life()
        self.assertFalse(hasattr(life_mod, "OWNER_IDLE_SECONDS"))

        # Owner chatting updates objective `owner_idle_seconds` without falsely activating desktop yield.
        life.record_owner_active(True, source="chat")
        f0 = life._view(now=clk.now)["facts"]
        self.assertEqual(f0["owner_idle_seconds"], 0.0)
        self.assertFalse(f0["desktop_input_active"])
        self.assertFalse(f0["owner_active"])

        clk.now += 45.0
        f1 = life._view(now=clk.now)["facts"]
        self.assertEqual(f1["owner_idle_seconds"], 45.0)
        self.assertFalse(f1["desktop_input_active"])

        # Physical desktop input activates L4 desktop signal only within safety.OWNER_SECONDS (2.0s).
        life.record_owner_active(True, source="desktop")
        f2 = life._view(now=clk.now + 0.5)["facts"]
        self.assertTrue(f2["desktop_input_active"])
        self.assertTrue(f2["owner_active"])

        f3 = life._view(now=clk.now + 3.0)["facts"]
        self.assertFalse(f3["desktop_input_active"])
        self.assertFalse(f3["owner_active"])
        self.assertGreaterEqual(f3["desktop_input_idle_seconds"], 3.0)

    def test_pacing_lives_solely_on_behavior_tree_no_python_double_gate(self):
        # Use wall-clock `time.time()` here because spending.Account records with wall time.
        clk = _Clock(time.time())
        life, ident, clk = self._make_life(clock=clk)
        ident.set_setting("daily_budget", 2.0)
        ident.set_setting("reserve", 0.0)
        life.identity.budget_available = lambda: True

        # Charge $1.50 in the last hour -> exceeds hourly pace when >1h left, or charge $1.90 if late in day.
        acc = ident.account()
        acc.set_limits(2.0, 0, 0.0)
        acc.charge(MAIN, {"cost_usd": 1.20, "input_tokens": 100, "output_tokens": 50}, source={"whose": "own"})
        facts = life._view(now=clk.now)["facts"]
        self.assertIn("own_spent_1h_usd", facts)
        self.assertIn("own_hourly_allowance_usd", facts)
        self.assertGreaterEqual(facts["own_spent_1h_usd"], 1.20)
        self.assertFalse(facts["pace_ok"])

        # L4 may_wake MUST NOT silently kill own wakes for hourly pace when daily budget remains.
        self.assertIsNone(life.may_wake("own"))

        # Once daily budget is actually exhausted, L4 hard guardrail blocks with "asleep".
        acc.charge(MAIN, {"cost_usd": 0.90, "input_tokens": 100, "output_tokens": 50}, source={"whose": "own"})
        self.assertEqual(life.may_wake("own"), "asleep")

    def test_skill_escalation_routes_through_behavior_tree_no_hidden_cooldown(self):
        life, _ident, _clk = self._make_life()
        self.assertFalse(hasattr(life_mod, "SKILL_ESCALATE_COOLDOWN"))
        self.assertFalse(hasattr(life, "_skill_escalate_cooldowns"))

        # Install a self-tested 0-LLM skill that escalates on every call.
        code = "def main(event=None, **kw):\n    return {'escalate': 'need human judgment'}\n"
        test = "assert main({})['escalate']\n"
        res = life.learning.learn_skill(MAIN, {
            "name": "ping_escalate",
            "description": "Always escalates",
            "body": "Always escalates to System 2.",
            "code": code,
            "test": test,
        })
        self.assertEqual(res.get("learned"), "ping_escalate", res)

        wakes: list[tuple] = []
        orig_wake = life.wake
        life.wake = lambda chat, why, **kw: wakes.append((chat, why, kw))
        try:
            # Two consecutive runs immediately escalate twice via dedicated `skill_escalated`
            # (zero hidden Python SKILL_ESCALATE_COOLDOWN dict).
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            self.assertEqual(len(wakes), 2)
            self.assertIn("ping_escalate", wakes[0][1])
            self.assertEqual(wakes[0][2].get("node"), "skill_escalated")

            # A cooldown on `unhandled_world` MUST NOT drop `skill_escalated`!
            life.tree.evolve(
                authority="owner",
                op="edit",
                name="unhandled_world",
                decorator={"cooldown": 60.0},
            )
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            self.assertEqual(len(wakes), 4)

            # Adding a standard BT Cooldown decorator on `skill_escalated` itself throttles natively via the tree.
            life.tree.evolve(
                authority="owner",
                op="edit",
                name="skill_escalated",
                decorator={"cooldown": 60.0},
            )
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            life.run_skill(MAIN, "ping_escalate", {}, {"kind": "x"}, {"node": "custom_node"})
            self.assertEqual(len(wakes), 5)
        finally:
            life.wake = orig_wake

    def test_zero_fixed_duration_timer_priors_on_seed_bt_nodes(self):
        life, _ident, _clk = self._make_life()
        uw = life.tree.node("unhandled_world")
        ai = life.tree.node("active_idle")
        qr = life.tree.node("quiet_review")
        dr = life.tree.node("dreaming")
        tm = life.tree.node("thought_momentum")

        # 1. unhandled_world: zero 120s cooldown, explicit busy facts, declarative reflex_miss flag.
        self.assertFalse((uw.get("decorator") or {}).get("cooldown"))
        uw_when = json.dumps(uw["when"])
        self.assertIn("chat_busy", uw_when)
        self.assertIn("place_thread_busy", uw_when)
        self.assertTrue(uw["do"]["wake"].get("reflex_miss"))

        # 2. active_idle: zero 10s magic timer, explicit idle_settled + fault_backoff_active, declarative settle_on_quiet.
        ai_when = json.dumps(ai["when"])
        self.assertNotIn("idle_seconds", ai_when)
        self.assertIn("idle_settled", ai_when)
        self.assertIn("fault_backoff_active", ai_when)
        self.assertTrue(ai["do"]["wake"].get("settle_on_quiet"))

        # 3. thought_momentum: declarative settle_on_quiet + emit_settled=False (zero node-name hardcode).
        self.assertTrue(tm["do"]["wake"].get("settle_on_quiet"))
        self.assertIs(tm["do"]["wake"].get("emit_settled"), False)

        # 4. quiet_review: zero 120s debounce prior.
        qr_when = json.dumps(qr["when"])
        self.assertNotIn("chat_quiet_seconds", qr_when)
        self.assertIn("pending_review", qr_when)

        # 5. dreaming: zero 300s/900s/43200s fixed-duration priors; structural pressure facts only.
        dr_when = json.dumps(dr["when"])
        self.assertNotIn("idle_seconds", dr_when)
        self.assertNotIn("since_consolidated", dr_when)
        self.assertIn("substantive_turns_since_dream", dr_when)
        self.assertIn("memory_delta_count", dr_when)
        self.assertIn("hot_memory_ratio", dr_when)
        self.assertFalse((dr.get("decorator") or {}).get("cooldown"))

        # 6. Life.__init__ does not register duplicate tick:learning peeking hook.
        self.assertNotIn("tick:learning", life.hooks)

    def test_no_calendar_age_auto_archival_or_recall_half_life(self):
        for stale_const in (
            "ARCHIVE_DAYS",
            "REVIEW_QUIET",
            "CONSOLIDATE_IDLE",
            "CONSOLIDATE_COOLDOWN",
            "CONSOLIDATE_MAX_INTERVAL",
            "PROMOTE_USES",
        ):
            self.assertFalse(hasattr(learning_mod, stale_const), f"zombie constant still present: {stale_const}")
        self.assertFalse(hasattr(state_mod, "RECALL_HALF_LIFE_DAYS"))

        life, ident, clk = self._make_life()
        # Add a skill and an old memory, then advance clock 365 days.
        code = "def main(event=None, **kw):\n    return {'ok': True}\n"
        test = "assert main({})['ok']\n"
        res = life.learning.learn_skill(MAIN, {
            "name": "ancient_skill",
            "description": "old skill",
            "body": "old",
            "code": code,
            "test": test,
        })
        self.assertEqual(res.get("learned"), "ancient_skill", res)

        ident.remember(
            "ancient_rule", "critical invariant alpha",
            source="owner", expected=ident.memory()["revision"], scope="global",
        )
        ident.remember(
            "fresh_rule", "critical invariant alpha",
            source="owner", expected=ident.memory()["revision"], scope="global",
        )
        # Age ancient_rule's stored timestamp by 365 days on disk to prove recall has no half-life decay.
        ancient_entry = next(r for r in ident._all_entries(archived=False) if r["key"] == "ancient_rule")
        ancient_path = ident.directory / "memory" / ancient_entry["file"]
        raw = ancient_path.read_text(encoding="utf-8")
        ancient_path.write_text(
            raw.replace(f"updated: {ancient_entry['updated']}", f"updated: {time.time() - 365 * 86400:.2f}"),
            encoding="utf-8",
        )

        far_future = time.time() + 365 * 86400
        self.assertEqual(life.learning.archive(far_future), [])
        self.assertTrue((ident.library / "skills" / "ancient_skill.py").exists())

        # Recall does NOT penalize older memory with a 30-day half-life decay.
        hits = ident.recall("critical invariant alpha", now=far_future)
        by_key = {h["key"]: h["score"] for h in hits}
        self.assertEqual(by_key["ancient_rule"], by_key["fresh_rule"])

    def test_judge_situations_uses_canonical_tick_with_sequence_and_inverter(self):
        life, _ident, clk = self._make_life()
        # Add a Sequence situation subtree with an Inverter-decorated condition child under `dispatch`.
        life.tree.evolve(
            authority="owner",
            op="add",
            name="seq_guard",
            kind="sequence",
            parent="dispatch",
            before="awake_own",
            when={"always": True},
            do=None,
            about="sequence situation test",
        )
        life.tree.evolve(
            authority="owner",
            op="add",
            name="not_busy_cond",
            kind="leaf",
            parent="seq_guard",
            when={"fact": "busy", "is": True},
            decorator={"inverter": True},
            do=None,
            about="inverted busy guard",
        )
        life.tree.evolve(
            authority="owner",
            op="add",
            name="seq_action",
            kind="leaf",
            parent="seq_guard",
            when={"fact": "battery", "below": 15},
            do={"remind": "low battery while idle"},
            about="remind on low battery when not busy",
        )
        held: set[str] = set()
        # busy=True -> Inverter(True)=FAILURE -> Sequence aborts cleanly.
        fired_busy = life.tree.judge_situations(
            {"event": None, "facts": {"busy": True, "battery": 10}, "now": clk.now},
            held,
        )
        self.assertEqual([f["node"] for f in fired_busy], [])
        # busy=False -> Inverter(False)=SUCCESS -> seq_action fires via canonical tick(root, B).
        fired_idle = life.tree.judge_situations(
            {"event": None, "facts": {"busy": False, "battery": 10}, "now": clk.now + 1},
            held,
        )
        self.assertEqual([f["node"] for f in fired_idle], ["seq_action"])

    def test_calendar_point_reminder_without_until_does_not_block_free_slot(self):
        life, _ident, clk = self._make_life()
        # Point reminder starting at t+10s with NO `until`: at t+60s it must NOT claim a fake 30m active block.
        life.calendar.add(title="ping reminder", at=clk.now + 10.0, kind="reminder", by="agent")
        snap = life.calendar.slot_snapshot(clk.now + 60.0)
        self.assertFalse(snap["calendar_active_block"])
        self.assertGreater(snap["free_slot_minutes"], 0)

        # Explicit span with `until` DOES occupy the slot cleanly.
        life.calendar.add(title="focus block", at=clk.now + 10.0, until=clk.now + 600.0, kind="plan", by="agent")
        snap2 = life.calendar.slot_snapshot(clk.now + 60.0)
        self.assertTrue(snap2["calendar_active_block"])
        self.assertEqual(snap2["free_slot_minutes"], 0)

    def test_stale_hours_defaults_to_zero_preserving_real_timestamps(self):
        life, ident, clk = self._make_life()
        old_ev = {"kind": "chat.message", "time": clk.now - 48 * 3600, "place": "p", "data": {"text": "old"}}
        recent, summary = life._split([old_ev])
        self.assertEqual(len(recent), 1)
        self.assertIsNone(summary)

        # Explicit user opt-in still works when configured > 0.
        ident.set_setting("stale_hours", 6.0)
        recent2, summary2 = life._split([old_ev])
        self.assertEqual(recent2, [])
        self.assertIsNotNone(summary2)

    def test_judge_tick_respects_ancestor_composite_selector_event_guard(self):
        life, _ident, clk = self._make_life()
        life.tree.evolve(
            authority="own",
            op="batch",
            ops=[
                {
                    "op": "add",
                    "name": "feed_digest_gate",
                    "kind": "selector",
                    "parent": "paced_own",
                    "before": "unhandled_world",
                    "when": {"event": "feed.new_item"},
                    "about": "route new feed items by hour and busyness",
                },
                {
                    "op": "add",
                    "name": "feed_quiet_hours",
                    "kind": "leaf",
                    "parent": "feed_digest_gate",
                    "when": {"fact": "hour", "in": [0, 1, 2, 3, 4, 5, 6, 7]},
                    "do": {"nothing": True},
                    "about": "skip feed items during quiet hours",
                },
                {
                    "op": "add",
                    "name": "feed_daytime_router",
                    "kind": "selector",
                    "parent": "feed_digest_gate",
                    "when": {"fact": "hour", "gte": 8},
                    "about": "daytime feed routing",
                },
                {
                    "op": "add",
                    "name": "feed_browse_paced",
                    "kind": "leaf",
                    "parent": "feed_daytime_router",
                    "when": {"fact": "busy", "is": False},
                    "do": {"wake": {"whose": "own", "mode": "wake"}},
                    "about": "browse feed item when idle during daytime",
                },
                {
                    "op": "add",
                    "name": "feed_browse_skip_excess",
                    "kind": "leaf",
                    "parent": "feed_daytime_router",
                    "when": {"always": True},
                    "do": {"nothing": True},
                    "about": "skip feed item when busy",
                },
            ],
        )

        base_facts = {
            "asleep": False,
            "paused": False,
            "pace_ok": True,
            "proactive_mode": "on",
            "learning_mode": "on",
            "chat_busy": False,
            "place_thread_busy": False,
            "owner_active": False,
            "working_in": [],
        }
        feed_ev = {"kind": "feed.new_item", "scope": "world", "place": "feeds", "data": {"title": "hello"}}
        commons_ev = {"kind": "commons.message", "scope": "world", "place": "commons", "data": {"text": "hi"}}

        # 1. Quiet hours (hour=2) -> matches feed_quiet_hours (nothing), never falls through to unhandled_world.
        res_quiet = life.tree.judge_tick(
            {"event": feed_ev, "facts": {**base_facts, "hour": 2, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertIsNotNone(res_quiet.primary)
        self.assertEqual(res_quiet.primary["node"], "feed_quiet_hours")
        self.assertEqual(res_quiet.primary["answer"], {"nothing": True})
        self.assertIn({"event": "feed.new_item"}, res_quiet.primary["matched_conditions"])

        # 2. Daytime idle (hour=14, busy=False) -> nested composite depth 2 matches feed_browse_paced (wake).
        res_day_idle = life.tree.judge_tick(
            {"event": feed_ev, "facts": {**base_facts, "hour": 14, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertIsNotNone(res_day_idle.primary)
        self.assertEqual(res_day_idle.primary["node"], "feed_browse_paced")
        self.assertIn("wake", res_day_idle.primary["answer"])

        # 3. Daytime busy (hour=14, busy=True) -> always-fallback child matches feed_browse_skip_excess (nothing).
        res_day_busy = life.tree.judge_tick(
            {"event": feed_ev, "facts": {**base_facts, "hour": 14, "busy": True}, "now": clk.now},
            record_use=False,
        )
        self.assertIsNotNone(res_day_busy.primary)
        self.assertEqual(res_day_busy.primary["node"], "feed_browse_skip_excess")
        self.assertEqual(res_day_busy.primary["answer"], {"nothing": True})

        # 4. Unrelated event (commons.message) -> ancestor gate fails; falls through to unhandled_world.
        res_unrelated = life.tree.judge_tick(
            {"event": commons_ev, "facts": {**base_facts, "hour": 2, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertIsNotNone(res_unrelated.primary)
        self.assertEqual(res_unrelated.primary["node"], "unhandled_world")

        # 5. Situation evaluation (event=None) -> NONE of the event-gated children ever fire as situations.
        for h, b in ((2, False), (14, False), (14, True)):
            fired = life.tree.judge_situations(
                {"event": None, "facts": {**base_facts, "hour": h, "busy": b}, "now": clk.now},
                set(),
            )
            fired_names = {f["node"] for f in fired}
            self.assertFalse(
                fired_names & {"feed_quiet_hours", "feed_browse_paced", "feed_browse_skip_excess"},
                f"event-gated children must not fire on event=None: {fired_names}",
            )
            self.assertEqual(
                life.tree.judge_tick(
                    {"event": None, "facts": {**base_facts, "hour": h, "busy": b}, "now": clk.now},
                    record_use=False,
                ).taken,
                [],
            )

    def test_judge_tick_respects_ancestor_sequence_event_guard(self):
        life, _ident, clk = self._make_life()
        life.tree.evolve(
            authority="owner",
            op="batch",
            ops=[
                {
                    "op": "add",
                    "name": "folder_pipeline",
                    "kind": "sequence",
                    "parent": "paced_own",
                    "before": "unhandled_world",
                    "when": {"event": "folder.changed", "place": "repo"},
                    "about": "run two-step skill pipeline on repo change",
                },
                {
                    "op": "add",
                    "name": "pipeline_step_1",
                    "kind": "leaf",
                    "parent": "folder_pipeline",
                    "when": {"fact": "busy", "is": False},
                    "do": {"skill": "lint_repo"},
                    "about": "step 1 lint",
                },
                {
                    "op": "add",
                    "name": "pipeline_step_2",
                    "kind": "leaf",
                    "parent": "folder_pipeline",
                    "when": {"always": True},
                    "do": {"skill": "summarize_repo"},
                    "about": "step 2 summarize",
                },
            ],
        )

        base_facts = {
            "asleep": False,
            "paused": False,
            "pace_ok": True,
            "proactive_mode": "on",
            "learning_mode": "on",
            "chat_busy": False,
            "place_thread_busy": False,
            "owner_active": False,
            "working_in": [],
        }
        repo_ev = {"kind": "folder.changed", "scope": "world", "place": "repo", "data": {"files": ["a.py"]}}
        other_ev = {"kind": "commons.message", "scope": "world", "place": "commons", "data": {"text": "hi"}}

        # Matching event + busy=False -> Sequence returns both skill leaves in order.
        res_ok = life.tree.judge_tick(
            {"event": repo_ev, "facts": {**base_facts, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual([t["node"] for t in res_ok.taken], ["pipeline_step_1", "pipeline_step_2"])

        # Matching event + busy=True -> step 1 fails, Sequence aborts and falls through to unhandled_world.
        res_busy = life.tree.judge_tick(
            {"event": repo_ev, "facts": {**base_facts, "busy": True}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual([t["node"] for t in res_busy.taken], ["unhandled_world"])

        # Unrelated event -> does not execute pipeline.
        res_other = life.tree.judge_tick(
            {"event": other_ev, "facts": {**base_facts, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual([t["node"] for t in res_other.taken], ["unhandled_world"])

    def test_judge_tick_hybrid_ancestor_never_steals_unrelated_events(self):
        life, _ident, clk = self._make_life()
        life.tree.evolve(
            authority="own",
            op="batch",
            ops=[
                {
                    "op": "add",
                    "name": "hybrid_feed_or_idle",
                    "kind": "selector",
                    "parent": "paced_own",
                    "before": "unhandled_world",
                    "when": {
                        "any": [
                            {"event": "feed.new_item"},
                            {"fact": "busy", "is": False},
                        ]
                    },
                    "about": "hybrid event or idle composite",
                },
                {
                    "op": "add",
                    "name": "hybrid_child_always",
                    "kind": "leaf",
                    "parent": "hybrid_feed_or_idle",
                    "when": {"always": True},
                    "do": {"nothing": True},
                    "about": "always child under hybrid composite",
                },
            ],
        )

        base_facts = {
            "asleep": False,
            "paused": False,
            "pace_ok": True,
            "proactive_mode": "on",
            "learning_mode": "on",
            "chat_busy": False,
            "place_thread_busy": False,
            "owner_active": False,
            "working_in": [],
        }
        commons_ev = {"kind": "commons.message", "scope": "world", "place": "commons", "data": {"text": "hi"}}
        feed_ev = {"kind": "feed.new_item", "scope": "world", "place": "feeds", "data": {"title": "news"}}

        # Unrelated event when facts hold (busy=False) MUST NOT be stolen by hybrid_child_always.
        res_unrelated = life.tree.judge_tick(
            {"event": commons_ev, "facts": {**base_facts, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual(res_unrelated.primary["node"], "unhandled_world")

        # Explicit event matches both when busy=False and when busy=True.
        res_match_idle = life.tree.judge_tick(
            {"event": feed_ev, "facts": {**base_facts, "busy": False}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual(res_match_idle.primary["node"], "hybrid_child_always")

        res_match_busy = life.tree.judge_tick(
            {"event": feed_ev, "facts": {**base_facts, "busy": True}, "now": clk.now},
            record_use=False,
        )
        self.assertEqual(res_match_busy.primary["node"], "hybrid_child_always")

        # On event=None with busy=False, hybrid composite still fires cleanly as a situation.
        fired = life.tree.judge_situations(
            {"event": None, "facts": {**base_facts, "busy": False}, "now": clk.now},
            set(),
        )
        self.assertIn("hybrid_child_always", {f["node"] for f in fired})

    def test_preview_evolve_respects_ancestor_composite_event_guard_and_kleene_undetermined(self):
        from datetime import datetime

        t_now = datetime(2026, 12, 5, 16, 0, 0).timestamp()
        t_night = datetime(2026, 12, 5, 2, 15, 0).timestamp()
        t_day = datetime(2026, 12, 5, 14, 15, 0).timestamp()
        life, _ident, _clk = self._make_life(clock=_Clock(t_now))

        base_facts = {
            "asleep": False,
            "paused": False,
            "pace_ok": True,
            "proactive_mode": "on",
            "learning_mode": "on",
            "chat_busy": False,
            "place_thread_busy": False,
            "owner_active": False,
            "working_in": [],
        }
        # 1. Recorded traces with full facts: 1 quiet-hour feed, 1 daytime busy feed, 1 unrelated commons message.
        life.compiler.trace.append({
            "time": t_night,
            "chat": MAIN,
            "place": "feeds",
            "trigger_node": "unhandled_world",
            "event_kind": "feed.new_item",
            "scope": "world",
            "addressed": False,
            "decision": "silent_done",
            "facts": {**base_facts, "hour": 2, "busy": False},
        })
        life.compiler.trace.append({
            "time": t_day,
            "chat": MAIN,
            "place": "feeds",
            "trigger_node": "unhandled_world",
            "event_kind": "feed.new_item",
            "scope": "world",
            "addressed": False,
            "decision": "silent_done",
            "facts": {**base_facts, "hour": 14, "busy": True},
        })
        life.compiler.trace.append({
            "time": t_day + 60,
            "chat": MAIN,
            "place": "commons",
            "trigger_node": "unhandled_world",
            "event_kind": "commons.message",
            "scope": "world",
            "addressed": False,
            "decision": "replied",
            "facts": {**base_facts, "hour": 14, "busy": False},
        })

        preview = life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "preview_op": "batch",
                "ops": [
                    {
                        "op": "add",
                        "name": "feed_digest_gate",
                        "kind": "selector",
                        "parent": "paced_own",
                        "before": "unhandled_world",
                        "when": {"event": "feed.new_item"},
                        "about": "feed gate",
                    },
                    {
                        "op": "add",
                        "name": "feed_quiet_hours",
                        "kind": "leaf",
                        "parent": "feed_digest_gate",
                        "when": {"fact": "hour", "in": [0, 1, 2, 3, 4, 5, 6, 7]},
                        "do": {"nothing": True},
                        "about": "quiet hours skip",
                    },
                    {
                        "op": "add",
                        "name": "feed_browse_skip_excess",
                        "kind": "leaf",
                        "parent": "feed_digest_gate",
                        "when": {"always": True},
                        "do": {"nothing": True},
                        "about": "fallback skip",
                    },
                ],
            },
        )
        self.assertTrue(preview["valid"])
        self.assertEqual(preview["replayed_events"], 3)
        self.assertEqual(preview["changed_count"], 2)
        self.assertEqual(preview["newly_absorbed_count"], 2)
        self.assertEqual(preview["undetermined_count"], 0)
        after_nodes = [c["after_node"] for c in preview["changes"]]
        self.assertEqual(after_nodes, ["feed_quiet_hours", "feed_browse_skip_excess"])

        # 2. Legacy traces missing `busy`: only the 2 feed.new_item rows are undetermined,
        #    NOT the 1 unrelated commons.message row whose ancestor composite guard is definitively False.
        life.compiler.trace.path.unlink(missing_ok=True)
        for ts in (t_night, t_day):
            life.compiler.trace.append({
                "time": ts,
                "chat": MAIN,
                "place": "feeds",
                "trigger_node": "unhandled_world",
                "event_kind": "feed.new_item",
                "scope": "world",
                "addressed": False,
                "decision": "silent_done",
            })
        life.compiler.trace.append({
            "time": t_day + 60,
            "chat": MAIN,
            "place": "commons",
            "trigger_node": "unhandled_world",
            "event_kind": "commons.message",
            "scope": "world",
            "addressed": False,
            "decision": "replied",
        })

        preview_legacy = life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "preview_op": "batch",
                "ops": [
                    {
                        "op": "add",
                        "name": "feed_busy_gate",
                        "kind": "selector",
                        "parent": "paced_own",
                        "before": "unhandled_world",
                        "when": {"event": "feed.new_item"},
                        "about": "feed gate",
                    },
                    {
                        "op": "add",
                        "name": "feed_skip_when_not_busy",
                        "kind": "leaf",
                        "parent": "feed_busy_gate",
                        "when": {"not": {"fact": "busy", "is": True}},
                        "do": {"nothing": True},
                        "about": "skip feed when not busy",
                    },
                ],
            },
        )
        self.assertTrue(preview_legacy["valid"])
        self.assertEqual(preview_legacy["replayed_events"], 3)
        self.assertEqual(preview_legacy["changed_count"], 0)
        self.assertEqual(preview_legacy["undetermined_count"], 2)
        self.assertEqual(preview_legacy["missing_facts"], ["busy"])


if __name__ == "__main__":
    unittest.main()
