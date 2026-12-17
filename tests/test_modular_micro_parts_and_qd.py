"""Regression & contract tests for:
1. Cut 1: Action-boundary situated context preservation (`_wrap_life_tool`, `_make_action_guard`,
   `BTHookServer`) and daily/workspace BT context isolation facts (`chat_place_kind`,
   `chat_is_workspace`, `chat_is_daily`).
2. Cut 2: Pluggable event-subscribed MicroPart bus (`PartBus`) and 4 core parts
   (`SocialRestraintPart`, `FocusHysteresisPart`, `CuriosityCarryoverPart`, `EvidencePoisePart`)
   plus `Life` integration and L4 shared-room state redaction.
3. Cut 3: Real-log MAP-Elites Quality-Diversity shadow evolution in `MaintenanceEngine.run_evolve_tree`
   preserving I1 (on-disk anchors), I2 (hard-node immunity), I3/G3 (transport_receipt exclusion),
   I4/G2 (shadow-only staging, no self-promotion), and I6 (rollback).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.request

from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.tree.micro_parts import (
    CuriosityCarryoverPart,
    EvidencePoisePart,
    FocusHysteresisPart,
    PartBus,
    PartEvent,
    SocialRestraintPart,
)
from harness_agent.tree.qd_replay import replay_real_events_qd


class _FakeFolderPlace:
    def __init__(self, pid: str, folder: str):
        self.id = pid
        self.kind = "folder"
        self.online = True
        self.row = {"id": pid, "kind": "folder", "title": pid, "folder": folder}

    def vocabulary(self):
        return {"verbs": {}}


class ModularMicroPartsAndQDTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="harness_micro_qd_")
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name},
        )
        self.env.start()
        self.now = [1_750_000_000.0]

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _make_life(self) -> Life:
        ident = Identity("default")
        return Life(ident, model=lambda: object(), clock=lambda: self.now[0])

    # ── Cut 1: Action-boundary situated context & daily/workspace isolation ──

    def test_cut1_wrap_life_tool_and_action_guard_preserve_situated_context(self):
        life = self._make_life()
        try:
            life.levels[MAIN] = "owner"
            added = life.tree_evolve(MAIN, {
                "op": "add",
                "name": "ctx_on_remember_and_bash",
                "parent": "context_assembly",
                "when": {"action": ["remember", "bash"]},
                "do": {"inject": {"text": "verify ground truth before committing"}},
                "about": "inject action-boundary discipline on remember/bash",
            })
            self.assertIn("added", added, added)

            sess = life._session(MAIN)
            life_tools = sess._life_tools()
            self.assertIn("remember", life_tools)

            # Previously `_wrap_life_tool` discarded `_assembled`; now `situated_context` is attached.
            res = life_tools["remember"](key="test_fact", text="python 3.7+ dicts preserve order", scope="global")
            self.assertIsInstance(res, dict)
            self.assertIn("situated_context", res)
            self.assertIn("verify ground truth before committing", res["situated_context"])
            self.assertIn("ctx_on_remember_and_bash", res.get("context_nodes") or ())

            # Fresh turn dedup set so `_make_action_guard` evaluates cleanly for `bash`
            sess._turn_injected_nodes.clear()
            guard = sess._make_action_guard()
            allow_res = guard("bash", {"command": "pytest"})
            self.assertIsInstance(allow_res, dict)
            self.assertEqual(allow_res.get("end"), "allow")
            self.assertIn("verify ground truth before committing", allow_res.get("situated_context") or ())

            # Tool with no matching BT inject still returns None (zero noise / full backward compat)
            self.assertIsNone(guard("read_file", {"path": "README.md"}))
        finally:
            life.close()

    def test_cut1_bt_hook_forwards_situated_context_on_allow(self):
        from harness_external_agents.bt_hook import BTHookServer

        srv = BTHookServer(
            action_guard=lambda tool, args: {
                "end": "allow",
                "situated_context": ["check locked invariants before editing"],
            }
            if tool == "Bash"
            else None
        )
        try:
            req = urllib.request.Request(
                srv.check_url,
                data=json.dumps({"tool": "Bash", "input": {"command": "git status"}, "vendor": "claude"}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {srv.token}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body.get("allow"))
            self.assertEqual(body.get("situated_context"), ["check locked invariants before editing"])
        finally:
            srv.close()

    def test_cut1_daily_vs_workspace_facts_isolate_work_rules_from_daily_chat(self):
        life = self._make_life()
        try:
            life.levels[MAIN] = "owner"
            ws_dir = self.root / "repo"
            ws_dir.mkdir()
            life.places["my-repo"] = _FakeFolderPlace("my-repo", str(ws_dir))
            ws_chat = "chat-workspace"
            life.chats.ensure(ws_chat, kind="place", title="my-repo", place="my-repo")
            life.levels[ws_chat] = "owner"

            # Mount a work-only engineering handbook guarded by `chat_is_workspace == True`
            r_work = life.tree_evolve(MAIN, {
                "op": "add",
                "name": "work_only_handbook",
                "parent": "context_assembly",
                "when": {
                    "all": [
                        {"fact": "chat_others", "is": False},
                        {"fact": "chat_is_workspace", "is": True},
                        {"action": "respond"},
                    ]
                },
                "do": {"inject": {"text": "WORK HANDBOOK: run CI before PR"}},
                "about": "mount work handbook only in folder workspace chats",
            })
            self.assertIn("added", r_work, r_work)

            # Mount a lightweight daily-only note guarded by `chat_is_daily == True`
            r_daily = life.tree_evolve(MAIN, {
                "op": "add",
                "name": "daily_only_rhythm",
                "parent": "context_assembly",
                "when": {
                    "all": [
                        {"fact": "chat_others", "is": False},
                        {"fact": "chat_is_daily", "is": True},
                        {"action": "respond"},
                    ]
                },
                "do": {"inject": {"text": "DAILY MODE: keep tone unhurried"}},
                "about": "mount daily rhythm only in non-workspace private chats",
            })
            self.assertIn("added", r_daily, r_daily)

            # Daily main chat MUST NOT receive WORK HANDBOOK, MUST receive DAILY MODE
            daily_ctx = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"})
            self.assertNotIn("WORK HANDBOOK: run CI before PR", daily_ctx["texts"])
            self.assertIn("DAILY MODE: keep tone unhurried", daily_ctx["texts"])

            # Workspace chat MUST receive WORK HANDBOOK, MUST NOT receive DAILY MODE
            ws_ctx = life.assemble_context(ws_chat, {"name": "respond", "verb": "respond"})
            self.assertIn("WORK HANDBOOK: run CI before PR", ws_ctx["texts"])
            self.assertNotIn("DAILY MODE: keep tone unhurried", ws_ctx["texts"])
        finally:
            life.close()

    # ── Cut 2: Pluggable MicroPart bus and 4 core orthogonal parts ──

    def test_cut2_micro_part_bus_hotplug_persistence_and_four_parts(self):
        bus = PartBus(parts=[
            SocialRestraintPart(params={"cooldown_seconds": 1800.0, "max_daily_unsolicited": 2}),
            FocusHysteresisPart(params={"hysteresis_margin": 0.30, "max_hold_seconds": 1200.0}),
            CuriosityCarryoverPart(params={"min_age_seconds": 600.0, "max_revisits": 2}),
            EvidencePoisePart(),
        ])
        bb: dict = {}
        t0 = 1_750_000_000.0

        # 1. SocialRestraintPart: allows first unsolicited speak, vetoes second inside cooldown,
        # NEVER vetoes direct owner messages.
        r1 = bus.dispatch(PartEvent("before_unsolicited_speak", now=t0, place="commons"), bb)
        self.assertFalse(r1.vetoed)
        bus.dispatch(PartEvent("after_speak", now=t0, place="commons", data={"unsolicited": True}), bb)

        r2 = bus.dispatch(PartEvent("before_unsolicited_speak", now=t0 + 300.0, place="commons"), bb)
        self.assertTrue(r2.vetoed)
        self.assertIn("quiet_trace_or_silence", r2.preferred_actions)

        r_owner = bus.dispatch(
            PartEvent("before_unsolicited_speak", now=t0 + 310.0, place="commons", data={"direct_owner": True}),
            bb,
        )
        self.assertFalse(r_owner.vetoed)

        # After cooldown expires, second unsolicited allowed; third hits max_daily_unsolicited=2
        r3 = bus.dispatch(PartEvent("before_unsolicited_speak", now=t0 + 2000.0, place="commons"), bb)
        self.assertFalse(r3.vetoed)
        bus.dispatch(PartEvent("after_speak", now=t0 + 2000.0, place="commons", data={"unsolicited": True}), bb)
        r4 = bus.dispatch(PartEvent("before_unsolicited_speak", now=t0 + 4500.0, place="commons"), bb)
        self.assertTrue(r4.vetoed)

        # 2. FocusHysteresisPart: blocks low-salience interrupt, yields to owner or high-salience
        bus.dispatch(PartEvent("focus.start", now=t0, data={"topic": "sketching", "salience": 0.50}), bb)
        i_low = bus.dispatch(PartEvent("before_interrupt", now=t0 + 100.0, data={"salience": 0.65}), bb)
        self.assertTrue(i_low.vetoed)
        self.assertIn("continue_focus", i_low.preferred_actions)
        i_owner = bus.dispatch(PartEvent("before_interrupt", now=t0 + 120.0, data={"salience": 0.20, "from_owner": True}), bb)
        self.assertFalse(i_owner.vetoed)
        i_high = bus.dispatch(PartEvent("before_interrupt", now=t0 + 140.0, data={"salience": 0.90}), bb)
        self.assertFalse(i_high.vetoed)

        # 3. CuriosityCarryoverPart: persists note, stays quiet while work pending or too fresh,
        # resurfaces organically on quiet idle tick.
        bus.dispatch(
            PartEvent("curiosity.note", now=t0, data={"id": "shenmue-1", "topic": "NPC schedules", "note": "check Shenmue daily loops"}),
            bb,
        )
        self.assertEqual(
            bus.dispatch(PartEvent("idle.tick", now=t0 + 100.0, data={"has_pending_work": False}), bb).context_cards,
            [],
        )
        self.assertEqual(
            bus.dispatch(PartEvent("idle.tick", now=t0 + 900.0, data={"has_pending_work": True}), bb).context_cards,
            [],
        )
        idle_res = bus.dispatch(PartEvent("idle.tick", now=t0 + 900.0, data={"has_pending_work": False, "energy": 0.8}), bb)
        self.assertEqual(len(idle_res.context_cards), 1)
        self.assertIn("NPC schedules", idle_res.context_cards[0])

        # 4. EvidencePoisePart: injects objective verified facts on challenge
        poise_res = bus.dispatch(
            PartEvent(
                "before_reply_challenge",
                now=t0 + 1000.0,
                data={"challenge_detected": True, "verified_facts": ["Python 3.7+ guarantees dict insertion order"]},
            ),
            bb,
        )
        self.assertEqual(poise_res.context_cards, ["Verified fact: Python 3.7+ guarantees dict insertion order"])

        # 5. Hot-unplug & JSON persistence round-trip
        cfg_path = self.root / "micro-parts.json"
        bus.set_enabled("social_restraint", False)
        bus.save(cfg_path)
        reloaded = PartBus.load(cfg_path)
        self.assertFalse(reloaded.get("social_restraint").enabled)
        self.assertTrue(reloaded.unplug("evidence_poise"))
        self.assertIsNone(reloaded.get("evidence_poise"))

    def test_cut2_life_micro_parts_private_visible_and_shared_redacted(self):
        life = self._make_life()
        try:
            life.levels[MAIN] = "owner"
            priv_state = life.state_snapshot(MAIN)
            self.assertIn("micro_parts", priv_state)
            names = {p["name"] for p in priv_state["micro_parts"]}
            self.assertEqual(names, {"social_restraint", "focus_hysteresis", "curiosity_carryover", "evidence_poise"})

            # Dispatch directly through Life helper
            res = life.dispatch_micro_part(
                "before_reply_challenge",
                chat=MAIN,
                data={"challenge_detected": True, "verified_facts": ["fact A"]},
            )
            self.assertEqual(res.context_cards, ["Verified fact: fact A"])

            # Shared room state MUST NOT expose private micro_parts configuration (L4 privacy wall)
            room_chat = "place-commons-room-lounge"
            life.chats.ensure(room_chat, kind="place", title="Commons #lounge", place="commons", thing="room:lounge")
            life.levels[room_chat] = "own"
            shared_state = life.state_snapshot(room_chat)
            self.assertNotIn("micro_parts", shared_state)
        finally:
            life.close()

    # ── Cut 3: Real-log MAP-Elites shadow evolution in MaintenanceEngine ──

    def test_cut3_run_evolve_tree_qd_replay_stages_anchored_shadow_candidates_and_rolls_back(self):
        life = self._make_life()
        try:
            life.levels[MAIN] = "owner"
            # 1. Fewer than 6 substantive rows -> cleanly stays at `evaluated_no_candidates`
            life.experience.append(
                chat=MAIN, place="main", trust="private_owner",
                speaker="owner", speaker_role="owner", text="hi there",
            )
            small_res = life.maintenance.run_evolve_tree(MAIN)
            self.assertEqual(small_res["status"], "evaluated_no_candidates")
            self.assertEqual(small_res["staged"], [])

            # 2. Transport-receipt-only burst MUST NEVER stage candidates (I3 / G3)
            for i in range(8):
                life.experience.record_self_action(
                    chat=MAIN,
                    place="commons",
                    trust="private_owner",
                    trigger=f"commons.send({i})",
                    outcome="queued_receipt",
                    queued_receipt=True,
                )
            rcpt_res = life.maintenance.run_evolve_tree(MAIN)
            self.assertEqual(rcpt_res["status"], "evaluated_no_candidates")
            self.assertEqual(rcpt_res["staged"], [])

            # 3. Populate >= 8 real mixed substantive events on disk (owner, challenge, idle, noise, peer)
            mixed_events = [
                ("owner", "owner", "今晚好累，聊聊日常吧"),
                ("self", "self", "ambient peer sketch on board"),
                ("self", "self", "another unsolicited thought"),
                ("host", "system", "folder.changed routine build log"),
                ("self", "self", "quiet evening idle feed note"),
                ("owner", "owner", "你上次明明说 dict 无序怎么又改口了"),
                ("self", "self", "peer artifact comment candidate"),
                ("self", "self", "sunday afternoon idle reading note"),
                ("self", "self", "unsolicited chatter check"),
            ]
            seqs = []
            for speaker, role, text in mixed_events:
                self.now[0] += 900.0
                row = life.experience.append(
                    chat=MAIN, place="main", trust="private_owner",
                    speaker=speaker, speaker_role=role, text=text,
                    timestamp=self.now[0],
                )
                seqs.append(int(row["seq"]))

            # Run `run_evolve_tree` with `candidates=None` (real automatic path!)
            evo = life.maintenance.run_evolve_tree(MAIN)
            self.assertTrue(evo["ok"], evo)
            self.assertEqual(evo["status"], "staged_shadow", evo)
            self.assertIn("qd_replay", evo)
            self.assertGreaterEqual(evo["qd_replay"]["archive_size"], 1)
            staged = evo["staged"]
            self.assertGreaterEqual(len(staged), 1)
            self.assertLessEqual(len(staged), 3)

            # Verify every staged candidate respects I1, I4/G2, and carries QD metadata
            for rec in staged:
                self.assertEqual(rec["stage"], "shadow")
                self.assertFalse(rec["has_external_signal"])  # requires_owner_confirmation=True
                self.assertTrue(set(rec["source_event_seqs"]).issubset(set(seqs)))
                self.assertIn("qd_metadata", rec)
                self.assertIn("micro_parts_config", rec["qd_metadata"])
                # Tree itself was NOT mutated directly to active!
                self.assertIsNone(life.tree.node(rec["name"]))

            # Verify tamper-evident ConsolidationBatch rollback cleanly removes staged QD shadows
            batch_id = evo.get("batch_id")
            self.assertTrue(batch_id)
            rb = life.rollback_consolidation_batch(batch_id, authority="owner")
            self.assertTrue(rb.get("ok"), rb)
            st_after = life.maintenance._read_state_unlocked()
            staged_ids = {r["id"] for r in staged}
            remaining_ids = {c.get("id") for c in st_after.get("shadow_candidates") or ()}
            self.assertTrue(staged_ids.isdisjoint(remaining_ids))
        finally:
            life.close()

    def test_cut3_qd_replay_standalone_determinism_and_viability(self):
        rows = [
            {"seq": i + 1, "ts": 1_750_000_000.0 + i * 600.0, "place": "main", "chat": MAIN,
             "speaker_role": "owner" if i % 4 == 0 else "self",
             "kind": "idle" if i % 4 == 1 else ("noise" if i % 4 == 2 else "message"),
             "text": "你明明记错了" if i == 4 else f"event {i}"}
            for i in range(12)
        ]
        r1 = replay_real_events_qd(rows, seed=7, budget=80)
        r2 = replay_real_events_qd(rows, seed=7, budget=80)
        self.assertEqual(r1["candidates"], r2["candidates"])
        self.assertGreaterEqual(len(r1["candidates"]), 1)
        for c in r1["candidates"]:
            self.assertEqual(c["stage"], "shadow")
            self.assertTrue(c["requires_owner_confirmation"])


if __name__ == "__main__":
    unittest.main()
