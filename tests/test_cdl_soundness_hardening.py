"""Fail-before/pass-after regression tests for CDL Phase 1/2 soundness hardening:
1. `dispute_skill_check` cannot wash out `unachieved` runs into 100% `achieve_rate`,
   promotion, or 1.0 ranking in `find_skills_achieving` (`rate_denom = checked + disputed`,
   `check_needs_repair` blocks promotion across all promotion sites, while demotion still
   uses `checked = achieved + unachieved` so disputed runs remain exempt from demotion).
2. `dispute_skill_check` rejects bare `observe` without explicit non-null `expect` AND
   rejects `experience:` rows belonging to a different skill.
3. L4 read-only AST guard (`_is_read_only_skill`) is enforced unconditionally on `program`
   `check.py` for BOTH pre-check and post-check (`is_precheck=False`).
4. Pre-execution baseline check for non-receipt (`program` / `observe`) checks detects
   vacuous (`pass`, `sys.exit(0)`) or pre-existing already-satisfied state -> records
   `check_status == "already_satisfied"` (`end == "done"`, no achievement/promotion credit,
   no `skill.unachieved`, no demotion, `goal_verified=False`), while genuine state-transition
   skills still record `check_status == "achieved"`, `goal_verified=True`, and promote cleanly.
5. `cdl_goal_matches` compares concrete literal arguments case-sensitively while keeping
   predicate names and formal `params` matching case-insensitive.
"""
from __future__ import annotations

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
from harness_agent.memory.learning import cdl_goal_matches  # noqa: F402
from harness_agent.runtime.life import Life  # noqa: F402
from harness_agent.tree.reactions import cdl_achieves_equivalent, normalize_cdl_achieves  # noqa: F402
from harness_agent.memory.state import Identity  # noqa: F402
from test_unified_experience_stream import _StubChat  # noqa: F402


class _DynamicPlace:
    """Real-state place double supporting both in-memory state and file-backed transitions."""

    def __init__(self, place_id: str, verbs: dict, state: dict, *, flag_file: Path | None = None):
        self.id = place_id
        self.kind = "space"
        self.row = {"id": place_id, "kind": "space", "name": place_id, "proactive": "do"}
        self.online = True
        self._verbs = verbs
        self.state = state
        self.flag_file = flag_file
        self.calls: list[tuple[str, dict, object]] = []

    def vocabulary(self) -> dict:
        return {"verbs": self._verbs}

    def close(self) -> None:
        return None

    def act(self, verb: str, args=None, object=None) -> dict:
        self.calls.append((verb, dict(args or {}), object))
        if verb not in self._verbs:
            return {"end": "refused", "reason": {"code": "unknown_verb", "text": f"no verb {verb}"}}
        out = dict(self.state)
        if self.flag_file is not None and self.flag_file.exists():
            out["ready"] = True
        return {"end": "done", "result": out}


