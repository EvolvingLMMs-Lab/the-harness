"""What growth takes from ended turns, on the real Life, Behavior Tree and clock."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401
from harness_agent.memory import state
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import MAIN, Life
from harness_agent.tree.tree_git import EXT_NEXTGEN_NODES
from harness_agent.tree.reactions import Tree
from test_evolution_closure_invariants import _ManualClock, _no_model


class TestGrowthEpisodes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, HARNESS_HOME=tmp.name, HARNESS_DATA=tmp.name))
        self.clock = _ManualClock()
        self.commons = CommonsSpace(Path(tmp.name) / "commons", clock=self.clock)
        self.addCleanup(self.commons.close)
        self.ident = state.create("event-settlement")
        self._start()

    def _start(self):
        self.life = Life(self.ident, clock=self.clock, orient_on_start=False)
        self.life.start()
        self.life.paused = True
        self.addCleanup(self.life.close)
        self.life.attach_commons(self.commons, connect_place=False)
        self.maint = self.life.maintenance

    def _record(self, **kwargs):
        return self.maint.record_settled_episode(
            branch="unhandled_world",
            trigger_event={"kind": "world.heartbeat"}, **kwargs,
        )

    def _ready(self):
        return self.life._view(chat=MAIN, now=self.clock())["facts"]["settled_unmaintained_episodes"]

    def test_only_ended_turns_are_ready_and_at_once(self):
        self._record(was_silent=True)
        self._record(verbs=["life__commons"], has_substantive_work=True)   # nothing waits for an answer
        for status in ("error", "failed", "refused", "interrupted"):
            self.assertIsNone(self._record(status=status))
        before = self.maint.state_path.read_bytes()
        self.assertEqual([self._ready(), self._ready()], [2, 2])
        self.assertEqual(self.maint.state_path.read_bytes(), before)
        res = self.maint.maintain_from_settled_episodes(blank_runner=_no_model)
        self.assertNotIn("settlements", res)
        self.assertEqual(self._ready(), 0)
        self.assertEqual(self.maint.snapshot()["valuable_wakes"], 1)
        self.assertEqual(self.maint.snapshot()["wasted_wakes"], 1)

    def test_an_identity_from_before_the_shared_world_was_removed_starts(self):
        """Its files hold a world, version stamps, a queue of unsettled wakes and leaves over
        names nothing produces any more."""
        self._record(was_silent=True)
        self._record(was_silent=True)
        self.life.tree.add("quiet_when_seen", when={"all": [{"event": "world.idle"}, {"fact": "unread_world_changes", "lte": 0}]},
                           do={"nothing": True}, parent="awake_own", kind="leaf", about="old fact", authority="owner")
        self.life.tree.add("stale_quality", when={"event": "world.rule.quality_stale"}, do={"nothing": True},
                           parent="awake_own", kind="leaf", about="old event", authority="owner")
        self.life.close()
        home = self.ident.directory
        world = json.dumps({"schema": "world-v1", "version": 41, "entities": {}})
        (home / "world-state.json").write_text(world, encoding="utf-8")
        old = json.loads(self.maint.state_path.read_text(encoding="utf-8"))
        first, second = old["settled_episodes"]
        first.update(world_version=39, wake_ts=first["ts"])
        second.update(world_version=40, wake_ts=second["ts"], status="failed")
        pending = {"episode_id": 1, "chat": MAIN, "branch": "unhandled_world", "trigger_event": {"kind": "world.heartbeat"},
                   "verbs": [], "precursor_nodes": [], "context_nodes": [], "world_version": 39, "wake_ts": first["ts"],
                   "deadline_ts": first["ts"] + 3600.0, "terminal": False, "has_substantive_work": False, "was_silent": True}
        old.update(settler={"pending": [pending], "settled": []}, settlement_trees={"1": []})
        self.maint.state_path.write_text(json.dumps(old), encoding="utf-8")
        queue = [{"id": "wake-old", "kind": "wake", "chat": MAIN, "why": ["old"], "whose": "own", "world_version": 40}]
        (home / "life-state.json").write_text(json.dumps({"paused": True, "queue": queue}), encoding="utf-8")

        self._start()
        self.assertEqual(self._ready(), 1, "the wake that waited to be settled is ready, the failed one is not")
        self.maint.maintain_from_settled_episodes(blank_runner=_no_model)
        self.assertEqual(self._ready(), 0)
        self.assertNotIn("settler", self.maint.state_snapshot())
        self.assertIsNotNone(self.life.tree.node("quiet_when_seen"))
        idle = self.life._view({"kind": "world.idle", "scope": "internal", "data": {}}, chat=MAIN, now=self.clock())
        self.assertNotIn("quiet_when_seen", [t["node"] for t in self.life.tree.judge_tick(idle, record_use=False).taken])
        self.life.close()
        self.assertEqual((home / "world-state.json").read_text(encoding="utf-8"), world)
        self.assertIsNotNone(Tree(self.ident).node("stale_quality"))

    def test_one_tick_drains_ready_growth_beyond_one_prompt(self):
        self.life.blank_llm_fn = _no_model
        for _ in range(9):
            self._record(was_silent=True)
        self.life.paused = False
        self.life._tick()
        self.assertEqual(self._ready(), 0)
        snap = self.maint.snapshot()
        self.assertEqual(snap["last_blank_episode_id"], 9)
        self.assertEqual(snap["wasted_wakes"], 9)
        self.assertEqual(snap["blank_maintenance_runs"], 2)
        self.life._tick()
        self.assertEqual(self.maint.snapshot()["blank_maintenance_runs"], 2)

    def test_growth_reports_the_successful_tail_batch(self):
        for _ in range(9):
            self._record(was_silent=True)

        def runner(request):
            if len(request["event"]["data"]["settled_episodes"]) > 1:
                return '{"action":"none"}'
            return json.dumps({
                "action": "solidify_reflex", "node_name": "quiet_heartbeat",
                "when": {"event": "world.heartbeat"}, "do": {"nothing": True},
                "about": "Ignore routine heartbeats",
            })

        result = self.maint.run_evolve_blank(MAIN, args={"blank_runner": runner})
        first, tail = result["growth_batches"]
        self.assertFalse(first["solidified"])
        self.assertTrue(tail["solidified"], tail["reason"])
        self.assertIsNotNone(self.life.tree.node("quiet_heartbeat"))
        self.assertTrue(result["solidified"])
        for field in ("node_name", "action", "reason", "commit_sha"):
            self.assertEqual(result[field], tail[field])
        self.assertEqual(self._ready(), 0)

    def test_idle_defaults_preserve_both_existing_dispatch_paths(self):
        tree = self.life.tree.clone_memory()
        for name, parent, event in (
            ("custom_quiet", "cognitive_branches", "world.custom"),
            ("absorbed_change", "awake_own", "world.changed"),
        ):
            tree.add(name, when={"event": event}, do={"nothing": True}, parent=parent,
                     order=90.0, kind="leaf", about="Handle a known change", authority="owner")
        now = self.clock()
        for weight in (0.5, 1.8):
            tree.dynamics.set_slow_weight("cognitive_world_probe", weight, now=now, persist=False)
            for kind, expected in (("world.custom", "custom_quiet"), ("world.changed", "absorbed_change")):
                with self.subTest(weight=weight, kind=kind):
                    event = {"kind": kind, "scope": "world", "place": "ops", "data": {}}
                    view = self.life._view(event, chat=MAIN, now=now)
                    view["facts"].update(asleep=False, paused=False, busy=False, chat_busy=False,
                                         proactive_mode="on", pace_ok=True, idle_backoff_ok=True)
                    self.assertEqual(tree.judge_tick(view, record_use=False).primary["node"], expected)

    def test_seed_gates(self):
        nodes = {n["name"]: n for n in EXT_NEXTGEN_NODES}
        maintenance = nodes["evolution_blank_maintenance"]
        self.assertNotIn("chat_quiet_seconds", json.dumps(maintenance["when"]))
        self.assertNotIn("cooldown", maintenance.get("decorator", {}))
        for name in ("body_idle_settle", "cognitive_world_probe"):
            self.assertNotIn("drive_gte", json.dumps(nodes[name]["when"]))
            self.assertNotIn("refractory", nodes[name].get("decorator", {}))
        self.assertEqual(nodes["cognitive_branches"]["selection"], "modulated")
        self.assertEqual(nodes["body_idle_settle"]["when"], {"event": "world.idle"})
        self.assertIn({"event": "world.idle"}, nodes["cognitive_world_probe"]["when"]["all"])
        self.assertEqual(nodes["idle_fallback"]["selection"], "modulated")
        awake_order = self.life.tree.node("awake_own")["order"]
        self.assertLess(nodes["cognitive_branches"]["order"], awake_order)
        self.assertGreater(nodes["idle_fallback"]["order"], awake_order)
        for name in ("body_idle_settle", "cognitive_world_probe"):
            self.assertEqual(nodes[name]["parent"], "idle_fallback")
