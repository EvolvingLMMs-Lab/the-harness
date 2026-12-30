"""Phase 2 (CDL Zero-Hidden-Timer Receipt Closure & Hybrid `steps` / Local `achieve` Holes)
comprehensive unit & integration regression tests.

Covers:
1. Zero-hidden-timer event-driven `kind: receipt` closure (`pending-checks.json` persistence
   across restarts, denominator invariant while pending, `status="pending"` / `transport_receipt`
   in `ExperienceStream` never `goal_completion`, immediate event-driven closure to `achieved`
   + `goal_completion` + skill promotion, and L4 private vs shared-room visibility in `state_snapshot`).
2. Lazy deadline expiration (`now >= deadline_at`) via `Life._event()`, `state_snapshot()`,
   and `Learning.dream()`: settles lazily as `unachieved`, decrements `pending`, increments
   `unachieved` & `checked`, triggers auto-demote when threshold met, emits `skill.unachieved`
   with `check_id` & `reason='receipt_deadline_expired'`, logs `decision-trace.jsonl`, and stays
   compatible with `dispute_skill_check`.
3. CDL hybrid `steps` (`sequential` / `unordered` / `promotable` <L, M, R>) parsing, validation,
   round-trip serialization, flattening, and parameter-aware canonical predicate `cdl_goal_matches`.
4. Hybrid `steps` end-to-end execution: 0-LLM deterministic `skill` steps, 0-LLM goal-matched
   promoted skill dispatch for `achieve` holes, opening resumable `achieve` holes (`active-holes.json`
   + `skill.achieve_hole` BT event), fail-closed rejection of `model_self_report`, host-verified
   resume (`_resume_hole` & `op='resume_hole'`) automatically completing remaining deterministic steps,
   and bounded `max_attempts` enforcement (`hole_exhausted`).
5. Achieve hole with `kind: receipt` check: registers pending receipt linked to `hole_id` and
   automatically resumes remaining deterministic steps when the matching event arrives.
6. No-check achieve hole fail-closed behavior (rejects bare claim / `model_self_report`, accepts
   L4 read-only `observe` evidence, rejects mutating `observe` verb), backward compatibility for
   skills without `steps`/`receipt`, and `HostToolServer.list_descriptors()` <= 1450 B +
   `additionalProperties=False`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest import TestCase, mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "packages" / "computer"),
    str(_ROOT / "packages" / "browser"),
    str(_ROOT / "packages" / "app"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401, E402
from harness_agent.places.chats import MAIN  # noqa: F402
from harness_agent.memory.experience import classify_action_signal  # noqa: F402
from harness_agent.memory.learning import (  # noqa: F402
    cdl_goal_matches,
    flatten_cdl_steps,
    parse_skill_md,
    skill_md,
)
from harness_agent.runtime.life import Life  # noqa: F402
from harness_agent.memory.state import Identity  # noqa: F402
from harness_external_agents.tool_bridge import HostToolServer  # noqa: F402
from test_unified_experience_stream import _StubChat  # noqa: F402


class _FakeClock:
    def __init__(self, start: float = 1_700_000_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


class _FakePlace:
    """Minimal real-state place double with declared vocabulary effects."""

    def __init__(self, place_id: str, verbs: dict, state: dict):
        self.id = place_id
        self.kind = "space"
        self.row = {"id": place_id, "kind": "space", "name": place_id, "proactive": "do"}
        self.online = True
        self._verbs = verbs
        self.state = state
        self.calls: list[tuple[str, dict, object]] = []

    def vocabulary(self) -> dict:
        return {"verbs": self._verbs}

    def close(self) -> None:
        return None

    def act(self, verb: str, args=None, object=None) -> dict:
        self.calls.append((verb, dict(args or {}), object))
        if verb not in self._verbs:
            return {"end": "refused", "reason": {"code": "unknown_verb", "text": f"no verb {verb}"}}
        return {"end": "done", "result": dict(self.state)}


class TestCdlPhase2ReceiptAndHoles(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self._closers: list = []

    def tearDown(self):
        for fn in reversed(self._closers):
            try:
                fn()
            except Exception:
                pass
        self._env.stop()
        self._tmp.cleanup()

    def _make_life(self, name: str = "cdl2-agent", *, clock=None) -> tuple[Life, Identity]:
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        life = Life(
            ident,
            model=lambda *_a, **_k: _StubChat(["ok"] * 16),
            clock=clock or time.time,
            orient_on_start=False,
        )
        life.start()
        life.paused = True
        self._closers.append(life.close)
        return life, ident

    def _attach_fake_place(self, life: Life, place: _FakePlace, chat: str = "place-ci") -> str:
        life.places[place.id] = place
        life.chats.ensure(chat, kind="place", title=place.id, place=place.id)
        return chat

    # 1. Zero-hidden-timer receipt persistence, denominator invariant, event-driven closure, & L4 state_snapshot
    def test_01_receipt_pending_denominator_invariant_and_event_driven_closure(self):
        clk = _FakeClock(1_700_000_000.0)
        life, ident = self._make_life("receipt-closure", clock=clk)
        res = life.learning.learn_skill(
            MAIN,
            {
                "name": "trigger_ci",
                "description": "Trigger CI and await ci.completed receipt",
                "body": "Triggers CI run.",
                "code": "def main(event=None, pr=0, **kw):\n    return {'triggered': True, 'pr': pr}\n",
                "test": "assert main(pr=7)['triggered'] is True\n",
                "achieves": "ci.green(repo, pr)",
                "check": {
                    "kind": "receipt",
                    "event": "ci.completed",
                    "match": {"pr": "$pr", "conclusion": "success"},
                    "deadline_seconds": 900,
                },
            },
        )
        self.assertEqual(res.get("learned"), "trigger_ci", res)

        out = life.run_skill(
            MAIN,
            "trigger_ci",
            {"pr": 42},
            {},
            {"node": "auto_ci", "path": ["root", "awake_own", "auto_ci"]},
        )
        self.assertEqual(out["end"], "done")
        self.assertEqual(out["check_status"], "pending")
        self.assertEqual(out["achieves"], "ci.green(repo, pr)")
        check_id = out.get("check_id")
        self.assertTrue(check_id and str(check_id).startswith("pchk-"), out)
        self.assertEqual(out["deadline_at"], clk.now + 900.0)

        # Persisted on disk in pending-checks.json
        pchk_file = ident.directory / "pending-checks.json"
        self.assertTrue(pchk_file.exists())
        saved_pchk = json.loads(pchk_file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved_pchk), 1)
        self.assertEqual(saved_pchk[0]["check_id"], check_id)
        self.assertEqual(saved_pchk[0]["match"], {"pr": 42, "conclusion": "success"})

        # Denominator invariant: pending=1, checked=0, achieved=0, unachieved=0, NOT promoted!
        srow = next(r for r in life.learning.skills() if r["name"] == "trigger_ci")
        self.assertEqual(srow["pending"], 1)
        self.assertEqual(srow["checked"], 0)
        self.assertEqual(srow["achieved"], 0)
        self.assertEqual(srow["unachieved"], 0)
        self.assertIsNone(srow["achieve_rate"])
        self.assertNotEqual(srow["evidence"], "effective")

        # ExperienceStream: status="pending", transport_receipt, goal_verified=False (NEVER goal_completion!)
        exp_pending = [r for r in life.experience.entries() if r.get("skill") == "trigger_ci"]
        self.assertTrue(exp_pending)
        self.assertEqual(exp_pending[-1]["status"], "pending")
        self.assertEqual(exp_pending[-1]["check_status"], "pending")
        self.assertEqual(exp_pending[-1]["signal_source"], "host_check")
        self.assertEqual(exp_pending[-1]["signal_kind"], "transport_receipt")
        self.assertIs(exp_pending[-1]["goal_verified"], False)
        self.assertEqual(classify_action_signal(exp_pending[-1]), "transport_receipt")

        # decision-trace.jsonl records check_status="pending" and check_id
        traces = life.compiler.trace.read()
        self.assertTrue(any(t.get("check_status") == "pending" and t.get("check_id") == check_id for t in traces))

        # L4 visibility in state_snapshot: private owner sees full details; shared room sees count ONLY.
        priv_snap = life.state_snapshot(MAIN)
        self.assertEqual(priv_snap["pending_checks_count"], 1)
        self.assertEqual(len(priv_snap["pending_checks"]), 1)
        self.assertEqual(priv_snap["pending_checks"][0]["check_id"], check_id)

        life.places["commons"] = _FakePlace("commons", verbs={}, state={})
        shared_chat = "place-commons-room-general"
        life.chats.ensure(shared_chat, kind="place", title="#general", place="commons", thing="commons:general")
        shared_snap = life.state_snapshot(shared_chat)
        self.assertEqual(shared_snap["pending_checks_count"], 1)
        self.assertNotIn("pending_checks", shared_snap)
        self.assertNotIn("active_achieve_holes", shared_snap)

        # Survives restart! Close life and reopen a fresh Life on the same identity.
        life.close()
        life2, _ = self._make_life("receipt-closure", clock=clk)
        self.assertEqual(len(life2._pending_checks), 1)
        self.assertEqual(life2._pending_checks[0]["check_id"], check_id)

        # Non-matching events do NOT close the pending check.
        clk.advance(60.0)
        life2._event("ci", {"type": "ci.completed", "data": {"pr": 99, "conclusion": "success"}})
        life2._event("ci", {"type": "ci.completed", "data": {"pr": 42, "conclusion": "failure"}})
        self.assertEqual(len(life2._pending_checks), 1)

        # Matching event arrives before deadline -> immediate event-driven closure to `achieved`!
        clk.advance(60.0)
        life2._event("ci", {"type": "ci.completed", "data": {"pr": 42, "conclusion": "success"}})
        self.assertEqual(len(life2._pending_checks), 0)
        self.assertEqual(json.loads(pchk_file.read_text(encoding="utf-8")), [])

        # Learner updated: pending=0, achieved=1, checked=1, achieve_rate=1.0, promoted to effective!
        srow_after = next(r for r in life2.learning.skills() if r["name"] == "trigger_ci")
        self.assertEqual(srow_after["pending"], 0)
        self.assertEqual(srow_after["achieved"], 1)
        self.assertEqual(srow_after["unachieved"], 0)
        self.assertEqual(srow_after["checked"], 1)
        self.assertEqual(srow_after["achieve_rate"], 1.0)
        self.assertEqual(srow_after["evidence"], "effective")

        # ExperienceStream recorded host_check goal_completion!
        exp_done = [
            r for r in life2.experience.entries()
            if r.get("skill") == "trigger_ci" and r.get("check_status") == "achieved"
        ]
        self.assertTrue(exp_done)
        self.assertEqual(exp_done[-1]["status"], "completed")
        self.assertEqual(exp_done[-1]["signal_source"], "host_check")
        self.assertEqual(exp_done[-1]["signal_kind"], "goal_completion")
        self.assertIs(exp_done[-1]["goal_verified"], True)
        self.assertEqual(classify_action_signal(exp_done[-1]), "goal_completion")

        # decision-trace.jsonl recorded closure with matched_path preserved
        traces2 = life2.compiler.trace.read()
        closed = [t for t in traces2 if t.get("check_id") == check_id and t.get("check_status") == "achieved"]
        self.assertTrue(closed)
        self.assertEqual(closed[-1].get("matched_path"), ["root", "awake_own", "auto_ci"])

    # 2. Lazy expiration (event / state / dream), auto-demotion, `skill.unachieved`, & `dispute_check` compat
    def test_02_receipt_lazy_expiration_auto_demote_and_dispute_compat(self):
        clk = _FakeClock(1_700_010_000.0)
        life, ident = self._make_life("receipt-expire", clock=clk)
        place = _FakePlace(
            "ci_space",
            verbs={"read_ci": {"effect": "read", "line": "Read CI status"}},
            state={"conclusion": "success"},
        )
        chat = self._attach_fake_place(life, place, chat="place-ci")
        res = life.learning.learn_skill(
            chat,
            {
                "name": "slow_ci",
                "description": "Triggers CI with 60s receipt deadline",
                "body": "Runs slow CI.",
                "code": "def main(event=None, **kw):\n    return {'started': True}\n",
                "test": "assert main()['started'] is True\n",
                "achieves": "ci.green(repo)",
                "check": {"kind": "receipt", "event": "ci.completed", "match": {"conclusion": "success"}, "deadline_seconds": 60},
                "commit_policy": "soft",
            },
        )
        self.assertEqual(res.get("learned"), "slow_ci", res)

        # Run 1: advance exactly to deadline_at (`now >= deadline_at`) -> still pending on disk (zero hidden timers!),
        # then lazily expires on an incoming unrelated event.
        out1 = life.run_skill(chat, "slow_ci", {}, {}, {"node": "auto_slow", "path": ["root", "awake_own", "auto_slow"]})
        cid1 = out1["check_id"]
        clk.advance(60.0)
        # Zero hidden timers: before any event/state/dream, entry is still on disk.
        self.assertEqual(len(life._pending_checks), 1)

        seen_unach: list[dict] = []
        orig_answer = life._answer

        def _spy_answer(c, taken, ev=None, **kw):
            if isinstance(ev, dict) and ev.get("kind") == "skill.unachieved":
                seen_unach.append(ev)
            return orig_answer(c, taken, ev, **kw)

        with mock.patch.object(life, "_answer", side_effect=_spy_answer):
            # Even if a matching event arrives AT/AFTER deadline_at, it expires lazily as unachieved!
            life._event("ci_space", {"type": "ci.completed", "data": {"conclusion": "success"}})

        self.assertEqual(len(life._pending_checks), 0)
        self.assertTrue(seen_unach, "expected skill.unachieved event on lazy receipt expiration")
        ev_data = seen_unach[-1]["data"]
        self.assertEqual(ev_data["skill"], "slow_ci")
        self.assertEqual(ev_data["check_id"], cid1)
        self.assertEqual(ev_data["reason"], "receipt_deadline_expired")
        self.assertEqual(ev_data["achieves"], "ci.green(repo)")
        self.assertEqual(ev_data["matched_path"], ["root", "awake_own", "auto_slow"])

        s1 = next(r for r in life.learning.skills() if r["name"] == "slow_ci")
        self.assertEqual(s1["pending"], 0)
        self.assertEqual(s1["unachieved"], 1)
        self.assertEqual(s1["checked"], 1)
        self.assertEqual(s1["achieve_rate"], 0.0)

        # Compatible with `dispute_skill_check`: host read-only observe proves goal was actually achieved!
        disp = life.dispute_skill_check(
            chat,
            "slow_ci",
            evidence={"observe": {"verb": "read_ci", "expect": {"conclusion": "success"}}},
            reason="webhook was delayed; CI actually succeeded",
        )
        self.assertTrue(disp.get("ok"), disp)
        self.assertEqual(disp["stats"]["unachieved"], 0)
        self.assertEqual(disp["stats"]["check_disputed"], 1)
        self.assertEqual(disp["stats"]["checked"], 0)

        # Now expire 3 undisputed runs (via state_snapshot + dream + _event) -> triggers auto-demote!
        life.run_skill(chat, "slow_ci", {}, {}, {"node": "auto_slow"})
        clk.advance(61.0)
        snap = life.state_snapshot(MAIN)
        self.assertEqual(snap["pending_checks_count"], 0)

        life.run_skill(chat, "slow_ci", {}, {}, {"node": "auto_slow"})
        clk.advance(61.0)
        dream_res = life.learning.dream()
        self.assertEqual(len(dream_res["pending_checks_reconciled"]["expired"]), 1)

        life.run_skill(chat, "slow_ci", {}, {}, {"node": "auto_slow"})
        clk.advance(61.0)
        rec = life.reconcile_pending_checks()
        self.assertEqual(len(rec["expired"]), 1)
        self.assertTrue(rec["expired"][0]["stats"]["demoted"])

        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        self.assertTrue(entries["slow_ci"]["waiting"])
        self.assertTrue(entries["slow_ci"]["demoted"])
        self.assertEqual(entries["slow_ci"]["checked"], 3)
        self.assertEqual(entries["slow_ci"]["achieve_rate"], 0.0)

    # 3. CDL `steps` (`sequential` / `unordered` / `promotable` <L, M, R>) parsing, validation & `cdl_goal_matches`
    def test_03_cdl_steps_parsing_validation_and_promotable_lmr(self):
        raw_md = """---
