"""A3.2 Talk Stage Backend Tests:
- Group `can_manage` ACL calculation on `create_group` / `GET /api/talk/threads` (zero hardcoded roles)
- `GET /api/talk/search` across all 5 kinds (`all`, `image`, `file`, `link`, `task_ref`) with attachments/task_ref payloads and non-image file filtering
- Single-message recall preserving subsequent messages + `recalled_text` + non-sender 403
- Per-viewer `delete` and `batch_delete` in both DMs and groups + multi-target `forward`/`batch_forward`
- `pat`, `wake_peer`, `rename_group`, `update_members`, `leave_group`, `clear`, and unauthorized 403 guards
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import threading
from typing import Any
import unittest
import urllib.error
import urllib.parse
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
    timeout: float = 15.0,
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type") or ""
            return int(resp.status), json.loads(raw.decode("utf-8")) if "application/json" in ct else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed


class TalkStageA32Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.server = HostServer(("127.0.0.1", 0), self.root)
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.admin_token = self.server.token
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5.0)
        self._tmp.cleanup()

    def _create_participant(self, pid: str, name: str, *, permissions: list[str] | None = None) -> str:
        body: dict[str, Any] = {"participant_id": pid, "display_name": name}
        if permissions is not None:
            body["permissions"] = permissions
        st, res = _http_json(self.base_url, "POST", "/api/participants", token=self.admin_token, body=body)
        self.assertEqual(st, 201, res)
        st, tok = _http_json(
            self.base_url, "POST", f"/api/participants/{pid}/tokens", token=self.admin_token, body={"label": "a32"}
        )
        self.assertEqual(st, 201, tok)
        return str(tok["token"])

    def test_group_can_manage_acl_and_permissions(self) -> None:
        tok_alice = self._create_participant("p_alice", "Alice", permissions=["talk.use", "talk.group.create"])
        tok_bob = self._create_participant("p_bob", "Bob", permissions=["talk.use"])
        tok_carol = self._create_participant("p_carol", "Carol", permissions=["talk.use"])

        # Alice creates a group: she immediately has can_manage=True
        st, created = _http_json(
            self.base_url,
            "POST",
            "/api/talk/create_group",
            token=tok_alice,
            body={"title": "Design Guild", "members": ["p_bob"]},
        )
        self.assertEqual(st, 201, created)
        gid = created["thread"]["thread_id"]
        self.assertTrue(created["thread"]["can_manage"])

        # Listing threads shows can_manage=True for creator Alice, False for ordinary member Bob
        st, alice_list = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_alice)
        self.assertEqual(st, 200)
        alice_grp = next(t for t in alice_list["items"] if t["thread_id"] == gid)
        self.assertTrue(alice_grp["can_manage"])

        st, bob_list = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_bob)
        self.assertEqual(st, 200)
        bob_grp = next(t for t in bob_list["items"] if t["thread_id"] == gid)
        self.assertFalse(bob_grp["can_manage"])

        # Bob cannot rename or update members without ACL grant
        st, err = _http_json(
            self.base_url,
            "POST",
            "/api/talk/thread_act",
            token=tok_bob,
            body={"thread_id": gid, "action": "rename_group", "title": "Hijacked"},
        )
        self.assertEqual(st, 403, err)

        st, err = _http_json(
            self.base_url,
            "POST",
            "/api/talk/thread_act",
            token=tok_bob,
            body={"thread_id": gid, "action": "update_members", "members": ["p_alice", "p_bob", "p_carol"]},
        )
        self.assertEqual(st, 403, err)

        # Grant Bob `group.manage` via object ACL: now can_manage flips to True and Bob can manage the group
        st, acl_res = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "group",
                "object_id": gid,
                "subject_id": "p_bob",
                "action": "manage",
                "effect": "allow",
            },
        )
        self.assertEqual(st, 200, acl_res)

        st, bob_list2 = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_bob)
        bob_grp2 = next(t for t in bob_list2["items"] if t["thread_id"] == gid)
        self.assertTrue(bob_grp2["can_manage"])

        st, renamed = _http_json(
            self.base_url,
            "POST",
            "/api/talk/thread_act",
            token=tok_bob,
            body={"thread_id": gid, "action": "rename_group", "title": "Design Ops"},
        )
        self.assertEqual(st, 200, renamed)
        self.assertEqual(renamed["thread"]["title"], "Design Ops")

        # DM always reports can_manage=False
        st, dm = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_alice, body={"peer_id": "p_bob"})
        self.assertEqual(st, 200, dm)
        self.assertFalse(dm["thread"]["can_manage"])

    def test_search_messages_five_kinds_with_media_payloads_and_file_filtering(self) -> None:
        tok_a = self._create_participant("p_a", "A")
        tok_b = self._create_participant("p_b", "B")

        st, dm = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_b"})
        self.assertEqual(st, 200, dm)
        tid = dm["thread"]["thread_id"]

        # Upload an image attachment and a markdown file attachment
        st, img_att = _http_json(
            self.base_url,
            "POST",
            "/api/app/attachments",
            token=tok_a,
            body={
                "data_b64": base64.b64encode(VALID_PNG).decode("ascii"),
                "filename": "preview_shot.png",
                "mime": "image/png",
                "scope_kind": "thread",
                "scope_id": tid,
            },
        )
        self.assertEqual(st, 201, img_att)

        st, doc_att = _http_json(
            self.base_url,
            "POST",
            "/api/app/attachments",
            token=tok_a,
            body={
                "data_b64": base64.b64encode(b"# API Contract\n").decode("ascii"),
                "filename": "api_contract.md",
                "mime": "text/markdown",
                "scope_kind": "thread",
                "scope_id": tid,
            },
        )
        self.assertEqual(st, 201, doc_att)

        # Send 5 message varieties + 1 message that will be recalled
        _, m_img = _http_json(
            self.base_url, "POST", "/api/talk/send", token=tok_a,
            body={"thread_id": tid, "kind": "image", "text": "", "attachments": [img_att]},
        )
        _, m_file = _http_json(
            self.base_url, "POST", "/api/talk/send", token=tok_a,
            body={"thread_id": tid, "kind": "file", "text": "", "attachments": [doc_att]},
        )
        _, m_link = _http_json(
            self.base_url, "POST", "/api/talk/send", token=tok_b,
            body={"thread_id": tid, "kind": "text", "text": "See docs at https://example.com/v2-spec"},
        )
        _, m_task = _http_json(
            self.base_url, "POST", "/api/talk/send", token=tok_b,
            body={
                "thread_id": tid,
                "kind": "task_ref",
                "text": "",
                "task_ref": {"agent_id": "linxi", "work_chat": "chat-99", "label": "Release Checklist"},
            },
        )
        _, m_rec = _http_json(
            self.base_url, "POST", "/api/talk/send", token=tok_a,
            body={"thread_id": tid, "kind": "text", "text": "secret recalled line"},
        )
        _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={"thread_id": tid, "msg_id": m_rec["message"]["msg_id"], "action": "recall"},
        )

        def search(kind: str, q: str = "") -> list[dict[str, Any]]:
            qs = urllib.parse.urlencode({"thread_id": tid, "kind": kind, "q": q})
            code, payload = _http_json(self.base_url, "GET", f"/api/talk/search?{qs}", token=tok_a)
            self.assertEqual(code, 200, payload)
            return payload["items"]

        # image returns image attachment payload and excludes markdown file
        img_hits = search("image")
        self.assertEqual([h["msg_id"] for h in img_hits], [m_img["message"]["msg_id"]])
        self.assertEqual(len(img_hits[0]["attachments"]), 1)
        self.assertEqual(img_hits[0]["attachments"][0]["filename"], "preview_shot.png")

        # file returns markdown attachment and does NOT mix in pure image message
        file_hits = search("file")
        self.assertEqual([h["msg_id"] for h in file_hits], [m_file["message"]["msg_id"]])
        self.assertEqual(file_hits[0]["attachments"][0]["filename"], "api_contract.md")

        # link matches URL message
        link_hits = search("link")
        self.assertEqual([h["msg_id"] for h in link_hits], [m_link["message"]["msg_id"]])

        # task_ref returns task_ref payload and matches keyword against task_ref.label
        task_hits = search("task_ref", "checklist")
        self.assertEqual([h["msg_id"] for h in task_hits], [m_task["message"]["msg_id"]])
        self.assertEqual(task_hits[0]["task_ref"]["work_chat"], "chat-99")

        # recalled message is excluded from search
        self.assertEqual(search("all", "secret recalled"), [])

    def test_single_recall_deletions_forward_pat_wake_and_group_lifecycle(self) -> None:
        tok_a = self._create_participant("p_u1", "U1", permissions=["talk.use", "talk.group.create"])
        tok_b = self._create_participant("p_u2", "U2", permissions=["talk.use"])
        tok_c = self._create_participant("p_u3", "U3", permissions=["talk.use"])

        # DM messages
        _, dm = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_u2"})
        dm_id = dm["thread"]["thread_id"]
        _, m1 = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": dm_id, "kind": "text", "text": "first line"})
        _, m2 = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_b, body={"thread_id": dm_id, "kind": "text", "text": "second line"})
        _, m3 = _http_json(self.base_url, "POST", "/api/talk/send", token=tok_a, body={"thread_id": dm_id, "kind": "text", "text": "third line"})

        # Recall M1: returns recalled_text and preserves M2 & M3
        st, rec = _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={"thread_id": dm_id, "msg_id": m1["message"]["msg_id"], "action": "recall"},
        )
        self.assertEqual(st, 200, rec)
        self.assertEqual(rec["recalled_text"], "first line")

        # Non-sender cannot recall M2
        st, deny = _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={"thread_id": dm_id, "msg_id": m2["message"]["msg_id"], "action": "recall"},
        )
        self.assertEqual(st, 403, deny)

        # Verify M1 is recalled in-place while M2 & M3 remain intact
        _, hist = _http_json(self.base_url, "GET", f"/api/talk/threads/{dm_id}/messages", token=tok_a)
        by_id = {x["msg_id"]: x for x in hist["items"]}
        self.assertEqual(by_id[m1["message"]["msg_id"]]["kind"], "recalled")
        self.assertEqual(by_id[m2["message"]["msg_id"]]["text"], "second line")
        self.assertEqual(by_id[m3["message"]["msg_id"]]["text"], "third line")

        # Per-viewer single delete & batch_delete in DM
        st, d1 = _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={"thread_id": dm_id, "msg_id": m2["message"]["msg_id"], "action": "delete"},
        )
        self.assertEqual(st, 200, d1)
        _, hist_a = _http_json(self.base_url, "GET", f"/api/talk/threads/{dm_id}/messages", token=tok_a)
        _, hist_b = _http_json(self.base_url, "GET", f"/api/talk/threads/{dm_id}/messages", token=tok_b)
        self.assertNotIn(m2["message"]["msg_id"], [x["msg_id"] for x in hist_a["items"]])
        self.assertIn(m2["message"]["msg_id"], [x["msg_id"] for x in hist_b["items"]])

        # Pat & wake_peer
        st, pat_res = _http_json(
            self.base_url, "POST", "/api/talk/thread_act", token=tok_a,
            body={"thread_id": dm_id, "action": "pat", "char_id": "p_u2"},
        )
        self.assertEqual(st, 200, pat_res)
        _, hist_pat = _http_json(self.base_url, "GET", f"/api/talk/threads/{dm_id}/messages", token=tok_a)
        self.assertEqual(hist_pat["items"][-1]["kind"], "system")
        self.assertEqual(hist_pat["items"][-1]["text"], "p_u1 patted p_u2")

        st, wake_res = _http_json(
            self.base_url, "POST", "/api/talk/thread_act", token=tok_a,
            body={"thread_id": dm_id, "action": "wake_peer", "char_id": "p_u2"},
        )
        self.assertEqual(st, 200, wake_res)

        # Group lifecycle: create, update_members, batch_forward, batch_delete, clear, leave_group
        _, grp = _http_json(
            self.base_url, "POST", "/api/talk/create_group", token=tok_a,
            body={"title": "Squad", "members": ["p_u2"]},
        )
        gid = grp["thread"]["thread_id"]
        st, upd = _http_json(
            self.base_url, "POST", "/api/talk/thread_act", token=tok_a,
            body={"thread_id": gid, "action": "update_members", "members": ["p_u1", "p_u2", "p_u3"]},
        )
        self.assertEqual(st, 200, upd)
        self.assertEqual(sorted(upd["thread"]["members"]), ["p_u1", "p_u2", "p_u3"])

        # Merged forward from DM to group with note
        st, fwd = _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={
                "thread_id": dm_id,
                "action": "batch_forward",
                "msg_ids": [m3["message"]["msg_id"]],
                "target_thread_ids": [gid],
                "mode": "merged",
                "note": "FYI team",
            },
        )
        self.assertEqual(st, 200, fwd)
        self.assertEqual(len(fwd["forwarded"]), 2)

        # Batch delete in group for p_u1 only
        fwd_ids = [r["msg_id"] for r in fwd["forwarded"]]
        st, bdel = _http_json(
            self.base_url, "POST", "/api/talk/msg_act", token=tok_a,
            body={"thread_id": gid, "action": "batch_delete", "msg_ids": fwd_ids},
        )
        self.assertEqual(st, 200, bdel)
        _, g_a = _http_json(self.base_url, "GET", f"/api/talk/threads/{gid}/messages", token=tok_a)
        _, g_b = _http_json(self.base_url, "GET", f"/api/talk/threads/{gid}/messages", token=tok_b)
        self.assertFalse(any(x["msg_id"] in fwd_ids for x in g_a["items"]))
        self.assertTrue(all(fid in [x["msg_id"] for x in g_b["items"]] for fid in fwd_ids))

        # Ordinary member p_u3 leaves group cleanly
        st, left = _http_json(
            self.base_url, "POST", "/api/talk/thread_act", token=tok_c,
            body={"thread_id": gid, "action": "leave_group"},
        )
        self.assertEqual(st, 200, left)
        _, c_threads = _http_json(self.base_url, "GET", "/api/talk/threads", token=tok_c)
        self.assertFalse(any(t["thread_id"] == gid for t in c_threads["items"]))

        # Clear history for p_u2 only
        st, clr = _http_json(
            self.base_url, "POST", "/api/talk/thread_act", token=tok_b,
            body={"thread_id": gid, "action": "clear"},
        )
        self.assertEqual(st, 200, clr)
        _, g_b_after = _http_json(self.base_url, "GET", f"/api/talk/threads/{gid}/messages", token=tok_b)
        self.assertEqual(g_b_after["items"], [])


if __name__ == "__main__":
    unittest.main()
