"""Unit and live HostServer integration tests for Talk DM & Group live replies."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from harness.host.server import HostServer
from harness.host.tasks import TaskHost
from harness_agent.runtime.talk_bridge import select_reply_targets, talk_chat_id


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


class TestTalkReplySelection(unittest.TestCase):
    def test_talk_chat_id_is_valid_identifier(self) -> None:
        cid = talk_chat_id("th_0123456789abcdef")
        self.assertTrue(cid.startswith("talk_"))
        self.assertLessEqual(len(cid), 64)
        long_cid = talk_chat_id("th_" + "x" * 100)
        self.assertLessEqual(len(long_cid), 64)

    def test_select_targets_dm_group_and_anti_loop(self) -> None:
        identities = {
            "xiaoman": {"id": "xiaoman", "name": "小满"},
            "linfeng": {"id": "linfeng", "name": "林风"},
        }
        # Human DM -> peer partner
        self.assertEqual(
            select_reply_targets(
                thread_type="dm",
                actor_id="usr_owner",
                members=["usr_owner", "xiaoman"],
                mentions=[],
                text="你好",
                active_identities=identities,
            ),
            ["xiaoman"],
        )
        # Agent DM -> never auto-loop
        self.assertEqual(
            select_reply_targets(
                thread_type="dm",
                actor_id="xiaoman",
                members=["usr_owner", "xiaoman"],
                mentions=[],
                text="你好主人",
                active_identities=identities,
            ),
            [],
        )
        # Group explicit @mention -> only mentioned partner
        self.assertEqual(
            select_reply_targets(
                thread_type="group",
                actor_id="usr_owner",
                members=["usr_owner", "xiaoman", "linfeng"],
                mentions=["xiaoman"],
                text="@xiaoman 看看这个",
                active_identities=identities,
            ),
            ["xiaoman"],
        )
        # Group @all -> all local partners
        self.assertEqual(
            select_reply_targets(
                thread_type="group",
                actor_id="usr_owner",
                members=["usr_owner", "xiaoman", "linfeng"],
                mentions=["all"],
                text="@all 大家好",
                active_identities=identities,
            ),
            ["xiaoman", "linfeng"],
        )
        # Group human message without @mention -> name match or room members
        self.assertEqual(
            select_reply_targets(
                thread_type="group",
                actor_id="usr_owner",
                members=["usr_owner", "xiaoman", "linfeng"],
                mentions=[],
                text="林风你怎么看？",
                active_identities=identities,
            ),
            ["linfeng"],
        )
        self.assertEqual(
            select_reply_targets(
                thread_type="group",
                actor_id="usr_owner",
                members=["usr_owner", "xiaoman", "linfeng"],
                mentions=[],
                text="大家好呀",
                active_identities=identities,
            ),
            ["xiaoman", "linfeng"],
        )
        # Group message sent by an agent -> never ping-pong
        self.assertEqual(
            select_reply_targets(
                thread_type="group",
                actor_id="xiaoman",
                members=["usr_owner", "xiaoman", "linfeng"],
                mentions=["linfeng"],
                text="@linfeng 收到",
                active_identities=identities,
            ),
            [],
        )


class TestTalkDmLiveReplyIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_talk_dm_reply_")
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

    def _wait_for_messages(self, thread_id: str, min_count: int, timeout: float = 8.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        last_items: list[dict] = []
        while time.monotonic() < deadline:
            st, data = _req(self.base, self.tok, "GET", f"/api/talk/threads/{thread_id}/messages")
            if st == 200:
                last_items = data.get("items") or []
                if len(last_items) >= min_count:
                    return last_items
            time.sleep(0.05)
        return last_items

    def test_dm_and_group_live_reply_without_workspace_leak_or_loop(self) -> None:
        # Create two partners
        for pid, name in (("xiaoman", "小满"), ("linfeng", "林风")):
            st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": pid, "display_name": name})
            self.assertIn(st, (200, 201), res)

        service = self.srv.background["agent"]
        calls: list[tuple[str, str, str]] = []

        for pid, reply_prefix in (("xiaoman", "小满收到"), ("linfeng", "林风收到")):
            life = service.life(pid)
            life.model_ready_fn = lambda _chat=None: True
            life._model_ready_takes_chat = True

            def _stub_say(chat, text, *, _pid=pid, _prefix=reply_prefix, _life=life, **kwargs):
                self.assertTrue(kwargs.get("allow_internal"))
                self.assertIn(chat, _life.chats.ids(include_internal=True))
                calls.append((_pid, chat, text))
                return {"answer": f"{_prefix}: {text.splitlines()[-1]}"}

            life.say = _stub_say

        # 1. DM test
        st, dm = _req(self.base, self.tok, "POST", "/api/talk/dm", {"peer_id": "xiaoman"})
        self.assertEqual(st, 200, dm)
        dm_tid = dm["thread"]["thread_id"]

        st, sent = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/send",
            {"thread_id": dm_tid, "kind": "text", "text": "你好小满，报个到！"},
        )
        self.assertIn(st, (200, 201), sent)

        msgs = self._wait_for_messages(dm_tid, 2)
        self.assertEqual(len(msgs), 2, msgs)
        self.assertEqual(msgs[1]["sender_id"], "xiaoman")
        self.assertEqual(msgs[1]["text"], "小满收到: 你好小满，报个到！")

        # Ensure zero agent-loop re-triggering
        time.sleep(0.25)
        self.assertEqual(len([c for c in calls if c[0] == "xiaoman"]), 1)

        # Ensure internal talk chat does NOT leak into Work sidebar or duplicate in Talk threads
        st, chats_res = _req(self.base, self.tok, "GET", "/api/agent/chats?identity=xiaoman")
        self.assertEqual(st, 200, chats_res)
        work_chat_ids = [c["chat"] for c in chats_res.get("chats", [])]
        self.assertFalse(any(cid.startswith("talk_") for cid in work_chat_ids), work_chat_ids)

        st, threads_res = _req(self.base, self.tok, "GET", "/api/talk/threads?type=dm&include_hidden=1")
        self.assertEqual(st, 200, threads_res)
        items = threads_res.get("items", [])
        self.assertFalse(any(str(it.get("legacy_chat_id") or "").startswith("talk_") for it in items), items)
        self.assertFalse(any(str(it.get("legacy_chat_id") or "").startswith("place-commons") for it in items), items)
        xiaoman_mains = [it for it in items if it.get("peer_id") == "xiaoman" and it.get("legacy_chat_id") == "main"]
        self.assertEqual(len(xiaoman_mains), 1, items)

        # 2. Group @mention test: only mentioned partner replies
        st, grp = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/create_group",
            {"title": "项目讨论组", "members": ["xiaoman", "linfeng"]},
        )
        self.assertIn(st, (200, 201), grp)
        grp_tid = grp["thread"]["thread_id"]

        st, gsent = _req(
            self.base,
            self.tok,
            "POST",
            "/api/talk/send",
            {
                "thread_id": grp_tid,
                "kind": "text",
                "text": "@linfeng 帮我确认一下接口",
                "mentions": ["linfeng"],
            },
        )
        self.assertIn(st, (200, 201), gsent)
        # System creation msg + human msg + linfeng reply = 3
        gmsgs = self._wait_for_messages(grp_tid, 3)
        self.assertEqual(len(gmsgs), 3, gmsgs)
        self.assertEqual(gmsgs[-1]["sender_id"], "linfeng")
        self.assertIn("林风收到", gmsgs[-1]["text"])
        time.sleep(0.25)
        self.assertEqual(len([c for c in calls if c[0] == "xiaoman"]), 1)

    def test_no_model_ready_skips_cleanly_without_error(self) -> None:
        st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": "nomodel", "display_name": "未配模型"})
        self.assertIn(st, (200, 201), res)
        service = self.srv.background["agent"]
        life = service.life("nomodel")
        life.model_ready_fn = lambda _chat=None: False
        life._model_ready_takes_chat = True
        called = []
        life.say = lambda *a, **kw: called.append((a, kw))

        st, dm = _req(self.base, self.tok, "POST", "/api/talk/dm", {"peer_id": "nomodel"})
        self.assertEqual(st, 200, dm)
        tid = dm["thread"]["thread_id"]
        st, sent = _req(self.base, self.tok, "POST", "/api/talk/send", {"thread_id": tid, "kind": "text", "text": "在吗"})
        self.assertIn(st, (200, 201), sent)
        time.sleep(0.25)
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
