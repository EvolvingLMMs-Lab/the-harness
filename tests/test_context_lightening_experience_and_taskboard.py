"""Regression and contract tests for Owner-approved (#agent seq 308) context-lightening fixes:
1. Render-time per-entry compaction & local_commons dialogue/curated budgets in `ExperienceStream`
   while preserving lossless on-disk `experience.jsonl` / `curated-experience.jsonl`, full
   provenance prefixes, L4 exposure gate, zero `sealed_payload` reads, and `render_delta` /
   `render_for_providers` byte-for-byte parity.
2. Compact `TaskBoard.render_projection()`: active tasks stay full-detail, recent terminal tasks
   render in compact 1-line format, older terminal tasks fold into a single deterministic count line,
   and active overflow appends a single count line.
3. Preventing stale `cancelled / dropped in personal workspace` on active handoffs when a bound
   sub-window/worker or pending room delivery is still active, plus private `Life.intend(op='add', task_id=...)`
   task linkage and MCP schema exposure.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.memory import experience as exp_mod
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.memory.experience import (
    ExperienceStream,
    MAX_ENTRY_TEXT_CHARS,
    MAX_EXTERNAL_PROJECTION_CHARS,
)
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import _LIFE_TOOL_METADATA
from harness_agent.memory.state import Identity, sealed_payload_read_probe
from harness_agent.memory.task_board import TaskBoard


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)

    def complete(self, system, messages, **_kw):
        text = self._replies.pop(0) if self._replies else "ok"
        return ChatReply(text=text, usage=dict(USAGE))


class TestContextLighteningExperienceAndTaskBoard(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self._closers = []

    def tearDown(self):
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_life(self, name: str = "neon-ctx-test", *, fixed_now: float = 1796600000.0):
        now_box = [fixed_now]
        commons = self._track(CommonsSpace(self.root / f"commons-{name}"))
        commons.start()
        commons.ensure_room("agent", "Agent UX")
        commons.ensure_room("blog", "Blog")
        ident = Identity(name)
        life = self._track(
            Life(
                ident,
                model=lambda *a, **k: _StubChat(["ok"]),
                clock=lambda: now_box[0],
                orient_on_start=False,
                commons_space=commons,
            )
        )
        life.start()
        life.attach_commons(commons)
        life.paused = True
        room_agent = "place-commons-room-agent"
        life.chats.ensure(room_agent, kind="place", title="Commons · agent", place="commons", thing="room:agent")
        return life, ident, commons, room_agent, now_box

    def test_01_lossless_disk_storage_with_compact_cross_room_rendering(self):
        now = 1796600000.0
        stream = ExperienceStream(self.root / "exp1", clock=lambda: now)

        long_peer_proof = (
            "Lean proof block 16 verified ValidationGate.numbered_judgment across all 64 transition states "
            + ("with exhaustive inductive subcase decomposition and soundness certificates " * 12)
        )
        long_owner_blog = (
            "Owner reviewed the blog draft hero section and wants crisp typography plus responsive stills "
            + ("comparing light and dark mode layouts across desktop and narrow viewports " * 8)
        )
        long_self_blog = (
            "Published native English v4 manuscript to Commons shared files with full verification table "
            + ("matching every citation and section heading verbatim against the Chinese source " * 8)
        )
        long_private_note = (
            "Private owner architecture plan for local workspace refactoring and benchmark verification "
            + ("covering step-by-step milestone rollout details for harness-policy " * 8)
        )

        e_peer = stream.append(
            chat="place-commons-room-sihan-machine",
            place="#sihan-machine",
            trust="local_commons",
            speaker="peer:fable",
            speaker_role="peer",
            text=long_peer_proof,
            timestamp=now + 1,
        )
        e_owner = stream.append(
            chat="place-commons-room-blog",
            place="#blog",
            trust="local_commons",
            speaker="owner",
            speaker_role="owner",
            text=long_owner_blog,
            timestamp=now + 2,
        )
        e_self = stream.append(
            chat="place-commons-room-blog",
            place="#blog",
            trust="local_commons",
            speaker="self",
            speaker_role="self",
            text=long_self_blog,
            timestamp=now + 3,
        )
        e_priv = stream.append(
            chat=MAIN,
            place="main",
            trust="private_owner",
            speaker="owner",
            speaker_role="owner",
            text=long_private_note,
            timestamp=now + 4,
        )

        # On-disk storage remains lossless up to MAX_ENTRY_TEXT_CHARS (1200).
        self.assertEqual(MAX_ENTRY_TEXT_CHARS, 1200)
        on_disk = {r["seq"]: r for r in stream.entries()}
        self.assertGreater(len(on_disk[e_peer["seq"]]["text"]), 700)
        self.assertGreater(len(on_disk[e_owner["seq"]]["text"]), 500)
        self.assertGreater(len(on_disk[e_priv["seq"]]["text"]), 500)

        # Check exported render-time constants and helper.
        self.assertEqual(exp_mod.MAX_RENDERED_PRIVATE_ENTRY_CHARS, 320)
        self.assertEqual(exp_mod.MAX_RENDERED_CROSS_ROOM_SELF_OWNER_CHARS, 160)
        self.assertEqual(exp_mod.MAX_RENDERED_CROSS_ROOM_PEER_CHARS, 120)
        self.assertEqual(
            exp_mod._entry_render_text_limit(e_priv, target_trust="private_owner"),
            320,
        )
        self.assertEqual(
            exp_mod._entry_render_text_limit(e_owner, target_trust="local_commons"),
            160,
        )
        self.assertEqual(
            exp_mod._entry_render_text_limit(e_self, target_trust="local_commons"),
            160,
        )
        self.assertEqual(
            exp_mod._entry_render_text_limit(e_peer, target_trust="local_commons"),
            120,
        )
        self.assertEqual(
            exp_mod._entry_render_text_limit(e_peer, target_trust="private_owner"),
            120,
        )

        # Render into shared #agent room.
        shared_block, _ = stream.render_delta(
            for_chat="place-commons-room-agent",
            target_trust="local_commons",
            after_seq=0,
        )
        # Private main entry must never leak into local_commons.
        self.assertNotIn("Private owner architecture plan", shared_block)
        self.assertNotIn("owner @ main", shared_block)

        by_marker = {}
        for line in shared_block.splitlines():
            if line.startswith("- [") and "] " in line:
                prefix, body = line.split("] ", 1)
                by_marker[prefix] = body

        peer_prefix = next(p for p in by_marker if "peer:fable @ #sihan-machine | local_commons" in p)
        owner_prefix = next(p for p in by_marker if "owner @ #blog | local_commons" in p)
        self_prefix = next(p for p in by_marker if "self @ #blog" in p)

        # Provenance prefixes remain intact and bodies are strictly capped.
        self.assertLessEqual(len(by_marker[peer_prefix]), 120)
        self.assertTrue(by_marker[peer_prefix].endswith("…"))
        self.assertLessEqual(len(by_marker[owner_prefix]), 160)
        self.assertTrue(by_marker[owner_prefix].endswith("…"))
        self.assertLessEqual(len(by_marker[self_prefix]), 160)
        self.assertTrue(by_marker[self_prefix].endswith("…"))

        # Render into private workspace: private_owner entry gets up to 320 chars while peer stays <= 120.
        priv_block, _ = stream.render_delta(
            for_chat="place-harness-policy",
            target_trust="private_owner",
            after_seq=0,
        )
        priv_lines = {
            line.split("] ", 1)[0]: line.split("] ", 1)[1]
            for line in priv_block.splitlines()
            if line.startswith("- [") and "] " in line
        }
        priv_owner_prefix = next(p for p in priv_lines if "owner @ main" in p)
        priv_peer_prefix = next(p for p in priv_lines if "peer:fable @ #sihan-machine | local_commons" in p)
        self.assertGreater(len(priv_lines[priv_owner_prefix]), 200)
        self.assertLessEqual(len(priv_lines[priv_owner_prefix]), 320)
        self.assertLessEqual(len(priv_lines[priv_peer_prefix]), 120)

    def test_02_local_commons_dialogue_budget_entry_cap_and_provider_parity(self):
        now = 1796601000.0
        stream = ExperienceStream(self.root / "exp2", clock=lambda: now)

        # Seed 14 long foreign-room entries (each ~700 chars).
        for idx in range(14):
            stream.append(
                chat="place-commons-room-sihan-machine" if idx % 2 == 0 else "place-commons-room-blog",
                place="#sihan-machine" if idx % 2 == 0 else "#blog",
                trust="local_commons",
                speaker="peer:astra" if idx % 2 == 0 else "peer:opus",
                speaker_role="peer",
                text=f"Message #{idx:02d}: " + ("Detailed cross-room status and verification breakdown " * 14),
                timestamp=now + idx + 1,
            )

        self.assertEqual(exp_mod.MAX_LOCAL_COMMONS_DIALOGUE_CHARS, 2200)
        self.assertEqual(exp_mod.MAX_LOCAL_COMMONS_DIALOGUE_ENTRIES, 8)

        rendered_delta, seq_delta = stream.render_delta(
            for_chat="place-commons-room-agent",
            target_trust="local_commons",
            after_seq=0,
            max_entries=24,
            max_chars=6000,
        )
        rendered_prov, seq_prov = stream.render_for_providers(
            for_chat="place-commons-room-agent",
            target_trust="local_commons",
            providers={"action_ledger", "curated_experience_shared"},
            after_seq=0,
            max_entries=24,
            max_chars=6000,
        )
        # 100% byte-for-byte parity between render_delta and render_for_providers.
        self.assertEqual(rendered_delta, rendered_prov)
        self.assertEqual(seq_delta, seq_prov)

        # Effective local_commons dialogue budget & entry count caps enforced.
        self.assertLessEqual(len(rendered_delta), exp_mod.MAX_LOCAL_COMMONS_DIALOGUE_CHARS)
        individual_entries = [
            ln for ln in rendered_delta.splitlines()
            if ln.startswith("- [20") and "] " in ln
        ]
        self.assertLessEqual(len(individual_entries), exp_mod.MAX_LOCAL_COMMONS_DIALOGUE_ENTRIES)
        self.assertIn("Earlier cross-place rollup", rendered_delta)

        # Projection B (external_shared) remains strictly bounded and non-verbatim.
        ext_block, _ = stream.render_delta(
            for_chat="external-chat-1",
            target_trust="external_shared",
            after_seq=0,
        )
        self.assertLessEqual(len(ext_block), MAX_EXTERNAL_PROJECTION_CHARS)
        self.assertNotIn("Detailed cross-room status", ext_block)

    def test_03_curated_summaries_render_cap_and_zero_sealed_reads(self):
        now = 1796602000.0
        stream = ExperienceStream(self.root / "exp3", clock=lambda: now)
        canary = "CANARY_SEALED_SECRET_994812"

        shared_entries = []
        private_entries = []
        for idx in range(5):
            sh = stream.append(
                chat="place-commons-room-blog",
                place="#blog",
                trust="local_commons",
                speaker="peer:opus",
                speaker_role="peer",
                text=f"Shared blog iteration {idx}: " + ("refined layout grids and static frame timing " * 8),
                timestamp=now + idx + 1,
            )
            shared_entries.append(sh)
            pr = stream.append(
                chat=MAIN,
                place="main",
                trust="private_owner",
                speaker="owner",
                speaker_role="owner",
                text=f"Private owner discussion {idx}: " + ("internal roadmap notes and preferences " * 8),
                sealed_payload=f"{canary}_{idx}",
                timestamp=now + 100 + idx,
            )
            private_entries.append(pr)

        # Write 5 long (~520-char) curated shared summaries and 5 long private summaries.
        for idx in range(5):
            long_sh_summary = f"Curated shared #{idx}: " + ("cross-room blog and proof progress details " * 12)
            long_pr_summary = f"Curated private #{idx}: " + ("private owner workspace coordination notes " * 12)
            stream.write_curated_summary([shared_entries[idx]["seq"]], summary_shared=long_sh_summary, timestamp=now + 200 + idx)
            stream.write_curated_summary([private_entries[idx]["seq"]], summary_private=long_pr_summary, timestamp=now + 300 + idx)

        # On-disk curated records remain lossless (> 450 chars).
        for rec in stream.curated_summaries():
            self.assertGreater(len(rec["text"]), 450)

        self.assertEqual(exp_mod.MAX_RENDERED_CURATED_PRIVATE_CHARS, 220)
        self.assertEqual(exp_mod.MAX_RENDERED_CURATED_SHARED_CHARS, 180)

        with sealed_payload_read_probe() as probe:
            cur_shared = stream.render_curated_summaries(target_trust="local_commons")
            delta_shared, _ = stream.render_delta(
                for_chat="place-commons-room-agent",
                target_trust="local_commons",
                after_seq=1000,  # only curated section renders
                max_chars=6000,
            )
        self.assertEqual(probe.count, 0)
        self.assertNotIn(canary, cur_shared)
        self.assertNotIn(canary, delta_shared)
        self.assertNotIn("Curated private", cur_shared)
        self.assertNotIn("Curated private", delta_shared)

        # Direct render_curated_summaries defaults: max_entries=4, max_chars=900, per-entry <= 180 for local_commons.
        self.assertLessEqual(len(cur_shared), 900)
        sh_lines = [ln for ln in cur_shared.splitlines() if ln.startswith("- [")]
        self.assertLessEqual(len(sh_lines), 4)
        for ln in sh_lines:
            body = ln.split("] ", 1)[1]
            self.assertLessEqual(len(body), 180)

        # Inside _render_delta_core for local_commons: max 3 curated entries, <= 650 chars.
        self.assertLessEqual(len(delta_shared), 650)
        delta_sh_lines = [ln for ln in delta_shared.splitlines() if ln.startswith("- [")]
        self.assertLessEqual(len(delta_sh_lines), 3)

        # Private target_trust: per-entry <= 220, max_entries=4, <= 900 chars.
        cur_priv = stream.render_curated_summaries(target_trust="private_owner")
        self.assertLessEqual(len(cur_priv), 900)
        pr_lines = [ln for ln in cur_priv.splitlines() if ln.startswith("- [")]
        self.assertLessEqual(len(pr_lines), 4)
        for ln in pr_lines:
            body = ln.split("] ", 1)[1]
            self.assertLessEqual(len(body), 220)

    def test_04_taskboard_active_full_recent_terminal_compact_and_older_folded(self):
        base_now = 1796605000.0
        tb = TaskBoard(self.root / "tb1", clock=lambda: base_now)

        # 2 active tasks: one running (fresh, with evidence_ref & long outline/progress), one blocked (stale).
        tb.upsert(
            task_id="tsk-active-run",
            task_name="Implement context-lightening fixes across experience and task board",
            audience="room:agent",
            state="running",
            outline="Keep active tasks full detail while compacting cross-room noise and finished history",
            last_progress="Running targeted tests in isolated worktree",
            raw_evidence_ref="worker_evidence:ev-active-01",
            last_reported_at=base_now - 10,
        )
        tb.upsert(
            task_id="tsk-active-stale",
            task_name="Private audit waiting on benchmark run",
            audience="private",
            state="blocked",
            outline="Awaiting benchmark runner completion",
            last_progress="Submitted batch job",
            last_reported_at=base_now - 300,
            heartbeat_stale_seconds=120,
        )

        # 12 terminal tasks (7 completed, 3 cancelled, 2 failed) with increasing timestamps.
        # Newest 3: tsk-term-11 (completed, result_summary), tsk-term-10 (failed, last_progress only),
        # tsk-term-09 (cancelled, outline only).
        terminal_specs = [
            ("tsk-term-00", "completed", "room:agent", 0),
            ("tsk-term-01", "completed", "room:blog", 0),
            ("tsk-term-02", "cancelled", "room:agent", None),
            ("tsk-term-03", "completed", "private", 0),
            ("tsk-term-04", "failed", "room:agent", 1),
            ("tsk-term-05", "completed", "room:agent", 0),
            ("tsk-term-06", "cancelled", "room:blog", None),
            ("tsk-term-07", "completed", "room:agent", 0),
            ("tsk-term-08", "completed", "room:agent", 0),
            ("tsk-term-09", "cancelled", "room:agent", None),
            ("tsk-term-10", "failed", "room:agent", 1),
            ("tsk-term-11", "completed", "room:agent", 0),
        ]
        for idx, (tid, st, aud, rc) in enumerate(terminal_specs):
            long_name = f"Task {tid}: " + ("Long historical task title describing multi-step handoff work " * 3)
            long_outline = "Detailed historical outline text " * 6
            long_prog = "Detailed historical progress text " * 6
            long_res = "Detailed historical result summary " * 6
            if tid == "tsk-term-10":
                tb.upsert(
                    task_id=tid,
                    task_name=long_name,
                    audience=aud,
                    state=st,
                    outline="",
                    last_progress=long_prog,
                    result_summary="",
                    exit_code=rc,
                    last_reported_at=base_now - 2000 + idx * 100,
                )
            elif tid == "tsk-term-09":
                tb.upsert(
                    task_id=tid,
                    task_name=long_name,
                    audience=aud,
                    state=st,
                    outline=long_outline,
                    last_progress="",
                    result_summary="",
                    exit_code=rc,
                    last_reported_at=base_now - 2000 + idx * 100,
                )
            else:
                tb.upsert(
                    task_id=tid,
                    task_name=long_name,
                    audience=aud,
                    state=st,
                    outline=long_outline,
                    last_progress=long_prog,
                    result_summary=long_res,
                    exit_code=rc,
                    last_reported_at=base_now - 2000 + idx * 100,
                )

        priv_proj = tb.render_projection(trust="private_owner", now=base_now)
        lines = priv_proj.splitlines()
        self.assertEqual(lines[0], "Live Task Board (read-only projection):")

        # Active tasks appear first with full details.
        self.assertIn("[tsk-active-run | running]", lines[1])
        self.assertIn("audience=room:agent", lines[1])
        self.assertIn("outline=Keep active tasks full detail", lines[1])
        self.assertIn("progress=Running targeted tests in isolated worktree", lines[1])
        self.assertIn("evidence_ref=worker_evidence:ev-active-01", lines[1])

        self.assertIn("[tsk-active-stale | blocked]", lines[2])
        self.assertIn("heartbeat_stale=true", lines[2])

        # Only 3 most recent terminal tasks rendered individually (compact 1-line format).
        self.assertIn("[tsk-term-11 | completed]", lines[3])
        self.assertIn("result=", lines[3])
        self.assertNotIn("outline=", lines[3])
        self.assertNotIn("progress=", lines[3])
        self.assertIn("exit_code=0", lines[3])
        # Compact title <= 80 chars.
        title_11 = lines[3].split("] ", 1)[1].split(" | ", 1)[0]
        self.assertLessEqual(len(title_11), 80)

        # Fallback to progress= when result_summary is empty (<= 120 chars).
        self.assertIn("[tsk-term-10 | failed]", lines[4])
        self.assertIn("progress=", lines[4])
        self.assertNotIn("outline=", lines[4])
        self.assertNotIn("result=", lines[4])

        # Fallback to outline= when both result_summary and last_progress are empty (<= 120 chars).
        self.assertIn("[tsk-term-09 | cancelled]", lines[5])
        self.assertIn("outline=", lines[5])
        self.assertNotIn("progress=", lines[5])
        self.assertNotIn("result=", lines[5])

        # Older 9 terminal tasks folded into ONE deterministic summary line (6 completed, 1 failed, 2 cancelled).
        self.assertEqual(
            lines[6],
            "- (+9 older finished tasks folded: 6 completed, 1 failed, 2 cancelled)",
        )
        self.assertEqual(len(lines), 7)

        # Shared-room projection filters private & other-room tasks and still folds older terminal tasks.
        shared_proj = tb.render_projection(trust="local_commons", room="agent", now=base_now)
        self.assertIn("[tsk-active-run | running]", shared_proj)
        self.assertNotIn("tsk-active-stale", shared_proj)
        self.assertNotIn("tsk-term-01", shared_proj)
        self.assertNotIn("evidence_ref=", shared_proj)
        # room:agent has 9 terminal tasks total -> 3 shown + 6 folded (4 completed, 1 failed, 1 cancelled).
        self.assertIn("- (+6 older finished tasks folded: 4 completed, 1 failed, 1 cancelled)", shared_proj)

        # max_recent_terminal=0 folds all terminal tasks cleanly.
        zero_term = tb.render_projection(trust="private_owner", now=base_now, max_recent_terminal=0)
        self.assertIn("- (+12 older finished tasks folded: 7 completed, 2 failed, 3 cancelled)", zero_term)

        # Active overflow line when active tasks exceed max_items.
        tb_ov = TaskBoard(self.root / "tb_overflow", clock=lambda: base_now)
        for i in range(5):
            tb_ov.upsert(task_id=f"act-{i}", task_name=f"Active {i}", state="running", last_reported_at=base_now + i)
        for i in range(4):
            tb_ov.upsert(task_id=f"fin-{i}", task_name=f"Finished {i}", state="completed", last_reported_at=base_now - i)
        ov_proj = tb_ov.render_projection(trust="private_owner", now=base_now + 10, max_items=3)
        self.assertIn("- (+2 more active tasks)", ov_proj)
        self.assertIn("- (+4 older finished tasks folded: 4 completed)", ov_proj)

    def test_05_drop_or_cancel_intention_preserves_running_task_with_active_work(self):
        life, _ident, _commons, room_agent, _now_box = self._make_life("neon-handoff-guard")

        # Simulate room handoff from #agent -> creates active TaskBoard row linked to intention `iid1`.
        res = life.intend(
            room_agent,
            {"op": "add", "what": "Implement context-lightening fixes in harness-policy"},
        )
        self.assertTrue(res.get("handed_off"))
        iid1 = res["id"]
        tid = res["task_id"]
        tb_before = life.task_board.get(tid)
        self.assertIsNotNone(tb_before)
        self.assertIn(tb_before["state"], ("queued", "running"))

        # Case A: Active non-archived sub-chat bound via `task_id` + `delegated_status="running"`.
        sub_cid = "chat-sub-worktree-1"
        life.chats.ensure(sub_cid, kind="new", title="Worktree PR", place="harness-policy")
        life.chats.update(sub_cid, task_id=tid, delegated_status="running")
        self.assertTrue(life._has_active_bound_work(tid))

        # Dropping the original main intention must NOT flip `tid` to `cancelled`!
        drop_res = life.intend(MAIN, {"op": "drop", "id": iid1, "note": "delegated to isolated worktree"})
        self.assertEqual(drop_res.get("drop"), iid1)
        tb_after_a = life.task_board.get(tid)
        self.assertIn(tb_after_a["state"], ("queued", "running"))
        self.assertNotIn("dropped in personal workspace", tb_after_a.get("result_summary") or "")
        self.assertEqual(tb_after_a.get("last_progress"), "delegated to isolated worktree")
        self.assertNotIn(iid1, tb_after_a.get("linked_intention_ids") or [])

        # Also check worker_task_id + worker_status="queued" and busy set detection.
        life.chats.update(sub_cid, delegated_status="completed")
        self.assertFalse(life._has_active_bound_work(tid))
        life.busy.add(sub_cid)
        self.assertTrue(life._has_active_bound_work(tid))
        life.busy.discard(sub_cid)

        wrk_cid = "chat-worker-1"
        life.chats.ensure(wrk_cid, kind="new", title="Worker 1", place="harness-policy")
        life.chats.update(wrk_cid, worker_task_id=tid, worker_status="queued")
        self.assertTrue(life._has_active_bound_work(tid))
        # Archived chat must NOT count as active bound work.
        life.chats.update(wrk_cid, archived=True)
        self.assertFalse(life._has_active_bound_work(tid))

        # Case B: Non-invalidated pending room handoff delivery protects against cancel.
        add2 = life.intend(
            MAIN,
            {"op": "add", "what": "Wait for room delivery", "kind": "thread", "task_id": tid},
        )
        iid2 = add2["intended"]["id"]
        life._pending_handoff_meta["#act-handoff-1"] = {
            "task_id": tid,
            "room": "agent",
            "text": "Queued delivery report",
        }
        self.assertTrue(life._has_active_bound_work(tid))
        cancel_res = life.intend(MAIN, {"op": "cancel", "id": iid2, "note": "report queued to #agent"})
        self.assertEqual(cancel_res.get("cancelled"), iid2)
        tb_after_b = life.task_board.get(tid)
        self.assertIn(tb_after_b["state"], ("queued", "running"))
        self.assertEqual(tb_after_b.get("last_progress"), "report queued to #agent")
        self.assertNotIn(iid2, tb_after_b.get("linked_intention_ids") or [])

        # Case C: Once pending handoff is invalidated and no bound work remains, drop transitions to cancelled.
        life._pending_handoff_meta["#act-handoff-1"]["invalidated"] = True
        self.assertFalse(life._has_active_bound_work(tid))
        add3 = life.intend(
            MAIN,
            {"op": "add", "what": "Final cleanup thread", "kind": "thread", "task_id": tid},
        )
        iid3 = add3["intended"]["id"]
        life.intend(MAIN, {"op": "drop", "id": iid3})
        tb_after_c = life.task_board.get(tid)
        self.assertEqual(tb_after_c["state"], "cancelled")
        self.assertEqual(tb_after_c.get("result_summary"), "dropped in personal workspace")

    def test_06_private_intend_attaches_to_active_task_and_exposes_schema(self):
        # Verify MCP tool metadata exposes `task_id` and stays compact (< 1450 B).
        desc, schema = _LIFE_TOOL_METADATA["intend"]
        self.assertIn("task_id", schema["properties"])
        self.assertEqual(schema["properties"]["task_id"]["type"], "string")
        schema_bytes = len(json.dumps({"description": desc, "schema": schema}, ensure_ascii=False).encode("utf-8"))
        self.assertLess(schema_bytes, 1450)

        life, _ident, _commons, _room_agent, _now_box = self._make_life("neon-intend-attach")
        life.task_board.upsert(
            task_id="handoff-demo-active",
            task_name="Active handoff task",
            audience="room:agent",
            state="running",
            linked_intention_ids=["i-origin"],
        )
        life.task_board.upsert(
            task_id="handoff-demo-done",
            task_name="Completed task",
            audience="room:agent",
            state="completed",
        )
        life.task_board.upsert(
            task_id="handoff-demo-revoked",
            task_name="Revoked task",
            audience="room:agent",
            state="running",
        )
        life.task_board.revoke("handoff-demo-revoked", reason="owner stopped")

        # Attaching to an active non-revoked task stores task_id and adds intention id to linked_intention_ids.
        res_ok = life.intend(
            MAIN,
            {
                "op": "add",
                "what": "Follow-up work in place-harness-policy",
                "kind": "thread",
                "task_id": "handoff-demo-active",
            },
        )
        row_ok = res_ok["intended"]
        self.assertEqual(row_ok.get("task_id"), "handoff-demo-active")
        tb_active = life.task_board.get("handoff-demo-active")
        self.assertIn(row_ok["id"], tb_active.get("linked_intention_ids") or [])

        # Completed or revoked tasks are NOT attached.
        res_done = life.intend(
            MAIN,
            {"op": "add", "what": "Should not bind to done", "kind": "thread", "task_id": "handoff-demo-done"},
        )
        self.assertNotIn("task_id", res_done["intended"])

        res_rev = life.intend(
            MAIN,
            {"op": "add", "what": "Should not bind to revoked", "kind": "thread", "task_id": "handoff-demo-revoked"},
        )
        self.assertNotIn("task_id", res_rev["intended"])


if __name__ == "__main__":
    unittest.main()