name: release_flow
description: Hybrid release workflow with sequential, unordered, and promotable blocks
achieves: "release.shipped(repo, version)"
params:
  repo: string
  version: string
steps:
  sequential:
    - skill: run_tests
      args: { repo: "$repo" }
    - unordered:
        - skill: build_wheel
        - skill: build_docs
    - promotable:
        left:
          - skill: tag_rc
        middle:
          - achieve:
              goal: "ci.green(repo, version)"
              check: { kind: receipt, event: "ci.completed", match: { conclusion: "success" }, deadline_seconds: 900 }
              max_attempts: 4
        right:
          - skill: publish_release
---

Ship release cleanly.
"""
        parsed = parse_skill_md(raw_md)
        self.assertIn("steps", parsed)
        seq = parsed["steps"]["sequential"]
        self.assertEqual(len(seq), 3)
        self.assertEqual(seq[0], {"skill": "run_tests", "args": {"repo": "$repo"}})
        self.assertEqual(seq[1]["unordered"], [{"skill": "build_wheel"}, {"skill": "build_docs"}])
        prom = seq[2]["promotable"]
        self.assertEqual(prom["left"], [{"skill": "tag_rc"}])
        self.assertEqual(prom["right"], [{"skill": "publish_release"}])
        self.assertEqual(prom["middle"][0]["achieve"]["goal"], "ci.green(repo, version)")
        self.assertEqual(prom["middle"][0]["achieve"]["max_attempts"], 4)
        self.assertEqual(prom["middle"][0]["achieve"]["check"]["kind"], "receipt")

        # Round-trip via skill_md() -> parse_skill_md()
        serialized = skill_md(
            "release_flow",
            parsed["description"],
            parsed["body"],
            achieves=parsed["achieves"],
            params=parsed["params"],
            steps=parsed["steps"],
        )
        reparsed = parse_skill_md(serialized)
        self.assertEqual(reparsed["steps"], parsed["steps"])

        # Flattening preserves group_mode metadata
        flat = flatten_cdl_steps(reparsed["steps"])
        self.assertEqual(
            [(f["kind"], f.get("skill") or f.get("goal"), f["group_mode"]) for f in flat],
            [
                ("skill", "run_tests", "sequential"),
                ("skill", "build_wheel", "unordered"),
                ("skill", "build_docs", "unordered"),
                ("skill", "tag_rc", "promotable_left"),
                ("achieve", "ci.green(repo, version)", "promotable_middle"),
                ("skill", "publish_release", "promotable_right"),
            ],
        )

        # Short <L, M, R> keys and promotable list shorthand normalize to {left, middle, right}
        short_md = skill_md(
            "short_prom",
            "Promotable shorthand",
            "Body",
            steps={"promotable": {"L": [{"skill": "a"}], "M": [{"achieve": "g1"}], "R": [{"skill": "b"}]}},
        )
        short_p = parse_skill_md(short_md)
        self.assertEqual(list(short_p["steps"]["promotable"].keys()), ["left", "middle", "right"])
        self.assertEqual(short_p["steps"]["promotable"]["middle"], [{"achieve": {"goal": "g1"}}])

        # Invalid steps rejected
        for bad_steps in (
            {},
            {"sequential": []},
            {"sequential": [{"achieve": {"goal": ""}}]},
            {"sequential": [{"achieve": {"goal": "g", "max_attempts": 0}}]},
            {"sequential": [{"skill": "builtin.dream"}]},
            {"sequential": [{"unknown_key": 1}]},
        ):
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_steps!r}"):
                skill_md("bad", "desc", "body", steps=bad_steps)

        # Canonical predicate + parameter-aware goal matching
        self.assertTrue(cdl_goal_matches("ci.green(repo, pr)", "ci.green(repo, pr)"))
        self.assertTrue(cdl_goal_matches("CI.Green(repo, pr)", "ci.green(harness, 491)", params={"repo": "str", "pr": "int"}))
        self.assertFalse(cdl_goal_matches("env.ready(prod)", "env.ready(staging)"))
        self.assertFalse(cdl_goal_matches("ci.green(repo)", "ci.green(repo, extra)", params={"repo": "str"}))

    # 4. Hybrid `steps`: open achieve hole -> reject model_self_report -> host-verified resume -> 0-LLM promoted match -> max_attempts
    def test_04_hybrid_steps_0llm_matched_skill_and_achieve_hole_host_verified_resume(self):
        life, ident = self._make_life("hybrid-holes")
        place = _FakePlace(
            "build_space",
            verbs={"read_build": {"effect": "read", "line": "Read build state"}},
            state={"built": False, "target": "pkg"},
        )
        chat = self._attach_fake_place(life, place, chat="place-build")
        log_file = self.root / "steps.log"

        # Deterministic step 0 & step 2 skills
        for sname, tag in (("prep_step", "PREP"), ("publish_step", "PUBLISH")):
            r = life.learning.learn_skill(
                chat,
                {
                    "name": sname,
                    "description": f"Deterministic {tag}",
                    "body": f"Logs {tag}.",
                    "code": (
                        "from pathlib import Path\n"
                        f"def main(event=None, target='pkg', **kw):\n"
                        f"    p = Path({str(log_file)!r})\n"
                        f"    with p.open('a', encoding='utf-8') as fh:\n"
                        f"        fh.write(f'{tag}:{{target}}\\n')\n"
                        f"    return {{'step': {tag!r}, 'target': target}}\n"
                    ),
                    "test": (
                        "def _t():\n"
                        "    assert callable(main)\n"
                        "_t()\n"
                    ),
                },
            )
            self.assertEqual(r.get("learned"), sname, r)

        # Hybrid parent skill (SKILL.md with `steps`, NO `program.py`!)
        r_hyb = life.learning.learn_skill(
            chat,
            {
                "name": "deploy_pipeline",
                "description": "Prep -> achieve artifact.built(target) -> Publish",
                "body": "Hybrid pipeline.",
                "achieves": "artifact.published(target)",
                "params": {"target": "string"},
                "steps": {
                    "sequential": [
                        {"skill": "prep_step", "args": {"target": "$target"}},
                        {
                            "achieve": {
                                "goal": "artifact.built($target)",
                                "check": {
                                    "kind": "observe",
                                    "verb": "read_build",
                                    "expect": {"built": True},
                                },
                                "max_attempts": 2,
                            }
                        },
                        {"skill": "publish_step", "args": {"target": "$target"}},
                    ]
                },
            },
        )
        self.assertEqual(r_hyb.get("learned"), "deploy_pipeline", r_hyb)

        # Verify BT node `skill_achieve_hole` exists and matches `skill.achieve_hole`
        seen_hole_events: list[dict] = []
        orig_answer = life._answer

        def _spy(c, taken, ev=None, **kw):
            if isinstance(ev, dict) and ev.get("kind") == "skill.achieve_hole":
                seen_hole_events.append({"taken": taken, "event": ev})
            return orig_answer(c, taken, ev, **kw)

        # Case A: No promoted skill matches `artifact.built(wheel)` -> runs prep_step, opens hole!
        with mock.patch.object(life, "_answer", side_effect=_spy):
            res_hole = life.run_skill(chat, "deploy_pipeline", {"target": "wheel"}, {}, {"manual": True})

        self.assertEqual(res_hole["end"], "achieve_hole")
        self.assertEqual(res_hole["status"], "achieve_hole")
        self.assertEqual(res_hole["goal"], "artifact.built(wheel)")
        self.assertEqual(res_hole["step_index"], 1)
        self.assertEqual(res_hole["remaining_steps_count"], 1)
        self.assertEqual(len(res_hole["completed_steps"]), 1)
        hole_id = res_hole["hole_id"]
        self.assertTrue(hole_id.startswith("hole-"))
        self.assertEqual(log_file.read_text(encoding="utf-8").splitlines(), ["PREP:wheel"])
        self.assertTrue(seen_hole_events, "expected skill.achieve_hole BT event")
        self.assertEqual(seen_hole_events[-1]["taken"]["node"], "skill_achieve_hole")

        # Visible in private state_snapshot, hidden in shared room!
        psnap = life.state_snapshot(MAIN)
        self.assertEqual(psnap["active_achieve_holes_count"], 1)
        self.assertEqual(psnap["active_achieve_holes"][0]["hole_id"], hole_id)

        # Fail-closed: trying to resume with `model_self_report` while real build is still False MUST fail!
        fake_resume = life.run_skill(
            chat,
            "deploy_pipeline",
            {"_resume_hole": hole_id, "achieved": True, "signal_source": "model_self_report"},
            {},
            {"manual": True},
        )
        self.assertEqual(fake_resume["end"], "unachieved")
        self.assertEqual(fake_resume["status"], "achieve_hole")
        self.assertEqual(fake_resume["attempts"], 1)
        self.assertEqual(fake_resume["attempts_remaining"], 1)
        self.assertEqual(log_file.read_text(encoding="utf-8").splitlines(), ["PREP:wheel"])

        # Now flip real place state to built=True -> resume verifies via host observe and finishes PUBLISH!
        place.state["built"] = True
        ok_resume = life.run_skill(chat, "deploy_pipeline", {"_resume_hole": hole_id}, {}, {"manual": True})
        self.assertEqual(ok_resume["end"], "done", ok_resume)
        self.assertEqual(ok_resume["steps_completed"], 3)
        self.assertEqual(log_file.read_text(encoding="utf-8").splitlines(), ["PREP:wheel", "PUBLISH:wheel"])
        self.assertEqual(life.state_snapshot(MAIN)["active_achieve_holes_count"], 0)

        # Case B: Learn & promote a skill matching `artifact.built(target)` -> entire pipeline runs at 0-LLM!
        log_file.unlink()
        r_builder = life.learning.learn_skill(
            chat,
            {
                "name": "build_artifact",
                "description": "Builds the artifact",
                "body": "Builds artifact.",
                "achieves": "artifact.built(target)",
                "params": {"target": "string"},
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, target='pkg', **kw):\n"
                    f"    with Path({str(log_file)!r}).open('a', encoding='utf-8') as fh:\n"
                    f"        fh.write(f'BUILD:{{target}}\\n')\n"
                    f"    return {{'built': True}}\n"
                ),
                "test": "assert callable(main)\n",
            },
        )
        self.assertEqual(r_builder.get("learned"), "build_artifact", r_builder)
        # Run once to promote `build_artifact` to `effective`
        life.run_skill(chat, "build_artifact", {"target": "warmup"}, {}, {"manual": True})
        log_file.unlink()

        full_0llm = life.run_skill(chat, "deploy_pipeline", {"target": "sdist"}, {}, {"node": "auto_deploy"})
        self.assertEqual(full_0llm["end"], "done", full_0llm)
        self.assertEqual(full_0llm["steps_completed"], 3)
        self.assertEqual(full_0llm["step_results"][1]["resolved_by"], "skill:build_artifact")
        self.assertEqual(
            log_file.read_text(encoding="utf-8").splitlines(),
            ["PREP:sdist", "BUILD:sdist", "PUBLISH:sdist"],
        )

        # Case C: `max_attempts` enforcement (2 failed resumes -> `hole_exhausted`, Step 2 never runs!)
        place.state["built"] = False
        log_file.unlink()
        # Even though `build_artifact` matches, its check returns `unachieved` because real state built=False -> opens hole!
        res_h2 = life.run_skill(chat, "deploy_pipeline", {"target": "broken"}, {}, {"manual": True})
        self.assertEqual(res_h2["status"], "achieve_hole")
        hid2 = res_h2["hole_id"]
        att1 = life.run_skill(chat, "deploy_pipeline", {"_resume_hole": hid2}, {}, {"manual": True})
        self.assertEqual(att1["status"], "achieve_hole")
        self.assertEqual(att1["attempts"], 1)
        att2 = life.run_skill(chat, "deploy_pipeline", {"_resume_hole": hid2}, {}, {"manual": True})
        self.assertEqual(att2["end"], "unachieved")
        self.assertEqual(att2["status"], "hole_exhausted")
        self.assertEqual(att2["attempts"], 2)
        att3 = life.run_skill(chat, "deploy_pipeline", {"_resume_hole": hid2}, {}, {"manual": True})
        self.assertEqual(att3["status"], "hole_exhausted")
        self.assertNotIn("PUBLISH:broken", log_file.read_text(encoding="utf-8"))

    # 5. Achieve hole with `kind: receipt` check automatically resumes remaining deterministic steps on event arrival
    def test_05_achieve_hole_with_receipt_check_auto_resumes_on_event(self):
        clk = _FakeClock(1_700_020_000.0)
        life, _ident = self._make_life("hole-receipt", clock=clk)
        marker = self.root / "merged.txt"

        life.learning.learn_skill(
            MAIN,
            {
                "name": "open_pr_step",
                "description": "Open PR step",
                "body": "Opens PR.",
                "code": "def main(event=None, pr=0, **kw):\n    return {'pr': pr}\n",
                "test": "assert main(pr=5)['pr'] == 5\n",
            },
        )
        life.learning.learn_skill(
            MAIN,
            {
                "name": "merge_pr_step",
                "description": "Merge PR step",
                "body": "Merges PR.",
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, pr=0, **kw):\n"
                    f"    Path({str(marker)!r}).write_text(f'MERGED:{{pr}}', encoding='utf-8')\n"
                    f"    return {{'merged': pr}}\n"
                ),
                "test": "assert callable(main)\n",
            },
        )
        life.learning.learn_skill(
            MAIN,
            {
                "name": "ship_with_ci",
                "description": "Open PR -> wait CI receipt -> merge PR",
                "body": "Hybrid CI ship flow.",
                "achieves": "pr.merged(pr)",
                "steps": {
                    "sequential": [
                        {"skill": "open_pr_step", "args": {"pr": "$pr"}},
                        {
                            "achieve": {
                                "goal": "ci.green($pr)",
                                "check": {
                                    "kind": "receipt",
                                    "event": "ci.completed",
                                    "match": {"pr": "$pr", "conclusion": "success"},
                                    "deadline_seconds": 600,
                                },
                            }
                        },
                        {"skill": "merge_pr_step", "args": {"pr": "$pr"}},
                    ]
                },
            },
        )

        # Run -> hits achieve hole
        h_out = life.run_skill(MAIN, "ship_with_ci", {"pr": 492}, {}, {"manual": True})
        self.assertEqual(h_out["status"], "achieve_hole")
        hid = h_out["hole_id"]
        self.assertFalse(marker.exists())

        # L1 triggers `op="resume_hole"` via `_run_skill_action` -> host registers pending receipt check linked to hole_id!
        res_pend = life._run_skill_action(MAIN, {"name": "ship_with_ci", "op": "resume_hole", "args": {"hole_id": hid}})
        self.assertEqual(res_pend["status"], "pending")
        self.assertEqual(res_pend["check_status"], "pending")
        self.assertEqual(res_pend["hole_id"], hid)
        self.assertTrue(res_pend.get("check_id"))
        self.assertFalse(marker.exists())

        # Matching `ci.completed` event arrives -> settles pending receipt AND automatically runs `merge_pr_step`!
        clk.advance(120.0)
        life._event("github", {"type": "ci.completed", "data": {"pr": 492, "conclusion": "success"}})
        self.assertTrue(marker.exists(), "merge_pr_step should have auto-resumed upon receipt arrival")
        self.assertEqual(marker.read_text(encoding="utf-8"), "MERGED:492")
        self.assertEqual(len(life._pending_checks), 0)
        self.assertEqual(life.state_snapshot(MAIN)["active_achieve_holes_count"], 0)

    # 6. No-check hole fail-closed, L4 read-only observe evidence, backward compat, & MCP descriptor cap
    def test_06_no_check_hole_rejects_self_report_backward_compat_and_mcp_caps(self):
        life, _ident = self._make_life("hole-nocheck")
        place = _FakePlace(
            "obs_space",
            verbs={
                "read_ready": {"effect": "read", "line": "Read ready flag"},
                "write_ready": {"effect": "change", "line": "Mutate ready flag"},
            },
            state={"ready": True},
        )
        chat = self._attach_fake_place(life, place, chat="place-obs")
        done_flag = self.root / "final.txt"
        life.learning.learn_skill(
            chat,
            {
                "name": "finish_step",
                "description": "Write final marker",
                "body": "Final step.",
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, **kw):\n"
                    f"    Path({str(done_flag)!r}).write_text('DONE', encoding='utf-8')\n"
                    f"    return {{'done': True}}\n"
                ),
                "test": "assert callable(main)\n",
            },
        )
        life.learning.learn_skill(
            chat,
            {
                "name": "nocheck_hybrid",
                "description": "Hybrid with achieve hole without inline check",
                "body": "Hybrid without inline check.",
                "steps": {
                    "sequential": [
                        {"achieve": {"goal": "workspace.ready", "max_attempts": 3}},
                        {"skill": "finish_step"},
                    ]
                },
            },
        )
        h = life.run_skill(chat, "nocheck_hybrid", {}, {}, {"manual": True})
        self.assertEqual(h["status"], "achieve_hole")
        hid = h["hole_id"]

        # Bare model_self_report rejected fail-closed!
        rej = life._run_skill_action(
            chat,
            {
                "name": "nocheck_hybrid",
                "op": "resume_hole",
                "args": {"hole_id": hid, "achieved": True, "signal_source": "model_self_report"},
                "evidence": {"signal_source": "model_self_report", "achieved": True},
            },
        )
        self.assertEqual(rej["end"], "unachieved")
        self.assertIn("model_self_report", rej["reason"])
        self.assertFalse(done_flag.exists())

        # Mutating observe verb in evidence rejected by L4!
        l4_rej = life._run_skill_action(
            chat,
            {
                "name": "nocheck_hybrid",
                "op": "resume_hole",
                "args": {"hole_id": hid},
                "evidence": {"observe": {"verb": "write_ready", "expect": {"ready": True}}},
            },
        )
        self.assertEqual(l4_rej["end"], "unachieved")
        self.assertTrue(l4_rej.get("l4_rejected"))
        self.assertEqual(place.calls, [])

        # Real L4 read-only observe evidence succeeds and resumes finish_step!
        acc = life._run_skill_action(
            chat,
            {
                "name": "nocheck_hybrid",
                "op": "resume_hole",
                "args": {"hole_id": hid},
                "evidence": {"observe": {"verb": "read_ready", "expect": {"ready": True}}},
            },
        )
        self.assertEqual(acc["end"], "done", acc)
        self.assertEqual(done_flag.read_text(encoding="utf-8"), "DONE")

        # Backward compatibility: non-CDL instruction-only behavior still returns instructions cleanly
        life.learning.learn_skill(
            chat,
            {
                "name": "plain_behavior",
                "description": "Plain behavior without steps",
                "body": "Follow this checklist.",
            },
        )
        beh = life.run_skill(chat, "plain_behavior", {}, {}, {"manual": True})
        self.assertEqual(beh["end"], "done")
        self.assertEqual(beh["behavior"], "plain_behavior")
        self.assertIn("Follow this checklist.", beh["instructions"])

        # HostToolServer.list_descriptors() <= 1450 B & additionalProperties=False across ALL life__* tools
        sess = life._session(MAIN)
        fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
        host_tools = sess._host_tools(fake_run)
        srv = HostToolServer(host_tools, max_tool_schema_bytes=None)
        try:
            descs = srv.list_descriptors()
            by_name = {d["name"]: d for d in descs}
            self.assertIn("steps", by_name["life__learn_skill"]["inputSchema"]["properties"])
            self.assertIn("resume_hole", by_name["life__run_skill"]["inputSchema"]["properties"]["op"]["enum"])
            for d in descs:
                size = len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                self.assertLessEqual(size, 1450, f"Tool {d['name']} exceeded 1450 B cap ({size} B)")
                self.assertIs(
                    d["inputSchema"].get("additionalProperties"),
                    False,
                    f"Tool {d['name']} must set additionalProperties=False",
                )
        finally:
            srv.close()


if __name__ == "__main__":
    import unittest

    unittest.main()
