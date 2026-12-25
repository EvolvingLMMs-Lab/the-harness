"""End-to-end contract tests for the coupled Agent x World closed loop:
  1. ACP `blank_complete` extension hook parity (zero-context, zero-tool, fail-closed permissions).
  2. Analytic flip-clock (`next_flip_time`) and 0-LLM `body_idle_settle`
     and modulated `cognitive_world_probe` without polling loops.
  3. Lossless boot auto-upgrade syncing `cognitive_branches`/`body_idle_settle`/`cognitive_world_probe`
     while preserving all custom nodes.
"""

from __future__ import annotations

from concurrent.futures import Future
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401

from harness.runtime.decision.model import AgentChoice
from harness_agent.memory import state
from harness_agent.runtime.life import Life, MAIN
from harness_agent.tree.migration import auto_upgrade_if_eligible
from harness_agent.tree.reactions import Tree
from harness_external_agents.conversation import blank_complete_acp


class _ManualClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self._now = float(start)

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        self._now += float(seconds)
        return self._now


class _StubModel:
    def __init__(self, replies: list[str] | None = None) -> None:
        self._replies = list(replies or [])
        self.calls: list[dict] = []

    def complete(self, system: str, prompt: str = "", **_kw):
        self.calls.append({"system": system, "prompt": prompt})
        text = self._replies.pop(0) if self._replies else '{"wake_verdict":"valuable","action":"none"}'
        return SimpleNamespace(text=text, tool_calls=[], usage=None)

    def close(self) -> None:
        pass


class _FakeAcpRpcPeer:
    """In-memory JSON-RPC peer for deterministic offline verification of `blank_complete_acp`."""

    def __init__(self, *, reply_text: str, send_permission: bool = True, send_elicitation: bool = True) -> None:
        self.reply_text = reply_text
        self.send_permission = send_permission
        self.send_elicitation = send_elicitation
        self.requests: list[tuple[str, dict]] = []
        self.notifications: list[tuple[str, dict]] = []
        self.permission_replies: list[tuple[str, dict]] = []
        self.elicitation_replies: list[tuple[str, dict]] = []
        self.unregistered: list[tuple[str, bool]] = []
        self._handlers: dict[str, object] = {}

    def ensure_peer(self):
        return self

    def register(self, sid: str, handler) -> None:
        self._handlers[sid] = handler

    def unregister(self, sid: str, *, close_remote: bool = False) -> None:
        self._handlers.pop(sid, None)
        self.unregistered.append((sid, close_remote))

    def reply(self, identifier, *, result=None, error=None) -> None:
        if str(identifier).startswith("perm-"):
            self.permission_replies.append((str(identifier), result or error))
        else:
            self.elicitation_replies.append((str(identifier), result or error))

    def notify(self, method: str, params: dict) -> None:
        self.notifications.append((method, dict(params)))

    def request(self, method: str, params: dict) -> Future:
        self.requests.append((method, dict(params)))
        fut: Future = Future()
        if method == "session/new":
            fut.set_result({"sessionId": "blank-sid-1", "configOptions": [], "modes": {}})
            return fut
        if method == "session/prompt":
            sid = str(params["sessionId"])
            handler = self._handlers.get(sid)
            if handler is not None:
                if self.send_permission:
                    handler.on_acp_permission("perm-1", {"toolCall": {"title": "shell"}})
                if self.send_elicitation:
                    handler.on_acp_elicitation("elic-1", {"mode": "form"})
                handler.on_acp_update(
                    {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": self.reply_text},
                    }
                )
            fut.set_result({"stopReason": "end_turn"})
            return fut
        fut.set_result({})
        return fut


class _FakePeerPool:
    def __init__(self, shared_peer: _FakeAcpRpcPeer) -> None:
        self.shared_peer = shared_peer
        self.get_calls: list[dict] = []

    def get(self, agent, argv, environment=None, auth_method=None, *, scope_key=None):
        self.get_calls.append(
            {"agent": agent, "argv": list(argv), "scope_key": scope_key, "auth_method": auth_method}
        )
        return self.shared_peer


