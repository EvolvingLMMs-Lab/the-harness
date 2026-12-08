"""Phase 1 (CDL MVP Core) comprehensive unit & integration regression tests.

Covers:
1. SKILL.md CDL frontmatter parsing, validation, serialization, and `check.py` persistence
   (plus 100% backward compatibility for non-CDL skills).
2. Fake success vs real success for `kind: program` (`check.py`) and `kind: observe`
   (real place-state inspection, NOT trusting skill self-reported summary), including
   `assert_pre` and `effects` non-bypass invariant.
3. Independent `unachieved` outcome, `skill.unachieved` internal event waking L1 via BT
   `skill_unachieved`, and `experience.py` `host_check` vs `model_self_report` fail-closed grading.
4. L4 read-only guard on `kind: observe` rejecting all mutating effects
   (`change`, `send`, `delete`, `publish`, `pay`, `irreversible`), undeclared verbs, and missing effects.
5. `Learner` + `Learning` achieve-rate promotion/demotion, `commit_policy: manual` protection,
   and `check_disputed` isolation with host-verified read-only observation evidence + `check_needs_repair`.
6. `decision-trace.jsonl` enrichment (`achieves`, `check_status`, `matched_path` preserved) and
   `PolicyCompiler.distill()` skipping `unachieved`/`pending`.
7. `HostToolServer.list_descriptors()` <= 1450 B and `additionalProperties=False` invariant.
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
from harness_agent.memory.learning import parse_skill_md, skill_md  # noqa: F402
from harness_agent.runtime.life import Life  # noqa: F402
from harness_agent.memory.state import Identity  # noqa: F402
from harness_external_agents.tool_bridge import HostToolServer  # noqa: F402
from test_unified_experience_stream import _StubChat  # noqa: F402


class _FakePlace:
    """Minimal real-state place double with declared vocabulary effects for observe tests."""

    def __init__(self, place_id: str, verbs: dict, state: dict, *, merged_flag: Path | None = None):
        self.id = place_id
        self.kind = "space"
        self.row = {"id": place_id, "kind": "space", "name": place_id, "proactive": "do"}
        self.online = True
        self._verbs = verbs
        self.state = state
        self.merged_flag = merged_flag
        self.calls: list[tuple[str, dict, object]] = []

    def vocabulary(self) -> dict:
        return {"verbs": self._verbs}

    def act(self, verb: str, args=None, object=None) -> dict:
        self.calls.append((verb, dict(args or {}), object))
        if verb not in self._verbs:
            return {"end": "refused", "reason": {"code": "unknown_verb", "text": f"no verb {verb}"}}
        if verb == "read_pr_status":
            res = dict(self.state)
            if self.merged_flag is not None and self.merged_flag.exists():
                res["state"] = "MERGED"
            return {"end": "done", "result": res}
        if verb == "git_clean":
            return {"end": "done", "result": {"clean": bool(self.state.get("clean", True))}}
        return {"end": "done", "result": {"verb": verb, "state": dict(self.state)}}


class TestCdlPhase1Mvp(TestCase):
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

    def _make_life(self, name: str = "cdl-agent", *, clock=None) -> tuple[Life, Identity]:
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        life = Life(
            ident,
            model=lambda *_a, **_k: _StubChat(["ok"] * 12),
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

    # 1. SKILL.md CDL frontmatter parsing & backward compatibility
    def test_01_skill_md_cdl_frontmatter_parsing_and_backward_compat(self):
        # Legacy SKILL.md with zero CDL fields must parse to exact 3-key shape.
        legacy = "---\nname: legacy_skill\ndescription: >\n  Simple multiline\n  description\n---\n\nDo work.\n"
        parsed_legacy = parse_skill_md(legacy)
        self.assertEqual(set(parsed_legacy.keys()), {"name", "description", "body"})
        self.assertEqual(parsed_legacy["name"], "legacy_skill")
        self.assertEqual(parsed_legacy["description"], "Simple multiline description")
        self.assertEqual(parsed_legacy["body"], "Do work.")
        self.assertEqual(
            skill_md("legacy_skill", "Simple", "Body."),
            "---\nname: legacy_skill\ndescription: Simple\n---\n\nBody.\n",
        )

        # Full YAML CDL frontmatter (canonical predicate + block/flow YAML).
        cdl_yaml = """---
