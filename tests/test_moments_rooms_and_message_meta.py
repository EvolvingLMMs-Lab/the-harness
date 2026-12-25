"""MomentsStore, single-room Commons ACLs and workspace bindings, DM moment metadata passthrough,
Identity M3 Ed25519 iris avatar persistence, and the owner's artifact_preview.
"""

from __future__ import annotations

import base64
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent", "packages/avatar"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent import host as agent_host
from harness_agent.memory import state
from harness_agent.places.chats import Chats
from harness_agent.places.commons import CommonsAccessError, CommonsSpace
from harness_agent.places.moments import MAX_MOMENT_IMAGE_BYTES, MomentsStore
from harness_agent.runtime.session import (
    Session,
    pop_pending_message_meta,
    register_pending_message_meta,
)
from harness_avatar import (
    IrisSkin,
    MountSpec,
    Sim3Transform,
    SkinMountState,
    create_iris_skin,
    generate_keypair,
    mint_asset,
    mount_asset,
    project_iris_embodiment,
    verify_asset,
    verify_iris_skin,
)

from harness.sdk import Problem


def _make_png_bytes(*, recipe: dict[str, Any] | None = None) -> bytes:
    """Build a valid 1x1 RGBA PNG, optionally embedding a `gbRC` recipe chunk."""

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\x20\x80\xff\xff"))
    extra = (
        _chunk(b"gbRC", json.dumps(recipe, separators=(",", ":")).encode("utf-8"))
        if recipe is not None
        else b""
    )
    iend = _chunk(b"IEND", b"")
    return sig + ihdr + extra + idat + iend


_TINY_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
_TINY_GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
_TINY_WEBP = b"RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


class _Clock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now = round(self.now + float(seconds), 3)
        return self.now


