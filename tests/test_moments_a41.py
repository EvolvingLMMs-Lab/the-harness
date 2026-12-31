"""A4.1 Backend Tests: Moments Watermarks, Reply-to-My-Comment Unread Interactions, and Media Readback.

Runs against an isolated `HostServer` on an ephemeral port with a temporary data directory.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
from typing import Any
import unittest
import urllib.error
import urllib.request

import helpers  # noqa: F401

from harness.host.http import Server as HostServer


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
) -> tuple[int, Any]:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            raw = resp.read()
            return int(resp.status), json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed


def _http_bytes(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    data: bytes | None = None,
    content_type: str = "application/octet-stream",
) -> tuple[int, Any]:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if data is not None:
        hdrs["Content-Type"] = content_type
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if "application/json" in ct else raw
            return int(resp.status), parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed


class MomentsA41Tests(unittest.TestCase):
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
        st, res = _http_json(self.base_url, "POST", "/api/participants", token=self.admin_token, body=body)
        self.assertEqual(st, 201, res)
        st, tok_res = _http_json(
            self.base_url, "POST", f"/api/participants/{pid}/tokens", token=self.admin_token, body={"label": "a41"}
        )
        self.assertEqual(st, 201, tok_res)
        return str(tok_res["token"])

    def test_author_watermarks_persist_and_new_post_reopens_unread(self) -> None:
        tok_owner = self._create_participant("usr_owner", "Owner")
        tok_linxi = self._create_participant("ag_linxi", "Linxi")
        tok_mika = self._create_participant("ag_mika", "Mika")

        st, p1 = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_linxi, body={"text": "Linxi 1"})
        self.assertEqual(st, 201, p1)
        m_linxi_1 = p1["moment"]["moment_id"]
        time.sleep(0.01)

        st, p2 = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_mika, body={"text": "Mika 1"})
        self.assertEqual(st, 201, p2)
        m_mika_1 = p2["moment"]["moment_id"]
        time.sleep(0.01)

        st, p3 = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_owner, body={"text": "Owner 1"})
        self.assertEqual(st, 201, p3)
        m_owner_1 = p3["moment"]["moment_id"]

        st, feed = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_owner)
        self.assertEqual(st, 200, feed)
        self.assertEqual([m["id"] for m in feed["moments"]], [m_owner_1, m_mika_1, m_linxi_1])
        self.assertEqual(feed["read_watermark_by_author"], {})

        # Advance watermark for Linxi and verify persistence across restart
        st, rd = _http_json(
            self.base_url,
            "POST",
            "/api/moments/read",
            token=tok_owner,
            body={"author_id": "ag_linxi", "last_moment_id": m_linxi_1},
        )
        self.assertEqual(st, 200, rd)
        self.assertEqual(rd["read_watermark_by_author"]["ag_linxi"], m_linxi_1)

        self._restart_server()
        st, feed_after = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_owner)
        self.assertEqual(st, 200, feed_after)
        self.assertEqual(feed_after["read_watermark_by_author"]["ag_linxi"], m_linxi_1)

        # Linxi publishes a newer post -> latest moment_id != watermark -> unread again
        time.sleep(0.01)
        st, p4 = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_linxi, body={"text": "Linxi 2"})
        self.assertEqual(st, 201, p4)
        m_linxi_2 = p4["moment"]["moment_id"]
        self.assertNotEqual(m_linxi_2, m_linxi_1)

        st, feed_new = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_owner)
        self.assertEqual(st, 200, feed_new)
        latest_linxi = next(m for m in feed_new["moments"] if m["author_id"] == "ag_linxi")
        self.assertEqual(latest_linxi["id"], m_linxi_2)
        self.assertNotEqual(feed_new["read_watermark_by_author"]["ag_linxi"], latest_linxi["id"])

    def test_unread_interactions_include_reply_to_my_comment_and_respect_filters_and_persistence(self) -> None:
        tok_owner = self._create_participant("usr_owner", "Owner")
        tok_linxi = self._create_participant("ag_linxi", "Linxi")
        tok_mika = self._create_participant("ag_mika", "Mika")

        # 1. Owner posts a moment -> Linxi likes and comments
        st, own_post = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_owner, body={"text": "My morning coffee"})
        self.assertEqual(st, 201, own_post)
        m_own = own_post["moment"]["moment_id"]

        st, lk = _http_json(self.base_url, "POST", "/api/moments/like", token=tok_linxi, body={"moment_id": m_own})
        self.assertEqual(st, 200, lk)
        st, c1 = _http_json(self.base_url, "POST", "/api/moments/comment", token=tok_linxi, body={"moment_id": m_own, "text": "Looks good"})
        self.assertEqual(st, 201, c1)

        # 2. Linxi posts a moment -> Owner comments -> Mika replies to Owner's comment!
        st, linxi_post = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_linxi, body={"text": "Linxi walk"})
        self.assertEqual(st, 201, linxi_post)
        m_linxi = linxi_post["moment"]["moment_id"]

        st, owner_comment = _http_json(
            self.base_url,
            "POST",
            "/api/moments/comment",
            token=tok_owner,
            body={"moment_id": m_linxi, "text": "Nice trail!"},
        )
        self.assertEqual(st, 201, owner_comment)
        cid_owner = owner_comment["comment"]["comment_id"]

        st, mika_reply = _http_json(
            self.base_url,
            "POST",
            "/api/moments/comment",
            token=tok_mika,
            body={"moment_id": m_linxi, "text": "Agreed, let us go next week", "reply_to": cid_owner},
        )
        self.assertEqual(st, 201, mika_reply)
        cid_mika_reply = mika_reply["comment"]["comment_id"]

        # Self-reply to own comment must NOT appear in unread_interactions
        st, self_reply = _http_json(
            self.base_url,
            "POST",
            "/api/moments/comment",
            token=tok_owner,
            body={"moment_id": m_linxi, "text": "Self note", "reply_to": cid_owner},
        )
        self.assertEqual(st, 201, self_reply)

        # Unrelated comment by Mika on Linxi's post (no reply_to owner) must NOT appear for owner
        st, unrelated = _http_json(
            self.base_url,
            "POST",
            "/api/moments/comment",
            token=tok_mika,
            body={"moment_id": m_linxi, "text": "Hi Linxi"},
        )
        self.assertEqual(st, 201, unrelated)

        # Deleted reply on a deleted moment must NOT leak via OR precedence
        st, del_post = _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_linxi, body={"text": "Temp post"})
        self.assertEqual(st, 201, del_post)
        m_del = del_post["moment"]["moment_id"]
        st, oc_del = _http_json(self.base_url, "POST", "/api/moments/comment", token=tok_owner, body={"moment_id": m_del, "text": "Temp c"})
        self.assertEqual(st, 201, oc_del)
        st, mr_del = _http_json(
            self.base_url,
            "POST",
            "/api/moments/comment",
            token=tok_mika,
            body={"moment_id": m_del, "text": "Should vanish when moment deleted", "reply_to": oc_del["comment"]["comment_id"]},
        )
        self.assertEqual(st, 201, mr_del)
        st, rm_post = _http_json(self.base_url, "POST", "/api/moments/delete", token=tok_linxi, body={"moment_id": m_del})
        self.assertEqual(st, 200, rm_post)

        # Check Owner's unread_interactions: exactly like(m_own), comment(m_own), and mika_reply(m_linxi)
        st, feed = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_owner)
        self.assertEqual(st, 200, feed)
        interactions = feed["unread_interactions"]
        self.assertEqual(len(interactions), 3, interactions)
        by_key = {(it["kind"], it["moment_id"], it["actor_id"], it.get("comment_id")) for it in interactions}
        self.assertIn(("like", m_own, "ag_linxi", None), by_key)
        self.assertIn(("comment", m_own, "ag_linxi", c1["comment"]["comment_id"]), by_key)
        self.assertIn(("comment", m_linxi, "ag_mika", cid_mika_reply), by_key)

        # Mark interactions read -> clears and persists across restart
        st, clr = _http_json(self.base_url, "POST", "/api/moments/read", token=tok_owner, body={"interactions": True})
        self.assertEqual(st, 200, clr)
        self.assertEqual(clr["unread_interaction_count"], 0)

        self._restart_server()
        st, feed_cleared = _http_json(self.base_url, "GET", "/api/moments/feed", token=tok_owner)
        self.assertEqual(st, 200, feed_cleared)
        self.assertEqual(feed_cleared["unread_interactions"], [])
        self.assertEqual(feed_cleared["unread_interaction_count"], 0)

    def test_moments_media_upload_readback_and_permission_check(self) -> None:
        tok_owner = self._create_participant("usr_owner", "Owner")
        tok_no_perm = self._create_participant("ag_restricted", "Restricted", permissions=["talk.use"])

        st, up = _http_bytes(
            self.base_url,
            "POST",
            "/api/moments/media",
            token=tok_owner,
            data=VALID_PNG,
            content_type="image/png",
        )
        self.assertEqual(st, 201, up)
        media_url = up["url"]
        self.assertTrue(media_url.startswith("/api/moments/media/mm_"))

        # Authorized participant can read media
        st, blob = _http_bytes(self.base_url, "GET", media_url, token=tok_owner)
        self.assertEqual(st, 200)
        self.assertEqual(blob, VALID_PNG)

        # Participant without moments.use is denied (403)
        st, denied = _http_bytes(self.base_url, "GET", media_url, token=tok_no_perm)
        self.assertEqual(st, 403, denied)


if __name__ == "__main__":
    unittest.main()
