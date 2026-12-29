"""Phase 2 Agent Autonomy contract & regression tests:
1. Neutral factual wake stream (zero 'Message from the user:', zero mechanical
   trigger/tree/coding boilerplate, zero scripted `<inner_thought>` monologues, neutral
   `[Wake: ...]` factual cues, opt-in prefill only when explicitly passed).
2. Pure causal turn.settled -> thought_momentum (zero magic timers, immediate post-turn
   continuation on agent/ghost-bot, preemption when work is queued, natural cognitive
   saturation with zero infinite loop, t_min isolation + soft evolvability).
3. Unified Open Loops (kind='thread', note, touched_at, zero fixed-day expiry, readable
   'Still on my mind:' rendering).
4. Isomorphic cross-space snapshot (Chats.recent_snapshot + spaces_overview, zero
   relationship special-case keys) and strict L4 privacy isolation in shared chats.
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
from unittest import TestCase, mock

import helpers  # noqa: F401  (adds src/ and packages/* to sys.path)

from harness.runtime.decision.model import ScriptedChat


def _wait_for(predicate, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError("timed out waiting for condition")


class RecordingChat(ScriptedChat):
    """ScriptedChat recording every (system, messages) payload sent to the model."""

    def __init__(self, replies, *, supports_prefill: bool = False):
        super().__init__(list(replies))
        self.supports_prefill = supports_prefill
        self.recorded: list[dict] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **options):
        with self._lock:
            self.recorded.append({
                "system": str(system or ""),
                "messages": [dict(m) if isinstance(m, dict) else m for m in (messages or ())],
            })
            return super().complete(system, messages, **options)


def _flat_messages(call: dict) -> str:
    parts = []
    for m in call.get("messages") or ():
        if isinstance(m, dict):
            parts.append(str(m.get("content") or ""))
    return "\n".join(parts)


class Phase2ContinuousThoughtContractTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name},
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _make_ghost_life(self, model, *, persona: str = "I am curious and reflective.", name: str = "ghost"):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        identity = Identity(name)
        (identity.directory / "SOUL.md").write_text(persona, encoding="utf-8")
        # Identity initializes on agent/ghost-bot with soft autonomous nodes (including thought_momentum).
        life = Life(identity, model=lambda *a, **k: model)
        return identity, life

    def test_01_neutral_wake_stream_hygiene_and_opt_in_prefill(self):
        """Internal wakes carry zero 'Message from the user:' / mechanical boilerplate or
        scripted `<inner_thought>` monologues, emit crisp neutral `[Wake: ...]` factual cues,
        and route explicit opt-in `prefill_thought` cleanly when supported."""
        # Chinese persona
        zh_model = RecordingChat(["我就先安静待着，把刚才那件事记在心里。", "我也想好了。"])
        _, zh_life = self._make_ghost_life(zh_model, persona="我平时喜欢慢慢琢磨事情。", name="ghost-zh")
        sess_zh = zh_life._session("main")
        sess_zh.chat = zh_model

        res1 = sess_zh.wake(
            ["continuing my train of thought"],
            [{"kind": "turn.settled", "scope": "internal", "time": time.time(), "data": {"source": "dialogue"}}],
        )
        self.assertIsNone(res1)
        self.assertEqual(len(zh_model.recorded), 1)
        payload_zh = _flat_messages(zh_model.recorded[0])
        sys_zh = zh_model.recorded[0]["system"]

        # Neutral factual wake cue with [YYYY-MM-DD HH:MM | wake] and zero scripted ventriloquism
        self.assertRegex(payload_zh, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| wake\]")
        self.assertIn("[Wake: previous turn settled]", payload_zh)
        self.assertNotIn("<inner_thought>", payload_zh)
        self.assertNotIn("<inner_thought>", sys_zh)
        self.assertIn("[Wake:", sys_zh)
        # Zero bureaucratic / mechanical / domain-prior leaks in wake message
        for forbidden in (
            "Message from the user:",
            "[Self-triggered by my behavior tree]",
            '"trigger":',
            "Your tree of reactions:",
            "before coding",
            "researching",
            "turn.settled",
        ):
            self.assertNotIn(forbidden, payload_zh)
        for sys_forbidden in (
            "[Self-triggered by my behavior tree]",
            "Your tree of reactions:",
            "before coding",
            "researching",
        ):
            self.assertNotIn(sys_forbidden, sys_zh)

        # Action-settled wake cue
        res2 = sess_zh.wake(
            ["continuing my train of thought"],
            [{"kind": "turn.settled", "scope": "internal", "time": time.time(), "data": {"source": "action"}}],
        )
        self.assertIsNone(res2)
        payload_zh2 = _flat_messages(zh_model.recorded[1])
        self.assertIn("[Wake: previous turn settled]", payload_zh2)
        self.assertNotIn("<inner_thought>", payload_zh2)

        # English persona with supports_prefill=True: default wake does NOT inject a fake
        # trailing assistant monologue; explicit opt-in prefill_thought still routes cleanly.
        en_model = RecordingChat(["and I'll just let it sit for now.", "continuing..."], supports_prefill=True)
        _, en_life = self._make_ghost_life(en_model, persona="I am calm and observant.", name="ghost-en")
        sess_en = en_life._session("main")
        sess_en.chat = en_model

        res3 = sess_en.wake(
            ["continuing my train of thought"],
            [{"kind": "turn.settled", "scope": "internal", "time": time.time(), "data": {"source": "action"}}],
        )
        self.assertIsNone(res3)
        self.assertEqual(len(en_model.recorded), 1)
        msgs = en_model.recorded[0]["messages"]
        self.assertEqual(msgs[-1]["role"], "user")
        self.assertIn("[Wake: previous turn settled]", str(msgs[-1]["content"]))
        self.assertNotIn("<inner_thought>", _flat_messages(en_model.recorded[0]))
        self.assertNotIn("Message from the user:", _flat_messages(en_model.recorded[0]))

        # Explicit opt-in prefill_thought goes ONLY into trailing role='assistant'
        res4 = sess_en.wake(
            ["continuing my train of thought"],
            [{"kind": "turn.settled", "scope": "internal", "time": time.time(), "data": {"source": "action"}}],
            extra_context={"prefill_thought": "Custom explicit prefill:"},
        )
        self.assertIsNone(res4)
        msgs_opt = en_model.recorded[1]["messages"]
        self.assertEqual(msgs_opt[-1]["role"], "assistant")
        self.assertEqual(msgs_opt[-1]["content"], "Custom explicit prefill:")
        preceding_user = "\n".join(str(m.get("content") or "") for m in msgs_opt[:-1] if m.get("role") == "user")
        self.assertRegex(preceding_user, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| wake\]")
        self.assertNotIn("Custom explicit prefill:", preceding_user)
        self.assertNotIn("<inner_thought>", preceding_user)

        # ChatModel reads opt-in supports_prefill from config (default False)
        from harness.runtime.decision.model import ChatModel

        default_cm = ChatModel({"backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1"})
        prefill_cm = ChatModel({
            "backend": "openai_chat", "model": "demo", "base_url": "http://127.0.0.1:8000/v1", "supports_prefill": True,
        })
        self.assertFalse(default_cm.supports_prefill)
        self.assertTrue(prefill_cm.supports_prefill)

        # Default active_idle wake cue is strictly neutral and factual (zero patrol bias)
        zh_idle = sess_zh._wake_cue(["open quiet time"], [], None)
        en_idle = sess_en._wake_cue(["open quiet time"], [], None)
        self.assertEqual(zh_idle, "[Wake: open quiet time]")
        self.assertEqual(en_idle, "[Wake: open quiet time]")

    def test_02_pure_causal_turn_settled_fires_once_and_saturates_without_loop(self):
        """After a Ghost Bot finishes an owner turn, pure causal turn.settled immediately
        triggers thought_momentum once; when it settles quietly, zero extra wakes occur."""
        model = RecordingChat([
            "Got it, sounds good!",
            "Just reflecting quietly on what we talked about — nothing else to do right now.",
            "SHOULD_NEVER_BE_CALLED",
        ])
        _, life = self._make_ghost_life(model, persona="I think briefly after chatting.", name="ghost-causal")
        life.start()
        try:
            res = life.say("main", "Hey, I'm heading out for a walk.", wait=True)
            self.assertEqual(res.get("answer"), "Got it, sounds good!")
            # Wait for the pure causal turn.settled -> thought_momentum wake (no magic timer!)
            _wait_for(lambda: len(model.recorded) >= 2, timeout=30.0)
            # Let a short window elapse to verify cognitive saturation (zero extra wakes / zero loop)
            time.sleep(0.5)
            self.assertEqual(len(model.recorded), 2)
            second_turn_msg = str(model.recorded[1]["messages"][-1])
            self.assertIn("[Wake: previous turn settled]", second_turn_msg)
            self.assertNotIn("Message from the user:", second_turn_msg)
            self.assertNotIn("<inner_thought>", second_turn_msg)
            # Second turn was private thought only -> only 1 visible reply in main transcript
            replies = [r for r in life.chats.read("main") if r.get("event") == "reply"]
            self.assertEqual(len(replies), 1)
            reactions = [r for r in life.chats.read("main") if r.get("event") == "reaction" and r.get("node") == "thought_momentum"]
            self.assertEqual(len(reactions), 1)
        finally:
            life.close()

    def test_03_turn_settled_preempts_when_work_is_pending(self):
        """If higher-priority work is queued or waiting, thought_momentum yields immediately."""
        model = RecordingChat(["ok"])
        _, life = self._make_ghost_life(model, name="ghost-preempt")
        life.waiting["main"] = [{"kind": "owner.message", "scope": "world", "time": time.time()}]
        ev = {"kind": "turn.settled", "scope": "internal", "chat": "main", "time": time.time(), "data": {"source": "dialogue"}}
        taken = life.tree.judge(life._view(ev, chat="main"))
        self.assertIsNone(taken)

        # Clear waiting -> now thought_momentum matches immediately
        life.waiting.pop("main", None)
        taken2 = life.tree.judge(life._view(ev, chat="main"))
        self.assertIsNotNone(taken2)
        self.assertEqual(taken2["node"], "thought_momentum")

    def test_04_thought_momentum_lives_only_on_ghost_bot_and_is_evolvable(self):
        """thought_momentum is a soft evolvable node on agent/ghost-bot only, never in t_min."""
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        # Plain default identity on t_min has NO thought_momentum
        plain_id = Identity("plain-t-min")
        plain_life = Life(plain_id, model=lambda *a, **k: RecordingChat(["hi"]))
        plain_life.tree.git_checkout("t_min")
        self.assertIsNone(plain_life.tree.node("thought_momentum"))

        # Ghost bot has soft thought_momentum under paced_own and can disable/edit it
        _, ghost_life = self._make_ghost_life(RecordingChat(["hi"]), name="ghost-evolve")
        node = ghost_life.tree.node("thought_momentum")
        self.assertIsNotNone(node)
        self.assertEqual(node["invariant"], "soft")
        self.assertEqual(node["parent"], "paced_own")
        ghost_life.tree.evolve(authority="own", op="disable", name="thought_momentum")
        self.assertFalse(ghost_life.tree.node("thought_momentum")["enabled"])

    def test_05_open_loops_thread_kind_and_still_on_my_mind_rendering(self):
        """intend(kind='thread', note=...) persists open loops without a fake deadline or
        fixed-day expiry, updates touched_at, and renders as 'Still on my mind:'."""
        now = 1_750_000_000.0
        clock = [now]
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        identity = Identity("ghost-threads")
        life = Life(identity, model=lambda *a, **k: RecordingChat([]), clock=lambda: clock[0])

        added = life.intend("main", {
            "kind": "thread",
            "what": "Think through weekend photography locations",
            "note": "Check light angle near the river",
        })
        self.assertIn("intended", added)
        row = added["intended"]
        self.assertEqual(row["kind"], "thread")
        self.assertEqual(row["note"], "Check light angle near the river")
        self.assertEqual(row["touched_at"], now)

        # Advance 10 days: zero arbitrary day-expiry! Thread still stays until agent updates/drops it.
        clock[0] = now + 10 * 86400
        rendered = life._resolve_context_provider("intentions", "main", job_kind="wake")
        self.assertIn("Still on my mind:", rendered)
        self.assertIn("thread", rendered)
        self.assertIn("10d ago", rendered)
        self.assertIn("Think through weekend photography locations", rendered)
        self.assertIn("Check light angle near the river", rendered)
        self.assertNotIn("Active/incubating/deferred intentions:", rendered)

        # Update refreshes touched_at and note
        updated = life.intend("main", {"op": "update", "id": row["id"], "note": "Narrowed to north bridge"})
        self.assertEqual(updated["updated"]["touched_at"], clock[0])
        self.assertEqual(updated["updated"]["note"], "Narrowed to north bridge")

        # Complete removes it cleanly
        done = life.intend("main", {"op": "complete", "id": row["id"]})
        self.assertEqual(done.get("complete"), row["id"])
        self.assertEqual(life._resolve_context_provider("intentions", "main", job_kind="wake"), "")

    def test_06_isomorphic_spaces_overview_and_strict_l4_isolation(self):
        """Chats.recent_snapshot & spaces_overview are 100% isomorphic across main/project/shared
        chats (zero owner_* special keys) and strictly blocked by L4 in shared chats."""
        now = 1_750_000_000.0
        _, life = self._make_ghost_life(RecordingChat([]), name="ghost-spaces")
        life.clock = lambda: now

        # Populate main, a project/new chat, a shared group chat, and an archived chat
        life.chats.record("main", "user", text="See you tonight", from_owner=True)
        proj = life.chats.new("Alpha Notes")
        life.chats.record(proj, "reply", text="Drafted section two")
        life.chats.ensure("place-qq-group-42", kind="place", title="Friends Group", place="qq", thing="group:42")
        life.chats.record("place-qq-group-42", "event", kind="qq.message", place="qq",
                          data={"name": "Mina", "text": "Anyone free for ramen?"})
        arch = life.chats.new("Old Thread")
        life.chats.record(arch, "user", text="Archived message", from_owner=True)
        life.chats.archive(arch, True)

        snap = life.chats.recent_snapshot(limit=8, now=now + 120)
        ids = {r["chat"] for r in snap}
        self.assertEqual(ids, {"main", proj, "place-qq-group-42"})
        self.assertNotIn(arch, ids)

        expected_keys = {"chat", "title", "kind", "shared", "last_speaker", "last_message_at", "elapsed", "unread", "preview"}
        for r in snap:
            self.assertEqual(set(r.keys()), expected_keys)
            # Zero relationship special-case keys anywhere
            for k in r.keys():
                self.assertFalse(k.startswith(("owner_", "qq_", "a2a_")))

        by_id = {r["chat"]: r for r in snap}
        self.assertEqual(by_id["main"]["last_speaker"], "owner")
        self.assertFalse(by_id["main"]["shared"])
        self.assertEqual(by_id[proj]["last_speaker"], "me")
        self.assertEqual(by_id["place-qq-group-42"]["last_speaker"], "Mina")
        self.assertTrue(by_id["place-qq-group-42"]["shared"])

        # Private chat sees spaces_overview (excluding itself)
        overview_main = life._resolve_context_provider("spaces_overview", "main", job_kind="wake")
        self.assertIn("Recent conversations:", overview_main)
        self.assertIn("Alpha Notes", overview_main)
        self.assertIn("Friends Group", overview_main)
        self.assertNotIn("(main,", overview_main)

        # Strict L4 isolation: shared chat MUST receive 0 bytes of spaces_overview & intentions
        life.intend("main", {"kind": "thread", "what": "PRIVATE_SECRET_THREAD_999"})
        self.assertEqual(life._resolve_context_provider("spaces_overview", "place-qq-group-42", job_kind="wake"), "")
        self.assertEqual(life._resolve_context_provider("intentions", "place-qq-group-42", job_kind="wake"), "")
        # Even full wake context assembly for shared chat leaks zero private slices
        assembled = life.assemble_context("place-qq-group-42", {"name": "wake"}, job_kind="wake")
        full = assembled.get("full_rendered") or ""
        self.assertNotIn("PRIVATE_SECRET_THREAD_999", full)
        self.assertNotIn("Recent conversations:", full)
        self.assertNotIn("Alpha Notes", full)

    def test_07_connected_place_internal_or_muted_events_never_block_thought_momentum(self):
        """Regression test: initial place.online (scope='internal') or muted place events
        must never wedge has_pending_work=True or suppress turn.settled -> thought_momentum."""
        model = RecordingChat(["ok"])
        _, life = self._make_ghost_life(model, name="ghost-folder-settled")
        # Simulate non-waking internal/muted events sitting in another chat's waiting list
        life.waiting["place-notes"] = [
            {"kind": "place.online", "scope": "internal", "place": "notes", "time": time.time(), "addressed": False},
            {"kind": "qq.message", "scope": "muted", "place": "qq", "time": time.time(), "addressed": False},
        ]
        ev = {"kind": "turn.settled", "scope": "internal", "chat": "main", "time": time.time(), "data": {"source": "dialogue"}}
        view = life._view(ev, chat="main")
        self.assertFalse(view["facts"]["has_pending_work"])
        taken = life.tree.judge(view)
        self.assertIsNotNone(taken)
        self.assertEqual(taken["node"], "thought_momentum")


if __name__ == "__main__":
    import unittest
    unittest.main()
