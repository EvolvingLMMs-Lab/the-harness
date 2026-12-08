"""Regression & contract tests for CDL Declarative Self-Awareness:

1. Instructions-only declarative `SKILL.md` skills with `achieves` + `check`
   (`program`, `observe`, `receipt`) wire into single-step `achieve_hole`
   (`step_kind="declarative_behavior"`), never immediately mark `done` or demote,
   avoid double-running `check` on completion, and route exhaustion to
   `skill_unachieved_model_step`.
2. Instructions-only `SKILL.md` behaviors without `check` (or without `achieves`)
   preserve 100% existing immediate `end="done"` behavior.
3. Hybrid `achieve` holes (both checked and check-less fail-closed / invalid
   observe evidence) emit `skill.unachieved` with `step_kind="achieve_hole"`,
   `step_index`, `attempts`, `max_attempts`, `hole_id`, and
   `reason="achieve_hole_exhausted"`, without skill demotion.
4. Program skills failing host check emit `skill.unachieved` with
   `step_kind="program"` and `attempts=1`, route to `skill_unachieved`
   (NOT `skill_unachieved_model_step`), and preserve program skill demotion.
5. Default seed tree ships soft `skill_unachieved_model_step` before
   `skill_unachieved`; soft-seed upgrade inserts it for existing agents while
   respecting git deletion tombstones.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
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
from harness_agent.runtime.life import Life  # noqa: F402
from harness_agent.memory.state import Identity  # noqa: F402
from harness.runtime.decision.model import ScriptedChat  # noqa: E402
from harness_agent.places.commons import CommonsSpace  # noqa: E402
from harness_agent.places.places import FolderPlace  # noqa: E402
from test_unified_experience_stream import _StubChat  # noqa: F402


class _RecordingChat(ScriptedChat):
    def __init__(self, replies):
        super().__init__(list(replies))
        self.recorded: list[dict] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **options):
        with self._lock:
            self.recorded.append({
                "system": str(system or ""),
                "messages": [dict(m) if isinstance(m, dict) else m for m in (messages or ())],
            })
            return super().complete(system, messages, **options)


def _wait_for_recorded(chat: _RecordingChat, count: int, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with chat._lock:
            if len(chat.recorded) >= count:
                return chat.recorded[count - 1]
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {count} recorded model calls (got {len(chat.recorded)})")


def _last_user_prompt(call: dict) -> str:
    for m in reversed(call.get("messages") or ()):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content")
            if isinstance(content, list):
                return "\n".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
            return str(content or "")
    return ""


class _FakeClock:
    def __init__(self, start: float = 1_700_050_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


class _FakePlace:
    def __init__(self, place_id: str, verbs: dict, state: dict, *, folder: Path | None = None):
        self.id = place_id
        self.kind = "space"
        self.folder = str(folder) if folder is not None else None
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


class TestCdlDeclarativeSelfAwareness(TestCase):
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

    def _make_life(self, name: str = "cdl-decl-agent", *, clock=None) -> tuple[Life, Identity]:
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

    def _attach_fake_place(self, life: Life, place: _FakePlace, chat: str = "place-work") -> str:
        life.places[place.id] = place
        life.chats.ensure(chat, kind="place", title=place.id, place=place.id)
        return chat

    # 1. Instructions-only SKILL.md with `achieves` + `program` check -> single-step achieve_hole
    def test_01_declarative_skill_with_program_check_lifecycle(self):
        life, ident = self._make_life("decl-prog")
        work_dir = self.root / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        report_file = work_dir / "report.txt"
        place = _FakePlace("work", verbs={}, state={}, folder=work_dir)
        chat = self._attach_fake_place(life, place, chat="place-work")

        res = life.learning.learn_skill(
            chat,
            {
                "name": "write_report",
                "description": "Write verified report.txt",
                "body": "Step 1: gather data.\nStep 2: write report.txt with READY.",
                "achieves": "report.ready(report.txt)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    "p = pathlib.Path('report.txt')\n"
                    "if not p.exists() or 'READY' not in p.read_text(encoding='utf-8'):\n"
                    "    print('report.txt missing READY', file=sys.stderr)\n"
                    "    sys.exit(1)\n"
                    "print('report.txt verified')\n"
                ),
            },
        )
        self.assertEqual(res.get("learned"), "write_report", res)
        self.assertEqual(res.get("kind"), "behavior")

        wakes: list[tuple] = []
        life.wake = lambda c, why, **kw: wakes.append((c, why, kw))

        # Manual run returns instructions + opens single-step declarative_behavior hole without redundant wake.
        out = life.run_skill(chat, "write_report", {}, {}, {"manual": True})
        self.assertEqual(out["end"], "achieve_hole", out)
        self.assertEqual(out["status"], "achieve_hole")
        self.assertEqual(out["behavior"], "write_report")
        self.assertIn("gather data", out["instructions"])
        self.assertEqual(out["achieves"], "report.ready(report.txt)")
        self.assertEqual(out["step_kind"], "declarative_behavior")
        self.assertEqual(out["step_index"], 0)
        self.assertEqual(out["attempts"], 0)
        self.assertEqual(out["max_attempts"], 3)
        self.assertTrue(out.get("resume_hint"))
        hid = out["hole_id"]
        self.assertTrue(hid and hid.startswith("hole-"))
        self.assertEqual(wakes, [], "manual declarative behavior activation must not emit redundant skill.achieve_hole wake")

        # Must NOT have incremented skill stats or marked done immediately.
        srow0 = next(r for r in life.learning.skills() if r["name"] == "write_report")
        self.assertEqual(srow0.get("uses", 0), 0)
        self.assertEqual(srow0.get("checked", 0), 0)
        self.assertEqual(srow0.get("unachieved", 0), 0)

        # Persisted in active-holes.json & exposed in private state_snapshot.
        holes_on_disk = json.loads((ident.directory / "active-holes.json").read_text(encoding="utf-8"))
        self.assertIn(hid, holes_on_disk)
        self.assertEqual(holes_on_disk[hid]["step_kind"], "declarative_behavior")
        snap = life.state_snapshot(MAIN)
        self.assertEqual(snap["active_achieve_holes_count"], 1)
        self.assertEqual(snap["active_achieve_holes"][0]["step_kind"], "declarative_behavior")

        # Fail 3 times -> exhausts, zero demotion, emits skill.unachieved routed to skill_unachieved_model_step.
        a1 = life._run_skill_action(chat, {"name": "write_report", "op": "resume_hole", "args": {"hole_id": hid}})
        self.assertEqual(a1["end"], "unachieved")
        self.assertEqual(a1["status"], "achieve_hole")
        self.assertEqual(a1["step_kind"], "declarative_behavior")
        self.assertEqual(a1["step_index"], 0)
        self.assertEqual(a1["attempts"], 1)
        self.assertEqual(wakes, [])

        a2 = life._run_skill_action(chat, {"name": "write_report", "op": "resume_hole", "args": {"hole_id": hid}})
        self.assertEqual(a2["status"], "achieve_hole")
        self.assertEqual(a2["attempts"], 2)
        self.assertEqual(wakes, [])

        a3 = life._run_skill_action(chat, {"name": "write_report", "op": "resume_hole", "args": {"hole_id": hid}})
        self.assertEqual(a3["end"], "unachieved")
        self.assertEqual(a3["status"], "hole_exhausted")
        self.assertEqual(a3["step_kind"], "declarative_behavior")
        self.assertEqual(a3["step_index"], 0)
        self.assertEqual(a3["attempts"], 3)
        self.assertEqual(a3["max_attempts"], 3)

        # Truthful closure bookkeeping on exhaustion, with zero demotion.
        srow_ex = next(r for r in life.learning.skills() if r["name"] == "write_report")
        self.assertEqual(srow_ex.get("uses"), 1)
        self.assertEqual(srow_ex.get("checked"), 1)
        self.assertEqual(srow_ex.get("achieved"), 0)
        self.assertEqual(srow_ex.get("unachieved"), 1)
        self.assertEqual(srow_ex.get("achieve_rate"), 0.0)
        self.assertIsNotNone(srow_ex.get("last_used"))
        self.assertFalse(bool(srow_ex.get("demoted")))
        origin_ex = json.loads((ident.directory / "skills" / "write_report" / "origin.json").read_text(encoding="utf-8"))
        self.assertNotIn("demoted", origin_ex)
        self.assertEqual(origin_ex.get("uses"), 1)
        self.assertEqual(origin_ex.get("unachieved"), 1)
        self.assertIsNotNone(origin_ex.get("last_used"))

        # Routed to `skill_unachieved_model_step` with objective event fields & factual wake reason.
        self.assertEqual(len(wakes), 1)
        _wc, wake_why, wake_kw = wakes[0]
        self.assertEqual(wake_kw.get("node"), "skill_unachieved_model_step")
        evs = wake_kw.get("trigger_events") or []
        self.assertEqual(len(evs), 1)
        ev_data = evs[0]["data"]
        self.assertEqual(evs[0]["kind"], "skill.unachieved")
        self.assertEqual(ev_data["skill"], "write_report")
        self.assertEqual(ev_data["step_kind"], "declarative_behavior")
        self.assertEqual(ev_data["step_index"], 0)
        self.assertEqual(ev_data["attempts"], 3)
        self.assertEqual(ev_data["max_attempts"], 3)
        self.assertEqual(ev_data["hole_id"], hid)
        self.assertEqual(ev_data["reason"], "achieve_hole_exhausted")
        self.assertIn("declarative_behavior", wake_why)
        self.assertIn("3/3", wake_why)

        # Second run: satisfy real check -> closes cleanly & runs _evaluate_cdl_check EXACTLY ONCE (no double check!).
        out2 = life.run_skill(chat, "write_report", {}, {}, {"manual": True})
        hid2 = out2["hole_id"]
        report_file.write_text("STATUS: READY\n", encoding="utf-8")

        orig_eval = life._evaluate_cdl_check
        eval_calls = 0

        def _count_eval(*a, **kw):
            nonlocal eval_calls
            eval_calls += 1
            return orig_eval(*a, **kw)

        with mock.patch.object(life, "_evaluate_cdl_check", side_effect=_count_eval):
            done = life._run_skill_action(chat, {"name": "write_report", "op": "resume_hole", "args": {"hole_id": hid2}})

        self.assertEqual(eval_calls, 1, "declarative_behavior resume must not double-run cdl_check")
        self.assertEqual(done["end"], "done", done)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["behavior"], "write_report")
        self.assertEqual(done["skill"], "write_report")
        self.assertEqual(done["step_kind"], "declarative_behavior")
        self.assertEqual(done["hole_id"], hid2)
        self.assertEqual(done["achieves"], "report.ready(report.txt)")
        self.assertEqual(done["check_status"], "achieved")
        self.assertIn("report.txt verified", done["check_output"])
        self.assertEqual(done["attempts"], 1)
        self.assertEqual(done["max_attempts"], 3)
        self.assertNotIn(hid2, life._active_holes)

        exp = [r for r in life.experience.entries() if r.get("skill") == "write_report" and r.get("check_status") == "achieved"]
        self.assertTrue(exp)
        self.assertIs(exp[-1]["goal_verified"], True)
        self.assertEqual(classify_action_signal(exp[-1]), "goal_completion")

        # Positive closure updates truthful uses/achieved/checked/achieve_rate/last_used.
        srow_ok = next(r for r in life.learning.skills() if r["name"] == "write_report")
        self.assertEqual(srow_ok.get("uses"), 2)
        self.assertEqual(srow_ok.get("checked"), 2)
        self.assertEqual(srow_ok.get("achieved"), 1)
        self.assertEqual(srow_ok.get("unachieved"), 1)
        self.assertEqual(srow_ok.get("achieve_rate"), 0.5)
        self.assertIsNotNone(srow_ok.get("last_used"))

    # 2. Declarative SKILL.md with `observe` and `receipt` checks
    def test_02_declarative_skill_with_observe_and_receipt_checks(self):
        clk = _FakeClock(1_700_060_000.0)
        life, _ident = self._make_life("decl-obs-rcpt", clock=clk)
        place = _FakePlace(
            "ci_space",
            verbs={"read_status": {"effect": "read", "line": "Read CI status"}},
            state={"green": False},
        )
        chat = self._attach_fake_place(life, place, chat="place-ci")

        # (a) Observe check
        r_obs = life.learning.learn_skill(
            chat,
            {
                "name": "verify_green",
                "description": "Make CI green",
                "body": "Fix failing tests until CI is green.",
                "achieves": "ci.green(main)",
                "check": {"kind": "observe", "verb": "read_status", "expect": {"green": True}},
            },
        )
        self.assertEqual(r_obs.get("learned"), "verify_green", r_obs)
        h_obs = life.run_skill(chat, "verify_green", {}, {}, {"manual": True})
        self.assertEqual(h_obs["end"], "achieve_hole")
        self.assertEqual(h_obs["step_kind"], "declarative_behavior")
        hid_obs = h_obs["hole_id"]

        fail_obs = life._run_skill_action(chat, {"name": "verify_green", "op": "resume_hole", "args": {"hole_id": hid_obs}})
        self.assertEqual(fail_obs["end"], "unachieved")
        self.assertEqual(fail_obs["attempts"], 1)
        srow_obs_open = next(r for r in life.learning.skills() if r["name"] == "verify_green")
        self.assertEqual(srow_obs_open.get("uses", 0), 0)
        self.assertEqual(srow_obs_open.get("checked", 0), 0)

        place.state["green"] = True
        ok_obs = life._run_skill_action(chat, {"name": "verify_green", "op": "resume_hole", "args": {"hole_id": hid_obs}})
        self.assertEqual(ok_obs["end"], "done", ok_obs)
        self.assertEqual(ok_obs["step_kind"], "declarative_behavior")
        self.assertEqual(ok_obs["check_status"], "achieved")
        self.assertNotIn(hid_obs, life._active_holes)
        srow_obs_ok = next(r for r in life.learning.skills() if r["name"] == "verify_green")
        self.assertEqual(srow_obs_ok.get("uses"), 1)
        self.assertEqual(srow_obs_ok.get("checked"), 1)
        self.assertEqual(srow_obs_ok.get("achieved"), 1)
        self.assertEqual(srow_obs_ok.get("unachieved"), 0)
        self.assertEqual(srow_obs_ok.get("achieve_rate"), 1.0)
        self.assertIsNotNone(srow_obs_ok.get("last_used"))

        # (b) Receipt check: settle on matching event without re-registering a second pending check
        r_rcpt = life.learning.learn_skill(
            chat,
            {
                "name": "ship_release",
                "description": "Trigger release and wait for receipt",
                "body": "Push tag and wait for release.published event.",
                "achieves": "release.published($ver)",
                "check": {
                    "kind": "receipt",
                    "event": "release.published",
                    "match": {"ver": "$ver", "ok": True},
                    "deadline_seconds": 300,
                },
            },
        )
        self.assertEqual(r_rcpt.get("learned"), "ship_release", r_rcpt)

        h_r1 = life.run_skill(chat, "ship_release", {"ver": "1.2.3"}, {}, {"manual": True})
        self.assertEqual(h_r1["end"], "achieve_hole")
        self.assertEqual(h_r1["step_kind"], "declarative_behavior")
        self.assertEqual(h_r1["goal"], "release.published(1.2.3)")
        hid_r1 = h_r1["hole_id"]

        pend = life._run_skill_action(chat, {"name": "ship_release", "op": "resume_hole", "args": {"hole_id": hid_r1}})
        self.assertEqual(pend["end"], "done")
        self.assertEqual(pend["status"], "pending")
        self.assertEqual(pend["check_status"], "pending")
        self.assertEqual(pend["step_kind"], "declarative_behavior")
        self.assertEqual(pend["remaining_steps_count"], 0)
        self.assertEqual(len(life._pending_checks), 1)
        self.assertIs(life._pending_checks[0]["counts_in_skill_stats"], False)

        # Matching receipt arrives -> settles cleanly, zero leftover pending checks or active holes!
        clk.advance(30.0)
        life._event("ci_space", {"type": "release.published", "data": {"ver": "1.2.3", "ok": True}})
        self.assertEqual(len(life._pending_checks), 0)
        self.assertEqual(life.state_snapshot(MAIN)["active_achieve_holes_count"], 0)
        exp_r = [r for r in life.experience.entries() if r.get("skill") == "ship_release" and r.get("check_status") == "achieved"]
        self.assertTrue(exp_r)
        self.assertIs(exp_r[-1]["goal_verified"], True)
        srow_r_ok = next(r for r in life.learning.skills() if r["name"] == "ship_release")
        self.assertEqual(srow_r_ok.get("uses"), 1)
        self.assertEqual(srow_r_ok.get("checked"), 1)
        self.assertEqual(srow_r_ok.get("achieved"), 1)
        self.assertEqual(srow_r_ok.get("unachieved"), 0)
        self.assertEqual(srow_r_ok.get("achieve_rate"), 1.0)
        self.assertEqual(srow_r_ok.get("pending", 0), 0)
        self.assertIsNotNone(srow_r_ok.get("last_used"))

        # (c) Receipt check expiring on declarative_behavior hole carries objective hole fields & zero demotion:
        #     non-exhausted attempt 1/3 expiry leaves unachieved==0; exhausted 3/3 expiry records unachieved==1.
        wakes: list[tuple] = []
        life.wake = lambda c, why, **kw: wakes.append((c, why, kw))

        h_r2 = life.run_skill(chat, "ship_release", {"ver": "1.2.4"}, {}, {"manual": True})
        hid_r2 = h_r2["hole_id"]
        life._run_skill_action(chat, {"name": "ship_release", "op": "resume_hole", "args": {"hole_id": hid_r2}})
        clk.advance(301.0)
        life.reconcile_pending_checks()

        self.assertEqual(len(wakes), 1)
        ev_data = wakes[0][2]["trigger_events"][0]["data"]
        self.assertEqual(ev_data["reason"], "receipt_deadline_expired")
        self.assertEqual(ev_data["step_kind"], "declarative_behavior")
        self.assertEqual(ev_data["step_index"], 0)
        self.assertEqual(ev_data["attempts"], 1)
        self.assertEqual(ev_data["max_attempts"], 3)
        self.assertEqual(ev_data["hole_id"], hid_r2)
        srow_r = next(r for r in life.learning.skills() if r["name"] == "ship_release")
        self.assertEqual(srow_r.get("uses"), 1)
        self.assertEqual(srow_r.get("unachieved", 0), 0)
        self.assertEqual(srow_r.get("pending", 0), 0)

        # Attempts 2/3 (still open) and 3/3 (exhausted) expire -> records unachieved==1 once, no demotion.
        life._run_skill_action(chat, {"name": "ship_release", "op": "resume_hole", "args": {"hole_id": hid_r2}})
        clk.advance(301.0)
        life.reconcile_pending_checks()
        srow_r_2 = next(r for r in life.learning.skills() if r["name"] == "ship_release")
        self.assertEqual(srow_r_2.get("uses"), 1)
        self.assertEqual(srow_r_2.get("unachieved", 0), 0)

        life._run_skill_action(chat, {"name": "ship_release", "op": "resume_hole", "args": {"hole_id": hid_r2}})
        clk.advance(301.0)
        life.reconcile_pending_checks()
        srow_r_3 = next(r for r in life.learning.skills() if r["name"] == "ship_release")
        self.assertEqual(srow_r_3.get("uses"), 2)
        self.assertEqual(srow_r_3.get("checked"), 2)
        self.assertEqual(srow_r_3.get("achieved"), 1)
        self.assertEqual(srow_r_3.get("unachieved"), 1)
        self.assertEqual(srow_r_3.get("achieve_rate"), 0.5)
        self.assertEqual(srow_r_3.get("pending", 0), 0)
        origin_r = json.loads((_ident.directory / "skills" / "ship_release" / "origin.json").read_text(encoding="utf-8"))
        self.assertNotIn("demoted", origin_r)

    # 3. Declarative SKILL.md without `check` (or without `achieves`) stays 100% unchanged
    def test_03_declarative_skill_without_check_or_achieves_unchanged(self):
        life, _ident = self._make_life("decl-plain")
        life.learning.learn_skill(
            MAIN,
            {
                "name": "plain_guide",
                "description": "Plain behavior without achieves or check",
                "body": "Do A then B.",
            },
        )
        life.learning.learn_skill(
            MAIN,
            {
                "name": "achieves_only_guide",
                "description": "Declarative behavior with achieves but no check",
                "body": "Follow checklist.",
                "achieves": "notes.organized",
            },
        )

        out1 = life.run_skill(MAIN, "plain_guide", {}, {}, {"manual": True})
        self.assertEqual(out1["end"], "done")
        self.assertEqual(out1["behavior"], "plain_guide")
        self.assertNotIn("hole_id", out1)

        out2 = life.run_skill(MAIN, "achieves_only_guide", {}, {}, {"manual": True})
        self.assertEqual(out2["end"], "done")
        self.assertEqual(out2["behavior"], "achieves_only_guide")
        self.assertEqual(out2["achieves"], "notes.organized")
        self.assertNotIn("hole_id", out2)
        self.assertEqual(len(life._active_holes), 0)

    # 4. Hybrid achieve holes (checked & check-less) exhaust -> skill.unachieved -> skill_unachieved_model_step
    def test_04_hybrid_achieve_hole_checked_and_checkless_exhaustion(self):
        life, _ident = self._make_life("hybrid-exhaust")
        place = _FakePlace(
            "build_space",
            verbs={"read_build": {"effect": "read", "line": "Read build status"}},
            state={"built": False},
        )
        chat = self._attach_fake_place(life, place, chat="place-build")

        life.learning.learn_skill(
            chat,
            {
                "name": "checked_hybrid",
                "description": "Hybrid with checked achieve hole",
                "body": "Hybrid flow.",
                "achieves": "pkg.shipped",
                "steps": {
                    "sequential": [
                        {
                            "achieve": {
                                "goal": "pkg.built",
                                "check": {"kind": "observe", "verb": "read_build", "expect": {"built": True}},
                                "max_attempts": 2,
                            }
                        }
                    ]
                },
            },
        )
        life.learning.learn_skill(
            chat,
            {
                "name": "checkless_hybrid",
                "description": "Hybrid with check-less achieve hole",
                "body": "Checkless flow.",
                "steps": {
                    "sequential": [
                        {"achieve": {"goal": "workspace.clean", "max_attempts": 2}},
                    ]
                },
            },
        )

        wakes: list[tuple] = []
        life.wake = lambda c, why, **kw: wakes.append((c, why, kw))

        # (a) Checked achieve hole exhaustion
        h1 = life.run_skill(chat, "checked_hybrid", {}, {}, {"manual": True})
        self.assertEqual(h1["step_kind"], "achieve_hole")
        hid1 = h1["hole_id"]
        wakes.clear()

        life._run_skill_action(chat, {"name": "checked_hybrid", "op": "resume_hole", "args": {"hole_id": hid1}})
        self.assertEqual(wakes, [])
        ex1 = life._run_skill_action(chat, {"name": "checked_hybrid", "op": "resume_hole", "args": {"hole_id": hid1}})
        self.assertEqual(ex1["status"], "hole_exhausted")
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][2]["node"], "skill_unachieved_model_step")
        d1 = wakes[0][2]["trigger_events"][0]["data"]
        self.assertEqual(d1["step_kind"], "achieve_hole")
        self.assertEqual(d1["step_index"], 0)
        self.assertEqual(d1["attempts"], 2)
        self.assertEqual(d1["max_attempts"], 2)
        self.assertEqual(d1["hole_id"], hid1)
        self.assertEqual(d1["reason"], "achieve_hole_exhausted")

        # (b) Check-less achieve hole exhausting via fail-closed model_self_report
        wakes.clear()
        h2 = life.run_skill(chat, "checkless_hybrid", {}, {}, {"manual": True})
        hid2 = h2["hole_id"]
        wakes.clear()

        life._run_skill_action(
            chat,
            {
                "name": "checkless_hybrid",
                "op": "resume_hole",
                "args": {"hole_id": hid2},
                "evidence": {"signal_source": "model_self_report", "achieved": True},
            },
        )
        self.assertEqual(wakes, [])
        ex2 = life._run_skill_action(
            chat,
            {
                "name": "checkless_hybrid",
                "op": "resume_hole",
                "args": {"hole_id": hid2},
                "evidence": {"signal_source": "model_self_report", "achieved": True},
            },
        )
        self.assertEqual(ex2["status"], "hole_exhausted")
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][2]["node"], "skill_unachieved_model_step")
        d2 = wakes[0][2]["trigger_events"][0]["data"]
        self.assertEqual(d2["step_kind"], "achieve_hole")
        self.assertEqual(d2["step_index"], 0)
        self.assertEqual(d2["attempts"], 2)
        self.assertEqual(d2["max_attempts"], 2)
        self.assertEqual(d2["hole_id"], hid2)
        self.assertEqual(d2["reason"], "achieve_hole_exhausted")

        # (c) Check-less achieve hole exhausting via invalid observe evidence
        wakes.clear()
        h3 = life.run_skill(chat, "checkless_hybrid", {}, {}, {"manual": True})
        hid3 = h3["hole_id"]
        wakes.clear()

        # Invalid observe spec (missing verb -> ValueError in _normalize_cdl_check)
        life._run_skill_action(
            chat,
            {"name": "checkless_hybrid", "op": "resume_hole", "args": {"hole_id": hid3}, "evidence": {"observe": {"expect": {"ok": True}}}},
        )
        self.assertEqual(wakes, [])
        ex3 = life._run_skill_action(
            chat,
            {"name": "checkless_hybrid", "op": "resume_hole", "args": {"hole_id": hid3}, "evidence": {"observe": {"expect": {"ok": True}}}},
        )
        self.assertEqual(ex3["status"], "hole_exhausted")
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][2]["node"], "skill_unachieved_model_step")
        d3 = wakes[0][2]["trigger_events"][0]["data"]
        self.assertEqual(d3["step_kind"], "achieve_hole")
        self.assertEqual(d3["step_index"], 0)
        self.assertEqual(d3["attempts"], 2)
        self.assertEqual(d3["max_attempts"], 2)
        self.assertEqual(d3["hole_id"], hid3)
        self.assertEqual(d3["reason"], "achieve_hole_exhausted")

    # 5. Program skill failure -> step_kind="program", routes to skill_unachieved (NOT model_step) & demotes
    def test_05_program_skill_unachieved_routes_to_skill_unachieved_and_demotes(self):
        life, _ident = self._make_life("prog-route")
        res = life.learning.learn_skill(
            MAIN,
            {
                "name": "touch_artifact",
                "description": "Claims to create artifact.bin",
                "body": "Create artifact.bin.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "file.exists(artifact.bin)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    "if not pathlib.Path('artifact.bin').exists():\n"
                    "    print('artifact.bin missing', file=sys.stderr)\n"
                    "    sys.exit(1)\n"
                ),
            },
        )
        self.assertEqual(res.get("learned"), "touch_artifact", res)

        wakes: list[tuple] = []
        life.wake = lambda c, why, **kw: wakes.append((c, why, kw))

        for _ in range(3):
            out = life.run_skill(
                MAIN,
                "touch_artifact",
                {},
                {"kind": "folder.changed", "scope": "world"},
                {"node": "auto_touch", "path": ["root", "awake_own", "auto_touch"]},
            )
            self.assertEqual(out["end"], "unachieved")

        self.assertEqual(len(wakes), 3)
        for _c, _why, kw in wakes:
            self.assertEqual(kw.get("node"), "skill_unachieved")
            ev_data = kw["trigger_events"][0]["data"]
            self.assertEqual(ev_data["step_kind"], "program")
            self.assertEqual(ev_data["attempts"], 1)
            self.assertNotIn("hole_id", ev_data)

        entries = {e["name"]: e for e in life.learning.learner().entries() if e["section"] == "skills"}
        self.assertEqual(entries["touch_artifact"]["unachieved"], 3)
        self.assertTrue(entries["touch_artifact"]["demoted"])

    # 6. Default seed tree ordering, soft-seed upgrade path, & git deletion tombstone respect
    def test_06_seed_tree_and_soft_seed_upgrade_respects_tombstone(self):
        life, ident = self._make_life("seed-upgrade")

        # (a) Brand-new agent receives `skill_unachieved_model_step` BEFORE `skill_unachieved`.
        n_model = life.tree.node("skill_unachieved_model_step")
        n_catch = life.tree.node("skill_unachieved")
        self.assertIsNotNone(n_model)
        self.assertIsNotNone(n_catch)
        self.assertEqual(n_model["parent"], "awake_own")
        self.assertEqual(n_model["invariant"], "soft")
        self.assertLess(float(n_model["order"]), float(n_catch["order"]))
        self.assertEqual(
            n_model["when"],
            {
                "event": "skill.unachieved",
                "match": {
                    "step_kind": ["achieve_hole", "declarative_behavior"],
                    "reason": "achieve_hole_exhausted",
                },
            },
        )

        # (b) Explicit agent deletion creates a git tombstone -> restart MUST NOT re-insert it.
        rem = life.tree.evolve(op="remove", name="skill_unachieved_model_step", authority="own")
        self.assertTrue(rem.get("removed") == "skill_unachieved_model_step" or rem.get("ok"), rem)
        self.assertIsNone(life.tree.node("skill_unachieved_model_step"))
        life.close()

        life_after_del, _ = self._make_life("seed-upgrade")
        self.assertIsNone(
            life_after_del.tree.node("skill_unachieved_model_step"),
            "soft-seed upgrade must respect git deletion tombstone",
        )
        life_after_del.close()

        # (c) Existing agent whose tree git history NEVER contained `skill_unachieved_model_step` gets auto-upgraded!
        legacy_life, legacy_ident = self._make_life("legacy-upgrade")
        legacy_tree_dir = legacy_ident.directory / "tree"
        # Simulate an older repo snapshot that never had `skill_unachieved_model_step` in git history.
        import shutil
        import stat
        from harness_agent.tree.tree_git import _run_git

        def _force_rm(func, path, _exc_info):
            try:
                os.chmod(path, stat.S_IWRITE)
            except OSError:
                pass
            func(path)

        legacy_life.close()
        (legacy_tree_dir / "nodes" / "skill_unachieved_model_step.json").unlink()
        shutil.rmtree(legacy_tree_dir / ".git", onerror=_force_rm)
        _run_git(legacy_tree_dir, "init", "-b", "main")
        _run_git(legacy_tree_dir, "config", "user.email", "test@example.com")
        _run_git(legacy_tree_dir, "config", "user.name", "Test")
        _run_git(legacy_tree_dir, "add", ".")
        _run_git(legacy_tree_dir, "commit", "-m", "legacy seed without skill_unachieved_model_step")

        upgraded_life, _ = self._make_life("legacy-upgrade")
        upgraded_node = upgraded_life.tree.node("skill_unachieved_model_step")
        self.assertIsNotNone(upgraded_node, "existing agent upgrading from legacy tree must receive skill_unachieved_model_step")
        self.assertEqual(upgraded_node["parent"], "awake_own")
        self.assertLess(float(upgraded_node["order"]), float(upgraded_life.tree.node("skill_unachieved")["order"]))

    # 7. Fresh default-seeded agent (no tree_outline in base_context) receives matched BT branch
    #    name & about on private wakes, distinguishing model-step vs program-step skill.unachieved
    #    prompts end-to-end, while L4 shared-room wakes never leak private BT branch metadata.
    def test_07_fresh_agent_wake_surfaces_matched_branch_and_isolates_shared_rooms(self):
        clk = _FakeClock(1_700_070_000.0)
        ident = Identity("fresh-wake-branch")
        ident.set_setting("daily_budget", 0.0)
        model = _RecordingChat(["ack-model-step", "ack-program-step", "ack-room-1", "ack-room-2"])
        life = Life(
            ident,
            model=lambda *_a, **_k: model,
            clock=clk,
            orient_on_start=False,
        )
        life.start()
        self._closers.append(life.close)

        # Explicitly verify brand-new agent's base_context does NOT inject tree_outline.
        base_ctx = life.tree.node("base_context")
        self.assertIsNotNone(base_ctx)
        providers = ((base_ctx.get("do") or {}).get("inject") or {}).get("providers") or []
        self.assertEqual(providers, ["places", "norms"])
        self.assertNotIn("tree_outline", providers)

        work_dir = self.root / "fresh_work"
        work_dir.mkdir(parents=True, exist_ok=True)
        place = FolderPlace(
            {"id": "fresh_work", "kind": "folder", "name": "fresh_work", "title": "fresh_work", "folder": str(work_dir), "proactive": "do"},
            lambda *_: None,
        )
        chat = self._attach_fake_place(life, place, chat="place-fresh-work")

        # (a) Exhausted declarative_behavior hole -> skill_unachieved_model_step wake delivered to model
        res_decl = life.learning.learn_skill(
            chat,
            {
                "name": "decl_report",
                "description": "Write verified report.txt",
                "body": "Create report.txt containing READY.",
                "achieves": "report.ready(report.txt)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    "if not pathlib.Path('report.txt').exists():\n"
                    "    print('report.txt missing', file=sys.stderr)\n"
                    "    sys.exit(1)\n"
                ),
            },
        )
        self.assertEqual(res_decl.get("learned"), "decl_report", res_decl)

        out_h = life.run_skill(chat, "decl_report", {}, {}, {"manual": True})
        self.assertEqual(out_h["end"], "achieve_hole")
        hid = out_h["hole_id"]
        for _ in range(3):
            life._run_skill_action(chat, {"name": "decl_report", "op": "resume_hole", "args": {"hole_id": hid}})

        call_model_step = _wait_for_recorded(model, 1)
        prompt_model_step = _last_user_prompt(call_model_step)
        self.assertIn("[Wake: new event (skill.unachieved)]", prompt_model_step)
        self.assertIn("[Matched branch: skill_unachieved_model_step — ", prompt_model_step)
        self.assertIn("stop without demoting, mutating the tree, or lowering the target", prompt_model_step)
        self.assertIn("report achieves, step, attempts, and last check failure", prompt_model_step)

        # (b) Program skill check failure -> skill_unachieved wake delivered to model (distinct prompt!)
        res_prog = life.learning.learn_skill(
            MAIN,
            {
                "name": "prog_artifact",
                "description": "Program skill that claims to create artifact.bin",
                "body": "Create artifact.bin.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "file.exists(artifact.bin)",
                "check": {"kind": "program", "script": "check.py"},
                "check_code": (
                    "import pathlib, sys\n"
                    "if not pathlib.Path('artifact.bin').exists():\n"
                    "    print('artifact.bin missing', file=sys.stderr)\n"
                    "    sys.exit(1)\n"
                ),
            },
        )
        self.assertEqual(res_prog.get("learned"), "prog_artifact", res_prog)

        out_p = life.run_skill(
            MAIN,
            "prog_artifact",
            {},
            {"kind": "folder.changed", "scope": "world"},
            {"node": "auto_prog", "path": ["root", "awake_own", "auto_prog"]},
        )
        self.assertEqual(out_p["end"], "unachieved")

        call_prog_step = _wait_for_recorded(model, 2)
        prompt_prog_step = _last_user_prompt(call_prog_step)
        self.assertIn("[Wake: new event (skill.unachieved)]", prompt_prog_step)
        self.assertIn("[Matched branch: skill_unachieved — ", prompt_prog_step)
        self.assertIn("replan or repair", prompt_prog_step)
        self.assertNotIn("skill_unachieved_model_step", prompt_prog_step)
        self.assertNotEqual(prompt_model_step, prompt_prog_step)

        # (c) L4 shared-room isolation: private BT matched branch metadata NEVER leaks into shared rooms.
        commons = CommonsSpace(self.root / "commons-wake-iso")
        commons.start()
        self._closers.append(commons.close)
        life.attach_commons(commons)
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.levels[room_chat] = "other"

        # Route a real shared-room event through Life._answer -> Life.wake -> Life._run -> Session.wake
        room_ev = {
            "seq": 1,
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "thing": "room:lounge",
            "others": True,
            "time": clk.advance(5.0),
            "data": {"room": "lounge", "text": "@fresh-wake-branch hello", "mentioned": True, "sender": "peer"},
        }
        life.waiting[room_chat] = [room_ev]
        life._answer(
            room_chat,
            {
                "node": "private_room_wake_rule",
                "about": "SECRET_PRIVATE_BT_GUIDANCE_MUST_NOT_LEAK",
                "answer": {"wake": {"whose": "own", "mode": "wake"}},
                "path": ["root", "awake_own", "private_room_wake_rule"],
            },
            room_ev,
        )
        call_room = _wait_for_recorded(model, 3)
        prompt_room = _last_user_prompt(call_room)
        self.assertNotIn("[Matched branch:", prompt_room)
        self.assertNotIn("private_room_wake_rule", prompt_room)
        self.assertNotIn("SECRET_PRIVATE_BT_GUIDANCE_MUST_NOT_LEAK", prompt_room)

        # Defense-in-depth: even direct Session.wake() in a shared room refuses to emit matched_node/about.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and life.current.get(room_chat) is not None:
            time.sleep(0.02)
        sess_room = life._session(room_chat)
        sess_room.wake(
            ["commons.message"],
            [room_ev],
            extra_context={
                "matched_node": "direct_secret_node",
                "matched_about": "DIRECT_SECRET_ABOUT",
            },
        )
        call_room_direct = _wait_for_recorded(model, 4)
        prompt_room_direct = _last_user_prompt(call_room_direct)
        self.assertNotIn("[Matched branch:", prompt_room_direct)
        self.assertNotIn("direct_secret_node", prompt_room_direct)
        self.assertNotIn("DIRECT_SECRET_ABOUT", prompt_room_direct)

    # 8. Separate factual bookkeeping from demotion/0-LLM-promotion guards for declarative behaviors
    def test_08_declarative_stats_separated_from_demotion_and_zero_llm_promotion(self):
        from harness_agent.tree.reactions import is_executable_skill_row

        clk = _FakeClock(1_700_080_000.0)
        life, ident = self._make_life("decl-stats-sep", clock=clk)
        place = _FakePlace(
            "ops_space",
            verbs={
                "read_ready": {"effect": "read", "line": "Read readiness"},
                "read_flaky": {"effect": "read", "line": "Read flaky state"},
                "read_sub": {"effect": "read", "line": "Read sub-step state"},
            },
            state={"ready": False, "flaky_ok": False, "sub_ok": False},
        )
        chat = self._attach_fake_place(life, place, chat="place-ops")
        wakes: list[tuple] = []
        life.wake = lambda c, why, **kw: wakes.append((c, why, kw))

        # (a) Positive declarative closure updates uses/last_used/achieved/checked/achieve_rate/evidence,
        #     ranks in find_skills_achieving(..., executable_only=False), while default executable_only=True
        #     continues excluding instructions-only skills for 0-LLM auto-fill.
        r1 = life.learning.learn_skill(
            chat,
            {
                "name": "decl_deploy_a",
                "description": "Declarative deploy checklist A",
                "body": "Follow steps to make service ready.",
                "achieves": "service.ready(api)",
                "check": {"kind": "observe", "verb": "read_ready", "expect": {"ready": True}},
            },
        )
        self.assertEqual(r1.get("learned"), "decl_deploy_a", r1)
        r2 = life.learning.learn_skill(
            chat,
            {
                "name": "decl_deploy_b",
                "description": "Declarative deploy checklist B",
                "body": "Alternative steps to make service ready.",
                "achieves": "service.ready(api)",
                "check": {"kind": "observe", "verb": "read_ready", "expect": {"ready": True}},
            },
        )
        self.assertEqual(r2.get("learned"), "decl_deploy_b", r2)

        # Close decl_deploy_a twice positively (achieve_rate=1.0, uses=2)
        place.state["ready"] = True
        for _ in range(2):
            clk.advance(10.0)
            h = life.run_skill(chat, "decl_deploy_a", {}, {}, {"manual": True})
            res = life._run_skill_action(chat, {"name": "decl_deploy_a", "op": "resume_hole", "args": {"hole_id": h["hole_id"]}})
            self.assertEqual(res["end"], "done")

        # Close decl_deploy_b once positively (achieve_rate=1.0, uses=1)
        clk.advance(10.0)
        hb = life.run_skill(chat, "decl_deploy_b", {}, {}, {"manual": True})
        res_b = life._run_skill_action(chat, {"name": "decl_deploy_b", "op": "resume_hole", "args": {"hole_id": hb["hole_id"]}})
        self.assertEqual(res_b["end"], "done")

        row_a = next(r for r in life.learning.skills() if r["name"] == "decl_deploy_a")
        self.assertEqual(row_a["uses"], 2)
        self.assertEqual(row_a["achieved"], 2)
        self.assertEqual(row_a["checked"], 2)
        self.assertEqual(row_a["unachieved"], 0)
        self.assertEqual(row_a["achieve_rate"], 1.0)
        self.assertEqual(row_a["evidence"], "effective")
        self.assertIsNotNone(row_a.get("last_used"))
        self.assertEqual(row_a["last_used"], row_a["source"]["last_used"])

        # Default executable_only=True excludes instructions-only skills (0-LLM auto-fill guard).
        self.assertEqual(life.learning.find_skills_achieving("service.ready(api)"), [])
        # executable_only=False returns declarative skills ranked by achieve_rate then uses.
        decl_matches = life.learning.find_skills_achieving("service.ready(api)", executable_only=False)
        self.assertEqual([r["name"] for r in decl_matches], ["decl_deploy_a", "decl_deploy_b"])

        # (b) Repeated exhausted declarative failures (4 consecutive exhaustions, exceeding DEMOTE_USES=3
        #     and < DEMOTE_RATE=0.25) record truthful stats WITHOUT demotion, WITHOUT writing `demoted`
        #     to origin.json, and WITHOUT mutating the Behavior Tree.
        r_flaky = life.learning.learn_skill(
            chat,
            {
                "name": "decl_flaky",
                "description": "Declarative checklist that repeatedly fails check",
                "body": "Attempt flaky remediation.",
                "achieves": "flaky.fixed(main)",
                "check": {"kind": "observe", "verb": "read_flaky", "expect": {"flaky_ok": True}},
            },
        )
        self.assertEqual(r_flaky.get("learned"), "decl_flaky", r_flaky)
        from harness_agent.tree.tree_git import _run_git

        tree_head_before = _run_git(ident.directory / "tree", "rev-parse", "HEAD").stdout.strip()
        tree_struct_before = [
            (n["name"], n.get("enabled", True), n.get("parent"), n.get("order"), n.get("when"), n.get("do"))
            for n in life.tree.data["nodes"]
        ]
        place.state["flaky_ok"] = False

        for _ in range(4):
            clk.advance(5.0)
            hf = life.run_skill(chat, "decl_flaky", {}, {}, {"manual": True})
            hid_f = hf["hole_id"]
            for _attempt in range(3):
                out_f = life._run_skill_action(chat, {"name": "decl_flaky", "op": "resume_hole", "args": {"hole_id": hid_f}})
            self.assertEqual(out_f["status"], "hole_exhausted")

        row_f = next(r for r in life.learning.skills() if r["name"] == "decl_flaky")
        self.assertEqual(row_f["uses"], 4)
        self.assertEqual(row_f["checked"], 4)
        self.assertEqual(row_f["achieved"], 0)
        self.assertEqual(row_f["unachieved"], 4)
        self.assertEqual(row_f["achieve_rate"], 0.0)
        self.assertIsNotNone(row_f.get("last_used"))
        self.assertFalse(bool(row_f.get("demoted")))
        origin_f = json.loads((ident.directory / "skills" / "decl_flaky" / "origin.json").read_text(encoding="utf-8"))
        self.assertNotIn("demoted", origin_f)
        self.assertEqual(_run_git(ident.directory / "tree", "rev-parse", "HEAD").stdout.strip(), tree_head_before)
        tree_struct_after = [
            (n["name"], n.get("enabled", True), n.get("parent"), n.get("order"), n.get("when"), n.get("do"))
            for n in life.tree.data["nodes"]
        ]
        self.assertEqual(tree_struct_after, tree_struct_before)

        # Also verify Learner-level `allow_demote=False` guard directly on a provisional own_test program skill.
        r_prog = life.learning.learn_skill(
            chat,
            {
                "name": "guarded_prog",
                "description": "Executable skill testing allow_demote=False",
                "body": "Run guarded_prog.",
                "code": "def main(event=None, **kw):\n    return {'ok': True}\n",
                "test": "assert main()['ok'] is True\n",
                "achieves": "guarded.done",
                "check": {"kind": "observe", "verb": "read_flaky", "expect": {"flaky_ok": True}},
            },
        )
        self.assertEqual(r_prog.get("learned"), "guarded_prog", r_prog)
        for _ in range(4):
            life.learning.record_skill_use(
                "guarded_prog",
                False,
                reason="simulated unachieved",
                check_status="unachieved",
                has_check=True,
                allow_demote=False,
            )
        prog_entry = next(e for e in life.learning.learner().entries() if e["name"] == "guarded_prog")
        self.assertEqual(prog_entry["uses"], 4)
        self.assertEqual(prog_entry["checked"], 4)
        self.assertEqual(prog_entry["unachieved"], 4)
        self.assertFalse(prog_entry["demoted"])
        self.assertFalse(prog_entry["waiting"])
        # And settle_pending_check(..., allow_demote=False) also preserves no-demotion.
        life.learning.record_skill_use("guarded_prog", True, check_status="pending", has_check=True, allow_demote=False)
        settled_guard = life.learning.settle_pending_check("guarded_prog", "unachieved", allow_demote=False)
        self.assertTrue(settled_guard.get("ok"), settled_guard)
        self.assertFalse(settled_guard.get("demoted"))
        self.assertEqual(settled_guard.get("unachieved"), 5)

        # (c) Even after reaching evidence="effective" with achieve_rate=1.0, an instructions-only
        #     declarative skill is STILL blocked from zero-LLM BT `do: {"skill": ...}` reflex promotion.
        self.assertFalse(is_executable_skill_row(row_a))
        skills_map = {r["name"]: r for r in life.learning.skills()}
        with self.assertRaises(ValueError) as ctx_err:
            life.tree.evolve(
                op="add",
                name="auto_decl_deploy_a",
                kind="leaf",
                parent="paced_own",
                when={"event": "folder.changed"},
                do={"skill": "decl_deploy_a"},
                about="attempt forbidden 0-LLM promotion of declarative behavior",
                authority="own",
                skills=skills_map,
            )
        self.assertIn("instruction-only", str(ctx_err.exception).lower())
        self.assertIsNone(life.tree.node("auto_decl_deploy_a"))

        # (d) Exhausting an intermediate `achieve_hole` sub-step inside a hybrid parent skill
        #     does NOT corrupt parent skill stats (`uses==0, checked==0`).
        r_hyb = life.learning.learn_skill(
            chat,
            {
                "name": "hybrid_parent_clean",
                "description": "Hybrid skill with intermediate achieve hole",
                "body": "Hybrid parent.",
                "achieves": "parent.done",
                "steps": {
                    "sequential": [
                        {
                            "achieve": {
                                "goal": "sub.ready",
                                "check": {"kind": "observe", "verb": "read_sub", "expect": {"sub_ok": True}},
                                "max_attempts": 2,
                            }
                        }
                    ]
                },
            },
        )
        self.assertEqual(r_hyb.get("learned"), "hybrid_parent_clean", r_hyb)
        hh = life.run_skill(chat, "hybrid_parent_clean", {}, {}, {"manual": True})
        self.assertEqual(hh["step_kind"], "achieve_hole")
        for _ in range(2):
            ex_h = life._run_skill_action(chat, {"name": "hybrid_parent_clean", "op": "resume_hole", "args": {"hole_id": hh["hole_id"]}})
        self.assertEqual(ex_h["status"], "hole_exhausted")
        row_hyb = next(r for r in life.learning.skills() if r["name"] == "hybrid_parent_clean")
        self.assertEqual(row_hyb.get("uses", 0), 0)
        self.assertEqual(row_hyb.get("checked", 0), 0)
        self.assertEqual(row_hyb.get("unachieved", 0), 0)


if __name__ == "__main__":
    import unittest

    unittest.main()
