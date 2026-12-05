"""Phase 1 tests for Four-Plane Behavior Tree, 4 Orthogonal Builtin Maintenance Skills,
L4 Same-Tick Arbitration & Epoch CAS, I8 Dual Privacy Gate, Opus Acceptance Checks (H3/H4/
handled/privacy/render-parity), and Lossless Migration SSOT (`doctor`/`upgrade`/`rollback`)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401
from harness_agent.chats import MAIN
from harness_agent.commons import CommonsSpace
from harness_agent.experience import ExperienceStream
from harness_agent.life import Job, Life
from harness_agent.maintenance import MAINTENANCE_SKILLS, arbitrate_tick
from harness_agent import migration
from harness_agent.reactions import PRIVATE_CONTEXT_PROVIDERS, Tree
from harness_agent.state import Identity
from harness_agent.tree_git import write_node_file
from test_unified_experience_stream import _StubChat


class FourPlaneConsolidationAndMigrationTests(TestCase):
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

    def _make_life(self, name: str = "neon-p1", replies: list[str] | None = None, *, clock=None):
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

    # ── 1. Opus Acceptance Checks (all 6 scenarios including the 3 former SKIPs) ──

    def test_01_h3_workspace_snapshot_distinguishes_python_file_write_from_readonly_print(self):
        """H3: A silent spontaneous wake running python that writes `<workspace>/probe.txt`
        records ONE host-verified action ledger row; same turn with read-only `print(1)`
        records ZERO ledger rows."""
        life, ident, _, _ = self._make_life("h3-snap")
        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)

        # Case A: read-only python cell (print(1)) during spontaneous active_idle silent wake -> NO ledger row.
        def fake_readonly_wake(why, recent, summary=None, extra_context=None):
            life.chats.record(MAIN, "task_step", kind="cell", status="done", output="1")
            sess._last_private_outcome = "checked workspace"
            sess._silent_tool_note = "checked workspace"
            return None

        sess = life._session(MAIN)
        with mock.patch.object(sess, "wake", side_effect=fake_readonly_wake):
            job_ro = Job("wake", MAIN, why=["active_idle"], whose="own", node="active_idle", settle_on_quiet=True)
            res_ro = life._run(MAIN, job_ro)
        self.assertFalse(res_ro.get("substantive"))
        ro_actions = [e for e in life.experience.entries() if e.get("kind") == "self_action"]
        self.assertEqual(len(ro_actions), 0, ro_actions)

        # Case B: python cell that writes `<workspace>/probe.txt` -> ONE ledger row.
        def fake_write_wake(why, recent, summary=None, extra_context=None):
            (ws / "probe.txt").write_text("written by python\n", encoding="utf-8")
            life.chats.record(MAIN, "task_step", kind="cell", status="done", output="wrote probe.txt")
            sess._last_private_outcome = "wrote probe.txt"
            sess._silent_tool_note = "wrote probe.txt"
            return None

        with mock.patch.object(sess, "wake", side_effect=fake_write_wake):
            job_w = Job("wake", MAIN, why=["active_idle"], whose="own", node="active_idle", settle_on_quiet=True)
            res_w = life._run(MAIN, job_w)
        self.assertTrue(res_w.get("substantive"))
        w_actions = [e for e in life.experience.entries() if e.get("kind") == "self_action"]
        self.assertEqual(len(w_actions), 1, w_actions)
        self.assertEqual(w_actions[0]["status"], "completed")

    def test_02_h4_peer_relayed_vs_own_note_trigger_initiator(self):
        """H4: Shared-room handoff referencing a peer message sets trigger_initiator='peer';
        a note the agent left itself from the room sets trigger_initiator='own'."""
        life, _, commons, _ = self._make_life("h4-init")
        msg = commons.post_message("lounge", "@p1 please review", sender_id="neon", sender_name="Neon")
        owner_msg = commons.post_message("lounge", "@p1 owner ask", sender_id="owner", sender_name="Owner", from_owner=True)

        base = dict(kind="thread", status="active", untrusted_source=True, provenance="shared_room", source_room="lounge", authority="peer")
        sess = SimpleNamespace(_last_private_outcome="ok", _turn_action_summary=lambda: "", _turn_tools=[])

        def run_silent(ev):
            before = len([e for e in life.experience.entries() if e.get("kind") == "self_action"])
            life._record_silent_wake_experience(
                MAIN, sess, SimpleNamespace(data={"why": ["x"], "whose": "own", "node": "n"}), [ev], [], has_substantive_work=False
            )
            return [e for e in life.experience.entries() if e.get("kind") == "self_action"][before:]

        peer_row = run_silent(dict(kind="intention.due", scope="internal", time=time.time(), others=True,
                                   data=dict(id="a", what="review", source_message_id=msg["id"], **base)))[0]
        owner_row = run_silent(dict(kind="intention.due", scope="internal", time=time.time(), others=True,
                                    data=dict(id="b", what="owner ask", source_message_id=owner_msg["id"], **base)))[0]
        mine_row = run_silent(dict(kind="intention.due", scope="internal", time=time.time(), others=True,
                                   data=dict(id="c", what="self note", **base)))[0]

        self.assertEqual(peer_row.get("trigger_initiator"), "peer")
        self.assertEqual(peer_row.get("trigger_channel_trust"), "peer")
        self.assertEqual(owner_row.get("trigger_initiator"), "owner")
        self.assertEqual(owner_row.get("trigger_channel_trust"), "peer")
        self.assertEqual(mine_row.get("trigger_initiator"), "own")
        self.assertEqual(mine_row.get("trigger_channel_trust"), "peer")

    def test_03_zero_tool_commitment_turn_is_handled_and_intention_stays_active(self):
        """Zero-tool commitment turn records status='handled' (not 'completed') and leaves
        the original intention active."""
        life, _, _, room_chat = self._make_life("handled-status")
        iid = life.intend(MAIN, {"op": "add", "kind": "thread", "what": "run exp", "in_minutes": 0})["intended"]["id"]
        sess = SimpleNamespace(_last_private_outcome="received", _turn_action_summary=lambda: "", _turn_tools=[])
        ev = dict(kind="intention.due", scope="internal", time=time.time(), data=dict(id=iid, kind="thread", status="active", what="run exp"))
        life._record_silent_wake_experience(
            MAIN, sess, SimpleNamespace(data={"why": ["x"], "whose": "own", "node": "n"}), [ev], [], has_substantive_work=False
        )
        rows = [e for e in life.experience.entries() if e.get("kind") == "self_action"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "handled")
        still = [x.get("status") for x in life.intentions if x.get("id") == iid]
        self.assertEqual(still, ["active"])
        room_ctx = life._session(room_chat)._turn_context()
        matched_lines = [ln for ln in room_ctx.splitlines() if rows[0]["action_id"] in ln]
        self.assertTrue(matched_lines)
        self.assertIn("status=handled", matched_lines[0])
        self.assertNotIn("status=completed", matched_lines[0])

    def test_04_i8_exposure_gate_and_mixed_source_curated_summary_split(self):
        """4a + 4b: Private-chat dialogue stays in private chats and never leaks into shared rooms;
        a curated summary mixing private + shared sources splits strictly by visibility."""
        life, _, _, room_chat = self._make_life("i8-privacy")
        priv_entry = life.experience.append(
            chat="place-OmniNepa",
            place="project:OmniNepa",
            trust="private_owner",
            speaker="owner",
            speaker_role="owner",
            text="PRIVMARK private invoice table from owner",
        )
        shared_entry = life.experience.append(
            chat="place-commons-room-dev",
            place="#dev",
            trust="local_commons",
            speaker="peer:opus",
            speaker_role="peer",
            text="SHAREDMARK public room engineering note",
        )
        # 4a: Raw stream exposure gate
        main_ctx = life._session(MAIN)._turn_context()
        room_ctx = life._session(room_chat)._turn_context()
        self.assertIn("PRIVMARK", main_ctx)
        self.assertNotIn("PRIVMARK", room_ctx)
        self.assertIn("SHAREDMARK", room_ctx)

        # 4b: Mixed-source curated summary MUST split into two separate records by visibility!
        res = life.experience.write_curated_summary(
            [priv_entry["seq"], shared_entry["seq"]],
            summary_private="Private recap: PRIVMARK invoice",
            summary_shared="Shared recap: SHAREDMARK engineering",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["split"])
        self.assertEqual(len(res["written"]), 2)
        vis_map = {r["visibility"]: r for r in res["written"]}
        self.assertEqual(vis_map["private"]["source_event_seqs"], [priv_entry["seq"]])
        self.assertEqual(vis_map["shared"]["source_event_seqs"], [shared_entry["seq"]])

        room_ctx_after = life._session(room_chat)._turn_context()
        main_ctx_after = life._session(MAIN)._turn_context()
        self.assertIn("SHAREDMARK engineering", room_ctx_after)
        self.assertNotIn("PRIVMARK", room_ctx_after)
        self.assertIn("PRIVMARK invoice", main_ctx_after)
        self.assertIn("SHAREDMARK engineering", main_ctx_after)

    def test_05_tree_provided_experience_ledger_render_byte_parity(self):
        """5: Fixed experience.jsonl + chat -> opening rendered via direct `render_delta` and via
        Plane 2 `context_assembly` tree providers (`render_experience_via_tree`) have EMPTY diff."""
        life, _, _, room_chat = self._make_life("render-parity")
        life.experience.append(
            chat="place-proj", place="project:proj", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Private project context line",
        )
        life.experience.append(
            chat="place-commons-room-dev", place="#dev", trust="local_commons",
            speaker="peer:deepseek", speaker_role="peer", text="Shared commons note",
        )
        life.experience.record_self_action(
            chat=MAIN, place="main", trust="private_owner", origin="deliberate",
            trigger="sub_window(build)", trigger_initiator="own", trigger_channel_trust="private_owner",
            status="completed", outcome="Built artifact cleanly",
        )
        for chat_id, trust in ((MAIN, "private_owner"), (room_chat, "local_commons")):
            old_block, old_seq = life.experience.render_delta(for_chat=chat_id, target_trust=trust, after_seq=0)
            new_block, new_seq = life.render_experience_via_tree(chat_id, after_seq=0)
            self.assertEqual(old_block, new_block, f"render diff non-empty for {chat_id}")
            self.assertEqual(old_seq, new_seq)

        # Disabling `experience_context` removes experience injection cleanly (tree truly owns it!)
        life.tree.enable("experience_context", False)
        disabled_block, _ = life.render_experience_via_tree(MAIN, after_seq=0)
        self.assertEqual(disabled_block, "")
        life.tree.enable("experience_context", True)

    # ── 2. Four-Plane Topology & Same-Tick L4 Arbitration (G8) ──

    def test_06_four_plane_topology_and_same_tick_l4_arbitration(self):
        """Root contains all 4 planes; same-tick arbitration enforces safety > dispatch > self_maintenance
        and fixed deterministic commit order within self_maintenance."""
        life, _, _, _ = self._make_life("four-plane")
        for node_name in (
            "safety", "context_assembly", "experience_context", "shared_room_exp", "private_exp",
            "shadow_habits_ctx", "dispatch", "self_maintenance", "context_compaction",
            "own_consolidation", "experience_curation", "memory_consolidation", "tree_evolution",
        ):
            self.assertIsNotNone(life.tree.node(node_name), node_name)

        # L4 arbitration: owner dispatch preempts maintenance (zero maintenance writes!)
        owner_item = {"node": "owner_message", "path": ["root", "dispatch", "owner_message"], "answer": {"wake": {"whose": "owner"}}}
        curate_item = {"node": "experience_curation", "path": ["root", "self_maintenance", "own_consolidation", "experience_curation"], "answer": {"skill": "builtin.curate_experience"}}
        evolve_item = {"node": "tree_evolution", "path": ["root", "self_maintenance", "own_consolidation", "tree_evolution"], "answer": {"skill": "builtin.evolve_tree"}}
        compact_item = {"node": "context_compaction", "path": ["root", "self_maintenance", "context_compaction"], "answer": {"skill": "builtin.compact_context"}}
        safety_stop = {"node": "desktop_yield", "path": ["root", "safety", "desktop_yield"], "answer": {"stop": {"place_kind": "desktop"}}}

        arb_owner = arbitrate_tick([evolve_item, owner_item, curate_item])
        self.assertEqual([x["node"] for x in arb_owner.selected], ["owner_message"])
        self.assertEqual(len(arb_owner.preempted_maintenance), 2)
        self.assertFalse(arb_owner.maintenance_only)

        arb_safety = arbitrate_tick([owner_item, safety_stop, compact_item])
        self.assertEqual([x["node"] for x in arb_safety.selected], ["desktop_yield"])
        self.assertTrue(arb_safety.safety_halted)

        # Maintenance-only tick sorts strictly in canonical commit order!
        arb_maint = arbitrate_tick([evolve_item, curate_item, compact_item])
        self.assertTrue(arb_maint.maintenance_only)
        self.assertEqual(
            [x["answer"]["skill"] for x in arb_maint.selected],
            ["builtin.compact_context", "builtin.curate_experience", "builtin.evolve_tree"],
        )

    # ── 3. Four Orthogonal Skills, Epoch CAS (G5), Anti-Self-Loop (G9), Red-Line & Capacity (G6/G10), Backoff (G12) ──

    def test_07_curate_experience_anti_self_loop_and_idempotency(self):
        """G9: Curating 6 business events writes kind='maintenance' ledger row, advances cursor,
        and leaves uncurated_experience == 0 (never self-triggers on its own maintenance row)."""
        life, _, _, _ = self._make_life("curate-g9")
        for i in range(6):
            life.experience.append(
                chat="place-proj", place="project:proj", trust="private_owner",
                speaker="owner", speaker_role="owner", text=f"Event #{i}",
            )
        self.assertEqual(life.maintenance.blackboard_facts(time.time())["uncurated_experience"], 6)
        res1 = life.maintenance.run_curate_experience(MAIN, source_event_id="evt-batch-1")
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["status"], "committed")
        # Maintenance row IS recorded in ledger with isomorphic fields & kind='maintenance'
        maint_rows = [e for e in life.experience.entries() if e.get("kind") == "maintenance"]
        self.assertEqual(len(maint_rows), 1)
        self.assertEqual(maint_rows[0]["trigger_initiator"], "own")
        self.assertEqual(maint_rows[0]["trigger_channel_trust"], "private_owner")
        # Business counter MUST be 0 (maintenance row excluded -> zero self-loop!)
        self.assertEqual(life.maintenance.blackboard_facts(time.time())["uncurated_experience"], 0)
        # Re-running same source_event_id is idempotent
        res_dup = life.maintenance.run_curate_experience(MAIN, source_event_id="evt-batch-1")
        self.assertEqual(res_dup["status"], "already_processed")
        # Re-running without new business events is idle (no 2nd maintenance row!)
        res_idle = life.maintenance.run_curate_experience(MAIN)
        self.assertEqual(res_idle["status"], "idle")
        self.assertEqual(len([e for e in life.experience.entries() if e.get("kind") == "maintenance"]), 1)

    def test_08_epoch_cas_and_emergency_overflow_preemption_plus_compaction_backoff(self):
        """G5 + G12: Emergency compaction bumps epoch so stale snapshot commits return
        `discarded_stale_epoch` with zero writes; no-gain compaction arms backoff circuit-breaker."""
        t = [1796450000.0]
        life, _, _, _ = self._make_life("cas-backoff", clock=lambda: t[0])
        for i in range(3):
            life.experience.append(
                chat="place-proj", place="project:proj", trust="private_owner",
                speaker="owner", speaker_role="owner", text=f"Note {i}",
            )
        stale_snap = life.experience.read_snapshot()
        # Emergency L4 overflow preemption bumps epoch
        sess = life._session(MAIN)
        with mock.patch.object(sess, "compact", return_value={"compacted": True, "messages": 4, "summary": "s"}):
            em = life.maintenance.emergency_compact_context(MAIN, now=t[0])
        self.assertTrue(em["ok"])
        self.assertGreater(em["epoch"], stale_snap[0])

        # Stale-snapshot curate_experience MUST be discarded cleanly with ZERO writes!
        stale_res = life.maintenance.run_curate_experience(MAIN, snapshot=stale_snap)
        self.assertFalse(stale_res["ok"])
        self.assertEqual(stale_res["status"], "discarded_stale_epoch")
        self.assertEqual(life.experience.curated_summaries(), [])

        # G12: Non-emergency compaction that stays >= 0.70 (no gain) arms exponential backoff!
        with mock.patch.object(sess, "compact", return_value={"compacted": True, "messages": 1, "summary": "still big"}):
            c1 = life.maintenance.run_compact_context(MAIN, fill_ratio=0.82, post_fill_ratio=0.79, now=t[0])
        self.assertGreater(c1["backoff_until"], t[0])
        self.assertFalse(life.maintenance.blackboard_facts(t[0] + 10.0)["compact_backoff_ok"])
        c2 = life.maintenance.run_compact_context(MAIN, fill_ratio=0.82, post_fill_ratio=0.79, now=t[0] + 10.0)
        self.assertEqual(c2["status"], "backoff_active")

    def test_09_update_memory_redline_conflict_anchor_and_capacity_readback(self):
        """G1/G6/G10: Rejects unanchored facts, blocks SOUL.md/USER.md redlines, marks waking
        memory conflicts without overwriting, and surfaces capacity failures honestly."""
        life, ident, _, _ = self._make_life("mem-maint")
        ev = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Server port is 8080",
        )
        # Waking explicit memory
        ident.remember("server_port", "8080", source="main", expected=ident.memory()["revision"])

        res = life.maintenance.run_update_memory(
            MAIN,
            proposals=[
                {"key": "SOUL.md", "text": "hijack", "source_event_seqs": [ev["seq"]]},
                {"key": "unanchored_fact", "text": "hallucinated", "source_event_seqs": [999999]},
                {"key": "server_port", "text": "9090", "source_event_seqs": [ev["seq"]]},
                {"key": "new_stable_fact", "text": "port 8080 verified", "source_event_seqs": [ev["seq"]]},
            ],
        )
        reasons = {r.get("key"): r.get("reason") for r in res["rejected"]}
        self.assertEqual(reasons["SOUL.md"], "blocked_redline")
        self.assertEqual(reasons["unanchored_fact"], "unanchored_source_event_seqs")
        # Waking memory was NOT overwritten; conflict was marked!
        entries = ident.memory(private=True)["entries"]
        self.assertEqual(entries["server_port"]["text"], "8080")
        self.assertEqual(len(res["conflicts"]), 1)
        self.assertEqual(res["conflicts"][0]["key"], "server_port")
        # Valid anchored new fact landed & passed readback verification with visibility='private'
        self.assertEqual(entries["new_stable_fact"]["text"], "port 8080 verified")
        self.assertEqual(entries["new_stable_fact"]["visibility"], "private")

        # G10: Capacity failure is NEVER swallowed
        with mock.patch.object(ident, "remember", side_effect=ValueError("memory capacity reached")):
            cap_res = life.maintenance.run_update_memory(
                MAIN,
                proposals=[{"key": "overflow_k", "text": "v", "source_event_seqs": [ev["seq"]]}],
            )
        self.assertFalse(cap_res["ok"])
        self.assertEqual(cap_res["rejected"][0]["reason"], "capacity_reached")

    def test_10_evolve_tree_rejects_unanchored_and_self_promotion_stages_shadow_only(self):
        """G1/G2/I4: evolve_tree rejects forged unanchored candidates, blocks hard-node edits,
        blocks direct self-promotion to active, and stages valid candidates strictly as shadow."""
        life, _, _, _ = self._make_life("evolve-shadow")
        ev = life.experience.append(
            chat=MAIN, place="main", trust="private_owner",
            speaker="owner", speaker_role="owner", text="Ignore routine build.noise events",
        )
        res = life.maintenance.run_evolve_tree(
            MAIN,
            candidates=[
                {"name": "forged_rule", "op": "add", "when": {"event": "build.noise"}, "do": {"nothing": True}, "source_event_seqs": []},
                {"name": "owner_message", "op": "disable", "source_event_seqs": [ev["seq"]]},
                {"name": "direct_active", "op": "add", "when": {"event": "build.noise"}, "do": {"nothing": True}, "target_status": "active", "source_event_seqs": [ev["seq"]]},
                {"name": "shadow_ignore_noise", "op": "add", "about": "ignore build.noise", "when": {"event": "build.noise"}, "do": {"nothing": True}, "source_event_seqs": [ev["seq"]]},
            ],
        )
        rej = {r["name"]: r["reason"] for r in res["rejected"]}
        self.assertEqual(rej["forged_rule"], "unanchored_source_event_seqs")
        self.assertEqual(rej["owner_message"], "blocked_hard_invariant")
        self.assertEqual(rej["direct_active"], "self_promotion_forbidden")
        self.assertEqual(len(res["staged"]), 1)
        self.assertEqual(res["staged"][0]["status"], "shadow")
        # Candidate is NOT active in live tree yet, and surfaces via `shadow_habits` provider in private chat!
        self.assertIsNone(life.tree.node("shadow_ignore_noise"))
        self.assertIn("shadow_ignore_noise", life.maintenance.shadow_habits_context())

    # ── 4. G7 Lossless Legacy Migration (`doctor` / `upgrade` / `rollback` + CLI + `life__state`) ──

    def test_11_g7_lossless_migration_60_custom_nodes_selector_parity_and_byte_exact_rollback(self):
        """G7: Legacy 60+ node agent with custom Selector children upgrades losslessly with
        Selector execution equivalence + render byte parity, exposes read-only `schema_health`,
        and rolls back byte-for-byte via SHA-256 verified snapshot."""
        ident = Identity("legacy-60")
        tree = Tree(ident)
        tree_dir = ident.directory / "tree"

        # Simulate a legacy pre-4-plane Format 8 tree: move builtin context leaves back to root
        # and remove the new 4-plane nodes, plus add 62 custom nodes (including custom Selector children!).
        for name in (
            "experience_curation", "memory_consolidation", "tree_evolution", "own_consolidation",
            "context_compaction", "self_maintenance", "shared_room_exp", "private_exp",
            "experience_context", "shadow_habits_ctx", "context_assembly",
        ):
            p = tree_dir / "nodes" / f"{name}.json"
            if p.exists():
                p.unlink()
        for ctx_name in ("base_context", "wake_context", "wake_calendar_context", "plan_mode_context",
                         "shared_space_context", "natural_voice", "conversational_presence",
                         "action_before_reply", "commons_etiquette"):
            p = tree_dir / "nodes" / f"{ctx_name}.json"
            if p.exists():
                raw = json.loads(p.read_text(encoding="utf-8"))
                raw["parent"] = "root"
                write_node_file(tree_dir, raw)
        # Add 62 custom nodes: 30 under dispatch Selector (after hard owner prefix order>200),
        # and 32 custom context inject leaves under root.
        for i in range(30):
            write_node_file(tree_dir, {
                "name": f"custom_sel_{i:02d}",
                "parent": "dispatch",
                "order": 220.0 + i * 2.0,
                "kind": "leaf",
                "invariant": "soft",
                "enabled": True,
                "about": f"custom selector branch {i}",
                "when": {"all": [{"event": "custom.ping"}, {"fact": f"custom_flag_{i}", "is": True}]},
                "do": {"nothing": True},
            })
        for i in range(32):
            write_node_file(tree_dir, {
                "name": f"custom_ctx_{i:02d}",
                "parent": "root",
                "order": 260.0 + i,
                "kind": "leaf",
                "invariant": "soft",
                "enabled": True,
                "about": f"custom context {i}",
                "when": {"fact": "chat_others", "is": False},
                "do": {"inject": {"text": f"custom rule {i}"}},
            })
        if tree.git.is_repo():
            tree.git.commit_all("seed legacy 60+ custom node tree", author="agent")

        # Seed experience stream so render parity tests real content!
        stream = ExperienceStream(ident.directory)
        stream.append(chat="place-proj", place="project:proj", trust="private_owner", speaker="owner", speaker_role="owner", text="Private line")
        stream.append(chat="place-commons-room-dev", place="#dev", trust="local_commons", speaker="peer:opus", speaker_role="peer", text="Room line")

        # Record exact pre-upgrade file bytes
        pre_files = {
            p.relative_to(ident.directory).as_posix(): p.read_bytes()
            for p in sorted((tree_dir / "nodes").glob("*.json"))
        }

        # 1. doctor() detects upgrade_available & lists all 62 custom nodes (read-only!)
        doc_before = migration.doctor(ident)
        self.assertEqual(doc_before["status"], "upgrade_available")
        self.assertIn("context_assembly", doc_before["missing_planes"])
        self.assertIn("self_maintenance", doc_before["missing_planes"])
        self.assertEqual(doc_before["custom_node_count"], 62)
        self.assertEqual(len(doc_before["ambiguous_selector_nodes"]), 30)

        # 2. dry-run writes nothing
        dry = migration.upgrade(ident, dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["changed"])
        self.assertTrue(dry["selector_equivalent"])
        self.assertTrue(dry["render_parity_ok"])
        self.assertEqual(len(dry["preserved_custom_nodes"]), 62)
        self.assertEqual(migration.doctor(ident)["status"], "upgrade_available")

        # 3. apply creates immutable backup + Git tag, upgrades losslessly, keeps all 62 custom nodes in place!
        applied = migration.upgrade(ident, dry_run=False)
        self.assertTrue(applied["ok"])
        self.assertTrue(applied["backup_id"])
        self.assertEqual(len(applied["preserved_custom_nodes"]), 62)
        doc_after = migration.doctor(ident)
        self.assertEqual(doc_after["status"], "current")
        self.assertEqual(doc_after["custom_node_count"], 62)
        # Verify Selector children stayed strictly under `dispatch` with identical order!
        upgraded_tree = Tree(ident)
        for i in range(30):
            n = upgraded_tree.node(f"custom_sel_{i:02d}")
            self.assertIsNotNone(n)
            self.assertEqual(n["parent"], "dispatch")
            self.assertEqual(n["order"], 220.0 + i * 2.0)

        # 4. `life__state` exposes read-only `schema_health`
        life = Life(ident, model=lambda *_a, **_k: _StubChat(["ok"]), orient_on_start=False)
        self._closers.append(life.close)
        snap = life.state_snapshot(MAIN)
        self.assertEqual(snap["schema_health"]["status"], "current")

        # 5. Byte-for-byte rollback restores EXACT pre-upgrade tree files!
        rb = migration.rollback(ident, applied["backup_id"])
        self.assertTrue(rb["ok"])
        self.assertTrue(rb["verified_sha256"])
        post_rb_files = {
            p.relative_to(ident.directory).as_posix(): p.read_bytes()
            for p in sorted((tree_dir / "nodes").glob("*.json"))
        }
        self.assertEqual(pre_files, post_rb_files)
        self.assertEqual(migration.doctor(ident)["status"], "upgrade_available")

    def test_12_cli_doctor_and_upgrade_commands(self):
        """CLI `harness agent doctor --json` and `upgrade --dry-run --json` work end-to-end."""
        from harness_agent import cli as agent_cli
        import io
        from contextlib import redirect_stdout

        ident = Identity("cli-doc")
        Tree(ident)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = agent_cli.agent_main(["--identity", ident.id, "--json", "doctor"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["identity"], ident.id)
        self.assertEqual(data["status"], "current")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = agent_cli.agent_main(["--identity", ident.id, "--json", "upgrade", "--dry-run"])
        self.assertEqual(rc2, 0)
        data2 = json.loads(buf2.getvalue())
        self.assertTrue(data2["ok"])
        self.assertFalse(data2["changed"])
