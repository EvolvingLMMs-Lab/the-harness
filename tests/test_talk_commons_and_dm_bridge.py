"""Focused unit & integration tests for Commons <-> Talk unification and Talk DM bridge fixes."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from harness.app_services.db import PlatformDB
from harness.app_services.legacy_chats import LegacyChatsDbAdapter
from harness.host.server import HostServer
from harness.host.tasks import TaskHost
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.talk_bridge import talk_chat_id

VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _req(base: str, token: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return int(resp.status), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return int(exc.code), payload


class TestLegacyCommonsDiscoveryAndSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_legacy_commons_")
        root = Path(self._tmp.name)
        self.data_dir = (root / "harness_data").resolve()
        self.home_dir = (root / "harness_home").resolve()
        self.agents_dir = self.home_dir / "agents"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        (self.agents_dir / "xiaoman").mkdir()
        (self.agents_dir / "linfeng").mkdir()
        self.db = PlatformDB(self.data_dir / "platform.sqlite3")
        self.adapter = LegacyChatsDbAdapter(
            self.data_dir,
            self.db,
            bootstrap_admin_id="owner",
            agents_root=self.agents_dir,
        )

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def test_flat_commons_discovery_ignores_stale_migrated_flag_and_syncs_continuously(self) -> None:
        # Simulate an older broken run that wrote migrated_commons=1 with 0 imported rooms.
        self.db.meta_set("migrated_commons", "1")

        # Create real CommonsSpace under HARNESS_HOME/commons (agents_root.parent / "commons").
        commons = CommonsSpace(self.home_dir / "commons")
        m1 = commons.post_message(
            "lounge",
            "大家好，我在 #lounge 留了条消息 @owner",
            sender_id="xiaoman",
            sender_name="小满",
        )
        commons.set_reaction(
            "lounge",
            "👍",
            active=True,
            message_id=m1["id"],
            sender_id="linfeng",
            sender_name="林风",
        )

        self.adapter.sync_legacy_threads()

        with self.db.lock() as conn:
            trow = conn.execute(
                "SELECT * FROM talk_threads WHERE thread_id = 'th_commons_lounge'"
            ).fetchone()
            self.assertIsNotNone(trow)
            self.assertEqual(trow["thread_type"], "group")
            self.assertEqual(trow["title"], "Lounge")

            members = {
                str(r["participant_id"])
                for r in conn.execute(
                    "SELECT participant_id FROM talk_members WHERE thread_id = 'th_commons_lounge'"
                ).fetchall()
            }
            self.assertTrue({"owner", "xiaoman", "linfeng"}.issubset(members), members)

            msgs = conn.execute(
                "SELECT * FROM talk_messages WHERE thread_id = 'th_commons_lounge' ORDER BY msg_seq ASC"
            ).fetchall()
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]["sender_id"], "xiaoman")
            self.assertIn("留了条消息", msgs[0]["text"])

            reacts = conn.execute(
                "SELECT emoji, participant_id FROM talk_reactions WHERE msg_id = ?",
                (msgs[0]["msg_id"],),
            ).fetchall()
            self.assertEqual([(r["emoji"], r["participant_id"]) for r in reacts], [("👍", "linfeng")])

        # Append a second message later: continuous sync picks it up without duplicating the first.
        commons.post_message(
            "lounge",
            "第二条持续同步消息",
            sender_id="linfeng",
            sender_name="林风",
        )
        self.adapter.sync_legacy_threads()

        with self.db.lock() as conn:
            msgs2 = conn.execute(
                "SELECT sender_id, text FROM talk_messages WHERE thread_id = 'th_commons_lounge' ORDER BY msg_seq ASC"
            ).fetchall()
            self.assertEqual(len(msgs2), 2)
            self.assertEqual(msgs2[1]["sender_id"], "linfeng")
            self.assertEqual(msgs2[1]["text"], "第二条持续同步消息")

    def test_directory_layout_commons_backward_compatibility(self) -> None:
        # Legacy directory-layout rooms/<slug>/{room.json,messages.jsonl} under data_dir/commons still imports.
        room_dir = self.data_dir / "commons" / "rooms" / "design"
        room_dir.mkdir(parents=True, exist_ok=True)
        (room_dir / "room.json").write_text(
            json.dumps({"title": "Design Guild", "created_by": "owner", "members": ["xiaoman"], "created_at": 100.0}),
            encoding="utf-8",
        )
        (room_dir / "messages.jsonl").write_text(
            json.dumps({"id": "leg_1", "sender": "xiaoman", "text": "old directory layout msg", "time": 120.0}) + "\n",
            encoding="utf-8",
        )

        self.adapter.sync_legacy_threads()

        with self.db.lock() as conn:
            trow = conn.execute(
                "SELECT title FROM talk_threads WHERE thread_id = 'th_commons_design'"
            ).fetchone()
            self.assertIsNotNone(trow)
            self.assertEqual(trow["title"], "Design Guild")
            msgs = conn.execute(
                "SELECT msg_id, sender_id, text FROM talk_messages WHERE thread_id = 'th_commons_design'"
            ).fetchall()
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]["text"], "old directory layout msg")


class TestCommonsLiveSyncAndDmBridgeIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_talk_commons_dm_")
        root = Path(self._tmp.name)
        self.data_dir = (root / "harness_data").resolve()
        self.home_dir = (root / "harness_home").resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self._prev_data = os.environ.get("HARNESS_DATA")
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

        self.host = TaskHost(self.data_dir)
        self.srv = HostServer(("127.0.0.1", 0), self.host)
        self.srv.start_background()
        self.port = int(self.srv.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self.tok = self.srv.token
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        try:
            for service in reversed(list(self.srv.background.values())):
                try:
                    service.close()
                except Exception:
                    pass
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            if self._prev_data is None:
                os.environ.pop("HARNESS_DATA", None)
            else:
                os.environ["HARNESS_DATA"] = self._prev_data
            if self._prev_home is None:
                os.environ.pop("HARNESS_HOME", None)
            else:
                os.environ["HARNESS_HOME"] = self._prev_home
            self._tmp.cleanup()

    def _wait_until(self, predicate, timeout: float = 8.0):
        deadline = time.monotonic() + timeout
        last_val = None
        while time.monotonic() < deadline:
            last_val = predicate()
            if last_val:
                return last_val
            time.sleep(0.05)
        return last_val

    def test_commons_live_bidirectional_sync_and_shared_files_api(self) -> None:
        for pid, name in (("xiaoman", "小满"), ("linfeng", "林风")):
            st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": pid, "display_name": name})
            self.assertIn(st, (200, 201), res)

        service = self.srv.background["agent"]
        life_xm = service.life("xiaoman")
        life_lf = service.life("linfeng")
        commons = service.get_commons()

        # 1. #lounge appears automatically as a Talk group thread.
        st, listed = _req(self.base, self.tok, "GET", "/api/talk/threads?type=group")
        self.assertEqual(st, 200, listed)
        lounge = next((t for t in listed["items"] if t["thread_id"] == "th_commons_lounge"), None)
        self.assertIsNotNone(lounge, listed)
        self.assertIn("xiaoman", lounge["members"])
        self.assertIn("linfeng", lounge["members"])

        # Subscribe to platform.events to verify live SSE emission.
        seen_events: list[dict] = []
        unsub = self.srv.platform.events.subscribe(lambda ev: seen_events.append(ev))
        try:
            # 2. Agent posts via life.commons(op="send") inside its lounge room seat -> live in Talk!
            room_chat = life_xm._chat_of("commons", {"type": "commons.message", "data": {"chat": "room:lounge", "room": "lounge"}})[0]
            res_send = life_xm.commons_action(room_chat, {"op": "send", "room": "lounge", "text": "我在 lounge 发布了最新进展！"})
            self.assertTrue(res_send.get("ok"), res_send)

            # Verify live Talk message + unread count + SSE event.
            st, msgs = _req(self.base, self.tok, "GET", "/api/talk/threads/th_commons_lounge/messages")
            self.assertEqual(st, 200, msgs)
            self.assertEqual([m["text"] for m in msgs["items"]], ["我在 lounge 发布了最新进展！"])
            self.assertEqual(msgs["items"][0]["sender_id"], "xiaoman")

            st, listed2 = _req(self.base, self.tok, "GET", "/api/talk/threads?type=group")
            lounge2 = next(t for t in listed2["items"] if t["thread_id"] == "th_commons_lounge")
            self.assertGreaterEqual(lounge2["unread"], 1)

            self.assertTrue(
                any(
                    ev.get("type") == "talk.message.created"
                    and (ev.get("target") or {}).get("id") == "th_commons_lounge"
                    and ev.get("actor_id") == "xiaoman"
                    for ev in seen_events
                ),
                seen_events,
            )

            # 3. Owner replies in Messages (`POST /api/talk/send` to th_commons_lounge)
            # -> mirrors back into CommonsSpace and wakes agents (without duplicating in Talk!).
            woken_events: list[tuple[str, dict]] = []
            orig_tell = life_lf.tell

            def _capture_tell(place, entry):
                woken_events.append((place, entry))
                return orig_tell(place, entry)

            life_lf.tell = _capture_tell

            st, owner_sent = _req(
                self.base,
                self.tok,
                "POST",
                "/api/talk/send",
                {
                    "thread_id": "th_commons_lounge",
                    "kind": "text",
                    "text": "@linfeng 收到，请把计划写到共享文件里",
                    "mentions": ["linfeng"],
                },
            )
            self.assertEqual(st, 201, owner_sent)
            talk_mid = owner_sent["message"]["msg_id"]

            mirrored = self._wait_until(
                lambda: next(
                    (
                        m for m in commons.read_room("lounge", limit=20)["messages"]
                        if m.get("talk_msg_id") == talk_mid
                    ),
                    None,
                )
            )
            self.assertIsNotNone(mirrored, commons.read_room("lounge", limit=20))
            self.assertIn("把计划写到共享文件里", mirrored["text"])

            # Verify linfeng received the commons.message wake event (via ASP or direct fallback).
            got_wake = self._wait_until(
                lambda: any(
                    p == "commons"
                    and isinstance(e, dict)
                    and e.get("type") == "commons.message"
                    and (e.get("data") or {}).get("talk_msg_id") == talk_mid
                    for p, e in woken_events
                )
                or any(
                    r.get("event") == "event"
                    and r.get("kind") == "commons.message"
                    and (r.get("data") or {}).get("talk_msg_id") == talk_mid
                    for cid in life_lf.chats.ids(include_internal=True)
                    if cid.startswith("place-commons")
                    for r in life_lf.chats.read(cid)
                ),
            )
            self.assertTrue(got_wake)

            # Re-fetching Talk messages must have exactly 2 messages (zero echo duplication!).
            time.sleep(0.2)
            st, msgs_after = _req(self.base, self.tok, "GET", "/api/talk/threads/th_commons_lounge/messages")
            self.assertEqual(st, 200, msgs_after)
            self.assertEqual(len(msgs_after["items"]), 2, msgs_after["items"])

            # 4. Commons shared files exposed via `/api/talk/threads/th_commons_lounge/files`.
            commons.write_file(
                "notes/plan.md",
                "# Release Plan\n- Ship Commons sync\n",
                sender_id="linfeng",
                sender_name="林风",
            )
            st, flist = _req(self.base, self.tok, "GET", "/api/talk/threads/th_commons_lounge/files")
            self.assertEqual(st, 200, flist)
            self.assertEqual([f["path"] for f in flist["files"]], ["notes/plan.md"])
            self.assertEqual(flist["files"][0]["author_name"], "林风")

            qs = urllib.parse.urlencode({"path": "notes/plan.md"})
            st, fread = _req(self.base, self.tok, "GET", f"/api/talk/threads/th_commons_lounge/files?{qs}")
            self.assertEqual(st, 200, fread)
            self.assertIn("Ship Commons sync", fread["file"]["content"])
            self.assertEqual(fread["file"]["kind"], "markdown")

            # Traversal rejected
            bad_qs = urllib.parse.urlencode({"path": "../rooms.json"})
            st, bad_read = _req(self.base, self.tok, "GET", f"/api/talk/threads/th_commons_lounge/files?{bad_qs}")
            self.assertIn(st, (400, 403), bad_read)
        finally:
            unsub()

    def test_dm_bridge_attachments_workspace_inheritance_proactive_mirror_and_pokes(self) -> None:
        st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": "xiaoman", "display_name": "小满"})
        self.assertIn(st, (200, 201), res)

        service = self.srv.background["agent"]
        life = service.life("xiaoman")
        life.model_ready_fn = lambda _chat=None: True
        life._model_ready_takes_chat = True

        # Configure workspace/place metadata on `main`.
        life.chats.update(MAIN, place="folder-project", isolation="shared", mode="auto")

        recorded_calls: list[dict] = []

        def _stub_say(chat, text, **kwargs):
            recorded_calls.append({"chat": chat, "text": text, "kwargs": dict(kwargs)})
            return {"answer": f"回复: {text.splitlines()[-1]}"}

        life.say = _stub_say

        # Create DM thread
        st, dm = _req(self.base, self.tok, "POST", "/api/talk/dm", {"peer_id": "xiaoman"})
        self.assertEqual(st, 200, dm)
        dm_tid = dm["thread"]["thread_id"]

        # 1. Upload attachment & send DM -> TalkReplyBridge passes actual file path in `files=...`
        #    and `talk_<dm_tid>` inherits `main`'s place/workspace metadata.
        st, att = _req(
            self.base,
            self.tok,
            "POST",
            "/api/app/attachments",
            {
                "data_b64": base64.b64encode(VALID_PNG).decode("ascii"),
                "filename": "design_shot.png",
                "mime": "image/png",
                "scope_kind": "thread",
                "scope_id": dm_tid,
            },
        )
        self.assertEqual(st, 201, att)

        st, sent = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/send",
            {
                "thread_id": dm_tid,
                "kind": "text",
                "text": "帮我看看这张图",
                "attachments": [att],
            },
        )
        self.assertEqual(st, 201, sent)

        got_call = self._wait_until(lambda: recorded_calls[0] if len(recorded_calls) >= 1 else None)
        self.assertIsNotNone(got_call)
        passed_files = got_call["kwargs"].get("files") or []
        self.assertEqual(len(passed_files), 1, got_call)
        self.assertTrue(Path(passed_files[0]).is_file(), passed_files)

        # Verify `talk_<dm_tid>` inherited `main`'s place/workspace metadata!
        dm_cid = talk_chat_id(dm_tid)
        talk_meta = life.chats.meta(dm_cid)
        self.assertEqual(talk_meta.get("place"), "folder-project", talk_meta)
        self.assertEqual(talk_meta.get("isolation"), "shared", talk_meta)
        self.assertEqual(talk_meta.get("mode"), "auto", talk_meta)

        # Wait for partner reply to land in Talk
        msgs = self._wait_until(
            lambda: (
                d.get("items")
                if (d := _req(self.base, self.tok, "GET", f"/api/talk/threads/{dm_tid}/messages")[1])
                and len(d.get("items") or []) >= 2
                else None
            )
        )
        self.assertIsNotNone(msgs)

        # Mark read before proactive sends so we can verify unread count increments accurately.
        st, _ = _req(self.base, self.tok, "POST", "/api/talk/read", {"thread_id": dm_tid})
        self.assertEqual(st, 200)

        # 2. Proactive agent DM send + morning summary mirror into `talk_messages` in order with unread!
        pro_res = life.send_message(MAIN, {"text": "主动消息：任务已经完成！"})
        self.assertTrue(pro_res.get("ok"), pro_res)
        life.calendar.record_summary()

        st, msgs_after_pro = _req(self.base, self.tok, "GET", f"/api/talk/threads/{dm_tid}/messages")
        self.assertEqual(st, 200, msgs_after_pro)
        items_pro = msgs_after_pro["items"]
        # Last two messages are the proactive send and the morning summary, ordered AFTER earlier talk_messages!
        self.assertEqual(items_pro[-2]["text"], "主动消息：任务已经完成！")
        self.assertEqual(items_pro[-2]["sender_id"], "xiaoman")
        self.assertGreater(items_pro[-2]["msg_seq"], items_pro[1]["msg_seq"])
        self.assertIn("Since ", items_pro[-1]["text"])
        self.assertGreater(items_pro[-1]["msg_seq"], items_pro[-2]["msg_seq"])
        # Zero duplication of proactive send from legacy chats.db!
        self.assertEqual(sum(1 for m in items_pro if m["text"] == "主动消息：任务已经完成！"), 1)

        # Unread count for owner incremented by 2
        st, dm_list = _req(self.base, self.tok, "GET", "/api/talk/threads?type=dm")
        self.assertEqual(st, 200, dm_list)
        xm_dm = next(t for t in dm_list["items"] if t["thread_id"] == dm_tid)
        self.assertEqual(xm_dm["unread"], 2)

        # 3. `wake_peer` (`talk.peer.nudged`) and `pat` (`talk.peer.patted`) wake the partner!
        before_n = len(recorded_calls)
        st, nudge_res = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/thread_act",
            {"thread_id": dm_tid, "action": "wake_peer", "char_id": "xiaoman"},
        )
        self.assertEqual(st, 200, nudge_res)
        got_nudge = self._wait_until(lambda: recorded_calls[before_n] if len(recorded_calls) > before_n else None)
        self.assertIsNotNone(got_nudge)
        self.assertIn("nudged you", got_nudge["text"])

        before_pat = len(recorded_calls)
        st, pat_res = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/thread_act",
            {"thread_id": dm_tid, "action": "pat", "char_id": "xiaoman"},
        )
        self.assertEqual(st, 200, pat_res)
        got_pat = self._wait_until(lambda: recorded_calls[before_pat] if len(recorded_calls) > before_pat else None)
        self.assertIsNotNone(got_pat)
        self.assertIn("patted you", got_pat["text"])

        # 4. Verify `Life._resolve_say_files` accepts resolved paths when `allow_internal=True`
        #    and rejects arbitrary paths when `allow_internal=False`.
        resolved_internal = life._resolve_say_files(dm_cid, [passed_files[0]], allow_internal=True)
        self.assertEqual(len(resolved_internal), 1)
        self.assertEqual(Path(resolved_internal[0]["path"]).resolve(), Path(passed_files[0]).resolve())
        with self.assertRaises(Exception):
            life._resolve_say_files(dm_cid, [passed_files[0]], allow_internal=False)

        # 5. Verify a group chat does NOT inherit `main`'s private workspace/place.
        st, grp = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/create_group",
            {"title": "非私密群", "members": ["xiaoman"]},
        )
        self.assertEqual(st, 201, grp)
        grp_tid = grp["thread"]["thread_id"]
        before_grp = len(recorded_calls)
        st, _ = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/send",
            {"thread_id": grp_tid, "kind": "text", "text": "群里打个招呼"},
        )
        self.assertEqual(st, 201)
        got_grp = self._wait_until(lambda: recorded_calls[before_grp] if len(recorded_calls) > before_grp else None)
        self.assertIsNotNone(got_grp)
        grp_meta = life.chats.meta(talk_chat_id(grp_tid))
        self.assertIsNone(grp_meta.get("place"), grp_meta)

    def test_talk_bridge_prompt_tags_are_neutral_english(self):
        from harness_agent.runtime.talk_bridge import TalkReplyBridge

        prompt = TalkReplyBridge._build_prompt({
            "thread_id": "th_grp_1",
            "thread_type": "group",
            "title": "Design",
            "sender_name": "Alice",
            "text": "",
            "kind": "sticker",
            "sticker_id": "",
            "attachments": [],
            "recent_context": ["Bob: hi"],
            "reply_snippet": "",
        })
        self.assertIn('[Group "Design" recent messages]', prompt)
        self.assertIn('[Group "Design" · Alice]', prompt)
        self.assertIn("[Sent a sticker]", prompt)

        att_prompt = TalkReplyBridge._build_prompt({
            "thread_id": "th_dm_1",
            "thread_type": "dm",
            "title": "",
            "sender_name": "Alice",
            "text": "",
            "kind": "text",
            "sticker_id": "",
            "attachments": [{"filename": "report.pdf"}],
            "recent_context": [],
            "reply_snippet": "",
        })
        self.assertEqual(att_prompt, "[Sent attachment: report.pdf]")


if __name__ == "__main__":
    unittest.main()