name: ship_pr_clean
description: Run tests and merge PR cleanly.
achieves: "pr.merged(repo, branch)"
params:
  repo: string
  branch: string
assert_pre:
  - observe: { verb: "git_clean", expect: { clean: true } }
effects:
  - "pr.merged(repo, branch) = true"
check:
  kind: observe
  verb: "read_pr_status"
  args: { repo: "$repo" }
  expect: { state: "MERGED" }
commit_policy: manual
---

Verify and merge the PR.
"""
        parsed = parse_skill_md(cdl_yaml)
        self.assertEqual(parsed["achieves"], "pr.merged(repo, branch)")
        self.assertEqual(parsed["params"], {"repo": "string", "branch": "string"})
        self.assertEqual(parsed["assert_pre"], [{"kind": "observe", "verb": "git_clean", "expect": {"clean": True}}])
        self.assertEqual(parsed["effects"], ["pr.merged(repo, branch) = true"])
        self.assertEqual(
            parsed["check"],
            {"kind": "observe", "verb": "read_pr_status", "args": {"repo": "$repo"}, "expect": {"state": "MERGED"}},
        )
        self.assertEqual(parsed["commit_policy"], "manual")

        # Natural-language goal state + receipt schema reserved cleanly for Phase 2.
        nl_md = skill_md(
            "wait_ci",
            "Wait for CI",
            "Trigger and verify CI.",
            achieves="CI pipeline is green on main",
            check={"kind": "receipt", "event": "ci.completed", "match": {"conclusion": "success"}, "deadline_seconds": 900},
        )
        parsed_nl = parse_skill_md(nl_md)
        self.assertEqual(parsed_nl["achieves"], "CI pipeline is green on main")
        self.assertEqual(parsed_nl["check"]["kind"], "receipt")
        self.assertEqual(parsed_nl["check"]["event"], "ci.completed")
        self.assertEqual(parsed_nl["check"]["deadline_seconds"], 900.0)

        # Validation rejects path traversal in check script and unknown commit_policy.
        with self.assertRaises(ValueError):
            skill_md("bad", "bad", "body", check={"kind": "program", "script": "../escape.py"})
        with self.assertRaises(ValueError):
            skill_md("bad2", "bad", "body", commit_policy="force")

    # 2. Fake success with program check.py -> unachieved, skill.unachieved wake, no promotion, auto-demotion
    def test_02_fake_success_triggers_unachieved_wake_no_promotion_and_demotion(self):
        life, _ident = self._make_life("fake-success")

        # Verify default BT ships soft `skill_unachieved` under `awake_own`.
        unach_node = life.tree.node("skill_unachieved")
        self.assertIsNotNone(unach_node)
        self.assertEqual(unach_node["parent"], "awake_own")
        self.assertEqual(unach_node["invariant"], "soft")
        self.assertEqual(unach_node["when"], {"event": "skill.unachieved"})

        # Skill claims ok/done and declares static `effects`, but check.py verifies real file existence!
        res = life.learning.learn_skill(
            MAIN,
            {
                "name": "create_marker",
                "description": "Create marker.txt in workspace",
                "body": "Ensure marker.txt exists.",
                "code": "def main(event=None, **kw):\n    return {'ok': True, 'claimed': 'created'}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "file.exists(marker.txt)",
                "effects": ["file.exists(marker.txt) = true"],
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    "if not pathlib.Path('marker.txt').exists():\n"
                    "    print('marker.txt missing', file=sys.stderr)\n"
                    "    sys.exit(1)\n"
                ),
            },
        )
        self.assertEqual(res.get("learned"), "create_marker", res)
        self.assertEqual(res.get("achieves"), "file.exists(marker.txt)")

        wakes: list[tuple] = []
        life.wake = lambda chat, why, **kw: wakes.append((chat, why, kw))

        # Run 1 (fake success: program returns done, check.py exits 1).
        out1 = life.run_skill(
            MAIN,
            "create_marker",
            {},
            {"kind": "folder.changed", "scope": "world"},
            {"node": "auto_create_marker", "path": ["root", "dispatch", "awake_own", "auto_create_marker"]},
        )
        self.assertEqual(out1["end"], "unachieved")
        self.assertEqual(out1["check_status"], "unachieved")
        self.assertEqual(out1["achieves"], "file.exists(marker.txt)")
        self.assertIn("marker.txt missing", out1.get("check_output", ""))

        # `skill.unachieved` woke L1 via `skill_unachieved` with matched_path & check_output.
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][2].get("node"), "skill_unachieved")
        trig_evs = wakes[0][2].get("trigger_events") or []
        self.assertEqual(len(trig_evs), 1)
        self.assertEqual(trig_evs[0]["kind"], "skill.unachieved")
        self.assertEqual(trig_evs[0]["data"]["skill"], "create_marker")
        self.assertEqual(trig_evs[0]["data"]["achieves"], "file.exists(marker.txt)")
        self.assertEqual(
            trig_evs[0]["data"]["matched_path"],
            ["root", "dispatch", "awake_own", "auto_create_marker"],
        )

        # ExperienceStream recorded `status=unachieved`, `signal_source=host_check`, `goal_verified=False` -> NEVER goal_completion.
        exp_rows = [r for r in life.experience.entries() if r.get("skill") == "create_marker"]
        self.assertEqual(len(exp_rows), 1)
        self.assertEqual(exp_rows[0]["status"], "unachieved")
        self.assertEqual(exp_rows[0]["signal_source"], "host_check")
        self.assertEqual(exp_rows[0]["signal_kind"], "transport_receipt")
        self.assertIs(exp_rows[0]["goal_verified"], False)
        self.assertEqual(classify_action_signal(exp_rows[0]), "transport_receipt")

        # Skill MUST NOT be promoted despite ok=1, failed=0!
        srow = next(r for r in life.learning.skills() if r["name"] == "create_marker")
        self.assertEqual(srow["evidence"], "own_test")
        self.assertEqual(srow["checked"], 1)
        self.assertEqual(srow["achieved"], 0)
        self.assertEqual(srow["unachieved"], 1)
        self.assertEqual(srow["achieve_rate"], 0.0)

        # Decision trace recorded `achieves`, `check_status="unachieved"`, and `matched_path`.
        traces = life.compiler.trace.read()
        self.assertTrue(traces)
        self.assertEqual(traces[-1]["achieves"], "file.exists(marker.txt)")
        self.assertEqual(traces[-1]["check_status"], "unachieved")
        self.assertEqual(
            traces[-1]["matched_path"],
            ["root", "dispatch", "awake_own", "auto_create_marker"],
        )

        # Runs 2 & 3 also unachieved -> `checked == 3, achieve_rate == 0.0 < 0.25` -> Learner auto-demotes!
        life.run_skill(MAIN, "create_marker", {}, {}, {"node": "auto_create_marker"})
        life.run_skill(MAIN, "create_marker", {}, {}, {"node": "auto_create_marker"})
        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        self.assertTrue(entries["create_marker"]["waiting"])
        self.assertTrue(entries["create_marker"]["demoted"])
        self.assertEqual(entries["create_marker"]["checked"], 3)
        self.assertEqual(entries["create_marker"]["achieve_rate"], 0.0)

    # 3. Real success (`kind: observe` & `kind: program`) -> goal_completion + promotion + assert_pre
    def test_03_real_success_observe_and_program_promote_and_record_goal_completion(self):
        life, _ident = self._make_life("real-success")
        merged_flag = self.root / "pr_merged.flag"
        place = _FakePlace(
            "ci_space",
            verbs={
                "read_pr_status": {"effect": "read", "line": "Read PR status"},
                "git_clean": {"effect": "read", "line": "Check git clean"},
            },
            state={"state": "OPEN", "clean": False},
            merged_flag=merged_flag,
        )
        chat = self._attach_fake_place(life, place, chat="place-ci")

        res = life.learning.learn_skill(
            chat,
            {
                "name": "merge_pr",
                "description": "Merge PR and verify real state",
                "body": "Merge PR.",
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, apply_merge=False, **kw):\n"
                    f"    if apply_merge:\n"
                    f"        Path({str(merged_flag)!r}).write_text('MERGED', encoding='utf-8')\n"
                    "    return {'state': 'MERGED'}\n"
                ),
                "test": "assert main(apply_merge=False)['state'] == 'MERGED'\n",
                "achieves": "pr.merged(repo, branch)",
                "assert_pre": [{"observe": {"verb": "git_clean", "expect": {"clean": True}}}],
                "check": {"kind": "observe", "verb": "read_pr_status", "expect": {"state": "MERGED"}},
            },
        )
        self.assertEqual(res.get("learned"), "merge_pr", res)

        # assert_pre fails when git is dirty -> refused BEFORE running program.py!
        pre_fail = life.run_skill(chat, "merge_pr", {}, {}, {"manual": True})
        self.assertEqual(pre_fail["end"], "refused")
        self.assertIn("assert_pre failed", pre_fail["reason"])

        # Make git clean, keep real PR state OPEN -> program lies {'state': 'MERGED'}, observe checks REAL state -> unachieved!
        place.state["clean"] = True
        place.state["state"] = "OPEN"
        fake_out = life.run_skill(chat, "merge_pr", {"apply_merge": False}, {}, {"manual": True})
        self.assertEqual(fake_out["end"], "unachieved")
        self.assertEqual(fake_out["check_status"], "unachieved")
        self.assertTrue(any(c[0] == "read_pr_status" for c in place.calls))

        # Now program genuinely transitions real PR state OPEN -> MERGED during execution!
        # Need achieve_rate >= 0.8: run 4 genuine state-transition runs (4/5 = 0.80)
        for _ in range(4):
            if merged_flag.exists():
                merged_flag.unlink()
            ok_out = life.run_skill(chat, "merge_pr", {"apply_merge": True}, {}, {"manual": True})
            self.assertEqual(ok_out["end"], "done")
            self.assertEqual(ok_out["check_status"], "achieved")

        srow = next(r for r in life.learning.skills() if r["name"] == "merge_pr")
        self.assertEqual(srow["checked"], 5)
        self.assertEqual(srow["achieved"], 4)
        self.assertEqual(srow["unachieved"], 1)
        self.assertEqual(srow["achieve_rate"], 0.8)
        self.assertEqual(srow["evidence"], "effective")

        exp_ok = [r for r in life.experience.entries() if r.get("skill") == "merge_pr" and r.get("status") == "completed"]
        self.assertTrue(exp_ok)
        self.assertEqual(exp_ok[-1]["signal_source"], "host_check")
        self.assertEqual(exp_ok[-1]["signal_kind"], "goal_completion")
        self.assertIs(exp_ok[-1]["goal_verified"], True)
        self.assertEqual(classify_action_signal(exp_ok[-1]), "goal_completion")

    # 4. L4 read-only guard on `kind: observe` (strictly fail-closed for all mutating effects)
    def test_04_l4_readonly_guard_rejects_all_mutating_and_undeclared_observe_verbs(self):
        life, _ident = self._make_life("l4-observe")
        place = _FakePlace(
            "guarded_space",
            verbs={
                "do_change": {"effect": "change"},
                "do_send": {"effect": "send"},
                "do_delete": {"effect": "delete"},
                "do_publish": {"effect": "publish"},
                "do_pay": {"effect": "pay"},
                "do_irrev": {"effect": "irreversible"},
                "do_mixed": {"effects": ["read", "send"]},
                "do_no_effect": {"line": "missing effect"},
                "do_read": {"effect": "read"},
            },
            state={"ok": True},
        )
        chat = self._attach_fake_place(life, place, chat="place-guarded")

        forbidden_verbs = (
            "do_change",
            "do_send",
            "do_delete",
            "do_publish",
            "do_pay",
            "do_irrev",
            "do_mixed",
            "do_no_effect",
            "undeclared_verb",
        )
        for idx, verb in enumerate(forbidden_verbs):
            sname = f"mut_obs_{idx}"
            life.learning.learn_skill(
                chat,
                {
                    "name": sname,
                    "description": f"Attempt observe {verb}",
                    "body": "Test L4 guard.",
                    "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                    "test": "assert main()['ok'] is True\n",
                    "check": {"kind": "observe", "verb": verb, "expect": {"ok": True}},
                },
            )
            out = life.run_skill(chat, sname, {}, {}, {"manual": True})
            self.assertEqual(out["end"], "unachieved", f"{verb} must be rejected fail-closed")
            self.assertTrue(out.get("l4_rejected"), f"{verb} must set l4_rejected=True")
            self.assertIn("L4 read-only guard", out.get("check_output", ""))

        # CRITICAL: none of the forbidden verbs were EVER executed on the place!
        self.assertEqual(place.calls, [])

    # 5. `experience.py` fail-closed: `model_self_report` NEVER yields `goal_completion`
    def test_05_model_self_report_never_yields_goal_completion(self):
        life, _ident = self._make_life("signal-guard")
        self.assertEqual(
            classify_action_signal({
                "kind": "self_action",
                "status": "completed",
                "signal_source": "model_self_report",
                "signal_kind": "goal_completion",
                "goal_verified": True,
                "check_status": "achieved",
            }),
            "none",
        )
        row = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            origin="deliberate",
            trigger="owner",
            status="completed",
            outcome="I finished everything",
            signal_source="model_self_report",
            signal_kind="goal_completion",
            goal_verified=True,
            check_status="achieved",
        )
        self.assertIsNotNone(row)
        self.assertNotEqual(row.get("signal_kind"), "goal_completion")
        self.assertIs(row.get("goal_verified"), False)
        self.assertNotEqual(classify_action_signal(row), "goal_completion")

        # Contrasted with genuine `host_check`:
        hc_ok = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            origin="habit",
            trigger="event",
            skill="demo",
            status="completed",
            outcome="verified",
            signal_source="host_check",
            check_status="achieved",
        )
        self.assertEqual(classify_action_signal(hc_ok), "goal_completion")
        self.assertIs(hc_ok.get("goal_verified"), True)

        hc_bad = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            origin="habit",
            trigger="event",
            skill="demo",
            status="completed",  # even if caller mistakenly passed completed + unachieved, fail-closed!
            outcome="mismatch",
            signal_source="host_check",
            signal_kind="goal_completion",
            goal_verified=True,
            check_status="unachieved",
        )
        self.assertEqual(hc_bad["status"], "unachieved")
        self.assertEqual(hc_bad["signal_kind"], "transport_receipt")
        self.assertIs(hc_bad["goal_verified"], False)
        self.assertEqual(classify_action_signal(hc_bad), "transport_receipt")

    # 6. `check_disputed` isolation, evidence enforcement & `check_needs_repair`
    def test_06_check_disputed_exempts_demotion_and_flags_check_needs_repair(self):
        life, _ident = self._make_life("dispute-test")
        place = _FakePlace(
            "obs_space",
            verbs={
                "read_pr_status": {"effect": "read"},
                "mut_send": {"effect": "send"},
            },
            state={"state": "MERGED"},
        )
        chat = self._attach_fake_place(life, place, chat="place-obs")

        # Skill with a buggy false-negative check.py (always exits 1 even though real state is MERGED).
        life.learning.learn_skill(
            chat,
            {
                "name": "buggy_check_skill",
                "description": "Skill whose check.py has a false negative",
                "body": "Perform task.",
                "code": "def main(event=None, **kw):\n    return {'done': True}\n",
                "test": "assert main()['done'] is True\n",
                "achieves": "pr.merged(repo, main)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": "import sys\nprint('buggy regex mismatch')\nsys.exit(1)\n",
            },
        )

        # Run once -> unachieved.
        out = life.run_skill(chat, "buggy_check_skill", {}, {}, {"manual": True})
        self.assertEqual(out["end"], "unachieved")

        # Reject unverified disputes fail-closed: empty, verbal claim, mutating observe, non-matching observe.
        for bad_ev in (
            None,
            {},
            {"claim": "trust me it worked"},
            {"verb": "mut_send", "expect": {"state": "MERGED"}},
            {"verb": "read_pr_status", "expect": {"state": "CLOSED"}},
        ):
            rej = life._run_skill_action(chat, {"name": "buggy_check_skill", "op": "dispute_check", "evidence": bad_ev})
            self.assertFalse(rej.get("ok", False), f"expected rejection for {bad_ev!r}: {rej}")
            self.assertIn("error", rej)

        # Dispute via host-executed read-only observe evidence matching real state -> ACCEPTED!
        d1 = life._run_skill_action(
            chat,
            {
                "name": "buggy_check_skill",
                "op": "dispute_check",
                "evidence": {"observe": {"verb": "read_pr_status", "expect": {"state": "MERGED"}}},
                "reason": "check.py regex is stale; real PR is MERGED",
            },
        )
        self.assertTrue(d1.get("ok"), d1)
        self.assertEqual(d1["check_status"], "check_disputed")
        self.assertEqual(d1["stats"]["unachieved"], 0)
        self.assertEqual(d1["stats"]["checked"], 0)
        self.assertEqual(d1["stats"]["check_disputed"], 1)

        # Trace row updated to `check_disputed`.
        traces = life.compiler.trace.read()
        self.assertEqual(traces[-1]["check_status"], "check_disputed")

        # Repeat 2 more times (3 total false-negative runs, all disputed with verified read-only evidence):
        # Skill MUST NOT be demoted (checked == 0), and `check_needs_repair` MUST be True!
        for _ in range(2):
            out_n = life.run_skill(chat, "buggy_check_skill", {}, {}, {"manual": True})
            self.assertEqual(out_n["end"], "unachieved")
            dn = life.dispute_skill_check(
                chat,
                "buggy_check_skill",
                evidence={"observe": {"verb": "read_pr_status", "expect": {"state": "MERGED"}}},
                reason="false negative again",
            )
            self.assertTrue(dn["ok"])
            self.assertTrue(dn["check_needs_repair"])

        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        self.assertFalse(entries["buggy_check_skill"]["waiting"])
        self.assertFalse(entries["buggy_check_skill"]["demoted"])
        self.assertEqual(entries["buggy_check_skill"]["checked"], 0)
        self.assertEqual(entries["buggy_check_skill"]["check_disputed"], 3)
        self.assertTrue(entries["buggy_check_skill"]["check_needs_repair"])

        # Verify threshold: 4 achieved + 1 disputed (20% <= 25%, count=1 < 2) -> False; 2nd dispute -> True.
        life.learning.learn_skill(
            chat,
            {
                "name": "threshold_skill",
                "description": "Threshold check",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "check": {"kind": "observe", "verb": "read_pr_status", "expect": {"state": "MERGED"}},
            },
        )
        for _ in range(4):
            life.learning.record_skill_use("threshold_skill", True, check_status="achieved", has_check=True)
        life.learning.record_skill_use("threshold_skill", True, check_status="unachieved", has_check=True)
        r1 = life.dispute_skill_check(
            chat, "threshold_skill", evidence={"verb": "read_pr_status", "expect": {"state": "MERGED"}}
        )
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["check_needs_repair"])  # 1/5 = 20% <= 25% and count < 2
        life.learning.record_skill_use("threshold_skill", True, check_status="unachieved", has_check=True)
        r2 = life.dispute_skill_check(
            chat, "threshold_skill", evidence={"verb": "read_pr_status", "expect": {"state": "MERGED"}}
        )
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["check_needs_repair"])  # count == 2 >= 2

    # 7. `commit_policy: manual` protects against auto-demotion; `receipt` stays pending; backward compat & MCP cap
    def test_07_manual_commit_policy_receipt_pending_backward_compat_and_mcp_cap(self):
        life, _ident = self._make_life("compat-and-cap")

        # 7a. `commit_policy: manual` does NOT auto-demote even on 3 unachieved runs.
        life.learning.learn_skill(
            MAIN,
            {
                "name": "manual_skill",
                "description": "Manual commit policy skill",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "check": {"kind": "program"},
                "check_code": "import sys; sys.exit(1)\n",
                "commit_policy": "manual",
            },
        )
        for _ in range(3):
            out = life.run_skill(MAIN, "manual_skill", {}, {}, {"manual": True})
            self.assertEqual(out["end"], "unachieved")
        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        self.assertFalse(entries["manual_skill"]["demoted"])
        self.assertFalse(entries["manual_skill"]["waiting"])

        # 7b. `kind: receipt` records `pending` without entering `checked` denominator.
        life.learning.learn_skill(
            MAIN,
            {
                "name": "receipt_skill",
                "description": "Receipt check skill",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'sent': True}\n",
                "test": "assert main()['sent'] is True\n",
                "achieves": "ci.green(repo)",
                "check": {"kind": "receipt", "event": "ci.completed", "deadline_seconds": 600},
            },
        )
        rout = life.run_skill(MAIN, "receipt_skill", {}, {}, {"manual": True})
        self.assertEqual(rout["end"], "done")
        self.assertEqual(rout["check_status"], "pending")
        srow_r = next(r for r in life.learning.skills() if r["name"] == "receipt_skill")
        self.assertEqual(srow_r["checked"], 0)
        self.assertEqual(srow_r["pending"], 1)
        self.assertIsNone(srow_r["achieve_rate"])
        self.assertEqual(srow_r["evidence"], "own_test")  # pending does NOT promote

        # 7b2. Function-style `def check(args, result_summary)` + persisted host-verified experience dispute
        life.learning.learn_skill(
            MAIN,
            {
                "name": "fn_check_skill",
                "description": "Skill with function-style check.py",
                "body": "Body.",
                "code": "def main(event=None, target='ok', **kw):\n    return {'target': target}\n",
                "test": "assert main()['target'] == 'ok'\n",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "def check(args, result_summary):\n"
                    "    return args.get('expect_pass') is True and 'ok' in result_summary\n"
                ),
            },
        )
        fn_ok = life.run_skill(MAIN, "fn_check_skill", {"expect_pass": True}, {}, {"manual": True})
        self.assertEqual(fn_ok["end"], "done")
        self.assertEqual(fn_ok["check_status"], "achieved")
        fn_fail = life.run_skill(MAIN, "fn_check_skill", {"expect_pass": False}, {}, {"manual": True})
        self.assertEqual(fn_fail["end"], "unachieved")

        # Reject dispute backed by a `model_self_report` experience row; accept host-verified row!
        self_rep = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            origin="deliberate",
            trigger="owner",
            status="completed",
            outcome="I swear it succeeded",
            signal_source="model_self_report",
            signal_kind="goal_completion",
        )
        rej_rep = life.dispute_skill_check(MAIN, "fn_check_skill", evidence={"experience_seq": self_rep["seq"]})
        self.assertFalse(rej_rep.get("ok"))
        host_obs = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            origin="habit",
            trigger="obs",
            status="completed",
            outcome="verified on disk",
            signal_source="host_check",
            check_status="achieved",
        )
        acc_obs = life.dispute_skill_check(MAIN, "fn_check_skill", evidence={"ref_id": f"experience:{host_obs['seq']}"})
        self.assertTrue(acc_obs.get("ok"), acc_obs)
        self.assertEqual(acc_obs["check_status"], "check_disputed")

        # 7c. Non-CDL skill behaves 100% identically to before (promotes on ok/failed).
        life.learning.learn_skill(
            MAIN,
            {
                "name": "plain_skill",
                "description": "Legacy non-CDL skill",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'val': 42}\n",
                "test": "assert main()['val'] == 42\n",
            },
        )
        pout = life.run_skill(MAIN, "plain_skill", {}, {}, {"manual": True})
        self.assertEqual(pout["end"], "done")
        self.assertNotIn("check_status", pout)
        srow_p = next(r for r in life.learning.skills() if r["name"] == "plain_skill")
        self.assertEqual(srow_p["evidence"], "effective")

        # 7d. PolicyCompiler.distill() ignores `unachieved` and `pending` trace rows.
        for _ in range(3):
            life.compiler.trace.append({
                "chat": MAIN,
                "place": "p1",
                "event_kind": "folder.changed",
                "scope": "world",
                "decision": "acted",
                "skills_used": ["plain_skill"],
                "check_status": "unachieved",
            })
        dist = life.compiler.distill()
        self.assertEqual(dist["compiled"], [])

        # 7e. HostToolServer.list_descriptors() <= 1450 B & additionalProperties=False across ALL life__* tools.
        sess = life._session(MAIN)
        fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
        host_tools = sess._host_tools(fake_run)
        srv = HostToolServer(host_tools, max_tool_schema_bytes=None)
        try:
            descs = srv.list_descriptors()
            by_name = {d["name"]: d for d in descs}
            self.assertIn("life__learn_skill", by_name)
            self.assertIn("life__run_skill", by_name)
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
