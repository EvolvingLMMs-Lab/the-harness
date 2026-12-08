"""Fail-before/pass-after regression tests for `Life.assemble_context` event pass-through:
ensures Behavior Tree `inject` leaves conditioned on `event` (`intention.due`,
`session.model_changed`, `session.compacted`, `resumed_after_restart`, etc.) match during
turn context assembly across single-event wakes, multi-event batches (with deduplication
and Selector preservation), and strict L4 shared-room isolation.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import MAIN, Life
from harness_agent.memory.state import Identity


class AssembleContextEventPassthroughTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        env_home = str(self.root / "home")
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home})
        self._env.start()
        self.identity = Identity("default", create=True)
        self.chats = Chats(self.identity)
        self.life = Life(self.identity)
        self.life.model_factory = lambda *a, **kw: SimpleNamespace(model="test-model", backend="openai")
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

    def _remember_scoped(self, key: str, text: str, *, visibility: str = "shared") -> None:
        rev = self.identity.memory(private=True)["revision"]
        self.identity.remember(
            key,
            text,
            source=MAIN,
            expected=rev,
            scope="scoped",
            visibility=visibility,
        )

    def _add_inject_leaf(self, name: str, *, when: dict, inject: dict, parent: str = "context_assembly", order: float = 900.0) -> None:
        self.life.tree.evolve(
            authority="own",
            op="add",
            name=name,
            parent=parent,
            order=order,
            kind="leaf",
            when=when,
            do={"inject": inject},
            about=f"test inject {name}",
        )

    def _prepare_wake_session(self, chat: str, events: list[dict], *, why: list[str] | None = None):
        sess = self.life._session(chat)
        sess._job_kind = "wake"
        sess._wake_restart_resume = bool(why and "resumed_after_restart" in why)
        sess._current_wake_events = list(events)
        sess._current_action = {
            "name": "wake",
            "chat": chat,
            "place": sess.bound_place,
            "others": bool(sess.place and sess.place.get("others")),
            "silent_only": False,
            "args": {
                "why": list(why or ["event"]),
                "event_kinds": [e.get("kind") for e in events if isinstance(e, dict)],
            },
        }
        sess._turn_injected_nodes.clear()
        return sess

    def test_event_conditioned_inject_nodes_mount_into_turn_context(self):
        self._remember_scoped("handoff_checklist", "CHECKLIST_HANDOFF_BODY")
        self._remember_scoped("model_switch_note", "MODEL_SWITCH_RECHECK_BODY")
        self._remember_scoped("acp_compact_note", "ACP_INFERRED_COMPACT_BODY")
        self._remember_scoped("restart_resume_note", "RESTART_RESUME_CHECK_BODY")

        self._add_inject_leaf(
            "ctx_on_peer_handoff",
            when={"event": "intention.due", "match": {"untrusted_source": True}},
            inject={"memory": ["handoff_checklist"], "text": "INLINE_HANDOFF_HINT"},
            order=901.0,
        )
        self._add_inject_leaf(
            "ctx_on_model_changed",
            when={"event": "session.model_changed"},
            inject={"memory": ["model_switch_note"]},
            order=902.0,
        )
        self._add_inject_leaf(
            "ctx_on_acp_inferred_compact",
            when={"event": "session.compacted", "match": {"how": "acp_inferred_drop", "inferred": True}},
            inject={"memory": ["acp_compact_note"]},
            order=903.0,
        )
        self._add_inject_leaf(
            "ctx_on_restart_resume",
            when={"event": "resumed_after_restart"},
            inject={"memory": ["restart_resume_note"]},
            order=904.0,
        )

        # 1. intention.due (peer handoff)
        ev_handoff = {
            "kind": "intention.due",
            "scope": "internal",
            "own": False,
            "chat": MAIN,
            "data": {"id": "i-1", "what": "verify PR", "untrusted_source": True, "source_room": "lounge"},
        }
        sess = self._prepare_wake_session(MAIN, [ev_handoff])
        ctx = sess._turn_context()
        self.assertIn("CHECKLIST_HANDOFF_BODY", ctx)
        self.assertIn("INLINE_HANDOFF_HINT", ctx)
        self.assertNotIn("MODEL_SWITCH_RECHECK_BODY", ctx)
        self.assertEqual(ctx.count("CHECKLIST_HANDOFF_BODY"), 1)

        # 2. session.model_changed
        ev_model = {
            "kind": "session.model_changed",
            "scope": "internal",
            "own": False,
            "chat": MAIN,
            "data": {"chat": MAIN, "change_scope": "chat", "old_model": "m1", "new_model": "m2"},
        }
        sess = self._prepare_wake_session(MAIN, [ev_model])
        ctx = sess._turn_context()
        self.assertIn("MODEL_SWITCH_RECHECK_BODY", ctx)
        self.assertNotIn("CHECKLIST_HANDOFF_BODY", ctx)

        # 3. session.compacted (inferred drop vs manual non-match)
        ev_compact_manual = {
            "kind": "session.compacted",
            "scope": "internal",
            "own": False,
            "chat": MAIN,
            "data": {"chat": MAIN, "how": "manual", "inferred": False},
        }
        sess = self._prepare_wake_session(MAIN, [ev_compact_manual])
        self.assertNotIn("ACP_INFERRED_COMPACT_BODY", sess._turn_context())

        ev_compact_inferred = {
            "kind": "session.compacted",
            "scope": "internal",
            "own": False,
            "chat": MAIN,
            "data": {
                "chat": MAIN,
                "how": "acp_inferred_drop",
                "inferred": True,
                "tokens_before": 140_000,
                "tokens_after": 30_000,
            },
        }
        sess = self._prepare_wake_session(MAIN, [ev_compact_inferred])
        self.assertIn("ACP_INFERRED_COMPACT_BODY", sess._turn_context())

        # 4. resumed_after_restart (explicit event AND synthesized when why has resumed_after_restart)
        ev_resume = {"kind": "resumed_after_restart", "scope": "life", "data": {"version": "0.89.0"}}
        sess = self._prepare_wake_session(MAIN, [ev_resume], why=["resumed_after_restart"])
        self.assertIn("RESTART_RESUME_CHECK_BODY", sess._turn_context())

        sess_synth = self._prepare_wake_session(MAIN, [], why=["resumed_after_restart"])
        self.assertIn("RESTART_RESUME_CHECK_BODY", sess_synth._turn_context())

    def test_multi_event_batch_merges_without_duplicates_and_preserves_selector(self):
        self._remember_scoped("batch_mem_a", "BATCH_MEM_A")
        self._remember_scoped("batch_mem_b", "BATCH_MEM_B")

        self._add_inject_leaf(
            "ctx_batch_model",
            when={"event": "session.model_changed"},
            inject={"memory": ["batch_mem_a"], "text": "TEXT_MODEL_ONCE"},
            order=910.0,
        )
        self._add_inject_leaf(
            "ctx_batch_compact",
            when={"event": "session.compacted"},
            inject={"memory": ["batch_mem_b"], "text": "TEXT_COMPACT_ONCE"},
            order=911.0,
        )
        # Selector subtree: first child overrides fallback child on identical event
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="ctx_compact_selector",
            parent="context_assembly",
            order=912.0,
            kind="selector",
            when={"always": True},
            about="selector test",
        )
        self._add_inject_leaf(
            "ctx_compact_primary",
            parent="ctx_compact_selector",
            order=10.0,
            when={"event": "session.compacted", "match": {"inferred": True}},
            inject={"text": "SELECTOR_PRIMARY_INFERRED"},
        )
        self._add_inject_leaf(
            "ctx_compact_fallback",
            parent="ctx_compact_selector",
            order=20.0,
            when={"event": "session.compacted"},
            inject={"text": "SELECTOR_FALLBACK_GENERIC"},
        )

        ev_m1 = {"kind": "session.model_changed", "scope": "internal", "own": False, "chat": MAIN, "data": {"old_model": "a", "new_model": "b"}}
        ev_m2 = {"kind": "session.model_changed", "scope": "internal", "own": False, "chat": MAIN, "data": {"old_model": "a", "new_model": "b"}}
        ev_c = {"kind": "session.compacted", "scope": "internal", "own": False, "chat": MAIN, "data": {"how": "acp_inferred_drop", "inferred": True}}

        sess = self._prepare_wake_session(MAIN, [ev_m1, ev_m2, ev_c])
        ctx = sess._turn_context()
        self.assertEqual(ctx.count("BATCH_MEM_A"), 1)
        self.assertEqual(ctx.count("BATCH_MEM_B"), 1)
        # Check injected bullet lines specifically (the custom-tree summary also prints node definitions)
        self.assertEqual(ctx.count("\n- TEXT_MODEL_ONCE"), 1)
        self.assertEqual(ctx.count("\n- TEXT_COMPACT_ONCE"), 1)
        self.assertEqual(ctx.count("\n- SELECTOR_PRIMARY_INFERRED"), 1)
        self.assertEqual(ctx.count("\n- SELECTOR_FALLBACK_GENERIC"), 0)

        # Usage count recorded strictly once per fired leaf despite duplicate event & notes + _turn_context pass
        self.assertEqual(int(self.life.tree.node("ctx_batch_model").get("uses") or 0), 1)
        self.assertEqual(int(self.life.tree.node("ctx_batch_compact").get("uses") or 0), 1)

    def test_shared_room_never_reads_other_chats_events_or_private_memories(self):
        self._remember_scoped("secret_handoff_note", "TOP_SECRET_PRIVATE_ONLY", visibility="private")
        self._remember_scoped("public_room_note", "PUBLIC_ROOM_SHARED_NOTE", visibility="shared")

        self._add_inject_leaf(
            "ctx_private_handoff_leak_probe",
            when={"event": "intention.due"},
            inject={"memory": ["secret_handoff_note"], "text": "PRIVATE_HANDOFF_TEXT"},
            order=920.0,
        )
        self._add_inject_leaf(
            "ctx_room_message_probe",
            when={"event": "commons.message"},
            inject={"memory": ["secret_handoff_note", "public_room_note"]},
            order=921.0,
        )

        # Active private wake event on MAIN must NEVER spill into shared room context assembly
        ev_private = {
            "kind": "intention.due",
            "scope": "internal",
            "own": False,
            "chat": MAIN,
            "data": {"id": "i-priv", "what": "owner secret task"},
        }
        self._prepare_wake_session(MAIN, [ev_private])

        room_chat = "place-commons-room-lounge"
        self.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        ev_room = {
            "kind": "commons.message",
            "scope": "world",
            "own": False,
            "chat": room_chat,
            "place": "commons",
            "data": {"room": "lounge", "sender": "opus", "text": "hello"},
        }
        # Even if a mismatched foreign-chat event were erroneously passed, L4 confinement drops it
        room_sess = self._prepare_wake_session(room_chat, [ev_room, ev_private])
        room_ctx = room_sess._turn_context()
        self.assertIn("PUBLIC_ROOM_SHARED_NOTE", room_ctx)
        self.assertNotIn("TOP_SECRET_PRIVATE_ONLY", room_ctx)
        self.assertNotIn("PRIVATE_HANDOFF_TEXT", room_ctx)

    def test_assemble_context_backward_compatible_without_events_and_with_explicit_event(self):
        self._add_inject_leaf(
            "ctx_explicit_ev",
            when={"event": "session.model_changed"},
            inject={"text": "EXPLICIT_EVENT_INJECTED"},
            order=930.0,
        )
        # No events -> does not crash and does not match event leaf
        plain = self.life.assemble_context(MAIN, {"name": "respond", "verb": "respond"})
        self.assertNotIn("EXPLICIT_EVENT_INJECTED", plain["rendered"])

        # Explicit event kwarg -> matches directly
        explicit = self.life.assemble_context(
            MAIN,
            {"name": "wake", "verb": "wake"},
            event={"kind": "session.model_changed", "scope": "internal", "own": False, "chat": MAIN, "data": {}},
        )
        self.assertIn("EXPLICIT_EVENT_INJECTED", explicit["rendered"])


if __name__ == "__main__":
    unittest.main()
