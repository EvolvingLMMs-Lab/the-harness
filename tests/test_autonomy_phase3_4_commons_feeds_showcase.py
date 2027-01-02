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

    def test_atom_prefers_the_article_without_changing_an_entry_id(self):
        from harness_agent.places.feeds import parse_feed_payload

        def entry(links):
            raw = f'<feed><entry><title>News</title>{links}</entry></feed>'
            return parse_feed_payload(raw.encode(), "https://example.test/feed")[1][0]

        document = '<link rel="self" href="https://example.test/news.atom"/>'
        for rel in ('rel="alternate"', ''):
            article = f'<link {rel} href="https://example.test/news"/>'
            item = entry(article + document)
            self.assertEqual(item["link"], "https://example.test/news")
            self.assertEqual(item["id"], entry(document)["id"])
            self.assertEqual(entry(document + article)["link"], item["link"])
        self.assertEqual(entry('<link href="/news"/>' + document)["link"], "https://example.test/news")
        self.assertEqual(entry('<link xml:base="/articles/" href="news"/>' + document)["link"], "https://example.test/articles/news")
        formats = '<link type="text/plain" href="/news.txt"/><link type="text/html; charset=utf-8" href="/news"/>'
        self.assertEqual(entry(formats + document)["link"], "https://example.test/news")
        self.assertEqual(entry(formats + '<link type="text/plain" href="/plain"/>')["link"], "https://example.test/news")
        xml = '<link rel="alternate" type="application/atom+xml" href="/news.xml"/>'
        for article in ('<link href="/news"/>', '<link type="application/xhtml+xml" href="/news"/>'):
            self.assertEqual(entry(article + xml)["link"], "https://example.test/news")
        for kind in ("text/plain", "application/pdf"):
            self.assertEqual(entry(f'<link type="{kind}" href="/news"/>' + xml)["link"], "https://example.test/news")
        self.assertEqual(entry('<link href="/old"/><link href="/new"/>')["link"], "https://example.test/new")
        self.assertEqual(entry(document)["link"], "https://example.test/news.atom")
        self.assertEqual(entry('<link href="http://[bad"/>' + document)["link"], "https://example.test/news.atom")

    def test_01_commons_asp_multi_agent_broadcast_anti_echo_and_l4_isolation(self):
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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

        # Alpha posts to #lounge from its dedicated room seat via life.commons(op='send')
        lounge_chat = "place-commons-room-lounge"
        life_a.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        sent = life_a.commons_action(lounge_chat, {"op": "send", "room": "lounge", "text": "Found a weird cast-iron bridge photo!"})
        self.assertTrue(sent.get("ok"), sent)

        # Beta receives the ASP commons.message event, wakes on place-commons-room-lounge, replies & reacts!
        _wait_for(
            lambda: (
                len(commons.read_room("lounge")["messages"]) >= 2
                and any(m.get("reactions") for m in commons.read_room("lounge")["messages"])
            ),
            timeout=25.0,
        )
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
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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
        from harness_agent.places.feeds import parse_feed_payload
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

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

    def test_08_commons_room_chat_merges_prior_and_gap_history_ssot(self):
        import threading
        from harness_agent import host as agent_host
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from harness.tui.agent import AgentChat

        now = [1_750_000_000.0]
        def _tick(step=10.0):
            now[0] += step
            return now[0]

        commons = CommonsSpace(Path(self.tmp.name) / "commons_ssot", clock=lambda: now[0])
        self.closables.append(commons)

        # Older messages posted BEFORE the new agent existed.
        _tick(10.0)
        m1 = commons.post_message("lounge", "Early msg from Neon", sender_id="neon", sender_name="Neon")
        _tick(10.0)
        m2 = commons.post_message("lounge", "Early reply from Fable", sender_id="fable", sender_name="Fable")

        # New agent joins later and only records m3 (seq=1) + m5 (seq=2) locally; m4 occurs during an offline gap.
        ident = Identity("newbot")
        ident.rename("NewBot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        self.closables.append(life)
        chat_id = "place-commons-room-lounge"
        life.chats.ensure(chat_id, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

        _tick(10.0)
        m3 = commons.post_message("lounge", "NewBot says hi", sender_id="newbot", sender_name="NewBot")
        rec_m3 = life.chats.record(
            chat_id, "event", kind="commons.message", place="commons", own=True,
            data={"chat": "room:lounge", "group_name": "#Lounge", "room": "lounge", "id": m3["id"],
                  "sender": "newbot", "name": "NewBot", "text": m3["text"], "time": m3["time"]},
        )
        # Align recorded event timestamps with simulated clock so chronological merge is deterministic.
        _tick(10.0)
        m4 = commons.post_message("lounge", "Gap msg while NewBot offline", sender_id="neon", sender_name="Neon")
        _tick(10.0)
        m5 = commons.post_message("lounge", "NewBot back online", sender_id="newbot", sender_name="NewBot")
        rec_m5 = life.chats.record(
            chat_id, "reply", text=m5["text"], sender="NewBot", explicit=True, commons_id=m5["id"],
        )
        # Ensure m3/m5 persisted timestamps reflect the simulated timeline (m1 < m2 < m3 < m4 < m5).
        with life.chats.together():
            conn = life.chats._db()
            for rec, target_time in ((rec_m3, m3["time"]), (rec_m5, m5["time"])):
                updated = {**rec, "time": target_time}
                conn.execute(
                    "UPDATE records SET time = ?, payload = ? WHERE chat = ? AND seq = ?",
                    (target_time, json.dumps(updated, ensure_ascii=False), chat_id, rec["seq"]),
                )
            conn.commit()

        fake_server = SimpleNamespace(
            background={"agent": SimpleNamespace(life=lambda _id=None: life)},
        )

        # 1. Initial load (after=0, all=1) merges m1, m2, and gap m4 in chronological order without duplicating m3/m5.
        res = agent_host.chat(fake_server, {"chat": chat_id, "after": 0, "all": True})
        recs = res["records"]
        texts = [(r.get("data") or {}).get("text") or r.get("text") for r in recs]
        self.assertEqual(
            texts,
            [
                "Early msg from Neon",
                "Early reply from Fable",
                "NewBot says hi",
                "Gap msg while NewBot offline",
                "NewBot back online",
            ],
        )
        # Synthesized records use strictly increasing negative seqs; real records keep positive seqs.
        self.assertEqual([r["seq"] for r in recs], [-3, -2, rec_m3["seq"], -1, rec_m5["seq"]])
        self.assertTrue(recs[0].get("commons_history"))
        self.assertTrue(recs[1].get("commons_history"))
        self.assertTrue(recs[3].get("commons_history"))
        self.assertNotIn("commons_history", recs[2])
        self.assertNotIn("commons_history", recs[4])

        # SQLite store was NOT mutated by the read-time SSOT merge.
        self.assertEqual(len(life.chats.read(chat_id, limit=None)), 2)

        # 2. Incremental reads (after=rec_m3['seq']) never re-emit synthesized history.
        inc = agent_host.chat(fake_server, {"chat": chat_id, "after": rec_m3["seq"]})
        self.assertEqual([r["seq"] for r in inc["records"]], [rec_m5["seq"]])

        # 3. Non-Commons chats are unaffected.
        main_res = agent_host.chat(fake_server, {"chat": "main", "after": 0, "all": True})
        self.assertEqual(main_res["records"], [])

        # 4. TUI AgentChat.records() preserves synthesized history and sends real positive cursor to `opened`.
        opened_calls = []
        class _StubClient:
            def get(self, path, **params):
                if path == "chat":
                    return agent_host.chat(fake_server, params)
                return {}
            def post(self, path, body):
                if path == "opened":
                    opened_calls.append(dict(body))
                return {}

        stop = threading.Event()
        stop.set()
        tui_chat = AgentChat(None, {"id": "newbot", "name": "NewBot"}, chat=chat_id)
        tui_chat.client = _StubClient()
        yielded = [r for r in tui_chat.records(stop) if r.get("event") in ("event", "reply")]
        yielded_texts = [(r.get("data") or {}).get("text") or r.get("text") for r in yielded]
        self.assertEqual(
            yielded_texts,
            [
                "Early msg from Neon",
                "Early reply from Fable",
                "NewBot says hi",
                "Gap msg while NewBot offline",
                "NewBot back online",
            ],
        )
        self.assertEqual(opened_calls, [{"chat": chat_id, "through": rec_m5["seq"]}])

    def test_09_commons_shared_files_sandbox_persistence_and_host_api(self):
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        root = Path(self.tmp.name) / "commons_files"
        commons = CommonsSpace(root)
        self.closables.append(commons)
        ident = Identity("writer")
        ident.rename("WriterBot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        self.closables.append(life)

        # Write, append, list, and read via life.commons_action
        w1 = life.commons_action("main", {"op": "write_file", "path": "notes/spec.md", "content": "# Shared Spec\n"})
        self.assertTrue(w1.get("ok"), w1)
        self.assertEqual(w1["file"]["kind"], "markdown")
        w2 = life.commons_action("main", {"op": "write_file", "path": "notes/spec.md", "content": "Line 2\n", "append": True})
        self.assertTrue(w2.get("ok"), w2)
        rd = life.commons_action("main", {"op": "read_file", "path": "notes/spec.md"})
        self.assertTrue(rd.get("ok"), rd)
        self.assertIn("# Shared Spec", rd["file"]["content"])
        self.assertIn("Line 2", rd["file"]["content"])

        # Path traversal & invalid paths strictly rejected
        for bad in ("../escape.txt", "notes/../../escape.txt", "C:/windows/win.ini", ""):
            res = life.commons_action("main", {"op": "write_file", "path": bad, "content": "x"})
            self.assertIn("error", res, f"expected refusal for path {bad!r}")

        # Private main spaces_overview surfaces shared file list; shared chat stays empty (L4)
        overview = life._resolve_context_provider("spaces_overview", "main")
        self.assertIn("Shared files (1): notes/spec.md", overview)
        life.chats.ensure("place-commons-room-lounge", kind="place", title="Lounge", place="commons", thing="room:lounge")
        self.assertEqual(life._resolve_context_provider("spaces_overview", "place-commons-room-lounge"), "")

        # L4 boundary: in a shared room (`authority == "other"`), cannot delete a file authored by someone else
        commons.write_file("notes/owner_only.md", "keep", sender_id="owner", sender_name="Owner", from_owner=True)
        life.levels["shared-1"] = "other"
        self.assertIn("error", life.commons_action("shared-1", {"op": "delete_file", "path": "notes/owner_only.md"}))
        commons.delete_file("notes/owner_only.md", sender_id="owner", sender_name="Owner", from_owner=True)

        # Reload from disk preserves files + author metadata
        reloaded = CommonsSpace(root)
        self.closables.append(reloaded)
        listed = reloaded.list_files()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["path"], "notes/spec.md")
        self.assertEqual(listed[0]["author_name"], "WriterBot")

        # Host HTTP API round-trip (GET files, GET path, POST write_file, POST delete_file)
        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return reloaded

        srv = SimpleNamespace(background={"agent": _FakeService()})
        g = host.commons(srv, {"identity": "writer"})
        self.assertEqual(len(g["files"]), 1)
        self.assertEqual(g["policy"], "do")
        gf = host.commons(srv, {"path": "notes/spec.md"})
        self.assertIn("Line 2", gf["file"]["content"])
        pw = host.commons(srv, {"action": "write_file", "path": "README.md", "content": "Hello Commons"})
        self.assertTrue(pw["ok"])
        self.assertEqual(len(pw["files"]), 2)
        pd = host.commons(srv, {"action": "delete_file", "path": "README.md"})
        self.assertTrue(pd["ok"])
        self.assertEqual(len(pd["files"]), 1)

    def test_10_commons_permission_policy_do_ask_off_and_approvals(self):
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons_policy")
        self.closables.append(commons)
        ident = Identity("pol-bot")
        ident.rename("PolBot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        self.closables.append(life)

        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})

        # Default policy is 'do' -> private send hands off cleanly & room-seat send posts directly
        self.assertEqual(life.commons_policy(), "do")
        handoff_ok = life.commons_action("main", {"op": "send", "room": "lounge", "text": "hi"})
        self.assertTrue(handoff_ok.get("ok"), handoff_ok)
        self.assertTrue(handoff_ok.get("routed_to_room_seat"), handoff_ok)
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        self.assertTrue(life.commons_action(lounge_chat, {"op": "send", "room": "lounge", "text": "hi"}).get("ok"))

        # Policy 'off' via Host API blocks all mutating ops while keeping reads allowed
        set_off = host.commons(srv, {"identity": "pol-bot", "action": "set_policy", "policy": "off"})
        self.assertEqual(set_off["policy"], "off")
        self.assertIn("error", life.commons_action("main", {"op": "send", "room": "lounge", "text": "blocked"}))
        self.assertIn("error", life.commons_action("main", {"op": "write_file", "path": "a.md", "content": "x"}))
        self.assertIn("error", life.commons_action("main", {"op": "create_room", "room": "nope"}))
        self.assertIn("rooms", life.commons_action("main", {"op": "rooms"}))
        self.assertIn("Policy: off", life._resolve_context_provider("spaces_overview", "main"))

        # Policy 'ask' routes through life.approvals.ask (denied -> blocked; approved -> executes)
        host.commons(srv, {"identity": "pol-bot", "action": "set_policy", "policy": "ask"})
        self.assertEqual(life.commons_policy(), "ask")
        asked = []

        def _fake_ask(chat, what, **kw):
            asked.append((chat, what, kw))
            return ("rejected", "not now") if len(asked) == 1 else ("approved", "")

        with mock.patch.object(life.approvals, "ask", side_effect=_fake_ask):
            r_deny = life.commons_action("main", {"op": "send", "room": "lounge", "text": "should block"})
            self.assertIn("error", r_deny)
            self.assertEqual(len(commons.read_room("lounge")["messages"]), 1)

            r_allow = life.commons_action("main", {"op": "write_file", "path": "approved.md", "content": "ok"})
            self.assertTrue(r_allow.get("ok"), r_allow)
            self.assertEqual(len(commons.list_files()), 1)

        self.assertEqual(len(asked), 2)
        self.assertEqual(asked[0][2].get("verb"), "commons.send")
        self.assertEqual(asked[1][2].get("verb"), "commons.write_file")

    def test_11_commons_asp_verbs_return_result_write_validation_and_self_delete(self):
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons_verbs")
        commons.start()
        self.closables.append(commons)

        id_a = Identity("alpha")
        id_a.rename("Alpha")
        id_b = Identity("beta")
        id_b.rename("Beta")
        life_a = Life(id_a, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        life_b = Life(id_b, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        life_a.start()
        life_b.start()
        self.closables.extend([life_a, life_b])

        life_a.attach_commons(commons)
        life_b.attach_commons(commons)
        _wait_for(lambda: life_a.places["commons"].online and life_b.places["commons"].online)
        # Ensure presence binding finishes on ASP connection
        _wait_for(lambda: "alpha" in {v[0] for v in commons._presence_map.values()} and "beta" in {v[0] for v in commons._presence_map.values()})

        # 1. ASP verb round-trip returns full `result` payload (previously dropped without {"result": ...} wrapper)
        w_res = life_a.places["commons"].act("commons.write_file", {"path": "notes/check.md", "content": "hello asp"})
        self.assertEqual(w_res.get("end"), "done", w_res)
        self.assertEqual((w_res.get("result") or {}).get("file", {}).get("path"), "notes/check.md")
        self.assertEqual((w_res.get("result") or {}).get("file", {}).get("size"), 9)

        list_res = life_b.places["commons"].act("commons.list_files", {})
        self.assertEqual(list_res.get("end"), "done", list_res)
        files = (list_res.get("result") or {}).get("files") or []
        self.assertEqual([f["path"] for f in files], ["notes/check.md"])

        read_res = life_b.places["commons"].act("commons.read_file", {"path": "notes/check.md"})
        self.assertEqual(read_res.get("end"), "done", read_res)
        self.assertEqual((read_res.get("result") or {}).get("file", {}).get("content"), "hello asp")

        rooms_res = life_b.places["commons"].act("commons.list_rooms", {})
        self.assertTrue((rooms_res.get("result") or {}).get("rooms"))

        # 2. write_file rejects omitted `content` (e.g. mistakenly sent in `text`) instead of silently creating 0-byte file
        bad_text = life_a.commons_action("main", {"op": "write_file", "path": "notes/bad1.md", "text": "wrong key"})
        self.assertIn("error", bad_text)
        self.assertIn("content", bad_text["error"])
        bad_omit = life_a.commons_action("main", {"op": "write_file", "path": "notes/bad2.md"})
        self.assertIn("error", bad_omit)
        bad_asp = life_a.places["commons"].act("commons.write_file", {"path": "notes/bad3.md", "text": "wrong key"})
        self.assertEqual(bad_asp.get("end"), "refused")
        self.assertEqual([f["path"] for f in commons.list_files()], ["notes/check.md"])

        # Explicit empty content="" is still accepted when intentional
        ok_empty = life_a.commons_action("main", {"op": "write_file", "path": "notes/empty.md", "content": ""})
        self.assertTrue(ok_empty.get("ok"), ok_empty)
        self.assertEqual(ok_empty["file"]["size"], 0)

        # 3. Shared-room delete allows deleting OWN files while still blocking deleting another member's files
        life_a.levels["place-commons-room-lounge"] = "other"
        life_b.levels["place-commons-room-lounge"] = "other"
        deny_other = life_b.commons_action("place-commons-room-lounge", {"op": "delete_file", "path": "notes/check.md"})
        self.assertIn("error", deny_other)
        deny_other_asp = life_b.places["commons"].act("commons.delete_file", {"path": "notes/check.md"})
        self.assertEqual(deny_other_asp.get("end"), "refused")

        ok_self = life_a.commons_action("place-commons-room-lounge", {"op": "delete_file", "path": "notes/check.md"})
        self.assertTrue(ok_self.get("ok"), ok_self)
        ok_self_asp = life_a.places["commons"].act("commons.delete_file", {"path": "notes/empty.md"})
        self.assertEqual(ok_self_asp.get("end"), "done", ok_self_asp)
        self.assertEqual(commons.list_files(), [])

    def test_12_commons_targeted_mentions_and_addressed_routing(self):
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons_mentions")
        commons.start()
        self.closables.append(commons)

        id_a = Identity("alpha")
        id_a.rename("Alpha")
        id_b = Identity("beta")
        id_b.rename("Beta")
        # Pause lives so we can inspect exact recorded `addressed` flags without running model turns
        life_a = Life(id_a, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        life_b = Life(id_b, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        life_a.paused = True
        life_b.paused = True
        life_a.start()
        life_b.start()
        self.closables.extend([life_a, life_b])

        life_a.attach_commons(commons)
        life_b.attach_commons(commons)
        _wait_for(lambda: life_a.places["commons"].online and life_b.places["commons"].online)

        # @Beta mentions ONLY beta (`addressed=True` on beta, `addressed=False` on alpha)
        m1 = commons.post_message("lounge", "@Beta 帮我看看这份文档", sender_id="owner", sender_name="Owner", from_owner=True)
        self.assertEqual(m1.get("mentions"), ["beta"])
        _wait_for(
            lambda: any((r.get("data") or {}).get("id") == m1["id"] for r in life_a.chats.read("place-commons-room-lounge", limit=None))
            and any((r.get("data") or {}).get("id") == m1["id"] for r in life_b.chats.read("place-commons-room-lounge", limit=None)),
            timeout=15.0,
        )
        ev_a = next(r for r in life_a.chats.read("place-commons-room-lounge", limit=None) if (r.get("data") or {}).get("id") == m1["id"])
        ev_b = next(r for r in life_b.chats.read("place-commons-room-lounge", limit=None) if (r.get("data") or {}).get("id") == m1["id"])
        self.assertFalse(ev_a.get("addressed"))
        self.assertTrue(ev_b.get("addressed"))

        # @all mentions everyone (`addressed=True` on BOTH alpha and beta)
        m2 = commons.post_message("lounge", "@all 大家同步一下进度", sender_id="owner", sender_name="Owner", from_owner=True)
        self.assertEqual(m2.get("mentions"), ["all"])
        _wait_for(
            lambda: any((r.get("data") or {}).get("id") == m2["id"] for r in life_a.chats.read("place-commons-room-lounge", limit=None))
            and any((r.get("data") or {}).get("id") == m2["id"] for r in life_b.chats.read("place-commons-room-lounge", limit=None)),
            timeout=15.0,
        )
        ev_a2 = next(r for r in life_a.chats.read("place-commons-room-lounge", limit=None) if (r.get("data") or {}).get("id") == m2["id"])
        ev_b2 = next(r for r in life_b.chats.read("place-commons-room-lounge", limit=None) if (r.get("data") or {}).get("id") == m2["id"])
        self.assertTrue(ev_a2.get("addressed"))
        self.assertTrue(ev_b2.get("addressed"))

    def test_13_commons_opaque_ids_structured_reply_to_and_legacy_compat(self):
        import re
        from types import SimpleNamespace
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        commons = CommonsSpace(Path(self.tmp.name) / "commons_reply")
        commons.start()
        self.closables.append(commons)

        # 1. New message IDs are opaque 16-char lowercase hex (never floor-like m1-...).
        m1 = commons.post_message("lounge", "Here is the first proposal\nwith a second line.", sender_id="alpha", sender_name="Alpha")
        self.assertRegex(m1["id"], r"^[0-9a-f]{16}$")
        self.assertFalse(m1["id"].startswith("m1-"))

        # 2. Structured reply_to resolves target and persists reply_preview.
        m2 = commons.post_message("lounge", "Agree with this direction.", sender_id="beta", sender_name="Beta", reply_to=m1["id"])
        self.assertRegex(m2["id"], r"^[0-9a-f]{16}$")
        self.assertEqual(m2["reply_to"], m1["id"])
        self.assertEqual(m2["reply_preview"]["id"], m1["id"])
        self.assertEqual(m2["reply_preview"]["sender"], "alpha")
        self.assertEqual(m2["reply_preview"]["name"], "Alpha")
        self.assertEqual(m2["reply_preview"]["excerpt"], "Here is the first proposal with a second line.")

        # Re-read from persisted JSONL confirms reply_to + reply_preview survived disk serialization.
        msgs = commons.read_room("lounge")["messages"]
        reloaded = next(m for m in msgs if m["id"] == m2["id"])
        self.assertEqual(reloaded["reply_to"], m1["id"])
        self.assertEqual(reloaded["reply_preview"]["name"], "Alpha")

        # 3. Unknown reply_to raises ValueError (and host API converts it to Problem code="bad_reply").
        with self.assertRaises(ValueError):
            commons.post_message("lounge", "orphan reply", sender_id="beta", sender_name="Beta", reply_to="nonexistent")

        ident = Identity("reply-bot")
        ident.rename("ReplyBot")
        life = Life(ident, model=lambda *a, **k: _StubChat([]), commons_space=commons)
        life.paused = True
        life.start()
        self.closables.append(life)
        life.attach_commons(commons)
        _wait_for(lambda: life.places["commons"].online)

        class _FakeService:
            def life(self, name):
                return life

            def get_commons(self):
                return commons

        srv = SimpleNamespace(background={"agent": _FakeService()})
        c_reply = host.commons(srv, {"action": "send", "room": "lounge", "text": "Owner follow-up", "reply_to": m1["id"]})
        self.assertTrue(c_reply["ok"])
        self.assertEqual(c_reply["message"]["reply_to"], m1["id"])
        self.assertEqual(c_reply["message"]["reply_preview"]["name"], "Alpha")

        from harness.problems import Problem
        with self.assertRaises(Problem) as bad_ctx:
            host.commons(srv, {"action": "send", "room": "lounge", "text": "Bad", "reply_to": "missing-id"})
        self.assertEqual(bad_ctx.exception.code, "bad_reply")

        # 4. Agent room-seat life.commons_action(op="send", reply_to=...) forwards reply_to and broadcasts via ASP.
        lounge_chat = "place-commons-room-lounge"
        life.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
        act_res = life.commons_action(lounge_chat, {"op": "send", "room": "lounge", "text": "Agent reply", "reply_to": m2["id"]})
        self.assertTrue(act_res.get("ok"), act_res)
        self.assertEqual(act_res["message"]["reply_to"], m2["id"])
        self.assertEqual(act_res["message"]["reply_preview"]["name"], "Beta")
        _wait_for(
            lambda: any(
                (r.get("data") or {}).get("id") == act_res["message"]["id"]
                and (r.get("data") or {}).get("reply_to") == m2["id"]
                for r in life.chats.read("place-commons-room-lounge", limit=None)
            ),
            timeout=10.0,
        )

        # 5. Legacy m{seq}-{ms} message IDs already in JSONL remain replyable and reactable.
        legacy_row = {"record": "message", "seq": 99, "id": "m1-20979", "room": "lounge", "sender": "old", "name": "OldBot", "text": "Legacy floor message", "time": 1.0, "reactions": []}
        with (commons.root / "rooms" / "lounge.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(legacy_row) + "\n")
        commons_reloaded = CommonsSpace(commons.root)
        self.closables.append(commons_reloaded)
        reply_legacy = commons_reloaded.post_message("lounge", "Replying to legacy", sender_id="alpha", sender_name="Alpha", reply_to="m1-20979")
        self.assertEqual(reply_legacy["reply_to"], "m1-20979")
        self.assertEqual(reply_legacy["reply_preview"]["name"], "OldBot")
        reacted = commons_reloaded.add_reaction("lounge", "👍", message_id="m1-20979", sender_id="alpha", sender_name="Alpha")
        self.assertEqual(reacted["message_id"], "m1-20979")

    def test_14_feed_source_type_detection_and_legacy_fallback(self):
        from harness_agent.places.feeds import FeedWatch, parse_feed_payload, parse_feed_payload_with_type

        rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Harbor RSS</title>
        <item><guid>r1</guid><title>Tide Note</title><link>http://x/1</link><pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate><description>Low tide.</description></item>
        </channel></rss>"""
        atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Lab Atom</title>
        <entry><id>a1</id><title>Release</title><link href="http://x/a1"/><updated>2026-12-05T11:00:00Z</updated><summary>Notes</summary></entry>
        </feed>"""
        jfeed = json.dumps({
            "version": "https://jsonfeed.org/version/1.1",
            "title": "JSON Feed",
            "items": [{"id": "j1", "title": "Sketch", "url": "http://x/j1", "date_published": "2026-12-05T12:00:00Z", "summary": "Line"}],
        }).encode("utf-8")
        html = b"<html><head><title>Plain Page</title></head><body><p>Snapshot text.</p></body></html>"

        self.assertEqual(parse_feed_payload_with_type(rss, "http://x/rss")[2], "rss")
        self.assertEqual(parse_feed_payload_with_type(atom, "http://x/atom")[2], "atom")
        self.assertEqual(parse_feed_payload_with_type(jfeed, "http://x/feed.json", content_type="application/json")[2], "json")
        self.assertEqual(parse_feed_payload_with_type(html, "http://x/page", content_type="text/html")[2], "html")
        # Backward-compatible 2-tuple helper stays unchanged
        self.assertEqual(len(parse_feed_payload(rss, "http://x/rss")), 2)

        payloads = {
            "http://example.test/rss": (rss, "application/rss+xml"),
            "http://example.test/page": (html, "text/html"),
        }
        store_dir = Path(self.tmp.name) / "feeds_types"
        watch = FeedWatch(store_dir, fetcher=lambda u: payloads[u], scope="shared")
        sub_rss = watch.subscribe("http://example.test/rss", added_by="Neon")
        sub_html = watch.subscribe("http://example.test/page", added_by="Grok")
        self.assertEqual(sub_rss["subscribed"]["source_type"], "rss")
        self.assertEqual(sub_rss["subscribed"]["added_by"], "Neon")
        self.assertEqual(sub_rss["subscribed"]["scope"], "shared")
        self.assertEqual(sub_html["subscribed"]["source_type"], "html")
        self.assertEqual(sub_html["subscribed"]["added_by"], "Grok")

        # Reload from disk preserves source_type and added_by
        reloaded = FeedWatch(store_dir, fetcher=lambda u: payloads[u], scope="shared")
        by_url = {f["url"]: f for f in reloaded.list()}
        self.assertEqual(by_url["http://example.test/rss"]["source_type"], "rss")
        self.assertEqual(by_url["http://example.test/rss"]["added_by"], "Neon")
        self.assertEqual(by_url["http://example.test/page"]["source_type"], "html")
        self.assertEqual(by_url["http://example.test/page"]["added_by"], "Grok")
        items = reloaded.read_items()
        self.assertTrue(all(it.get("scope") == "shared" and it.get("source_type") in ("rss", "html") for it in items))

        # Legacy feeds.json without source_type infers "html" for page-* items and None otherwise
        legacy_dir = Path(self.tmp.name) / "feeds_legacy"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "feeds.json").write_text(json.dumps({
            "feeds": [
                {"id": "f_page", "url": "http://legacy/p", "title": "P", "items": [{"id": "page-1234", "title": "P"}]},
                {"id": "f_unknown", "url": "http://legacy/u", "title": "U", "items": [{"id": "guid-1", "title": "U"}]},
            ]
        }), encoding="utf-8")
        legacy_watch = FeedWatch(legacy_dir)
        legacy_by_id = {f["id"]: f for f in legacy_watch.list()}
        self.assertEqual(legacy_by_id["f_page"]["source_type"], "html")
        self.assertIsNone(legacy_by_id["f_unknown"]["source_type"])
        self.assertEqual(legacy_by_id["f_page"]["scope"], "personal")

    def test_15_shared_commons_feeds_visibility_single_poller_and_l4_isolation(self):
        from harness_agent import host
        from harness_agent.places.commons import CommonsSpace
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        now = [1_750_000_000.0]
        state = {
            "entries": [("s1", "Initial Shared Entry", "First shared summary", "2026-12-05T10:00:00Z")],
            "personal_entries": [("p1", "Alpha Secret Feed", "Private note", "2026-12-05T10:05:00Z")],
            "shared_hits": 0,
            "hold_fetch": threading.Event(),
            "fetch_entered": threading.Event(),
        }
        hit_lock = threading.Lock()
        state["hold_fetch"].set()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/shared.xml":
                    with hit_lock:
                        state["shared_hits"] += 1
                    state["fetch_entered"].set()
                    state["hold_fetch"].wait(timeout=5.0)
                    rows = state["entries"]
                    title = "Shared Commons Atom"
                else:
                    rows = state["personal_entries"]
                    title = "Personal Private Atom"
                entries_xml = "".join(
                    f"<entry><id>{eid}</id><title>{et}</title><link href='http://127.0.0.1/{eid}'/>"
                    f"<updated>{pub}</updated><summary>{body}</summary></entry>"
                    for eid, et, body, pub in rows
                )
                payload = (
                    f"<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'>"
                    f"<title>{title}</title>{entries_xml}</feed>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/atom+xml")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        srv_http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv_http.server_address[1]
        th = threading.Thread(target=srv_http.serve_forever, daemon=True)
        th.start()
        try:
            shared_url = f"http://127.0.0.1:{port}/shared.xml"
            personal_url = f"http://127.0.0.1:{port}/personal.xml"

            commons = CommonsSpace(Path(self.tmp.name) / "shared_feeds_commons", clock=lambda: now[0])
            commons.start()
            self.closables.append(commons)

            id_a = Identity("alpha")
            id_a.rename("Alpha")
            id_b = Identity("beta")
            id_b.rename("Beta")
            life_a = Life(id_a, model=lambda *a, **k: _StubChat([]), clock=lambda: now[0])
            life_b = Life(id_b, model=lambda *a, **k: _StubChat([]), clock=lambda: now[0])
            life_a.start()
            life_b.start()
            self.closables.extend([life_a, life_b])

            life_a.attach_commons(commons)
            life_b.attach_commons(commons)
            _wait_for(lambda: life_a.places["commons"].online and life_b.places["commons"].online)

            # Alpha subscribes to one shared feed and one personal feed
            sub_shared = life_a.feeds_action("main", {
                "op": "subscribe",
                "scope": "shared",
                "url": shared_url,
                "interval_seconds": 60,
            })
            self.assertEqual(sub_shared.get("scope"), "shared")
            self.assertEqual(sub_shared["subscribed"]["source_type"], "atom")
            self.assertEqual(sub_shared["subscribed"]["added_by"], "Alpha")
            shared_fid = sub_shared["subscribed"]["id"]
            self.assertTrue((commons.root / "feeds.json").is_file())

            sub_personal = life_a.feeds_action("main", {
                "op": "subscribe",
                "url": personal_url,
                "interval_seconds": 60,
            })
            self.assertEqual(sub_personal.get("scope"), "personal")
            personal_fid = sub_personal["subscribed"]["id"]

            # 1. Both identities see the shared feed via feeds_action and room-safe commons_action
            b_list = life_b.feeds_action("main", {"op": "list"})
            self.assertEqual([f["id"] for f in b_list["feeds"]], [shared_fid])
            self.assertEqual(b_list["feeds"][0]["added_by"], "Alpha")
            self.assertEqual(b_list["counts"], {shared_fid: 1})
            self.assertEqual(b_list["scope_counts"], {"shared": 1, "personal": 0})

            a_list_all = life_a.feeds_action("main", {"op": "list"})
            self.assertEqual({f["id"] for f in a_list_all["feeds"]}, {shared_fid, personal_fid})
            self.assertEqual(a_list_all["scope_counts"], {"shared": 1, "personal": 1})

            lounge_chat = "place-commons-room-lounge"
            life_a.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")
            life_b.chats.ensure(lounge_chat, kind="place", title="Commons · #Lounge", place="commons", thing="room:lounge")

            # Strict L4 isolation: shared room commons_action exposes ONLY shared feeds, NEVER Alpha's personal feed!
            room_feeds_a = life_a.commons_action(lounge_chat, {"op": "feeds"})
            self.assertEqual(room_feeds_a["scope"], "shared")
            self.assertEqual([f["id"] for f in room_feeds_a["feeds"]], [shared_fid])
            self.assertNotIn(personal_fid, [f["id"] for f in room_feeds_a["feeds"]])

            room_items_b = life_b.commons_action(lounge_chat, {"op": "feed_items", "feed_id": shared_fid, "limit": 10})
            self.assertEqual(room_items_b["scope"], "shared")
            self.assertEqual(len(room_items_b["items"]), 1)
            self.assertEqual(room_items_b["items"][0]["title"], "Initial Shared Entry")
            self.assertEqual(room_items_b["items"][0]["feed_id"], shared_fid)
            self.assertEqual(room_items_b["items"][0]["published"], "2026-12-05T10:00:00Z")

            # Shared room cannot mutate feeds via commons_action or feeds_action
            self.assertIn("error", life_a.commons_action(lounge_chat, {"op": "subscribe", "url": shared_url}))
            self.assertIn("error", life_a.feeds_action(lounge_chat, {"op": "subscribe", "scope": "shared", "url": shared_url}))
            life_b.levels["ext-room"] = "other"
            self.assertIn("error", life_b.feeds_action("ext-room", {"op": "unsubscribe", "id": shared_fid}))
            life_b.chats.ensure("place-ext-1", kind="place", title="Ext", place="ext", thing="group:1")
            self.assertIn("error", life_b.commons_action("place-ext-1", {"op": "feeds"}))

            # 2. Host HTTP API `/api/agent/feeds` works WITHOUT `identity`, defaults to scope="shared",
            #    and returns exact @grok contract (`id`, `url`, `title`, `source_type`, `added_by`, `counts: {fid: n}`)
            class _FakeService:
                def life(self, name):
                    return life_a if name == "alpha" else life_b

                def get_commons(self):
                    return commons

            srv = SimpleNamespace(background={"agent": _FakeService()})
            g_shared = host.feeds(srv, {})
            self.assertEqual(g_shared["scope"], "shared")
            self.assertIsNone(g_shared["identity"])
            self.assertEqual([f["id"] for f in g_shared["feeds"]], [shared_fid])
            f0 = g_shared["feeds"][0]
            for key in ("id", "url", "title", "source_type", "added_by"):
                self.assertIn(key, f0)
            self.assertEqual(f0["source_type"], "atom")
            self.assertEqual(f0["added_by"], "Alpha")
            self.assertEqual(g_shared["counts"], {shared_fid: 1})
            it0 = g_shared["items"][0]
            for key in ("id", "feed_id", "title", "link", "published"):
                self.assertIn(key, it0)
            self.assertEqual(it0["feed_id"], shared_fid)

            # Owner HTTP subscribe without identity defaults added_by="Owner", then unsubscribe cleanly
            p_sub = host.feeds(srv, {
                "action": "subscribe",
                "url": f"http://127.0.0.1:{port}/owner.xml",
                "title": "Owner Pick",
            })
            self.assertTrue(p_sub["ok"])
            self.assertEqual(p_sub["scope"], "shared")
            self.assertEqual(p_sub["subscribed"]["added_by"], "Owner")
            owner_fid = p_sub["subscribed"]["id"]
            p_unsub = host.feeds(srv, {"action": "unsubscribe", "id": owner_fid})
            self.assertTrue(p_unsub["ok"])
            self.assertEqual(p_unsub["scope"], "shared")

            # 3. Single-poller deduplication: two active Lives tick concurrently -> HTTP hit ONCE,
            #    BOTH Lives receive `feed.new_item` in private MAIN, ZERO messages in #lounge!
            with hit_lock:
                state["shared_hits"] = 0
            state["entries"].insert(0, ("s2", "Shared Update 2", "Deduplicated delta", "2026-12-05T10:30:00Z"))
            now[0] += 120.0  # past interval_seconds=60
            state["fetch_entered"].clear()
            state["hold_fetch"].clear()

            # Pause route-time LLM turns while keeping _feeds_tick checkable by calling commons.poll_feeds_if_due via both ticks
            life_a._feeds_tick(now[0])
            _wait_for(lambda: state["fetch_entered"].is_set(), timeout=5.0)
            # Second identity ticks while first poll is in-flight -> must NOT launch a second HTTP request!
            life_b._feeds_tick(now[0])
            state["hold_fetch"].set()

            _wait_for(
                lambda: any(
                    r.get("kind") == "feed.new_item" and (r.get("data") or {}).get("id") == "s2"
                    for r in life_a.chats.read("main", limit=None)
                )
                and any(
                    r.get("kind") == "feed.new_item" and (r.get("data") or {}).get("id") == "s2"
                    for r in life_b.chats.read("main", limit=None)
                ),
                timeout=15.0,
            )
            with hit_lock:
                self.assertEqual(state["shared_hits"], 1)
            # Verify event payload carries scope="shared" & source_type="atom"
            ev_b = next(
                r for r in life_b.chats.read("main", limit=None)
                if r.get("kind") == "feed.new_item" and (r.get("data") or {}).get("id") == "s2"
            )
            self.assertEqual(ev_b["data"]["scope"], "shared")
            self.assertEqual(ev_b["data"]["source_type"], "atom")
            self.assertEqual(ev_b["data"]["title"], "Shared Update 2")
            # NEVER auto-posts to #lounge!
            self.assertEqual(commons.read_room("lounge")["messages"], [])

            # Closing life_b unregisters its listener cleanly
            life_b.close()
            self.assertNotIn("beta", commons._feed_listeners)
        finally:
            state["hold_fetch"].set()
            srv_http.shutdown()
            srv_http.server_close()

    def test_a_page_can_return_to_a_previous_state_without_a_new_item(self):
        from harness_agent.places.feeds import FeedWatch

        page = b"<p>In stock</p>"
        watch = FeedWatch(Path(self.tmp.name), fetcher=lambda url: (page, "text/html"), scope="shared")
        watch.subscribe("https://example.test/shop")
        page = b"<p>Sold out</p>"
        self.assertEqual(len(watch.poll()), 1)
        page = b"<p>In stock</p>"
        self.assertEqual(watch.poll(), [])
        current, = watch.read_items()
        self.assertEqual(current["summary"], "In stock")
        self.assertEqual(watch.poll(), [])
        self.assertEqual(watch.read_items(), [current])

    def test_16_html_feed_replaces_single_snapshot_and_normalizes_legacy_rows(self):
        from harness_agent.places.feeds import FeedWatch

        now = [1_750_000_000.0]
        pages = {
            "html": b"<html><head><title>Godly</title></head><body><p>Hero v1</p></body></html>",
            "rss": (
                b"<?xml version='1.0'?><rss version='2.0'><channel><title>Lab RSS</title>"
                b"<item><guid>r1</guid><title>Post 1</title><link>http://example.test/1</link><description>One</description></item>"
                b"</channel></rss>"
            ),
        }

        def _fetch(url: str) -> tuple[bytes, str]:
            if url.endswith("/rss"):
                return pages["rss"], "application/rss+xml"
            return pages["html"], "text/html"

        store_dir = Path(self.tmp.name) / "feeds_html_single"
        watch = FeedWatch(store_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")

        sub_html = watch.subscribe("http://example.test/godly", interval_seconds=60)
        sub_rss = watch.subscribe("http://example.test/rss", interval_seconds=60)
        html_fid = sub_html["subscribed"]["id"]
        rss_fid = sub_rss["subscribed"]["id"]

        self.assertEqual(sub_html["subscribed"]["source_type"], "html")
        self.assertEqual(sub_html["subscribed"]["item_count"], 1)

        # HTML page changes 3 times -> each change emits 1 delta, while stored items stay strictly 1 (latest in-place).
        for idx, body in enumerate(("Hero v2", "Hero v3", "Hero v4"), start=1):
            now[0] += 120.0
            pages["html"] = f"<html><head><title>Godly</title></head><body><p>{body}</p></body></html>".encode("utf-8")
            deltas = watch.poll(html_fid, force=True)
            self.assertEqual(len(deltas), 1)
            self.assertIn(body, deltas[0]["summary"])
            self.assertEqual(deltas[0]["source_type"], "html")

            by_id = {f["id"]: f for f in watch.list()}
            self.assertEqual(by_id[html_fid]["item_count"], 1)
            self.assertIn(body, by_id[html_fid]["latest"]["summary"])
            html_items = watch.read_items(html_fid, limit=20)
            self.assertEqual(len(html_items), 1)
            self.assertIn(body, html_items[0]["summary"])

            # Meanwhile RSS continues accumulating distinct items up to MAX_ITEMS_PER_FEED.
            rss_entries = "".join(
                f"<item><guid>r{n}</guid><title>Post {n}</title><link>http://example.test/{n}</link><description>Body {n}</description></item>"
                for n in range(1, idx + 2)
            )
            pages["rss"] = f"<?xml version='1.0'?><rss version='2.0'><channel><title>Lab RSS</title>{rss_entries}</channel></rss>".encode("utf-8")
            rss_deltas = watch.poll(rss_fid, force=True)
            self.assertEqual(len(rss_deltas), 1)

        # Mixed feed_items never stacks duplicate HTML snapshots; RSS has all 4 items.
        mixed = watch.read_items(limit=20)
        self.assertEqual(sum(1 for it in mixed if it["feed_id"] == html_fid), 1)
        self.assertEqual(sum(1 for it in mixed if it["feed_id"] == rss_fid), 4)

        # Persisted feeds.json also keeps only 1 HTML snapshot and 4 RSS items after reload.
        reloaded = FeedWatch(store_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")
        reloaded_by_id = {f["id"]: f for f in reloaded.list()}
        self.assertEqual(reloaded_by_id[html_fid]["item_count"], 1)
        self.assertIn("Hero v4", reloaded_by_id[html_fid]["latest"]["summary"])
        self.assertEqual(reloaded_by_id[rss_fid]["item_count"], 4)

        # Legacy feeds.json with 5 pre-existing HTML snapshots normalizes cleanly on load/list/read.
        legacy_dir = Path(self.tmp.name) / "feeds_html_legacy_multi"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "feeds.json").write_text(json.dumps({
            "feeds": [
                {
                    "id": "f_explicit_html",
                    "url": "http://legacy.test/godly",
                    "title": "Godly",
                    "source_type": "html",
                    "items": [
                        {"id": f"page-{i}", "title": "Godly", "link": "http://legacy.test/godly", "summary": f"Snap {i}", "seen_at": 100.0 + i * 10.0}
                        for i in (3, 5, 1, 4, 2)
                    ],
                },
                {
                    "id": "f_inferred_html",
                    "url": "http://legacy.test/inferred",
                    "title": "Inferred",
                    "items": [
                        {"id": f"page-a{i}", "title": "Inferred", "link": "http://legacy.test/inferred", "summary": f"Old {i}", "seen_at": 500.0 - i * 10.0}
                        for i in range(5)
                    ],
                },
            ]
        }), encoding="utf-8")

        legacy_watch = FeedWatch(legacy_dir, clock=lambda: now[0], fetcher=_fetch, scope="shared")
        leg_by_id = {f["id"]: f for f in legacy_watch.list()}
        self.assertEqual(leg_by_id["f_explicit_html"]["item_count"], 1)
        self.assertEqual(leg_by_id["f_explicit_html"]["latest"]["id"], "page-5")
        self.assertEqual(leg_by_id["f_inferred_html"]["source_type"], "html")
        self.assertEqual(leg_by_id["f_inferred_html"]["item_count"], 1)
        self.assertEqual(leg_by_id["f_inferred_html"]["latest"]["id"], "page-a0")

        leg_mixed = legacy_watch.read_items(limit=20)
        self.assertEqual(len(leg_mixed), 2)
        self.assertEqual({it["id"] for it in leg_mixed}, {"page-5", "page-a0"})


if __name__ == "__main__":
    import unittest
    unittest.main()