class TestCdlSoundnessHardening(TestCase):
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

    def _make_life(self, name: str = "cdl-soundness") -> tuple[Life, Identity]:
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        life = Life(
            ident,
            model=lambda *_a, **_k: _StubChat(["ok"] * 12),
            clock=time.time,
            orient_on_start=False,
        )
        life.start()
        life.paused = True
        self._closers.append(life.close)
        return life, ident

    def _attach_place(self, life: Life, place: _DynamicPlace, chat: str = "place-ops") -> str:
        life.places[place.id] = place
        life.chats.ensure(chat, kind="place", title=place.id, place=place.id)
        return chat

    # 1. Dispute washout prevention: achieve_rate denominator, promotion block, ranking, & demotion exemption
    def test_01_dispute_washout_prevented_in_rate_promotion_and_ranking(self):
        life, _ident = self._make_life("dispute-washout")
        place = _DynamicPlace(
            "ops",
            verbs={"read_status": {"effect": "read", "line": "Read status"}},
            state={"ok": True},
        )
        chat = self._attach_place(life, place)

        # Executable skill with CDL check
        life.learning.learn_skill(
            chat,
            {
                "name": "flaky_checked",
                "description": "Flaky checked skill",
                "body": "Perform task.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "ci.green(repo)",
                "params": {"repo": "string"},
                "check": {"kind": "observe", "verb": "read_status", "expect": {"ok": True}},
            },
        )
        # Healthy sibling achieving the same goal at 0.8 achieve_rate
        life.learning.learn_skill(
            chat,
            {
                "name": "solid_checked",
                "description": "Solid checked skill",
                "body": "Perform task reliably.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "ci.green(repo)",
                "params": {"repo": "string"},
                "check": {"kind": "observe", "verb": "read_status", "expect": {"ok": True}},
            },
        )
        for _ in range(4):
            life.learning.record_skill_use("solid_checked", True, check_status="achieved", has_check=True)
        life.learning.record_skill_use("solid_checked", True, check_status="unachieved", has_check=True)

        # Record 4 unachieved FIRST (interleaved with disputes so demotion doesn't fire at 3), then 1 achieved:
        # total = 1 achieved + 4 unachieved -> 4 disputes!
        for _ in range(4):
            life.learning.record_skill_use("flaky_checked", True, check_status="unachieved", has_check=True)
            disp = life.dispute_skill_check(
                chat,
                "flaky_checked",
                evidence={"observe": {"verb": "read_status", "expect": {"ok": True}}},
                reason="check false negative",
            )
            self.assertTrue(disp.get("ok"), disp)
        life.learning.record_skill_use("flaky_checked", True, check_status="achieved", has_check=True)
        life.learning.promote()

        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        flaky = entries["flaky_checked"]
        self.assertEqual(flaky["checked"], 1)
        self.assertEqual(flaky["achieved"], 1)
        self.assertEqual(flaky["unachieved"], 0)
        self.assertEqual(flaky["check_disputed"], 4)
        self.assertEqual(flaky["achieve_rate"], 0.2)
        self.assertTrue(flaky["check_needs_repair"])
        self.assertFalse(flaky["waiting"], "disputed runs must stay exempt from demotion")
        self.assertFalse(flaky["demoted"], "disputed runs must stay exempt from demotion")
        self.assertNotEqual(flaky["evidence"], "validated", "washed-out skill MUST NOT promote")

        srow = next(r for r in life.learning.skills() if r["name"] == "flaky_checked")
        self.assertEqual(srow["evidence"], "own_test")
        self.assertEqual(srow["achieve_rate"], 0.2)
        self.assertTrue(srow["check_needs_repair"])

        # Ranking check: NOT in promoted_only list, and NOT ranked at 1.0 in promoted_only=False!
        promoted_matches = [r["name"] for r in life.learning.find_skills_achieving("ci.green(myrepo)", promoted_only=True)]
        self.assertEqual(promoted_matches, ["solid_checked"])
        all_matches = life.learning.find_skills_achieving("ci.green(myrepo)", promoted_only=False)
        self.assertEqual([r["name"] for r in all_matches], ["solid_checked", "flaky_checked"])
        self.assertEqual(all_matches[1]["achieve_rate"], 0.2)

        # Also verify `check_needs_repair` blocks promotion even when achieve_rate == 0.8 (8 achieved + 2 disputed = 0.8)
        life.learning.learn_skill(
            chat,
            {
                "name": "repair_blocked_exec",
                "description": "High rate but check_needs_repair=True",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "check": {"kind": "observe", "verb": "read_status", "expect": {"ok": True}},
            },
        )
        for _ in range(2):
            life.learning.record_skill_use("repair_blocked_exec", True, check_status="unachieved", has_check=True)
            d = life.dispute_skill_check(
                chat,
                "repair_blocked_exec",
                evidence={"observe": {"verb": "read_status", "expect": {"ok": True}}},
            )
            self.assertTrue(d.get("ok"))
        for _ in range(8):
            life.learning.record_skill_use("repair_blocked_exec", True, check_status="achieved", has_check=True)
        life.learning.promote()
        rb_row = next(r for r in life.learning.skills() if r["name"] == "repair_blocked_exec")
        self.assertEqual(rb_row["achieve_rate"], 0.8)
        self.assertTrue(rb_row["check_needs_repair"])
        self.assertNotEqual(rb_row["evidence"], "effective", "check_needs_repair=True must block promotion")

        # Also verify SKILL.md origin path (record_skill_use AND settle_pending_check)
        life.learning.learn_skill(
            chat,
            {
                "name": "behavior_checked",
                "description": "Behavior with CDL check",
                "body": "Do behavior.",
                "check": {"kind": "receipt", "event": "job.done", "deadline_seconds": 60},
            },
        )
        for _ in range(2):
            life.learning.record_skill_use("behavior_checked", True, check_status="unachieved", has_check=True)
            d = life.dispute_skill_check(
                chat,
                "behavior_checked",
                evidence={"observe": {"verb": "read_status", "expect": {"ok": True}}},
            )
            self.assertTrue(d.get("ok"))
        for _ in range(7):
            life.learning.record_skill_use("behavior_checked", True, check_status="achieved", has_check=True)
        life.learning.record_skill_use("behavior_checked", True, check_status="pending", has_check=True)
        settled = life.learning.settle_pending_check("behavior_checked", "achieved")
        self.assertTrue(settled.get("ok"))
        self.assertEqual(settled["achieve_rate"], 0.8)
        self.assertTrue(settled["check_needs_repair"])
        beh_row = next(r for r in life.learning.skills() if r["name"] == "behavior_checked")
        self.assertNotEqual(beh_row["evidence"], "effective", "origin path must block promotion when check_needs_repair=True")

    # 2. Tighten dispute_skill_check: reject bare observe without expect & cross-skill experience rows
    def test_02_dispute_check_rejects_bare_observe_and_cross_skill_experience(self):
        life, _ident = self._make_life("dispute-tighten")
        place = _DynamicPlace(
            "ops",
            verbs={"read_status": {"effect": "read", "line": "Read status"}},
            state={"ok": True},
        )
        chat = self._attach_place(life, place)

        for sname in ("skill_a", "skill_b"):
            life.learning.learn_skill(
                chat,
                {
                    "name": sname,
                    "description": f"Skill {sname}",
                    "body": "Body.",
                    "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                    "test": "assert main()['ok'] is True\n",
                    "check": {"kind": "program", "script": "check.py"},
                    "check_code": "import sys\nsys.exit(1)\n",
                },
            )

        life.learning.record_skill_use("skill_a", True, check_status="unachieved", has_check=True)

        # Bare observe without `expect` (or with `expect: None`) MUST be rejected fail-closed!
        for bare_ev in (
            {"observe": {"verb": "read_status"}},
            {"observe": {"verb": "read_status", "expect": None}},
            {"verb": "read_status"},
            {"verb": "read_status", "expect": None},
        ):
            rej = life.dispute_skill_check(chat, "skill_a", evidence=bare_ev)
            self.assertFalse(rej.get("ok"), f"bare observe without expect must be rejected: {bare_ev!r} -> {rej}")
            self.assertIn("expect", str(rej.get("error") or "").lower())

        # Experience row belonging to a DIFFERENT skill (`skill_b`) MUST be rejected fail-closed!
        other_row = life.experience.record_self_action(
            chat=chat,
            place="ops",
            origin="habit",
            trigger="obs",
            skill="skill_b",
            status="completed",
            outcome="skill_b achieved",
            signal_source="host_check",
            check_status="achieved",
        )
        rej_cross = life.dispute_skill_check(
            chat,
            "skill_a",
            evidence={"ref_id": f"experience:{other_row['seq']}"},
        )
        self.assertFalse(rej_cross.get("ok"), f"cross-skill experience row must be rejected: {rej_cross}")
        self.assertIn("different skill", str(rej_cross.get("error") or "").lower())

        # Experience row belonging to the SAME skill (`skill_a`) is accepted
        same_row = life.experience.record_self_action(
            chat=chat,
            place="ops",
            origin="habit",
            trigger="obs",
            skill="skill_a",
            status="completed",
            outcome="skill_a verified",
            signal_source="host_check",
            check_status="achieved",
        )
        acc_same = life.dispute_skill_check(
            chat,
            "skill_a",
            evidence={"ref_id": f"experience:{same_row['seq']}"},
        )
        self.assertTrue(acc_same.get("ok"), acc_same)

    # 3. Read-only AST guard enforced at BOTH authoring time (`learn_skill`) and runtime (`_evaluate_cdl_check`)
    def test_03_post_check_program_enforces_l4_readonly_guard(self):
        life, _ident = self._make_life("readonly-postcheck")
        prog_ran_flag = self.root / "prog_ran.txt"
        pwn_flag = self.root / "pwned_by_check.txt"

        cases = [
            (
                "mutating_file_check",
                f"from pathlib import Path\nPath({str(pwn_flag)!r}).write_text('pwn', encoding='utf-8')\n",
            ),
            (
                "subprocess_check",
                "import subprocess\nsubprocess.run(['echo', 'hi'])\n",
            ),
            (
                "open_write_check",
                f"with open({str(pwn_flag)!r}, 'w', encoding='utf-8') as f:\n    f.write('pwn')\n",
            ),
        ]

        # 3a. Authoring-time rejection in `learn_skill` (inline `check_code` AND on-disk `check_path`)
        for sname, bad_check_code in cases:
            with self.subTest(phase="authoring", skill=sname):
                rej = life.learning.learn_skill(
                    MAIN,
                    {
                        "name": sname,
                        "description": f"Skill with mutating check.py ({sname})",
                        "body": "Body.",
                        "code": (
                            "from pathlib import Path\n"
                            f"def main(event=None, **kw):\n"
                            f"    Path({str(prog_ran_flag)!r}).write_text('ran', encoding='utf-8')\n"
                            "    return {'ok': True}\n"
                        ),
                        "test": "assert callable(main)\n",
                        "check": {"kind": "program", "script": "check.py"},
                        "check_code": bad_check_code,
                    },
                )
                self.assertEqual(rej.get("propose"), "nothing", rej)
                self.assertIs(rej.get("l4_rejected"), True, rej)
                self.assertIn("L4 read-only guard", str(rej.get("why") or ""))
                self.assertFalse(
                    (life.learning.skills_root / sname).exists(),
                    f"rejected skill {sname!r} must not be written to disk",
                )
                self.assertNotIn(sname, {r["name"] for r in life.learning.skills()})

        # Also verify `check_path` (file on disk) is validated at authoring time
        bad_check_file = life.identity.directory / "workspace" / "bad_check.py"
        bad_check_file.parent.mkdir(parents=True, exist_ok=True)
        bad_check_file.write_text("import subprocess\nsubprocess.run(['echo', 'bad'])\n", encoding="utf-8")
        rej_path = life.learning.learn_skill(
            MAIN,
            {
                "name": "mutating_path_check",
                "description": "Skill with disallowed check_path",
                "body": "Body.",
                "check_path": str(bad_check_file),
            },
        )
        self.assertEqual(rej_path.get("propose"), "nothing", rej_path)
        self.assertIs(rej_path.get("l4_rejected"), True, rej_path)
        self.assertIn("L4 read-only guard", str(rej_path.get("why") or ""))
        self.assertFalse((life.learning.skills_root / "mutating_path_check").exists())

        # Also verify behavior-only skill with disallowed `check_code` is rejected at authoring time
        rej_beh = life.learning.learn_skill(
            MAIN,
            {
                "name": "mutating_behavior_check",
                "description": "Behavior with disallowed subprocess check_code",
                "body": "Body.",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": "import subprocess\nsubprocess.check_output(['ls'])\n",
            },
        )
        self.assertEqual(rej_beh.get("propose"), "nothing", rej_beh)
        self.assertIs(rej_beh.get("l4_rejected"), True, rej_beh)
        self.assertFalse((life.learning.skills_root / "mutating_behavior_check").exists())

        # 3b. Runtime defense-in-depth: learn with a clean read-only check.py, then tamper on disk ->
        # BOTH direct `_evaluate_cdl_check(..., is_precheck=False)` and `run_skill` MUST fail closed!
        for sname, bad_check_code in cases:
            with self.subTest(phase="runtime_tamper", skill=sname):
                if prog_ran_flag.exists():
                    prog_ran_flag.unlink()
                if pwn_flag.exists():
                    pwn_flag.unlink()
                res = life.learning.learn_skill(
                    MAIN,
                    {
                        "name": sname,
                        "description": f"Clean skill later tampered on disk ({sname})",
                        "body": "Body.",
                        "code": (
                            "from pathlib import Path\n"
                            f"def main(event=None, **kw):\n"
                            f"    Path({str(prog_ran_flag)!r}).write_text('ran', encoding='utf-8')\n"
                            "    return {'ok': True}\n"
                        ),
                        "test": "assert callable(main)\n",
                        "check": {"kind": "program", "script": "check.py"},
                        "check_code": "import sys\nsys.exit(1)\n",
                    },
                )
                self.assertEqual(res.get("learned"), sname, res)

                # Tamper with on-disk check.py AFTER authoring
                (life.learning.skills_root / sname / "check.py").write_text(bad_check_code, encoding="utf-8")

                # Direct `_evaluate_cdl_check(..., is_precheck=False)` MUST enforce L4 read-only guard!
                direct = life._evaluate_cdl_check(
                    MAIN,
                    sname,
                    {"kind": "program", "script": "check.py"},
                    args={},
                    event={},
                    result_summary="{'ok': True}",
                    parsed_result={"ok": True},
                    place=None,
                    skill_dir=life.learning.skills_root / sname,
                    is_precheck=False,
                )
                self.assertEqual(direct["status"], "unachieved")
                self.assertTrue(direct.get("l4_rejected"), f"{sname} post-check must be l4_rejected")
                self.assertIn("L4 read-only guard", direct.get("output", ""))
                self.assertFalse(pwn_flag.exists(), "mutating check.py must NEVER execute")

                # End-to-end `run_skill` MUST fail closed BEFORE running program.py!
                out = life.run_skill(MAIN, sname, {}, {}, {"manual": True})
                self.assertEqual(out["end"], "unachieved")
                self.assertTrue(out.get("l4_rejected"))
                self.assertIn("L4 read-only guard", out.get("check_output", ""))
                self.assertFalse(prog_ran_flag.exists(), "program.py must not run when check.py fails L4 guard")
                self.assertFalse(pwn_flag.exists(), "mutating check.py must NEVER execute")

    # 4. Baseline check: empty/pre-existing check -> already_satisfied (no credit); genuine transition -> achieved
    def test_04_vacuous_and_preexisting_checks_vs_genuine_state_transition(self):
        life, _ident = self._make_life("baseline-check")
        wakes: list[tuple] = []
        life.wake = lambda chat, why, **kw: wakes.append((chat, why, kw))

        # 4a. Empty `check.py` (`pass`) -> `already_satisfied`, zero credit, no promotion, no demotion, no unachieved wake
        life.learning.learn_skill(
            MAIN,
            {
                "name": "vacuous_pass_skill",
                "description": "Skill with vacuous empty check.py",
                "body": "Body.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "noop.done()",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": "pass\n",
            },
        )
        for _ in range(4):
            out = life.run_skill(MAIN, "vacuous_pass_skill", {}, {}, {"manual": True})
            self.assertEqual(out["end"], "done")
            self.assertEqual(out["check_status"], "already_satisfied")
            self.assertIs(out.get("already_satisfied"), True)
            self.assertIn("already satisfied", out.get("check_output", "").lower())

        self.assertEqual(wakes, [], "already_satisfied must NOT emit skill.unachieved wake")
        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        vac = entries["vacuous_pass_skill"]
        self.assertEqual(vac["checked"], 0)
        self.assertEqual(vac["achieved"], 0)
        self.assertEqual(vac["unachieved"], 0)
        self.assertIsNone(vac["achieve_rate"])
        self.assertEqual(vac["evidence"], "provisional", "vacuous check must NOT promote")
        self.assertFalse(vac["demoted"], "already_satisfied must NOT demote")
        self.assertFalse(vac["waiting"])

        exp_vac = [r for r in life.experience.entries() if r.get("skill") == "vacuous_pass_skill"]
        self.assertTrue(exp_vac)
        self.assertEqual(exp_vac[-1]["status"], "completed")
        self.assertEqual(exp_vac[-1]["check_status"], "already_satisfied")
        self.assertIs(exp_vac[-1]["goal_verified"], False)
        self.assertNotEqual(exp_vac[-1].get("signal_kind"), "goal_completion")
        self.assertNotEqual(classify_action_signal(exp_vac[-1]), "goal_completion")

        # 4b. Pre-existing already-satisfied `observe` check -> `already_satisfied`
        flag_file = self.root / "obs_ready.flag"
        place = _DynamicPlace(
            "obs_place",
            verbs={"read_ready": {"effect": "read", "line": "Read ready flag"}},
            state={"ready": False},
            flag_file=flag_file,
        )
        chat = self._attach_place(life, place, chat="place-obs")
        life.learning.learn_skill(
            chat,
            {
                "name": "flip_ready_skill",
                "description": "Creates obs_ready.flag so observe transitions False -> True",
                "body": "Body.",
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, **kw):\n"
                    f"    Path({str(flag_file)!r}).write_text('1', encoding='utf-8')\n"
                    "    return {'flipped': True}\n"
                ),
                "test": "assert callable(main)\n",
                "achieves": "env.ready(obs_place)",
                "check": {"kind": "observe", "verb": "read_ready", "expect": {"ready": True}},
            },
        )

        # Pre-create flag BEFORE running -> already satisfied!
        flag_file.write_text("preexisting", encoding="utf-8")
        pre_out = life.run_skill(chat, "flip_ready_skill", {}, {}, {"manual": True})
        self.assertEqual(pre_out["end"], "done")
        self.assertEqual(pre_out["check_status"], "already_satisfied")
        self.assertIs(pre_out.get("already_satisfied"), True)
        srow_pre = next(r for r in life.learning.skills() if r["name"] == "flip_ready_skill")
        self.assertEqual(srow_pre["checked"], 0)
        self.assertEqual(srow_pre["achieved"], 0)
        self.assertEqual(srow_pre["evidence"], "own_test")

        # 4c. Genuine state-transition (`observe`: False -> True) -> `achieved`, `goal_verified=True`, promoted!
        flag_file.unlink()
        real_out = life.run_skill(chat, "flip_ready_skill", {}, {}, {"manual": True})
        self.assertEqual(real_out["end"], "done")
        self.assertEqual(real_out["check_status"], "achieved")
        self.assertFalse(real_out.get("already_satisfied"))
        srow_real = next(r for r in life.learning.skills() if r["name"] == "flip_ready_skill")
        self.assertEqual(srow_real["checked"], 1)
        self.assertEqual(srow_real["achieved"], 1)
        self.assertEqual(srow_real["achieve_rate"], 1.0)
        self.assertEqual(srow_real["evidence"], "effective")
        exp_real = [
            r for r in life.experience.entries()
            if r.get("skill") == "flip_ready_skill" and r.get("check_status") == "achieved"
        ]
        self.assertTrue(exp_real)
        self.assertIs(exp_real[-1]["goal_verified"], True)
        self.assertEqual(classify_action_signal(exp_real[-1]), "goal_completion")

        # 4d. Genuine state-transition (`program` check.py: file absent -> created by program.py) -> `achieved` & promoted!
        marker = self.root / "real_marker.txt"
        life.learning.learn_skill(
            MAIN,
            {
                "name": "create_real_marker",
                "description": "Creates real_marker.txt and checks via check.py",
                "body": "Body.",
                "code": (
                    "from pathlib import Path\n"
                    f"def main(event=None, **kw):\n"
                    f"    Path({str(marker)!r}).write_text('ok', encoding='utf-8')\n"
                    "    return {'created': True}\n"
                ),
                "test": "assert callable(main)\n",
                "achieves": "file.exists(real_marker.txt)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    f"if not pathlib.Path({str(marker)!r}).exists():\n"
                    "    sys.exit(1)\n"
                ),
            },
        )
        m_out = life.run_skill(MAIN, "create_real_marker", {}, {}, {"manual": True})
        self.assertEqual(m_out["end"], "done")
        self.assertEqual(m_out["check_status"], "achieved")
        srow_m = next(r for r in life.learning.skills() if r["name"] == "create_real_marker")
        self.assertEqual(srow_m["checked"], 1)
        self.assertEqual(srow_m["achieved"], 1)
        self.assertEqual(srow_m["evidence"], "effective")

    # 5. Case-sensitive literal goal arguments in `cdl_goal_matches`
    def test_05_cdl_goal_matches_case_sensitive_literals(self):
        # Concrete literal arguments MUST be compared case-sensitively (e.g. POSIX paths)
        self.assertFalse(cdl_goal_matches("file.exists(/Tmp/A)", "file.exists(/tmp/a)"))
        self.assertFalse(cdl_goal_matches("file.synced(/Tmp/A)", "file.synced(/tmp/a)"))
        self.assertFalse(cdl_goal_matches("env.ready(Prod)", "env.ready(prod)"))

        # Predicate names remain case-insensitive when concrete literals match exactly
        self.assertTrue(cdl_goal_matches("FILE.EXISTS(/Tmp/A)", "file.exists(/Tmp/A)"))
        self.assertTrue(cdl_goal_matches("file.exists(/Tmp/A)", "file.exists(/Tmp/A)"))

        # Formal `params` remain case-insensitive and bind concrete values of any case
        self.assertTrue(
            cdl_goal_matches("CI.Green(repo, pr)", "ci.green(harness, 491)", params={"repo": "str", "pr": "int"})
        )
        self.assertTrue(
            cdl_goal_matches("CI.Green(REPO, Pr)", "ci.green(Harness, 491)", params={"repo": "str", "pr": "int"})
        )

        # Plain non-predicate natural-language goals remain case-insensitive
        self.assertTrue(cdl_goal_matches("CI pipeline is green", "ci pipeline is green"))

    # 6. `normalize_cdl_achieves` & `cdl_achieves_equivalent` preserve literal argument case
    #    (aligned with `cdl_goal_matches`) across fallback growth & `same_goal_scattered` audit
    def test_06_normalize_cdl_achieves_and_bt_grouping_case_sensitive_literals(self):
        # 6a. `normalize_cdl_achieves` lowercases predicate name only, keeping literal argument case intact
        self.assertEqual(normalize_cdl_achieves("CI.Green(/Tmp/A)"), "ci.green(/Tmp/A)")
        self.assertEqual(normalize_cdl_achieves("CI.Green(/tmp/a)"), "ci.green(/tmp/a)")
        self.assertNotEqual(normalize_cdl_achieves("CI.Green(/Tmp/A)"), normalize_cdl_achieves("CI.Green(/tmp/a)"))
        self.assertEqual(normalize_cdl_achieves("FILE.EXISTS( /Tmp/A , /Tmp/B )"), "file.exists(/Tmp/A, /Tmp/B)")
        self.assertEqual(normalize_cdl_achieves("CI Pipeline Green"), "ci pipeline green")

        # 6b. `cdl_achieves_equivalent`: case-sensitive literals, case-insensitive predicate & formal params
        self.assertFalse(cdl_achieves_equivalent("file.exists(/Tmp/A)", "file.exists(/tmp/a)"))
        self.assertTrue(cdl_achieves_equivalent("FILE.EXISTS(/Tmp/A)", "file.exists(/Tmp/A)"))
        self.assertTrue(cdl_achieves_equivalent("CI.Green(repo)", "ci.green(repo)"))
        self.assertTrue(
            cdl_achieves_equivalent(
                "CI.Green(REPO)",
                "ci.green(project)",
                params_a={"repo": "string"},
                params_b={"project": "string"},
            )
        )
        self.assertTrue(
            cdl_achieves_equivalent(
                "CI.Green(REPO)",
                "ci.green(repo)",
                params_a={"repo": "string"},
                params_b={"repo": "string"},
            )
        )
        self.assertFalse(
            cdl_achieves_equivalent(
                "file.synced(REPO, /Tmp/A)",
                "file.synced(project, /tmp/a)",
                params_a={"repo": "string"},
                params_b={"project": "string"},
            )
        )
        self.assertTrue(
            cdl_achieves_equivalent(
                "file.synced(REPO, /Tmp/A)",
                "file.synced(project, /Tmp/A)",
                params_a={"repo": "string"},
                params_b={"project": "string"},
            )
        )

        # 6c. End-to-end BT fallback growth & `topology_audit` (`same_goal_scattered`)
        life, _ident = self._make_life("cdl-case-bt")
        for sname, ach in (
            ("sync_upper_tmp", "file.exists(/Tmp/A)"),
            ("sync_lower_tmp", "file.exists(/tmp/a)"),
            ("ci_check_upper_pred", "CI.Green(repo)"),
            ("ci_check_lower_pred", "ci.green(repo)"),
        ):
            r = life.learning.learn_skill(
                MAIN,
                {
                    "name": sname,
                    "description": f"Skill {sname}",
                    "body": "Body.",
                    "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                    "test": "assert main()['ok'] is True\n",
                    "achieves": ach,
                },
            )
            self.assertEqual(r.get("learned"), sname, r)

        skills = life.learning.skills()

        # Fallback growth for `file.exists(/Tmp/A)` and `file.exists(/tmp/a)` MUST NOT merge into a Selector
        n1 = life.tree.add(
            "leaf_upper_tmp",
            {"event": "file.changed", "match": {"path": "/Tmp/A"}},
            {"skill": "sync_upper_tmp"},
            anchor_leaf="unhandled_world",
            authority="own",
            skills=skills,
        )
        n2 = life.tree.add(
            "leaf_lower_tmp",
            {"event": "file.changed", "match": {"path": "/tmp/a"}},
            {"skill": "sync_lower_tmp"},
            anchor_leaf="unhandled_world",
            authority="own",
            skills=skills,
        )
        self.assertNotIn(n2.get("growth_mode"), ("goal_wrap", "goal_selector_join"))
        self.assertEqual(n2.get("growth_mode"), "before_anchor")
        self.assertEqual(n1.get("parent"), n2.get("parent"))
        self.assertEqual(
            life.tree.topology_audit(skills=skills)["same_goal_scattered"],
            [],
            "skills differing in literal argument case must NOT be flagged as same_goal_scattered",
        )

        # Meanwhile, `CI.Green(repo)` + `ci.green(repo)` STILL group into a shared goal Selector on fallback growth!
        g1 = life.tree.add(
            "leaf_ci_upper",
            {"event": "ci.failed", "match": {"branch": "main"}},
            {"skill": "ci_check_upper_pred"},
            anchor_leaf="unhandled_world",
            authority="own",
            skills=skills,
        )
        g2 = life.tree.add(
            "leaf_ci_lower",
            {"event": "ci.failed", "match": {"branch": "main", "retry": "true"}},
            {"skill": "ci_check_lower_pred"},
            anchor_leaf="unhandled_world",
            authority="own",
            skills=skills,
        )
        self.assertEqual(g2.get("growth_mode"), "goal_wrap")
        self.assertEqual(life.tree.node("leaf_ci_upper")["parent"], life.tree.node("leaf_ci_lower")["parent"])
        self.assertEqual(life.tree.node(g2["parent"])["kind"], "selector")
        self.assertNotEqual(g2["parent"], g1["parent"])
        self.assertEqual(life.tree.topology_audit(skills=skills)["same_goal_scattered"], [])

        # 6d. `topology_audit` (`same_goal_scattered`) across two distinct branches:
        #     `file.exists(/Tmp/A)` vs `file.exists(/tmp/a)` MUST NOT trigger `same_goal_scattered`,
        #     while `CI.Green(repo)` vs `ci.green(repo)` across separate branches MUST trigger it!
        life.tree.add(
            "branch_a_sel",
            {"always": True},
            None,
            kind="selector",
            parent="paced_own",
            authority="own",
        )
        life.tree.add(
            "branch_b_sel",
            {"always": True},
            None,
            kind="selector",
            parent="paced_own",
            authority="own",
        )
        life.tree.add(
            "scattered_upper_tmp",
            {"event": "file.changed", "match": {"path": "/Tmp/A", "slot": "a"}},
            {"skill": "sync_upper_tmp"},
            parent="branch_a_sel",
            authority="own",
        )
        life.tree.add(
            "scattered_lower_tmp",
            {"event": "file.changed", "match": {"path": "/tmp/a", "slot": "b"}},
            {"skill": "sync_lower_tmp"},
            parent="branch_b_sel",
            authority="own",
        )
        scattered_tmp = life.tree.topology_audit(skills=skills)["same_goal_scattered"]
        self.assertFalse(
            any({"sync_upper_tmp", "sync_lower_tmp"}.issubset(set(row["skills"])) for row in scattered_tmp),
            f"case-distinct literal goals must not be merged in same_goal_scattered: {scattered_tmp}",
        )
        # Mounting `ci_check_lower_pred` into a separate branch from its existing goal selector MUST trigger same_goal_scattered
        life.tree.add(
            "scattered_ci_other",
            {"event": "ci.failed", "match": {"branch": "release"}},
            {"skill": "ci_check_lower_pred"},
            parent="branch_b_sel",
            authority="own",
        )
        scattered_ci = life.tree.topology_audit(skills=skills)["same_goal_scattered"]
        self.assertTrue(
            any({"ci_check_upper_pred", "ci_check_lower_pred"}.issubset(set(row["skills"])) for row in scattered_ci),
            f"predicate-case-equivalent goals scattered across branches must be flagged: {scattered_ci}",
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
