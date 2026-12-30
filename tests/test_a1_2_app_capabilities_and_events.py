"""A1.2 Contract & Persistence Tests: Unified 8 App Capabilities, Persistence,
Legacy `sessions/chats.db` Compatibility, SSE Event Stream, and Zero Agent Coupling.

Runs against real `HostServer` instances on ephemeral ports with isolated temporary
data directories (never touches port 8781 or user home directories).
"""

from __future__ import annotations

import ast
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any
import unittest
import urllib.error
import urllib.request

import helpers  # noqa: F401

from harness.host.http import Server as HostServer


# Minimal valid 1x1 PNG (67 bytes).
VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any, dict[str, str]]:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if headers:
        hdrs.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if "application/json" in ct else raw
            return int(resp.status), parsed, dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed, dict(exc.headers.items())


def _http_bytes(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    data: bytes | None = None,
    content_type: str = "application/octet-stream",
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any, dict[str, str]]:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if data is not None:
        hdrs["Content-Type"] = content_type
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if "application/json" in ct else raw
            return int(resp.status), parsed, dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed, dict(exc.headers.items())


class A12AppCapabilitiesAndEventsTests(unittest.TestCase):
    """End-to-end verification of A1.2 across all 11 acceptance groups (T1–T11)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.server: HostServer | None = None
        self._thread: threading.Thread | None = None
        self._start_server()

    def tearDown(self) -> None:
        self._stop_server()
        self._tmp.cleanup()

    def _start_server(self) -> None:
        self.server = HostServer(("127.0.0.1", 0), self.root)
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.host_port = port
        self.admin_token = self.server.token
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _stop_server(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _restart_server(self) -> None:
        self._stop_server()
        self._start_server()

    def _create_participant(self, pid: str, name: str, *, permissions: list[str] | None = None) -> str:
        body: dict[str, Any] = {"participant_id": pid, "display_name": name}
        if permissions is not None:
            body["permissions"] = permissions
        st, res, _ = _http_json(self.base_url, "POST", "/api/participants", token=self.admin_token, body=body)
        self.assertEqual(st, 201, res)
        st, tok_res, _ = _http_json(
            self.base_url, "POST", f"/api/participants/{pid}/tokens", token=self.admin_token, body={"label": "test"}
        )
        self.assertEqual(st, 201, tok_res)
        return str(tok_res["token"])

    # ── T1: Chat & Group Chat full lifecycle + restart persistence ──

    def test_t1_talk_dm_and_group_full_lifecycle_and_restart_persistence(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")
        tok_c = self._create_participant("p_carol", "Carol")

        # 1. Idempotent DM creation between two arbitrary non-owner participants (zero "owner"/"main" special-casing)
        st, dm1, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_bob"})
        self.assertEqual(st, 200, dm1)
        st, dm2, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_b, body={"peer_id": "p_alice"})
        self.assertEqual(st, 200, dm2)
        tid = dm1["thread"]["thread_id"]
        self.assertEqual(tid, dm2["thread"]["thread_id"])
        self.assertEqual(dm1["thread"]["thread_type"], "dm")

        # 2. Send all 5 message kinds + wake_sleeping urgent delivery
        sent_ids: list[str] = []
        payloads = [
            {"thread_id": tid, "kind": "text", "text": "hello bob https://example.org/spec"},
            {"thread_id": tid, "kind": "sticker", "sticker_id": "wave_01"},
            {"thread_id": tid, "kind": "image", "text": "diagram", "attachments": [{"url": "/a.png", "mime": "image/png", "file_name": "a.png"}]},
            {"thread_id": tid, "kind": "file", "text": "contract", "attachments": [{"url": "/c.md", "mime": "text/markdown", "file_name": "contract.md"}]},
            {"thread_id": tid, "kind": "task_ref", "text": "check task", "task_ref": {"task_id": "tsk_1", "label": "Spec"}, "wake_sleeping": True},
        ]
        for p in payloads:
            st, res, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body=p)
            self.assertEqual(st, 201, res)
            sent_ids.append(res["message"]["msg_id"])
        self.assertEqual(res["message"]["delivery_priority"], "urgent")

        # 3. msg_act: react (toggle on/off/on), recall (preserves subsequent messages + returns recalled_text), delete, forward
        st, r1, _ = _http_json(self.base_url, "POST", "/api/talk/msg_act", token=tok_b, body={"thread_id": tid, "msg_id": sent_ids[0], "action": "react", "emoji": "👍"})
        self.assertEqual(st, 200, r1)
        self.assertTrue(r1["active"])
        self.assertIn("p_bob", r1["reactions"]["👍"])

        # Bob cannot recall Alice's message -> 403
        st, deny_rec, _ = _http_json(self.base_url, "POST", "/api/talk/msg_act", token=tok_b, body={"thread_id": tid, "msg_id": sent_ids[0], "action": "recall"})
        self.assertEqual(st, 403, deny_rec)

        # Alice recalls sent_ids[0]: returns recalled_text and preserves sent_ids[1..4]!
        st, rec, _ = _http_json(self.base_url, "POST", "/api/talk/msg_act", token=tok_a, body={"thread_id": tid, "msg_id": sent_ids[0], "action": "recall"})
        self.assertEqual(st, 200, rec)
        self.assertEqual(rec["recalled_text"], "hello bob https://example.org/spec")

        st, msgs_res, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{tid}/messages", token=tok_b)
        self.assertEqual(st, 200, msgs_res)
        self.assertEqual(len(msgs_res["items"]), 5)
        self.assertTrue(msgs_res["items"][0]["recalled"])
        self.assertEqual(msgs_res["items"][1]["sticker_id"], "wave_01")

        # Bob deletes sent_ids[1] for his own view without erasing Alice's view or subsequent msgs
        st, dres, _ = _http_json(self.base_url, "POST", "/api/talk/msg_act", token=tok_b, body={"thread_id": tid, "msg_id": sent_ids[1], "action": "delete"})
        self.assertEqual(st, 200, dres)
        st, bob_msgs, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{tid}/messages", token=tok_b)
        self.assertNotIn(sent_ids[1], [m["msg_id"] for m in bob_msgs["items"]])
        st, alice_msgs, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{tid}/messages", token=tok_a)
        self.assertIn(sent_ids[1], [m["msg_id"] for m in alice_msgs["items"]])

        # 4. thread_act: pin, mute, hide -> new message auto-unhides, pat, wake_peer, read, search
        st, _p, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_b, body={"thread_id": tid, "action": "pin"})
        self.assertEqual(st, 200)
        st, _m, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_b, body={"thread_id": tid, "action": "mute"})
        self.assertEqual(st, 200)
        st, _h, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_b, body={"thread_id": tid, "action": "hide"})
        self.assertEqual(st, 200)
        st, hidden_list, _ = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_b)
        self.assertNotIn(tid, [t["thread_id"] for t in hidden_list["items"]])

        # New message auto-unhides thread for Bob
        st, msg_unhide, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": tid, "kind": "text", "text": "pinging you back"})
        self.assertEqual(st, 201, msg_unhide)
        st, visible_list, _ = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_b)
        found_t = next(t for t in visible_list["items"] if t["thread_id"] == tid)
        self.assertTrue(found_t["pinned"])
        self.assertTrue(found_t["muted"])
        self.assertFalse(found_t["hidden"])

        # Pat & wake_peer
        st, pat_res, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_a, body={"thread_id": tid, "action": "pat", "char_id": "p_bob"})
        self.assertEqual(st, 200, pat_res)
        st, wake_res, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_a, body={"thread_id": tid, "action": "wake_peer", "char_id": "p_bob"})
        self.assertEqual(st, 200, wake_res)

        # Read & Search
        st, read_res, _ = _http_json(self.base_url, "POST", "/api/talk/read", token=tok_b, body={"thread_id": tid})
        self.assertEqual(st, 200, read_res)
        st, srch, _ = _http_json(self.base_url, "GET", f"/api/talk/search?thread_id={tid}&q=pinging", token=tok_b)
        self.assertEqual(st, 200, srch)
        self.assertEqual(len(srch["items"]), 1)
        self.assertEqual(srch["items"][0]["msg_id"], msg_unhide["message"]["msg_id"])

        # 5. Group chat: create_group, rename_group (ACL), join_group, forward into group, leave_group
        st, grp_res, _ = _http_json(self.base_url, "POST", "/api/talk/create_group", token=tok_a, body={"title": "Lab", "members": ["p_bob"]})
        self.assertEqual(st, 201, grp_res)
        gid = grp_res["thread"]["thread_id"]

        # Bob is not group manager -> rename_group returns 403
        st, deny_ren, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_b, body={"thread_id": gid, "action": "rename_group", "title": "Hack"})
        self.assertEqual(st, 403, deny_ren)

        # Alice (creator/manager) renames group -> 200
        st, ok_ren, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_a, body={"thread_id": gid, "action": "rename_group", "title": "Lab v2"})
        self.assertEqual(st, 200, ok_ren)
        self.assertEqual(ok_ren["thread"]["title"], "Lab v2")

        # Forward from DM into group
        st, fwd, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/msg_act",
            token=tok_a,
            body={"thread_id": tid, "msg_id": msg_unhide["message"]["msg_id"], "action": "forward", "target_thread_ids": [gid], "note": "FYI"},
        )
        self.assertEqual(st, 200, fwd)
        self.assertEqual(len(fwd["forwarded"]), 2)

        # Carol joins & leaves group
        st, jres, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_c, body={"thread_id": gid, "action": "join_group"})
        self.assertEqual(st, 200, jres)
        self.assertIn("p_carol", jres["thread"]["members"])
        st, lres, _ = _http_json(self.base_url, "POST", "/api/talk/thread_act", token=tok_c, body={"thread_id": gid, "action": "leave_group"})
        self.assertEqual(st, 200, lres)

        # 6. Restart server -> verify full state readback!
        self._restart_server()
        st, after_list, _ = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_b)
        self.assertEqual(st, 200, after_list)
        after_dm = next(t for t in after_list["items"] if t["thread_id"] == tid)
        self.assertTrue(after_dm["pinned"])
        self.assertTrue(after_dm["muted"])
        self.assertEqual(after_dm["unread"], 0)
        after_grp = next(t for t in after_list["items"] if t["thread_id"] == gid)
        self.assertEqual(after_grp["title"], "Lab v2")
        self.assertNotIn("p_carol", after_grp["members"])

    # ── T2: Legacy `sessions/chats.db` reading, search & continuation ──

    def test_t2_legacy_chats_db_read_search_continue_and_restart(self) -> None:
        mika_sessions = self.root / "agents" / "mika" / "sessions"
        mika_sessions.mkdir(parents=True)
        # Write a state.json that must NEVER leak into App talk messages.
        (mika_sessions / "main").mkdir(parents=True)
        (mika_sessions / "main" / "state.json").write_text(
            json.dumps({"secret_system_prompt": "INTERNAL_STATE_NEVER_LEAK"}), encoding="utf-8"
        )
        db_path = mika_sessions / "chats.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE records (chat TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, "
            "time REAL, payload TEXT NOT NULL, PRIMARY KEY (chat, seq))"
        )
        t0 = 1700000000.0
        rows = [
            ("main", 1, "user", t0 + 1, json.dumps({"text": "legacy hello from before upgrade"})),
            ("main", 2, "model_request", t0 + 2, json.dumps({"messages": [{"role": "system", "content": "QUIET_INTERNAL_PROMPT"}]})),
            ("main", 3, "task_step", t0 + 3, json.dumps({"code": "QUIET_TASK_STEP"})),
            ("main", 4, "reply", t0 + 4, json.dumps({"text": "legacy reply from mika"})),
            ("main", 5, "compacted", t0 + 5, json.dumps({"summary": "QUIET_COMPACTED"})),
            ("main", 6, "reaction", t0 + 6, json.dumps({"target_seq": 4, "reaction": "❤️", "sender": "owner", "active": True})),
            ("__maintenance__", 1, "user", t0 + 7, json.dumps({"text": "MAINTENANCE_INTERNAL"})),
        ]
        conn.executemany("INSERT INTO records VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
        conn.close()

        # 1. Listing threads discovers legacy mika main chat as single DM
        st, listed, _ = _http_json(self.base_url, "GET", "/api/talk/threads", token=self.admin_token)
        self.assertEqual(st, 200, listed)
        mika_threads = [t for t in listed["items"] if t.get("legacy_partner_id") == "mika"]
        self.assertEqual(len(mika_threads), 1)
        legacy_tid = mika_threads[0]["thread_id"]

        # POST /api/talk/dm {peer_id: "mika"} returns the EXACT same thread (no duplicate DM!)
        st, dm_res, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=self.admin_token, body={"peer_id": "mika"})
        self.assertEqual(st, 200, dm_res)
        self.assertEqual(dm_res["thread"]["thread_id"], legacy_tid)

        # 2. Messages contain only user-facing records (no QUIET rows, no state.json), with folded reaction
        st, msgs, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{legacy_tid}/messages", token=self.admin_token)
        self.assertEqual(st, 200, msgs)
        texts = [m["text"] for m in msgs["items"]]
        self.assertEqual(texts, ["legacy hello from before upgrade", "legacy reply from mika"])
        blob = json.dumps(msgs)
        for forbidden in ("QUIET_INTERNAL_PROMPT", "QUIET_TASK_STEP", "QUIET_COMPACTED", "INTERNAL_STATE_NEVER_LEAK", "MAINTENANCE_INTERNAL"):
            self.assertNotIn(forbidden, blob)
        self.assertIn("owner", msgs["items"][1]["reactions"].get("❤️", []))

        # 3. Search finds legacy message
        st, srch, _ = _http_json(self.base_url, "GET", f"/api/talk/search?thread_id={legacy_tid}&q=before+upgrade", token=self.admin_token)
        self.assertEqual(st, 200, srch)
        self.assertEqual(len(srch["items"]), 1)
        self.assertIn("before upgrade", srch["items"][0]["text"])

        # 4. Continue conversation with new message + restart -> both old & new messages read back in order!
        st, cont, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/send",
            token=self.admin_token,
            body={"thread_id": legacy_tid, "kind": "text", "text": "continued after v2 migration"},
        )
        self.assertEqual(st, 201, cont)
        self._restart_server()
        st, after_msgs, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{legacy_tid}/messages", token=self.admin_token)
        self.assertEqual(st, 200, after_msgs)
        self.assertEqual(
            [m["text"] for m in after_msgs["items"]],
            ["legacy hello from before upgrade", "legacy reply from mika", "continued after v2 migration"],
        )

    # ── T3: Moments full lifecycle (media validation, location, watermarks, interactions) ──

    def test_t3_moments_full_lifecycle_media_location_watermarks(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # 1. Media upload validation: valid PNG -> 201, fake bytes -> 400, > 4 MB -> 400
        st, ok_media, _ = _http_bytes(self.base_url, "POST", "/api/moments/media", token=tok_a, data=VALID_PNG, content_type="image/png")
        self.assertEqual(st, 201, ok_media)
        media_url = ok_media["url"]
        st, got_blob, _ = _http_bytes(self.base_url, "GET", media_url, token=tok_b)
        self.assertEqual(st, 200)
        self.assertEqual(got_blob, VALID_PNG)

        st, bad_fmt, _ = _http_bytes(self.base_url, "POST", "/api/moments/media", token=tok_a, data=b"<html>not an image</html>", content_type="image/png")
        self.assertEqual(st, 400, bad_fmt)

        too_big = VALID_PNG + (b"\x00" * (4 * 1024 * 1024 + 10))
        st, bad_size, _ = _http_bytes(self.base_url, "POST", "/api/moments/media", token=tok_a, data=too_big, content_type="image/png")
        self.assertEqual(st, 400, bad_size)

        # 2. Publish with location + image_url
        st, pub, _ = _http_json(
            self.base_url,
            "POST",
            "/api/moments/publish",
            token=tok_a,
            body={"text": "Evening walk", "location": "Kyoto · Kamogawa", "image_url": media_url, "image_kind": "image"},
        )
        self.assertEqual(st, 201, pub)
        mid = pub["moment"]["moment_id"]
        self.assertEqual(pub["moment"]["location"], "Kyoto · Kamogawa")

        # 3. Bob likes & comments; Alice gets unread interactions
        st, like_res, _ = _http_json(self.base_url, "POST", "/api/moments/like", token=tok_b, body={"moment_id": mid})
        self.assertEqual(st, 200, like_res)
        self.assertTrue(like_res["liked"])
        st, com_res, _ = _http_json(self.base_url, "POST", "/api/moments/comment", token=tok_b, body={"moment_id": mid, "text": "Great view!"})
        self.assertEqual(st, 201, com_res)
        cid = com_res["comment"]["comment_id"]

        # Bob cannot delete Alice's moment -> 403
        st, deny_del, _ = _http_json(self.base_url, "POST", "/api/moments/delete", token=tok_b, body={"moment_id": mid})
        self.assertEqual(st, 403, deny_del)

        # Watermark by author & interactions read
        st, wm_res, _ = _http_json(self.base_url, "POST", "/api/moments/read", token=tok_b, body={"author_id": "p_alice", "last_moment_id": mid})
        self.assertEqual(st, 200, wm_res)
        self.assertEqual(wm_res["read_watermark_by_author"]["p_alice"], mid)

        st, feed_a, _ = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_a)
        self.assertGreaterEqual(feed_a["unread_interaction_count"], 2)
        st, clr_inter, _ = _http_json(self.base_url, "POST", "/api/moments/read", token=tok_a, body={"interactions": True})
        self.assertEqual(st, 200, clr_inter)
        self.assertEqual(clr_inter["unread_interaction_count"], 0)

        # 4. Restart server -> verify persistence of moment, location, watermarks, comments
        self._restart_server()
        st, feed_b, _ = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_b)
        self.assertEqual(st, 200, feed_b)
        self.assertEqual(feed_b["read_watermark_by_author"]["p_alice"], mid)
        post = next(m for m in feed_b["items"] if m["moment_id"] == mid)
        self.assertEqual(post["location"], "Kyoto · Kamogawa")
        self.assertEqual(len(post["comments"]), 1)

        # Bob deletes own comment, Alice deletes own moment
        st, dc, _ = _http_json(self.base_url, "POST", "/api/moments/delete_comment", token=tok_b, body={"moment_id": mid, "comment_id": cid})
        self.assertEqual(st, 200, dc)
        st, dm, _ = _http_json(self.base_url, "POST", "/api/moments/delete", token=tok_a, body={"moment_id": mid})
        self.assertEqual(st, 200, dm)

    # ── T4: Calendar full lifecycle & cross-participant permission isolation ──

    def test_t4_calendar_crud_recurrence_permissions_and_restart(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        base_ts = 1767225600.0  # 2026-01-01 00:00:00 UTC
        st, created, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=tok_a,
            body={"title": "Daily Standup", "start": base_ts, "end": base_ts + 1800, "rrule": "FREQ=DAILY", "notes": "sync"},
        )
        self.assertEqual(st, 201, created)
        eid = created["event"]["event_id"]

        # Recurring expansion over 3 days yields 3 occurrences
        st, expanded, _ = _http_json(
            self.base_url,
            "GET",
            f"/api/calendar/events?scope=self&from={base_ts}&to={base_ts + 2.5 * 86400}",
            token=tok_a,
        )
        self.assertEqual(st, 200, expanded)
        self.assertEqual(len(expanded["items"]), 3)

        # Unauthorized B cannot read scope=all or participant:p_alice -> 403
        st, deny_all, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=all", token=tok_b)
        self.assertEqual(st, 403, deny_all)
        st, deny_a, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=participant:p_alice", token=tok_b)
        self.assertEqual(st, 403, deny_a)

        # Grant B calendar.all.read -> can read, still cannot modify -> 403
        st, _, _ = _http_json(self.base_url, "PATCH", "/api/participants/p_bob/permissions", token=self.admin_token, body={"grant": ["calendar.all.read"]})
        self.assertEqual(st, 200)
        st, ok_all, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=all", token=tok_b)
        self.assertEqual(st, 200, ok_all)
        self.assertTrue(any(e["event_id"] == eid for e in ok_all["items"]))
        st, deny_mod, _ = _http_json(self.base_url, "PATCH", f"/api/calendar/events/{eid}", token=tok_b, body={"title": "Hijack"})
        self.assertEqual(st, 403, deny_mod)

        # Grant B calendar.all.write -> can modify A's event
        st, _, _ = _http_json(self.base_url, "PATCH", "/api/participants/p_bob/permissions", token=self.admin_token, body={"grant": ["calendar.all.write"]})
        self.assertEqual(st, 200)
        st, ok_mod, _ = _http_json(self.base_url, "PATCH", f"/api/calendar/events/{eid}", token=tok_b, body={"title": "Daily Standup v2"})
        self.assertEqual(st, 200, ok_mod)
        self.assertEqual(ok_mod["event"]["title"], "Daily Standup v2")

        # Soft delete + restore + restart persistence
        st, del_r, _ = _http_json(self.base_url, "DELETE", f"/api/calendar/events/{eid}", token=tok_a)
        self.assertEqual(st, 200, del_r)
        st, empty_a, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=self", token=tok_a)
        self.assertEqual(empty_a["items"], [])
        st, rest_r, _ = _http_json(self.base_url, "POST", f"/api/calendar/events/{eid}/restore", token=tok_a, body={})
        self.assertEqual(st, 200, rest_r)

        self._restart_server()
        st, after_a, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=self", token=tok_a)
        self.assertEqual(st, 200, after_a)
        self.assertEqual(after_a["items"][0]["title"], "Daily Standup v2")

    # ── T5: Browser & Subscriptions (with SSRF guard) ──

    def test_t5_browser_pages_subscriptions_and_ssrf_guard(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # 1. Default real fetcher blocks SSRF targets (loopback, private IP, file://)
        for bad_url in ("http://127.0.0.1:80/secret", "http://localhost/admin", "http://10.0.0.1/", "file:///etc/passwd"):
            st, res, _ = _http_json(self.base_url, "POST", "/api/browser/open", token=tok_a, body={"url": bad_url})
            self.assertEqual(st, 400, (bad_url, res))

        # 2. Inject deterministic local fetcher for open/read/search/RSS subscription delta
        rss_version = {"v": 1}

        def _fake_fetch(url: str) -> dict[str, Any]:
            if url.endswith("/rss.xml"):
                items_xml = "<item><title>Release 1</title><link>https://news.example/1</link><guid>g1</guid></item>"
                if rss_version["v"] >= 2:
                    items_xml += "<item><title>Release 2</title><link>https://news.example/2</link><guid>g2</guid></item>"
                xml = f"<rss version='2.0'><channel><title>Dev Feed</title>{items_xml}</channel></rss>"
                return {"url": url, "final_url": url, "mime": "application/rss+xml", "charset": "utf-8", "body": xml.encode("utf-8")}
            html = "<html><head><title>Spec Doc</title></head><body><h1>Hello</h1><p>Unified contract body</p><a href='/next'>Next</a></body></html>"
            return {"url": url, "final_url": url, "mime": "text/html", "charset": "utf-8", "body": html.encode("utf-8")}

        assert self.server is not None
        self.server.platform.browser.set_fetcher(_fake_fetch)

        st, opened, _ = _http_json(self.base_url, "POST", "/api/browser/open", token=tok_a, body={"url": "https://docs.example/spec"})
        self.assertEqual(st, 201, opened)
        pg_id = opened["page"]["page_id"]
        self.assertEqual(opened["page"]["title"], "Spec Doc")

        st, read_txt, _ = _http_json(self.base_url, "GET", f"/api/browser/pages/{pg_id}?format=text", token=tok_a)
        self.assertEqual(st, 200, read_txt)
        self.assertIn("Unified contract body", read_txt["text"])

        st, read_links, _ = _http_json(self.base_url, "GET", f"/api/browser/pages/{pg_id}?format=links", token=tok_a)
        self.assertEqual(st, 200, read_links)
        self.assertEqual(read_links["links"][0]["href"], "https://docs.example/next")

        # Bob cannot read Alice's browser page -> 403
        st, deny_pg, _ = _http_json(self.base_url, "GET", f"/api/browser/pages/{pg_id}", token=tok_b)
        self.assertEqual(st, 403, deny_pg)

        # Web search finds opened page content
        st, srch, _ = _http_json(self.base_url, "POST", "/api/browser/search", token=tok_a, body={"query": "Unified contract"})
        self.assertEqual(st, 200, srch)
        self.assertGreaterEqual(len(srch["results"]), 1)

        # RSS subscription + poll delta emits `browser.subscription.updated`
        st, sub_res, _ = _http_json(self.base_url, "POST", "/api/browser/subscriptions", token=tok_a, body={"url": "https://news.example/rss.xml"})
        self.assertEqual(st, 201, sub_res)
        sub_id = sub_res["subscription"]["sub_id"]
        self.assertEqual(sub_res["subscription"]["title"], "Dev Feed")

        ev_before = self.server.platform.events.latest_seq()
        rss_version["v"] = 2
        st, polled, _ = _http_json(self.base_url, "POST", f"/api/browser/subscriptions/{sub_id}/poll", token=tok_a, body={})
        self.assertEqual(st, 200, polled)
        self.assertEqual(len(polled["new_items"]), 1)
        self.assertEqual(polled["new_items"][0]["id"], "g2")

        st, evs, _ = _http_json(self.base_url, "GET", f"/api/events?after={ev_before}&topics=browser", token=tok_a)
        self.assertEqual(st, 200, evs)
        self.assertTrue(any(e["type"] == "browser.subscription.updated" for e in evs["events"]))

        # Restart persistence -> page & subscription remain persisted
        self._restart_server()
        st, pages_after, _ = _http_json(self.base_url, "GET", "/api/browser/pages", token=tok_a)
        self.assertTrue(any(p["page_id"] == pg_id for p in pages_after["items"]))
        st, subs_after, _ = _http_json(self.base_url, "GET", "/api/browser/subscriptions", token=tok_a)
        self.assertTrue(any(s["sub_id"] == sub_id for s in subs_after["items"]))

        # Close page & delete subscription
        st, _, _ = _http_json(self.base_url, "DELETE", f"/api/browser/pages/{pg_id}", token=tok_a)
        self.assertEqual(st, 200)
        st, _, _ = _http_json(self.base_url, "DELETE", f"/api/browser/subscriptions/{sub_id}", token=tok_a)
        self.assertEqual(st, 200)

    # ── T6: Terminal exec, failure persistence, ACL/approval gate, process-tree cancel ──

    def test_t6_terminal_exec_acl_approval_failure_and_cancel(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")

        # (a) Allowed command succeeds and captures stdout
        st, ok_exec, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_a,
            body={"command": [sys.executable, "-c", "print('hello-a12')"]},
        )
        self.assertEqual(st, 200, ok_exec)
        self.assertEqual(ok_exec["status"], "finished")
        self.assertEqual(ok_exec["exit_code"], 0)
        self.assertIn("hello-a12", ok_exec["stdout"])

        # (b) Failing command persists complete record for self-inspection across restart
        st, fail_exec, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_a,
            body={"command": [sys.executable, "-c", "import sys; sys.stderr.write('boom-err\\n'); sys.exit(7)"]},
        )
        self.assertEqual(st, 200, fail_exec)
        self.assertEqual(fail_exec["status"], "failed")
        self.assertEqual(fail_exec["exit_code"], 7)
        self.assertIn("boom-err", fail_exec["stderr"])
        fail_id = fail_exec["exec_id"]

        # (c) ACL require_approval -> 202 + apr_*; ACL deny -> 403
        st, _, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={"object_kind": "terminal", "object_id": "prod", "subject_id": "p_alice", "action": "exec", "effect": "require_approval"},
        )
        self.assertEqual(st, 200)
        st, apr_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_a,
            body={"workspace_id": "prod", "command": [sys.executable, "-c", "print('prod')"]},
        )
        self.assertEqual(st, 202, apr_res)
        self.assertTrue(str(apr_res["error"]["approval_id"]).startswith("apr_"))

        st, _, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={"object_kind": "terminal", "object_id": "locked", "subject_id": "p_alice", "action": "exec", "effect": "deny"},
        )
        self.assertEqual(st, 200)
        st, deny_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_a,
            body={"workspace_id": "locked", "command": [sys.executable, "-c", "print('no')"]},
        )
        self.assertEqual(st, 403, deny_res)

        # (d) Cancel long-running process cleanly terminates ProcessTree
        st, bg_exec, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_a,
            body={"command": [sys.executable, "-c", "import time; time.sleep(30)"], "wait": False},
        )
        self.assertEqual(st, 200, bg_exec)
        bg_id = bg_exec["exec_id"]
        st, cancelled, _ = _http_json(self.base_url, "POST", f"/api/terminal/exec/{bg_id}/cancel", token=tok_a, body={})
        self.assertEqual(st, 200, cancelled)
        self.assertEqual(cancelled["status"], "cancelled")

        # Restart persistence of terminal execution record
        self._restart_server()
        st, inspected, _ = _http_json(self.base_url, "GET", f"/api/terminal/exec/{fail_id}", token=tok_a)
        self.assertEqual(st, 200, inspected)
        self.assertEqual(inspected["status"], "failed")
        self.assertEqual(inspected["exit_code"], 7)

    # ── T7: Showcase & catalog materialization ──

    def test_t7_showcase_artifacts_comments_and_catalog_materialize(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # Publish artifact, comment, delete ownership check
        st, pub, _ = _http_json(
            self.base_url,
            "POST",
            "/api/showcase/items",
            token=tok_a,
            body={"title": "Fractal Explorer", "summary": "Interactive canvas", "content_type": "text/markdown", "body": "# Fractal", "tags": ["art"]},
        )
        self.assertEqual(st, 201, pub)
        iid = pub["item"]["item_id"]

        st, com, _ = _http_json(self.base_url, "POST", f"/api/showcase/items/{iid}/comments", token=tok_b, body={"text": "Nice work!"})
        self.assertEqual(st, 201, com)

        st, deny_del, _ = _http_json(self.base_url, "DELETE", f"/api/showcase/items/{iid}", token=tok_b)
        self.assertEqual(st, 403, deny_del)

        # Create catalog object with an installable entry
        st, cat, _ = _http_json(
            self.base_url,
            "POST",
            "/api/showcase/items",
            token=self.admin_token,
            body={
                "kind": "catalog",
                "title": "Extensions Catalog",
                "entries": [{"id": "mod_weather", "title": "Weather Widget", "summary": "Live weather", "body": "widget spec"}],
            },
        )
        self.assertEqual(st, 201, cat)

        # Open materialization succeeds for normal participant
        st, opened, _ = _http_json(self.base_url, "POST", "/api/showcase/catalog/mod_weather/materialize", token=tok_b, body={"action": "open"})
        self.assertEqual(st, 201, opened)
        self.assertEqual(opened["item"]["kind"], "artifact")
        self.assertEqual(opened["item"]["source_catalog_entry"], "mod_weather")

        # Install materialization without modules.manage -> 403
        st, deny_inst, _ = _http_json(self.base_url, "POST", "/api/showcase/catalog/mod_weather/materialize", token=tok_b, body={"action": "install"})
        self.assertEqual(st, 403, deny_inst)
        self.assertEqual(deny_inst["error"]["permission"], "modules.manage")

        # Grant modules.manage -> install materializes independent artifact!
        st, _, _ = _http_json(self.base_url, "PATCH", "/api/participants/p_bob/permissions", token=self.admin_token, body={"grant": ["modules.manage"]})
        self.assertEqual(st, 200)
        st, ok_inst, _ = _http_json(self.base_url, "POST", "/api/showcase/catalog/mod_weather/materialize", token=tok_b, body={"action": "install"})
        self.assertEqual(st, 201, ok_inst)
        self.assertEqual(ok_inst["item"]["kind"], "artifact")
        self.assertEqual(ok_inst["item"]["source_catalog_entry"], "mod_weather")

        # Restart persistence
        self._restart_server()
        st, detail, _ = _http_json(self.base_url, "GET", f"/api/showcase/items/{iid}", token=tok_b)
        self.assertEqual(st, 200, detail)
        self.assertEqual(len(detail["item"]["comments"]), 1)

        # Author deletes own artifact
        st, del_ok, _ = _http_json(self.base_url, "DELETE", f"/api/showcase/items/{iid}", token=tok_a)
        self.assertEqual(st, 200, del_ok)

    # ── T8: Tasks bulletin board, CAS claim conflict & zero-task independence ──

    def test_t8_tasks_board_cas_claim_and_zero_task_independence(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        st, created, _ = _http_json(
            self.base_url,
            "POST",
            "/api/tasks",
            token=tok_a,
            body={
                "title": "Summarize release notes",
                "description": "Check latest feed",
                "target_ref": {"capability": "browser", "url": "https://example.org/releases"},
                "condition": {"type": "manual"},
                "reward_spec": {"note": "thanks"},
            },
        )
        self.assertEqual(st, 201, created)
        tid = created["task"]["task_id"]
        self.assertEqual(created["task"]["status"], "open")

        # Alice claims -> 200; Bob claiming same task -> 409 Conflict
        st, c1, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid}/claim", token=tok_a, body={})
        self.assertEqual(st, 200, c1)
        self.assertEqual(c1["task"]["status"], "claimed")
        self.assertEqual(c1["task"]["assignee_id"], "p_alice")

        st, c2, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid}/claim", token=tok_b, body={})
        self.assertEqual(st, 409, c2)
        self.assertEqual(c2["error"]["code"], "conflict")

        # Bob cannot edit Alice's claimed task -> 403
        st, deny_upd, _ = _http_json(self.base_url, "PATCH", f"/api/tasks/{tid}", token=tok_b, body={"status": "completed"})
        self.assertEqual(st, 403, deny_upd)

        # Alice completes and restarts -> persisted; then deletes all tasks
        st, done_r, _ = _http_json(self.base_url, "PATCH", f"/api/tasks/{tid}", token=tok_a, body={"status": "completed", "result": {"summary": "done"}})
        self.assertEqual(st, 200, done_r)
        self._restart_server()
        st, fetched, _ = _http_json(self.base_url, "GET", f"/api/tasks/{tid}", token=tok_b)
        self.assertEqual(st, 200, fetched)
        self.assertEqual(fetched["task"]["status"], "completed")

        st, del_r, _ = _http_json(self.base_url, "DELETE", f"/api/tasks/{tid}", token=tok_a)
        self.assertEqual(st, 200, del_r)
        st, empty_tasks, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(empty_tasks["items"], [])

        # Zero tasks does not affect other capabilities or event stream
        st, mom, _ = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_a, body={"text": "still works without tasks"})
        self.assertEqual(st, 201, mom)

    # ── T9: SSE real-time push, Last-Event-ID resume, visibility isolation, /api/events compat ──

    def test_t9_sse_realtime_resume_visibility_and_events_compat(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")
        tok_c = self._create_participant("p_carol", "Carol")

        # Establish DM between Alice and Bob (Carol is NOT a member)
        st, dm, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_bob"})
        self.assertEqual(st, 200, dm)
        dm_tid = dm["thread"]["thread_id"]

        # Open live SSE connection as Bob
        conn = http.client.HTTPConnection("127.0.0.1", self.host_port, timeout=5.0)
        conn.request("GET", "/api/events/stream?after=0", headers={"Authorization": f"Bearer {tok_b}"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn("text/event-stream", resp.getheader("Content-Type") or "")

        received: list[dict[str, Any]] = []

        def _read_one_event(r):
            data_lines: list[str] = []
            while True:
                line = r.readline()
                if not line:
                    return None
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if text.startswith("data: "):
                    data_lines.append(text[6:])
                elif text == "" and data_lines:
                    return json.loads("\n".join(data_lines))

        def _reader():
            ev = _read_one_event(resp)
            if ev is not None:
                received.append(ev)

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        time.sleep(0.1)

        # Alice sends a DM to Bob -> Bob's live SSE receives it immediately
        st, m1, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": dm_tid, "kind": "text", "text": "live-sse-1"})
        self.assertEqual(st, 201, m1)
        t.join(timeout=4.0)
        conn.close()

        self.assertEqual(len(received), 1)
        ev1 = received[0]
        self.assertEqual(ev1["type"], "talk.message.created")
        self.assertEqual(ev1["capability"], "talk")
        self.assertEqual(ev1["actor_id"], "p_alice")
        self.assertEqual(ev1["target"]["id"], dm_tid)
        last_seq = int(ev1["seq"])

        # While Bob is disconnected, Alice sends 2 more messages
        _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": dm_tid, "kind": "text", "text": "offline-2"})
        _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": dm_tid, "kind": "text", "text": "offline-3"})

        # Bob reconnects with Last-Event-ID: last_seq -> gets exact 2 missed events (zero loss, zero duplicate)
        conn2 = http.client.HTTPConnection("127.0.0.1", self.host_port, timeout=5.0)
        conn2.request(
            "GET",
            "/api/events/stream",
            headers={"Authorization": f"Bearer {tok_b}", "Last-Event-ID": str(last_seq)},
        )
        resp2 = conn2.getresponse()
        self.assertEqual(resp2.status, 200)
        replayed = [_read_one_event(resp2), _read_one_event(resp2)]
        conn2.close()
        replayed_texts = [e["payload"].get("text") for e in replayed if e and e.get("type") == "talk.message.created"]
        self.assertEqual(replayed_texts, ["offline-2", "offline-3"])

        # Non-member Carol must NEVER see Alice<->Bob DM events via /api/events
        st, carol_evs, _ = _http_json(self.base_url, "GET", "/api/events?after=0&topics=talk", token=tok_c)
        self.assertEqual(st, 200, carol_evs)
        self.assertEqual([e for e in carol_evs["events"] if e["target"]["id"] == dm_tid], [])

        # Legacy GET /api/events?run=<missing> routes to legacy episode lookup (400), not App event bus
        st, run_evs, _ = _http_json(self.base_url, "GET", "/api/events?run=nonexistent-episode", token=self.admin_token)
        self.assertEqual(st, 400, run_evs)

    # ── T10: Idempotency-Key duplicate submission guard, unauthorized access, reconnect recovery ──

    def test_t10_idempotency_unauthorized_and_reconnect_recovery(self) -> None:
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")
        tok_c = self._create_participant("p_carol", "Carol")

        st, dm, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_bob"})
        tid = dm["thread"]["thread_id"]

        # Duplicate Idempotency-Key on talk/send, moments/publish, tasks -> written strictly once!
        st1, s1, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": tid, "kind": "text", "text": "once"}, headers={"Idempotency-Key": "k-msg-1"})
        st2, s2, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": tid, "kind": "text", "text": "once"}, headers={"Idempotency-Key": "k-msg-1"})
        self.assertEqual(st1, 201)
        self.assertEqual(st2, 201)
        self.assertEqual(s1["message"]["msg_id"], s2["message"]["msg_id"])
        st, msgs, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{tid}/messages", token=tok_a)
        self.assertEqual(len(msgs["items"]), 1)

        st1, m1, _ = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_a, body={"text": "once-mom"}, headers={"Idempotency-Key": "k-mom-1"})
        st2, m2, _ = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_a, body={"text": "once-mom"}, headers={"Idempotency-Key": "k-mom-1"})
        self.assertEqual(m1["moment"]["moment_id"], m2["moment"]["moment_id"])

        st1, t1, _ = _http_json(self.base_url, "POST", "/api/tasks", token=tok_a, body={"title": "once-task"}, headers={"Idempotency-Key": "k-tsk-1"})
        st2, t2, _ = _http_json(self.base_url, "POST", "/api/tasks", token=tok_a, body={"title": "once-task"}, headers={"Idempotency-Key": "k-tsk-1"})
        self.assertEqual(t1["task"]["task_id"], t2["task"]["task_id"])

        # Cross-participant unauthorized access -> 403
        st, deny_dm, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{tid}/messages", token=tok_c)
        self.assertEqual(st, 403, deny_dm)
        st, deny_send, _ = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_c, body={"thread_id": tid, "kind": "text", "text": "intrude"})
        self.assertEqual(st, 403, deny_send)

        # Disconnect / reconnect deterministic recovery via GET /api/events?after=
        st, poll1, _ = _http_json(self.base_url, "GET", "/api/events?after=0", token=tok_a)
        self.assertEqual(st, 200, poll1)
        cursor_seq = poll1["last_seq"]
        self._restart_server()
        st, _m3, _ = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_a, body={"text": "after-reconnect"})
        st, poll2, _ = _http_json(self.base_url, "GET", f"/api/events?after={cursor_seq}", token=tok_a)
        self.assertEqual(st, 200, poll2)
        self.assertTrue(any(e["type"] == "moments.post.created" and e["payload"].get("text") == "after-reconnect" for e in poll2["events"]))

    # ── T11: Zero reverse dependency AST guard + pure HostServer without packages/agent ──

    def test_t11_zero_agent_coupling_static_guard_and_agentless_host(self) -> None:
        app_pkg_root = helpers.ROOT / "packages" / "app"
        violations: list[str] = []
        for py_file in sorted(app_pkg_root.rglob("*.py")):
            if any(part in ("__pycache__", ".deps") for part in py_file.parts):
                continue
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            rel = py_file.relative_to(helpers.ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "harness_agent" or alias.name.startswith("harness_agent."):
                            violations.append(f"{rel}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "harness_agent" or node.module.startswith("harness_agent."):
                        violations.append(f"{rel}:{node.lineno}: from {node.module} import ...")
                elif isinstance(node, ast.FunctionDef) and node.name in ("_agent", "_life", "_find_life"):
                    violations.append(f"{rel}:{node.lineno}: forbidden helper def {node.name}")
                elif isinstance(node, ast.Subscript):
                    if isinstance(node.slice, ast.Constant) and node.slice.value == "agent":
                        if isinstance(node.value, ast.Attribute) and node.value.attr == "background":
                            violations.append(f"{rel}:{node.lineno}: background['agent'] access")
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                    if node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "agent":
                        src_seg = ast.get_source_segment(source, node) or ""
                        if "background" in src_seg:
                            violations.append(f"{rel}:{node.lineno}: background.get('agent') access")
        self.assertEqual(violations, [], "packages/app must have zero coupling to packages/agent:\n" + "\n".join(violations))

        # Verify pure HostServer (zero agent background service) runs partners + search + all 8 capabilities
        self.assertIsNone(getattr(self.server, "background", None))
        st, p_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/partners",
            token=self.admin_token,
            body={"partner_id": "linxi", "display_name": "Linxi", "persona_summary": "Research partner"},
        )
        self.assertEqual(st, 201, p_res)
        st, app_res, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/partners/linxi/appearance",
            token=self.admin_token,
            body={"appearance": {"preset": "cyan", "accessory": "glasses"}},
        )
        self.assertEqual(st, 200, app_res)
        st, srch, _ = _http_json(self.base_url, "GET", "/api/search?q=Linxi", token=self.admin_token)
        self.assertEqual(st, 200, srch)
        self.assertTrue(any(p["partner_id"] == "linxi" for p in srch["partners"]))


if __name__ == "__main__":
    unittest.main()
