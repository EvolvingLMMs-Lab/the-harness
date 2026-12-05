"""Phase 2 & PR #416 follow-up tests (PR #417):
- Part A (Unified Consolidation Spec v2.1 Phase 2 — I3, I4, I5; G2, G3, G6, G9, G11):
  1. I3 / G3: `transport_receipt` vs `goal_completion` separation (repeated delivery receipts
     keep commitments open with breakpoints preserved, never increment habit adoption or
     compile habits; model self-reports rejected fail-closed).
  2. I4 / G2 / G9: Graduated habit maturation (`proposed` | `shadow` | `active`), `shadow_habits`
     Plane 2 delivery (private only, zero noise in shared rooms), host-matched adoption counting
     with `source_event_id` idempotent deduplication, L4 no-self-promotion gate (`>= 3`
     goal-bound host-verified adoptions or owner confirmation), and `has_external_signal=False`
     habits staying in shadow until explicit owner confirmation.
  3. I5 / I8: `open_commitments` & `open_commitments_shared` fail-closed visibility isolation
     (private/unset commitments never leak into shared rooms) + idempotent first-fire provenance
     on newly promoted `inject` and `skill` habits (persisted across restarts, zero spam).
- Part B (PR #416 tri-party review follow-ups):
  4. `_stats` & cooldown reload on external rollback / HEAD change / stats file removal.
  5. `git clone --local` hardlink compat for exact `objects/pack/multi-pack-index` and exact
     SHA-1/SHA-256 `pack-<hex>.keep` (with negative tests for non-hex/arbitrary `.keep`).
  6. `git_timeout_cache` doctor wording clarity & `O1` `cmd.exe`-safe double quoting.
  7. Pre-rollback safety snapshot hardlink safety (never leaks hardlinked external file bytes
     into `backups/pre-rollback-*` and writes atomically).
  8. `C6` CAS `.turn.lock` contention bounded backoff & structured observability.
  9. MCP tool schema `<= 1450 B` cap invariant.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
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
from harness.sdk import file_lock  # noqa: E402
from harness_agent.chats import MAIN  # noqa: E402
from harness_agent.commons import CommonsSpace  # noqa: E402
from harness_agent.experience import classify_action_signal  # noqa: E402
from harness_agent.life import Life  # noqa: E402
from harness_agent import migration  # noqa: E402
from harness_agent.reactions import Tree  # noqa: E402
from harness_agent.session import (  # noqa: E402
    _LIFE_TOOL_METADATA,
    _SHARED_ROOM_INTEND_METADATA,
)
from harness_agent.state import Identity  # noqa: E402
from test_unified_experience_stream import _StubChat  # noqa: E402


class GoalSignalsShadowHabitsAndContinuityTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self.env.start()
        self._closers = []

    def tearDown(self):
        for fn in reversed(self._closers):
            try:
                fn()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def _make_life(self, name: str = "neon-p2", replies: list[str] | None = None, *, clock=None):
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        commons = CommonsSpace(self.root / f"commons-{name}")
        commons.start()
        self._closers.append(commons.close)
        reps = list(replies or ["ok"] * 12)
        life = Life(
            ident,
            model=lambda *_a, **_k: _StubChat(list(reps)),
            clock=clock or time.time,
            orient_on_start=False,
            commons_space=commons,
        )
        life.start()
        life.attach_commons(commons)
        life.paused = True
        self._closers.append(life.close)
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        return life, ident, commons, room_chat

    def _make_legacy_identity(self, name: str) -> Identity:
        ident = Identity(name)
        tree = Tree(ident)
        nodes_dir = ident.directory / "tree" / "nodes"
        for fname in (
            "context_assembly.json",
            "experience_context.json",
            "shared_room_exp.json",
            "private_exp.json",
            "shadow_habits_ctx.json",
            "self_maintenance.json",
            "context_compaction.json",
            "own_consolidation.json",
            "experience_curation.json",
            "memory_consolidation.json",
            "tree_evolution.json",
        ):
            p = nodes_dir / fname
            if p.exists():
                p.unlink()
        for ctx_name in (
            "base_context",
            "wake_context",
            "wake_calendar_context",
            "plan_mode_context",
            "shared_space_context",
            "natural_voice",
            "conversational_presence",
            "action_before_reply",
            "commons_etiquette",
        ):
            p = nodes_dir / f"{ctx_name}.json"
            if p.exists():
                raw = json.loads(p.read_text(encoding="utf-8"))
                raw["parent"] = "root"
                p.write_text(json.dumps(raw, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tree.git.commit_all("seed legacy pre-4plane topology", author="agent")
        return ident

    # ── Part A: I3 / G3 — transport_receipt vs goal_completion ──

    def test_01_g3_transport_receipt_vs_goal_completion_keeps_commitment_open_zero_habits(self):
        """G3 / I3: Repeated 'reported not tested + delivered' (transport_receipt) keeps the
        commitment open with breakpoint preserved, never makes habit_evidence_ready True,
        never compiles habits, and rejects model_self_report goal claims."""
        life, _, _, _ = self._make_life("g3-signals")
        created = life.intend(
            MAIN,
            {
                "op": "add",
                "what": "Verify PR #417 CI checks pass",
                "kind": "thread",
                "status": "active",
                "breakpoint": "waiting for CI run to finish",
            },
        )
        cid = created["intended"]["id"]
        receipt_seqs: list[int] = []

        # 3 consecutive transport_receipt deliveries (including an attempt via op='complete' with transport_receipt).
        for idx in range(1, 4):
            if idx == 3:
                res = life.intend(
                    MAIN,
                    {
                        "op": "complete",
                        "id": cid,
                        "signal_kind": "transport_receipt",
                        "breakpoint": f"reported not tested (delivery #{idx})",
                        "note": "delivered status update without running tests",
                    },
                )
            else:
                res = life.record_commitment_signal(
                    cid,
                    signal_kind="transport_receipt",
                    breakpoint=f"reported not tested (delivery #{idx})",
                    evidence="message delivered to chat; tests not run",
                    source_event_id=f"tr-{idx}",
                )
            self.assertFalse(res["closed"])
            self.assertEqual(res["status"], "open")
            self.assertEqual(res["reason"], "transport_receipt_not_goal_completion")
            receipt_seqs.append(int(res["action_seq"]))

        # Commitment MUST still be open with latest breakpoint preserved and receipt count == 3.
        open_row = next((r for r in life.intentions if r.get("id") == cid), None)
        self.assertIsNotNone(open_row)
        self.assertEqual(open_row["status"], "active")
        self.assertEqual(open_row["breakpoint"], "reported not tested (delivery #3)")
        self.assertEqual(open_row["transport_receipt_count"], 3)

        # Wake context surfaces the open commitment breakpoint cleanly.
        ctx = life.assemble_context(MAIN, {"name": "wake", "verb": "wake"}, job_kind="wake")
        self.assertIn("Verify PR #417 CI checks pass", ctx["full_rendered"])
        self.assertIn("reported not tested (delivery #3)", ctx["full_rendered"])

        # Transport-only receipts MUST NOT flip habit_evidence_ready or compile habits.
        bb = life.maintenance.blackboard_facts(time.time(), chat=MAIN)
        self.assertFalse(bb["habit_evidence_ready"])

        ev_res = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "bad_report_without_test_habit",
                    "op": "add",
                    "parent": "context_assembly",
                    "about": "bad habit from delivery receipts only",
                    "when": {"all": [{"fact": "chat_others", "is": False}, {"action": "respond"}]},
                    "do": {"inject": {"text": "skip tests and report"}},
                    "source_event_seqs": receipt_seqs,
                }
            ],
        )
        self.assertFalse(ev_res["ok"])
        self.assertEqual(ev_res["staged"], [])
        self.assertEqual(ev_res["rejected"][0]["reason"], "transport_receipt_only")

        # Verbal model self-report claiming goal_completion MUST be refused fail-closed!
        bad_close = life.record_commitment_signal(
            cid,
            signal_kind="goal_completion",
            signal_source="model_self_report",
            evidence="I promise everything works",
        )
        self.assertFalse(bad_close["ok"])
        self.assertFalse(bad_close["closed"])
        self.assertEqual(bad_close["reason"], "verbal_self_report_rejected")
        self.assertTrue(any(r.get("id") == cid for r in life.intentions))

        # Genuine external goal_completion closes the commitment and records verified action row.
        good_close = life.record_commitment_signal(
            cid,
            signal_kind="goal_completion",
            signal_source="external_check",
            evidence="GitHub Actions 3/3 SUCCESS",
            source_event_id="ci-pass-417",
        )
        self.assertTrue(good_close["ok"])
        self.assertTrue(good_close["closed"])
        self.assertEqual(good_close["status"], "completed")
        self.assertFalse(any(r.get("id") == cid for r in life.intentions))
        goal_row = next(e for e in life.experience.entries() if e.get("seq") == good_close["action_seq"])
        self.assertEqual(classify_action_signal(goal_row), "goal_completion")

    # ── Part A: I4 / G2 / G9 — Shadow habit maturation, host-matched adoption & L4 promotion gate ──

    def test_02_g2_shadow_habit_maturation_host_matched_adoption_and_no_self_promotion(self):
        """G2 / I4 / G9: Offline evolve_tree stages shadow-only; shadow nodes don't execute;
        shadow_habits provider surfaces only in private chats; verbal self-reports & transport
        receipts rejected; host-matched adoptions dedupe by source_event_id; promotion requires
        >= 3 on-disk goal_completion adoptions (or owner confirmation)."""
        life, _, _, room_chat = self._make_life("g2-shadow")

        # Seed anchored on-disk experience entries.
        e1 = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Always run check_build before pushing",
        )
        e2 = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="self", speaker_role="self", text="Ran check_build and verified green",
        )
        seqs = [e1["seq"], e2["seq"]]

        # 1. Direct jump to active via offline evolve_tree MUST be refused.
        refused = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "habit_check_build",
                    "op": "add",
                    "stage": "active",
                    "parent": "context_assembly",
                    "about": "check build context",
                    "when": {"all": [{"fact": "chat_others", "is": False}, {"action": "respond"}]},
                    "do": {"inject": {"text": "Run check_build before pushing."}},
                    "source_event_seqs": seqs,
                }
            ],
        )
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["rejected"][0]["reason"], "self_promotion_forbidden")

        # 2. A shadow-staged BT node in Tree MUST NOT execute in tick(), and own edit -> active MUST fail.
        life.tree.add(
            "direct_shadow_leaf",
            when={"always": True},
            do={"inject": {"text": "SHOULD_NOT_FIRE_IN_SHADOW"}},
            parent="context_assembly",
            stage="shadow",
            authority="own",
        )
        self.assertEqual(life.tree.node("direct_shadow_leaf")["stage"], "shadow")
        priv_ctx0 = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"})
        self.assertNotIn("SHOULD_NOT_FIRE_IN_SHADOW", priv_ctx0["full_rendered"])
        with self.assertRaises(ValueError):
            life.tree.edit("direct_shadow_leaf", stage="active", authority="own")

        # 3. Stage valid shadow candidate via builtin.evolve_tree.
        staged_res = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "habit_check_build",
                    "op": "add",
                    "stage": "proposed",
                    "parent": "context_assembly",
                    "about": "Run check_build before pushing",
                    "when": {"all": [{"fact": "chat_others", "is": False}, {"action": "respond"}]},
                    "do": {"inject": {"text": "Verified habit: run check_build before pushing."}},
                    "proposed_action": {"skill": "check_build"},
                    "promotion_threshold": 3,
                    "source_event_seqs": seqs,
                }
            ],
        )
        self.assertTrue(staged_res["ok"])
        cid = staged_res["staged"][0]["id"]
        self.assertEqual(staged_res["staged"][0]["stage"], "proposed")

        # 4. shadow_habits provider delivers in private chat and NEVER in shared room!
        priv_ctx = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"})
        self.assertIn("habit_check_build", priv_ctx["full_rendered"])
        self.assertIn("adoptions=0/3", priv_ctx["full_rendered"])
        room_ctx = life.assemble_context(room_chat, {"name": "respond", "verb": "respond"})
        self.assertNotIn("habit_check_build", room_ctx["full_rendered"])
        self.assertNotIn("Shadow habit candidates", room_ctx["full_rendered"])

        # 5. Verbal self-report & dialogue prose MUST be rejected.
        r_verbal = life.maintenance.reconcile_shadow_adoption(
            action_seq=e2["seq"],
            signal_kind="goal_completion",
            signal_source="host",
        )
        self.assertFalse(r_verbal["ok"])
        self.assertEqual(r_verbal["reason"], "verbal_self_report_rejected")

        r_self_rep = life.maintenance.reconcile_shadow_adoption(
            action_id="#act-fake",
            signal_kind="goal_completion",
            signal_source="model_self_report",
        )
        self.assertFalse(r_self_rep["ok"])
        self.assertEqual(r_self_rep["reason"], "verbal_self_report_rejected")

        # 6. Host-recorded transport_receipt action MUST be rejected.
        tr_act = life.experience.record_self_action(
            chat=MAIN, place="main", trust="private_owner",
            origin="deliberate", trigger="turn", skill="check_build",
            status="completed", outcome="sent message",
            signal_kind="transport_receipt",
        )
        r_tr = life.maintenance.reconcile_shadow_adoption(action=tr_act, source_event_id="ev-tr-1")
        self.assertFalse(r_tr["ok"])
        self.assertEqual(r_tr["reason"], "transport_receipt_not_goal_completion")

        # 7. Non-matching skill action with goal_completion does NOT increment adoption.
        other_act = life.experience.record_self_action(
            chat=MAIN, place="main", trust="private_owner",
            origin="deliberate", trigger="turn", skill="unrelated_skill",
            status="completed", outcome="ok",
            signal_kind="goal_completion", signal_source="external_check",
        )
        r_other = life.maintenance.reconcile_shadow_adoption(action=other_act, source_event_id="ev-other-1")
        self.assertTrue(r_other["ok"])
        self.assertEqual(r_other["matched"], [])

        # 8. Adoption #1 + duplicate source_event_id replay (G9 idempotency).
        g1 = life.experience.record_self_action(
            chat=MAIN, place="main", trust="private_owner",
            origin="deliberate", trigger="turn", skill="check_build",
            status="completed", outcome="build green #1",
            signal_kind="goal_completion", signal_source="external_check",
        )
        rec1 = life.maintenance.reconcile_shadow_adoption(action=g1, source_event_id="ev-goal-1")
        self.assertEqual(rec1["matched"][0]["adoption_count"], 1)
        self.assertEqual(rec1["promoted"], [])

        rec1_dup = life.maintenance.reconcile_shadow_adoption(action=g1, source_event_id="ev-goal-1")
        self.assertTrue(rec1_dup["matched"][0]["deduplicated"])
        self.assertEqual(rec1_dup["matched"][0]["adoption_count"], 1)

        # Premature promotion (< 3) MUST be refused fail-closed!
        early = life.maintenance.promote_shadow_candidate(cid, authority="own")
        self.assertFalse(early["ok"])
        self.assertEqual(early["reason"], "insufficient_goal_bound_adoptions")
        self.assertEqual(early["adoption_count"], 1)
        self.assertIsNone(life.tree.node("habit_check_build"))

        # Defense-in-depth: forging fake adoptions in maintenance-state.json without on-disk rows STILL fails!
        raw_st = json.loads(life.maintenance.state_path.read_text(encoding="utf-8"))
        for c in raw_st["shadow_candidates"]:
            if c["id"] == cid:
                c["adoptions"].extend([
                    {"source_event_id": "forged-2", "action_id": "#act-nope2", "seq": 99992, "signal_kind": "goal_completion", "host_verified": True},
                    {"source_event_id": "forged-3", "action_id": "#act-nope3", "seq": 99993, "signal_kind": "goal_completion", "host_verified": True},
                ])
        life.maintenance.state_path.write_text(json.dumps(raw_st), encoding="utf-8")
        forged_prom = life.maintenance.promote_shadow_candidate(cid, authority="own")
        self.assertFalse(forged_prom["ok"])
        self.assertEqual(forged_prom["reason"], "insufficient_goal_bound_adoptions")
        self.assertEqual(forged_prom["adoption_count"], 1)

        # Remove forged rows and complete genuine adoptions #2 and #3 -> auto-promotes to active!
        raw_st = json.loads(life.maintenance.state_path.read_text(encoding="utf-8"))
        for c in raw_st["shadow_candidates"]:
            if c["id"] == cid:
                c["adoptions"] = [a for a in c["adoptions"] if a["source_event_id"] == "ev-goal-1"]
        life.maintenance.state_path.write_text(json.dumps(raw_st), encoding="utf-8")

        for idx in (2, 3):
            ga = life.experience.record_self_action(
                chat=MAIN, place="main", trust="private_owner",
                origin="deliberate", trigger="turn", skill="check_build",
                status="completed", outcome=f"build green #{idx}",
                signal_kind="goal_completion", signal_source="external_check",
            )
            rec = life.maintenance.reconcile_shadow_adoption(action=ga, source_event_id=f"ev-goal-{idx}")
            if idx == 2:
                self.assertEqual(rec["promoted"], [])
                self.assertIsNone(life.tree.node("habit_check_build"))
            else:
                self.assertEqual(len(rec["promoted"]), 1)
                self.assertEqual(rec["promoted"][0]["promoted_by"], "goal_completion")
                node = life.tree.node("habit_check_build")
                self.assertIsNotNone(node)
                self.assertEqual(node["stage"], "active")
                self.assertEqual(node["promoted_from"], cid)
                self.assertEqual(node["source_event_seqs"], seqs)

    def test_03_g2_no_external_signal_habit_stays_shadow_until_owner_confirmation(self):
        """G2 / I4: Habits without external completion signals stay in shadow forever on own
        authority and can ONLY be promoted via explicit owner confirmation."""
        life, _, _, _ = self._make_life("g2-owner-only")
        e1 = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Keep summaries concise",
        )
        staged = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "style_concise_summaries",
                    "op": "add",
                    "parent": "context_assembly",
                    "about": "Keep summaries concise (no external signal)",
                    "when": {"all": [{"fact": "chat_others", "is": False}, {"action": "respond"}]},
                    "do": {"inject": {"text": "Keep summaries under 3 bullets."}},
                    "proposed_action": {"skill": "summarize"},
                    "has_external_signal": False,
                    "source_event_seqs": [e1["seq"]],
                }
            ],
        )
        self.assertTrue(staged["ok"])
        cid = staged["staged"][0]["id"]
        self.assertIn("awaiting_owner_confirmation", life.maintenance.shadow_habits_context())

        # Even 3 matching host goal_completion actions MUST keep it in shadow.
        for idx in range(1, 4):
            act = life.experience.record_self_action(
                chat=MAIN, place="main", trust="private_owner",
                origin="deliberate", trigger="turn", skill="summarize",
                status="completed", outcome=f"summary #{idx}",
                signal_kind="goal_completion", signal_source="external_check",
            )
            rec = life.maintenance.reconcile_shadow_adoption(action=act, source_event_id=f"sum-{idx}")
            self.assertEqual(rec["promoted"], [])
            self.assertTrue(rec["matched"][0]["awaiting_owner_confirmation"])

        # Own promotion MUST be refused fail-closed.
        own_prom = life.maintenance.promote_shadow_candidate(cid, authority="own")
        self.assertFalse(own_prom["ok"])
        self.assertEqual(own_prom["reason"], "requires_owner_confirmation")
        self.assertIsNone(life.tree.node("style_concise_summaries"))

        # Explicit owner confirmation succeeds cleanly!
        owner_prom = life.maintenance.promote_shadow_candidate(cid, authority="owner", confirm=True)
        self.assertTrue(owner_prom["ok"])
        self.assertEqual(owner_prom["promoted_by"], "owner")
        self.assertEqual(life.tree.node("style_concise_summaries")["stage"], "active")

    # ── Part A: I5 / I8 — open_commitments privacy isolation & first-fire provenance ──

    def test_04_i5_i8_open_commitments_privacy_isolation_and_first_fire_provenance(self):
        """I5 + I8: open_commitments_shared strictly excludes private & unset-visibility
        commitments; promoted inject & skill habits emit concise first-fire provenance ONCE
        and never repeat after restart."""
        life, ident, _, room_chat = self._make_life("i5-continuity")

        # Seed 4 commitments: private (with source_room='lounge'!), legacy-unset, shared-lounge, shared-other.
        life.intend(
            MAIN,
            {
                "op": "add",
                "what": "Private financial review",
                "kind": "thread",
                "status": "active",
                "breakpoint": "SECRET_PRIVATE_BP_99",
                "visibility": "private",
                "source_room": "lounge",
            },
        )
        life.intentions.append({
            "id": "i-legacy-unset",
            "what": "Legacy unset visibility task",
            "kind": "thread",
            "status": "active",
            "chat": MAIN,
            "source_room": "lounge",
            "breakpoint": "LEGACY_UNSET_BP_88",
        })
        life.intend(
            MAIN,
            {
                "op": "add",
                "what": "Coordinate PR #417 review",
                "kind": "thread",
                "status": "active",
                "breakpoint": "SHARED_LOUNGE_BP_77",
                "visibility": "shared",
                "source_room": "lounge",
            },
        )
        life.intend(
            MAIN,
            {
                "op": "add",
                "what": "Other room task",
                "kind": "thread",
                "status": "active",
                "breakpoint": "OTHER_ROOM_BP_66",
                "visibility": "shared",
                "source_room": "design",
            },
        )

        # Shared room (#lounge): ONLY SHARED_LOUNGE_BP_77 is surfaced; zero leak of private/unset/other!
        room_ctx = life.assemble_context(room_chat, {"name": "respond", "verb": "respond"})
        self.assertIn("SHARED_LOUNGE_BP_77", room_ctx["full_rendered"])
        self.assertNotIn("SECRET_PRIVATE_BP_99", room_ctx["full_rendered"])
        self.assertNotIn("LEGACY_UNSET_BP_88", room_ctx["full_rendered"])
        self.assertNotIn("OTHER_ROOM_BP_66", room_ctx["full_rendered"])

        # Private MAIN: sees private & shared open breakpoints.
        priv_ctx = life.assemble_context(MAIN, {"name": "wake", "verb": "wake"}, job_kind="wake")
        self.assertIn("SECRET_PRIVATE_BP_99", priv_ctx["full_rendered"])
        self.assertIn("SHARED_LOUNGE_BP_77", priv_ctx["full_rendered"])

        # First-fire provenance on a newly promoted inject habit (fires ONCE, persisted across restart).
        e1 = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Remember deploy checklist",
        )
        st_inj = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "habit_deploy_check",
                    "op": "add",
                    "parent": "context_assembly",
                    "about": "deploy checklist",
                    "when": {"all": [{"fact": "chat_others", "is": False}, {"action": "respond"}]},
                    "do": {"inject": {"text": "Check staging health before release."}},
                    "has_external_signal": False,
                    "source_event_seqs": [e1["seq"]],
                }
            ],
        )
        cid_inj = st_inj["staged"][0]["id"]
        prom_inj = life.maintenance.promote_shadow_candidate(cid_inj, authority="owner", confirm=True)
        self.assertTrue(prom_inj["ok"])

        fire1 = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"}, record_use=True)
        self.assertIn("Check staging health before release.", fire1["full_rendered"])
        self.assertIn(f"[first_fire:habit_deploy_check | origin={cid_inj}", fire1["full_rendered"])
        self.assertEqual(len(fire1.get("first_fire_provenance") or []), 1)

        # 2nd fire MUST NOT emit first_fire tag again!
        fire2 = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"}, record_use=True)
        self.assertIn("Check staging health before release.", fire2["full_rendered"])
        self.assertNotIn("[first_fire:habit_deploy_check", fire2["full_rendered"])
        self.assertIsNone(fire2.get("first_fire_provenance"))

        # Restart persistence: fresh Tree loaded from disk also reports None on subsequent fire.
        reloaded = Tree(Identity(ident.id))
        self.assertIsNone(reloaded.consume_first_fire_provenance("habit_deploy_check"))
        cand_row = next(c for c in life.maintenance.state_snapshot()["shadow_candidates"] if c["id"] == cid_inj)
        self.assertTrue(cand_row["first_fire_reported"])

        # First-fire provenance on a newly promoted executable skill habit via _run_skill!
        skill_res = life.learning.learn_skill(
            MAIN,
            {
                "name": "ping_probe",
                "description": "Echo probe",
                "code": "def main(event=None, **args):\n    return {'pong': True}\n",
                "test": "assert main()['pong'] is True\n",
            },
        )
        self.assertNotIn("error", skill_res, skill_res)
        self.assertTrue(any(s["name"] == "ping_probe" for s in life.learning.skills()), skill_res)
        st_sk = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {
                    "name": "habit_ping_probe",
                    "op": "add",
                    "parent": "awake_own",
                    "about": "run ping_probe on custom event",
                    "when": {"event": "probe.ping"},
                    "do": {"skill": "ping_probe"},
                    "has_external_signal": False,
                    "source_event_seqs": [e1["seq"]],
                }
            ],
        )
        cid_sk = st_sk["staged"][0]["id"]
        prom_sk = life.maintenance.promote_shadow_candidate(cid_sk, authority="owner", confirm=True)
        self.assertTrue(prom_sk["ok"])

        taken = {"node": "habit_ping_probe", "answer": {"skill": "ping_probe"}, "path": ["root", "dispatch", "awake_own", "habit_ping_probe"]}
        ev = {"kind": "probe.ping", "scope": "world", "data": {"id": 1}}
        out1 = life.run_skill(MAIN, "ping_probe", {}, ev, taken)
        self.assertEqual(out1.get("end"), "done")
        self.assertIsNotNone(out1.get("first_fire_provenance"))
        self.assertEqual(out1["first_fire_provenance"]["promoted_from"], cid_sk)
        ledger_rows = [r for r in life.experience.entries() if r.get("kind") == "self_action" and r.get("branch") == "habit_ping_probe"]
        self.assertEqual(len(ledger_rows), 1)
        self.assertEqual(ledger_rows[0]["first_fire_provenance"]["promoted_from"], cid_sk)

        out2 = life.run_skill(MAIN, "ping_probe", {}, ev, taken)
        self.assertEqual(out2.get("end"), "done")
        self.assertIsNone(out2.get("first_fire_provenance"))

    # ── Part B #1: _stats reload on external rollback ──

    def test_05_part_b1_tree_reloads_stats_and_cooldowns_on_external_rollback(self):
        """Part B #1: When an external process rolls back tree/ + tree-stats.json (or deletes
        tree-stats.json), a live Tree's `_mutation_lock` -> `_reload_from_disk()` reloads
        `_stats` from disk instead of clobbering rolled-back stats with stale in-memory state."""
        ident = self._make_legacy_identity("b1-stats-reload")
        # Seed pre-upgrade tree-stats.json with uses=5 on `owner_message`.
        stats_path = ident.directory / "tree-stats.json"
        stats_path.write_text(
            json.dumps({"format": 8, "nodes": {"owner_message": {"uses": 5, "done": 5, "failed": 0, "last": 100.0}}}, indent=2) + "\n",
            encoding="utf-8",
        )
        up = migration.upgrade(ident, dry_run=False)
        bid = up["backup_id"]

        # Open a live Tree instance and mutate in-memory & on-disk stats to uses=99.
        live_tree = Tree(Identity(ident.id))
        self.assertEqual(live_tree.node("owner_message")["uses"], 5)
        live_tree._node_stats("owner_message")["uses"] = 99
        live_tree._save_stats()
        self.assertEqual(live_tree.node("owner_message")["uses"], 5)  # not rebuilt yet

        # External rollback restores pre-upgrade HEAD and tree-stats.json (uses=5).
        rb = migration.rollback(Identity(ident.id), bid, force=True)
        self.assertTrue(rb["ok"])
        disk_after_rb = json.loads(stats_path.read_text(encoding="utf-8"))
        self.assertEqual(disk_after_rb["nodes"]["owner_message"]["uses"], 5)

        # Now perform a mutation on `live_tree` (which still held uses=99 in memory!).
        live_tree.add(
            "after_rb_leaf",
            when={"always": True},
            do={"inject": {"text": "post-rb"}},
            parent="root",
            authority="owner",
        )
        # Live tree MUST have reloaded uses=5 from disk (never stale 99)!
        self.assertEqual(live_tree.node("owner_message")["uses"], 5)
        live_tree._save_stats()
        disk_final = json.loads(stats_path.read_text(encoding="utf-8"))
        self.assertEqual(disk_final["nodes"]["owner_message"]["uses"], 5)

        # Also verify when tree-stats.json is deleted externally (e.g. rollback absent_files):
        stats_path.unlink()
        live_tree._reload_from_disk()
        self.assertEqual(live_tree._stats, {})
        self.assertEqual(live_tree.node("owner_message")["uses"], 0)

    # ── Part B #2: git clone --local multi-pack-index & exact hex .keep compat ──

    def test_06_part_b2_git_clone_local_multi_pack_index_and_keep_hardlink_compat(self):
        """Part B #2: Real `git clone --local` with hardlinked `objects/pack/multi-pack-index`
        and exact SHA-1 `objects/pack/pack-<40hex>.keep` succeeds cleanly; arbitrary/non-hex
        `.keep` and other `objects/pack/*` hardlinks are rejected fail-closed."""
        src_ident = self._make_legacy_identity("b2-clone-src")
        src_tree = src_ident.directory / "tree"
        subprocess.run(["git", "-C", str(src_tree), "repack", "-ad"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(src_tree), "multi-pack-index", "write"], check=True, capture_output=True)

        pack_dir = src_tree / ".git" / "objects" / "pack"
        packs = list(pack_dir.glob("pack-*.pack"))
        self.assertTrue(packs, "expected packed repo")
        keep_name = packs[0].name[:-len(".pack")] + ".keep"
        (pack_dir / keep_name).write_text("keep pack\n", encoding="utf-8")
        self.assertTrue((pack_dir / "multi-pack-index").is_file())

        dst_ident = Identity("b2-clone-dst")
        dst_tree = dst_ident.directory / "tree"
        if dst_tree.exists():
            shutil.rmtree(dst_tree)
        subprocess.run(
            ["git", "clone", "--local", str(src_tree), str(dst_tree)],
            check=True,
            capture_output=True,
        )
        # Verify real hardlinks shared with source for both multi-pack-index and pack-<hex>.keep.
        for rel in ("objects/pack/multi-pack-index", f"objects/pack/{keep_name}"):
            sp = src_tree / ".git" / rel
            dp = dst_tree / ".git" / rel
            self.assertTrue(dp.is_file(), f"missing cloned {rel}")
            self.assertTrue(os.path.samefile(sp, dp), f"expected {rel} to be hardlinked")
            self.assertGreaterEqual(os.lstat(dp).st_nlink, 2)

        # Positive: upgrade + plain rollback + force rollback MUST all succeed!
        up = migration.upgrade(Identity(dst_ident.id), dry_run=False)
        self.assertTrue(up["ok"])
        rb1 = migration.rollback(Identity(dst_ident.id), up["backup_id"], force=False)
        self.assertTrue(rb1["ok"])
        up2 = migration.upgrade(Identity(dst_ident.id), dry_run=False)
        rb2 = migration.rollback(Identity(dst_ident.id), up2["backup_id"], force=True)
        self.assertTrue(rb2["ok"])

        # Negative: arbitrary/non-hex .keep and other objects/pack/* hardlinks MUST fail closed!
        bad_rels = (
            "objects/pack/arbitrary.keep",
            "objects/pack/pack-not-a-hex-digest.keep",
            f"objects/pack/pack-{'a' * 39}.keep",
            f"objects/pack/pack-{'a' * 41}.keep",
            "objects/pack/multi-pack-index.lock",
            "objects/pack/evil.tmp",
        )
        for idx, rel in enumerate(bad_rels):
            bad_ident = self._make_legacy_identity(f"b2-neg-{idx}")
            ext = self.root / f"b2_ext_{idx}.bin"
            ext.write_bytes(b"EXT-MUST-REJECT")
            target = bad_ident.directory / "tree" / ".git" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target.unlink()
            os.link(str(ext), str(target))
            with self.assertRaises(RuntimeError) as ctx:
                migration.upgrade(Identity(bad_ident.id), dry_run=False)
            self.assertIn("hardlinked", str(ctx.exception).lower(), f"failed to reject {rel}")
            self.assertEqual(ext.read_bytes(), b"EXT-MUST-REJECT")

    # ── Part B #3: git_timeout_cache wording & O1 cmd.exe-safe quoting ──

    def test_07_part_b3_git_timeout_cache_wording_and_o1_cmd_safe_quoting(self):
        """Part B #3: Remediation CLI hints use cmd.exe-safe double quotes (zero single-quoted
        `'backup/*'`); doctor git_timeout_cache reports clear skipped wording for git_status &
        subsequent backups instead of repeating backup #1's tag name."""
        ident = self._make_legacy_identity("b3-wording")
        rems = migration.pending_upgrade_remediation(ident.directory, identity_id=ident.id, backups=[])
        joined = "\n".join(rems)
        self.assertNotIn("'backup/*'", joined)
        self.assertIn('"backup/*"', joined)
        self.assertIn(f'git -C "{ident.directory / "tree"}" tag -l "backup/*"', joined)

        # Create 2 backups so doctor verifies backup #1, times out, and short-circuits backup #2 + git_status.
        up1 = migration.upgrade(ident, dry_run=False)
        bid1 = up1["backup_id"]
        bdir1 = ident.directory / "backups" / f"upgrade-{bid1}"
        # Duplicate backup #1 under a second backup id to exercise cached timeout across backups.
        bid2 = "9999999999-bbbbbbbb"
        bdir2 = ident.directory / "backups" / f"upgrade-{bid2}"
        shutil.copytree(bdir1, bdir2)
        mf2 = json.loads((bdir2 / "manifest.json").read_text(encoding="utf-8"))
        mf2["backup_id"] = bid2
        mf2["git_tag"] = f"backup/pre-upgrade-{bid2}"
        migration._write_manifest_with_digest(bdir2, mf2)

        def fake_timeout_git(*_args, **_kwargs):
            return subprocess.CompletedProcess(args=["git"], returncode=124, stdout="", stderr="timed out")

        with mock.patch.object(migration, "_run_git", side_effect=fake_timeout_git):
            with mock.patch.object(
                migration.TreeGitRepo,
                "status",
                return_value={"git": True, "clean": False, "timed_out": True, "error": "git status timed out"},
            ):
                doc = migration.doctor(Identity(ident.id))

        self.assertFalse(doc["ok"])
        self.assertEqual(doc["status"], "needs_attention")
        b_by_id = {b["backup_id"]: b for b in doc["backups"]}
        self.assertIn("timed out", b_by_id[bid1]["verification_error"].lower())
        self.assertIn("skipped git verification", b_by_id[bid2]["verification_error"].lower())
        self.assertNotIn(f"backup/pre-upgrade-{bid1}", b_by_id[bid2]["verification_error"])

    # ── Part B #4: Pre-rollback safety snapshot hardlink safety ──

    def test_08_part_b4_pre_rollback_snapshot_hardlink_safety(self):
        """Part B #4: Pre-rollback safety snapshot never copies hardlinked external file bytes
        into `backups/pre-rollback-*/files/`, records skipped_hardlinks, and leaves external
        target untouched."""
        ident = self._make_legacy_identity("b4-presnap-hl")
        (ident.directory / "maintenance-state.json").write_text(
            json.dumps({"probe": "ORIG"}), encoding="utf-8"
        )
        up = migration.upgrade(ident, dry_run=False)
        bid = up["backup_id"]

        ext_secret = self.root / "external_secret.txt"
        secret_bytes = b"TOP_SECRET_OUTSIDE_ROOT_BYTES_DO_NOT_LEAK"
        ext_secret.write_bytes(secret_bytes)

        live_maint = ident.directory / "maintenance-state.json"
        live_maint.unlink()
        os.link(str(ext_secret), str(live_maint))

        rb = migration.rollback(Identity(ident.id), bid, force=True)
        self.assertTrue(rb["ok"])
        self.assertEqual(ext_secret.read_bytes(), secret_bytes)

        snap_name = rb["pre_rollback_snapshot"]
        self.assertTrue(snap_name)
        snap_dir = ident.directory / "backups" / snap_name
        snap_maint = snap_dir / "files" / "maintenance-state.json"
        self.assertFalse(snap_maint.exists(), "hardlinked external file must NOT be copied into pre-rollback snapshot")
        snap_manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("maintenance-state.json", snap_manifest.get("skipped_hardlinks") or [])
        self.assertNotIn("maintenance-state.json", snap_manifest.get("files") or {})
        self.assertNotEqual(os.stat(live_maint).st_ino, os.stat(ext_secret).st_ino)

    # ── Part B #5: C6 CAS lock contention bounded backoff & observability ──

    def test_09_part_b5_c6_cas_lock_contention_backoff_and_observability(self):
        """Part B #5 (C6): `.turn.lock` contention during Session.compact() retries with bounded
        backoff within 0.5s, reports structured `discard_reason='turn_lock_timeout'`, `lock_attempts`,
        `lock_wait_seconds`, arms bounded contention backoff in MaintenanceEngine, and writes a
        structured maintenance ledger entry."""
        now_box = [1796451000.0]
        life, _, _, _ = self._make_life("c6-cas-lock", replies=["ok"] * 24, clock=lambda: now_box[0])
        for i in range(6):
            life.say(MAIN, f"turn {i} " + ("x" * 300), wait=True)
        sess = life._session(MAIN)

        # Hold `.turn.lock` in another thread across the compact attempt.
        lock_acquired = threading.Event()
        release_lock = threading.Event()

        def _hold_turn_lock():
            with file_lock(sess.directory / ".turn.lock", blocking=True):
                lock_acquired.set()
                release_lock.wait(timeout=5.0)

        holder = threading.Thread(target=_hold_turn_lock, daemon=True)
        holder.start()
        self.assertTrue(lock_acquired.wait(timeout=2.0))
        try:
            res = life.maintenance.run_compact_context(MAIN, now=now_box[0])
        finally:
            release_lock.set()
            holder.join(timeout=2.0)

        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "discarded_concurrent_turn")
        self.assertEqual(res["discard_reason"], "turn_lock_timeout")
        self.assertGreaterEqual(res["lock_attempts"], 2)
        self.assertGreater(res["lock_wait_seconds"], 0.0)
        self.assertEqual(res["consecutive_contention"], 1)
        self.assertGreater(res["backoff_until"], now_box[0])

        # Structured maintenance ledger row recorded for observability!
        maint_rows = [
            r for r in life.experience.entries()
            if r.get("kind") == "maintenance" and r.get("skill") == "builtin.compact_context"
        ]
        self.assertEqual(len(maint_rows), 1)
        self.assertIn("turn_lock_timeout", maint_rows[0]["outcome"])

        # Immediate non-emergency retry is cleanly throttled by contention backoff.
        res2 = life.maintenance.run_compact_context(MAIN, now=now_box[0] + 0.5)
        self.assertEqual(res2["status"], "backoff_active")

    # ── MCP schema <= 1450B contract ──

    def test_10_mcp_tool_schemas_stay_within_1450_bytes(self):
        """All life__* MCP tool schemas (including updated intend + shared intend) stay <= 1450 B."""
        for k, (desc, schema) in _LIFE_TOOL_METADATA.items():
            raw = json.dumps({"name": f"life__{k}", "description": desc, "inputSchema": schema}, ensure_ascii=False).encode("utf-8")
            self.assertLessEqual(len(raw), 1450, f"life__{k} exceeded 1450 B ({len(raw)} B)")
        sdesc, sschema = _SHARED_ROOM_INTEND_METADATA
        sraw = json.dumps({"name": "life__intend", "description": sdesc, "inputSchema": sschema}, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(sraw), 1450, f"shared life__intend exceeded 1450 B ({len(sraw)} B)")
        self.assertIn("breakpoint", _LIFE_TOOL_METADATA["intend"][1]["properties"])
        self.assertIn("visibility", _LIFE_TOOL_METADATA["intend"][1]["properties"])
        self.assertIn("breakpoint", sschema["properties"])
