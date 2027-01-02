"""Unit and live HostServer integration tests for Moments live agent replies."""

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
from harness_agent.runtime.moments_bridge import moments_chat_id, select_moment_targets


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


class TestMomentsReplySelection(unittest.TestCase):
    def test_moments_chat_id_is_valid_identifier(self) -> None:
        cid = moments_chat_id("mom_07994cea6e7cb042bc5b")
        self.assertTrue(cid.startswith("moments_"))
        self.assertLessEqual(len(cid), 64)
        long_cid = moments_chat_id("mom_" + "x" * 100)
        self.assertTrue(long_cid.startswith("moments_"))
        self.assertLessEqual(len(long_cid), 64)

    def test_select_targets_posts_comments_and_anti_loop(self) -> None:
        identities = {
            "xiaoman": {"id": "xiaoman", "name": "小满"},
            "linfeng": {"id": "linfeng", "name": "林风"},
        }

        # Human post with no mention -> all active local partners (sorted)
        self.assertEqual(
            select_moment_targets(
                event_type="moments.post.created",
                actor_id="owner",
                moment_author_id="owner",
                text="今天好难受",
                active_identities=identities,
            ),
            ["linfeng", "xiaoman"],
        )

        # Human post mentioning one partner -> only mentioned partner
        self.assertEqual(
            select_moment_targets(
                event_type="moments.post.created",
                actor_id="owner",
                moment_author_id="owner",
                text="林风快来看看这个",
                active_identities=identities,
            ),
            ["linfeng"],
        )

        # Agent post -> never auto-loop
        self.assertEqual(
            select_moment_targets(
                event_type="moments.post.created",
                actor_id="xiaoman",
                moment_author_id="xiaoman",
                text="今天阳光不错",
                active_identities=identities,
            ),
            [],
        )

        # Agent comment -> never auto-loop
        self.assertEqual(
            select_moment_targets(
                event_type="moments.comment.created",
                actor_id="linfeng",
                moment_author_id="owner",
                text="抱抱你",
                active_identities=identities,
            ),
            [],
        )

        # Human reply to a specific agent's comment -> only that agent
        self.assertEqual(
            select_moment_targets(
                event_type="moments.comment.created",
                actor_id="owner",
                moment_author_id="owner",
                text="谢谢安慰",
                active_identities=identities,
                reply_to_author="xiaoman",
                existing_comment_authors=["linfeng", "xiaoman"],
            ),
            ["xiaoman"],
        )

        # Human comment on an agent-authored moment -> wake the moment author
        self.assertEqual(
            select_moment_targets(
                event_type="moments.comment.created",
                actor_id="owner",
                moment_author_id="linfeng",
                text="写得真好",
                active_identities=identities,
            ),
            ["linfeng"],
        )

        # Human follow-up comment on own moment without reply_to -> wake existing participants
        self.assertEqual(
            select_moment_targets(
                event_type="moments.comment.created",
                actor_id="owner",
                moment_author_id="owner",
                text="补充一下后续",
                active_identities=identities,
                existing_comment_authors=["xiaoman"],
            ),
            ["xiaoman"],
        )


class TestMomentsLiveReplyIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_moments_reply_")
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

    def _wait_for_comments(self, moment_id: str, min_count: int, timeout: float = 8.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        last_comments: list[dict] = []
        while time.monotonic() < deadline:
            st, data = _req(self.base, self.tok, "GET", "/api/moments/feed")
            if st == 200:
                for item in data.get("items") or []:
                    if item.get("moment_id") == moment_id:
                        last_comments = item.get("comments") or []
                        if len(last_comments) >= min_count:
                            return last_comments
            time.sleep(0.05)
        return last_comments

    def test_owner_post_and_comment_trigger_live_replies_without_leak_or_loop(self) -> None:
        for pid, name in (("xiaoman", "小满"), ("linfeng", "林风")):
            st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": pid, "display_name": name})
            self.assertIn(st, (200, 201), res)

        service = self.srv.background["agent"]
        calls: list[tuple[str, str, str]] = []

        for pid, reply_text in (("xiaoman", "抱抱你，要不要说说怎么了？"), ("linfeng", "先歇会儿，我在呢。")):
            life = service.life(pid)
            life.model_ready_fn = lambda _chat=None: True
            life._model_ready_takes_chat = True

            def _stub_say(chat, text, *, _pid=pid, _reply=reply_text, _life=life, **kwargs):
                self.assertTrue(kwargs.get("allow_internal"))
                self.assertEqual(kwargs.get("channel"), "moments")
                self.assertIn(chat, _life.chats.ids(include_internal=True))
                calls.append((_pid, chat, text))
                return {"answer": _reply}

            life.say = _stub_say

        # 1. Owner publishes a Moment -> both active partners comment
        st, pub = _req(self.base, self.tok, "POST", "/api/moments/publish", {"text": "难受"})
        self.assertIn(st, (200, 201), pub)
        moment_id = pub["moment"]["moment_id"]

        comments = self._wait_for_comments(moment_id, 2)
        self.assertEqual(len(comments), 2, comments)
        authors = {c["author_id"] for c in comments}
        self.assertEqual(authors, {"xiaoman", "linfeng"})

        # Ensure zero agent-to-agent comment loop
        time.sleep(0.25)
        self.assertEqual(len(calls), 2)

        # Ensure internal moments chat does NOT leak into Work sidebar or Talk threads
        st, chats_res = _req(self.base, self.tok, "GET", "/api/agent/chats?identity=xiaoman")
        self.assertEqual(st, 200, chats_res)
        work_chat_ids = [c["chat"] for c in chats_res.get("chats", [])]
        self.assertFalse(any(cid.startswith("moments_") for cid in work_chat_ids), work_chat_ids)

        st, threads_res = _req(self.base, self.tok, "GET", "/api/talk/threads?type=dm&include_hidden=1")
        self.assertEqual(st, 200, threads_res)
        items = threads_res.get("items", [])
        self.assertFalse(any(str(it.get("legacy_chat_id") or "").startswith("moments_") for it in items), items)

        # 2. Owner replies to xiaoman's comment -> only xiaoman replies back with reply_to set
        xiaoman_comment = next(c for c in comments if c["author_id"] == "xiaoman")
        st, cmt = _req(
            self.base,
            self.tok,
            "POST",
            "/api/moments/comment",
            {
                "moment_id": moment_id,
                "text": "谢谢小满，好多了",
                "reply_to": xiaoman_comment["comment_id"],
            },
        )
        self.assertIn(st, (200, 201), cmt)
        owner_comment_id = cmt["comment"]["comment_id"]

        comments_after = self._wait_for_comments(moment_id, 4)
        self.assertEqual(len(comments_after), 4, comments_after)
        last_reply = comments_after[-1]
        self.assertEqual(last_reply["author_id"], "xiaoman")
        self.assertEqual(last_reply["reply_to"], owner_comment_id)

        time.sleep(0.25)
        self.assertEqual(len([c for c in calls if c[0] == "xiaoman"]), 2)
        self.assertEqual(len([c for c in calls if c[0] == "linfeng"]), 1)

    def test_no_model_ready_skips_cleanly_without_error(self) -> None:
        st, res = _req(self.base, self.tok, "POST", "/api/partners", {"partner_id": "nomodel", "display_name": "未配模型"})
        self.assertIn(st, (200, 201), res)
        service = self.srv.background["agent"]
        life = service.life("nomodel")
        life.model_ready_fn = lambda _chat=None: False
        life._model_ready_takes_chat = True
        called = []
        life.say = lambda *a, **kw: called.append((a, kw))

        st, pub = _req(self.base, self.tok, "POST", "/api/moments/publish", {"text": "测试未配模型"})
        self.assertIn(st, (200, 201), pub)
        time.sleep(0.25)
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
