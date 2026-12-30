"""Regression and contract tests for Round 3 replay truthfulness:

1. Privacy-safe recording of real `owner.message` turns into `decision-trace.jsonl`
   (including `from_owner`, compact `facts`, error classification, and zero body-text leakage)
   so both `replay_check` and `tree_evolve(op="preview")` replay real historical owner turns.
2. Compact real Blackboard `facts` snapshots on newly written traces + local clock derivation
   (`hour`, `weekday`, `is_weekend`) on legacy rows without fabricating defaults for unrecorded
   facts.
3. Kleene strong 3-valued logic (`holds_tri`: True / False / None=Unknown) across `not`, `all`,
   and `any` in `replay_check` and `tree_evolve(op="preview")` (`no_silent_state_folding`,
   `undetermined_count`, `missing_facts`, MCP schema <= 1450 bytes).
4. Separating `decision == "error"` (+ `error_kind`) from true `silent_done` idle no-ops in
   `_record_wake_trace`, `PolicyCompiler.distill`, and `PolicyCompiler.recent_wake_summary`,
   including breaking consecutive streaks across large time gaps.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Job, Life
from harness_agent.tree.policy_compiler import (
    TRACE_SNAPSHOT_FACTS,
    _trace_to_view,
    classify_error_kind,
    replay_check,
)
from harness_agent.tree.reactions import holds, holds_tri
from harness_agent.memory.state import Identity
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES, HostToolServer


def _byte_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


class _DummyChat:
    model = "fake-model"

    def complete(self, system, messages, **kwargs):
        return type("Reply", (), {"text": "ok", "usage": {}, "seconds": 0.01})()


class _FakePlace:
    def __init__(self, pid: str, kind: str = "folder"):
        self.id = pid
        self.kind = kind
        self.row = {"id": pid, "kind": kind, "title": pid}

    def close(self):
        return None


class TestKleeneThreeValuedLogic(unittest.TestCase):
    """Exact truth-table contracts for `holds_tri` while preserving live `holds` semantics."""

    def test_kleene_truth_tables_for_not_all_and_any(self):
        view_missing = {"event": {"kind": "folder.changed", "scope": "world"}, "facts": {"hour": 15}}
        c_true = {"fact": "hour", "is": 15}
        c_false = {"fact": "hour", "is": 22}
        c_unk = {"fact": "busy", "is": True}

        # Primitive evaluations
        self.assertIs(holds_tri(c_true, view_missing), True)
        self.assertIs(holds_tri(c_false, view_missing), False)
        missing: set[str] = set()
        self.assertIsNone(holds_tri(c_unk, view_missing, missing_out=missing))
        self.assertEqual(missing, {"busy"})

        # Live holds() remains strictly unchanged (2-valued boolean)
        self.assertIs(holds(c_unk, view_missing), False)
        self.assertIs(holds({"not": c_unk}, view_missing), True)

        # Kleene NOT: True->False, False->True, Unknown->Unknown (NEVER True!)
        self.assertIs(holds_tri({"not": c_true}, view_missing), False)
        self.assertIs(holds_tri({"not": c_false}, view_missing), True)
        missing_not: set[str] = set()
        self.assertIsNone(holds_tri({"not": c_unk}, view_missing, missing_out=missing_not))
        self.assertEqual(missing_not, {"busy"})

        # Kleene ALL (3x3 commutative truth table)
        self.assertIs(holds_tri({"all": [c_true, c_true]}, view_missing), True)
        self.assertIs(holds_tri({"all": [c_true, c_false]}, view_missing), False)
        self.assertIs(holds_tri({"all": [c_false, c_true]}, view_missing), False)
        self.assertIs(holds_tri({"all": [c_false, c_false]}, view_missing), False)
        self.assertIs(holds_tri({"all": [c_false, c_unk]}, view_missing), False)
        m_all_f: set[str] = set()
        self.assertIs(holds_tri({"all": [c_unk, c_false]}, view_missing, missing_out=m_all_f), False)
        self.assertEqual(m_all_f, set())  # Determined False must not pollute missing_out
        self.assertIsNone(holds_tri({"all": [c_true, c_unk]}, view_missing))
        self.assertIsNone(holds_tri({"all": [c_unk, c_true]}, view_missing))
        self.assertIsNone(holds_tri({"all": [c_unk, {"fact": "battery", "below": 20}]}, view_missing))

        # Kleene ANY (3x3 commutative truth table)
        self.assertIs(holds_tri({"any": [c_true, c_true]}, view_missing), True)
        self.assertIs(holds_tri({"any": [c_true, c_false]}, view_missing), True)
        self.assertIs(holds_tri({"any": [c_false, c_true]}, view_missing), True)
        self.assertIs(holds_tri({"any": [c_false, c_false]}, view_missing), False)
        self.assertIs(holds_tri({"any": [c_true, c_unk]}, view_missing), True)
        m_any_t: set[str] = set()
        self.assertIs(holds_tri({"any": [c_unk, c_true]}, view_missing, missing_out=m_any_t), True)
        self.assertEqual(m_any_t, set())  # Determined True must not pollute missing_out
        self.assertIsNone(holds_tri({"any": [c_false, c_unk]}, view_missing))
        self.assertIsNone(holds_tri({"any": [c_unk, c_false]}, view_missing))
        m_any_uu: set[str] = set()
        self.assertIsNone(
            holds_tri({"any": [c_unk, {"fact": "battery", "below": 20}]}, view_missing, missing_out=m_any_uu)
        )
        self.assertEqual(m_any_uu, {"busy", "battery"})

        # Explicit None value present in facts is NOT missing
        view_present_none = {"event": None, "facts": {"chat_place": None}}
        self.assertIs(holds_tri({"fact": "chat_place", "is": None}, view_present_none), True)
        self.assertIs(holds_tri({"fact": "chat_place", "exists": False}, view_present_none), True)

    def test_legacy_trace_to_view_derives_clock_and_omits_unrecorded_facts(self):
        # Saturday 2026-12-05 23:15:00 local time
        sat_night = datetime(2026, 12, 5, 23, 15, 0).timestamp()
        legacy_row = {
            "time": sat_night,
            "chat": MAIN,
            "place": "repo",
            "event_kind": "folder.changed",
            "scope": "world",
            "decision": "silent_done",
        }
        view = _trace_to_view(legacy_row)
        facts = view["facts"]
        self.assertEqual(facts["hour"], 23)
        self.assertEqual(facts["weekday"], 5)
        self.assertTrue(facts["is_weekend"])
        self.assertEqual(facts["chat_place"], "repo")
        # Must NOT fabricate defaults for unrecorded facts
        for unrecorded in ("busy", "asleep", "paused", "owner_active", "has_pending_work", "chat_busy"):
            self.assertNotIn(unrecorded, facts)

    def test_replay_check_no_silent_state_folding_and_not_missing_fact_guard(self):
        # 20 legacy traces with NO recorded facts (reproduces DeepSeek blind spot #2 and #3)
        t_night = datetime(2026, 12, 5, 23, 15, 0).timestamp()
        t_day = datetime(2026, 12, 5, 14, 0, 0).timestamp()
        legacy_rows = [
            {
                "time": t_night if i < 10 else t_day,
                "chat": MAIN,
                "place": "repo",
                "event_kind": "folder.changed",
                "scope": "world",
                "decision": "silent_done",
            }
            for i in range(20)
        ]

        # 1. Negated missing fact: MUST return undetermined=20, matched=0, ok=False (NEVER 20/20!)
        res_not = replay_check({"not": {"fact": "busy", "is": True}}, {"nothing": True}, legacy_rows)
        self.assertFalse(res_not["ok"])
        self.assertEqual(res_not["matched"], 0)
        self.assertEqual(res_not["undetermined_count"], 20)
        self.assertEqual(res_not["missing_facts"], ["busy"])
        self.assertIn("undetermined", res_not["reason"])

        # 2. Positive missing fact: MUST NOT silently pass with matched=0, ok=True!
        res_pos = replay_check({"fact": "busy", "is": True}, {"nothing": True}, legacy_rows)
        self.assertFalse(res_pos["ok"])
        self.assertEqual(res_pos["matched"], 0)
        self.assertEqual(res_pos["undetermined_count"], 20)
        self.assertEqual(res_pos["missing_facts"], ["busy"])

        # 3. Time-based rule on legacy rows: hour derived from `time` -> exact 10/10 match!
        res_hour = replay_check(
            {"all": [{"event": "folder.changed"}, {"fact": "hour", "gte": 22}]},
            {"nothing": True},
            legacy_rows,
        )
        self.assertTrue(res_hour["ok"])
        self.assertEqual(res_hour["matched"], 10)
        self.assertEqual(res_hour["agreed"], 10)
        self.assertEqual(res_hour["undetermined_count"], 0)
        self.assertEqual(res_hour["missing_facts"], [])


class TestReplayTruthfulnessEndToEnd(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self.now = datetime(2026, 12, 4, 15, 0, 0).timestamp()
        self.identity = Identity("neon")
        self.life = Life(
            self.identity,
            model=lambda *a, **k: _DummyChat(),
            clock=lambda: self.now,
            orient_on_start=False,
        )
        self.life.places["repo"] = _FakePlace("repo", kind="folder")
        self.life.places["commons"] = _FakePlace("commons", kind="space")

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def test_owner_message_recorded_privacy_safely_and_replayed(self):
        secret_prompt = "TOP_SECRET_OWNER_PROMPT_DO_NOT_LEAK_98765"
        secret_reply = "TOP_SECRET_REPLY_BODY_DO_NOT_LEAK_54321"
        fake_sess = mock.Mock()
        fake_sess.turn = mock.Mock(return_value=secret_reply)

        with mock.patch.object(self.life, "_session", return_value=fake_sess):
            self.life._run(MAIN, Job("owner", MAIN, text=secret_prompt, channel="desktop"))

        traces = self.life.compiler.trace.read()
        self.assertEqual(len(traces), 1)
        row = traces[0]
        self.assertEqual(row["event_kind"], "owner.message")
        self.assertEqual(row["scope"], "owner")
        self.assertTrue(row["addressed"])
        self.assertTrue(row["from_owner"])
        self.assertEqual(row["trigger_node"], "owner_message")
        self.assertEqual(row["decision"], "replied")
        self.assertEqual(row.get("data"), {"channel": "desktop"})
        # Real compact facts snapshot recorded
        self.assertIsInstance(row.get("facts"), dict)
        for key in ("hour", "weekday", "is_weekend", "busy", "asleep", "proactive_mode", "owner_active"):
            self.assertIn(key, row["facts"])

        # Privacy invariant: neither owner message body nor assistant reply ever enters decision-trace.jsonl
        raw_file = self.life.compiler.trace.path.read_text(encoding="utf-8")
        self.assertNotIn(secret_prompt, raw_file)
        self.assertNotIn(secret_reply, raw_file)

        # Owner turn that raises an exception records decision="error" + error_kind without leaking text
        err_sess = mock.Mock()
        err_sess.turn = mock.Mock(
            side_effect=RuntimeError(
                'OpenRouter did not answer: Provider HTTP 400: '
                '"This endpoint\'s maximum context length is 1048576 tokens."'
            )
        )
        with mock.patch.object(self.life, "_session", return_value=err_sess):
            with self.assertRaises(RuntimeError):
                self.life._run(MAIN, Job("owner", MAIN, text=secret_prompt))

        traces = self.life.compiler.trace.read()
        self.assertEqual(len(traces), 2)
        self.assertEqual(traces[1]["event_kind"], "owner.message")
        self.assertTrue(traces[1]["from_owner"])
        self.assertEqual(traces[1]["decision"], "error")
        self.assertEqual(traces[1]["error_kind"], "context_overflow")
        raw_file_after = self.life.compiler.trace.path.read_text(encoding="utf-8")
        self.assertNotIn(secret_prompt, raw_file_after)

        # replay_check now replays REAL historical owner.message turns (NOT matched=0!)
        gate = replay_check({"event": "owner.message"}, {"wake": True}, [traces[0]])
        self.assertTrue(gate["ok"])
        self.assertEqual(gate["matched"], 1)
        self.assertEqual(gate["agreed"], 1)
        self.assertEqual(gate["undetermined_count"], 0)

        # tree_evolve(op="preview") replays real historical owner.message traces cleanly
        prev = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "name": "mute_repo_changes",
                "about": "mute routine repo changes",
                "when": {"event": "folder.changed", "place": "repo"},
                "do": {"nothing": True},
                "parent": "paced_own",
                "before": "unhandled_world",
            },
        )
        self.assertTrue(prev["valid"])
        self.assertEqual(prev["replayed_events"], 2)
        self.assertEqual(prev["owner_events_affected"], 0)
        self.assertTrue(prev["owner_message_protected"])
        self.assertEqual(prev["undetermined_count"], 0)
        self.assertEqual(prev["missing_facts"], [])

    def test_preview_reports_undetermined_and_missing_facts_without_false_matches(self):
        # Seed 3 legacy folder.changed traces + 2 legacy commons.message traces (NO `facts` dict)
        for i in range(3):
            self.life.compiler.trace.append({
                "time": self.now - (i + 1) * 300,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "unhandled_world",
                "event_kind": "folder.changed",
                "scope": "world",
                "addressed": False,
                "decision": "silent_done",
            })
        for i in range(2):
            self.life.compiler.trace.append({
                "time": self.now - (i + 1) * 120,
                "chat": MAIN,
                "place": "commons",
                "trigger_node": "unhandled_world",
                "event_kind": "commons.message",
                "scope": "world",
                "addressed": False,
                "decision": "silent_done",
            })

        # Candidate referencing `not(busy is True)` on legacy traces missing `busy`:
        # MUST NOT falsely match or absorb the 3 folder.changed rows; commons.message is False AND Unknown = False.
        res_legacy = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "name": "mute_repo_when_not_busy",
                "about": "mute repo changes when not busy",
                "when": {
                    "all": [
                        {"event": "folder.changed", "place": "repo"},
                        {"not": {"fact": "busy", "is": True}},
                    ]
                },
                "do": {"nothing": True},
                "parent": "paced_own",
                "before": "unhandled_world",
            },
        )
        self.assertTrue(res_legacy["valid"])
        self.assertEqual(res_legacy["replayed_events"], 5)
        self.assertEqual(res_legacy["changed_count"], 0)
        self.assertEqual(res_legacy["newly_absorbed_count"], 0)
        self.assertEqual(res_legacy["undetermined_count"], 3)
        self.assertEqual(res_legacy["missing_facts"], ["busy"])

        # Now test on modern traces WITH recorded facts (2 busy=False, 1 busy=True)
        self.life.compiler.trace.path.unlink(missing_ok=True)
        base_facts = {
            "asleep": False,
            "paused": False,
            "pace_ok": True,
            "proactive_mode": "on",
            "learning_mode": "on",
            "chat_busy": False,
            "place_thread_busy": False,
            "owner_active": False,
            "working_in": [],
        }
        for idx, is_busy in enumerate((False, False, True)):
            self.life.compiler.trace.append({
                "time": self.now - (idx + 1) * 120,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "unhandled_world",
                "event_kind": "folder.changed",
                "scope": "world",
                "addressed": False,
                "decision": "silent_done",
                "facts": {**base_facts, "busy": is_busy},
            })

        res_modern = self.life.tree_evolve(
            MAIN,
            {
                "op": "preview",
                "name": "mute_repo_when_not_busy",
                "about": "mute repo changes when not busy",
                "when": {
                    "all": [
                        {"event": "folder.changed", "place": "repo"},
                        {"not": {"fact": "busy", "is": True}},
                    ]
                },
                "do": {"nothing": True},
                "parent": "paced_own",
                "before": "unhandled_world",
            },
        )
        self.assertTrue(res_modern["valid"])
        self.assertEqual(res_modern["replayed_events"], 3)
        self.assertEqual(res_modern["undetermined_count"], 0)
        self.assertEqual(res_modern["missing_facts"], [])
        self.assertEqual(res_modern["changed_count"], 2)
        self.assertEqual(res_modern["newly_absorbed_count"], 2)

        # MCP schema for life__tree_evolve remains strictly <= 1450 bytes
        sess = self.life._session(MAIN)
        host_tools = sess._host_tools(type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})())
        srv = HostToolServer(host_tools, max_tool_schema_bytes=None)
        try:
            descs = {d["name"]: d for d in srv.list_descriptors()}
        finally:
            srv.close()
        self.assertLessEqual(_byte_len(descs["life__tree_evolve"]), DEFAULT_MAX_TOOL_SCHEMA_BYTES)

    def test_wake_trace_records_facts_and_separates_errors_from_silent_done(self):
        # 1. Normal quiet wake records real compact facts + decision="silent_done"
        quiet_sess = mock.Mock()
        quiet_sess.wake = mock.Mock(return_value="")
        quiet_sess._wake_delivered_texts = None
        quiet_sess._silent_tool_note = None
        ev_folder = {"kind": "folder.changed", "scope": "world", "place": "repo", "addressed": False, "data": {}}
        with mock.patch.object(self.life, "_session", return_value=quiet_sess):
            self.life._run(
                MAIN,
                Job("wake", MAIN, why=["changed"], whose="own", node="unhandled_world", trigger_events=[ev_folder]),
            )

        # 2. Failed wake turns record decision="error" + classified error_kind (NEVER silent_done!)
        err_sess_ctx = mock.Mock()
        err_sess_ctx.wake = mock.Mock(
            side_effect=RuntimeError("Provider HTTP 400: maximum context length exceeded")
        )
        with mock.patch.object(self.life, "_session", return_value=err_sess_ctx):
            with self.assertRaises(RuntimeError):
                self.life._run(
                    MAIN,
                    Job("wake", MAIN, why=["changed"], whose="own", node="unhandled_world", trigger_events=[ev_folder]),
                )

        err_sess_http = mock.Mock()
        err_sess_http.wake = mock.Mock(side_effect=RuntimeError("Provider HTTP 502 Bad Gateway"))
        with mock.patch.object(self.life, "_session", return_value=err_sess_http):
            with self.assertRaises(RuntimeError):
                self.life._run(
                    MAIN,
                    Job("wake", MAIN, why=["changed"], whose="own", node="unhandled_world", trigger_events=[ev_folder]),
                )

        traces = self.life.compiler.trace.read()
        self.assertEqual(len(traces), 3)
        self.assertEqual(traces[0]["decision"], "silent_done")
        self.assertNotIn("error_kind", traces[0])
        self.assertIsInstance(traces[0].get("facts"), dict)
        for required_fact in ("hour", "weekday", "is_weekend", "busy", "has_pending_work", "idle_settled",
                              "fault_backoff_active", "chat_others", "room_addressed_other", "asleep",
                              "paused", "pace_ok", "proactive_mode", "learning_mode", "owner_active", "working_in"):
            self.assertIn(required_fact, traces[0]["facts"])
        self.assertEqual(traces[1]["decision"], "error")
        self.assertEqual(traces[1]["error_kind"], "context_overflow")
        self.assertEqual(traces[2]["decision"], "error")
        self.assertEqual(traces[2]["error_kind"], "http_error")

        # 3. PolicyCompiler.distill MUST NOT compile a mute rule out of error turns
        for _ in range(4):
            self.life.compiler.trace.append({
                "time": self.now,
                "chat": MAIN,
                "place": "commons",
                "trigger_node": "unhandled_world",
                "event_kind": "commons.message",
                "scope": "world",
                "addressed": False,
                "decision": "error",
                "error_kind": "context_overflow",
            })
        distilled = self.life.compiler.distill()
        self.assertEqual(distilled["compiled"], [])

    def test_recent_wake_summary_separates_errors_and_breaks_streaks_on_time_gaps(self):
        t0 = self.now - 6 * 3600
        # Burst 1: 5 consecutive context_overflow errors spaced 2 minutes apart
        for i in range(5):
            self.life.compiler.trace.append({
                "time": t0 + i * 120,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "active_idle",
                "event_kind": "world.idle",
                "scope": "world",
                "decision": "error",
                "error_kind": "context_overflow",
            })
        # Burst 2: 3 consecutive silent_done turns spaced 5 minutes apart
        t_silent1 = t0 + 1800
        for i in range(3):
            self.life.compiler.trace.append({
                "time": t_silent1 + i * 300,
                "chat": MAIN,
                "place": "repo",
                "trigger_node": "unhandled_world",
                "event_kind": "folder.changed",
                "scope": "world",
                "decision": "silent_done",
            })
        # Large 2-hour gap (> 30 min) -> isolated silent_done MUST NOT merge into Burst 2!
        t_isolated = t_silent1 + 600 + 7200
        self.life.compiler.trace.append({
            "time": t_isolated,
            "chat": MAIN,
            "place": "repo",
            "trigger_node": "unhandled_world",
            "event_kind": "folder.changed",
            "scope": "world",
            "decision": "silent_done",
        })
        # Large 2-hour gap -> 2 http_error turns spaced 3 minutes apart
        t_err2 = t_isolated + 7200
        for i in range(2):
            self.life.compiler.trace.append({
                "time": t_err2 + i * 180,
                "chat": MAIN,
                "place": "commons",
                "trigger_node": "unhandled_world",
                "event_kind": "commons.message",
                "scope": "world",
                "decision": "error",
                "error_kind": "http_error",
            })

        summary = self.life.compiler.recent_wake_summary(limit=15)
        self.assertEqual(summary["error_count"], 7)
        self.assertEqual(summary["silent_noop_count"], 4)
        # repeat_patterns must contain ONLY non-error patterns (never lump errors into silent_done!)
        self.assertEqual(
            summary["repeat_patterns"],
            [{"event": "folder.changed", "place": "repo", "decision": "silent_done", "count": 4}],
        )
        self.assertEqual(
            summary["error_patterns"],
            [
                {"event": "world.idle", "place": "repo", "error_kind": "context_overflow", "count": 5},
                {"event": "commons.message", "place": "commons", "error_kind": "http_error", "count": 2},
            ],
        )
        # Streaks broken across the 2-hour gap!
        self.assertEqual(summary["longest_silent_streak"], 3)
        self.assertEqual(len(summary["silent_streaks"]), 1)
        self.assertEqual(summary["silent_streaks"][0]["length"], 3)
        self.assertEqual(summary["longest_error_streak"], 5)
        self.assertEqual([s["length"] for s in summary["error_streaks"]], [5, 2])
        # Error rows in recent_wakes surface error_kind; non-error rows keep clean 5-key shape
        self.assertEqual(summary["recent_wakes"][-1]["decision"], "error")
        self.assertEqual(summary["recent_wakes"][-1]["error_kind"], "http_error")
        silent_item = next(w for w in summary["recent_wakes"] if w["decision"] == "silent_done")
        self.assertEqual(set(silent_item.keys()), {"time", "event", "place", "node", "decision"})

    def test_classify_error_kind_categories(self):
        self.assertEqual(
            classify_error_kind(RuntimeError("This endpoint's maximum context length is 1048576 tokens.")),
            "context_overflow",
        )
        self.assertEqual(classify_error_kind(RuntimeError("Provider HTTP 429 Too Many Requests")), "rate_limit")
        self.assertEqual(classify_error_kind(RuntimeError("Provider HTTP 502 Bad Gateway")), "http_error")
        self.assertEqual(classify_error_kind(TimeoutError("request timed out")), "timeout")
        self.assertEqual(classify_error_kind(ValueError("unexpected")), "exception")


if __name__ == "__main__":
    unittest.main()
