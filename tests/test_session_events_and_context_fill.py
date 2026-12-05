"""Regression and contract tests for:
1. Real reported context fill ratio + `context_fill_source` (`reported` vs `estimated`) on Blackboard & trace facts.
2. Internal BT lifecycle event `session.model_changed` (chat `/model` switch & identity default `agent.model` switch, no-op suppression).
3. Internal BT lifecycle event `session.compacted` (explicit Native/ACP/manual/maintenance/wake_overflow deduplication + ACP silent self-compaction inferred drop & anti-false-positive guards).
4. End-to-end BT subscription (`own=False`, `scope='internal'`) with zero misfires into `unhandled_world`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.runtime.decision.model import ChatReply
from harness_agent import host as agent_host
from harness_agent.chats import Chats
from harness_agent.life import Life, MAIN
from harness_agent.policy_compiler import TRACE_SNAPSHOT_FACTS, snapshot_trace_facts
from harness_agent.reactions import FACTS
from harness_agent.session import Session
from harness_agent.state import Identity
from harness_external_agents.conversation import AcpConversationRun


def _drain_internal_events(life: Life) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    while True:
        try:
            item = life.inbox.get_nowait()
        except queue.Empty:
            break
        if isinstance(item, tuple) and item and item[0] == "internal_event":
            out.append((item[1], item[2]))
    return out


class SessionEventsAndContextFillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        env_home = str(self.root / "home")
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home})
        self._env.start()
        self.identity = Identity("default", create=True)
        self.chats = Chats(self.identity)
        self.life = Life(self.identity)
        self.life.chats = self.chats

    def tearDown(self):
        try:
            self.life.close()
        except Exception:
            pass
        try:
            self.chats.close()
        except Exception:
            pass
        self._env.stop()
        self.tmp.cleanup()

    def _make_session(
        self,
        chat_id: str = MAIN,
        *,
        native_agent: bool = False,
        model: str = "test-model",
        context_window: int | None = None,
        messages: list[dict] | None = None,
    ) -> Session:
        self.chats.ensure(chat_id, kind="main" if chat_id == MAIN else "new", title=chat_id)
        chat_obj = SimpleNamespace(
            model=model,
            backend="acp" if native_agent else "openai",
            context_window=context_window,
            complete=lambda system, payload, **kw: ChatReply(text="Compacted summary.", usage={"input_tokens": 50, "output_tokens": 20}),
        )
        sess = Session(
            self.identity,
            chat_obj,
            session=chat_id,
            chats=self.chats,
            experience=self.life.experience,
        )
        sess.on_compacted = lambda payload, c=chat_id: self.life._emit_session_compacted(c, payload)
        if messages is not None:
            sess.state["messages"] = list(messages)
            sess._save()
        sess._task_run = SimpleNamespace(
            native_agent=native_agent,
            messages=list(messages or ()),
            _save=lambda: None,
        )
        self.life.sessions[chat_id] = sess
        return sess

    # ------------------------------------------------------------------
    # 1. Context fill ratio (`reported` vs `estimated`) + Blackboard facts
    # ------------------------------------------------------------------

    def test_context_fill_prefers_reported_occupancy_and_exposes_source_fact(self):
        self.assertIn("context_fill_source", FACTS)
        self.assertIn("context_fill_ratio", TRACE_SNAPSHOT_FACTS)
        self.assertIn("context_fill_source", TRACE_SNAPSHOT_FACTS)

        sess = self._make_session("acp-fill", native_agent=True, context_window=200_000, messages=[
            {"role": "user", "content": "short"},
        ])
        sess._on_trace({
            "event": "context_update",
            "context_tokens": 150_000,
            "context_window": 200_000,
            "source": "reported",
        })

        ratio, source = self.life.maintenance._context_fill_measurement("acp-fill")
        self.assertEqual(source, "reported")
        self.assertEqual(ratio, 0.75)
        self.assertEqual(self.life.maintenance._estimate_context_fill_ratio("acp-fill"), 0.75)

        bb_facts = self.life.maintenance.blackboard_facts(self.life.clock(), chat="acp-fill")
        self.assertEqual(bb_facts["context_fill_ratio"], 0.75)
        self.assertEqual(bb_facts["context_fill_source"], "reported")

        view = self.life._view(chat="acp-fill")
        self.assertEqual(view["facts"]["context_fill_ratio"], 0.75)
        self.assertEqual(view["facts"]["context_fill_source"], "reported")

        traced = snapshot_trace_facts(view["facts"])
        self.assertEqual(traced["context_fill_ratio"], 0.75)
        self.assertEqual(traced["context_fill_source"], "reported")

    def test_context_fill_reads_reported_state_from_disk_even_when_unloaded(self):
        chat_id = "disk-reported"
        sdir = self.identity.directory / "sessions" / chat_id
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "state.json").write_text(
            json.dumps({
                "schema": 1,
                "identity": self.identity.id,
                "messages": [],
                "context": {
                    "context_tokens": 80_000,
                    "input_tokens": 80_000,
                    "window": 100_000,
                    "source": "reported",
                },
            }),
            encoding="utf-8",
        )
        ratio, source = self.life.maintenance._context_fill_measurement(chat_id)
        self.assertEqual((ratio, source), (0.8, "reported"))

    def test_context_fill_falls_back_to_char_estimation_with_window_precedence(self):
        # Empty / missing session -> (0.0, "estimated")
        self.assertEqual(self.life.maintenance._context_fill_measurement("nonexistent"), (0.0, "estimated"))

        # Unknown reported context_tokens, but ctx window=10_000 is set -> uses ctx["window"]
        msg_body = "x" * 4_000
        sess = self._make_session(
            "est-chat",
            native_agent=False,
            context_window=50_000,
            messages=[{"role": "user", "content": msg_body}],
        )
        sess.state["context"] = {"context_tokens": None, "window": 10_000, "source": "unknown"}
        sess._save()
        ratio, source = self.life.maintenance._context_fill_measurement("est-chat")
        self.assertEqual(source, "estimated")
        expected_chars = len(json.dumps({"role": "user", "content": msg_body}, ensure_ascii=False))
        self.assertEqual(ratio, round((expected_chars / 4.0) / 10_000.0, 4))

        # Without ctx window, falls back to sess.chat.context_window (50_000)
        sess.state["context"] = {"context_tokens": None, "window": None, "source": "unknown"}
        sess._save()
        ratio2, source2 = self.life.maintenance._context_fill_measurement("est-chat")
        self.assertEqual(source2, "estimated")
        self.assertEqual(ratio2, round((expected_chars / 4.0) / 50_000.0, 4))

        # Without either window, falls back to 128_000
        sess.chat.context_window = None
        ratio3, source3 = self.life.maintenance._context_fill_measurement("est-chat")
        self.assertEqual(source3, "estimated")
        self.assertEqual(ratio3, round((expected_chars / 4.0) / 128_000.0, 4))

    # ------------------------------------------------------------------
    # 2. `session.model_changed` internal BT event
    # ------------------------------------------------------------------

    def test_chat_model_change_emits_only_on_actual_change_and_resets_baseline(self):
        fake_models = {
            None: {"id": "m-default", "name": "Default", "efforts": ["low", "high"]},
            "m-default": {"id": "m-default", "name": "Default", "efforts": ["low", "high"]},
            "m-pro": {"id": "m-pro", "name": "Pro", "efforts": ["low", "high"]},
        }
        sess = self._make_session(MAIN)
        reset_calls: list[str] = []
        sess._task_run.reset_compaction_baseline = lambda: reset_calls.append("reset")

        with mock.patch("harness.model_list.select", side_effect=lambda _d, name, native=True: fake_models[name]):
            # Switching to the already-effective default model without effort change -> NO event
            self.life.chat_change(MAIN, "model", model="m-default", effort=None)
            self.assertEqual(_drain_internal_events(self.life), [])
            self.assertEqual(reset_calls, [])

            # Switching to a different model -> emits once & resets compaction baseline
            self.life.chat_change(MAIN, "model", model="m-pro", effort="high")
            evs = _drain_internal_events(self.life)
            self.assertEqual(len(evs), 1)
            target_chat, ev = evs[0]
            self.assertEqual(target_chat, MAIN)
            self.assertEqual(ev["kind"], "session.model_changed")
            self.assertEqual(ev["scope"], "internal")
            self.assertFalse(ev["own"])
            self.assertEqual(ev["data"]["change_scope"], "chat")
            self.assertEqual(ev["data"]["old_model"], "m-default")
            self.assertEqual(ev["data"]["new_model"], "m-pro")
            self.assertIsNone(ev["data"]["old_effort"])
            self.assertEqual(ev["data"]["new_effort"], "high")
            self.assertEqual(len(reset_calls), 1)

            # Re-selecting exact same model & effort -> NO event
            self.life.chat_change(MAIN, "model", model="m-pro", effort="high")
            self.assertEqual(_drain_internal_events(self.life), [])

            # Changing effort only -> emits
            self.life.chat_change(MAIN, "model", model="m-pro", effort="low")
            evs = _drain_internal_events(self.life)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0][1]["data"]["old_model"], "m-pro")
            self.assertEqual(evs[0][1]["data"]["new_model"], "m-pro")
            self.assertEqual(evs[0][1]["data"]["old_effort"], "high")
            self.assertEqual(evs[0][1]["data"]["new_effort"], "low")

            # Reverting back to default (model=None) -> emits
            self.life.chat_change(MAIN, "model", model=None, effort=None)
            evs = _drain_internal_events(self.life)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0][1]["data"]["old_model"], "m-pro")
            self.assertEqual(evs[0][1]["data"]["new_model"], "m-default")

            # Brand-new chat init with emit_event=False -> NO event
            self.life.chat_change(MAIN, "model", model="m-pro", effort=None, emit_event=False)
            self.assertEqual(_drain_internal_events(self.life), [])

    def test_identity_default_model_setting_emits_model_changed_on_main(self):
        fake_server = SimpleNamespace(lives={self.identity.id: self.life})
        sess_main = self._make_session(MAIN)
        reset_main: list[str] = []
        sess_main._task_run.reset_compaction_baseline = lambda: reset_main.append("main")

        sess_custom = self._make_session("custom-chat")
        self.chats.update("custom-chat", model="pinned-model")
        reset_custom: list[str] = []
        sess_custom._task_run.reset_compaction_baseline = lambda: reset_custom.append("custom")

        with mock.patch.object(agent_host, "_life", return_value=self.life):
            agent_host.settings(fake_server, {"identity": self.identity.id, "key": "agent.model", "value": "model-alpha"})
            evs = _drain_internal_events(self.life)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0][0], MAIN)
            self.assertEqual(evs[0][1]["kind"], "session.model_changed")
            self.assertEqual(evs[0][1]["scope"], "internal")
            self.assertFalse(evs[0][1]["own"])
            self.assertEqual(evs[0][1]["data"]["change_scope"], "identity")
            self.assertIsNone(evs[0][1]["data"]["old_model"])
            self.assertEqual(evs[0][1]["data"]["new_model"], "model-alpha")
            self.assertEqual(reset_main, ["main"])
            self.assertEqual(reset_custom, [])

            # Re-writing the exact same value -> NO event
            agent_host.settings(fake_server, {"identity": self.identity.id, "key": "agent.model", "value": "model-alpha"})
            self.assertEqual(_drain_internal_events(self.life), [])

            # Changing to another model -> emits
            agent_host.settings(fake_server, {"identity": self.identity.id, "key": "agent.model", "value": "model-beta"})
            evs = _drain_internal_events(self.life)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0][1]["data"]["old_model"], "model-alpha")
            self.assertEqual(evs[0][1]["data"]["new_model"], "model-beta")

    # ------------------------------------------------------------------
    # 3. `session.compacted` explicit paths & single-emission dedupe
    # ------------------------------------------------------------------

    def test_native_trace_compaction_emits_session_compacted_once(self):
        sess = self._make_session(MAIN)
        sess.state["context"] = {"context_tokens": 110_000, "window": 200_000, "source": "reported"}
        sess._save()

        sess._on_trace({
            "event": "compaction",
            "action": "done",
            "how": "precomputed",
            "tokens": 110_000,
            "messages_before": 24,
            "messages": 4,
            "summary": "Summary of earlier turns.",
        })

        evs = _drain_internal_events(self.life)
        self.assertEqual(len(evs), 1)
        chat_id, ev = evs[0]
        self.assertEqual(chat_id, MAIN)
        self.assertEqual(ev["kind"], "session.compacted")
        self.assertEqual(ev["scope"], "internal")
        self.assertFalse(ev["own"])
        self.assertEqual(ev["data"]["how"], "precomputed")
        self.assertFalse(ev["data"]["inferred"])
        self.assertEqual(ev["data"]["tokens_before"], 110_000)
        self.assertNotIn("tokens_after", ev["data"])
        self.assertEqual(ev["data"]["messages_before"], 24)
        self.assertEqual(ev["data"]["messages_after"], 4)
        self.assertIsNone(sess.state["context"]["context_tokens"])
        self.assertEqual(sess.state["context"]["source"], "unknown")

    def test_manual_maintenance_and_wake_overflow_compaction_pass_how(self):
        msgs = [
            {"role": "user", "content": f"turn {i}"} if i % 2 == 0 else {"role": "assistant", "content": f"reply {i}"}
            for i in range(6)
        ]
        sess = self._make_session(MAIN, context_window=100_000, messages=msgs)
        sess.state["context"] = {"context_tokens": 82_000, "window": 100_000, "source": "reported"}
        sess._save()

        # Manual compaction
        res = sess.compact("keep decisions", how="manual")
        self.assertTrue(res["compacted"])
        evs = _drain_internal_events(self.life)
        self.assertEqual(len(evs), 1)
        data = evs[0][1]["data"]
        self.assertEqual(data["how"], "manual")
        self.assertFalse(data["inferred"])
        self.assertEqual(data["tokens_before"], 82_000)
        self.assertEqual(data["messages_before"], 6)
        self.assertEqual(data["messages_after"], 2)

        # Maintenance compaction (`run_compact_context`)
        sess._task_run.messages = list(msgs)
        sess.state["messages"] = list(msgs)
        sess.state["context"] = {"context_tokens": 85_000, "window": 100_000, "source": "reported"}
        sess._save()
        mres = self.life.maintenance.run_compact_context(MAIN, fill_ratio=0.85, post_fill_ratio=0.10)
        self.assertTrue(mres["compacted"])
        evs = _drain_internal_events(self.life)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][1]["data"]["how"], "maintenance")
        self.assertFalse(evs[0][1]["data"]["inferred"])

        # Wake overflow compaction (`how="wake_overflow"`)
        sess._task_run.messages = list(msgs)
        sess.state["messages"] = list(msgs)
        sess._save()
        wres = sess.compact("overflow recovery", how="wake_overflow")
        self.assertTrue(wres["compacted"])
        evs = _drain_internal_events(self.life)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][1]["data"]["how"], "wake_overflow")
        self.assertFalse(evs[0][1]["data"]["inferred"])

    def test_acp_session_compact_deduplicates_trace_compaction_event(self):
        msgs = [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
            {"role": "user", "content": "c"},
            {"role": "assistant", "content": "d"},
        ]
        sess = self._make_session("acp-dedupe", native_agent=True, context_window=200_000, messages=msgs)
        sess.state["context"] = {"context_tokens": 160_000, "window": 200_000, "source": "reported"}
        sess._save()

        def fake_acp_compact(_instructions=""):
            # Simulate a runner that ALSO emits a compaction:done trace event during compact()
            sess._on_trace({
                "event": "compaction",
                "action": "done",
                "how": "auto",
                "summary": "ACP native summary",
            })
            return {"compacted": True, "native": True, "summary": "ACP native summary", "tokens_after": 24_000}

        sess._task_run.compact = fake_acp_compact
        sess._task_run.closed = False

        res = sess.compact("focus on open tasks", how="manual")
        self.assertTrue(res["compacted"])
        evs = _drain_internal_events(self.life)
        # Strictly ONE session.compacted event (deduplicated) with authoritative `how="manual"`
        self.assertEqual(len(evs), 1)
        data = evs[0][1]["data"]
        self.assertEqual(data["how"], "manual")
        self.assertFalse(data["inferred"])
        self.assertEqual(data["tokens_before"], 160_000)
        self.assertEqual(data["tokens_after"], 24_000)
        self.assertEqual(sess.state["context"]["context_tokens"], 24_000)
        self.assertEqual(sess.state["context"]["source"], "reported")

    # ------------------------------------------------------------------
    # 4. ACP silent self-compaction inferred drop & anti-false-positive guards
    # ------------------------------------------------------------------

    def _make_acp_run(self, sess: Session, *, session_id: str = "sid-1") -> AcpConversationRun:
        run_dir = sess.run_dir
        cfg = SimpleNamespace(main={"agent": "claude", "model": "test"}, runtime={})
        run = AcpConversationRun(
            cfg,
            run_dir,
            ["fake-acp"],
            cwd=self.root,
        )
        run.trace.subscribe(sess._on_trace)
        run._session_id = session_id
        run._compaction_baseline_session_id = session_id
        sess._task_run = run
        return run

    def test_acp_usage_update_inferred_drop_positive_and_no_repeat_fire(self):
        sess = self._make_session("acp-infer", native_agent=True)
        run = self._make_acp_run(sess, session_id="sid-1")

        # Build context up to 120k / 200k
        run._apply_usage_update({"size": 200_000, "used": 40_000}, emit=True)
        run._apply_usage_update({"size": 200_000, "used": 120_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Sudden silent ACP self-compaction: 120k -> 35k (<= 60% and drop 85k >= 8k)
        run._apply_usage_update({"size": 200_000, "used": 35_000}, emit=True)
        evs = _drain_internal_events(self.life)
        self.assertEqual(len(evs), 1)
        chat_id, ev = evs[0]
        self.assertEqual(chat_id, "acp-infer")
        self.assertEqual(ev["kind"], "session.compacted")
        self.assertEqual(ev["scope"], "internal")
        self.assertFalse(ev["own"])
        self.assertEqual(ev["data"]["how"], "acp_inferred_drop")
        self.assertTrue(ev["data"]["inferred"])
        self.assertEqual(ev["data"]["tokens_before"], 120_000)
        self.assertEqual(ev["data"]["tokens_after"], 35_000)
        self.assertEqual(ev["data"]["window"], 200_000)
        # Context state MUST preserve the fresh post-compaction reported occupancy (35k)
        self.assertEqual(sess.state["context"]["context_tokens"], 35_000)
        self.assertEqual(sess.state["context"]["source"], "reported")

        # Immediate baseline update prevents duplicate fire on subsequent updates
        run._apply_usage_update({"size": 200_000, "used": 32_000}, emit=True)
        run._apply_usage_update({"size": 200_000, "used": 36_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

    def test_acp_inferred_drop_negative_guards(self):
        sess = self._make_session("acp-guards", native_agent=True)
        run = self._make_acp_run(sess, session_id="sid-a")

        # Guard 1: Small conversation below 16k absolute floor (no window)
        run._apply_usage_update({"used": 14_000}, emit=True)
        run._apply_usage_update({"used": 2_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 2: Below 15% of large 1M window (100k < 150k)
        run._apply_usage_update({"size": 1_000_000, "used": 100_000}, emit=True)
        run._apply_usage_update({"size": 1_000_000, "used": 10_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 3: Small fluctuation (drop < 40% or drop < 8k)
        run._apply_usage_update({"size": 200_000, "used": 120_000}, emit=True)
        run._apply_usage_update({"size": 200_000, "used": 95_000}, emit=True)  # > 60% of 120k
        self.assertEqual(_drain_internal_events(self.life), [])
        run.reset_compaction_baseline()
        run._window = None
        run._apply_usage_update({"used": 18_000}, emit=True)
        run._apply_usage_update({"used": 11_000}, emit=True)  # diff 7k < 8k
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 4: Session switch resets baseline (new ACP session_id)
        run._window = 200_000
        run._apply_usage_update({"size": 200_000, "used": 140_000}, emit=True)
        run._session_id = "sid-b"
        run._apply_usage_update({"size": 200_000, "used": 10_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 5: Explicit baseline reset (e.g. model change / rewind)
        run._apply_usage_update({"size": 200_000, "used": 150_000}, emit=True)
        sess.reset_compaction_baseline()
        run._apply_usage_update({"size": 200_000, "used": 12_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 6: Resume replay (emit=False) never triggers inferred drop
        run._apply_usage_update({"size": 200_000, "used": 150_000}, emit=False)
        run._apply_usage_update({"size": 200_000, "used": 10_000}, emit=False)
        self.assertEqual(_drain_internal_events(self.life), [])

        # Guard 7: Explicit ACP /compact suppresses inferred drop both during & immediately after
        run._apply_usage_update({"size": 200_000, "used": 160_000}, emit=True)
        run._shared_peer = SimpleNamespace(available_commands=[{"name": "compact"}])

        def fake_prompt_plain(_cmd):
            # Usage drops mid-/compact
            run._apply_usage_update({"size": 200_000, "used": 28_000}, emit=True)
            return "Native compact summary"

        run._prompt_plain = fake_prompt_plain
        comp_res = run._handle_compact("")
        self.assertTrue(comp_res["compacted"])
        self.assertEqual(comp_res.get("tokens_after"), 28_000)
        self.assertEqual(_drain_internal_events(self.life), [])
        # Even a delayed post-/compact lower usage_update right afterward does NOT false-fire
        run._apply_usage_update({"size": 200_000, "used": 22_000}, emit=True)
        self.assertEqual(_drain_internal_events(self.life), [])

    def test_acp_maybe_auto_compact_emits_single_explicit_session_compacted(self):
        sess = self._make_session("acp-auto", native_agent=True)
        run = self._make_acp_run(sess, session_id="sid-auto")
        run._apply_usage_update({"size": 100_000, "used": 85_000}, emit=True)
        run._shared_peer = SimpleNamespace(available_commands=[{"name": "compact"}])

        def fake_prompt_plain(_cmd):
            run._apply_usage_update({"size": 100_000, "used": 18_000}, emit=True)
            return "Auto summary"

        run._prompt_plain = fake_prompt_plain
        did = run._maybe_auto_compact()
        self.assertTrue(did)
        evs = _drain_internal_events(self.life)
        # Strictly ONE explicit `how="auto"`, `inferred=False` event (no duplicate `acp_inferred_drop`)
        self.assertEqual(len(evs), 1)
        data = evs[0][1]["data"]
        self.assertEqual(data["how"], "auto")
        self.assertFalse(data["inferred"])
        self.assertEqual(data["tokens_before"], 85_000)
        self.assertEqual(data["tokens_after"], 18_000)
        self.assertEqual(sess.state["context"]["context_tokens"], 18_000)
        self.assertEqual(sess.state["context"]["source"], "reported")

    # ------------------------------------------------------------------
    # 5. End-to-end BT subscription & zero `unhandled_world` misfires
    # ------------------------------------------------------------------

    def test_bt_rules_subscribe_to_session_events_and_never_hit_unhandled_world(self):
        # 5a. Without any custom subscription, internal events must NEVER match `unhandled_world`
        wakes: list[tuple] = []
        self.life.wake = lambda chat, why, **kw: wakes.append((chat, why, kw))

        ev_mc = self.life._emit_internal_event(
            MAIN,
            "session.model_changed",
            {"chat": MAIN, "change_scope": "chat", "old_model": "m1", "new_model": "m2"},
        )
        self.life._handle_internal_event(MAIN, ev_mc)
        ev_sc = self.life._emit_internal_event(
            MAIN,
            "session.compacted",
            {"chat": MAIN, "how": "manual", "inferred": False},
        )
        self.life._handle_internal_event(MAIN, ev_sc)
        self.assertEqual(wakes, [])

        # 5b. Subscribe custom BT leaves (without `own: true`, verifying `own=False` matches directly)
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="on_model_switched",
            parent="awake_own",
            order=155.0,
            kind="leaf",
            when={"event": "session.model_changed"},
            do={"wake": {"whose": "own", "mode": "wake"}},
            about="session.model_changed -> wake",
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="on_acp_inferred_compact",
            parent="awake_own",
            order=156.0,
            kind="leaf",
            when={"event": "session.compacted", "match": {"inferred": True}},
            do={"wake": {"whose": "own", "mode": "wake"}},
            about="inferred session.compacted -> wake",
        )

        self.life._handle_internal_event(MAIN, ev_mc)
        self.assertEqual(len(wakes), 1)
        self.assertEqual(wakes[0][0], MAIN)
        self.assertIn("m1", wakes[0][1])
        self.assertIn("m2", wakes[0][1])
        self.assertEqual(wakes[0][2]["trigger_events"][0]["kind"], "session.model_changed")

        # Explicit compaction (inferred=False) does NOT match the inferred-only branch
        self.life._handle_internal_event(MAIN, ev_sc)
        self.assertEqual(len(wakes), 1)

        # Inferred compaction (inferred=True) DOES match and forwards trigger_events
        ev_inf = self.life._emit_internal_event(
            MAIN,
            "session.compacted",
            {
                "chat": MAIN,
                "how": "acp_inferred_drop",
                "inferred": True,
                "tokens_before": 140_000,
                "tokens_after": 32_000,
            },
        )
        self.life._handle_internal_event(MAIN, ev_inf)
        self.assertEqual(len(wakes), 2)
        self.assertIn("acp_inferred_drop", wakes[1][1])
        self.assertEqual(wakes[1][2]["trigger_events"][0]["kind"], "session.compacted")

        # Verify Session._wake_cue produces crisp neutral cues
        sess = self._make_session(MAIN)
        self.assertEqual(sess._wake_cue([], [ev_mc], None), "[Wake: model changed (m1 -> m2)]")
        self.assertEqual(sess._wake_cue([], [ev_inf], None), "[Wake: session context compacted (acp_inferred_drop)]")

    def test_bt_rule_can_gate_on_context_fill_source_reported(self):
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="reported_fill_guard",
            parent="awake_own",
            order=157.0,
            kind="leaf",
            when={
                "all": [
                    {"event": "session.model_changed"},
                    {"fact": "context_fill_source", "is": "reported"},
                    {"fact": "context_fill_ratio", "gte": 0.70},
                ]
            },
            do={"remind": "high reported fill"},
            about="high reported fill on model change -> remind",
        )
        sess = self._make_session("fill-gate", native_agent=True, context_window=10_000, messages=[
            {"role": "user", "content": "a" * 35_000},  # estimated ratio ~0.875
        ])
        ev = {
            "kind": "session.model_changed",
            "scope": "internal",
            "own": False,
            "chat": "fill-gate",
            "data": {"old_model": "a", "new_model": "b"},
        }
        # Estimated fill >= 0.70 must NOT match the `context_fill_source == "reported"` rule
        res_est = self.life.tree.judge(self.life._view(ev, chat="fill-gate"))
        self.assertIsNone(res_est)

        # Reported fill >= 0.70 MUST match
        sess._on_trace({
            "event": "context_update",
            "context_tokens": 80_000,
            "context_window": 100_000,
            "source": "reported",
        })
        res_rep = self.life.tree.judge(self.life._view(ev, chat="fill-gate"))
        self.assertIsNotNone(res_rep)
        self.assertEqual(res_rep["node"], "reported_fill_guard")


if __name__ == "__main__":
    unittest.main()
