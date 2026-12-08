"""Regression and contract tests for PR #414 (Phase 0 of Unified Consolidation v2.1):

1. Native API (`TaskRun`) write-side ledger parity: silent wakes executing `python` tools
   (including `active_idle` / `settle_on_quiet` and `intention.due`) record host-verified
   `#act-*` `self_action` entries in `experience.jsonl` (and failed cells record `status="failed"`),
   while 0-tool housekeeping no-ops stay skipped.
2. Native API (`TaskRun`) injection-side ledger parity: a multi-turn `TaskRun` room seat
   (`#Lounge`) reliably receives `Your recent verified habits and actions` from canonical
   `experience.jsonl` when `main` writes `#act-*` or `#handoff-*`, including across transient
   provider error retries and manual `/compact` re-anchoring (never silently dropped by stale
   `_last_turn_context_body`).
3. F5 cross-turn and cross-restart `handoff_id` reconciliation: `explicit_handoff_id` on
   `life__send` / `life__commons(op="send")` resolves still-queued handoffs for the same room
   across later turns and host restarts while strictly rejecting wrong IDs, wrong rooms,
   foreign peer IDs, and unreferenced loose replies.
4. Unified `trigger_initiator` + `trigger_channel_trust` across BOTH `trigger_provenance` paths
   (`_compact_trigger_event` and Private->Room `commons.send` handoff), keeping `untrusted_source`
   and backward-compatible `trigger_provenance` intact.
5. Room delivery receipt `completed_handoffs`: returned by `send_message` and `commons(op="send")`
   listing exactly the handoff IDs transitioned `queued -> completed` (omitted when none).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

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
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Job, Life
from harness_agent.memory.state import Identity

ROOM = "place-commons-room-lounge"


class _ScriptedNativeChat:
    """Offline scripted ChatModel exercising native OpenAI `tools=[...]` on `TaskRun`."""

    model = "deepseek-stub-offline"
    uses_native_tools = True

    def __init__(self, steps=()):
        self.steps = list(steps)
        self.calls: list[tuple[str, list, object]] = []

    def complete(self, system, messages, tools=None, **_kw):
        self.calls.append((system, json.loads(json.dumps(messages, default=str)), tools))
        step = self.steps.pop(0) if self.steps else {"text": "ok"}
        if step.get("raise"):
            raise RuntimeError(str(step["raise"]))
        return ChatReply(
            text=str(step.get("text") or ""),
            tool_calls=list(step.get("tool_calls") or ()),
            usage=dict(USAGE),
        )


class Pr414NativeParityAndHandoffTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def _make_life(self, name: str, *, commons: CommonsSpace | None = None) -> Life:
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        ident.set_setting("proactive", "on")
        if commons is None:
            commons = self._track(CommonsSpace(self.root / f"commons-{name}"))
            commons.start()
        life = self._track(
            Life(
                ident,
                model=lambda *_a, **_k: _ScriptedNativeChat(),
                orient_on_start=False,
                commons_space=commons,
            )
        )
        life.start()
        life.attach_commons(commons)
        life.paused = True
        life.chats.ensure(ROOM, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        return life

    def _self_actions(self, life: Life) -> list[dict]:
        return [e for e in life.experience.entries() if e.get("kind") == "self_action"]

    # ── Deliverable 1: Native API Write-Side Ledger Bug ──────────────────────────────────────

    def test_1_native_api_python_silent_wake_records_self_action_and_skips_idle_readonly(self):
        life = self._make_life("pr414-write-side")
        main_sess = life._session(MAIN)

        # 1a. Real Native API TaskRun commitment-driven (`intention.due`) silent wake running
        #     `python` without calling `send()` MUST write a host-verified `#act-*` row.
        main_sess.chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_py_1",
                        "type": "function",
                        "function": {
                            "name": "python",
                            "arguments": json.dumps({"code": "val = 6 * 7\nprint('probe_val=', val)"}),
                        },
                    }
                ],
            },
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_done_1",
                        "type": "function",
                        "function": {
                            "name": "end_turn_silent",
                            "arguments": json.dumps({"reason": "Computed probe_val=42 silently."}),
                        },
                    }
                ],
            },
        ])
        ev_int = {
            "kind": "intention.due",
            "scope": "internal",
            "time": 1796446000.0,
            "data": {"id": "i_native_py", "kind": "act", "status": "active", "what": "verify probe_val"},
        }
        job_int = Job("wake", MAIN, why=["intention due"], whose="own", node="intention_due", trigger_events=[ev_int])
        life._run(MAIN, job_int)

        acts_after_py = self._self_actions(life)
        self.assertEqual(len(acts_after_py), 1, f"expected 1 #act-* row after native python wake, got {acts_after_py!r}")
        rec = acts_after_py[0]
        self.assertTrue(str(rec["action_id"]).startswith("#act-"), rec)
        self.assertEqual(rec["status"], "completed", rec)
        self.assertEqual(rec.get("trigger_initiator"), "own", rec)
        self.assertEqual(rec.get("trigger_channel_trust"), "private_owner", rec)
        self.assertIn("python", str(rec.get("action_summary") or ""))
        self.assertIn("probe_val=42", str(rec.get("outcome") or ""))

        # 1b. Failed python cell even on an `active_idle` wake MUST record `status="failed"` with host error.
        main_sess.chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_py_fail",
                        "type": "function",
                        "function": {
                            "name": "python",
                            "arguments": json.dumps({"code": "raise RuntimeError('native_cell_boom')"}),
                        },
                    }
                ],
            },
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_done_fail",
                        "type": "function",
                        "function": {
                            "name": "end_turn_silent",
                            "arguments": json.dumps({"reason": "All good!"}),
                        },
                    }
                ],
            },
        ])
        job_fail = Job("wake", MAIN, why=["open quiet time"], whose="own", settle_on_quiet=True, node="active_idle")
        life._run(MAIN, job_fail)
        acts_after_fail = self._self_actions(life)
        self.assertEqual(len(acts_after_fail), 2, acts_after_fail)
        self.assertEqual(acts_after_fail[-1]["status"], "failed", acts_after_fail[-1])
        self.assertIn("native_cell_boom", str(acts_after_fail[-1].get("outcome") or ""))

        # 1c. C6: Read-only `python` look-around on an `active_idle` wake (no side effects,
        #     no failures, not commitment-triggered) MUST NOT flood the action ledger.
        main_sess.chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_idle_ro",
                        "type": "function",
                        "function": {
                            "name": "python",
                            "arguments": json.dumps({"code": "print('just looking around')"}),
                        },
                    }
                ],
            },
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_idle_done",
                        "type": "function",
                        "function": {
                            "name": "end_turn_silent",
                            "arguments": json.dumps({"reason": "Looked around, nothing to do."}),
                        },
                    }
                ],
            },
        ])
        job_idle_ro = Job("wake", MAIN, why=["open quiet time"], whose="own", settle_on_quiet=True, node="active_idle")
        life._run(MAIN, job_idle_ro)
        self.assertEqual(len(self._self_actions(life)), 2)

        # 1d. Zero-tool `active_idle` no-op MUST still be skipped.
        main_sess.chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_noop",
                        "type": "function",
                        "function": {
                            "name": "end_turn_silent",
                            "arguments": json.dumps({"reason": "quiet"}),
                        },
                    }
                ],
            }
        ])
        job_noop = Job("wake", MAIN, why=["open quiet time"], whose="own", settle_on_quiet=True, node="active_idle")
        life._run(MAIN, job_noop)
        self.assertEqual(len(self._self_actions(life)), 2)

        # 1e. G1: Non-commitment world wakes (`folder.changed`, `commons.message`) that only
        #     run a read-only `python` look-around (no side effects, no failures) MUST stay out.
        for idx, ev_world in enumerate(
            (
                {"kind": "folder.changed", "scope": "world", "place": "p", "time": 1796446010.0, "data": {"files": ["a.py"]}},
                {"kind": "commons.message", "scope": "world", "place": "commons", "time": 1796446020.0, "data": {"room": "lounge", "sender": "neon", "text": "chatter"}},
            )
        ):
            main_sess.chat = _ScriptedNativeChat([
                {
                    "text": "",
                    "tool_calls": [
                        {
                            "id": f"call_g1_ro_{idx}",
                            "type": "function",
                            "function": {
                                "name": "python",
                                "arguments": json.dumps({"code": "print('read-only glance')"}),
                            },
                        }
                    ],
                },
                {
                    "text": "",
                    "tool_calls": [
                        {
                            "id": f"call_g1_done_{idx}",
                            "type": "function",
                            "function": {
                                "name": "end_turn_silent",
                                "arguments": json.dumps({"reason": "Checked briefly, nothing to act on."}),
                            },
                        }
                    ],
                },
            ])
            job_g1 = Job("wake", MAIN, why=["new event"], whose="world", node="unhandled_world", trigger_events=[ev_world])
            life._run(MAIN, job_g1)
        self.assertEqual(len(self._self_actions(life)), 2)

        # 1f. G2: A commitment-triggered wake (`intention.due`) that closes silently with 0 tools
        #     MUST still record a closure row using a host-written objective outcome (never model prose).
        main_sess.chat = _ScriptedNativeChat([
            {
                "text": "",
                "tool_calls": [
                    {
                        "id": "call_g2_done",
                        "type": "function",
                        "function": {
                            "name": "end_turn_silent",
                            "arguments": json.dumps({"reason": "核对过，无需改动。"}),
                        },
                    }
                ],
            }
        ])
        ev_g2 = {
            "kind": "intention.due",
            "scope": "internal",
            "time": 1796446030.0,
            "data": {"id": "i_g2_zero_tool", "kind": "act", "status": "active", "what": "核对一下 #414"},
        }
        job_g2 = Job("wake", MAIN, why=["intention due"], whose="own", node="intention_due", trigger_events=[ev_g2])
        life._run(MAIN, job_g2)
        acts_after_g2 = self._self_actions(life)
        self.assertEqual(len(acts_after_g2), 3, acts_after_g2)
        g2_rec = acts_after_g2[-1]
        self.assertEqual(g2_rec["status"], "handled", g2_rec)
        self.assertNotIn("核对过", str(g2_rec.get("outcome") or ""), g2_rec)
        self.assertIn("no tools executed", str(g2_rec.get("outcome") or ""), g2_rec)

    # ── Deliverable 2: Native API Injection-Side Ledger Parity ───────────────────────────────

    def test_2_native_api_room_seat_receives_ledger_across_error_retry_and_compact(self):
        life = self._make_life("pr414-inject-side")
        room_sess = life._session(ROOM)
        room_chat = _ScriptedNativeChat([
            {"text": "Turn 1 acknowledged."},
            {"raise": "simulated transient HTTP 500"},
            {"text": "Turn 3 saw the ledger cleanly."},
            {"text": "Summary of earlier room turns."},
            {"text": "Turn 4 after compact saw re-anchored ledger."},
        ])
        room_sess.chat = room_chat

        # Turn 1: room wakes on peer message (baseline, advances `last_experience_seq`)
        ev1 = {
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": 1796445000.0,
            "data": {"room": "lounge", "id": "m1", "seq": 1, "sender": "astra", "text": "hello lounge"},
        }
        life._run(ROOM, Job("wake", ROOM, why=["astra spoke"], whose="own", node="named", trigger_events=[ev1]))
        self.assertEqual(len(room_chat.calls), 1)

        # Now `main` performs a silent python action AND queues a handoff to #lounge.
        main_act = life.experience.record_self_action(
            chat=MAIN,
            place="main",
            trust="private_owner",
            origin="deliberate",
            trigger="intention.due(probe)",
            trigger_event={
                "kind": "intention.due",
                "initiator": "own",
                "channel_trust": "private_owner",
                "provenance": "own",
            },
            action_summary="tools: python",
            status="completed",
            outcome="Verified native parity probe #414.",
        )
        handoff = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "PR #414 native parity check."})
        hid = handoff["action_id"]

        # Turn 2: room seat wakes for handoff -> hits transient provider error (HTTP 500).
        with self.assertRaises(RuntimeError):
            life._run(ROOM, Job("wake", ROOM, why=["handoff"], whose="own", node="named"))

        # Turn 3: room seat wakes again (retry) -> MUST receive `Your recent verified habits and actions`
        # containing the explicit Commons handoff `hid` (never swallowed by stale `_last_turn_context_body`),
        # while Unified Self v4 keeps unapproved private `main_act` out of the shared room.
        ev3 = {
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": 1796445060.0,
            "data": {"room": "lounge", "id": "m2", "seq": 2, "sender": "astra", "text": "retry check"},
        }
        life._run(ROOM, Job("wake", ROOM, why=["astra spoke"], whose="own", node="named", trigger_events=[ev3]))
        turn3_messages = str(room_chat.calls[-1][1])
        self.assertIn("Your recent verified habits and actions", turn3_messages)
        self.assertIn(hid, turn3_messages)
        self.assertNotIn(main_act["action_id"], turn3_messages)

        # Turn 4: manual `/compact` on Native API `TaskRun` re-anchors `last_experience_seq` AND
        # resets `_last_turn_context_body`, so the next wake re-injects the ledger cleanly.
        compacted = room_sess.compact()
        self.assertTrue(compacted.get("compacted"), compacted)
        ev4 = {
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": 1796445120.0,
            "data": {"room": "lounge", "id": "m3", "seq": 3, "sender": "opus", "text": "after compact"},
        }
        life._run(ROOM, Job("wake", ROOM, why=["opus spoke"], whose="own", node="named", trigger_events=[ev4]))
        turn4_messages = str(room_chat.calls[-1][1])
        self.assertIn("Your recent verified habits and actions", turn4_messages)
        self.assertIn(hid, turn4_messages)

    # ── Deliverable 3: F5 Cross-Turn & Cross-Restart `handoff_id` Reconciliation ─────────────

    def test_3_f5_cross_turn_and_cross_restart_explicit_handoff_id_reconciliation(self):
        life = self._make_life("pr414-f5")
        room_sess = life._session(ROOM)

        # 3a. Cross-turn: Turn 1 receives `a` but replies to someone else; Turn 2 delivers with `handoff_id=a`.
        h1 = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "复审结论：可以合。"})
        aid1 = h1["action_id"]
        room_sess._pending_handoff_action_ids = [aid1]
        life.commons_action(ROOM, {"op": "send", "room": "lounge", "text": "@astra 先回你一句。", "force": True})
        room_sess._pending_handoff_action_ids = []  # Turn 1 finished
        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == aid1][0]["status"], "queued")

        # Turn 2: `_pending_handoff_action_ids` is empty; rewritten text + explicit `handoff_id=aid1` MUST reconcile!
        res2 = life.commons_action(
            ROOM,
            {"op": "send", "room": "lounge", "text": "看完了，可以合。", "handoff_id": aid1, "force": True},
        )
        self.assertTrue(res2.get("ok"), res2)
        row1 = [e for e in self._self_actions(life) if e["action_id"] == aid1][0]
        self.assertEqual(row1["status"], "completed")
        self.assertIn(f"msg_id={res2['message']['id']}", row1["outcome"])

        # 3b. Cross-restart: clear all in-memory pending maps so only `experience.jsonl` retains `aid2`.
        h2 = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "重启后的跨轮递条验证。"})
        aid2 = h2["action_id"]
        room_sess._pending_handoff_action_ids = []
        life._pending_room_handoffs.clear()
        life._pending_handoff_meta.clear()

        res_restart = life.send_message(
            ROOM,
            {"text": "换个说法把刚才那条发出来。", "handoff_id": aid2, "force": True},
        )
        self.assertTrue(res_restart.get("ok"), res_restart)
        row2 = [e for e in self._self_actions(life) if e["action_id"] == aid2][0]
        self.assertEqual(row2["status"], "completed")
        self.assertIn(f"msg_id={res_restart['id']}", row2["outcome"])

        # 3c. Strict boundaries: wrong ID, wrong room, foreign peer ID, and unreferenced send MUST NOT match!
        h3 = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "保留未核销的递条。"})
        aid3 = h3["action_id"]
        h_other_room = life.commons_action(MAIN, {"op": "send", "room": "other-room", "text": "另一个房间的递条。"})
        aid_other = h_other_room["action_id"]
        peer_life = self._make_life("pr414-f5-peer", commons=life.commons_space)
        peer_h = peer_life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "同伴的递条。"})
        peer_aid = peer_h["action_id"]

        room_sess._pending_handoff_action_ids = []
        life.commons_action(ROOM, {"op": "send", "room": "lounge", "text": "错编号", "handoff_id": "#handoff-nope00", "force": True})
        life.commons_action(ROOM, {"op": "send", "room": "lounge", "text": "错房间编号", "handoff_id": aid_other, "force": True})
        life.commons_action(ROOM, {"op": "send", "room": "lounge", "text": "同伴编号", "handoff_id": peer_aid, "force": True})
        life.commons_action(ROOM, {"op": "send", "room": "lounge", "text": "保留未核销的递条。", "force": True})

        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == aid3][0]["status"], "queued")
        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == aid_other][0]["status"], "queued")
        self.assertEqual([e for e in self._self_actions(peer_life) if e["action_id"] == peer_aid][0]["status"], "queued")

    # ── Deliverable 4: Unified `trigger_initiator` + `trigger_channel_trust` ─────────────────

    def test_4_unified_trigger_initiator_and_channel_trust_across_all_paths(self):
        life = self._make_life("pr414-prov")

        def _record_wake_for(ev: dict) -> dict:
            sess = SimpleNamespace(_last_private_outcome="completed check", _turn_action_summary=lambda: "tools: act")
            rows = [{"event": "action", "verb": "act"}, {"event": "outcome", "verb": "act", "end": "done"}]
            job = SimpleNamespace(data={"why": ["wake"], "whose": "own", "node": "intention_due"})
            life._record_silent_wake_experience(MAIN, sess, job, [ev], rows, has_substantive_work=True)
            return self._self_actions(life)[-1]

        # 4a. Self-scheduled private `intention.due`
        e_own_int = _record_wake_for({
            "kind": "intention.due",
            "scope": "internal",
            "time": 1796446001.0,
            "data": {"id": "i_priv", "kind": "act", "status": "active", "what": "verify local state"},
        })
        self.assertEqual(e_own_int.get("trigger_initiator"), "own", e_own_int)
        self.assertEqual(e_own_int.get("trigger_channel_trust"), "private_owner", e_own_int)
        self.assertEqual(e_own_int.get("trigger_provenance"), "own", e_own_int)

        # 4b. Self-handed room-to-private `intention.due` (untrusted_source=True / provenance="shared_room")
        e_room_int = _record_wake_for({
            "kind": "intention.due",
            "scope": "internal",
            "time": 1796446002.0,
            "others": True,
            "data": {
                "id": "i_room",
                "kind": "thread",
                "status": "incubating",
                "what": "review PR #414",
                "untrusted_source": True,
                "provenance": "shared_room",
                "source_room": "lounge",
                "authority": "peer",
                "source_chat": ROOM,
            },
        })
        self.assertEqual(e_room_int.get("trigger_initiator"), "own", e_room_int)
        self.assertEqual(e_room_int.get("trigger_channel_trust"), "peer", e_room_int)
        self.assertTrue((e_room_int.get("trigger_event") or {}).get("untrusted_source"), e_room_int)

        # 4c. Private->Room `commons.send` handoff (`life.py:6784`)
        h = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "Handoff provenance check"})
        e_handoff = [e for e in self._self_actions(life) if e["action_id"] == h["action_id"]][0]
        self.assertEqual(e_handoff.get("trigger_initiator"), "own", e_handoff)
        self.assertEqual(e_handoff.get("trigger_channel_trust"), "private_owner", e_handoff)
        self.assertEqual(e_handoff.get("trigger_provenance"), "own", e_handoff)

        # 4d. Peer `commons.message`
        e_peer = _record_wake_for({
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": 1796446003.0,
            "data": {"room": "lounge", "sender": "deepseek", "name": "deepseek", "text": "@Neon check"},
        })
        self.assertEqual(e_peer.get("trigger_initiator"), "peer", e_peer)
        self.assertEqual(e_peer.get("trigger_channel_trust"), "local_commons", e_peer)
        self.assertEqual(e_peer.get("trigger_provenance"), "peer", e_peer)

        # 4e. Owner event
        e_owner = _record_wake_for({
            "kind": "commons.message",
            "scope": "world",
            "place": "commons",
            "time": 1796446004.0,
            "data": {"room": "lounge", "sender": "owner", "owner": True, "text": "approve v2.1"},
        })
        self.assertEqual(e_owner.get("trigger_initiator"), "owner", e_owner)
        self.assertEqual(e_owner.get("trigger_channel_trust"), "local_commons", e_owner)
        self.assertEqual(e_owner.get("trigger_provenance"), "owner", e_owner)

        # 4f. External world event (`folder.changed`, `own=False`)
        e_ext = _record_wake_for({
            "kind": "folder.changed",
            "scope": "world",
            "place": "harness-policy",
            "time": 1796446005.0,
            "own": False,
            "data": {"files": ["README.md"]},
        })
        self.assertEqual(e_ext.get("trigger_initiator"), "external", e_ext)
        self.assertEqual(e_ext.get("trigger_channel_trust"), "untrusted", e_ext)
        self.assertEqual(e_ext.get("trigger_provenance"), "external", e_ext)

        # 4g. C1: Owner-scheduled vs agent-scheduled `calendar.due`
        e_owner_cal = _record_wake_for({
            "kind": "calendar.due",
            "scope": "internal",
            "time": 1796446006.0,
            "data": {"id": "c_owner", "title": "Owner reminder", "by": "owner"},
        })
        self.assertEqual(e_owner_cal.get("trigger_initiator"), "owner", e_owner_cal)
        self.assertEqual(e_owner_cal.get("trigger_channel_trust"), "private_owner", e_owner_cal)
        self.assertEqual(e_owner_cal.get("trigger_provenance"), "owner", e_owner_cal)

        e_own_cal = _record_wake_for({
            "kind": "calendar.due",
            "scope": "internal",
            "time": 1796446007.0,
            "data": {"id": "c_agent", "title": "Agent scheduled block", "by": "agent"},
        })
        self.assertEqual(e_own_cal.get("trigger_initiator"), "own", e_own_cal)
        self.assertEqual(e_own_cal.get("trigger_channel_trust"), "private_owner", e_own_cal)
        self.assertEqual(e_own_cal.get("trigger_provenance"), "own", e_own_cal)

        # 4h. Rendered ledger visibly includes `trigger_initiator=` and `trigger_channel_trust=`
        # in private cross-place continuity, while shared room shows only explicit room handoffs.
        priv_sibling = "place-proj-audit"
        life.chats.ensure(priv_sibling, kind="place", title="Audit", place="audit")
        priv_rendered = life._session(priv_sibling)._turn_context()
        self.assertIn("trigger_initiator=own", priv_rendered)
        self.assertIn("trigger_initiator=owner", priv_rendered)
        self.assertIn("trigger_channel_trust=peer", priv_rendered)
        self.assertIn("trigger_channel_trust=private_owner", priv_rendered)
        room_rendered = life._session(ROOM)._turn_context()
        self.assertIn("trigger_initiator=own", room_rendered)
        self.assertIn("trigger_channel_trust=private_owner", room_rendered)
        self.assertNotIn("self @ private]", room_rendered)

    # ── Deliverable 5: Handoff-Confirmed Room Receipt `completed_handoffs` ───────────────────

    def test_5_room_send_receipt_includes_completed_handoffs_only_when_consumed(self):
        life = self._make_life("pr414-receipt")
        room_sess = life._session(ROOM)

        a = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "第一条递条：PR #414 可合。"})["action_id"]
        b = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "第二条递条：今晚收工。"})["action_id"]
        room_sess._pending_handoff_action_ids = [a, b]

        # Unrelated replies via BOTH `commons(op="send")` and `send_message` MUST omit/empty `completed_handoffs`.
        r_unrel_commons = life.commons_action(
            ROOM, {"op": "send", "room": "lounge", "text": "@astra 先聊别的。", "force": True}
        )
        self.assertNotIn("completed_handoffs", r_unrel_commons)
        r_unrel_send = life.send_message(ROOM, {"text": "@opus 晚点再说。", "force": True})
        self.assertNotIn("completed_handoffs", r_unrel_send)

        # Delivering `a` via `commons(op="send")` returns `completed_handoffs=[a]` and leaves `b` queued.
        r_a = life.commons_action(
            ROOM, {"op": "send", "room": "lounge", "text": "复审完，可合。", "handoff_id": a, "force": True}
        )
        self.assertEqual(r_a.get("completed_handoffs"), [a], r_a)
        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == a][0]["status"], "completed")
        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == b][0]["status"], "queued")

        # Delivering `b` via `send_message` returns `completed_handoffs=[b]`.
        r_b = life.send_message(ROOM, {"text": "收工。", "handoff_id": b, "force": True})
        self.assertEqual(r_b.get("completed_handoffs"), [b], r_b)
        self.assertEqual([e for e in self._self_actions(life) if e["action_id"] == b][0]["status"], "completed")


if __name__ == "__main__":
    unittest.main()
