"""Phase 1 Unified-Self UX contract tests:
1. Neutral factual wake cues (`[YYYY-MM-DD HH:MM | wake] [Wake: ...]`) with zero scripted
   first-person ventriloquism (`<inner_thought>`, `我看到`, `我要`, `I want to`, etc.) and zero
   implicit assistant-prefill monologues across all wake kinds.
2. Backward compatibility for sessions with legacy stored `<inner_thought>` history records.
3. Occasion/setting-based `Capabilities:` headers (`setting=shared_room`,
   `setting=project_workspace`, `setting=personal_space`) and `_chat_context_framing` with zero
   body-part framing (`mouth-only` / `full-hands`) while preserving all L4 tool/exec invariants.
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (adds src/ and packages/* to sys.path)

from harness.runtime.decision.model import ScriptedChat
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life, MAIN
from harness_agent.places.places import FolderPlace
from harness_agent.runtime.session import format_capability_header
from harness_agent.memory.state import Identity


_FORBIDDEN_VENTRILOQUISM = (
    "<inner_thought>",
    "</inner_thought>",
    "我看到",
    "我要",
    "我刚才",
    "我前面",
    "我刚上线",
    "共享房间那边",
    "我之前记着",
    "手上的事都停下来",
    "我私人工作区那边",
    "我订阅的信息源",
    "现在没什么外事",
    "I just sent",
    "I just finished",
    "I want to",
    "I'll review",
    "I'm online now",
    "Nobody is waiting",
    "Someone just spoke",
    "My private workspace just handed off",
    "Message from the user:",
    "[Self-triggered by my behavior tree]",
)

_FORBIDDEN_BODY_FRAMING = (
    "mouth-only",
    "full-hands",
    "window=shared_room",
    "window=private_project",
    "window=private_1to1",
)


class _RecordingChat(ScriptedChat):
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


class NeutralWakeAndOccasionFramingTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name},
        )
        self.env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def test_01_wake_cues_are_neutral_factual_across_all_wake_kinds_and_personas(self):
        now = time.time()
        cases = [
            (
                "turn_settled_dialogue",
                ["continuing"],
                [{"kind": "turn.settled", "scope": "internal", "time": now, "data": {"source": "dialogue"}}],
                None,
                "[Wake: previous turn settled]",
            ),
            (
                "turn_settled_action",
                ["continuing"],
                [{"kind": "turn.settled", "scope": "internal", "time": now, "data": {"source": "action"}}],
                None,
                "[Wake: previous turn settled]",
            ),
            (
                "world_ready",
                ["started"],
                [{"kind": "world.ready", "scope": "world", "time": now}],
                None,
                "[Wake: session started]",
            ),
            (
                "peer_handoff_room",
                ["intention.due"],
                [{
                    "kind": "intention.due",
                    "scope": "world",
                    "time": now,
                    "data": {"provenance": "shared_room", "source_room": "lounge", "what": "check PR"},
                }],
                None,
                "[Wake: continuing in personal workspace from #lounge]",
            ),
            (
                "calendar_due",
                ["calendar"],
                [{"kind": "calendar.due", "scope": "world", "time": now, "data": {"title": "sync"}}],
                None,
                "[Wake: calendar block due]",
            ),
            (
                "intention_due",
                ["intention"],
                [{"kind": "intention.due", "scope": "world", "time": now, "data": {"what": "check tests"}}],
                None,
                "[Wake: saved intention due]",
            ),
            (
                "quiet_review",
                ["chat.quiet"],
                [{"kind": "chat.quiet", "scope": "internal", "time": now}],
                None,
                "[Wake: quiet review]",
            ),
            (
                "consolidate_ready",
                ["dreaming"],
                [{"kind": "learning.consolidate_ready", "scope": "internal", "time": now}],
                None,
                "[Wake: memory and rule consolidation ready]",
            ),
            (
                "room_handoff",
                ["room.handoff"],
                [{"kind": "room.handoff", "scope": "world", "time": now, "data": {"room": "lounge", "text": "PR merged"}}],
                None,
                "[Wake: sharing personal workspace update in #lounge]",
            ),
            (
                "room_handoff_returning",
                ["room.handoff"],
                [{
                    "kind": "room.handoff",
                    "scope": "world",
                    "time": now,
                    "data": {
                        "room": "lounge",
                        "text": "PR merged",
                        "departure_anchor": {"origin_room": "lounge", "what": "merge PR"},
                    },
                }],
                None,
                "[Wake: returning to #lounge from personal workspace]",
            ),
            (
                "commons_message",
                ["commons.message"],
                [{"kind": "commons.message", "scope": "world", "time": now, "data": {"room": "lounge", "text": "hi"}}],
                None,
                "[Wake: new message in #lounge]",
            ),
            (
                "feed_item",
                ["feed.new_item"],
                [{"kind": "feed.new_item", "scope": "world", "time": now, "data": {"title": "release"}}],
                None,
                "[Wake: new feed item]",
            ),
            (
                "other_world_event",
                ["folder.changed"],
                [{"kind": "folder.changed", "scope": "world", "time": now}],
                None,
                "[Wake: new event (folder.changed)]",
            ),
            (
                "open_idle",
                ["open quiet time"],
                [],
                None,
                "[Wake: open quiet time]",
            ),
            (
                "restart_resume",
                ["resumed_after_restart"],
                [],
                None,
                "[Wake: resumed after host restart]",
            ),
        ]

        for label, persona in (
            ("zh", "你是 Neon。主动、外向、好奇。"),
            ("en", "You are calm, curious, and independent."),
        ):
            model = _RecordingChat(["quiet"] * (len(cases) + 2))
            ident = Identity(f"neutral-wake-{label}")
            (ident.directory / "SOUL.md").write_text(persona, encoding="utf-8")
            life = self._track(Life(ident, model=lambda *a, **k: model, orient_on_start=False))
            sess = life._session(MAIN)
            sess.chat = model

            for name, why, events, extra, expected_cue in cases:
                with self.subTest(persona=label, case=name):
                    cue = sess._wake_cue(why, events, extra)
                    self.assertEqual(cue, expected_cue)
                    for bad in _FORBIDDEN_VENTRILOQUISM:
                        self.assertNotIn(bad, cue)

                    before = len(model.recorded)
                    res = sess.wake(why, events, extra_context=extra)
                    if name == "restart_resume":
                        # Restart resume intentionally preserves direct-reply semantics
                        self.assertEqual(res, "quiet")
                    else:
                        self.assertIsNone(res)
                    self.assertEqual(len(model.recorded), before + 1)
                    call = model.recorded[-1]
                    payload = _flat_messages(call)
                    self.assertRegex(payload, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| wake\]")
                    self.assertIn(expected_cue, payload)
                    for bad in _FORBIDDEN_VENTRILOQUISM:
                        self.assertNotIn(bad, payload, f"forbidden ventriloquism {bad!r} leaked in {name}")
                    # System prompt must describe [Wake: ...] cues, never <inner_thought>
                    self.assertNotIn("<inner_thought>", call["system"])
                    self.assertIn("[Wake:", call["system"])

        # Restart resume preserves explicit resume_note without wrapping in <inner_thought>
        res_model = _RecordingChat(["back on track"])
        ident_res = Identity("neutral-restart-note")
        life_res = self._track(Life(ident_res, model=lambda *a, **k: res_model, orient_on_start=False))
        sess_res = life_res._session(MAIN)
        sess_res.chat = res_model
        sess_res.wake(
            ["resumed_after_restart"],
            [],
            extra_context={"resume_note": "Host restarted after update."},
        )
        res_payload = _flat_messages(res_model.recorded[0])
        self.assertIn("[Wake: resumed after host restart]", res_payload)
        self.assertIn("Host restarted after update.", res_payload)
        self.assertNotIn("<inner_thought>", res_payload)

    def test_02_no_fake_assistant_prefill_by_default_and_explicit_opt_in_still_works(self):
        # Even when supports_prefill=True, normal wakes must NOT inject a trailing fake
        # assistant monologue.
        model = _RecordingChat(["quiet reflection", "continued from explicit prefill"], supports_prefill=True)
        ident = Identity("neutral-prefill")
        life = self._track(Life(ident, model=lambda *a, **k: model, orient_on_start=False))
        sess = life._session(MAIN)
        sess.chat = model

        sess.wake(["open quiet time"], [])
        msgs_default = model.recorded[0]["messages"]
        self.assertEqual(msgs_default[-1]["role"], "user")
        self.assertIn("[Wake: open quiet time]", str(msgs_default[-1]["content"]))
        for bad in _FORBIDDEN_VENTRILOQUISM:
            self.assertNotIn(bad, _flat_messages(model.recorded[0]))

        # When a caller explicitly supplies extra_context["prefill_thought"], opt-in prefill
        # routes cleanly to trailing role='assistant' without <inner_thought> tags.
        sess.wake(["open quiet time"], [], extra_context={"prefill_thought": "Checking build status:"})
        msgs_opt_in = model.recorded[1]["messages"]
        self.assertEqual(msgs_opt_in[-1]["role"], "assistant")
        self.assertEqual(msgs_opt_in[-1]["content"], "Checking build status:")
        preceding_user = "\n".join(str(m.get("content") or "") for m in msgs_opt_in[:-1] if m.get("role") == "user")
        self.assertNotIn("<inner_thought>", preceding_user)

    def test_03_backward_compatibility_with_legacy_inner_thought_history(self):
        # Older stored session state containing legacy `<inner_thought>` messages must load
        # cleanly while new wakes emit neutral factual cues.
        model = _RecordingChat(["all clear"])
        ident = Identity("legacy-compat")
        life = self._track(Life(ident, model=lambda *a, **k: model, orient_on_start=False))
        sess = life._session(MAIN)
        sess.chat = model
        sess.state["messages"] = [
            {"role": "user", "content": "[2026-12-01 09:00 | self]\n\n<inner_thought>我看到房间里刚有人说话</inner_thought>"},
            {"role": "assistant", "content": "Checked and noted."},
        ]
        sess._save()

        # Re-open a fresh session against the same state directory
        life.sessions.pop(MAIN, None)
        sess2 = life._session(MAIN)
        sess2.chat = model
        res = sess2.wake(["open quiet time"], [])
        self.assertIsNone(res)
        self.assertEqual(len(model.recorded), 1)
        last_msg = str(model.recorded[0]["messages"][-1]["content"])
        self.assertIn("[Wake: open quiet time]", last_msg)
        self.assertNotIn("<inner_thought>", last_msg)

    def test_04_occasion_based_capability_framing_replaces_body_part_metaphors_and_keeps_l4(self):
        ident = Identity("occasion-framing")
        proj = self.root / "proj_occ"
        proj.mkdir()
        commons = self._track(CommonsSpace(self.root / "commons-occ"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _RecordingChat(["ok"]), orient_on_start=False))
        life.places["proj_occ"] = FolderPlace(
            {"id": "proj_occ", "kind": "folder", "name": "proj_occ", "title": "proj_occ", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        life.attach_commons(commons)
        room = "place-commons-room-lounge"
        ext_room = "place-ext-room-1"
        proj_chat = "place-proj_occ"
        life.chats.ensure(room, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        life.chats.ensure(ext_room, kind="place", title="Telegram Group", place="telegram", thing="group:1")
        life.chats.ensure(proj_chat, kind="place", title="proj_occ", place="proj_occ")

        # 1. Local Commons shared room
        life.levels[room] = "other"
        hdr_commons = life.capability_header(room)
        self.assertIn("Capabilities: setting=shared_room (commons:room:lounge)", hdr_commons)
        self.assertIn("trust=local-commons (other)", hdr_commons)
        self.assertIn("exec=none (room/host tools only)", hdr_commons)
        self.assertIn("tools=", hdr_commons)
        self.assertIn("intend(handoff-only)", hdr_commons)
        self.assertIn("memory_write=chat,global,scoped(shared)", hdr_commons)

        # 2. External shared room
        life.levels[ext_room] = "other"
        hdr_ext = life.capability_header(ext_room)
        self.assertIn("Capabilities: setting=shared_room (telegram:group:1)", hdr_ext)
        self.assertIn("trust=external-shared (other)", hdr_ext)
        self.assertIn("exec=none (room/host tools only)", hdr_ext)
        self.assertIn("memory_write=chat(shared)", hdr_ext)

        # 3. Private project workspace (normal vs read-only plan mode)
        life.levels[proj_chat] = "owner"
        life.chats.update(proj_chat, mode="auto")
        hdr_proj = life.capability_header(proj_chat)
        self.assertIn("Capabilities: setting=project_workspace (place:proj_occ, chat:place-proj_occ)", hdr_proj)
        self.assertIn("trust=private (owner)", hdr_proj)
        self.assertIn("shell/python", hdr_proj)

        life.chats.update(proj_chat, mode="plan")
        hdr_proj_ro = life.capability_header(proj_chat)
        self.assertIn("Capabilities: setting=project_workspace (place:proj_occ, chat:place-proj_occ, read-only)", hdr_proj_ro)
        self.assertIn("shell/python(read-only)", hdr_proj_ro)

        # 4. Private personal 1:1 space (normal vs read-only)
        life.levels[MAIN] = "owner"
        life.chats.update(MAIN, mode="auto")
        hdr_main = life.capability_header(MAIN)
        self.assertIn("Capabilities: setting=personal_space (main)", hdr_main)
        self.assertIn("trust=private (owner)", hdr_main)
        self.assertIn("shell/python", hdr_main)

        hdr_main_ro = format_capability_header(
            chat_id=MAIN,
            is_shared=False,
            is_commons=False,
            level="owner",
            mode="plan",
            exec_part="shell/python(read-only), workspace",
            mem_write="global,chat,scoped",
            read_only=True,
        )
        self.assertIn("Capabilities: setting=personal_space (main, read-only)", hdr_main_ro)

        # 5. Session fallback header and _chat_context_framing + prompts carry zero body-part metaphors
        sess_room = life._session(room)
        sess_room.authority = "other"
        sess_room.capability_header = None
        fallback_hdr = sess_room._capability_header()
        self.assertIn("Capabilities: setting=shared_room (commons:room:lounge)", fallback_hdr)

        framing = sess_room._chat_context_framing()
        self.assertIn("You are in a shared multi-participant room (commons:room:lounge).", framing)
        self.assertIn("Local shell commands, file edits, and external-account tools are not enabled in this setting", framing)

        sess_room._task_run = SimpleNamespace(native_agent=False, uses_native_tools=True)
        sys_native_tools = sess_room._system_prompt()
        sess_room._task_run = SimpleNamespace(native_agent=False, uses_native_tools=False)
        sys_xml = sess_room._system_prompt()
        native_agent_prompt = sess_room._native_agent_prompt()

        for text in (
            hdr_commons,
            hdr_ext,
            hdr_proj,
            hdr_proj_ro,
            hdr_main,
            hdr_main_ro,
            fallback_hdr,
            framing,
            sys_native_tools,
            sys_xml,
            native_agent_prompt,
        ):
            for forbidden in _FORBIDDEN_BODY_FRAMING:
                self.assertNotIn(forbidden, text, f"forbidden body-part/window framing {forbidden!r} found in {text!r}")

        for prompt in (sys_native_tools, sys_xml, native_agent_prompt):
            self.assertNotIn("<inner_thought>", prompt)
            self.assertIn("[YYYY-MM-DD HH:MM | wake]", prompt)
            self.assertIn("[Wake:", prompt)


if __name__ == "__main__":
    import unittest
    unittest.main()
