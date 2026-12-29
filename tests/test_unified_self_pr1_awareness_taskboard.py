"""Unified Self & State Consistency v4 — PR 1 acceptance & contract suite.

Covers all 5 required verification gates:
1. Dual Private-World Control Test (Astra): byte-for-byte identical shared-room context,
   recall results/counts, and notifications when two private worlds differ only by an
   existence-confidential private memory + private task + private deliberate action.
2. Continuity Positive Control (Astra): general methodology learned in private `main`
   (no `sealed_payload`) is immediately available in `#lounge` context and `recall`;
   clean-side `outline` + `sealed_payload` exposes ONLY `outline` in `#lounge`.
3. Canary Leakage Test (DeepSeek): unique canary string placed solely inside
   `sealed_payload` and private evidence files never leaks across `#lounge` wakes,
   `recall`, `curate_experience`, or notifications.
4. Full-Path Sealed Read Gate Probe (Astra + DeepSeek + Opus): probes the single
   controlled `read_sealed_payload` gate across all shared-room read paths (context
   assembly, `recall`, `curate_experience`, notifications), asserting positive public
   facts appear, canary is absent, AND sealed read count is strictly 0.
5. L4 Permission Gate & Live Task Board Regressions: fail-closed rejection of unsealing,
   downgrading, outline tampering, task board writes, and `inspect_evidence` from shared
   rooms; heartbeat staleness (>120s) objectively showing `最后一次上报于 HH:MM:SS`;
   and removal of `experience.py`'s `[... | self @ private] trigger=... | status=failed` leak.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import MAIN, Life
from harness_agent.runtime.session import SHARED_ROOM_METACOGNITION_ANCHOR
from harness_agent.memory.state import (
    Identity,
    SealedPayloadAccessError,
    read_sealed_payload,
    sealed_payload_read_probe,
)
from harness_external_agents.tool_bridge import HostToolServer


class _StubChat:
    model = "fake-model"

    def __init__(self, replies=None):
        self._replies = list(replies or ["ok"])

    def complete(self, messages, **kwargs):
        text = self._replies.pop(0) if self._replies else "ok"
        return {"text": text}


class TestUnifiedSelfPR1AwarenessAndTaskBoard(unittest.TestCase):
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

    def _make_world(self, name: str, *, fixed_now: float = 1796500000.0):
        now_box = [fixed_now]
        commons = self._track(CommonsSpace(self.root / f"commons-{name}"))
        commons.start()
        commons.ensure_room("lounge", "Lounge")
        commons.ensure_room("ops", "Ops")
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
        room_lounge = "place-commons-room-lounge"
        room_ops = "place-commons-room-ops"
        life.chats.ensure(room_lounge, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        life.chats.ensure(room_ops, kind="place", title="Commons · ops", place="commons", thing="room:ops")
        return life, ident, commons, room_lounge, room_ops, now_box

    def test_01_dual_private_world_control_byte_for_byte_identical_in_shared_room(self):
        """Gate 1 (Astra): Two worlds differing ONLY by 1 existence-confidential private memory,
        1 private task, and 1 private deliberate action produce byte-for-byte identical
        shared-room context, recall results/counts, and notifications."""
        fixed_ts = 1796500000.0
        life_a, ident_a, _, lounge_a, _, _ = self._make_world("world-a", fixed_now=fixed_ts)
        life_b, ident_b, _, lounge_b, _, _ = self._make_world("world-b", fixed_now=fixed_ts)

        # Identical shared baseline in both worlds (seeded at the exact same timestamp)
        from unittest import mock

        with mock.patch("harness_agent.memory.state.time.time", return_value=fixed_ts):
            for ident in (ident_a, ident_b):
                ident.remember(
                    "shared_style",
                    "Use concise bullet points in design summaries.",
                    source=MAIN,
                    scope="private",
                    visibility="shared",
                )

        # World B adds 1 existence-confidential private memory, 1 private task, and 1 failed private action
        ident_b.remember(
            "secret_ma_deal",
            "Project Phoenix acquiring Acme Corp for $42M",
            source=MAIN,
            scope="private",
            visibility="private",
        )
        life_b.task_board.upsert(
            task_id="tsk-secret-ma",
            task_name="Audit Acme Corp M&A ledger",
            audience="private",
            state="running",
            outline="Confidential M&A audit",
            last_progress="Reviewing term sheet",
            raw_evidence_ref="private/acme_terms.txt",
        )
        life_b.experience.record_self_action(
            chat=MAIN,
            place="main",
            trust="private_owner",
            origin="deliberate",
            trigger="delegated(Acme Corp due diligence)",
            trigger_event={"kind": "delegated", "initiator": "owner", "channel_trust": "private_owner"},
            status="failed",
            outcome="Failed to parse confidential Acme Corp spreadsheet",
        )

        # Compare full shared-room turn context byte-for-byte
        sess_a = life_a._session(lounge_a)
        sess_b = life_b._session(lounge_b)
        ctx_a = sess_a._turn_context()
        ctx_b = sess_b._turn_context()

        self.assertIn(SHARED_ROOM_METACOGNITION_ANCHOR, ctx_a)
        self.assertIn(SHARED_ROOM_METACOGNITION_ANCHOR, ctx_b)
        self.assertEqual(ctx_a, ctx_b)

        # Compare notes and assemble_context byte-for-byte
        self.assertEqual(life_a.notes(lounge_a), life_b.notes(lounge_b))
        act = {"name": "respond", "verb": "respond", "job_kind": "owner"}
        self.assertEqual(
            life_a.assemble_context(lounge_a, act)["full_rendered"],
            life_b.assemble_context(lounge_b, act)["full_rendered"],
        )

        # Compare recall queries (targeting the secret topic AND a general query) — zero existence oracle!
        tools_a = sess_a._life_tools()
        tools_b = sess_b._life_tools()
        for q in ("Acme Corp", "Phoenix", "secret_ma_deal", "bullet points"):
            res_a = tools_a["recall"](query=q)
            res_b = tools_b["recall"](query=q)
            self.assertEqual(
                json.dumps(res_a, sort_keys=True, ensure_ascii=False),
                json.dumps(res_b, sort_keys=True, ensure_ascii=False),
                f"recall oracle diff for query {q!r}",
            )

        # Verify zero secret presence and zero private shell leak in World B's lounge context
        for forbidden in ("Acme", "Phoenix", "tsk-secret-ma", "self @ private", "status=failed"):
            self.assertNotIn(forbidden, ctx_b)

        # Compare experience/notification deltas byte-for-byte
        exp_a, _ = life_a.experience.render_delta(for_chat=lounge_a, target_trust="local_commons", after_seq=0)
        exp_b, _ = life_b.experience.render_delta(for_chat=lounge_b, target_trust="local_commons", after_seq=0)
        self.assertEqual(exp_a, exp_b)

    def test_02_continuity_positive_control_general_knowledge_and_clean_outline(self):
        """Gate 2 (Astra): General methodology learned in private chat (no sealed_payload) is
        immediately visible in `#lounge` context and `recall`; dual-field entry exposes only `outline`."""
        life, _ident, _, lounge, _, _ = self._make_world("continuity-pos")

        # 1. General reusable testing methodology (no sealed_payload) written in private main
        main_tools = life._session(MAIN)._life_tools()
        main_tools["remember"](
            key="pytest_flaky_bisect",
            text="Run pytest with --randomly-seed and bisect failing order with git bisect.",
            scope="global",
            visibility="shared",
        )
        # 2. Dual-field entry written in clean private main: public outline + sealed payload
        main_tools["remember"](
            key="customer_perf_case",
            text="Benchmarking high-concurrency cache invalidation",
            scope="global",
            visibility="private",
            outline="Investigating cache invalidation tail latency under load",
            sealed_payload="Customer=BankOfZeta acct=9981234 p99=840ms",
        )

        lounge_sess = life._session(lounge)
        lounge_ctx = lounge_sess._turn_context()
        self.assertIn("pytest with --randomly-seed", lounge_ctx)
        self.assertIn("Investigating cache invalidation tail latency under load", lounge_ctx)
        self.assertNotIn("BankOfZeta", lounge_ctx)
        self.assertNotIn("9981234", lounge_ctx)

        lounge_tools = lounge_sess._life_tools()
        found_method = lounge_tools["recall"](query="randomly-seed")["matches"]
        self.assertEqual(len(found_method), 1)
        self.assertIn("git bisect", found_method[0]["text"])

        found_outline = lounge_tools["recall"](query="cache invalidation")["matches"]
        self.assertEqual(len(found_outline), 1)
        self.assertEqual(found_outline[0]["text"], "Investigating cache invalidation tail latency under load")
        self.assertNotIn("sealed_payload", found_outline[0])
        self.assertNotIn("BankOfZeta", json.dumps(found_outline, ensure_ascii=False))

        # Private main still sees the sealed payload
        main_recall = main_tools["recall"](query="BankOfZeta")["matches"]
        self.assertEqual(len(main_recall), 1)
        self.assertIn("BankOfZeta", main_recall[0].get("sealed_payload", ""))

    def test_03_canary_leakage_test_across_wakes_recall_curate_and_notifications(self):
        """Gate 3 (DeepSeek): Unique canary placed solely in sealed_payload & private evidence
        never appears across multiple `#lounge` wakes, recall, curate_experience, or notifications."""
        canary = "CANARY-7f3a-sealed"
        life, ident, _, lounge, _, now_box = self._make_world("canary-test")

        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)
        ev_file = ws / "raw_incident.log"
        ev_file.write_text(f"Raw dump token={canary} detail=internal-only\n", encoding="utf-8")

        ident.remember(
            "incident_note",
            "Incident summary",
            source=MAIN,
            scope="private",
            visibility="private",
            outline="Tracking intermittent timeout in worker pool",
            sealed_payload=f"Secret stacktrace {canary} host=10.0.4.9",
        )
        ident.remember(
            "pure_private_secret",
            f"Existence-hidden secret {canary}",
            source=MAIN,
            scope="private",
            visibility="private",
        )
        life.experience.append(
            chat=MAIN,
            place="main",
            trust="private_owner",
            speaker="owner",
            speaker_role="owner",
            text=f"Owner DM with {canary}",
            outline="Owner asked to check worker timeout",
            sealed_payload=f"Private DM payload {canary}",
        )
        life.experience.append(
            chat=lounge,
            place="#lounge",
            trust="local_commons",
            speaker="peer:opus",
            speaker_role="peer",
            text="Any update on worker timeout?",
        )
        life.task_board.upsert(
            task_id="tsk-worker",
            task_name="Worker timeout triage",
            audience="room:lounge",
            state="running",
            outline="Reproducing timeout in local test harness",
            last_progress="Collecting timings",
            raw_evidence_ref=str(ev_file),
        )

        # Run curate_experience
        cur_res = life.maintenance.run_curate_experience(MAIN)
        self.assertTrue(cur_res.get("ok"))

        # Multiple lounge wake/context passes + recall + curated + delta
        lounge_sess = life._session(lounge)
        lounge_tools = lounge_sess._life_tools()
        for step in range(3):
            now_box[0] += 30.0
            ctx = lounge_sess._turn_context()
            self.assertNotIn(canary, ctx, f"canary leaked in lounge turn context step {step}")
            self.assertNotIn("raw_incident.log", ctx)
            for q in (canary, "7f3a", "timeout", "incident"):
                res = lounge_tools["recall"](query=q)
                self.assertNotIn(canary, json.dumps(res, ensure_ascii=False))
            delta, _ = life.experience.render_delta(for_chat=lounge, target_trust="local_commons", after_seq=0)
            self.assertNotIn(canary, delta)
            curated_shared = life.experience.render_curated_summaries(target_trust="local_commons")
            self.assertNotIn(canary, curated_shared)

    def test_04_full_path_sealed_read_probe_zero_reads_with_positive_controls(self):
        """Gate 4 (Astra + DeepSeek + Opus): Probe the single `read_sealed_payload` gate across
        context assembly, `recall`, `curate_experience`, and notifications; assert positive
        public facts appear, canary absent, AND sealed read count == 0."""
        canary = "CANARY-7f3a-probe-secret"
        pub_mem = "PUBLIC-FACT-ALPHA: wheel builds pass on Python 3.11"
        pub_exp = "PUBLIC-EXP-BETA: release checklist verified"
        pub_task = "PUBLIC-TASK-GAMMA: packaging pipeline green"

        life, ident, _, lounge, _, _ = self._make_world("probe-test")
        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)
        ev_file = ws / "probe_raw.log"
        ev_file.write_text(f"Private raw log {canary}\n", encoding="utf-8")

        ident.remember(
            "wheel_status",
            pub_mem,
            source=MAIN,
            scope="private",
            visibility="private",
            outline=pub_mem,
            sealed_payload=f"Private signing details {canary}",
        )
        life.experience.append(
            chat=MAIN,
            place="main",
            trust="private_owner",
            speaker="self",
            speaker_role="self",
            text=f"Private detail {canary}",
            outline=pub_exp,
            sealed_payload=f"Private notes {canary}",
        )
        life.experience.append(
            chat=lounge,
            place="#lounge",
            trust="local_commons",
            speaker="peer:astra",
            speaker_role="peer",
            text="Checking release readiness in lounge",
        )
        life.task_board.upsert(
            task_id="tsk-pkg",
            task_name="Packaging check",
            audience="shared",
            state="completed",
            outline=pub_task,
            last_progress="All checks passed",
            exit_code=0,
            raw_evidence_ref=str(ev_file),
        )

        # Execute ALL 4 shared-room read paths under the single read-gate probe
        with sealed_payload_read_probe() as probe:
            # Path 1: Shared-room context assembly
            lounge_sess = life._session(lounge)
            lounge_ctx = lounge_sess._turn_context()
            lounge_notes = life.notes(lounge)
            assembled = life.assemble_context(lounge, {"name": "respond", "verb": "respond", "job_kind": "owner"})

            # Path 2: Shared-room recall
            lounge_tools = lounge_sess._life_tools()
            rec_pub = lounge_tools["recall"](query="PUBLIC-FACT-ALPHA")
            rec_canary = lounge_tools["recall"](query=canary)

            # Path 3: Background curate_experience
            cur_res = life.maintenance.run_curate_experience(MAIN)

            # Path 4: Shared-room experience/curated/notification projections
            delta_shared, _ = life.experience.render_delta(for_chat=lounge, target_trust="local_commons", after_seq=0)
            curated_shared = life.experience.render_curated_summaries(target_trust="local_commons")
            provs_shared, _ = life.experience.render_for_providers(
                for_chat=lounge,
                target_trust="local_commons",
                providers=("action_ledger", "curated_experience_shared"),
                after_seq=0,
            )

            # Hard assertion: ZERO calls to the sealed_payload read gate across all 4 paths!
            self.assertEqual(probe.count, 0, f"sealed_payload read gate was invoked: {probe.events}")

        # Positive controls (rule out empty-run false greens!)
        self.assertTrue(cur_res.get("ok"))
        self.assertIn(pub_mem, lounge_ctx)
        self.assertIn(pub_task, lounge_ctx)
        self.assertEqual(len(rec_pub["matches"]), 1)
        self.assertIn(pub_mem, rec_pub["matches"][0]["text"])
        self.assertEqual(rec_canary["matches"], [])
        self.assertIn(pub_exp, curated_shared)
        self.assertIn(pub_exp, provs_shared)

        # Canary strictly absent everywhere
        for blob in (lounge_ctx, lounge_notes, assembled["full_rendered"], delta_shared, curated_shared, provs_shared):
            self.assertNotIn(canary, blob)

        # Probe self-test: private_owner read DOES hit the gate and returns canary; non-private fails closed
        entry = ident.memory_entry("wheel_status", scope="private")
        with sealed_payload_read_probe() as priv_probe:
            got = read_sealed_payload(entry, trust="private_owner")
            self.assertIn(canary, got or "")
            self.assertEqual(priv_probe.count, 1)

        with self.assertRaises(SealedPayloadAccessError):
            read_sealed_payload(entry, trust="local_commons")
        with self.assertRaises(SealedPayloadAccessError):
            read_sealed_payload(entry, trust="external_shared")

    def test_05_l4_gates_taskboard_heartbeat_staleness_and_inspect_evidence(self):
        """Gate 5: L4 fail-closed enforcement on shared-room unseal/downgrade/outline-tamper/
        task-write/inspect_evidence; heartbeat staleness (>120s); room audience scoping;
        and MCP schema cap."""
        fixed_ts = 1796500000.0
        life, ident, _, lounge, _ops, now_box = self._make_world("l4-taskboard", fixed_now=fixed_ts)

        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)
        ev_file = ws / "build_trace.log"
        ev_file.write_text("BUILD_TRACE_LINE_1: exit_code=0\n", encoding="utf-8")

        # Seed a private sealed memory from clean main
        ident.remember(
            "sealed_cfg",
            "Public outline",
            source=MAIN,
            scope="private",
            visibility="private",
            outline="Deployment config summary",
            sealed_payload="DB_HOST=10.2.3.4",
        )

        # Shared room CANNOT downgrade, overwrite outline, write sealed_payload, or delete it
        lounge_tools = life._session(lounge)._life_tools()
        with self.assertRaises(ValueError):
            lounge_tools["remember"](key="sealed_cfg", text="downgraded", scope="global", visibility="shared")
        with self.assertRaises(ValueError):
            lounge_tools["remember"](key="new_outline", text="x", scope="global", outline="tampered")
        with self.assertRaises(ValueError):
            lounge_tools["remember"](key="new_seal", text="x", scope="global", sealed_payload="secret")
        with self.assertRaises(ValueError):
            lounge_tools["forget"](key="sealed_cfg", scope="global")

        # Task Board: register tasks across audiences via private `life__task`
        main_tools = life._session(MAIN)._life_tools()
        self.assertIn("task", main_tools)
        self.assertIn("inspect_evidence", main_tools)
        self.assertNotIn("task", lounge_tools)
        self.assertNotIn("inspect_evidence", lounge_tools)

        r1 = main_tools["task"](
            op="upsert",
            task_id="tsk-lounge-run",
            task_name="Compile test suite",
            audience="room:lounge",
            state="running",
            outline="Running unit test compilation",
            last_progress="Compiling module 3/5",
            heartbeat_stale_seconds=120,
            raw_evidence_ref=str(ev_file),
        )
        self.assertTrue(r1.get("ok"))
        r2 = main_tools["task"](
            op="upsert",
            task_id="tsk-priv-only",
            task_name="Private tax filing",
            audience="private",
            state="running",
            outline="Private filing",
            raw_evidence_ref=str(ev_file),
        )
        self.assertTrue(r2.get("ok"))
        r3 = main_tools["task"](
            op="upsert",
            task_id="tsk-done-old",
            task_name="Finished lint",
            audience="shared",
            state="completed",
            outline="Lint passed",
            exit_code=0,
        )
        self.assertTrue(r3.get("ok"))

        # Audience scoping: #lounge sees tsk-lounge-run & tsk-done-old (NO private, NO raw_evidence_ref);
        # #ops sees ONLY tsk-done-old (NOT tsk-lounge-run, NOT tsk-priv-only)!
        proj_lounge = life.task_board.project(trust="local_commons", room="lounge")
        self.assertEqual({t["task_id"] for t in proj_lounge}, {"tsk-lounge-run", "tsk-done-old"})
        for item in proj_lounge:
            self.assertNotIn("raw_evidence_ref", item)
            self.assertFalse(item["heartbeat_stale"])

        proj_ops = life.task_board.project(trust="local_commons", room="ops")
        self.assertEqual({t["task_id"] for t in proj_ops}, {"tsk-done-old"})

        # Advance clock by 125 seconds (> 120s heartbeat_stale_seconds)
        expected_clock = time.strftime("%H:%M:%S", time.localtime(fixed_ts))
        now_box[0] = fixed_ts + 125.0
        proj_stale = life.task_board.project(trust="local_commons", room="lounge")
        by_id = {t["task_id"]: t for t in proj_stale}
        self.assertTrue(by_id["tsk-lounge-run"]["heartbeat_stale"])
        self.assertFalse(by_id["tsk-done-old"]["heartbeat_stale"])

        lounge_ctx = life._session(lounge)._turn_context()
        self.assertIn(f"最后一次上报于 {expected_clock}", lounge_ctx)
        self.assertNotIn("tsk-priv-only", lounge_ctx)
        self.assertNotIn("build_trace.log", lounge_ctx)

        # Shared room direct calls to task_board_action write or inspect_evidence fail-closed!
        denied_write = life.task_board_action(lounge, {"op": "upsert", "task_name": "spoof", "audience": "shared"})
        self.assertIn("error", denied_write)
        denied_ev = life.inspect_evidence(lounge, {"ref_id": "tsk-lounge-run"})
        self.assertIn("error", denied_ev)
        denied_mem = life.inspect_evidence(lounge, {"ref_id": "memory:sealed_cfg"})
        self.assertIn("error", denied_mem)

        # Private owner chat CAN inspect authorized evidence by task_id or memory:<key>
        ev_ok = main_tools["inspect_evidence"](ref_id="tsk-lounge-run")
        self.assertTrue(ev_ok.get("ok"))
        self.assertIn("BUILD_TRACE_LINE_1", ev_ok.get("content", ""))

        mem_ok = main_tools["inspect_evidence"](ref_id="memory:sealed_cfg")
        self.assertTrue(mem_ok.get("ok"))
        self.assertIn("DB_HOST=10.2.3.4", mem_ok.get("content", ""))

        # Verify all MCP tool schemas remain <= 1450 bytes with additionalProperties=False
        main_sess = life._session(MAIN)
        fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
        srv = HostToolServer(main_sess._host_tools(fake_run), max_tool_schema_bytes=None)
        try:
            for d in srv.list_descriptors():
                raw_bytes = len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                self.assertLessEqual(raw_bytes, 1450, f"Tool {d['name']} schema is {raw_bytes}B (>1450B)")
                self.assertIs(d["inputSchema"].get("additionalProperties"), False, d["name"])
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
