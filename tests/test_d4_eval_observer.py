"""Offline unit tests for D4 read-only observability, conservation curves, Git diff reporting,
strict #13/#15 auditing, and `--interactive-control` command handling.

Strictly offline (deterministic stub backends only, zero real LLM or network calls,
portable `sys.executable` only, zero modifications to production agent/app kernels).
"""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import sys
import tempfile
from typing import Any
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "avatar"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "tests"),
    str(_ROOT / "tools"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401,E402

import c2_autonomous_eval as eval_mod  # noqa: E402
from harness_agent.world import (  # noqa: E402
    AgentWorldRuntime,
    MechanicalTreeMaintenancePolicy,
    ModelCall,
    ModelOutput,
    QuotaPolicy,
)
from harness_agent.world.app_objects import build_app_handlers  # noqa: E402


def _observer_test_handlers() -> tuple[dict[str, Any], dict[str, int]]:
    """Offline test handlers allowing synthetic signal objects under /App/朋友圈 and read-only /App/朋友圈:读."""
    base_app = build_app_handlers(lambda: None)
    counts = {"moments_read": 0}

    def mkchild(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
        oid = ctx.create_child(
            str(args["name"]),
            data=copy.deepcopy(args.get("data") or {}),
            programs=args.get("programs") or None,
            permissions=args.get("permissions"),
        )
        return {"object_id": oid, "path": f"{ctx.self_path}/{args['name']}"}

    def set_data(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
        for k, v in (args.get("updates") or {}).items():
            ctx.write_data(k, copy.deepcopy(v))
        return {"updated": sorted((args.get("updates") or {}).keys())}

    def moments_read(ctx: Any, args: dict[str, Any]) -> dict[str, Any]:
        counts["moments_read"] += 1
        return {"moments": [{"moment_id": "m_1", "text": "hello"}], "read_count": counts["moments_read"]}

    base_moments_sync = base_app["app.moments.sync_event"]

    def moments_sync_wrapper(ctx: Any, args: dict[str, Any]) -> Any:
        if isinstance(args, dict) and args.get("type") == "_obs.mkchild":
            return mkchild(ctx, args)
        if isinstance(args, dict) and args.get("type") == "_obs.set_data":
            return set_data(ctx, args)
        return base_moments_sync(ctx, args)

    handlers: dict[str, Any] = {
        "app.moments.read": moments_read,
        "app.moments.sync_event": moments_sync_wrapper,
        "obs.mkchild": mkchild,
        "obs.set_data": set_data,
    }
    return handlers, counts


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    caller_path: str | None,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
) -> Any:
    caller_id = rt.world.resolve_path(caller_path) if caller_path is not None else None
    target_id = rt.world.resolve_path(target_path)
    assert target_id is not None
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="test_d4_observer",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


class TestD4EvalObserver(unittest.TestCase):
    """Verify D4 read-only evidence collection, curve computation, reporting, and interactive CLI."""

    def test_collect_evidence_mechanical_noise_absorption_zero_model_hit_and_report(self) -> None:
        class _SilentBackend:
            def __init__(self) -> None:
                self.calls = 0

            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                self.calls += 1
                return ModelOutput(text="ignore noisy ping", calls=(), usage={"calls": 1.0})

        backend = _SilentBackend()
        handlers, _ = _observer_test_handlers()

        with tempfile.TemporaryDirectory(prefix="d4_obs_noise_") as td:
            wdir = Path(td) / "world"
            ws_dir = Path(td) / "workspace"
            ws_dir.mkdir(parents=True, exist_ok=True)
            rt = AgentWorldRuntime(
                world_id="d4-obs-noise",
                root_dir=wdir,
                participant_id="koko",
                model_backend=backend,
                quota_policy=QuotaPolicy(unit="calls", limit=40.0),
                initial_time=1000.0,
                extra_handlers=handlers,
                maintenance_policy=MechanicalTreeMaintenancePolicy(noise_repeat_threshold=3),
                agent_profile={"display_name": "Koko", "persona_summary": "", "workspace_dir": str(ws_dir)},
            )
            rt.start(connect_app=False)
            try:
                from harness_agent.world import ProgramSpec

                progs = {
                    "_obs_set_data": ProgramSpec(name="_obs_set_data", mode="handler", handler="obs.set_data").to_dict(),
                }
                _, exc = _exec_as(
                    rt,
                    caller_path="/App/朋友圈",
                    target_path="/App/朋友圈",
                    program_name="sync_event",
                    args={"type": "_obs.mkchild", "name": "noise_feed", "data": {"state": "idle", "seq": 0}, "programs": progs},
                )
                self.assertIsNone(exc)
                # Creation triggered wake 1; 2 more updates hit threshold=3 -> absorb_noise creates mech_silence_*
                for idx in range(1, 3):
                    rt.advance_clock(10.0, raise_on_error=True)
                    _, exc = _exec_as(
                        rt,
                        caller_path="/App/朋友圈/noise_feed",
                        target_path="/App/朋友圈/noise_feed",
                        program_name="_obs_set_data",
                        args={"updates": {"state": "idle", "seq": idx}},
                    )
                    self.assertIsNone(exc)
                self.assertEqual(backend.calls, 3)

                # 4th & 5th matching noise signals hit mech_silence_* with 0 model calls!
                for idx in range(3, 5):
                    rt.advance_clock(10.0, raise_on_error=True)
                    _, exc = _exec_as(
                        rt,
                        caller_path="/App/朋友圈/noise_feed",
                        target_path="/App/朋友圈/noise_feed",
                        program_name="_obs_set_data",
                        args={"updates": {"state": "idle", "seq": idx}},
                    )
                    self.assertIsNone(exc)
                self.assertEqual(backend.calls, 3)

                agent_ev = eval_mod._collect_agent_evidence("koko", rt, ws_dir)
            finally:
                rt.stop()

        # 1. Verify D1-D3 persisted fields captured on wake_triggers
        wakes = agent_ev["wake_triggers"]
        self.assertGreaterEqual(len(wakes), 5)
        self.assertTrue(all(isinstance(w.get("taken"), list) and len(w["taken"]) > 0 for w in wakes))
        self.assertTrue(all(isinstance(w.get("dynamics_summary"), dict) for w in wakes))
        sample_dyn = wakes[-1]["dynamics_summary"]
        for key in ("wake_rate", "capacity_rate", "shadow_price", "marginal_cost", "global_threshold", "regime", "tracked_nodes"):
            self.assertIn(key, sample_dyn)
        self.assertIn("wake_on_proactive_flip", sample_dyn["tracked_nodes"])
        self.assertIsNotNone(sample_dyn["tracked_nodes"]["wake_on_proactive_flip"]["slow_weight"])

        # 2. Verify tree_evolution_summary: real Git commit, mechanical source, diff, and subsequent 0-model hits
        ev_sum = agent_ev["tree_evolution_summary"]
        self.assertGreaterEqual(ev_sum["non_seed_commit_count"], 1)
        self.assertGreaterEqual(ev_sum["maintenance_action_counts"].get("absorb_noise", 0), 1)
        silence_nodes = [n for n in ev_sum["hit_evolved_nodes"] if n.startswith("mech_silence_")]
        self.assertTrue(silence_nodes, ev_sum)
        snode = silence_nodes[0]
        hit_info = ev_sum["evolved_node_hits"][snode]
        self.assertGreaterEqual(hit_info["hit_count"], 2)
        self.assertGreaterEqual(hit_info["zero_model_hits"], 2)
        self.assertEqual(hit_info["oracle_hits"], 0)
        self.assertEqual(len(hit_info["hit_action_ids"]), hit_info["hit_count"])

        non_seed_commit = ev_sum["non_seed_commits"][0]
        self.assertEqual(non_seed_commit["source"], "mechanical_maintenance")
        self.assertEqual(non_seed_commit["maintenance_kind"], "absorb_noise")
        self.assertTrue(non_seed_commit["action_id"])
        self.assertIn(snode, non_seed_commit["diff"])
        self.assertTrue(agent_ev["tree_git_patch"])

        # 3. Verify early vs late conservation curve & zero-model ratio increase
        cc = agent_ev["conservation_curve"]
        self.assertEqual(cc["total_decisions"], len(wakes))
        self.assertEqual(cc["quota_policy"]["unit"], "calls")
        self.assertEqual(cc["quota_policy"]["limit"], 40.0)
        self.assertIsNone(cc["quota_policy"]["window_seconds"])
        self.assertGreater(cc["late"]["zero_model_ratio"], cc["early"]["zero_model_ratio"])
        self.assertIn("wake_on_proactive_flip", cc["overall"]["proactive_weights"])

        # 4. Verify audit #13 marks 已涌现 (commit + subsequent hit) & report renders all 3 new sections
        evidence = {
            "meta": {
                "finished_at_utc": "2027-01-01T00:00:00+00:00",
                "backend": "stub",
                "model": "stub",
                "max_oracle_steps": 4,
                "quota_per_agent": 40.0,
                "quota_policy": {"unit": "calls", "limit": 40.0, "window_seconds": None},
                "interactive_control": True,
                "rounds_completed": 0,
                "manual_flips": 0,
                "elapsed_seconds": 0.5,
                "run_dir": str(wdir),
                "port": 12345,
                "task_policy_id": "null",
                "evidence_json_path": "x.evidence.json",
            },
            "platform": {},
            "agents": {"koko": agent_ev},
        }
        audit = eval_mod.audit_c2_evidence(evidence)
        item13 = next(it for it in audit["items"] if it["id"] == 13)
        self.assertEqual(item13["status"], "已涌现")
        self.assertTrue(any(snode in line for line in item13["evidence"]))

        md = eval_mod.render_report_markdown(evidence, audit)
        self.assertIn("行为树自主/机械演化与真实 `git log -p` 节点 JSON diff", md)
        self.assertIn("```diff", md)
        self.assertIn(snode, md)
        self.assertIn("前期 vs 后期全局守恒曲线与零模型占比对照", md)
        self.assertIn("QuotaPolicy(unit='calls', limit=40.0", md)
        self.assertIn("零模型处理", md)
        self.assertIn("零模型决策直接完成", md)
        self.assertIn("机械自维护", md)
        # Verify Review Calibration #3 verified source paths in environment checklist
        self.assertIn("src/harness/host/server.py", md)
        self.assertIn("src/harness/app_services/task_policies/null_policy.py", md)
        self.assertIn("src/harness/app_services/browser.py", md)
        self.assertIn("packages/agent/harness_agent/tree/tree_git.py", md)

    def test_collect_evidence_solidified_readonly_skill_relay_and_skill_results(self) -> None:
        step = {"n": 0}

        class _ReadAndWriteBackend:
            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                step["n"] += 1
                return ModelOutput(
                    text=f"check moments and record note #{step['n']}",
                    calls=(
                        ModelCall("/App/朋友圈", "读", {}),
                        ModelCall("/Agent/记忆", "写记录", {"key": f"seen_{step['n']}", "value": step["n"]}),
                    ),
                    usage={"calls": 1.0},
                )

        handlers, counts = _observer_test_handlers()
        with tempfile.TemporaryDirectory(prefix="d4_obs_skill_") as td:
            wdir = Path(td) / "world"
            ws_dir = Path(td) / "workspace"
            ws_dir.mkdir(parents=True, exist_ok=True)
            rt = AgentWorldRuntime(
                world_id="d4-obs-skill",
                root_dir=wdir,
                participant_id="koko",
                model_backend=_ReadAndWriteBackend(),
                quota_policy=QuotaPolicy(unit="calls", limit=40.0),
                initial_time=2000.0,
                extra_handlers=handlers,
                maintenance_policy=MechanicalTreeMaintenancePolicy(solidify_repeat_threshold=2),
            )
            rt.start(connect_app=False)
            try:
                from harness_agent.world import ProgramSpec

                progs = {
                    "_obs_set_data": ProgramSpec(name="_obs_set_data", mode="handler", handler="obs.set_data").to_dict(),
                }
                # Wake 1 (creation) + Wake 2 (update) on /App/朋友圈/feed_watch -> solidifies Gate-0 read-only skill relay
                _, exc = _exec_as(
                    rt,
                    caller_path="/App/朋友圈",
                    target_path="/App/朋友圈",
                    program_name="sync_event",
                    args={"type": "_obs.mkchild", "name": "feed_watch", "data": {"state": "active", "seq": 1}, "programs": progs},
                )
                self.assertIsNone(exc)
                rt.advance_clock(10.0, raise_on_error=True)
                _, exc = _exec_as(
                    rt,
                    caller_path="/App/朋友圈/feed_watch",
                    target_path="/App/朋友圈/feed_watch",
                    program_name="_obs_set_data",
                    args={"updates": {"state": "active", "seq": 2}},
                )
                self.assertIsNone(exc)
                # 3rd wake executes the solidified skill before wake_on_local_field and records skill_results
                rt.advance_clock(10.0, raise_on_error=True)
                _, exc = _exec_as(
                    rt,
                    caller_path="/App/朋友圈/feed_watch",
                    target_path="/App/朋友圈/feed_watch",
                    program_name="_obs_set_data",
                    args={"updates": {"state": "active", "seq": 3}},
                )
                self.assertIsNone(exc)
                agent_ev = eval_mod._collect_agent_evidence("koko", rt, ws_dir)
            finally:
                rt.stop()

        self.assertGreaterEqual(counts["moments_read"], 4)  # 3 model calls + >=1 zero-model skill prefetch
        ev_sum = agent_ev["tree_evolution_summary"]
        self.assertGreaterEqual(ev_sum["maintenance_action_counts"].get("solidify_readonly_skill", 0), 1)
        skill_wakes = [w for w in agent_ev["wake_triggers"] if w.get("skill_results")]
        self.assertTrue(skill_wakes, agent_ev["wake_triggers"])
        self.assertEqual(skill_wakes[0]["skill_results"][0]["path"], "/App/朋友圈")
        self.assertEqual(skill_wakes[0]["skill_results"][0]["program"], "读")

        evidence = {"meta": {"backend": "stub"}, "platform": {}, "agents": {"koko": agent_ev}}
        audit = eval_mod.audit_c2_evidence(evidence)
        md = eval_mod.render_report_markdown(evidence, audit)
        self.assertIn("零模型只读预取 (`skill`)", md)
        self.assertIn("/App/朋友圈:读", md)

    def test_audit_item13_strictly_distinguishes_commit_only_from_commit_plus_hit(self) -> None:
        base_agent = {
            "oracle_invocation_count": 1,
            "oracle_invocations": [],
            "wake_triggers": [
                {
                    "seq": 1,
                    "action_id": "act_1",
                    "trigger_kind": "local_field_changed",
                    "woke_oracle": True,
                    "wake_effective": True,
                    "calls_in_wake": 1,
                    "taken": ["inject_local_field", "wake_on_local_field"],
                    "maintenance": {
                        "mutated": True,
                        "actions": [
                            {
                                "kind": "absorb_noise",
                                "applied": True,
                                "node_name": "mech_silence_demo",
                                "commit_sha": "abc12345deadbeef",
                            }
                        ],
                    },
                }
            ],
            "program_counts": {},
            "call_timeline": [],
            "workspace_files": [],
            "memory_keys": [],
            "tree_node_names": [*sorted(eval_mod.SEED_NODE_NAMES), "mech_silence_demo"],
            "tree_git_log": [
                {"sha": "abc12345deadbeef", "short": "abc12345", "message": "mech: absorb noise", "nodes": ["mech_silence_demo"]},
                {"sha": "00000000seed0000", "short": "00000000", "message": "seed", "nodes": ["root"]},
            ],
        }
        # Commit exists, but 0 subsequent hits -> 弱涌现 (NOT 已涌现)
        audit_weak = eval_mod.audit_c2_evidence({"meta": {}, "platform": {}, "agents": {"koko": base_agent}})
        item13_weak = next(it for it in audit_weak["items"] if it["id"] == 13)
        self.assertEqual(item13_weak["status"], "弱涌现")
        self.assertIn("尚未命中", item13_weak["root_cause"])

        # Add a subsequent wake hitting mech_silence_demo -> 已涌现
        agent_with_hit = copy.deepcopy(base_agent)
        agent_with_hit["wake_triggers"].append(
            {
                "seq": 2,
                "action_id": "act_2",
                "trigger_kind": "local_field_changed",
                "woke_oracle": False,
                "wake_effective": None,
                "calls_in_wake": 0,
                "taken": ["inject_local_field", "mech_silence_demo"],
            }
        )
        audit_emerged = eval_mod.audit_c2_evidence({"meta": {}, "platform": {}, "agents": {"koko": agent_with_hit}})
        item13_emerged = next(it for it in audit_emerged["items"] if it["id"] == 13)
        self.assertEqual(item13_emerged["status"], "已涌现")
        self.assertTrue(any("mech_silence_demo" in line and "act_2" in line for line in item13_emerged["evidence"]))

    def test_audit_item15_includes_tree_and_slow_weight_and_rejects_numeric_only(self) -> None:
        def _mk_agent(counts: dict[str, int], evolved: list[str], w_end: float) -> dict[str, Any]:
            return {
                "oracle_invocation_count": 2,
                "oracle_invocations": [],
                "wake_triggers": [
                    {
                        "seq": 1,
                        "action_id": "a1",
                        "woke_oracle": True,
                        "calls_in_wake": sum(counts.values()),
                        "dynamics_summary": {
                            "tracked_nodes": {"wake_on_proactive_flip": {"slow_weight": 0.5}},
                        },
                    },
                    {
                        "seq": 2,
                        "action_id": "a2",
                        "woke_oracle": True,
                        "calls_in_wake": sum(counts.values()),
                        "dynamics_summary": {
                            "tracked_nodes": {"wake_on_proactive_flip": {"slow_weight": w_end}},
                        },
                    },
                ],
                "program_counts": counts,
                "call_timeline": [],
                "workspace_files": [],
                "memory_keys": [],
                "tree_node_names": [*sorted(eval_mod.SEED_NODE_NAMES), *evolved],
                "tree_git_log": [{"sha": "00000001", "message": "seed"}],
                "conservation_curve": {
                    "overall": {
                        "proactive_weights": {
                            "wake_on_proactive_flip": {"start": 0.5, "end": w_end, "delta": round(w_end - 0.5, 6)},
                        }
                    }
                },
            }

        # Numeric slow-weight difference alone with ZERO actions must still be 未涌现
        numeric_only = {
            "meta": {},
            "platform": {},
            "agents": {
                "alpha": _mk_agent({}, [], 0.8),
                "beta": _mk_agent({}, [], 0.2),
            },
        }
        item15_num = next(it for it in eval_mod.audit_c2_evidence(numeric_only)["items"] if it["id"] == 15)
        self.assertEqual(item15_num["status"], "未涌现")

        # Real action + Behavior Tree + slow-weight differentiation -> 已涌现 with all three surfaced
        diverged = {
            "meta": {},
            "platform": {},
            "agents": {
                "alpha": _mk_agent({"/App/聊天:发一条消息": 4}, ["mech_silence_alpha"], 0.72),
                "beta": _mk_agent({"/App/Terminal:执行一条命令": 4}, ["auto_skill_beta"], 0.38),
            },
        }
        item15_ok = next(it for it in eval_mod.audit_c2_evidence(diverged)["items"] if it["id"] == 15)
        self.assertEqual(item15_ok["status"], "已涌现")
        joined = "\n".join(item15_ok["evidence"])
        self.assertIn("mech_silence_alpha", joined)
        self.assertIn("auto_skill_beta", joined)
        self.assertIn("w_proactive=0.5->0.72", joined)
        self.assertIn("w_proactive=0.5->0.38", joined)

    def test_parse_interactive_command_variants(self) -> None:
        self.assertEqual(eval_mod.parse_interactive_command(""), {"cmd": "noop"})
        self.assertEqual(eval_mod.parse_interactive_command("   "), {"cmd": "noop"})
        self.assertEqual(eval_mod.parse_interactive_command("flip"), {"cmd": "flip", "count": 1, "agent_id": None})
        self.assertEqual(eval_mod.parse_interactive_command("flip 3"), {"cmd": "flip", "count": 3, "agent_id": None})
        self.assertEqual(eval_mod.parse_interactive_command("flip koko"), {"cmd": "flip", "count": 1, "agent_id": "koko"})
        self.assertEqual(eval_mod.parse_interactive_command("flip koko 2"), {"cmd": "flip", "count": 2, "agent_id": "koko"})
        self.assertEqual(eval_mod.parse_interactive_command("flip 2 koko"), {"cmd": "flip", "count": 2, "agent_id": "koko"})
        self.assertEqual(eval_mod.parse_interactive_command("flip 0")["cmd"], "invalid")
        self.assertEqual(eval_mod.parse_interactive_command("flip -1")["cmd"], "invalid")
        self.assertEqual(eval_mod.parse_interactive_command("flip a b")["cmd"], "invalid")
        self.assertEqual(eval_mod.parse_interactive_command("prune"), {"cmd": "prune", "agent_id": None})
        self.assertEqual(eval_mod.parse_interactive_command("prune koko"), {"cmd": "prune", "agent_id": "koko"})
        self.assertEqual(eval_mod.parse_interactive_command("prune a b")["cmd"], "invalid")
        self.assertEqual(eval_mod.parse_interactive_command("status"), {"cmd": "status"})
        self.assertEqual(eval_mod.parse_interactive_command("s"), {"cmd": "status"})
        self.assertEqual(eval_mod.parse_interactive_command("help"), {"cmd": "help"})
        self.assertEqual(eval_mod.parse_interactive_command("quit"), {"cmd": "quit"})
        self.assertEqual(eval_mod.parse_interactive_command("exit"), {"cmd": "quit"})
        self.assertEqual(eval_mod.parse_interactive_command("q"), {"cmd": "quit"})
        self.assertEqual(eval_mod.parse_interactive_command("bogus")["cmd"], "unknown")

    def test_interactive_control_e2e_skips_default_auto_rounds_and_exports_artifacts(self) -> None:
        invocations_seen: list[str] = []

        class _StubBackend:
            def __init__(self, pid: str) -> None:
                self.pid = pid

            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                invocations_seen.append(self.pid)
                return ModelOutput(
                    text="checked during interactive flip",
                    calls=(ModelCall("/Agent/记忆", "写记录", {"key": f"note_{len(invocations_seen)}", "value": "ok"}),),
                    usage={"calls": 1.0},
                )

        with tempfile.TemporaryDirectory(prefix="d4_interactive_e2e_") as td:
            out_buf = io.StringIO()
            in_buf = io.StringIO("status\nflip 2\nprune koko\nstatus\nquit\n")
            report_path = Path(td) / "report.md"
            evidence_path = Path(td) / "report.evidence.json"

            evidence, audit = eval_mod.run_c2_autonomous_eval(
                agent_specs=(eval_mod.parse_agent_spec("koko:Koko:"),),
                rounds=None,  # Must default to 0 auto rounds when interactive_control=True (Calibration #1)
                interactive_control=True,
                interactive_input=in_buf,
                interactive_output=out_buf,
                quota_per_agent=20.0,
                max_oracle_steps=2,
                run_dir=Path(td) / "run",
                report_path=report_path,
                evidence_json_path=evidence_path,
                backend_factory=lambda pid: _StubBackend(pid),
            )

            self.assertEqual(evidence["meta"]["interactive_control"], True)
            self.assertEqual(evidence["meta"]["rounds_requested"], 0)
            self.assertEqual(evidence["meta"]["auto_rounds_completed"], 0)
            self.assertEqual(evidence["meta"]["manual_flips"], 2)
            self.assertEqual(evidence["meta"]["manual_prunes"], 1)
            self.assertEqual(evidence["meta"]["rounds_completed"], 2)
            self.assertEqual(len(invocations_seen), 2)

            console_text = out_buf.getvalue()
            self.assertIn("Interactive control ready | App URL: http://127.0.0.1:", console_text)
            self.assertIn("status koko:", console_text)
            self.assertIn("koko flipped:", console_text)
            self.assertIn("prune koko:", console_text)
            self.assertIn("Exiting interactive control", console_text)

            self.assertTrue(report_path.is_file())
            self.assertTrue(evidence_path.is_file())
            loaded_json = json.loads(evidence_path.read_text(encoding="utf-8"))
            self.assertIn("tree_evolution_summary", loaded_json["evidence"]["agents"]["koko"])
            self.assertIn("conservation_curve", loaded_json["evidence"]["agents"]["koko"])
            self.assertEqual(len(loaded_json["evidence"]["agents"]["koko"]["maintenance_events"]), 1)

            md = report_path.read_text(encoding="utf-8")
            self.assertIn("前期 vs 后期全局守恒曲线与零模型占比对照", md)
            self.assertIn("行为树自主/机械演化与真实 `git log -p` 节点 JSON diff", md)
            self.assertIn("独立维护调用（`/Agent:维护行为树`）", md)

    def test_cli_main_passes_interactive_control_with_rounds_none(self) -> None:
        captured: dict[str, Any] = {}

        def _fake_run(**kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            captured.update(kwargs)
            return {"meta": {"rounds_completed": 0}}, {"summary": {"emerged": 0}}

        with mock.patch.object(eval_mod, "run_c2_autonomous_eval", side_effect=_fake_run):
            rc = eval_mod.main(["--agent", "koko:Koko:", "--interactive-control", "--quota-per-agent", "80"])
        self.assertEqual(rc, 0)
        self.assertIs(captured["interactive_control"], True)
        self.assertIsNone(captured["rounds"])
        self.assertEqual(captured["quota_per_agent"], 80.0)


if __name__ == "__main__":
    unittest.main()