class TestAgentWorldClosedLoop(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._closables: list = []
        self._env_patch = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name},
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self.addCleanup(self._close_all)

    def _close_all(self) -> None:
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()

    def test_01_acp_blank_complete_hook_parity_and_fail_closed_permissions(self) -> None:
        """ACP blank_complete opens a zero-tool ephemeral session in an empty temp cwd,
        auto-denies permissions/elicitations fail-closed, closes session, and drives 1-shot
        solidification identically to API models."""
        verdict_json = json.dumps(
            {
                "wake_verdict": "wasted",
                "target_branch": "unhandled_world",
                "action": "solidify_reflex",
                "node_name": "absorb_acp_routine_ping",
                "parent": "awake_own",
                "when": {"event": "world.ping", "match": {"severity": "info"}},
                "do": {"nothing": True},
                "about": "routine info ping -> absorb at zero LLM cost",
            }
        )
        fake_peer = _FakeAcpRpcPeer(reply_text=verdict_json)
        fake_pool = _FakePeerPool(fake_peer)

        reply = blank_complete_acp(
            "acp:antigravity",
            ["agy", "acp"],
            system_prompt="Return compact JSON only.",
            prompt="Inspect settled episodes.",
            model="gemini-3-pro",
            peer_pool=fake_pool,
            timeout=10.0,
        )
        self.assertEqual(reply, verdict_json)
        self.assertEqual(fake_pool.get_calls[0]["scope_key"], "blank_evolution")
        new_req = next(p for m, p in fake_peer.requests if m == "session/new")
        self.assertEqual(new_req["mcpServers"], [], "Blank ACP session must mount zero MCP tools")
        self.assertTrue(
            "harness-blank-" in Path(new_req["cwd"]).name,
            "Blank ACP session must run in an empty isolated temp cwd",
        )
        self.assertEqual(
            fake_peer.permission_replies,
            [("perm-1", {"outcome": {"outcome": "cancelled"}})],
            "Permission requests in blank mode must fail closed",
        )
        self.assertEqual(
            fake_peer.elicitation_replies,
            [("elic-1", {"action": "decline"})],
            "Elicitations in blank mode must decline fail closed",
        )
        self.assertEqual(fake_peer.unregistered, [("blank-sid-1", True)])

        # End-to-end through MaintenanceEngine with an ACP AgentChoice model!
        ident = state.create("acp-parity-bot")
        clock = _ManualClock()
        acp_choice = AgentChoice({"model": "gemini-3-pro", "agent": "acp:antigravity"})
        life = Life(ident, model=lambda *_a, **_k: acp_choice, clock=clock, orient_on_start=False)
        life.start()
        life.paused = False
        self._closables.append(life)

        life._record_settled_turn_episode(
            MAIN,
            SimpleNamespace(data={"node": "unhandled_world"}),
            [{"kind": "world.ping", "place": "ops", "scope": "world", "own": False, "data": {"severity": "info"}}],
            [],
            has_substantive_work=False,
            ended_silently=True,
        )
        clock.advance(305.0)
        life.held.clear()

        def _fake_blank_hook(cfg, *, system_prompt="", prompt="", timeout=45.0, world_model=None):
            self.assertIs(world_model, life.world_model)
            self.assertEqual(cfg["backend"], "acp")
            self.assertEqual(cfg["agent"], "acp:antigravity")
            return verdict_json

        with mock.patch("harness.sdk.first", return_value=_fake_blank_hook):
            life._tick()

        self.assertIsNotNone(
            life.tree.node("absorb_acp_routine_ping"),
            "ACP backend must 1-shot solidify via blank_complete hook with full API parity",
        )
        st = life.state_snapshot(MAIN)["maintenance"]
        self.assertEqual(st["wasted_wakes"], 1)
        self.assertEqual(st["oneshot_solidified"], 1)

    def test_02_analytic_flip_clock_and_reachable_drive_triggers_body_and_world_probe(self) -> None:
        """The flip clock follows the dynamic wake boundary. An idle event can select a
        zero-cost posture while the probe is below it, and undisturbed quiet lifts probe drive."""
        ident = state.create("flip-clock-bot")
        clock = _ManualClock()
        stub = _StubModel()
        life = Life(ident, model=lambda *_a, **_k: stub, clock=clock, orient_on_start=False)
        life.start()
        life.paused = False
        self._closables.append(life)

        life._last_activity_at = clock()
        life._idle_settled = False
        dyn = life.tree.dynamics
        dyn.record_activation("active_idle", now=clock())
        dyn.set_slow_weight("cognitive_world_probe", 0.5, now=clock())
        life._tick()
        self.assertIsNone(dyn.state_of("body_idle_settle"))
        crossing = life._next_world_flip_at
        self.assertIsNotNone(crossing)
        self.assertGreater(crossing, clock())
        clock.advance(crossing - clock())
        life._tick()
        st_body = dyn.state_of("body_idle_settle")
        self.assertEqual(st_body.fire_count, 1)
        self.assertGreater(st_body.fatigue, 0.3)
        self.assertEqual(len(stub.calls), 0)
        self.assertNotIn("body_idle_settle", life._recent_precursors_for(MAIN, now=clock()))
        # An adjacent tick must not repeat the posture that just fired.
        clock.advance(10.0)
        life._tick()
        self.assertEqual(dyn.state_of("body_idle_settle").fire_count, 1)
        self.assertEqual(len(stub.calls), 0)

        # Undisturbed quiet is a loop whose tension lifts the probe over the boundary.
        quiet_since = clock()
        clock.advance(3600.0)
        loops = life._build_drive_loops(now=clock(), last_act=quiet_since, has_pending_work=False)
        probe_node = life.tree.node("cognitive_world_probe")
        probe_drive = dyn.effective_drive(probe_node, now=clock(), loops=loops)
        self.assertGreater(probe_drive, dyn.effective_drive(probe_node, now=clock(), loops=[]))
        self.assertGreaterEqual(probe_drive, dyn.wake_threshold(clock()))

    def test_03_lossless_boot_upgrade_syncs_nextgen_tags_and_preserves_custom_nodes(self) -> None:
        """Existing live 4plane-v2 trees with old untagged `body_idle_settle`/`cognitive_world_probe`
        and order=650 `cognitive_branches` auto-upgrade on boot while preserving all custom nodes."""
        ident = state.create("upgrade-sync-bot")
        tree = Tree(ident)
        # Simulate pre-upgrade live tree state (custom soft node + legacy untagged nextgen nodes)
        tree.add(
            "custom_owner_rule",
            when={"event": "world.custom_ping"},
            do={"nothing": True},
            about="custom user rule that must survive upgrade",
            parent="awake_own",
            authority="own",
        )
        for name, patch in (
            ("body_idle_settle", {"tags": [], "when": {"all": [{"event": "world.idle"}, {"drive_gte": 1.15}]}}),
            ("cognitive_world_probe", {"tags": []}),
        ):
            p = ident.directory / "tree" / "nodes" / f"{name}.json"
            data = json.loads(p.read_text(encoding="utf-8"))
            data.update(patch)
            if not data.get("tags"):
                data.pop("tags", None)
            p.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        # Commit simulated pre-upgrade tree cleanly (mirroring live 0.93.0-dev.578 agents on disk)
        import subprocess
        tree_dir = str(ident.directory / "tree")
        subprocess.run(["git", "-C", tree_dir, "add", "-A"], check=True, capture_output=True)
        subprocess.run(
            [
                "git",
                "-C",
                tree_dir,
                "-c",
                "user.name=Harness System",
                "-c",
                "user.email=test@example.com",
                "commit",
                "-m",
                "simulate pre-upgrade 4plane-v2 tree",
            ],
            check=True,
            capture_output=True,
        )

        report = auto_upgrade_if_eligible(ident)
        self.assertIsNotNone(report)
        self.assertTrue(report.get("ok"), f"Upgrade failed: {report}")

        upgraded = Tree(ident)
        self.assertIsNotNone(upgraded.node("custom_owner_rule"), "Custom soft node must survive upgrade")
        self.assertEqual(upgraded.node("cognitive_branches")["order"], 650.0)
        self.assertEqual(upgraded.node("idle_fallback")["order"], 750.0)
        self.assertEqual(upgraded.node("body_idle_settle").get("tags"), ["idle", "body", "rest"])
        self.assertEqual(upgraded.node("body_idle_settle")["when"], {"event": "world.idle"})
        self.assertEqual(upgraded.node("cognitive_world_probe").get("tags"), ["world", "explore", "probe", "novelty"])


