"""Regression tests for:
1. Parallel `end_turn_silent` never swallowing sibling tool errors (both batch orderings).
2. Per-file memory CAS (`Identity._check_entry_expected`) avoiding cross-scope false conflicts
   while preserving same-file & tombstone conflict protection with actionable messages.
3. Distinguishing policy/authority `refused` from transient/validation `failed` on `host_tool`
   outcomes across native API tools, kernel `ask_host`, and ACP `HostToolServer`.
4. `_strip_silent_background_records`: preserving paired meta `action`+`outcome` on unresolved
   failures, suppressing resolved transient meta retries, and emitting a note-free boundary `done`
   after flushed wakes so distant wakes never merge into multi-hour synthetic spans.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


class _ScriptedNativeChat:
    model = "scripted-native-test"
    backend = "openrouter"

    def __init__(self, replies):
        self._replies = list(replies)
        self.uses_native_tools = True
        self.calls: list[dict] = []

    def complete(self, system, messages, **options):
        self.calls.append({
            "system": system,
            "messages": json.loads(json.dumps(messages, default=str)),
            "tools": json.loads(json.dumps(options.get("tools"), default=str)) if options.get("tools") is not None else None,
        })
        item = self._replies.pop(0) if self._replies else {"text": "done"}
        if isinstance(item, str):
            item = {"text": item}
        return SimpleNamespace(
            text=item.get("text", ""),
            reasoning=item.get("reasoning", ""),
            reasoning_details=item.get("reasoning_details", []),
            tool_calls=item.get("tool_calls", []),
            usage={
                "input_tokens": 20,
                "output_tokens": 10,
                "cost_usd": 0.0,
                "finish_reason": "tool_calls" if item.get("tool_calls") else "stop",
            },
            response_id=None,
            seconds=0.01,
        )


def _tc(call_id: str, name: str, args: dict) -> dict:
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(args, ensure_ascii=False),
        },
    }


class ParallelEndTurnSilentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def _run_batch_order_case(self, *, silent_first: bool):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        first_batch = (
            [
                _tc("call_silent_1", "end_turn_silent", {"reason": "saved note"}),
                _tc("call_bad_1", "life__remember", {"key": "k1", "text": "v1", "scope": "invalid_scope"}),
            ]
            if silent_first
            else [
                _tc("call_bad_1", "life__remember", {"key": "k1", "text": "v1", "scope": "invalid_scope"}),
                _tc("call_silent_1", "end_turn_silent", {"reason": "saved note"}),
            ]
        )

        chat = _ScriptedNativeChat([
            {"text": "", "tool_calls": first_batch},
            {
                "text": "",
                "tool_calls": [
                    _tc("call_ok_2", "life__remember", {"key": "k1", "text": "v1", "scope": "global"}),
                    _tc("call_silent_2", "end_turn_silent", {"reason": "saved after retry"}),
                ],
            },
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            res = session.wake(["test"], [{"kind": "folder.changed", "data": {}}])
            self.assertIsNone(res)
            # Must NOT terminate on Call 1 when sibling remember failed; must allow Call 2 retry.
            self.assertEqual(len(chat.calls), 2)
            msgs_call2 = chat.calls[1]["messages"]
            tool_msgs = [m for m in msgs_call2 if m.get("role") == "tool"]
            expected_order = ["call_silent_1", "call_bad_1"] if silent_first else ["call_bad_1", "call_silent_1"]
            self.assertEqual([m["tool_call_id"] for m in tool_msgs], expected_order)
            silent_msg = next(m for m in tool_msgs if m["tool_call_id"] == "call_silent_1")
            payload = json.loads(silent_msg["content"])
            self.assertIs(payload.get("ok"), False)
            self.assertIs(payload.get("silent"), False)
            self.assertIn("failed", str(payload.get("error") or "").lower())
            # Retry in Call 2 succeeded and persisted memory.
            entries = life.identity.memory()["entries"]
            self.assertIn("k1", entries)
            self.assertEqual(entries["k1"]["text"], "v1")
        finally:
            life.close()

    def test_parallel_end_turn_silent_after_failed_tool_does_not_end_turn(self):
        self._run_batch_order_case(silent_first=False)

    def test_parallel_end_turn_silent_before_failed_tool_does_not_end_turn(self):
        self._run_batch_order_case(silent_first=True)

    def test_parallel_end_turn_silent_with_all_succeeding_tools_ends_silently_in_one_call(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    _tc("call_ok", "life__remember", {"key": "k_fast", "text": "fast", "scope": "global"}),
                    _tc("call_silent", "end_turn_silent", {"reason": "done in one call"}),
                ],
            },
            {"text": "should never be reached"},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat
            res = session.wake(["test"], [{"kind": "folder.changed", "data": {}}])
            self.assertIsNone(res)
            self.assertEqual(len(chat.calls), 1)
            self.assertEqual(life.identity.memory()["entries"]["k_fast"]["text"], "fast")
        finally:
            life.close()


class MemoryCrossScopeCasTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_cross_scope_same_key_create_has_no_false_cas_conflict(self):
        from harness_agent.memory.state import Identity

        ident = Identity("grok", root=self.root)
        # Writer A writes `receipt_gate_test` in project scope (bumps revision 0 -> 1).
        ident.remember(
            "receipt_gate_test",
            "project note",
            source="place-repo",
            expected=0,
            scope="project",
            place="repo",
        )
        # Writer B with stale expected=0 creates same key in global and scoped (different filenames!).
        ident.remember(
            "receipt_gate_test",
            "global note",
            source="main",
            expected=0,
            scope="global",
        )
        ident.remember(
            "receipt_gate_test",
            "scoped note",
            source="main",
            expected=0,
            scope="scoped",
        )
        entries = ident._all_entries(archived=False)
        scopes = {e["scope"]: e["text"] for e in entries if e["key"] == "receipt_gate_test"}
        self.assertEqual(scopes["project"], "project note")
        self.assertEqual(scopes["private"], "global note")
        self.assertEqual(scopes["scoped"], "scoped note")

    def test_same_file_concurrent_update_and_tombstone_still_conflict_with_actionable_message(self):
        from harness_agent.memory.state import Identity

        ident = Identity("grok", root=self.root)
        ident.remember("receipt_gate_test", "v1", source="s1", expected=0, scope="global")
        rev1 = ident.memory()["revision"]
        ident.remember("receipt_gate_test", "v2", source="s2", expected=rev1, scope="global")
        rev2 = ident.memory()["revision"]

        # Stale overwrite of the SAME file must fail with compatible prefix + actionable hint.
        with self.assertRaises(ValueError) as ctx:
            ident.remember("receipt_gate_test", "stale", source="s1", expected=rev1, scope="global")
        msg = str(ctx.exception)
        self.assertIn(f"memory changed for 'receipt_gate_test' (entry revision {rev2} > expected {rev1})", msg)
        self.assertIn("recall", msg.lower())
        self.assertIn("retry", msg.lower())

        # Deleting the file records a per-file tombstone in entry_revs[filename].
        ident.remember("receipt_gate_test", None, source="s2", expected=rev2, scope="global")
        rev3 = ident.memory()["revision"]
        with self.assertRaises(ValueError) as del_ctx:
            ident.remember("receipt_gate_test", "resurrect stale", source="s1", expected=rev2, scope="global")
        self.assertIn(f"entry revision {rev3} > expected {rev2}", str(del_ctx.exception))

    def test_legacy_state_without_entry_revs_still_protects_existing_entry(self):
        from harness_agent.memory.state import Identity

        legacy_state = {"revision": 4, "key_revs": {"foo": 4}, "entry_revs": {}}
        with self.assertRaises(ValueError):
            Identity._check_entry_expected(
                legacy_state,
                filename="foo.md",
                key="foo",
                expected=2,
                exists=True,
            )
        # Non-existent file in legacy state without tombstone must NOT falsely conflict.
        Identity._check_entry_expected(
            legacy_state,
            filename="scoped__foo.md",
            key="foo",
            expected=2,
            exists=False,
        )


class HostToolOutcomeClassificationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def test_native_host_tool_cas_and_validation_errors_emit_failed_not_refused(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        life_box: list = []

        class _ConcurrentWriteChat(_ScriptedNativeChat):
            def complete(self, system, messages, **options):
                if len(self.calls) == 0 and life_box:
                    # Simulate a concurrent writer modifying `k_cas` while the model is thinking.
                    life_box[0].identity.remember(
                        "k_cas",
                        "concurrent write",
                        source="other-chat",
                        expected=0,
                        scope="global",
                    )
                return super().complete(system, messages, **options)

        chat = _ConcurrentWriteChat([
            {
                "text": "",
                "tool_calls": [
                    _tc("c1", "life__remember", {"key": "k_cas", "text": "stale", "scope": "global"}),
                ],
            },
            {
                "text": "",
                "tool_calls": [
                    _tc("c2", "life__remember", {"key": "k_bad", "text": "x", "scope": "bogus"}),
                ],
            },
            {"text": "Handled errors."},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life_box.append(life)
        life.start()
        try:
            session = life._session("main")
            session.chat = chat

            res = session.turn("Try saving k_cas and k_bad.")
            self.assertEqual(res, "Handled errors.")
            outcomes = [
                r for r in life.chats.read("main")
                if r.get("event") == "outcome" and r.get("verb") == "remember"
            ]
            self.assertEqual(len(outcomes), 2, outcomes)
            self.assertEqual(outcomes[0]["end"], "failed", outcomes[0])
            self.assertIn("memory changed for 'k_cas'", outcomes[0].get("reason", ""))
            self.assertEqual(outcomes[1]["end"], "failed", outcomes[1])
            self.assertIn("scope is", outcomes[1].get("reason", ""))
        finally:
            life.close()

    def test_host_tool_authority_and_policy_denials_emit_refused(self):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    _tc("c1", "life__remember", {"key": "secret", "text": "nope", "scope": "global"}),
                ],
            },
            {"text": "Cannot write global memory from external chat."},
        ])
        life = Life(Identity("default"), model=lambda *a, **k: chat, orient_on_start=False)
        life.start()
        try:
            life.chats.ensure("ext-group", kind="place", title="External Group")
            life.levels["ext-group"] = "other"
            session = life._session("ext-group")
            session.chat = chat
            session.authority = "other"

            res = session.turn("Remember this globally.")
            self.assertEqual(res, "Cannot write global memory from external chat.")
            outcomes = [
                r for r in life.chats.read("ext-group")
                if r.get("event") == "outcome" and r.get("verb") == "remember"
            ]
            self.assertEqual(len(outcomes), 1, outcomes)
            self.assertEqual(outcomes[0]["end"], "refused", outcomes[0])
            self.assertIn("only be remembered for this chat", outcomes[0].get("reason", ""))
        finally:
            life.close()

    def test_acp_host_tool_server_propagates_refused_vs_failed_parity(self):
        from harness_agent.memory.state import AuthorityRefusalError
        from harness_agent.runtime.worker import WorkerPolicyError
        from harness_external_agents.tool_bridge import HostToolServer

        seen = []

        def on_call(name, args, ok, res, err, *, refused=None):
            seen.append((name, ok, err, refused))

        def fail_cas():
            raise ValueError("memory changed for 'x' (entry revision 2 > expected 1)")

        def deny_auth():
            raise AuthorityRefusalError("what other people say here can only be remembered for this chat")

        def deny_worker():
            raise WorkerPolicyError("workers have zero identity write authority", reason="worker_identity_write_denied")

        srv = HostToolServer(
            {"life": {"cas": fail_cas, "auth": deny_auth, "worker": deny_worker}},
            on_call=on_call,
        )
        try:
            srv.invoke("life__cas", {})
            srv.invoke("life__auth", {})
            srv.invoke("life__worker", {})
        finally:
            srv.close()

        self.assertEqual([(n, ok, ref) for n, ok, _, ref in seen], [
            ("cas", False, False),
            ("auth", False, True),
            ("worker", False, True),
        ])


class StripSilentBackgroundRecordsTests(unittest.TestCase):
    def test_strip_keeps_paired_action_when_meta_verb_fails_in_wake_and_turn(self):
        from harness_agent.places.chats import _strip_silent_background_records

        # 1. Inside a background wake
        wake_records = [
            {"seq": 1, "event": "woken", "why": ["active_idle"], "time": 100.0},
            {"seq": 2, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "time": 101.0},
            {"seq": 3, "event": "action", "verb": "remember", "args": {"key": "receipt_gate_test", "text": "x"}, "time": 102.0},
            {"seq": 4, "event": "outcome", "verb": "remember", "end": "failed", "reason": "conflict", "time": 102.5},
            {"seq": 5, "event": "done", "note": "quiet", "time": 103.0},
        ]
        stripped = _strip_silent_background_records(wake_records)
        events = [(r["event"], r.get("verb"), r.get("end")) for r in stripped]
        self.assertIn(("action", "remember", None), events, stripped)
        self.assertIn(("outcome", "remember", "failed"), events, stripped)
        act = next(r for r in stripped if r["event"] == "action" and r.get("verb") == "remember")
        self.assertEqual((act.get("args") or {}).get("key"), "receipt_gate_test")

        # 2. Inside a normal user turn
        turn_records = [
            {"seq": 10, "event": "user", "text": "save it", "time": 200.0},
            {"seq": 11, "event": "action", "verb": "remember", "args": {"key": "receipt_gate_test", "text": "x"}, "time": 201.0},
            {"seq": 12, "event": "outcome", "verb": "remember", "end": "failed", "reason": "conflict", "time": 201.5},
            {"seq": 13, "event": "reply", "text": "couldn't save", "time": 202.0},
        ]
        stripped_turn = _strip_silent_background_records(turn_records)
        turn_events = [(r["event"], r.get("verb"), r.get("end")) for r in stripped_turn]
        self.assertEqual(turn_events, [
            ("user", None, None),
            ("action", "remember", None),
            ("outcome", "remember", "failed"),
            ("reply", None, None),
        ])

    def test_strip_suppresses_transient_meta_failure_when_same_key_succeeds_later(self):
        from harness_agent.places.chats import _strip_silent_background_records

        # Same verb + same key retries and succeeds -> whole silent wake strips cleanly!
        resolved_wake = [
            {"seq": 1, "event": "woken", "why": ["active_idle"], "time": 100.0},
            {"seq": 2, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "time": 101.0},
            {"seq": 3, "event": "action", "verb": "remember", "args": {"key": "k1", "text": "v"}, "time": 102.0},
            {"seq": 4, "event": "outcome", "verb": "remember", "end": "failed", "reason": "memory changed", "time": 102.5},
            {"seq": 5, "event": "action", "verb": "remember", "args": {"key": "k1", "text": "v"}, "time": 103.0},
            {"seq": 6, "event": "outcome", "verb": "remember", "end": "done", "result": {"revision": 2}, "time": 103.5},
            {"seq": 7, "event": "done", "note": "quiet", "time": 104.0},
        ]
        self.assertEqual(_strip_silent_background_records(resolved_wake), [])

        # Different key succeeds -> k1 failure is NOT resolved and stays visible (with paired action)!
        unresolved_diff_key = [
            {"seq": 1, "event": "woken", "why": ["active_idle"], "time": 100.0},
            {"seq": 2, "event": "action", "verb": "remember", "args": {"key": "k1", "text": "v1"}, "time": 101.0},
            {"seq": 3, "event": "outcome", "verb": "remember", "end": "failed", "reason": "conflict", "time": 101.5},
            {"seq": 4, "event": "action", "verb": "remember", "args": {"key": "k2", "text": "v2"}, "time": 102.0},
            {"seq": 5, "event": "outcome", "verb": "remember", "end": "done", "result": {"revision": 2}, "time": 102.5},
            {"seq": 6, "event": "done", "note": "quiet", "time": 103.0},
        ]
        kept = _strip_silent_background_records(unresolved_diff_key)
        kept_keys = [(r["event"], r.get("verb"), (r.get("args") or {}).get("key"), r.get("end")) for r in kept]
        self.assertIn(("action", "remember", "k1", None), kept_keys)
        self.assertIn(("outcome", "remember", None, "failed"), kept_keys)
        self.assertFalse(any((r.get("args") or {}).get("key") == "k2" for r in kept))

        # Normal user turn with transient retry -> both failed and succeeded meta pairs strip cleanly.
        resolved_turn = [
            {"seq": 10, "event": "user", "text": "note this", "time": 200.0},
            {"seq": 11, "event": "action", "verb": "remember", "args": {"key": "k1", "text": "v"}, "time": 201.0},
            {"seq": 12, "event": "outcome", "verb": "remember", "end": "failed", "reason": "conflict", "time": 201.5},
            {"seq": 13, "event": "action", "verb": "remember", "args": {"key": "k1", "text": "v"}, "time": 202.0},
            {"seq": 14, "event": "outcome", "verb": "remember", "end": "done", "result": {"revision": 3}, "time": 202.5},
            {"seq": 15, "event": "reply", "text": "Noted.", "time": 203.0},
        ]
        self.assertEqual(
            [r["event"] for r in _strip_silent_background_records(resolved_turn)],
            ["user", "reply"],
        )

    def test_strip_preserves_boundary_done_after_flushed_wake_for_distant_wakes(self):
        from harness_agent.places.chats import _strip_silent_background_records

        records = [
            # Wake 1 at t=1000..1004 (unresolved failure)
            {"seq": 1, "event": "woken", "why": ["active_idle"], "time": 1000.0},
            {"seq": 2, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "time": 1001.0},
            {"seq": 3, "event": "action", "verb": "remember", "args": {"key": "x"}, "time": 1002.0},
            {"seq": 4, "event": "outcome", "verb": "remember", "end": "failed", "reason": "err1", "time": 1003.0},
            {"seq": 5, "event": "done", "note": "quiet", "time": 1004.0},
            # Pure silent wake in between (must emit nothing, no done!)
            {"seq": 6, "event": "woken", "why": ["active_idle"], "time": 5000.0},
            {"seq": 7, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "time": 5001.0},
            {"seq": 8, "event": "done", "note": "quiet", "time": 5002.0},
            # Wake 2 330 minutes later at t=20834..20838 (unresolved failure)
            {"seq": 9, "event": "woken", "why": ["active_idle"], "time": 20834.0},
            {"seq": 10, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "time": 20835.0},
            {"seq": 11, "event": "action", "verb": "remember", "args": {"key": "y"}, "time": 20836.0},
            {"seq": 12, "event": "outcome", "verb": "remember", "end": "failed", "reason": "err2", "time": 20837.0},
            {"seq": 13, "event": "done", "note": "quiet", "time": 20838.0},
        ]
        stripped = _strip_silent_background_records(records)
        done_rows = [r for r in stripped if r.get("event") == "done"]
        # Exactly 2 boundary done records (seq 5 and seq 13), neither with a verbose note, and seq 8 stripped!
        self.assertEqual([r["seq"] for r in done_rows], [5, 13], stripped)
        for d in done_rows:
            self.assertNotIn("note", d)


if __name__ == "__main__":
    unittest.main()
