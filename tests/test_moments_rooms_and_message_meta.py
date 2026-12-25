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
    """Contract §2.2, §2.3: MomentsStore media validation, cursor paging, say from a post."""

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
