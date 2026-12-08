"""Offline contract & regression tests for Autonomy Phase 1:
1. Unified temporal conversation protocol (wall-clock timestamps across turn/steer/wake/context,
   zero owner/channel special-case blackboard variables).
2. Decoupled Think vs. Speak / React / Presence:
   - Autonomous wakes stay private/silent by default (plain-text wrap-up & commentary never
     leak into chat bubbles as status reports).
   - Explicit `send`, `react`, and `set_presence` primitives (uniformly across API, Python,
     host HTTP API, Desktop Web UI, and TUI).
   - L4 privacy/authority enforcement (`silent_only` refusal; `authority == "other"` cannot
     mutate identity presence).
   - `conversational_presence` soft BT node lives on `agent/ghost-bot` only (`t_min` minimal).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest import TestCase, mock

import helpers  # noqa: F401

sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity


def _wait(pred, timeout: float = 25.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class _ScriptedChat:
    model = "stub-phase1"

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **_kw):
        with self._lock:
            self.calls.append((str(system), list(messages)))
            text = self._replies.pop(0) if self._replies else "<done>quiet</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class AutonomyPhase1ThinkSpeakTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {
            "HARNESS_HOME": self.tmp.name,
            "HARNESS_DATA": self.tmp.name,
        })
        self.env.start()
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                lf.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def _life(self, chat_model, ident_id: str = "phase1") -> Life:
        ident = Identity(ident_id)
        lf = Life(ident, model=lambda *a, **k: chat_model)
        lf.start()
        self.lives.append(lf)
        return lf

    def test_01_unified_timestamps_in_turn_wake_and_context_without_ui_leak(self):
        chat = _ScriptedChat(["Hello back!", "quiet reflection", "picked it back up"])
        lf = self._life(chat, "p1_time")
        ans = lf.say(MAIN, "hey there", wait=True)
        self.assertEqual(ans["answer"], "Hello back!")

        # UI-recorded user message stays clean (no bracketed timestamp prefix leaked into bubble text).
        user_rows = [r for r in lf.chats.read(MAIN) if r.get("event") == "user"]
        self.assertEqual(len(user_rows), 1)
        self.assertEqual(user_rows[0]["text"], "hey there")

        # Model prompt carries Current time + [YYYY-MM-DD HH:MM | owner] uniformly.
        first_msgs = json.dumps(chat.calls[0][1], ensure_ascii=False)
        self.assertRegex(first_msgs, r"Current time: \d{4}-\d{2}-\d{2} \d{2}:\d{2} \([A-Z][a-z]{2}\)")
        self.assertRegex(first_msgs, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| owner\] hey there")

        # Wait for any post-dialogue thought_momentum wake to settle, then trigger a calendar.due wake.
        _wait(lambda: not lf.busy and len(chat.calls) >= 2)
        before_cal = len(chat.calls)
        lf.waiting[MAIN] = [{"seq": 1, "time": time.time() - 600, "kind": "calendar.due", "data": {"title": "read"}}]
        lf.wake(MAIN, "open time on my calendar", whose="own")
        _wait(lambda: len(chat.calls) > before_cal)
        wake_text = "\n".join(
            p.get("text", "") if isinstance(p, dict) else str(p)
            for m in chat.calls[before_cal][1]
            for p in (m.get("content") if isinstance(m.get("content"), list) else [m.get("content", "")])
        )
        # Neutral factual wake cue framing: zero mechanical trigger header or scripted <inner_thought>,
        # carries [YYYY-MM-DD HH:MM | wake], [Wake: calendar block due], and event "at".
        self.assertNotIn("[Self-triggered by my behavior tree]", wake_text)
        self.assertRegex(wake_text, r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| wake\]")
        self.assertIn("[Wake: calendar block due]", wake_text)
        self.assertNotIn("<inner_thought>", wake_text)
        self.assertRegex(wake_text, r'"at": "\d{4}-\d{2}-\d{2} \d{2}:\d{2}"')

    def test_02_autonomous_wake_is_silent_by_default_and_never_dumps_reports(self):
        # Plain-text report generated during an autonomous wake MUST stay private (0 visible replies).
        report = "1. Inspected workspace\n2. Checked logs\nShould we do A or B?"
        chat = _ScriptedChat([report])
        lf = self._life(chat, "p1_silent_default")
        lf.wake(MAIN, "open time on my calendar", whose="own")
        _wait(lambda: any(r.get("event") == "done" for r in lf.chats.read(MAIN)))

        rows = lf.chats.read(MAIN)
        self.assertEqual([r for r in rows if r.get("event") == "reply"], [])
        done_rows = [r for r in rows if r.get("event") == "done"]
        self.assertEqual(len(done_rows), 1)
        self.assertIn("Inspected workspace", done_rows[0]["note"])
        self.assertEqual(lf.chats.meta(MAIN).get("unread", 0), 0)

    def test_03_explicit_send_emits_single_clean_reply_and_swallows_trailing_thought(self):
        # Calling life.send(...) emits exactly one visible reply; trailing wrap-up text stays private.
        chat = _ScriptedChat([
            '<python>\nres = life.send(text="刚翻到一个挺怪的玩意，你见过没？")\nprint(res["ok"], res["time"])\n</python>',
            "Internal wrap-up: I sent the conversation starter, now back to my own work.",
        ])
        lf = self._life(chat, "p1_explicit_send")
        lf.wake(MAIN, "open time on my calendar", whose="own")
        _wait(lambda: len(chat.calls) >= 2 and any(r.get("event") == "reply" for r in lf.chats.read(MAIN)))
        # Wait briefly for turn completion
        _wait(lambda: not lf.busy)

        rows = lf.chats.read(MAIN)
        replies = [r for r in rows if r.get("event") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["text"], "刚翻到一个挺怪的玩意，你见过没？")
        self.assertTrue(replies[0].get("explicit"))
        # Successful life.send must not emit noisy raw action/outcome tool chrome.
        send_actions = [r for r in rows if r.get("event") == "action" and r.get("verb") == "send"]
        self.assertEqual(send_actions, [])

    def test_04_silent_only_review_refuses_send_and_react(self):
        chat = _ScriptedChat(["Hi!"])
        lf = self._life(chat, "p1_silent_only")
        lf.say(MAIN, "hello", wait=True)
        sess = lf._session(MAIN)
        sess._silent_only = True
        try:
            res_send = lf.send_message(MAIN, {"text": "should not leak"})
            res_react = lf.react_message(MAIN, {"reaction": "👍"})
            self.assertIn("error", res_send)
            self.assertIn("error", res_react)
        finally:
            sess._silent_only = False
        replies = [r for r in lf.chats.read(MAIN) if r.get("event") == "reply"]
        self.assertEqual([r["text"] for r in replies], ["Hi!"])

    def test_05_reactions_symmetric_quiet_and_cross_frontend_parity(self):
        chat = _ScriptedChat(["Got it, wrapping up now!"])
        lf = self._life(chat, "p1_react")
        lf.say(MAIN, "先去忙啦晚点聊", wait=True)

        rows = lf.chats.read(MAIN)
        user_seq = next(r["seq"] for r in rows if r.get("event") == "user")
        reply_seq = next(r["seq"] for r in rows if r.get("event") == "reply")

        # Mark read first so we can verify msg_reaction never bumps unread.
        lf.chats.opened(MAIN)
        r_agent = lf.react_message(MAIN, {"reaction": "👌", "target_seq": user_seq})
        self.assertTrue(r_agent.get("ok"))
        self.assertEqual(r_agent["target_seq"], user_seq)

        # Symmetric owner reaction on agent reply.
        r_owner = lf.react_message(MAIN, {"reaction": "👍", "target_seq": reply_seq}, from_owner=True)
        self.assertTrue(r_owner.get("ok"))

        # Validation boundaries.
        self.assertIn("error", lf.react_message(MAIN, {"reaction": ""}))
        self.assertIn("error", lf.react_message(MAIN, {"reaction": "x" * 17}))
        self.assertIn("error", lf.react_message(MAIN, {"reaction": "👌", "target_seq": 999999}))

        # Quiet: zero unread bump.
        self.assertEqual(lf.chats.meta(MAIN).get("unread", 0), 0)

        # Attached cleanly in chats.read().
        loaded = lf.chats.read(MAIN)
        u_row = next(r for r in loaded if r.get("seq") == user_seq)
        a_row = next(r for r in loaded if r.get("seq") == reply_seq)
        self.assertEqual([x["reaction"] for x in u_row.get("reactions", [])], ["👌"])
        self.assertEqual([x["reaction"] for x in a_row.get("reactions", [])], ["👍"])

        # TUI parity: msg_reaction standalone row is quiet, attached reactions render under user & reply.
        from harness.tui import agent as tui_agent

        msg_react_rows = [r for r in loaded if r.get("event") == "msg_reaction"]
        self.assertEqual(len(msg_react_rows), 2)
        for mr in msg_react_rows:
            self.assertEqual(tui_agent.lines(mr), [])
        u_lines = tui_agent.lines(u_row)
        a_lines = tui_agent.lines(a_row)
        self.assertTrue(any("👌" in text for text, _ in u_lines))
        self.assertTrue(any("👍" in text for text, _ in a_lines))

        # Web UI parity: chat.js mergeChatRecords + deriveFeedModel renders .pe-react-pill cleanly.
        node = shutil.which("node")
        if node:
            chat_js = (helpers.ROOT / "packages" / "app" / "ui" / "static" / "js" / "chat.js").as_uri()
            script = f"""
            globalThis.location = {{ search: '', origin: 'http://127.0.0.1' }};
            globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }};
            globalThis.window = globalThis;
            const {{ mergeChatRecords, deriveFeedModel }} = await import({json.dumps(chat_js)});
            const base = [
              {{ seq: 1, event: 'user', text: '先去忙啦晚点聊', time: 1700000000 }},
              {{ seq: 2, event: 'reply', text: '好嘞', time: 1700000010 }},
            ];
            const incoming = [
              {{ seq: 3, event: 'msg_reaction', target_seq: 1, reaction: '👌', sender: 'Neon', from_owner: false, time: 1700000020 }},
              {{ seq: 4, event: 'msg_reaction', target_seq: 2, reaction: '👍', sender: 'owner', from_owner: true, time: 1700000030 }},
            ];
            const merged = mergeChatRecords(base, incoming);
            const model = deriveFeedModel(merged, {{ name: 'Neon', chat: 'main' }});
            const joined = model.html.join('\\n');
            if (!joined.includes('pe-react-pill') || !joined.includes('👌') || !joined.includes('👍')) {{
              console.error('Missing reaction pills in rendered HTML:', joined);
              process.exit(1);
            }}
            console.log('OK');
            """
            res = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=15)
            self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)

    def test_06_peripheral_presence_persists_enforces_l4_and_renders_ssot(self):
        from harness.tui import agent as tui_agent

        chat = _ScriptedChat([])
        lf = self._life(chat, "p1_presence")
        self.assertIsNone(lf.status()["presence"])
        self.assertEqual(tui_agent.presence_text(lf.status()), "")

        # Set peripheral presence (never emits a chat bubble).
        res = lf.set_presence(MAIN, {"text": "在翻一篇挺怪的文章"})
        self.assertTrue(res.get("ok"))
        self.assertEqual(lf.status()["presence"]["text"], "在翻一篇挺怪的文章")
        self.assertEqual(lf.state_snapshot(MAIN)["presence"]["text"], "在翻一篇挺怪的文章")
        self.assertEqual(tui_agent.presence_text(lf.status()), "在翻一篇挺怪的文章")
        self.assertEqual([r for r in lf.chats.read(MAIN) if r.get("event") == "reply"], [])

        # L4 boundary: external participant (`authority == "other"`) cannot mutate presence.
        lf.levels["shared-1"] = "other"
        refused = lf.set_presence("shared-1", {"text": "hijacked"})
        self.assertIn("error", refused)
        self.assertEqual(lf.status()["presence"]["text"], "在翻一篇挺怪的文章")

        # Empty string clears presence cleanly.
        cleared = lf.set_presence(MAIN, {"text": ""})
        self.assertTrue(cleared.get("ok"))
        self.assertIsNone(cleared["presence"])
        self.assertIsNone(lf.status()["presence"])

    def test_07_conversational_presence_lives_on_ghost_bot_only_and_is_evolvable(self):
        from harness_agent.tree.reactions import Tree

        ident = Identity("p1_tree")
        tree = Tree(ident)
        node = tree.node("conversational_presence")
        self.assertIsNotNone(node)
        self.assertEqual(node.get("invariant"), "soft")

        # Must be editable by the agent (soft invariant).
        tree.evolve(op="edit", name="conversational_presence", about="customized voice habit", authority="own")
        self.assertEqual(tree.node("conversational_presence")["about"], "customized voice habit")

        # Must NOT exist on minimal `t_min` branch.
        tree.git_checkout("t_min")
        self.assertIsNone(tree.node("conversational_presence"))

    def test_08_restart_resume_preserves_direct_reply_semantics(self):
        chat = _ScriptedChat(["Resumed and finished your task."])
        lf = self._life(chat, "p1_resume")
        sess = lf._session(MAIN)
        ans = sess.wake(["resumed_after_restart"], [])
        self.assertEqual(ans, "Resumed and finished your task.")
        replies = [r for r in lf.chats.read(MAIN) if r.get("event") == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["text"], "Resumed and finished your task.")

    def test_09_silent_wake_preserves_internal_thought_instead_of_dropping_to_quiet(self):
        from harness.runtime.decision.model import USAGE, ChatReply

        class _ReasoningQuietChat:
            model = "stub-reasoning"

            def complete(self, system, messages, **_kw):
                return ChatReply(
                    text="<done>quiet</done>",
                    reasoning="主人刚聊完手机猜谜，现在没必要追问，先安静待着。",
                    usage=dict(USAGE),
                )

        lf = self._life(_ReasoningQuietChat(), "p1_thought_keep")
        sess = lf._session(MAIN)
        ans = sess.wake(["open quiet time"], [])
        self.assertIsNone(ans)
        dones = [r for r in lf.chats.read(MAIN) if r.get("event") == "done"]
        self.assertEqual(len(dones), 1)
        self.assertIn("没必要追问", dones[0]["note"])
        self.assertNotEqual(dones[0]["note"], "quiet")


if __name__ == "__main__":
    import unittest
    unittest.main()