class MomentsStoreAndHostDmPassthroughTests(unittest.TestCase):
    """Contract §2.2, §2.3: MomentsStore media validation, cursor paging, open_dm cancel vs say."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = _Clock()
        self.store = MomentsStore(self.root / "moments", clock=self.clock)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_publish_validates_four_image_formats_and_rejects_oversize_or_unsafe_uris(self) -> None:
        png_b64 = base64.b64encode(_make_png_bytes()).decode("ascii")
        for fmt_label, raw_bytes, mime in (
            [
                ("png", _make_png_bytes(), "image/png"),
                ("jpg", _TINY_JPEG, "image/jpeg"),
                ("gif", _TINY_GIF, "image/gif"),
                ("webp", _TINY_WEBP, "image/webp"),
            ]
        ):
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            res = self.store.publish(
                "carbon",
                text=f"image-{fmt_label}",
                media=[{"kind": "image", "uri": f"data:{mime};base64,{b64}"}],
            )
            self.assertTrue(res["ok"])
            media_entry = res["moment"]["media"][0]
            self.assertEqual(media_entry["mime"], mime)
            self.assertTrue(media_entry["uri"].startswith(f"data:{mime};base64,"))
            saved = self.store.read_media(media_entry["media_file"])
            self.assertIsNotNone(saved)
            self.assertEqual(saved[0], raw_bytes)
            self.clock.advance(1.0)

        # Reject > 4 MB image, corrupt base64, non-image bytes, and executable schemes.
        oversize = _make_png_bytes() + (b"\x00" * (MAX_MOMENT_IMAGE_BYTES + 32))
        oversize_b64 = base64.b64encode(oversize).decode("ascii")
        for bad_media in (
            [{"kind": "image", "image_b64": oversize_b64}],
            [{"kind": "image", "image_b64": "%%%not-base64%%%"}],
            [{"kind": "image", "image_b64": base64.b64encode(b"<html>not image</html>").decode("ascii")}],
            [{"kind": "link", "uri": "javascript:alert(1)"}],
            [{"kind": "html", "uri": "data:text/html,<script>alert(1)</script>"}],
            [{"kind": "image", "uri": f"data:text/plain;base64,{png_b64}"}],
        ):
            with self.subTest(bad_media=bad_media), self.assertRaises(ValueError):
                self.store.publish("carbon", text="bad", media=bad_media)

    def test_cursor_pagination_idempotent_like_comment_and_mark_read(self) -> None:
        mids: list[str] = []
        for i in range(5):
            self.clock.advance(2.0)
            p = self.store.publish("carbon", text=f"post-{i}")["moment"]
            mids.append(p["id"])

        page1 = self.store.list_moments(viewer="owner", limit=2)
        self.assertEqual([m["id"] for m in page1["moments"]], [mids[4], mids[3]])
        self.assertEqual(page1["unread_count"], 5)
        self.assertIsNotNone(page1["cursor"])

        page2 = self.store.list_moments(viewer="owner", limit=2, before=page1["cursor"])
        self.assertEqual([m["id"] for m in page2["moments"]], [mids[2], mids[1]])
        page3 = self.store.list_moments(viewer="owner", limit=2, before=page2["cursor"])
        self.assertEqual([m["id"] for m in page3["moments"]], [mids[0]])
        self.assertIsNone(page3["cursor"])

        # Idempotent like / unlike.
        target_mid = mids[-1]
        r1 = self.store.like("owner", target_mid, liked=True)
        r2 = self.store.like("owner", target_mid, liked=True)
        self.assertEqual(r1["like_count"], 1)
        self.assertEqual(r2["like_count"], 1)
        self.assertTrue(r2["moment"]["liked_by_viewer"])

        u1 = self.store.like("owner", target_mid, liked=False)
        u2 = self.store.like("owner", target_mid, liked=False)
        self.assertEqual(u1["like_count"], 0)
        self.assertEqual(u2["like_count"], 0)
        self.assertFalse(u2["moment"]["liked_by_viewer"])

        # Comment + mark_read.
        cmt_res = self.store.comment("owner", target_mid, "赞同这个想法")
        self.assertEqual(len(cmt_res["moment"]["comments"]), 1)
        self.assertEqual(cmt_res["moment"]["comments"][0]["text"], "赞同这个想法")

        mr = self.store.mark_read("owner", [mids[4], mids[3]])
        self.assertEqual(mr["unread_count"], 3)
        self.assertEqual(mr["watermark"], mids[4])

    def test_open_dm_cancel_produces_zero_messages_and_say_persists_source_moment_id(self) -> None:
        agents_dir = self.root / "agents"
        ident = state.create("astra", display="Astra", root=agents_dir)
        chats = Chats(ident)
        try:
            pub = self.store.publish("astra", text="调好明暗主题了")
            mid = pub["moment_id"]

            # Owner clicks open_dm then cancels without sending: 0 messages.
            dm_route = self.store.dispatch({"op": "open_dm", "actor_id": "owner", "moment_id": mid})
            self.assertTrue(dm_route["ok"])
            self.assertEqual(dm_route["chat_id"], "main")
            self.assertEqual(dm_route["peer_id"], "astra")
            self.assertEqual(dm_route["source_moment_id"], mid)
            self.assertEqual(chats.read("main"), [])

            # Now owner actually sends via host.say with source_moment_id:
            # verify pre-persisted user row + pending metadata stash -> SQLite reopen.
            recorded_calls: list[tuple[str, str, str | None]] = []

            class _FakeLife:
                def __init__(self) -> None:
                    self.identity = ident
                    self.chats = chats

                def say(self, chat_id: str, text: str, *, wait: bool = False, files=(), client_id=None):
                    del wait, files
                    recorded_calls.append((chat_id, text, client_id))
                    return {"queued": f"job-{len(recorded_calls)}", "chat": chat_id}

            fake_life = _FakeLife()
            server = SimpleNamespace(_w2a_moments_store=self.store)
            with mock.patch.object(agent_host, "_life", return_value=fake_life):
                say_res = agent_host.say(
                    server,
                    {
                        "identity": "astra",
                        "chat": "main",
                        "text": "这套明暗对比度刚刚好",
                        "source_moment_id": mid,
                        "burst_id": "owner-burst-1",
                        "burst_index": 0,
                    },
                )
            self.assertEqual(say_res["queued"], "job-1")
            self.assertTrue(say_res["message_id"].startswith("msg-"))
            self.assertIs(say_res["has_shared_artifact"], False)
            self.assertEqual(len(recorded_calls), 1)

            # Owner sends a second DM sharing a local artifact file via uris -> has_shared_artifact=True.
            shared_doc = self.root / "personal" / "draft.md"
            shared_doc.parent.mkdir(parents=True, exist_ok=True)
            shared_doc.write_text("# Draft\nShared via say", encoding="utf-8")
            with mock.patch.object(agent_host, "_life", return_value=fake_life):
                say_art = agent_host.say(
                    server,
                    {
                        "identity": "astra",
                        "chat": "main",
                        "text": "顺手把草稿发你",
                        "uris": [shared_doc.resolve().as_uri()],
                    },
                )
            self.assertTrue(say_art["message_id"].startswith("msg-"))
            self.assertIs(say_art["has_shared_artifact"], True)

            # Reopen Chats from SQLite disk and verify source_moment_id / burst_id / burst_index / has_shared_artifact survived.
            chats.close()
            reopened = Chats(ident)
            try:
                user_rows = [r for r in reopened.read("main") if r.get("event") == "user"]
                self.assertEqual(len(user_rows), 2)
                self.assertEqual(user_rows[0]["message_id"], say_res["message_id"])
                self.assertEqual(user_rows[0]["source_moment_id"], mid)
                self.assertEqual(user_rows[0]["burst_id"], "owner-burst-1")
                self.assertEqual(user_rows[0]["burst_index"], 0)
                self.assertIs(
                    agent_host._decorate_chat_records_shared_flag([user_rows[0]])[0]["has_shared_artifact"],
                    False,
                )
                self.assertEqual(user_rows[1]["message_id"], say_art["message_id"])
                self.assertIs(user_rows[1]["has_shared_artifact"], True)
                self.assertEqual(user_rows[1]["uris"], [shared_doc.resolve().as_uri()])
            finally:
                chats = reopened
        finally:
            chats.close()

    def test_pending_message_meta_survives_disk_reload_and_normalizes_strictly(self) -> None:
        agents_dir = self.root / "agents"
        ident = state.create("tester", root=agents_dir)
        chats1 = Chats(ident)
        try:
            meta = Session._normalize_optional_msg_meta(
                source_moment_id="mom-abc123",
                burst_id="b-9",
                burst_index=2,
            )
            register_pending_message_meta(chats1, "main", "cid-77", meta)
        finally:
            chats1.close()

        chats2 = Chats(ident)
        try:
            recovered = pop_pending_message_meta(chats2, "main", "cid-77")
            self.assertEqual(
                recovered,
                {"source_moment_id": "mom-abc123", "burst_id": "b-9", "burst_index": 2},
            )
            self.assertEqual(pop_pending_message_meta(chats2, "main", "cid-77"), {})
        finally:
            chats2.close()

        with self.assertRaises(ValueError):
            Session._normalize_optional_msg_meta(burst_index=-1)
        with self.assertRaises(ValueError):
            Session._normalize_optional_msg_meta(burst_index=True)  # type: ignore[arg-type]

    def test_say_pre_persists_user_row_when_model_fails_before_session_turn(self) -> None:
        from harness_agent.runtime.life import Life

        agents_dir = self.root / "agents_nomodel"
        ident = state.create("astra-nomodel", display="Astra", root=agents_dir)
        personal_dir = self.root / "personal_nomodel"
        personal_dir.mkdir(parents=True, exist_ok=True)
        shared_doc = personal_dir / "notes.txt"
        shared_doc.write_text("Persisted across unconfigured model failure.", encoding="utf-8")

        life_obj = Life(ident, model=None, clock=self.clock, orient_on_start=False)
        server = SimpleNamespace(_w2a_moments_store=self.store)
        try:
            pub = self.store.publish(ident.id, text="动态转私聊无模型压测")
            mid = pub["moment_id"]

            # open_dm + cancel -> 0 messages.
            self.store.dispatch({"op": "open_dm", "actor_id": "owner", "moment_id": mid})
            self.assertEqual(life_obj.chats.read("main"), [])

            # Confirm send via host.say(wait=True): life._model fails BEFORE Session.turn runs.
            with mock.patch.object(agent_host, "_life", return_value=life_obj):
                say_res = agent_host.say(
                    server,
                    {
                        "identity": ident.id,
                        "chat": "main",
                        "text": "无模型时刷新也不丢消息",
                        "source_moment_id": mid,
                        "burst_id": "nomodel-burst-1",
                        "burst_index": 0,
                        "uris": [shared_doc.resolve().as_uri()],
                        "wait": True,
                    },
                )
            msg_id = say_res["message_id"]
            self.assertTrue(msg_id.startswith("msg-"))
            self.assertIs(say_res["has_shared_artifact"], True)

            records_now = life_obj.chats.read("main")
            user_rows = [r for r in records_now if r.get("event") == "user"]
            error_rows = [r for r in records_now if r.get("event") == "error"]
            self.assertEqual(len(user_rows), 1)
            self.assertGreaterEqual(len(error_rows), 1)
            self.assertEqual(user_rows[0]["id"], msg_id)
            self.assertEqual(user_rows[0]["message_id"], msg_id)
            self.assertEqual(user_rows[0]["source_moment_id"], mid)
            self.assertIs(user_rows[0]["has_shared_artifact"], True)

        finally:
            life_obj.close()
            life_obj.chats.close()

        # Fresh SQLite reopen after refresh/restart still returns the exact msg-<12hex> user row.
        reopened = Chats(ident)
        try:
            reopened_users = [r for r in reopened.read("main") if r.get("event") == "user"]
            self.assertEqual(len(reopened_users), 1)
            self.assertEqual(reopened_users[0]["id"], msg_id)
            self.assertEqual(reopened_users[0]["message_id"], msg_id)
            self.assertEqual(reopened_users[0]["source_moment_id"], mid)
            self.assertIs(reopened_users[0]["has_shared_artifact"], True)
        finally:
            reopened.close()

    def test_say_followed_by_real_session_turn_writes_single_user_row_without_duplication(
        self,
    ) -> None:
        from harness.runtime.decision.model import ChatReply
        from harness_agent.runtime.life import Life

        def _StubModelReply(text: str) -> ChatReply:  # the real reply type, so the stub cannot drift
            return ChatReply(text=text, usage={"input_tokens": 12, "output_tokens": 6, "cost_usd": 0.0},
                             seconds=0.01)

        class _StubChatModel:
            model = "stub-scripted"
            images = False
            uses_native_tools = False

            def __init__(self, replies: list[str]) -> None:
                self._replies = list(replies)
                self.calls = 0

            def complete(self, system: str, messages: list[dict[str, Any]]) -> ChatReply:
                del system, messages
                idx = min(self.calls, len(self._replies) - 1)
                self.calls += 1
                return _StubModelReply(self._replies[idx])

        agents_dir = self.root / "agents_dedup"
        ident = state.create("astra-dedup", display="Astra", root=agents_dir)
        stub_model = _StubChatModel(["收到明暗对比反馈", "直调回复也正常"])
        life_obj = Life(
            ident,
            model=lambda *_a, **_kw: stub_model,
            clock=self.clock,
            orient_on_start=False,
        )
        server = SimpleNamespace(_w2a_moments_store=self.store)
        try:
            pub = self.store.publish(ident.id, text="真实 Session 去重联测")
            mid = pub["moment_id"]

            with mock.patch.object(agent_host, "_life", return_value=life_obj):
                say_res = agent_host.say(
                    server,
                    {
                        "identity": ident.id,
                        "chat": "main",
                        "text": "真实 Session 跑通绝不双写 user 行",
                        "source_moment_id": mid,
                        "burst_id": "dedup-burst-1",
                        "burst_index": 0,
                        "wait": True,
                    },
                )
            self.assertEqual(say_res["answer"], "收到明暗对比反馈")
            msg_id = say_res["message_id"]
            self.assertTrue(msg_id.startswith("msg-"))

            rows = life_obj.chats.read("main")
            user_rows = [r for r in rows if r.get("event") == "user"]
            reply_rows = [r for r in rows if r.get("event") == "reply"]
            self.assertEqual(len(user_rows), 1)
            self.assertEqual(len(reply_rows), 1)
            self.assertEqual(user_rows[0]["id"], msg_id)
            self.assertEqual(user_rows[0]["message_id"], msg_id)
            self.assertEqual(user_rows[0]["source_moment_id"], mid)
            self.assertEqual(user_rows[0]["burst_id"], "dedup-burst-1")
            self.assertEqual(user_rows[0]["burst_index"], 0)
            self.assertEqual(user_rows[0]["msg_index"], 0)

            # Direct Life.say / Session.turn without host.say still writes its user row normally.
            direct_res = life_obj.say("main", "不经 host.say 直接发送", wait=True)
            self.assertEqual(direct_res["answer"], "直调回复也正常")
            rows_after = life_obj.chats.read("main")
            self.assertEqual(len([r for r in rows_after if r.get("event") == "user"]), 2)
            self.assertEqual(len([r for r in rows_after if r.get("event") == "reply"]), 2)
        finally:
            life_obj.close()
            life_obj.chats.close()


class CommonsSingleRoomAclAndWorkspaceTests(unittest.TestCase):
    """Contract §2.4: atomic explicit rooms, workspace binding, ACLs, and global member isolation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = _Clock()
        self.space = CommonsSpace(self.root / "commons", clock=self.clock)
        self.space.register_member("carbon", "Carbon")
        self.space.register_member("astra", "Astra")
        self.space.register_member("opus", "Opus")
        self.space.register_member("fable", "Fable")
        self.server = SimpleNamespace(
            background={"agent": SimpleNamespace(get_commons=lambda: self.space)}
        )

    def tearDown(self) -> None:
        self.space.close()
        self._tmp.cleanup()

    def test_atomic_explicit_room_creation_acl_enforcement_and_global_member_isolation(self) -> None:
        initial_global_ids = [m["id"] for m in self.space.members()]

        created = agent_host.commons(
            self.server,
            {
                "action": "create_room",
                "actor_id": "carbon",
                "room": "w2-review",
                "title": "W2 Review",
                "members": ["carbon", "astra"],
                "workspace": "  harness-policy  ",
            },
        )
        self.assertTrue(created["ok"])
        self.assertEqual(created["membership_mode"], "explicit")
        self.assertEqual(created["members"], ["carbon", "astra"])
        self.assertEqual(created["workspace"], "harness-policy")
        self.assertTrue(created["can_manage"])

        # Default #lounge remains open_default and visible to non-member fable.
        fable_view = agent_host.commons(self.server, {"actor_id": "fable"})
        self.assertEqual(
            fable_view["capabilities"],
            {"room_membership": True, "room_workspace": True},
        )
        fable_room_ids = [r["id"] for r in fable_view["rooms"]]
        self.assertIn("lounge", fable_room_ids)
        self.assertNotIn("w2-review", fable_room_ids)

        # Non-member fable is refused on room_info, read_room, send, react, delete_message.
        for bad_call in (
            {"action": "room_info", "room": "w2-review", "actor_id": "fable"},
            {"action": "send", "room": "w2-review", "text": "peek", "actor_id": "fable"},
            {"action": "react", "room": "w2-review", "reaction": "ok", "actor_id": "fable"},
            {"action": "delete_message", "room": "w2-review", "message_id": "m1", "actor_id": "fable"},
        ):
            with self.subTest(bad_call=bad_call), self.assertRaises(Problem) as ctx:
                agent_host.commons(self.server, bad_call)
            self.assertEqual(ctx.exception.code, "forbidden")

        with self.assertRaises(CommonsAccessError):
            self.space.read_room("w2-review", actor_id="fable")

        # Member astra can read & post, sees can_manage=False, and cannot alter members or workspace.
        astra_info = agent_host.commons(
            self.server,
            {"action": "room_info", "room": "w2-review", "actor_id": "astra"},
        )
        self.assertFalse(astra_info["can_manage"])
        sent = agent_host.commons(
            self.server,
            {"action": "send", "room": "w2-review", "text": "UI-2 ready", "actor_id": "astra"},
        )
        self.assertTrue(sent["ok"])
        self.assertIs(sent["has_shared_artifact"], False)
        self.assertIs(sent["message"]["has_shared_artifact"], False)

        sent_with_art = agent_host.commons(
            self.server,
            {
                "action": "send",
                "room": "w2-review",
                "text": "attached spec",
                "actor_id": "carbon",
                "uris": [(self.root / "spec.md").resolve().as_uri()],
            },
        )
        self.assertIs(sent_with_art["has_shared_artifact"], True)
        self.assertIs(sent_with_art["message"]["has_shared_artifact"], True)
        room_listing = agent_host.commons(self.server, {"room": "w2-review", "actor_id": "carbon"})
        self.assertEqual(
            [m["has_shared_artifact"] for m in room_listing["messages"]],
            [False, True],
        )

        for unauthorized_mgmt in (
            {"action": "add_room_member", "room": "w2-review", "member_id": "opus", "actor_id": "astra"},
            {"action": "remove_room_member", "room": "w2-review", "member_id": "carbon", "actor_id": "astra"},
            {"action": "set_room_workspace", "room": "w2-review", "workspace": "other", "actor_id": "astra"},
            {"action": "rename_room", "room": "w2-review", "title": "Hijack", "actor_id": "astra"},
            {"action": "delete_room", "room": "w2-review", "actor_id": "astra"},
        ):
            with self.subTest(mgmt=unauthorized_mgmt), self.assertRaises(Problem) as ctx:
                agent_host.commons(self.server, unauthorized_mgmt)
            self.assertEqual(ctx.exception.code, "forbidden")

        # Creator carbon adds opus, owner removes astra and unbinds workspace via "".
        added = agent_host.commons(
            self.server,
            {"action": "add_room_member", "room": "w2-review", "member_id": "opus", "actor_id": "carbon"},
        )
        self.assertEqual(added["members"], ["carbon", "astra", "opus"])

        removed = agent_host.commons(
            self.server,
            {"action": "remove_room_member", "room": "w2-review", "member_id": "astra", "actor_id": "owner"},
        )
        self.assertEqual(removed["members"], ["carbon", "opus"])

        unbound = agent_host.commons(
            self.server,
            {"action": "set_room_workspace", "room": "w2-review", "workspace": "   ", "actor_id": "owner"},
        )
        self.assertIsNone(unbound["workspace"])

        # Global resident directory must remain completely untouched by single-room edits.
        self.assertEqual([m["id"] for m in self.space.members()], initial_global_ids)

        # Disk persistence check across fresh CommonsSpace reload.
        reloaded = CommonsSpace(self.root / "commons", clock=self.clock)
        try:
            info_reloaded = reloaded.room_info("w2-review", actor_id="carbon")
            self.assertEqual(info_reloaded["membership_mode"], "explicit")
            self.assertEqual(info_reloaded["members"], ["carbon", "opus"])
            self.assertIsNone(info_reloaded["workspace"])
            with self.assertRaises(CommonsAccessError):
                reloaded.read_room("w2-review", actor_id="astra")
        finally:
            reloaded.close()

    def test_explicit_room_can_read_flag_and_non_member_manager_activity_redaction(self) -> None:
        self.space.register_member("reed", "Reed")
        self.space.register_member("luna", "Luna")
        created_ts = self.clock()

        created = agent_host.commons(
            self.server,
            {
                "action": "create_room",
                "actor_id": "reed",
                "room": "peers",
                "title": "Peers Only",
                "members": ["reed", "luna"],
                "workspace": "harness-policy",
            },
        )
        self.assertTrue(created["ok"])
        self.assertTrue(created["can_manage"])
        self.assertTrue(created["can_read"])
        self.assertTrue(created["room"]["can_read"])

        self.clock.advance(42.0)
        msg_res = agent_host.commons(
            self.server,
            {
                "action": "send",
                "actor_id": "reed",
                "owner_name": "Reed",
                "room": "peers",
                "text": "TOP_SECRET_PEER_SUMMARY",
            },
        )
        msg_ts = msg_res["message"]["time"]
        self.assertGreater(msg_ts, created_ts)

        # Unauthenticated / empty actor_id must NOT bypass explicit room membership.
        for empty_actor in (None, ""):
            self.assertNotIn(
                "peers",
                [r["id"] for r in self.space.list_rooms(actor_id=empty_actor)],
            )
            with self.assertRaises(CommonsAccessError):
                self.space.read_room("peers", actor_id=empty_actor)
            with self.assertRaises(CommonsAccessError):
                self.space.room_info("peers", actor_id=empty_actor)
            with self.assertRaises(CommonsAccessError):
                self.space.ensure_room("peers", actor_id=empty_actor)

        # Owner has management rights (can_manage=True) but is NOT in explicit members:
        # can_read MUST be False and 100% of message activity MUST be redacted to 0-message defaults!
        owner_rooms = self.space.list_rooms(actor_id="owner")
        lounge_row = next(r for r in owner_rooms if r["id"] == "lounge")
        peers_row = next(r for r in owner_rooms if r["id"] == "peers")
        self.assertTrue(lounge_row["can_read"])
        self.assertTrue(peers_row["can_manage"])
        self.assertFalse(peers_row["can_read"])
        self.assertEqual(peers_row["members"], ["reed", "luna"])
        self.assertEqual(peers_row["workspace"], "harness-policy")
        self.assertEqual(peers_row["message_count"], 0)
        self.assertEqual(peers_row["last_at"], created_ts)
        self.assertIsNone(peers_row["last_speaker"])
        self.assertEqual(peers_row["last_preview"], "")
        self.assertNotIn("high_seq", peers_row)
        self.assertNotIn("TOP_SECRET_PEER_SUMMARY", json.dumps(owner_rooms))

        owner_info = self.space.room_info("peers", actor_id="owner")
        self.assertTrue(owner_info["can_manage"])
        self.assertFalse(owner_info["can_read"])
        self.assertNotIn("high_seq", owner_info)

        # A deleted message leaves its seq in the room metadata (high_seq): members see it, the
        # non-member manager must not, or deletions would leak the room's activity.
        doomed = agent_host.commons(
            self.server,
            {"action": "send", "actor_id": "reed", "owner_name": "Reed", "room": "peers", "text": "to delete"},
        )
        self.space.delete_message("peers", doomed["message"]["id"], actor_id="reed")
        self.assertGreater(self.space.room_info("peers", actor_id="reed").get("high_seq", 0), 0)
        self.assertNotIn("high_seq", self.space.room_info("peers", actor_id="owner"))
        self.assertNotIn("high_seq", next(r for r in self.space.list_rooms(actor_id="owner") if r["id"] == "peers"))
        self.assertEqual(
            self.space.room_relay_state("peers", identity_id="owner"),
            {"status": "empty", "new_after_me": 0, "addressed_after_me": 0, "summary": ""},
        )

        # Host GET without room selects readable #lounge while listing redacted peers;
        # explicit GET ?room=peers for non-member owner raises forbidden!
        owner_overview = agent_host.commons(self.server, {"actor_id": "owner"})
        self.assertEqual(owner_overview["room"]["id"], "lounge")
        overview_peers = next(r for r in owner_overview["rooms"] if r["id"] == "peers")
        self.assertFalse(overview_peers["can_read"])
        self.assertEqual(overview_peers["last_preview"], "")
        with self.assertRaises(Problem) as ctx_forbid:
            agent_host.commons(self.server, {"room": "peers", "actor_id": "owner"})
        self.assertEqual(ctx_forbid.exception.code, "forbidden")

        # Adding owner makes can_read=True and reveals activity; removing owner redacts again!
        added_owner = agent_host.commons(
            self.server,
            {"action": "add_room_member", "room": "peers", "member_id": "owner", "actor_id": "owner"},
        )
        self.assertTrue(added_owner["can_manage"])
        self.assertTrue(added_owner["can_read"])
        peers_readable = next(r for r in added_owner["rooms"] if r["id"] == "peers")
        self.assertTrue(peers_readable["can_read"])
        self.assertEqual(peers_readable["message_count"], 1)
        self.assertEqual(peers_readable["last_speaker"], "Reed")
        self.assertEqual(peers_readable["last_preview"], "TOP_SECRET_PEER_SUMMARY")
        self.assertEqual(peers_readable["last_at"], msg_ts)

        removed_owner = agent_host.commons(
            self.server,
            {"action": "remove_room_member", "room": "peers", "member_id": "owner", "actor_id": "owner"},
        )
        self.assertTrue(removed_owner["can_manage"])
        self.assertFalse(removed_owner["can_read"])
        peers_redacted_again = next(r for r in removed_owner["rooms"] if r["id"] == "peers")
        self.assertFalse(peers_redacted_again["can_read"])
        self.assertEqual(peers_redacted_again["message_count"], 0)
        self.assertEqual(peers_redacted_again["last_at"], created_ts)
        self.assertIsNone(peers_redacted_again["last_speaker"])
        self.assertEqual(peers_redacted_again["last_preview"], "")

    def test_same_life_instance_revocation_immediately_hides_room_and_denies_all_room_ops(
        self,
    ) -> None:
        from harness_agent.runtime.life import Life

        agents_dir = self.root / "agents_live_revoke"
        reed_ident = state.create("reed", display="Reed", root=agents_dir)
        luna_ident = state.create("luna", display="Luna", root=agents_dir)
        carbon_ident = state.create("carbon", display="Carbon", root=agents_dir)

        commons_dir = self.root / "commons_live_revoke"
        # Use separate CommonsSpace instances pointing at the exact same directory to mirror
        # an HTTP host endpoint mutating rooms.json while an already-running Life holds its instance!
        http_space = CommonsSpace(commons_dir, clock=self.clock)
        reed_space = CommonsSpace(commons_dir, clock=self.clock)
        luna_space = CommonsSpace(commons_dir, clock=self.clock)
        carbon_space = CommonsSpace(commons_dir, clock=self.clock)

        reed_life = Life(
            reed_ident,
            clock=self.clock,
            orient_on_start=False,
            commons_space=reed_space,
        )
        luna_life = Life(
            luna_ident,
            clock=self.clock,
            orient_on_start=False,
            commons_space=luna_space,
        )
        carbon_life = Life(
            carbon_ident,
            clock=self.clock,
            orient_on_start=False,
            commons_space=carbon_space,
        )
        try:
            # 1. Reed creates restricted room `peers` (members=["reed", "luna"]) via Life commons_action.
            create_res = reed_life.commons_action(
                "main",
                {
                    "op": "create_room",
                    "room": "peers",
                    "title": "Peers Restricted",
                    "members": ["reed", "luna"],
                },
            )
            self.assertTrue(create_res["ok"])
            self.assertEqual(create_res["room"]["creator"], "reed")
            self.assertEqual(create_res["room"]["members"], ["reed", "luna"])

            # Reed posts a test share message and a shared file via HTTP CommonsSpace.
            shared_msg = http_space.post_message(
                "peers",
                "peer-only test share before revocation",
                sender_id="reed",
                sender_name="Reed",
            )
            shared_msg_id = shared_msg["id"]
            http_space.write_file(
                "peers/notes.md",
                "initial peer note",
                sender_id="luna",
                sender_name="Luna",
            )

            room_seat = "place-commons-room-peers"
            luna_life.chats.ensure(
                room_seat,
                kind="place",
                title="Commons · #Peers Restricted",
                place="commons",
                thing="room:peers",
            )

            # 2. While Luna is a member, Luna's Life lists `peers`, reads the exact message ID,
            #    and succeeds across all 4 file-op contexts (i..iv); non-member Carbon is denied.
            luna_rooms_before = luna_life.commons_action("main", {"op": "rooms"})["rooms"]
            luna_peers_before = next(
                (r for r in luna_rooms_before if r["id"] == "peers"),
                None,
            )
            self.assertIsNotNone(luna_peers_before)
            assert luna_peers_before is not None
            self.assertTrue(luna_peers_before["can_read"])
            self.assertEqual(luna_peers_before["message_count"], 1)

            luna_read_before = luna_life.commons_action(
                "main",
                {"op": "read", "room": "peers"},
            )
            self.assertEqual(
                [m["id"] for m in luna_read_before["messages"]],
                [shared_msg_id],
            )

            for ctx_chat, ctx_extra in (
                (room_seat, {"room": "peers"}),  # (i) in-room explicit room
                (room_seat, {}),                 # (ii) in-room omitted room
                ("main", {"room": "peers"}),     # (iii) private main explicit room
                ("main", {}),                    # (iv) private main omitted room (global control)
            ):
                self.assertIn(
                    "peers/notes.md",
                    [
                        f["path"]
                        for f in luna_life.commons_action(
                            ctx_chat, {"op": "files", **ctx_extra}
                        )["files"]
                    ],
                )
                rf_ok = luna_life.commons_action(
                    ctx_chat, {"op": "read_file", "path": "peers/notes.md", **ctx_extra}
                )
                self.assertTrue(rf_ok.get("ok"))

            carbon_rooms = carbon_life.commons_action("main", {"op": "rooms"})["rooms"]
            self.assertNotIn("peers", [r["id"] for r in carbon_rooms])
            carbon_read = carbon_life.commons_action("main", {"op": "read", "room": "peers"})
            self.assertFalse(carbon_read.get("ok", True))
            self.assertIn("not a member", str(carbon_read.get("error") or ""))

            # 3. Reed removes Luna via HTTP CommonsSpace (`remove_room_member`).
            rev_res = http_space.remove_room_member("peers", "luna", actor_id="reed")
            self.assertEqual(rev_res["members"], ["reed"])
            self.assertNotIn("peers", [r["id"] for r in http_space.list_rooms(actor_id="luna")])

            # 4. Pause queue consumption (`luna_life.pause()`) per #808 and verify on the
            #    EXACT SAME already-running `luna_life` instance:
            #    - `rooms` immediately stops listing `peers`
            #    - `read` & `room_info` deny access
            #    - `send` & `react` from private `main` specify `room="peers"` reject BEFORE
            #      enqueueing (pending queue delta == 0, waiting delta == 0, room msg delta == 0!)
            #    - room-seat `send` / `react` deny access
            #    - file ops (`files`, `read_file`, `write_file`, `delete_file`) reject in contexts
            #      (i), (ii), (iii) with 0 queue delta, while global control (iv) stays allowed!
            luna_life.pause()
            queued_before = len(luna_life._queued)
            seat_q_before = len(luna_life.queues.get(room_seat) or ())
            waiting_before = len(luna_life.waiting.get(room_seat) or ())
            handoffs_before = len(luna_life._pending_room_handoffs.get(room_seat) or ())
            seat_records_before = len(luna_life.chats.read(room_seat))
            room_msgs_before = len(http_space.read_room("peers", actor_id="reed")["messages"])

            luna_rooms_after = luna_life.commons_action("main", {"op": "rooms"})["rooms"]
            self.assertNotIn("peers", [r["id"] for r in luna_rooms_after])

            luna_read_after = luna_life.commons_action(
                "main",
                {"op": "read", "room": "peers"},
            )
            self.assertNotIn("messages", luna_read_after)
            self.assertFalse(luna_read_after.get("ok", True))
            self.assertIn("not a member", str(luna_read_after.get("error") or ""))
            self.assertNotIn("peer-only test share", json.dumps(luna_read_after))

            luna_info_after = luna_life.commons_action(
                "main",
                {"op": "room_info", "room": "peers"},
            )
            self.assertFalse(luna_info_after.get("ok", True))
            self.assertIn("error", luna_info_after)

            luna_ws_send = luna_life.commons_action(
                "main",
                {"op": "send", "room": "peers", "text": "attempt from main after revoke"},
            )
            self.assertFalse(luna_ws_send.get("ok", True))
            self.assertIn("not a member", str(luna_ws_send.get("error") or ""))

            luna_ws_react = luna_life.commons_action(
                "main",
                {"op": "react", "room": "peers", "message_id": shared_msg_id, "reaction": "ok"},
            )
            self.assertFalse(luna_ws_react.get("ok", True))
            self.assertIn("not a member", str(luna_ws_react.get("error") or ""))

            for seat_res in (
                luna_life.commons_action(
                    room_seat,
                    {"op": "send", "room": "peers", "text": "attempt in seat after revoke"},
                ),
                luna_life.send_message(room_seat, {"text": "direct send after revoke"}),
                luna_life.commons_action(
                    room_seat,
                    {"op": "react", "room": "peers", "message_id": shared_msg_id, "reaction": "ok"},
                ),
                luna_life.react_message(
                    room_seat,
                    {"message_id": shared_msg_id, "reaction": "ok"},
                ),
            ):
                self.assertFalse(seat_res.get("ok", True))
                self.assertIn("not a member", str(seat_res.get("error") or ""))

            # File ops in contexts (i), (ii), and (iii) MUST all reject after revocation!
            for denied_chat, denied_extra in (
                (room_seat, {"room": "peers"}),  # (i) in-room explicit room
                (room_seat, {}),                 # (ii) in-room omitted room
                ("main", {"room": "peers"}),     # (iii) private main explicit room
            ):
                for file_req in (
                    {"op": "files", **denied_extra},
                    {"op": "read_file", "path": "peers/notes.md", **denied_extra},
                    {
                        "op": "write_file",
                        "path": "peers/notes.md",
                        "content": "\nblocked",
                        "append": True,
                        **denied_extra,
                    },
                    {"op": "delete_file", "path": "peers/notes.md", **denied_extra},
                ):
                    f_res = luna_life.commons_action(denied_chat, file_req)
                    self.assertFalse(f_res.get("ok", True), (denied_chat, file_req, f_res))
                    self.assertIn("not a member", str(f_res.get("error") or ""))

            # Strict pre-enqueue zero-delta assertions (#808)!
            self.assertEqual(len(luna_life._queued), queued_before)
            self.assertEqual(len(luna_life.queues.get(room_seat) or ()), seat_q_before)
            self.assertEqual(len(luna_life.waiting.get(room_seat) or ()), waiting_before)
            self.assertEqual(len(luna_life._pending_room_handoffs.get(room_seat) or ()), handoffs_before)
            self.assertEqual(len(luna_life.chats.read(room_seat)), seat_records_before)
            self.assertEqual(
                len(http_space.read_room("peers", actor_id="reed")["messages"]),
                room_msgs_before,
            )

            # A restricted room another instance creates after this Life last synced is refused
            # before enqueueing too: the pre-enqueue check must read the roster from disk, not
            # treat a room missing from its stale cache as open.
            http_space.ensure_room("inner", "Inner", creator_id="reed", actor_id="reed", members=["reed"])
            for main_req in (
                {"op": "send", "room": "inner", "text": "into a room created behind my back"},
                {"op": "files", "room": "inner"},
            ):
                late_res = luna_life.commons_action("main", main_req)
                self.assertFalse(late_res.get("ok", True), (main_req, late_res))
                self.assertIn("not a member", str(late_res.get("error") or ""))
            self.assertEqual(len(luna_life._queued), queued_before)
            self.assertEqual(len(http_space.read_room("inner", actor_id="reed")["messages"]), 0)

            # Context (iv) global control: private `main` WITHOUT `room` still accesses global files!
            global_files = luna_life.commons_action("main", {"op": "files"})
            self.assertIn("peers/notes.md", [f["path"] for f in global_files["files"]])
            global_read = luna_life.commons_action(
                "main", {"op": "read_file", "path": "peers/notes.md"}
            )
            self.assertTrue(global_read["ok"])
            global_write = luna_life.commons_action(
                "main",
                {
                    "op": "write_file",
                    "path": "global/status.md",
                    "content": "global workspace file ok",
                },
            )
            self.assertTrue(global_write["ok"])
            global_del = luna_life.commons_action(
                "main",
                {"op": "delete_file", "path": "global/status.md"},
            )
            self.assertTrue(global_del["ok"])

            # 5. Re-add Luna via HTTP CommonsSpace -> same `luna_life` immediately regains access!
            readd_res = http_space.add_room_member("peers", "luna", actor_id="reed")
            self.assertEqual(readd_res["members"], ["reed", "luna"])
            self.assertIn(
                "peers",
                [r["id"] for r in luna_life.commons_action("main", {"op": "rooms"})["rooms"]],
            )
            self.assertEqual(
                [
                    m["id"]
                    for m in luna_life.commons_action(
                        "main", {"op": "read", "room": "peers"}
                    )["messages"]
                ],
                [shared_msg_id],
            )
            readd_read_file = luna_life.commons_action(
                "main",
                {"op": "read_file", "room": "peers", "path": "peers/notes.md"},
            )
            self.assertTrue(readd_read_file["ok"])
            readd_ws_send = luna_life.commons_action(
                "main",
                {"op": "send", "room": "peers", "text": "back in peers after re-add"},
            )
            self.assertTrue(readd_ws_send["ok"])
            self.assertTrue(readd_ws_send["routed_to_room_seat"])
        finally:
            for lf in (reed_life, luna_life, carbon_life):
                lf.close()
                lf.chats.close()
            for sp in (http_space, reed_space, luna_space, carbon_space):
                sp.close()