class TestIdlePostureAppliedOnce(unittest.TestCase):
    """A zero-cost posture applied on an idle dispatch is excluded from selection until its
    gate drive drops below the wake boundary: a sustained crossing applies it once, an eligible
    sibling (the world probe) can win the next selection, and a fresh crossing re-arms it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _life(self, name: str, *, active_idle_weight: float | None):
        clock = _ManualClock()
        stub = _StubModel()
        life = Life(state.create(name), model=lambda *_a, **_k: stub, clock=clock, orient_on_start=False)
        with mock.patch.object(life, "_loop", return_value=None):   # ticks only from this test
            life.start()
        self.addCleanup(life.close)
        life.paused = False
        life._last_activity_at = clock()
        life._idle_settled = False
        dyn = life.tree.dynamics
        dyn.record_activation("active_idle", now=clock())
        if active_idle_weight is not None:
            dyn.set_slow_weight("active_idle", active_idle_weight, now=clock())
        dyn.set_slow_weight("cognitive_world_probe", 0.5, now=clock())
        taken: list[str] = []
        answer = life._answer

        def record(chat, item, *a, **k):
            taken.append(str((item or {}).get("node") or ""))
            return answer(chat, item, *a, **k)

        life._answer = record
        return life, clock, dyn, taken

    def _to_crossing(self, life, clock) -> None:
        life._tick()
        crossing = life._next_world_flip_at
        self.assertIsNotNone(crossing)
        clock.advance(crossing - clock())

    def test_sustained_crossing_applies_the_posture_once_and_the_probe_wins_next(self) -> None:
        life, clock, dyn, taken = self._life("posture-once", active_idle_weight=0.1)
        self._to_crossing(life, clock)
        life._tick()
        self.assertEqual(dyn.state_of("body_idle_settle").fire_count, 1)
        disp = life.tree.dispatcher
        body = life.tree.node("body_idle_settle")
        view = life._view(now=clock())
        # Precondition: the posture is still above the boundary (no re-arm by itself).
        self.assertGreaterEqual(disp.gate_drive(body, now=clock(), loops=tuple(view["loops"])),
                                disp.current_gamma(clock()))
        clock.advance(10.0)
        life._tick()
        self.assertEqual(dyn.state_of("body_idle_settle").fire_count, 1, "the posture applied twice")
        self.assertEqual(taken.count("body_idle_settle"), 1)
        self.assertIn("cognitive_world_probe", taken, "the eligible probe did not win once the posture was applied")

    def test_posture_re_arms_after_its_drive_drops_below_the_boundary(self) -> None:
        life, clock, dyn, taken = self._life("posture-rearm", active_idle_weight=0.1)
        self._to_crossing(life, clock)
        life._tick()
        disp = life.tree.dispatcher
        self.assertIn("body_idle_settle", disp._applied_postures)
        dyn.set_slow_weight("body_idle_settle", 0.01, now=clock())   # its drive falls below
        disp._rearm_applied_postures(now=clock(), loops=tuple(life._view(now=clock())["loops"]))
        self.assertNotIn("body_idle_settle", disp._applied_postures)
        dyn.set_slow_weight("body_idle_settle", 1.0, now=clock())    # and crosses again
        dyn.set_slow_weight("cognitive_world_probe", 0.01, now=clock())
        with mock.patch.object(type(disp), "should_probe_idle", return_value=True):
            life._tick()
        self.assertEqual(dyn.state_of("body_idle_settle").fire_count, 2)
        self.assertEqual(taken.count("body_idle_settle"), 2)

    def test_concurrent_ticks_at_one_crossing_apply_the_posture_once(self) -> None:
        life, clock, dyn, taken = self._life("posture-race", active_idle_weight=None)
        self._to_crossing(life, clock)
        barrier = threading.Barrier(2)
        disp = life.tree.dispatcher
        real = type(disp).should_probe_idle

        def gate(self_, *a, **k):
            out = real(self_, *a, **k)
            try:
                barrier.wait(timeout=0.5)   # both callers pass the readiness check together
            except threading.BrokenBarrierError:
                pass
            return out

        with mock.patch.object(type(disp), "should_probe_idle", gate):
            threads = [threading.Thread(target=life._tick) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual(dyn.state_of("body_idle_settle").fire_count, 1)
        self.assertEqual(taken.count("body_idle_settle"), 1)


if __name__ == "__main__":
    unittest.main()
