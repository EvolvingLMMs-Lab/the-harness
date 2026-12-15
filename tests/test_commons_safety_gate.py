"""Regression and contract tests unifying Commons mutating actions with the L4 safety layer
(`safety.evaluate_policy`): scoped norms, authority levels, chat execution modes (`plan`/`ask`),
and non-bypassable refusals on Private->Room handoffs."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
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
from harness.sdk import Settings, data as harness_data
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        text = self._replies.pop(0) if self._replies else "<done>ok</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class CommonsSafetyGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closers: list = []

    def tearDown(self) -> None:
        for obj in reversed(self._closers):
            try:
                obj.close()
            except Exception:
                pass
        self._closers.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closers.append(obj)
        return obj

    def _make_env(self, ident_id: str = "neon-gate"):
        commons = self._track(CommonsSpace(self.root / f"commons_{ident_id}"))
        commons.start()
        commons.ensure_room("lounge", "Lounge")
        ident = Identity(ident_id)
        ident.rename("Neon")
        life = self._track(
            Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False, commons_space=commons)
        )
        life.attach_commons(commons, connect_place=True)
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(
            room_chat,
            kind="place",
            title="Commons · #Lounge",
            place="commons",
            thing="room:lounge",
        )
        return commons, life, room_chat

    def _add_norm(
        self,
        life: Life,
        *,
        place: str = "commons",
        mode: str = "custom",
        action: str = "deny",
        effects: list[str] | None = None,
        rule: str = "test norm",
    ) -> dict:
        norm = {
            "id": f"n-{len(life.norms) + 1}",
            "place": place,
            "rule": rule,
            "mode": mode,
            "action": action,
            "effects": list(effects or []),
            "by": "owner",
            "status": "active",
        }
        life.norms.append(norm)
        return norm

    def test_01_scoped_deny_norms_refuse_mutating_ops_across_own_and_other_while_reads_and_other_places_unaffected(self):
        commons, life, room_chat = self._make_env("neon-norms")
        self.assertEqual(life.commons_policy(), "do")

        # Seed a message to react to and a self-authored file to delete.
        seed_msg = commons.post_message("lounge", "seed", sender_id="opus", sender_name="Opus")
        seed_file = commons.write_file("notes/mine.md", "hello\n", sender_id=life.identity.id, sender_name=life.identity.name)
        self.assertEqual(seed_file["path"], "notes/mine.md")

        # 1. A deny norm on another place (`repo-a`) MUST NOT spill into `commons`.
        self._add_norm(life, place="repo-a", mode="no_autonomous_write", action="deny", rule="read-only repo-a")
        life.levels[room_chat] = "other"
        ok_send = life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "no spill"})
        self.assertTrue(ok_send.get("ok"), ok_send)
        life.norms.clear()

        # 2. `no_autonomous_write` and `propose_only` on `place="commons"` refuse ALL mutating ops
        #    for both `own` and `other`, while read-only ops remain allowed.
        for norm_mode in ("no_autonomous_write", "propose_only"):
            life.norms.clear()
            self._add_norm(life, place="commons", mode=norm_mode, action="deny", rule=f"commons {norm_mode}")

            for level in ("own", "other"):
                life.levels[room_chat] = level
                life.levels[MAIN] = level

                res_send = life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "blocked"})
                self.assertIn("error", res_send, f"{norm_mode}/{level} commons send")
                self.assertIn("scoped norm active", res_send["error"])

                res_send_msg = life.send_message(room_chat, {"text": "blocked send_message"})
                self.assertIn("error", res_send_msg, f"{norm_mode}/{level} send_message")
                self.assertIn("scoped norm active", res_send_msg["error"])

                res_act_send = life.act(room_chat, "commons.send", None, {"room": "lounge", "text": "blocked act"})
                self.assertEqual(res_act_send.get("end"), "refused", res_act_send)
                self.assertIn("scoped norm active", res_act_send["reason"]["text"])

                res_react = life.commons_action(
                    room_chat,
                    {"op": "react", "room": "lounge", "message_id": seed_msg["id"], "reaction": "ok"},
                )
                self.assertIn("error", res_react, f"{norm_mode}/{level} react")
                self.assertIn("scoped norm active", res_react["error"])

                res_react_msg = life.react_message(room_chat, {"message_id": seed_msg["id"], "reaction": "ok"})
                self.assertIn("error", res_react_msg, f"{norm_mode}/{level} react_message")
                self.assertIn("scoped norm active", res_react_msg["error"])

                res_write = life.commons_action(
                    room_chat,
                    {"op": "write_file", "path": "notes/blocked.md", "content": "nope"},
                )
                self.assertIn("error", res_write, f"{norm_mode}/{level} write_file")
                self.assertIn("scoped norm active", res_write["error"])

                # Own-file delete in a shared room MUST still be refused by active deny norm!
                res_del = life.commons_action(room_chat, {"op": "delete_file", "path": "notes/mine.md"})
                self.assertIn("error", res_del, f"{norm_mode}/{level} delete_file")
                self.assertIn("scoped norm active", res_del["error"])

                res_pres_room = life.set_presence(room_chat, {"text": "blocked presence"})
                self.assertIn("error", res_pres_room, f"{norm_mode}/{level} set_presence in room")
                self.assertIn("scoped norm active", res_pres_room["error"])

                if level == "own":
                    res_room = life.commons_action(MAIN, {"op": "create_room", "room": "new-room"})
                    self.assertIn("error", res_room, f"{norm_mode}/{level} create_room")
                    self.assertIn("scoped norm active", res_room["error"])

                    res_pres_main = life.commons_action(MAIN, {"op": "set_presence", "text": "blocked main"})
                    self.assertIn("error", res_pres_main, f"{norm_mode}/{level} commons set_presence from main")
                    self.assertIn("scoped norm active", res_pres_main["error"])

                    res_act_pres = life.act(room_chat, "commons.set_presence", None, {"text": "blocked act pres"})
                    self.assertEqual(res_act_pres.get("end"), "refused", res_act_pres)
                    self.assertIn("scoped norm active", res_act_pres["reason"]["text"])

                # Read-only ops MUST still succeed.
                self.assertIn("rooms", life.commons_action(room_chat, {"op": "rooms"}))
                self.assertIn("messages", life.commons_action(room_chat, {"op": "read", "room": "lounge"}))
                self.assertIn("files", life.commons_action(room_chat, {"op": "files"}))
                rf = life.commons_action(room_chat, {"op": "read_file", "path": "notes/mine.md"})
                self.assertTrue(rf.get("ok"), rf)

        # 3. Effect-specific deny norms (`send`, `change`, `delete`) target their exact effect class.
        # 3a. `deny send` blocks `send` and `react`, but allows `write_file` and `delete_file`.
        life.norms.clear()
        self._add_norm(life, place="commons", action="deny", effects=["send"], rule="no commons send")
        for level in ("own", "other"):
            life.levels[room_chat] = level
            self.assertIn("scoped norm active", life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "no"})["error"])
            self.assertIn(
                "scoped norm active",
                life.commons_action(room_chat, {"op": "react", "room": "lounge", "message_id": seed_msg["id"], "reaction": "ok"})["error"],
            )
            self.assertTrue(
                life.commons_action(room_chat, {"op": "write_file", "path": f"notes/w-{level}.md", "content": "ok"}).get("ok")
            )

        # 3b. `deny change` blocks `write_file`, `set_presence`, `create_room`, but allows `send`.
        life.norms.clear()
        self._add_norm(life, place="commons", action="deny", effects=["change"], rule="no commons change")
        life.levels[room_chat] = "other"
        self.assertIn("scoped norm active", life.commons_action(room_chat, {"op": "write_file", "path": "notes/x.md", "content": "no"})["error"])
        self.assertIn("scoped norm active", life.set_presence(room_chat, {"text": "no"})["error"])
        life.levels[MAIN] = "own"
        self.assertIn("scoped norm active", life.commons_action(MAIN, {"op": "create_room", "room": "blocked-rm"})["error"])
        self.assertIn("scoped norm active", life.commons_action(MAIN, {"op": "set_presence", "text": "no"})["error"])
        self.assertTrue(life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "still allowed"}).get("ok"))

        # 3c. `deny delete` blocks `delete_file` (for both `own` and own-file `other` in a room),
        #     while `write_file` and `send` remain allowed.
        life.norms.clear()
        self._add_norm(life, place="commons", action="deny", effects=["delete"], rule="no commons delete")
        for level in ("own", "other"):
            life.levels[room_chat] = level
            res_del = life.commons_action(room_chat, {"op": "delete_file", "path": "notes/mine.md"})
            self.assertIn("error", res_del)
            self.assertIn("scoped norm active", res_del["error"])
        self.assertTrue(life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "send ok"}).get("ok"))
        self.assertTrue(life.commons_action(room_chat, {"op": "write_file", "path": "notes/still-ok.md", "content": "ok"}).get("ok"))
        # Original file still intact on disk.
        self.assertTrue(life.commons_action(room_chat, {"op": "read_file", "path": "notes/mine.md"}).get("ok"))

    def test_02_owner_turn_deny_send_or_delete_norm_in_auto_mode_prompts_via_approvals(self):
        commons, life, room_chat = self._make_env("neon-owner-norm")
        commons.write_file("notes/target.md", "data\n", sender_id=life.identity.id, sender_name=life.identity.name)
        life.levels[MAIN] = "owner"
        life.chat_change(MAIN, "mode", mode="auto")

        # 1. Owner turn + `deny send` norm -> prompts via `approvals.ask` (rejected blocks; approved runs).
        self._add_norm(life, place="commons", action="deny", effects=["send"], rule="ask before posting")
        asked: list[tuple] = []

        def _deny_then_allow(chat, summary, **kw):
            asked.append((chat, summary, kw))
            return ("rejected", "hold") if len(asked) == 1 else ("approved", "")

        with mock.patch.object(life.approvals, "ask", side_effect=_deny_then_allow):
            r_deny = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "first try"})
            self.assertIn("error", r_deny)
            self.assertEqual(len(asked), 1)
            self.assertEqual(asked[0][2].get("effect"), "send")
            self.assertEqual(asked[0][2].get("verb"), "commons.send")
            self.assertEqual(life.waiting.get(room_chat) or [], [])

            r_ok = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "second try"})
            self.assertTrue(r_ok.get("ok"), r_ok)
            self.assertTrue(r_ok.get("owner_approved"), r_ok)
            self.assertEqual(len(asked), 2)

        # 2. Owner turn + `deny delete` norm -> prompts via `approvals.ask` with `effect="delete"`.
        life.norms.clear()
        self._add_norm(life, place="commons", action="deny", effects=["delete"], rule="ask before delete")
        asked.clear()
        with mock.patch.object(life.approvals, "ask", side_effect=_deny_then_allow):
            d_deny = life.commons_action(MAIN, {"op": "delete_file", "path": "notes/target.md"})
            self.assertIn("error", d_deny)
            self.assertEqual(asked[0][2].get("effect"), "delete")
            self.assertEqual(asked[0][2].get("verb"), "commons.delete_file")
            self.assertEqual(len(commons.list_files()), 1)

            d_ok = life.commons_action(MAIN, {"op": "delete_file", "path": "notes/target.md"})
            self.assertTrue(d_ok.get("ok"), d_ok)
            self.assertEqual(commons.list_files(), [])

    def test_03_plan_mode_refuses_all_mutating_commons_ops_on_owner_and_own_while_reads_succeed(self):
        commons, life, room_chat = self._make_env("neon-plan")
        seed_msg = commons.post_message("lounge", "hello", sender_id="opus", sender_name="Opus")
        commons.write_file("notes/keep.md", "keep\n", sender_id=life.identity.id, sender_name=life.identity.name)

        life.chat_change(MAIN, "mode", mode="plan")
        life.chat_change(room_chat, "mode", mode="plan")

        for level in ("owner", "own"):
            life.levels[MAIN] = level
            life.levels[room_chat] = level

            for label, res in [
                ("send", life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "nope"})),
                ("send_message", life.send_message(room_chat, {"text": "nope"})),
                ("react", life.commons_action(room_chat, {"op": "react", "room": "lounge", "message_id": seed_msg["id"], "reaction": "ok"})),
                ("write_file", life.commons_action(room_chat, {"op": "write_file", "path": "notes/p.md", "content": "nope"})),
                ("delete_file", life.commons_action(room_chat, {"op": "delete_file", "path": "notes/keep.md"})),
                ("create_room", life.commons_action(MAIN, {"op": "create_room", "room": "plan-room"})),
                ("set_presence_room", life.set_presence(room_chat, {"text": "nope"})),
                ("set_presence_main_commons", life.commons_action(MAIN, {"op": "set_presence", "text": "nope"})),
            ]:
                self.assertIn("error", res, f"plan/{level}/{label} should be refused")
                self.assertIn("Plan mode is read-only", res["error"], f"plan/{level}/{label}: {res}")

            act_send = life.act(room_chat, "commons.send", None, {"room": "lounge", "text": "nope"})
            self.assertEqual(act_send.get("end"), "refused")
            self.assertIn("Plan mode is read-only", act_send["reason"]["text"])

            # Read-only ops MUST succeed in plan mode.
            self.assertIn("rooms", life.commons_action(room_chat, {"op": "rooms"}))
            self.assertIn("messages", life.commons_action(room_chat, {"op": "read", "room": "lounge"}))
            self.assertIn("files", life.commons_action(room_chat, {"op": "files"}))
            self.assertTrue(life.commons_action(room_chat, {"op": "read_file", "path": "notes/keep.md"}).get("ok"))

        self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)
        self.assertEqual([f["path"] for f in commons.list_files()], ["notes/keep.md"])

    def test_04_ask_mode_prompts_under_policy_do_and_approved_handoff_delivers_without_double_prompt(self):
        commons, life, room_chat = self._make_env("neon-ask-mode")
        self.assertEqual(life.commons_policy(), "do")
        seed_msg = commons.post_message("lounge", "hello", sender_id="opus", sender_name="Opus")
        commons.write_file("notes/ask.md", "x\n", sender_id=life.identity.id, sender_name=life.identity.name)

        life.chat_change(MAIN, "mode", mode="ask")
        life.chat_change(room_chat, "mode", mode="ask")
        life.levels[MAIN] = "owner"
        life.levels[room_chat] = "own"

        asked: list[tuple] = []

        def _approve(chat, summary, **kw):
            asked.append((chat, summary, kw))
            return ("approved", "")

        # 1. Direct mutating ops under `mode="ask"` prompt even though `commons_policy == "do"`.
        with mock.patch.object(life.approvals, "ask", side_effect=_approve):
            self.assertTrue(
                life.commons_action(room_chat, {"op": "write_file", "path": "notes/ask2.md", "content": "ok"}).get("ok")
            )
            self.assertTrue(
                life.commons_action(room_chat, {"op": "react", "room": "lounge", "message_id": seed_msg["id"], "reaction": "ok"}).get("ok")
            )
            self.assertTrue(life.set_presence(room_chat, {"text": "in ask mode"}).get("ok"))
            self.assertTrue(life.commons_action(MAIN, {"op": "create_room", "room": "ask-room"}).get("ok"))
            self.assertTrue(life.commons_action(room_chat, {"op": "delete_file", "path": "notes/ask.md"}).get("ok"))

        self.assertEqual(
            [kw.get("verb") for _, _, kw in asked],
            ["commons.write_file", "commons.react", "commons.set_presence", "commons.create_room", "commons.delete_file"],
        )
        self.assertEqual(asked[-1][2].get("effect"), "delete")

        # 2. Private->Room handoff in `mode="ask"` prompts ONCE on private side, stamps
        #    `owner_approved=True`, and delivers in `room_chat` (also in `mode="ask"`) WITHOUT double-prompting.
        asked.clear()
        with mock.patch.object(life.approvals, "ask", side_effect=_approve):
            queued = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "handoff in ask mode"})
            self.assertTrue(queued.get("ok"), queued)
            self.assertTrue(queued.get("routed_to_room_seat"), queued)
            self.assertTrue(queued.get("owner_approved"), queued)
            self.assertEqual(len(asked), 1)
            action_id = queued["action_id"]

            delivered = life.commons_action(
                room_chat,
                {"op": "send", "room": "lounge", "text": "handoff in ask mode", "handoff_id": action_id},
            )
            self.assertTrue(delivered.get("ok"), delivered)
            self.assertEqual(len(asked), 1, "room delivery must not double-prompt for owner-approved handoff")

    def test_05_new_deny_norm_still_refuses_pending_owner_approved_handoff(self):
        commons, life, room_chat = self._make_env("neon-handoff-refuse")
        life.set_commons_policy("ask")
        life.levels[MAIN] = "owner"

        asked: list[tuple] = []

        def _approve(chat, summary, **kw):
            asked.append((chat, summary, kw))
            return ("approved", "")

        with mock.patch.object(life.approvals, "ask", side_effect=_approve):
            queued = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "approved before deny norm"})
            self.assertTrue(queued.get("ok"), queued)
            self.assertTrue(queued.get("owner_approved"), queued)
            action_id = queued["action_id"]
            self.assertEqual(len(asked), 1)

            # Owner subsequently adds a scoped `deny send` norm on `place="commons"`.
            self._add_norm(life, place="commons", action="deny", effects=["send"], rule="freeze commons sends")

            for level in ("own", "other"):
                life.levels[room_chat] = level
                refused_commons = life.commons_action(
                    room_chat,
                    {"op": "send", "room": "lounge", "text": "approved before deny norm", "handoff_id": action_id},
                )
                self.assertIn("error", refused_commons)
                self.assertIn("scoped norm active", refused_commons["error"])

                refused_send = life.send_message(
                    room_chat,
                    {"text": "approved before deny norm", "handoff_id": action_id},
                )
                self.assertIn("error", refused_send)
                self.assertIn("scoped norm active", refused_send["error"])

        self.assertEqual(len(asked), 1)
        self.assertEqual(commons.read_room("lounge")["messages"], [])

    def test_06_policy_do_normal_operations_and_send_message_approved_handoff_regressions(self):
        commons, life, room_chat = self._make_env("neon-regress")
        self.assertEqual(life.commons_policy(), "do")
        seed_msg = commons.post_message("lounge", "hey neon", sender_id="opus", sender_name="Opus")

        # 1. Normal `commons_policy="do"` works with ZERO approval prompts for `other` and `own`.
        with mock.patch.object(life.approvals, "ask", side_effect=AssertionError("unexpected approval prompt")):
            for level in ("other", "own"):
                life.levels[room_chat] = level
                self.assertTrue(
                    life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": f"hi as {level}"}).get("ok")
                )
                self.assertTrue(
                    life.commons_action(
                        room_chat,
                        {"op": "react", "room": "lounge", "message_id": seed_msg["id"], "reaction": "ok"},
                    ).get("ok")
                )
                self.assertTrue(
                    life.commons_action(
                        room_chat,
                        {"op": "write_file", "path": f"notes/self-{level}.md", "content": "ok\n"},
                    ).get("ok")
                )
                self.assertTrue(
                    life.commons_action(room_chat, {"op": "delete_file", "path": f"notes/self-{level}.md"}).get("ok")
                )
                self.assertTrue(life.set_presence(room_chat, {"text": f"active as {level}"}).get("ok"))

            life.levels[MAIN] = "own"
            handoff = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "from workspace"})
            self.assertTrue(handoff.get("ok"), handoff)
            self.assertTrue(handoff.get("routed_to_room_seat"), handoff)
            self.assertFalse(handoff.get("owner_approved"))

            # Non-Commons `level="other"` chats (e.g. shared DMs without `place="commons"`) MUST be refused.
            commons.write_file("notes/dm-guard.md", "keep\n", sender_id=life.identity.id, sender_name=life.identity.name)
            life.levels["shared-dm-1"] = "other"
            self.assertIn("error", life.commons_action("shared-dm-1", {"op": "write_file", "path": "notes/hijack.md", "content": "x"}))
            self.assertIn("error", life.commons_action("shared-dm-1", {"op": "delete_file", "path": "notes/dm-guard.md"}))

        # 2. Under `policy="ask"`, `send_message` passes `room_slug` & `explicit_hid` so an
        #    owner-approved Private->Room handoff delivers without a second approval prompt.
        life.set_commons_policy("ask")
        life.levels[MAIN] = "owner"
        asked: list[tuple] = []

        def _approve_once(chat, summary, **kw):
            asked.append((chat, summary, kw))
            return ("approved", "")

        with mock.patch.object(life.approvals, "ask", side_effect=_approve_once):
            queued = life.commons_action(MAIN, {"op": "send", "room": "lounge", "text": "deliver via send_message"})
            self.assertTrue(queued.get("ok"), queued)
            self.assertTrue(queued.get("owner_approved"), queued)
            hid = queued["action_id"]
            self.assertEqual(len(asked), 1)

            life.levels[room_chat] = "own"
            sent = life.send_message(room_chat, {"text": "deliver via send_message", "handoff_id": hid})
            self.assertTrue(sent.get("ok"), sent)
            self.assertEqual(len(asked), 1, "send_message must not double-prompt for owner-approved handoff")
            self.assertIn(hid, sent.get("completed_handoffs") or [])

    def test_07_global_approvals_mode_does_not_leak_into_non_owner_commons_turns(self):
        # Probe P1 regression: global `approvals.mode` (`ask` / `plan`) must NOT govern
        # non-owner Commons turns (`other` / `own`) when the room chat has no explicit `mode`.
        for global_mode in ("ask", "plan"):
            commons, life, room_chat = self._make_env(f"neon-global-{global_mode}")
            self.assertEqual(life.commons_policy(), "do")
            self.assertNotIn("mode", life.chats.meta(room_chat))
            Settings(harness_data()).update({"approvals": {"mode": global_mode}})

            # 1. Non-owner turns (`other`, `own`) in a room chat with NO explicit mode
            #    execute `send` and `write_file` with 0 approval prompts and no refusal.
            with mock.patch.object(life.approvals, "ask", side_effect=AssertionError("unexpected approval prompt")):
                for level in ("other", "own"):
                    life.levels[room_chat] = level
                    res_send = life.commons_action(
                        room_chat,
                        {"op": "send", "room": "lounge", "text": f"global {global_mode} as {level}"},
                    )
                    self.assertTrue(res_send.get("ok"), f"global={global_mode} level={level} send: {res_send}")
                    res_write = life.commons_action(
                        room_chat,
                        {"op": "write_file", "path": f"notes/global-{global_mode}-{level}.md", "content": "ok\n"},
                    )
                    self.assertTrue(res_write.get("ok"), f"global={global_mode} level={level} write: {res_write}")

            # 2. Under the same global `approvals.mode`, an `owner` turn STILL enforces `plan` / `ask`.
            life.levels[room_chat] = "owner"
            life.levels[MAIN] = "owner"
            if global_mode == "plan":
                owner_send = life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "owner plan"})
                self.assertIn("error", owner_send)
                self.assertIn("Plan mode is read-only", owner_send["error"])
                owner_main = life.commons_action(MAIN, {"op": "create_room", "room": "plan-blocked"})
                self.assertIn("error", owner_main)
                self.assertIn("Plan mode is read-only", owner_main["error"])
            else:
                asked_owner: list[tuple] = []

                def _approve_owner(chat, summary, **kw):
                    asked_owner.append((chat, summary, kw))
                    return ("approved", "")

                with mock.patch.object(life.approvals, "ask", side_effect=_approve_owner):
                    owner_send = life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "owner ask"})
                    self.assertTrue(owner_send.get("ok"), owner_send)
                    self.assertEqual(len(asked_owner), 1)
                    self.assertEqual(asked_owner[0][2].get("verb"), "commons.send")

            # 3. Once the room chat carries an EXPLICIT `meta["mode"]`, non-owner turns DO enforce it.
            life.chat_change(room_chat, "mode", mode=global_mode)
            self.assertEqual(life.chats.meta(room_chat).get("mode"), global_mode)
            for level in ("other", "own"):
                life.levels[room_chat] = level
                if global_mode == "plan":
                    exp_send = life.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "explicit plan"})
                    self.assertIn("error", exp_send)
                    self.assertIn("Plan mode is read-only", exp_send["error"])
                else:
                    asked_explicit: list[tuple] = []

                    def _approve_explicit(chat, summary, **kw):
                        asked_explicit.append((chat, summary, kw))
                        return ("approved", "")

                    with mock.patch.object(life.approvals, "ask", side_effect=_approve_explicit):
                        exp_send = life.commons_action(
                            room_chat,
                            {"op": "send", "room": "lounge", "text": f"explicit ask {level}"},
                        )
                        self.assertTrue(exp_send.get("ok"), exp_send)
                        self.assertEqual(len(asked_explicit), 1)

    def test_08_direct_set_presence_from_main_aligns_with_plan_mode_and_never_leaks_to_gated_commons(self):
        # Probe P3 regression: direct `set_presence(MAIN)` and `commons_action(MAIN, op='set_presence')`
        # agree under `plan` mode, and direct `set_presence(MAIN)` never mirrors into `commons_space`
        # when Commons is gated by policy (`off`/`ask`), a `deny` norm, or `ask` chat mode.
        commons, life, _room_chat = self._make_env("neon-presence-p3")

        def _commons_presence() -> str:
            by_id = {m["id"]: m for m in commons.members()}
            return str((by_id.get(life.identity.id) or {}).get("presence") or "")

        # Seed initial presence under normal `auto` + `commons_policy="do"`.
        life.levels[MAIN] = "owner"
        seed = life.set_presence(MAIN, {"text": "initial status"})
        self.assertTrue(seed.get("ok"), seed)
        self.assertEqual(life.identity.presence()["text"], "initial status")
        self.assertEqual(_commons_presence(), "initial status")

        # 1. Owner turn in `MAIN` under `plan` mode (inherited global AND explicit): BOTH doors refuse.
        Settings(harness_data()).update({"approvals": {"mode": "plan"}})
        for label, res in [
            ("commons_action_global_plan", life.commons_action(MAIN, {"op": "set_presence", "text": "blocked 1"})),
            ("direct_global_plan", life.set_presence(MAIN, {"text": "blocked 2"})),
        ]:
            self.assertIn("error", res, label)
            self.assertIn("Plan mode is read-only", res["error"], label)
        self.assertEqual(life.identity.presence()["text"], "initial status")
        self.assertEqual(_commons_presence(), "initial status")

        # 2. Autonomous (`own`) turn in `MAIN` with NO explicit mode under global `plan` succeeds & mirrors,
        #    while explicit `mode="plan"` on `MAIN` refuses both doors on `own` as well.
        life.levels[MAIN] = "own"
        auto_ok = life.set_presence(MAIN, {"text": "autonomous status"})
        self.assertTrue(auto_ok.get("ok"), auto_ok)
        self.assertEqual(life.identity.presence()["text"], "autonomous status")
        self.assertEqual(_commons_presence(), "autonomous status")

        life.chat_change(MAIN, "mode", mode="plan")
        for label, res in [
            ("commons_action_explicit_plan", life.commons_action(MAIN, {"op": "set_presence", "text": "blocked 3"})),
            ("direct_explicit_plan", life.set_presence(MAIN, {"text": "blocked 4"})),
        ]:
            self.assertIn("error", res, label)
            self.assertIn("Plan mode is read-only", res["error"], label)
        self.assertEqual(life.identity.presence()["text"], "autonomous status")
        self.assertEqual(_commons_presence(), "autonomous status")

        # 3. Outside `plan` mode, direct `set_presence(MAIN)` updates local identity presence
        #    WITHOUT mirroring into `commons_space` when Commons is gated (`off`, `deny change`, or `ask`).
        Settings(harness_data()).update({"approvals": {"mode": "auto"}})
        life.chat_change(MAIN, "mode", mode="auto")

        # 3a. `commons_policy == "off"`
        life.set_commons_policy("off")
        with mock.patch.object(life.approvals, "ask", side_effect=AssertionError("unexpected approval prompt")):
            local_off = life.set_presence(MAIN, {"text": "private while commons off"})
        self.assertTrue(local_off.get("ok"), local_off)
        self.assertEqual(life.identity.presence()["text"], "private while commons off")
        self.assertEqual(_commons_presence(), "autonomous status")
        life.set_commons_policy("do")

        # 3b. Active `deny change` norm on `place="commons"`
        self._add_norm(life, place="commons", action="deny", effects=["change"], rule="no commons change")
        with mock.patch.object(life.approvals, "ask", side_effect=AssertionError("unexpected approval prompt")):
            local_norm = life.set_presence(MAIN, {"text": "private under deny norm"})
        self.assertTrue(local_norm.get("ok"), local_norm)
        self.assertEqual(life.identity.presence()["text"], "private under deny norm")
        self.assertEqual(_commons_presence(), "autonomous status")
        life.norms.clear()

        # 3c. Owner turn in `MAIN` with `mode="ask"`: direct `set_presence(MAIN)` stays local-only
        #     (zero unprompted Commons broadcast), while `commons_action(MAIN, op='set_presence')` prompts.
        life.levels[MAIN] = "owner"
        life.chat_change(MAIN, "mode", mode="ask")
        with mock.patch.object(life.approvals, "ask", side_effect=AssertionError("unexpected approval prompt")):
            local_ask = life.set_presence(MAIN, {"text": "private under ask mode"})
        self.assertTrue(local_ask.get("ok"), local_ask)
        self.assertEqual(life.identity.presence()["text"], "private under ask mode")
        self.assertEqual(_commons_presence(), "autonomous status")


if __name__ == "__main__":
    unittest.main()
