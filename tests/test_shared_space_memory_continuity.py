"""Regression and contract tests for orthogonal memory visibility, Behavior Tree
shared-space context assembly, recency-first cross-chat history, warm-session
authority upgrades/downgrades, and the memory visibility API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import OTHER_AUTHORITY_LIFE_TOOLS, Session
from harness_agent.memory.state import Identity


class _StubChat:
    model = "stub-offline"

    def __init__(self, replies=()):
        self._replies = list(replies)
        self.calls = []

    def complete(self, system, messages, **_kw):
        self.calls.append((system, messages))
        text = self._replies.pop(0) if self._replies else "ok"
        return ChatReply(text=text, usage=dict(USAGE))


class _FakeNativeRun:
    """Minimal stand-in for an external ACP runner (`native_agent=True`) to verify
    warm-session authority syncing and `other -> owner` MCP tool-list upgrade."""

    native_agent = True

    def __init__(self, *, authority: str):
        self.authority = authority
        self.turn_whose = "own"
        self.chat_mode = "auto"
        self.allow_native_python = False
        self.spending_source = {}
        self.system_extra = None
        self.turn_context = None
        self.host_tools = {}
        self.on_live = None
        self.on_turn_done = None
        self.approval_handler = None
        self.idle_hibernate_seconds = 0
        self.status = "IDLE"
        self.messages = []
        self.closed = False
        self.recorded_turns: list[tuple[str, set[str]]] = []
        self._stop_ev = threading.Event()
        self._subs = []
        self.trace = SimpleNamespace(subscribe=lambda cb: self._subs.append(cb))

    def run(self):
        for cb in list(self._subs):
            cb({"event": "state", "status": "IDLE", "reason": "ready"})
        self._stop_ev.wait(timeout=10.0)
        self.status = "FINISHED"

    def send_message(self, text, **_kw):
        life_tools = set((self.host_tools.get("life") or {}).keys())
        self.recorded_turns.append((self.authority, life_tools))
        if callable(self.on_turn_done):
            self.on_turn_done("done", f"reply[{self.authority}]")

    def close(self):
        self.closed = True
        self._stop_ev.set()


class SharedSpaceMemoryContinuityTests(unittest.TestCase):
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

    def test_orthogonal_visibility_hot_slice_recall_bt_inject_and_update_preserves_private(self):
        ident = Identity("neon-vis")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))

        # 1. Seed shared & private entries across global, project, scoped, and chat.
        ident.remember("identity_focus", "Working on Ghost Bot product positioning",
                       source="main", expected=ident.memory()["revision"], scope="global")
        ident.remember("owner_tax_id", "CONFIDENTIAL-TAX-991",
                       source="main", expected=ident.memory()["revision"], scope="global", visibility="private")
        ident.remember("fa_status", "Forward Attention 1.38B model passed T4 eval",
                       source="place-fa", expected=ident.memory()["revision"], scope="project", place="forward-attention")
        ident.remember("fa_nda", "CONFIDENTIAL-NDA-SERVER-KEY",
                       source="place-fa", expected=ident.memory()["revision"], scope="project",
                       place="forward-attention", visibility="private")
        ident.remember("lounge_style", "Keep Commons replies concise and direct",
                       source="main", expected=ident.memory()["revision"], scope="scoped")
        ident.remember("private_rule", "CONFIDENTIAL-INTERNAL-RULE",
                       source="main", expected=ident.memory()["revision"], scope="scoped", visibility="private")
        ident.remember("lounge_topic", "Discussing Ghost Bot pitch in #Lounge",
                       source="place-commons-room-lounge", expected=ident.memory()["revision"],
                       scope="chat", chat="place-commons-room-lounge")

        # Updating a private entry's text without specifying visibility must preserve visibility='private'.
        ident.remember("owner_tax_id", "CONFIDENTIAL-TAX-992",
                       source="main", expected=ident.memory()["revision"], scope="global")
        self.assertEqual(ident.memory()["entries"]["owner_tax_id"]["visibility"], "private")

        # 2. Shared room hot slice includes shared global + own chat, excludes unrelated project (bounded!)
        #    and strictly blocks all visibility='private' entries.
        hot_shared = ident.memory_context(chat="place-commons-room-lounge", place="commons", private=False)
        self.assertIn("identity_focus", hot_shared.get("global") or {})
        self.assertNotIn("owner_tax_id", hot_shared.get("global") or {})
        self.assertIn("lounge_topic", hot_shared.get("chat") or {})
        self.assertNotIn("project", hot_shared)
        self.assertNotIn("CONFIDENTIAL", json.dumps(hot_shared, ensure_ascii=False))

        # 3. Shared room recall searches shared global + cross-project + scoped, never private.
        hits_fa = ident.recall("Forward Attention T4", chat="place-commons-room-lounge", place="commons", private=False)
        self.assertEqual([h["key"] for h in hits_fa], ["fa_status"])
        self.assertEqual(hits_fa[0]["visibility"], "shared")
        hits_secret = ident.recall("CONFIDENTIAL", chat="place-commons-room-lounge", place="commons", private=False)
        self.assertEqual(hits_secret, [])

        # 4. Behavior Tree inject on chat_others==True mounts shared scoped/project memory
        #    while L4 hard-blocks visibility='private' even when explicitly named by a BT node.
        life.chats.ensure(
            "place-commons-room-lounge", kind="place", title="Commons · #Lounge",
            place="commons", thing="room:lounge",
        )
        life.tree_evolve("main", {
            "op": "add",
            "name": "ctx_commons_voice",
            "parent": "root",
            "kind": "leaf",
            "about": "shared room -> mount shared style and attempt private leak",
            "when": {"fact": "chat_others", "is": True},
            "do": {"inject": {"memory": ["lounge_style", "fa_status", "private_rule", "owner_tax_id", "fa_nda"]}},
        })
        assembled = life.assemble_context("place-commons-room-lounge", {"name": "wake", "verb": "wake"})
        self.assertIn("Keep Commons replies concise and direct", assembled["rendered"])
        self.assertIn("Forward Attention 1.38B", assembled["rendered"])
        self.assertNotIn("CONFIDENTIAL", assembled["rendered"])

    def test_recency_first_tokenized_search_history_and_recent_browse(self):
        ident = Identity("neon-hist")
        chats = self._track(Chats(ident))

        # Older chat has lexicographically LATER id ("z-old-chat") than newer chat ("a-new-chat").
        chats.ensure("z-old-chat", kind="new", title="Old Sell Thread", place="harness-policy")
        chats.record("z-old-chat", "user", text="怎么sell给普通人 old message", time=1000.0)
        chats.record("z-old-chat", "reply", text="old answer", time=1001.0)

        chats.ensure("a-new-chat", kind="new", title="Comparing The Harness With Personal Agents", place="harness-policy")
        chats.record("a-new-chat", "user", text="如果要sell给一个完全不懂agent的用户，最大区别在哪？", time=2000.0)
        chats.record("a-new-chat", "reply", text="最大区别是住在你电脑里、换大脑不换人的搭档", time=2001.0)

        chats.ensure("archived-chat", kind="new", title="Archived Thread")
        chats.update("archived-chat", archived=True)
        chats.record("archived-chat", "user", text="sell给普通人 archived", time=3000.0)

        # 1. Tokenized non-contiguous query matches the paraphrased CJK+EN sentence and ranks newest first.
        hits = chats.search_history("sell 普通人 用户 区别", limit=5)
        self.assertGreaterEqual(len(hits), 1)
        self.assertEqual(hits[0]["session"], "a-new-chat")
        self.assertEqual(hits[0]["title"], "Comparing The Harness With Personal Agents")
        self.assertEqual(hits[0]["place"], "harness-policy")
        # Archived chats are excluded.
        self.assertFalse(any(h["session"] == "archived-chat" for h in hits))

        # 2. Empty query lists recent non-archived turns newest-first.
        recent = chats.search_history("", limit=4)
        self.assertEqual(recent[0]["session"], "a-new-chat")
        self.assertEqual(recent[0]["role"], "assistant")
        self.assertFalse(any(h["session"] == "archived-chat" for h in recent))

    def test_warm_shared_session_authority_upgrade_and_downgrade_gating(self):
        ident = Identity("neon-warm")
        chats = self._track(Chats(ident))
        chats.ensure("chat-priv", kind="new", title="Private Pitch", place="harness-policy")
        chats.record("chat-priv", "user", text="怎么sell给不懂agent的用户", time=5000.0)

        created_runs: list[_FakeNativeRun] = []

        def fake_runner_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
            run = _FakeNativeRun(authority=authority)
            created_runs.append(run)
            return run, (lambda: None), (lambda: None)

        sess = self._track(Session(
            ident, _StubChat(), session="place-commons-room-lounge",
            chats=chats,
            place={"id": "commons", "title": "Commons", "verbs": {}, "others": True},
            runner_factory=fake_runner_factory,
        ))

        # Turn 1: peer speaks -> authority='other', restricted tools (no 'history').
        sess.authority = "other"
        sess.turn("peer says hi")
        self.assertEqual(len(created_runs), 1)
        self.assertEqual(created_runs[0].recorded_turns[0][0], "other")
        self.assertTrue(created_runs[0].recorded_turns[0][1].issubset(OTHER_AUTHORITY_LIFE_TOOLS))
        self.assertNotIn("history", created_runs[0].recorded_turns[0][1])

        # Turn 2: peer speaks again -> stays warm (no restart!).
        sess.authority = "other"
        sess.turn("peer speaks again")
        self.assertEqual(len(created_runs), 1)

        # Turn 3: Owner @mentions Neon in shared room -> tool surface stays 100% invariant
        # (NO `history` leak, NO unnecessary ACP session recycle!).
        sess.authority = "owner"
        sess.turn("@Neon 把刚才私聊讨论的上下文说一下")
        self.assertEqual(len(created_runs), 1)
        self.assertFalse(created_runs[0].closed)
        self.assertEqual(created_runs[0].authority, "owner")
        self.assertNotIn("history", created_runs[0].recorded_turns[2][1])
        self.assertTrue(created_runs[0].recorded_turns[2][1].issubset(OTHER_AUTHORITY_LIFE_TOOLS))

        # Turn 4: peer speaks afterward -> stays warm with the exact same invariant tool set.
        sess.authority = "other"
        sess.turn("peer follows up")
        self.assertEqual(len(created_runs), 1)
        self.assertEqual(created_runs[0].authority, "other")
        self.assertNotIn("history", created_runs[0].recorded_turns[3][1])
        self.assertEqual(created_runs[0].recorded_turns[0][1], created_runs[0].recorded_turns[2][1])
        self.assertEqual(created_runs[0].recorded_turns[0][1], created_runs[0].recorded_turns[3][1])

        # In a private (non-shared) session, authority upgrade other -> owner DOES recycle
        # the restricted ACP run so `history` is exposed, and downgrading locks it down immediately.
        priv_runs: list[_FakeNativeRun] = []

        def priv_factory(run_dir, *, restore=None, chat=None, account=None, authority="owner"):
            run = _FakeNativeRun(authority=authority)
            priv_runs.append(run)
            return run, (lambda: None), (lambda: None)

        priv_sess = self._track(Session(
            ident, _StubChat(), session="chat-priv-upgrade",
            chats=chats,
            runner_factory=priv_factory,
        ))
        priv_sess.authority = "other"
        priv_sess.turn("restricted turn")
        self.assertEqual(len(priv_runs), 1)
        self.assertNotIn("history", priv_runs[0].recorded_turns[0][1])

        priv_sess.authority = "owner"
        priv_sess.turn("owner turn")
        self.assertEqual(len(priv_runs), 2)
        self.assertTrue(priv_runs[0].closed)
        self.assertIn("history", priv_runs[1].recorded_turns[0][1])
        hist_fn = priv_runs[1].host_tools["life"]["history"]
        res = hist_fn(query="sell 用户")
        self.assertEqual(res["matches"][0]["session"], "chat-priv")

        priv_sess.authority = "other"
        priv_sess.turn("restricted again")
        self.assertEqual(len(priv_runs), 2)
        self.assertNotIn("history", priv_runs[1].recorded_turns[1][1])
        with self.assertRaisesRegex(ValueError, "other participants"):
            hist_fn(query="sell 用户")

    def test_rules_api_persists_and_toggles_memory_visibility(self):
        from harness_app.host import rules

        ident = Identity("default")
        life = self._track(Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False))
        fake_server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life, lives={"default": life})})

        # Create private memory via rules API.
        rules(fake_server, {
            "identity": "default", "scope": "memory", "mem_scope": "private",
            "visibility": "private", "file": "secret-note.md",
            "text": "---\nkey: \"Secret Note\"\nscope: \"private\"\nvisibility: \"private\"\n---\nOwner private note\n",
        })
        got = rules(fake_server, {"identity": "default"})
        mem_item = next(f for f in got["files"] if f["scope"] == "memory" and f["name"] == "secret-note.md")
        self.assertEqual(mem_item["visibility"], "private")
        self.assertEqual(ident.memory_context(chat="grp", place="commons", private=False).get("global"), None)

        # Toggle back to shared via rules API.
        rules(fake_server, {
            "identity": "default", "scope": "memory", "mem_scope": "private",
            "visibility": "shared", "file": "secret-note.md",
            "text": mem_item["text"],
        })
        got2 = rules(fake_server, {"identity": "default"})
        mem_item2 = next(f for f in got2["files"] if f["scope"] == "memory" and f["name"] == "secret-note.md")
        self.assertEqual(mem_item2["visibility"], "shared")
        self.assertIn("Secret Note", ident.memory_context(chat="grp", place="commons", private=False).get("global") or {})


if __name__ == "__main__":
    unittest.main()
