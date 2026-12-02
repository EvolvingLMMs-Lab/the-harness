"""Offline contract & regression tests for Autonomy Phase 3 (Local Multi-Agent Commons)
and Phase 4 (Universal World Watch / Feeds + Passive Private Showcase):
1. Real ASP v0 CommonsSpace multi-agent broadcast, anti-echo, reactions, rooms, presence,
   owner participation, and strict L4 privacy isolation in shared rooms.
2. Zero-domain-prior FeedWatch (RSS 2.0, Atom 1.0, JSON Feed, generic HTML delta) with
   zero-LLM-cost delta detection and L4 authority enforcement.
3. Passive Showcase (Markdown, HTML, SVG, workspace file copy), zero chat spam, L4 boundary.
4. Cross-frontend SSOT parity across Host HTTP API, Desktop App JS, Terminal TUI, and CLI.
5. Single-brain `turn.settled` scoping to `main` and first-person sleep wake wording.
"""
from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401

from harness.runtime.decision.model import USAGE, ChatReply


def _wait_for(pred, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.05)
    raise AssertionError("timed out waiting for condition")


class _StubChat:
    model = "stub-p34"

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls: list[tuple[str, list]] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **_kw):
        with self._lock:
            self.calls.append((str(system), list(messages)))
            text = self._replies.pop(0) if self._replies else "<done>quiet</done>"
        return ChatReply(text=text, usage=dict(USAGE))


class Phase34CommonsFeedsShowcaseTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": self.tmp.name, "HARNESS_DATA": self.tmp.name},
        )
        self.env.start()
        self.closables = []

    def tearDown(self):
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def test_01_commons_asp_multi_agent_broadcast_anti_echo_and_l4_isolation(self):
        from harness_agent.commons import CommonsSpace
        from harness_agent.life import Life
        from harness_agent.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons")
        addr = commons.start()
        self.closables.append(commons)
        self.assertTrue(addr.startswith("ws://"))

        chat_a = _StubChat(["<done>quiet</done>"])
        chat_b = _StubChat([
            '<python>\nlife.send(text="Hey Alpha, nice to see you in lounge!")\nlife.react(reaction="👋")\n</python>',
            "<done>replied</done>",
        ])
        id_a = Identity("alpha")
        id_b = Identity("beta")
        life_a = Life(id_a, model=lambda *a, **k: chat_a)
        life_b = Life(id_b, model=lambda *a, **k: chat_b)
        life_a.start()
        life_b.start()
        self.closables.extend([life_a, life_b])

        life_a.attach_commons(commons)
        life_b.attach_commons(commons)
        _wait_for(lambda: life_a.places["commons"].online and life_b.places["commons"].online)

        # Alpha puts a private open thread in main so we can prove L4 never leaks it into Commons.
        life_b.intend("main", {"kind": "thread", "what": "BETA_PRIVATE_SECRET_42"})

        # Alpha posts to #lounge via life.commons(op='send')
        sent = life_a.commons_action("main", {"op": "send", "room": "lounge", "text": "Found a weird cast-iron bridge photo!"})
        self.assertTrue(sent.get("ok"), sent)

        # Beta receives the ASP commons.message event, wakes on place-commons-room-lounge, replies & reacts!
        _wait_for(lambda: len(commons.read_room("lounge")["messages"]) >= 2, timeout=25.0)
        room_state = commons.read_room("lounge")
        texts = [m["text"] for m in room_state["messages"]]
        self.assertIn("Found a weird cast-iron bridge photo!", texts)
        self.assertIn("Hey Alpha, nice to see you in lounge!", texts)
        # Anti-echo: Alpha must NOT have woken on its own message
        self.assertEqual(len(chat_a.calls), 0)
        # Reaction attached cleanly
        all_reacts = [r["reaction"] for m in room_state["messages"] for r in (m.get("reactions") or [])]
        self.assertIn("👋", all_reacts)

        # Strict L4 isolation on Beta's Commons room prompt: ZERO private thread or spaces_overview leaked!
        self.assertGreaterEqual(len(chat_b.calls), 1)
        beta_prompt = json.dumps(chat_b.calls[0], ensure_ascii=False)
        self.assertNotIn("BETA_PRIVATE_SECRET_42", beta_prompt)
        self.assertNotIn("Recent conversations:", beta_prompt)

    def test_02_commons_rooms_owner_participation_presence_and_persistence(self):
        from harness_agent.commons import CommonsSpace
        from harness_agent.life import Life
        from harness_agent.state import Identity

        root = Path(self.tmp.name) / "commons_persist"
        c1 = CommonsSpace(root)
        self.closables.append(c1)

        room = c1.ensure_room("tea-room", "Tea Room")
        self.assertEqual(room["id"], "tea-room")
        msg = c1.post_message("tea-room", "Hello bots!", sender_id="owner", sender_name="Owner", from_owner=True)
        c1.add_reaction("tea-room", "☕", message_id=msg["id"], sender_id="owner", sender_name="Owner", from_owner=True)

        # Presence mirrors cleanly from Life.set_presence into Commons members list
        ident = Identity("neon")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=c1)
        self.closables.append(life)
        res = life.set_presence("main", {"text": "Sketching a map"})
        self.assertTrue(res.get("ok"))
        members = {m["id"]: m for m in c1.members()}
        self.assertEqual(members["neon"]["presence"], "Sketching a map")

        # PresenceInfo object passed via ASP ctx resolves to friendly bound name (never "PresenceInfo(...)")
        c1.bind_presence("p-99-xyz", "neon", "Neon")
        fake_ctx = SimpleNamespace(presence=SimpleNamespace(id="p-99-xyz", role="member"))
        sid, sname, src = c1._caller_identity(fake_ctx, {})
        self.assertEqual((sid, sname, src), ("neon", "Neon", "presence/p-99-xyz"))

        # Reload from disk preserves rooms, messages, and reactions
        c2 = CommonsSpace(root)
        self.closables.append(c2)
        reloaded = c2.read_room("tea-room")
        self.assertEqual(len(reloaded["messages"]), 1)
        self.assertEqual(reloaded["messages"][0]["text"], "Hello bots!")
        self.assertEqual(reloaded["messages"][0]["reactions"][0]["reaction"], "☕")

    def test_03_feeds_rss_atom_json_html_zero_llm_delta_and_l4(self):
        from harness_agent.feeds import parse_feed_payload
        from harness_agent.life import Life
        from harness_agent.state import Identity

        # 1. Pure parser checks across all 4 formats (RSS, Atom, JSON Feed, HTML webpage)
        rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Harbor RSS</title>
        <item><guid>r1</guid><title>Tide Note</title><link>http://x/1</link><description>Low tide at dawn.</description></item>
        </channel></rss>"""
        t_rss, i_rss = parse_feed_payload(rss, "http://x/rss")
        self.assertEqual(t_rss, "Harbor RSS")
        self.assertEqual(i_rss[0]["id"], "r1")

        jfeed = json.dumps({"version": "https://jsonfeed.org/version/1.1", "title": "JSON Log", "items": [{"id": "j1", "title": "New Sketch", "url": "http://x/j1", "summary": "Charcoal study"}]}).encode("utf-8")
        t_jf, i_jf = parse_feed_payload(jfeed, "http://x/feed.json", content_type="application/json")
        self.assertEqual(t_jf, "JSON Log")
        self.assertEqual(i_jf[0]["title"], "New Sketch")

        html = b"<html><head><title>Notice Board</title></head><body><p>Autumn fair starts Friday.</p></body></html>"
        t_ht, i_ht = parse_feed_payload(html, "http://x/board", content_type="text/html")
        self.assertEqual(t_ht, "Notice Board")
        self.assertIn("Autumn fair", i_ht[0]["summary"])

        # 2. Live local HTTP Atom server -> 0-LLM delta when unchanged, 1 delta on new entry!
        state = {"entries": [
            ("a1", "Initial Entry", "First note"),
        ]}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                entries_xml = "".join(
                    f"<entry><id>{eid}</id><title>{title}</title><link href='http://127.0.0.1/{eid}'/><summary>{body}</summary></entry>"
                    for eid, title, body in state["entries"]
                )
                payload = f"<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'><title>Local Atom</title>{entries_xml}</feed>".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/atom+xml")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = f"http://127.0.0.1:{port}/atom.xml"
            ident = Identity("feed-bot")
            life = Life(ident, model=lambda *a, **k: _StubChat([]))
            self.closables.append(life)

            sub = life.feeds_action("main", {"op": "subscribe", "url": url, "interval_seconds": 60})
            self.assertIn("subscribed", sub)
            self.assertEqual(sub["subscribed"]["title"], "Local Atom")

            # Unchanged feed -> 0 deltas (0 LLM cost!)
            p0 = life.feeds_action("main", {"op": "poll"})
            self.assertEqual(p0["count"], 0)

            # Publish a genuinely new entry -> exactly 1 delta!
            state["entries"].insert(0, ("a2", "Fresh Discovery", "A second neutral note."))
            p1 = life.feeds_action("main", {"op": "poll"})
            self.assertEqual(p1["count"], 1)
            self.assertEqual(p1["new_items"][0]["title"], "Fresh Discovery")

            # Re-poll without changes -> back to 0 deltas!
            p2 = life.feeds_action("main", {"op": "poll"})
            self.assertEqual(p2["count"], 0)

            # L4 boundary: external participant cannot subscribe or unsubscribe
            life.levels["shared-room"] = "other"
            refused = life.feeds_action("shared-room", {"op": "subscribe", "url": "http://example.com/feed"})
            self.assertIn("error", refused)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_04_showcase_passive_publish_workspace_copy_and_l4(self):
        from harness_agent.life import Life
        from harness_agent.state import Identity

        ident = Identity("maker")
        life = Life(ident, model=lambda *a, **k: _StubChat([]))
        self.closables.append(life)

        # Publish Markdown & HTML directly
        p1 = life.showcase_action("main", {
            "op": "publish",
            "title": "Evening Light Notes",
            "summary": "Short observation piece",
            "name": "evening_light.md",
            "content": "# Evening Light\nWarm amber reflections.",
        })
        self.assertTrue(p1.get("ok"), p1)
        self.assertEqual(p1["item"]["kind"], "markdown")

        # Publish by copying an existing workspace file
        ws_file = ident.workspace_dir() / "viz.html"
        ws_file.write_text("<!doctype html><html><body><h1>Chart</h1></body></html>", encoding="utf-8")
        p2 = life.showcase_action("main", {
            "op": "publish",
            "title": "Interactive Sketch",
            "path": "viz.html",
        })
        self.assertTrue(p2.get("ok"), p2)
        self.assertEqual(p2["item"]["kind"], "html")

        # Strictly passive: ZERO reply bubbles in main!
        self.assertEqual([r for r in life.chats.read("main") if r.get("event") == "reply"], [])
        self.assertEqual(len(life.showcase_store.list()), 2)

        # Read back full content
        got = life.showcase_action("main", {"op": "read", "id": p2["item"]["id"]})
        self.assertIn("<h1>Chart</h1>", got["item"]["content"])

        # L4 boundary: external participant cannot publish or remove
        life.levels["shared-1"] = "other"
        self.assertIn("error", life.showcase_action("shared-1", {"op": "publish", "title": "Spam", "content": "x"}))
        self.assertIn("error", life.showcase_action("shared-1", {"op": "remove", "id": p1["item"]["id"]}))

        # Owner/self remove works cleanly
        rm = life.showcase_action("main", {"op": "remove", "id": p1["item"]["id"]})
        self.assertTrue(rm.get("ok"))
        self.assertEqual(len(life.showcase_store.list()), 1)

    def test_05_host_http_api_and_cross_frontend_ssot(self):
        from harness.terminal import COMMANDS
        from harness.tui.commands import Commands
        from harness_agent import frontends, host
        from harness_agent.commons import CommonsSpace
        from harness_agent.life import Life
        from harness_agent.state import Identity

        # Host API endpoints exist in SSOT `host.api`
        for key in ("commons", "showcase", "feeds"):
            self.assertIn(key, host.api)
            self.assertIn(key, COMMANDS)
            self.assertTrue(hasattr(Commands, f"do_{key}"))
            self.assertTrue(hasattr(frontends, f"{key}_main"))

        # Round-trip through host.commons / host.showcase / host.feeds handlers
        commons = CommonsSpace(Path(self.tmp.name) / "host_commons")
        self.closables.append(commons)
        ident = Identity("ssot-bot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        self.closables.append(life)

        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})

        # Commons host API
        c_send = host.commons(srv, {"action": "send", "room": "lounge", "text": "Hello from owner!"})
        self.assertTrue(c_send["ok"])
        c_get = host.commons(srv, {"room": "lounge"})
        self.assertEqual(c_get["messages"][0]["text"], "Hello from owner!")

        # Showcase host API
        s_pub = host.showcase(srv, {"identity": "ssot-bot", "action": "publish", "title": "Poster", "content": "Hi", "name": "poster.md"})
        self.assertTrue(s_pub["ok"])
        s_list = host.showcase(srv, {"identity": "ssot-bot"})
        self.assertEqual(len(s_list["items"]), 1)

        # Feeds host API
        f_list = host.feeds(srv, {"identity": "ssot-bot"})
        self.assertEqual(f_list["feeds"], [])

    def test_06_single_brain_turn_settled_main_only_and_first_person_sleep_copy(self):
        from harness_agent.life import Life
        from harness_agent.state import Identity

        ident = Identity("single-brain")
        life = Life(ident, model=lambda *a, **k: _StubChat([]))
        self.closables.append(life)

        # First-person sleep wake copy
        reason = life._wake_reason({"node": "deferred_wakeup"}, {"kind": "sleep.deferred_ready"})
        self.assertEqual(reason, "what piled up while I was asleep")

        # _emit_turn_settled fires ONLY for MAIN (not project place chats)
        life.chats.ensure("place-proj", kind="place", title="Proj", place="proj")
        life._emit_turn_settled("place-proj", "action")
        self.assertTrue(life.inbox.empty())
        life._emit_turn_settled("main", "dialogue")
        self.assertFalse(life.inbox.empty())
        item = life.inbox.get_nowait()
        self.assertEqual(item, ("turn_settled", "main", "dialogue"))

    def test_07_spaces_overview_includes_commons_peers_with_strict_l4_isolation(self):
        from harness_agent.commons import CommonsSpace
        from harness_agent.life import Life
        from harness_agent.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons_overview")
        self.closables.append(commons)
        commons.register_member("self-bot", "SelfBot", presence="reading", online=True)
        commons.register_member("milo", "Milo", presence="drinking tea by the window", online=True)
        commons.register_member("offline-bot", "Ghost", presence="away", online=False)

        ident = Identity("self-bot")
        ident.rename("SelfBot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        self.closables.append(life)

        # Private main chat sees #lounge and online peer Milo (excluding self and offline peers)
        overview = life._resolve_context_provider("spaces_overview", "main")
        self.assertIn("Local Commons:", overview)
        self.assertIn("#lounge (0 msgs)", overview)
        self.assertIn("Milo (drinking tea by the window)", overview)
        self.assertNotIn("SelfBot", overview)
        self.assertNotIn("Ghost", overview)

        # Strict L4 isolation: BOTH room chats AND root place-commons chat (no `thing`) receive empty string
        life.chats.ensure("place-commons-room-lounge", kind="place", title="Lounge", place="commons", thing="room:lounge")
        life.chats.ensure("place-commons", kind="place", title="Commons", place="commons")
        self.assertTrue(life._is_shared_chat("place-commons-room-lounge"))
        self.assertTrue(life._is_shared_chat("place-commons"))
        self.assertTrue(life._view(chat="place-commons")["facts"]["chat_others"])
        self.assertEqual(life._resolve_context_provider("spaces_overview", "place-commons-room-lounge"), "")
        self.assertEqual(life._resolve_context_provider("spaces_overview", "place-commons"), "")


if __name__ == "__main__":
    import unittest
    unittest.main()
