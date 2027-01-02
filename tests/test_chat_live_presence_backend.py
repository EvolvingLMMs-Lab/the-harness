from __future__ import annotations

import unittest
from types import SimpleNamespace

from harness_agent import host as agent_host
from harness_agent.runtime.talk_bridge import TalkReplyBridge


class TestChatLivePresenceBackend(unittest.TestCase):
    def test_pulse_broadcasts_all_partner_busy_chats_and_paused_ids(self) -> None:
        life_a = SimpleNamespace(
            identity=SimpleNamespace(id="neon"),
            chats=SimpleNamespace(version=3),
            approvals=SimpleNamespace(pending=lambda: []),
            alive=True,
            paused=False,
            paused_own=False,
            asleep_since=None,
            busy={"main", "maintenance", "talk_th_1"},
            current={},
            stopping=lambda _c: False,
            _queued=[],
            holding=set(),
            places={},
        )
        life_b = SimpleNamespace(
            identity=SimpleNamespace(id="opus"),
            chats=SimpleNamespace(version=5),
            approvals=SimpleNamespace(pending=lambda: [{"id": "ap_1"}]),
            alive=True,
            paused=True,
            paused_own=False,
            asleep_since=None,
            busy=set(),
            current={},
            stopping=lambda _c: False,
            _queued=[],
            holding=set(),
            places={},
        )
        fake_space = SimpleNamespace(
            meta_path=SimpleNamespace(stat=lambda: (_ for _ in ()).throw(OSError())),
            files_meta_path=SimpleNamespace(stat=lambda: (_ for _ in ()).throw(OSError())),
            rooms_dir=SimpleNamespace(glob=lambda _p: []),
            _members={},
        )
        fake_moments = SimpleNamespace(
            store_path=SimpleNamespace(stat=lambda: (_ for _ in ()).throw(OSError())),
        )
        server = SimpleNamespace(
            background={"agent": SimpleNamespace(active=lambda: [life_a, life_b])},
        )
        orig_commons = agent_host._commons_space
        orig_moments = agent_host._moments_store
        agent_host._commons_space = lambda _s: fake_space
        agent_host._moments_store = lambda _s: fake_moments
        try:
            snap = agent_host._pulse(server, life_a)
            self.assertEqual(snap["busy"], {"neon": ["main", "talk_th_1"], "opus": []})
            self.assertEqual(snap["paused"], ["opus"])
            self.assertEqual(snap["approvals"]["opus"], [{"id": "ap_1"}])
        finally:
            agent_host._commons_space = orig_commons
            agent_host._moments_store = orig_moments

    def test_talk_bridge_detect_typing_phase_classifies_thinking_working_typing(self) -> None:
        life_thinking = SimpleNamespace(live={}, current={})
        self.assertEqual(TalkReplyBridge._detect_typing_phase(life_thinking, "talk_1"), "thinking")

        life_working = SimpleNamespace(live={"talk_1": {"step": {"skill": "web"}}}, current={})
        self.assertEqual(TalkReplyBridge._detect_typing_phase(life_working, "talk_1"), "working")

        life_typing = SimpleNamespace(live={"talk_1": {"text": "Hello!"}}, current={"talk_1": object()})
        self.assertEqual(TalkReplyBridge._detect_typing_phase(life_typing, "talk_1"), "typing")

        emitted = []
        fake_events = SimpleNamespace(emit=lambda *a, **kw: emitted.append((a, kw)))
        bridge = TalkReplyBridge(SimpleNamespace(platform=SimpleNamespace(events=fake_events)), SimpleNamespace())
        bridge._emit_typing("neon", "th_1", ["owner", "neon"], typing=True, phase="working")
        self.assertEqual(len(emitted), 1)
        payload = emitted[0][0][5]
        self.assertEqual(payload["phase"], "working")
        self.assertTrue(payload["typing"])


if __name__ == "__main__":
    unittest.main()