class IdentityM3IrisPersistenceAndProjectionTests(unittest.TestCase):
    """Contract §2.6 + #756/#757: M3 Ed25519 avatar_iris.json persistence, tamper checks, and non-default mount projection."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.agents_dir = Path(self._tmp.name) / "agents"
        self._patcher = mock.patch.object(state, "agents_root", lambda root=None: Path(root) if root else self.agents_dir)
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def test_identity_creation_legacy_migration_and_tamper_rejection(self) -> None:
        ident = state.create("neon", display="Neon", root=self.agents_dir)
        iris_file = ident.directory / "avatar_iris.json"
        self.assertTrue(iris_file.is_file())
        raw_text = iris_file.read_text(encoding="utf-8")
        self.assertNotIn('"seed"', raw_text)

        info = ident.avatar_info()
        self.assertEqual(info["avatar_source"], "generated")
        self.assertEqual(info["iris_mounts"], [])
        skin = IrisSkin.from_dict(info["iris_skin"])
        self.assertTrue(verify_iris_skin(skin))
        self.assertEqual(skin.pubkey_hex, ident.public_key.hex())

        # Legacy identity with plain uploaded PNG vs recipe-chunk generated PNG.
        legacy_up = state.create("legacy-up", root=self.agents_dir)
        (legacy_up.directory / "avatar_iris.json").unlink()
        (legacy_up.directory / "avatar.png").write_bytes(_make_png_bytes())
        reopened_up = state.Identity("legacy-up", root=self.agents_dir, create=False)
        self.assertEqual(reopened_up.avatar_info()["avatar_source"], "uploaded")

        legacy_gen = state.create("legacy-gen", root=self.agents_dir)
        (legacy_gen.directory / "avatar_iris.json").unlink()
        (legacy_gen.directory / "avatar.png").write_bytes(
            _make_png_bytes(recipe={"version": 1, "preset": "studio"})
        )
        reopened_gen = state.Identity("legacy-gen", root=self.agents_dir, create=False)
        self.assertEqual(reopened_gen.avatar_info()["avatar_source"], "generated")

        # Reject tampered skin signature and wrong-owner asset via host.api["avatar"].
        bad_skin = dict(info["iris_skin"])
        bad_skin["sig_hex"] = "0" * 128
        with self.assertRaises(Problem) as ctx_skin:
            agent_host.avatar(None, {"identity": "neon", "iris_skin": bad_skin})
        self.assertEqual(ctx_skin.exception.code, "invalid_avatar")

        other_seed, _ = generate_keypair()
        foreign_asset = mint_asset(
            other_seed,
            asset_id="foreignHat",
            descriptor={
                "layers": [
                    {
                        "z": -10.0,
                        "shapes": [
                            {"kind": "ellipse", "fill": "#336699", "cx": 0.0, "cy": 0.0, "rx": 80.0, "ry": 80.0}
                        ],
                    }
                ]
            },
        )
        self.assertTrue(verify_asset(foreign_asset))
        foreign_mount = MountSpec(
            asset_id="foreignHat",
            frame_name=skin.skeleton_3d.names[0],
        )
        with self.assertRaises(Problem) as ctx_foreign:
            agent_host.avatar(
                None,
                {
                    "identity": "neon",
                    "iris_mounts": [
                        {"asset": foreign_asset.to_dict(), "mount": foreign_mount.to_dict()}
                    ],
                },
            )
        self.assertEqual(ctx_foreign.exception.code, "invalid_avatar")

    def test_non_default_mount_transform_and_opacity_round_trip_matches_project_iris_embodiment(
        self,
    ) -> None:
        ident = state.create("astra-bot", display="Astra Bot", root=self.agents_dir)
        seed_bytes = ident._ed25519_seed_bytes()
        skin = create_iris_skin(seed_bytes)
        self.assertEqual(skin.pubkey_hex, ident.public_key.hex())

        # Mint a real M3 structured-geometry backing hood asset owned by this identity's Ed25519 key.
        hood_asset = mint_asset(
            seed_bytes,
            asset_id="studioHood",
            descriptor={
                "recipe": {"recipe_id": "studio.hood", "recipe_version": "1.0.0"},
                "layers": [
                    {
                        "z": -20.0,
                        "opacity": 0.95,
                        "shapes": [
                            {
                                "kind": "ellipse",
                                "fill": "#1e293b",
                                "cx": 0.0,
                                "cy": -4.0,
                                "rx": 180.0,
                                "ry": 165.0,
                            }
                        ],
                    }
                ],
            },
        )

        # Pick a valid skeleton frame and non-default Sim3Transform + opacity + blend_mode (#756/#757).
        non_root_frames = [n for n in skin.skeleton_3d.names if n not in skin.skeleton_3d.optical_frames]
        chosen_frame = non_root_frames[-1]
        custom_spec = MountSpec(
            asset_id="studioHood",
            frame_name=chosen_frame,
            transform=Sim3Transform(
                x=0.18,
                y=-0.12,
                z=0.05,
                rx_deg=4.5,
                ry_deg=-6.0,
                rz_deg=18.25,
                scale=1.22,
            ),
            opacity=0.82,
            blend_mode="screen",
        )
        default_spec = MountSpec(asset_id="studioHood", frame_name=skin.skeleton_3d.names[0])

        expected_state = mount_asset(SkinMountState(skin=skin, mounts=()), hood_asset, custom_spec)
        default_state = mount_asset(SkinMountState(skin=skin, mounts=()), hood_asset, default_spec)
        phys = {"target": "projected_2d", "viewport_px": 256, "theme": "dark"}
        expected_frame = project_iris_embodiment(expected_state.to_dict(), phys)
        default_frame = project_iris_embodiment(default_state.to_dict(), phys)
        self.assertNotEqual(expected_frame["projection_hash"], default_frame["projection_hash"])

        # Save via host.api["avatar"] using SkinMountState.to_dict()["mounts"].
        saved = agent_host.avatar(
            None,
            {
                "identity": "astra-bot",
                "avatar_source": "generated",
                "iris_skin": skin.to_dict(),
                "iris_mounts": expected_state.to_dict()["mounts"],
            },
        )
        self.assertEqual(saved["avatar_source"], "generated")
        self.assertEqual(len(saved["iris_mounts"]), 1)

        # Fresh Identity reload + host.api["identities"] readback -> assemble frontend SkinMountState dict.
        rows = agent_host.identities(None, {})
        bot_row = next(r for r in rows if r["id"] == "astra-bot")
        self.assertEqual(bot_row["avatar_source"], "generated")
        reconstructed_payload = {
            "schema": "skin-mount-v2",
            "skin": bot_row["iris_skin"],
            "mounts": bot_row["iris_mounts"],
        }
        reloaded_frame = project_iris_embodiment(reconstructed_payload, phys)
        self.assertEqual(reloaded_frame["projection_hash"], expected_frame["projection_hash"])
        self.assertEqual(reloaded_frame["layers"], expected_frame["layers"])


class ArtifactPreviewTests(unittest.TestCase):
    """The owner's artifact_preview: one source by its id, never a path, never a room the owner is not in."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.commons = CommonsSpace(self.root / "commons", clock=_Clock())
        self.commons.register_member("carbon", "Carbon")
        self.commons.register_member("opus", "Opus")
        self.moments = MomentsStore(self.root / "moments", clock=_Clock())
        self.server = SimpleNamespace(
            _w2a_moments_store=self.moments,
            background={"agent": SimpleNamespace(get_commons=lambda: self.commons)},
        )

    def tearDown(self) -> None:
        self.commons.close()
        self._tmp.cleanup()

    def test_rejects_raw_paths_and_missing_or_dual_sources(self) -> None:
        for bad_req in (
            {},
            {"uri": "file:///notes.txt"},
            {"path": "notes.txt"},
            {"moment_id": "mom-1", "uri": "file:///notes.txt"},
            {"moment_id": "mom-1", "message_id": "seq:1"},
        ):
            with self.subTest(bad_req=bad_req), self.assertRaises(Problem) as ctx:
                agent_host.artifact_preview(self.server, bad_req)
            self.assertEqual(ctx.exception.code, "bad_request")

    def test_names_the_shared_file_of_a_moment_and_says_no_preview_is_available(self) -> None:
        uri = (self.root / "architecture.txt").resolve().as_uri()
        moment_id = self.moments.publish("carbon", text="notes", source_ref=uri)["moment_id"]
        found = agent_host.artifact_preview(self.server, {"moment_id": moment_id})
        self.assertEqual((found["ok"], found["available"], found["error"], found["canonical_uri"]),
                         (False, False, "browser_object_unavailable", uri))
        missing = agent_host.artifact_preview(self.server, {"moment_id": "mom-missing"})
        self.assertIs(missing["available"], False)
        self.assertIsNone(missing["canonical_uri"])

    def test_a_message_of_a_room_without_the_owner_is_forbidden(self) -> None:
        self.commons.create_room("peer-lab", "Peer Lab", creator_id="carbon", members=["carbon", "opus"])
        closed = self.commons.post_message("peer-lab", "peer-only draft", sender_id="carbon", sender_name="Carbon")
        opened = self.commons.post_message("general", "for everyone", sender_id="carbon", sender_name="Carbon")
        for request in ({"message_id": closed["id"]}, {"message_id": "msg-unknown", "chat": "room:peer-lab"}):
            with self.subTest(request=request):
                self.assertIn("forbidden", agent_host.artifact_preview(self.server, request)["error"])
        self.assertEqual(agent_host.artifact_preview(self.server, {"message_id": opened["id"]})["error"],
                         "browser_object_unavailable")


if __name__ == "__main__":
    unittest.main()
