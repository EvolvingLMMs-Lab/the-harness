"""Tests for Ghost Bot v2 Wave 2 Slice W2A: AppWorldObject, MomentsStore,
single-room Commons ACLs & workspace bindings, DM moment metadata passthrough,
Identity M3 Ed25519 iris avatar persistence, and owner artifact_preview bridge.
"""

from __future__ import annotations

import ast
import base64
import json
import struct
import sys
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent", "packages/avatar"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from declared_action_checks import check_calls, check_form
from harness_agent import host as agent_host
from harness_agent.memory import state
from harness_agent.places.app_object import (
    APP_OBJECT_SCHEMA,
    DECLARED_ACTIONS,
    AppWorldObject,
)
from harness_agent.places.chats import Chats
from harness_agent.places.commons import CommonsAccessError, CommonsSpace
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.moments import MAX_MOMENT_IMAGE_BYTES, MomentsStore
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.open_objects import is_visible_to
from harness_agent.places.world_substrate import (
    BoundaryViolationError,
    DeclaresActions,
    SharedSubstrate,
    WorldEvent,
    declared_write,
    follow_ups,
    world_writes,
    write_follow_up_counts,
)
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


class _ReadOnlyPreviewStub:
    """Contract-faithful read-only BrowserWorldObject preview double matching W2B §3.5 / #758."""

    def __init__(self, substrate: SharedSubstrate, clock: _Clock) -> None:
        self._substrate = substrate
        self._clock = clock

    def get_shared_preview(
        self,
        *,
        viewer: str = "owner",
        moment_id: str | None = None,
        message_id: str | None = None,
        uri: str | None = None,
    ) -> dict[str, Any]:
        source_kind, source_id = ("moment", moment_id) if moment_id else ("message", message_id)
        if not source_id and not uri:
            return {"ok": False, "error": "a moment_id, message_id or uri is required"}
        share: WorldEvent | None = None
        linked: list[str] = []
        for ev in reversed(self._substrate.events_since(0)):
            payload = ev.payload or {}
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            sid = payload.get(f"{source_kind}_id") or data.get(f"{source_kind}_id")
            if sid != source_id:
                continue
            if not is_visible_to(viewer, vis=ev.vis):
                continue
            locals_ = [u for u in (*ev.uris, *ev.target_ids) if u.startswith("file:")]
            if locals_:
                share, linked = ev, locals_
                break
        if share is None:
            return {"ok": False, "error": "no visible share links an authorized local artifact"}
        try:
            path = self._substrate.resolve_uri(uri or linked[0])
            raw_text = path.read_text(encoding="utf-8")
        except (BoundaryViolationError, OSError, ValueError) as exc:
            return {"ok": False, "error": f"unreadable artifact: {exc}"}
        return {
            "ok": True,
            "viewer": viewer,
            "source_kind": source_kind,
            "source_id": source_id,
            "canonical_uri": path.as_uri(),
            "title": path.name,
            "text_excerpt": raw_text[:2000],
            "screenshot_uri": None,
            "preview_event_id": share.event_id,
            "opened_by_agent": False,
            "mime": "text/plain",
            "snapshot_mime": "text/plain; charset=utf-8",
            "headers": {"X-Content-Type-Options": "nosniff"},
            "captured_at": self._clock(),
        }


class AppWorldObjectSubstrateAndTopologyTests(unittest.TestCase):
    """Contract §1, §2.1, §2.2, §2.3, §2.5 on real SharedSubstrate + ETG + OBF."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = _Clock()
        self.personal_root = self.root / "personal"
        self.persist_dir = self.root / "world"
        self.agents_dir = self.root / "agents"
        self.ident = state.create("carbon", display="Carbon", root=self.agents_dir)
        self.chats = Chats(self.ident)
        self.moments = MomentsStore(self.root / "moments", clock=self.clock)
        self.commons = CommonsSpace(self.root / "commons", clock=self.clock)
        self.commons.register_member("carbon", "Carbon")
        self.commons.register_member("astra", "Astra")
        self.substrate = SharedSubstrate(
            self.personal_root,
            persist_dir=self.persist_dir,
            clock=self.clock,
        )
        self.topology = EventTopologyGraph(
            log_path=self.persist_dir / "topology_log.jsonl",
            clock=self.clock,
        )
        self.obf = ObjectiveBroadcastField()
        self.substrate.subscribe(self.topology.ingest_event)
        self.substrate.subscribe(self.obf.ingest_event)

        self.app_obj = AppWorldObject(
            object_id="app",
            substrate=self.substrate,
            persist_dir=self.persist_dir / "app_store",
            moments=self.moments,
            commons=self.commons,
            chats=self.chats,
            primary_agent_id="carbon",
            clock=self.clock,
        )
        spec = self.substrate.register_object(
            self.app_obj,
            caused_by={"kind": "wake", "ref_id": "wake-boot"},
        )
        self.obf.register_prior(
            spec.id,
            declared_action_count=spec.declared_action_count,
            kappa_ext=spec.kappa_ext,
            kappa_write=spec.kappa_write,
        )

    def tearDown(self) -> None:
        self.topology.close()
        self.chats.close()
        self.commons.close()
        self._tmp.cleanup()

    def test_zero_sleep_or_periodic_timers_in_w2a_modules(self) -> None:
        places_dir = _ROOT / "packages" / "agent" / "harness_agent" / "places"
        for mod_name in ("app_object.py", "moments.py"):
            source = (places_dir / mod_name).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=mod_name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(
                        node.attr,
                        {"sleep", "Timer"},
                        f"{mod_name} must not use blocking sleep or built-in periodic Timer",
                    )

    def test_spec_and_malformed_caused_by_fail_closed_with_zero_side_effects(self) -> None:
        spec = self.app_obj.spec()
        self.assertEqual(spec.id, "app")
        self.assertEqual(spec.kind, "app")
        self.assertEqual(spec.declared_action_count, len(DECLARED_ACTIONS))
        self.assertEqual(spec.kappa_ext, 1)
        self.assertEqual(spec.kappa_write, 1)

        before_events = len(self.substrate.events_since(0))
        before_msgs = len(self.app_obj.read_chat_messages("main"))

        bad_causes: list[Any] = [
            "self_wake",
            {"kind": "unknown_kind", "ref_id": "x"},
            {"kind": "wake", "ref_id": "   "},
            {"kind": "timer", "ref_id": "t-1"},
            {"kind": "timer", "ref_id": "t-1", "created_by": "none"},
            42,
        ]
        for bad in bad_causes:
            with self.subTest(bad=bad), self.assertRaises((TypeError, ValueError)):
                self.substrate.invoke_object(
                    "carbon",
                    "app",
                    "send_burst",
                    {"bubbles": ["should never persist"]},
                    caused_by=bad,
                )

        self.assertEqual(len(self.substrate.events_since(0)), before_events)
        self.assertEqual(len(self.app_obj.read_chat_messages("main")), before_msgs)

    def test_exogenous_arrivals_preserve_invariant_and_feed_h_exo_without_inflating_empowerment(
        self,
    ) -> None:
        prior_vec = self.obf.vector("app")
        prior_emp = prior_vec["empowerment"]

        for i in range(6):
            self.clock.advance(5.0)
            ev_msg = self.app_obj.ingest_incoming_message(
                sender_id="owner" if i % 2 == 0 else "astra",
                text=f"external message #{i}",
                chat_id="main" if i % 2 == 0 else "dm:astra:carbon",
            )
            self.assertEqual(ev_msg.kind, "object.exogenous")
            self.assertEqual(ev_msg.actor_id, "")
            self.assertEqual(ev_msg.action, "")
            self.assertEqual(ev_msg.action_kind, "object.exogenous")
            self.assertEqual(ev_msg.caused_by["kind"], "exogenous")
            self.assertEqual(ev_msg.payload["exogenous_kind"], "incoming_message")
            self.assertIn("participants", ev_msg.payload)
            self.assertGreaterEqual(len(ev_msg.payload["participants"]), 2)

        self.clock.advance(3.0)
        ev_mom = self.app_obj.ingest_incoming_moment(
            sender_id="astra",
            text="peer moment update",
        )
        self.assertEqual(ev_mom.kind, "object.exogenous")
        self.assertEqual(ev_mom.actor_id, "")
        self.assertEqual(ev_mom.action, "")
        self.assertEqual(ev_mom.caused_by, {"kind": "exogenous", "ref_id": ev_mom.payload["moment_id"]})
        self.assertEqual(ev_mom.payload["exogenous_kind"], "incoming_moment")

        self.obf.update_calibration("app")
        after_exo = self.obf.vector("app")
        self.assertAlmostEqual(after_exo["empowerment"], prior_emp, places=9)
        self.assertGreater(after_exo["h_exo"], 0.0)

    def test_multi_bubble_send_burst_emits_one_event_per_bubble_and_survives_reopen(self) -> None:
        mom = self.moments.publish("owner", text="周末看展")["moment"]
        self.clock.advance(10.0)

        receipt = self.substrate.invoke_object(
            "carbon",
            "app",
            "send_burst",
            {
                "chat_id": "main",
                "bubbles": ["看到你发的展讯啦", "那组装置光影很棒", "要不要顺路去喝咖啡"],
                "pacing_s": [0.0, 0.45, 0.9],
                "source_moment_id": mom["id"],
            },
            target_ids=("https://example.org/exhibit",),
            caused_by={"kind": "wake", "ref_id": "wake-burst-1"},
        )
        self.assertTrue(receipt.ok)
        self.assertTrue(receipt.data["action_key"].startswith("send_burst:main:"))
        self.assertFalse(receipt.data["has_shared_artifact"])
        bubbles = receipt.data["bubbles"]
        self.assertEqual(len(bubbles), 3)
        bubble_ids = [b["id"] for b in bubbles]
        self.assertEqual(len(set(bubble_ids)), 3)
        self.assertTrue(all(bid.startswith("msg-") for bid in bubble_ids))
        self.assertEqual([b["message_id"] for b in bubbles], bubble_ids)
        self.assertEqual([b["seq"] for b in bubbles], [1, 2, 3])
        self.assertEqual([b["burst_index"] for b in bubbles], [0, 1, 2])
        self.assertTrue(all(b["has_shared_artifact"] is False for b in bubbles))
        burst_id = receipt.data["burst_id"]
        self.assertTrue(all(b["burst_id"] == burst_id for b in bubbles))
        self.assertTrue(all(b["source_moment_id"] == mom["id"] for b in bubbles))
        self.assertTrue(all("owner" in b["participants"] and "carbon" in b["participants"] for b in bubbles))

        # Audit events.jsonl directly: 1 WorldEvent per bubble, each tracing back to wake-burst-1,
        # and caller reference target_ids must NOT pollute WorldEvent.uris (#767).
        events_log = (self.persist_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        parsed_events = [json.loads(line) for line in events_log if line.strip()]
        bubble_events = [
            e
            for e in parsed_events
            if e.get("action") in ("send_burst", "send_bubble")
        ]
        self.assertEqual(len(bubble_events), 3)
        for bev in bubble_events:
            self.assertEqual(bev["uris"], [])
            self.assertIn("https://example.org/exhibit", bev["target_ids"])
        self.assertEqual(
            [
                (e["payload"].get("data") or {}).get("id") or e["payload"].get("id")
                for e in bubble_events
            ],
            bubble_ids,
        )
        self.assertEqual(bubble_events[0]["caused_by"], {"kind": "wake", "ref_id": "wake-burst-1"})
        for comp_ev in bubble_events[1:]:
            self.assertEqual(
                comp_ev["caused_by"],
                {"kind": "event", "ref_id": bubble_events[0]["event_id"]},
            )
            chain = self.substrate.causal_chain(comp_ev["event_id"])
            self.assertEqual(chain[0].caused_by, {"kind": "wake", "ref_id": "wake-burst-1"})

        # Moment -> DM ref edge created in EventTopologyGraph.
        self.assertGreater(self.topology.channel_weights(mom["id"], "chat:main")["ref"], 0.0)

        # Dedicated react + set_presence events & receipt lookup by event_id and seq.
        self.clock.advance(2.0)
        react_rec = self.substrate.invoke_object(
            "carbon",
            "app",
            "react",
            {"chat_id": "main", "target_message_id": bubble_ids[1], "reaction": "ok"},
            caused_by={"kind": "wake", "ref_id": "wake-burst-1"},
        )
        self.assertTrue(react_rec.ok)
        pres_rec = self.substrate.invoke_object(
            "carbon",
            "app",
            "set_presence",
            {"presence_text": "整理看展路线"},
            caused_by={"kind": "wake", "ref_id": "wake-burst-1"},
        )
        self.assertTrue(pres_rec.ok)

        latest_ev = self.substrate.events_since(0)[-1]
        self.assertEqual(latest_ev.action, "set_presence")
        by_id = self.app_obj.get_receipt(latest_ev.event_id)
        by_seq = self.app_obj.get_receipt(latest_ev.seq)
        self.assertIsNotNone(by_id)
        self.assertEqual(by_id, by_seq)
        self.assertEqual(by_id["payload"]["data"]["presence_text"], "整理看展路线")

        # Reopen both Chats SQLite and a fresh AppWorldObject and verify exact IDs & metadata.
        self.chats.close()
        reopened_chats = Chats(self.ident)
        try:
            sql_rows = [
                r for r in reopened_chats.read("main", limit=20) if r.get("event") == "reply"
            ]
            self.assertEqual([r.get("id") for r in sql_rows], bubble_ids)
            self.assertEqual([r.get("message_id") for r in sql_rows], bubble_ids)
            self.assertEqual([r["seq"] for r in sql_rows], [1, 2, 3])
            self.assertEqual([r.get("burst_index") for r in sql_rows], [0, 1, 2])
            self.assertTrue(all(r.get("burst_id") == burst_id for r in sql_rows))
            self.assertTrue(all(r.get("source_moment_id") == mom["id"] for r in sql_rows))
            self.assertTrue(all(r.get("has_shared_artifact") is False for r in sql_rows))

            reopened_app = AppWorldObject(
                object_id="app",
                persist_dir=self.persist_dir / "app_store",
                moments=self.moments,
                commons=self.commons,
                chats=reopened_chats,
                primary_agent_id="carbon",
                clock=self.clock,
            )
            reopened_msgs = reopened_app.read_chat_messages("main")
            self.assertEqual([m["id"] for m in reopened_msgs], bubble_ids)
            self.assertEqual([m["burst_index"] for m in reopened_msgs], [0, 1, 2])
            self.assertIsNotNone(reopened_app.get_receipt(latest_ev.event_id))
        finally:
            self.chats = reopened_chats

    def _act(self, actor: str, action: str, args: dict[str, Any], wake: str) -> tuple[Any, WorldEvent]:
        """Invoke the app and return the receipt with the event `invoke_object` recorded for it."""
        receipt = self.substrate.invoke_object(
            actor, "app", action, args, caused_by={"kind": "wake", "ref_id": wake}
        )
        recorded = [
            ev
            for ev in self.substrate.events_since(0)
            if ev.kind == "object.invoked" and ev.action == action
        ][-1]
        return receipt, recorded

    def test_actions_that_leave_something_declare_what_and_where_and_the_rest_declare_nothing(self) -> None:
        burst, burst_ev = self._act(
            "carbon", "send_burst", {"chat_id": "main", "bubbles": ["one", "two", "three"]}, "w-1"
        )
        ids = [b["id"] for b in burst.data["bubbles"]]
        self.assertEqual(declared_write(burst_ev), (tuple(ids), "chat:main"))
        per_bubble = [ev for ev in self.substrate.events_since(0) if ev.action == "send_bubble"]
        self.assertEqual([declared_write(ev) for ev in per_bubble], [None, None])  # the receipt declared all three

        one, one_ev = self._act("carbon", "send_message", {"chat_id": "dm:astra:carbon", "text": "hi"}, "w-1")
        self.assertEqual(declared_write(one_ev), ((one.data["id"],), "chat:dm:astra:carbon"))

        _, react_ev = self._act(
            "astra", "react", {"chat_id": "main", "target_message_id": ids[0], "reaction": "ok"}, "w-2"
        )
        self.assertEqual(declared_write(react_ev), ((f"reaction:{ids[0]}:astra:ok",), "chat:main"))

        pub, pub_ev = self._act("carbon", "publish_moment", {"text": "late night"}, "w-1")
        mid = pub.data["moment_id"]
        self.assertEqual(declared_write(pub_ev), ((mid,), ""))
        _, like_ev = self._act("astra", "like_moment", {"moment_id": mid}, "w-2")
        self.assertEqual(declared_write(like_ev), ((f"like:{mid}:astra",), mid))
        _, relike_ev = self._act("astra", "like_moment", {"moment_id": mid}, "w-2")
        self.assertIsNone(declared_write(relike_ev))  # already liked: nothing new is left
        _, unlike_ev = self._act("astra", "like_moment", {"moment_id": mid, "liked": False}, "w-2")
        self.assertIsNone(declared_write(unlike_ev))
        cmt, cmt_ev = self._act("astra", "comment_moment", {"moment_id": mid, "text": "nice"}, "w-2")
        self.assertEqual(declared_write(cmt_ev), ((cmt.data["comment"]["id"],), mid))

        _, room_ev = self._act(
            "carbon", "create_room", {"room": "lab", "title": "Lab", "members": ["carbon", "astra"]}, "w-1"
        )
        self.assertEqual(declared_write(room_ev), (("room:lab", "chat:room:lab"), ""))
        # However the caller spells the room, the place is the one name every record of it carries.
        said, in_room = self._act("astra", "send_message", {"chat_id": "room:Lab", "text": "here"}, "w-2")
        self.assertEqual(declared_write(in_room), ((said.data["id"],), "chat:room:lab"))
        landed = self.commons.read_room("lab", actor_id="carbon")["messages"]
        self.assertEqual([(m["id"], m["text"]) for m in landed], [(said.data["id"], "here")])
        self.assertEqual(follow_ups(self.substrate.events_since(0), room_ev), (in_room,))
        _, answer = self._act("carbon", "send_message", {"chat_id": "room:lab", "text": "hello"}, "w-3")
        self.assertEqual(follow_ups(self.substrate.events_since(0), in_room), (answer,))

        # A reaction is declared when it was not there yet; repeating or removing one leaves nothing new.
        on_said = {"chat_id": "room:lab", "target_message_id": said.data["id"], "reaction": "ok"}
        _, added = self._act("carbon", "react", on_said, "w-3")
        self.assertEqual(declared_write(added), ((f"reaction:{said.data['id']}:carbon:ok",), "chat:room:lab"))
        _, repeated = self._act("carbon", "react", on_said, "w-4")
        self.assertIsNone(declared_write(repeated))
        _, removed = self._act("carbon", "react", {**on_said, "active": False}, "w-4")
        self.assertIsNone(declared_write(removed))
        _, added_again = self._act("carbon", "react", on_said, "w-5")
        self.assertEqual(declared_write(added_again), declared_write(added))
        _, other_token = self._act("carbon", "react", {**on_said, "reaction": "+1"}, "w-5")
        self.assertIsNotNone(declared_write(other_token))

        for action, args in (
            ("mark_moments_read", {"moment_id": mid}),
            ("open_dm", {"moment_id": mid}),
            ("room_info", {"room": "lab"}),
            ("set_room_workspace", {"room": "lab", "workspace": None}),
            ("remove_room_member", {"room": "lab", "member_id": "astra"}),
            ("add_room_member", {"room": "lab", "member_id": "astra"}),
        ):
            with self.subTest(action=action):
                self.assertIsNone(declared_write(self._act("carbon", action, args, "w-1")[1]))

        incoming = self.app_obj.ingest_incoming_message(sender_id="owner", text="got it", chat_id="main")
        self.assertEqual(declared_write(incoming), ((incoming.payload["message_id"],), "chat:main"))
        moment_in = self.app_obj.ingest_incoming_moment(sender_id="astra", text="from outside")
        self.assertEqual(declared_write(moment_in), ((moment_in.payload["moment_id"],), ""))

    def test_use_is_declared_for_what_a_message_moment_or_comment_cites_and_for_nothing_else(self) -> None:
        shared = self.personal_root / "sketch.txt"
        shared.write_text("a sketch", encoding="utf-8")
        shared_uri = self.substrate.resolve_uri(shared).as_uri()
        pub, _ = self._act(
            "carbon", "publish_moment", {"text": "a sketch", "source_ref": str(shared), "target_ids": ["thought-1"]},
            "w-1",
        )
        mid = pub.data["moment_id"]
        self.assertEqual(pub.data["used"], ["thought-1", shared_uri])
        plain, _ = self._act("carbon", "publish_moment", {"text": "nothing cited"}, "w-1")
        self.assertNotIn("used", plain.data)

        sent, _ = self._act(
            "astra",
            "send_message",
            {"chat_id": "main", "text": "saw it", "source_moment_id": mid, "target_ids": ["thought-2"],
             "uris": [str(shared)]},
            "w-2",
        )
        self.assertEqual(sent.data["used"], [mid, "thought-2", shared_uri])
        bare, _ = self._act("astra", "send_burst", {"chat_id": "main", "bubbles": ["one", "two"]}, "w-2")
        self.assertNotIn("used", bare.data)

        cmt, _ = self._act(
            "astra", "comment_moment", {"moment_id": mid, "text": "like the other one", "target_ids": [plain.data["moment_id"]]}, "w-2"
        )
        self.assertEqual(cmt.data["used"], [plain.data["moment_id"]])  # what it cites, not the moment it sits under
        uncited, _ = self._act("astra", "comment_moment", {"moment_id": mid, "text": "nice"}, "w-2")
        self.assertNotIn("used", uncited.data)
        answer, _ = self._act(
            "carbon", "comment_moment", {"moment_id": mid, "text": "thanks", "reply_to_id": uncited.data["comment"]["id"]},
            "w-3",
        )
        self.assertEqual(answer.data["used"], [uncited.data["comment"]["id"]])  # a reply cites what it replies to

        self._act("carbon", "create_room", {"room": "lab", "title": "Lab", "members": ["carbon", "astra"]}, "w-1")
        on_sent = {"chat_id": "main", "target_message_id": sent.data["id"], "reaction": "ok"}
        note, _ = self._act("astra", "send_message", {"chat_id": "room:lab", "text": "here"}, "w-2")
        in_room = {"chat_id": "room:lab", "target_message_id": note.data["id"], "reaction": "ok"}
        for action, args in (  # acting on a thing is not using it
            ("like_moment", {"moment_id": mid}),
            ("like_moment", {"moment_id": mid, "liked": False}),
            ("react", on_sent),
            ("react", {**in_room, "active": True}),
            ("react", {**in_room, "active": False}),
            ("mark_moments_read", {"moment_id": mid}),
            ("open_dm", {"moment_id": mid}),
            ("set_presence", {"presence_text": "busy"}),
            ("room_info", {"room": "lab"}),
            ("add_room_member", {"room": "lab", "member_id": "astra"}),
        ):
            with self.subTest(action=action, args=args):
                self.assertNotIn("used", self._act("carbon", action, args, "w-3")[0].data)

    def test_creating_a_room_that_already_exists_declares_nothing(self) -> None:
        room = {"room": "lab", "title": "Lab", "members": ["carbon", "astra"]}
        first, first_ev = self._act("carbon", "create_room", room, "w-1")
        self.assertEqual(first.data["wrote"], ["room:lab", "chat:room:lab"])
        for actor, args in (("carbon", room), ("carbon", {"room": "Lab"}), ("astra", {"room": "lab"}),
                            ("carbon", {**room, "members": ["carbon", "astra", "luna"]})):
            with self.subTest(actor=actor, args=args):
                again, again_ev = self._act(actor, "create_room", args, "w-2")
                self.assertTrue(again.ok)
                self.assertEqual(again.data["room"], "lab")
                self.assertEqual(again.outcome_key, first.outcome_key)
                self.assertIsNone(declared_write(again_ev))
        self.assertEqual(write_follow_up_counts(self.substrate.events_since(0))["app"][0], 1)
        self.commons.delete_room("lab", actor_id="carbon")
        _, anew = self._act("carbon", "create_room", room, "w-3")  # gone, so creating it leaves a room again
        self.assertEqual(declared_write(anew), declared_write(first_ev))

    def _room_message(self) -> str:
        self._act("carbon", "create_room", {"room": "lab", "title": "Lab", "members": ["carbon", "astra"]}, "w-1")
        return self._act("carbon", "send_message", {"chat_id": "room:lab", "text": "hi"}, "w-1")[0].data["id"]

    def _app_with_its_own_store(self) -> AppWorldObject:
        """An app with no chats store: it keeps the messages and reactions of private chats itself."""
        app = AppWorldObject(object_id="app-2", substrate=self.substrate, moments=self.moments, commons=self.commons,
                             primary_agent_id="carbon", clock=self.clock)
        self.substrate.register_object(app)
        return app

    def test_removing_a_reaction_that_was_never_there_declares_nothing(self) -> None:
        on_said = {"chat_id": "room:lab", "target_message_id": self._room_message(), "reaction": "ok"}
        receipt, removed = self._act("astra", "react", {**on_said, "active": False}, "w-2")
        self.assertTrue(receipt.ok)
        self.assertIsNone(declared_write(removed))
        _, added = self._act("astra", "react", on_said, "w-3")  # and it was indeed not there
        self.assertIsNotNone(declared_write(added))

    def test_whether_a_reaction_is_new_is_the_stores_answer_however_the_message_is_addressed(self) -> None:
        in_room = self._room_message()
        self.commons.create_room("notes", "Lab Notes", creator_id="carbon", members=["carbon", "astra"])
        titled = self._act("carbon", "send_message", {"chat_id": "room:notes", "text": "hi"}, "w-1")[0].data["id"]
        in_main = self._act("carbon", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")[0].data["id"]
        in_dm = self._act("carbon", "send_message", {"chat_id": "dm:astra:carbon", "text": "hi"}, "w-1")[0].data["id"]
        for names, mid in ((("room:lab", "room:Lab", "room: LAB "), in_room), (("room:notes", "room:Lab Notes"), titled),
                           (("main",), in_main), (("dm:astra:carbon",), in_dm)):
            ways = [{"chat_id": name, **how} for name in names
                    for how in ({"target_seq": 1}, {"target_message_id": mid}, {"target_message_id": "seq:1"})]
            for first in ways:  # each way is new once, under a token of its own, and then nothing else is
                token = f"t{ways.index(first)}"
                with self.subTest(first=first):
                    declared = [declared_write(self._act("astra", "react", {**way, "reaction": token}, "w-2")[1])
                                for way in (first, *ways)]
                    place = f"chat:{names[0]}"
                    self.assertEqual(declared, [((f"reaction:{mid}:astra:{token}",), place)] + [None] * len(ways))
        kept = {m["id"]: m["reactions"] for m in self.commons.read_room("lab", actor_id="carbon")["messages"]}
        self.assertEqual(len(kept[in_room]), 9)

    def test_a_reaction_changed_in_the_store_by_someone_else_is_judged_as_the_store_has_it(self) -> None:
        mid = self._room_message()
        on_said = {"chat_id": "room:lab", "target_message_id": mid, "reaction": "ok"}

        def in_store(active: bool) -> None:  # past the app: another window of the same agent
            self.commons.set_reaction("lab", "ok", active=active, sender_id="astra", sender_name="astra", message_id=mid)

        in_store(True)
        self.assertIsNone(declared_write(self._act("astra", "react", on_said, "w-2")[1]))
        in_store(False)
        _, again = self._act("astra", "react", on_said, "w-3")
        self.assertEqual(declared_write(again), ((f"reaction:{mid}:astra:ok",), "chat:room:lab"))

    def test_a_reaction_someone_else_already_put_is_still_new_from_me(self) -> None:
        in_room = self._room_message()
        in_main = self._act("carbon", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")[0].data["id"]
        self._app_with_its_own_store()
        own = self.substrate.invoke_object("carbon", "app-2", "send_message", {"chat_id": "main", "text": "hi"})
        for obj, chat, mid in (("app", "room:lab", in_room), ("app", "main", in_main), ("app-2", "main", own.data["id"])):
            for person in ("carbon", "astra"):
                with self.subTest(obj=obj, chat=chat, person=person):
                    receipt = self.substrate.invoke_object(
                        person, obj, "react", {"chat_id": chat, "target_message_id": mid, "reaction": "ok"})
                    self.assertEqual(receipt.data["wrote"], [f"reaction:{mid}:{person}:ok"])

    def test_the_apps_own_store_answers_whether_a_reaction_is_new(self) -> None:
        self._app_with_its_own_store()

        def act(action: str, **args: Any) -> Any:
            return self.substrate.invoke_object("carbon", "app-2", action, {"chat_id": "dm:carbon:astra", **args})

        mid = act("send_message", text="hi").data["id"]
        by_id, by_seq = {"target_message_id": mid, "reaction": "ok"}, {"target_seq": 1, "reaction": "ok"}
        steps = ((by_seq, True), (by_id, False), ({**by_id, "active": False}, False), ({**by_seq, "active": False}, False),
                 (by_id, True), (by_seq, False))
        for n, (args, new) in enumerate(steps):
            with self.subTest(step=n):
                self.assertEqual("wrote" in act("react", **args).data, new)
        for missing in ({"target_message_id": "msg-none"}, {"target_seq": 9}):
            with self.assertRaises(ValueError):
                act("react", reaction="ok", **missing)

    def test_reacting_to_a_message_that_does_not_exist_leaves_nothing(self) -> None:
        in_room = self._room_message()
        self._act("carbon", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")
        before = len(self.substrate.events_since(0))
        for chat, target in (("main", {"target_message_id": "msg-none"}), ("main", {"target_seq": 99}),
                             ("main", {"target_message_id": in_room}),  # a message of another conversation
                             ("room:lab", {"target_message_id": "msg-none"}), ("room:lab", {"target_seq": 99}),
                             ("dm:astra:carbon", {"target_message_id": "msg-none"})):
            with self.subTest(chat=chat, target=target), self.assertRaises(ValueError):
                self._act("astra", "react", {"chat_id": chat, "reaction": "ok", **target}, "w-2")
        self.assertEqual(len(self.substrate.events_since(0)), before)
        self.assertFalse([r for r in self.chats.read("main", limit=50) if r.get("event") == "msg_reaction"])

    def test_withdrawing_a_reaction_that_was_not_there_leaves_nothing_and_adds_none(self) -> None:
        mid = self._act("carbon", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")[0].data["id"]
        _, taken_back = self._act("astra", "react", {"target_message_id": mid, "reaction": "ok", "active": False}, "w-2")
        self.assertIsNone(declared_write(taken_back))
        (row,) = [r for r in self.chats.read("main", limit=50) if r.get("id") == mid]
        self.assertFalse(row.get("reactions"))

    def test_repeating_a_reaction_in_a_direct_conversation_declares_nothing_and_the_store_keeps_its_way(self) -> None:
        chat = "dm:astra:carbon"
        mid = self._act("carbon", "send_message", {"chat_id": chat, "text": "hi"}, "w-1")[0].data["id"]
        # The store has it from another window of the same agent: the app never saw it.
        self.chats.react("dm-astra-carbon", "seen", target_seq=1, sender="astra")
        # The same name used by the owner is the owner's, and one from someone else is theirs.
        self.chats.react("dm-astra-carbon", "ok", target_seq=1, sender="astra", from_owner=True)
        self.chats.react("dm-astra-carbon", "ok", target_seq=1, sender="carbon")
        on_said = {"chat_id": chat, "target_message_id": mid}
        for reaction, new in (("seen", False), ("ok", True), ("ok", False)):
            _, reacted = self._act("astra", "react", {**on_said, "reaction": reaction}, "w-2")
            self.assertEqual(declared_write(reacted),
                             ((f"reaction:{mid}:astra:{reaction}",), f"chat:{chat}") if new else None)
        # The store shows one of each sender and reaction, however often it was recorded.
        (row,) = [r for r in self.chats.read("dm-astra-carbon", limit=50) if r.get("id") == mid]
        mine = [r["reaction"] for r in row["reactions"] if r["sender"] == "astra" and not r["from_owner"]]
        self.assertEqual(mine, ["seen", "ok"])
        # Taken back, it leaves nothing; given again, it is new.
        for active, new in ((False, False), (True, True)):
            _, reacted = self._act("astra", "react", {**on_said, "reaction": "ok", "active": active}, "w-3")
            self.assertTrue(reacted.payload["ok"])
            self.assertEqual(declared_write(reacted) is not None, new)

    def test_the_place_of_a_direct_conversation_is_the_one_its_store_keeps_it_under(self) -> None:
        _, one = self._act("carbon", "send_message", {"chat_id": "dm:carbon:astra", "text": "hi"}, "w-1")
        _, other = self._act("astra", "send_message", {"chat_id": "dm:astra:carbon", "text": "yes"}, "w-2")
        self.assertEqual([declared_write(e)[1] for e in (one, other)], ["chat:dm:carbon:astra", "chat:dm:astra:carbon"])
        for storage in ("dm-carbon-astra", "dm-astra-carbon"):  # two conversations there
            self.assertEqual(len([r for r in self.chats.read(storage, limit=50) if r.get("event") == "reply"]), 1)

    def test_a_burst_that_fails_part_way_declares_the_bubbles_already_stored(self) -> None:
        self._room_message()
        for chat, store, method in (("main", self.chats, "record"), ("room:lab", self.commons, "post_message")):
            real, calls = getattr(store, method), []

            def failing(*args: Any, real: Any = real, calls: list[int] = calls, **kwargs: Any) -> Any:
                calls.append(1)
                if len(calls) == 3:
                    raise OSError("disk full")
                return real(*args, **kwargs)

            with self.subTest(chat=chat), mock.patch.object(store, method, failing):
                burst, burst_ev = self._act(
                    "carbon", "send_burst", {"chat_id": chat, "bubbles": ["one", "two", "three"]}, "w-2")
                self.assertFalse(burst.ok)
                self.assertEqual(burst.error, "disk full")
                stored = [m["id"] for m in self.app_obj.read_chat_messages(chat) if m["burst_id"] == burst.data["burst_id"]]
                self.assertEqual(len(stored), 2)
                self.assertEqual(declared_write(burst_ev), (tuple(stored), f"chat:{chat}"))
                self.assertIs(burst_ev.payload["ok"], False)
                self.assertIn(burst_ev, [x.event for x in world_writes(self.substrate.events_since(0))])
        before = len(self.substrate.events_since(0))
        with mock.patch.object(self.chats, "record", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self._act("carbon", "send_burst", {"bubbles": ["one", "two"]}, "w-3")  # nothing was stored: as before
        self.assertEqual(len(self.substrate.events_since(0)), before)

    def test_input_that_would_spoil_a_declaration_is_rejected_before_anything_is_stored(self) -> None:
        in_room = self._room_message()
        mid = self._act("carbon", "publish_moment", {"text": "late night"}, "w-1")[0].data["moment_id"]
        in_main = self._act("carbon", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")[0].data["id"]

        def stored() -> tuple[Any, ...]:
            return (self.moments.get_moment(mid, viewer="owner"), len(self.moments.list_moments(viewer="owner")["moments"]),
                    self.chats.read("main", limit=50), self.commons.read_room("lab", actor_id="carbon")["messages"],
                    self.app_obj.read_chat_messages("main"), len(self.substrate.events_since(0)))

        before, bad = stored(), "x\x00y"
        for actor, action, args in (
            ("astra", "comment_moment", {"moment_id": mid, "text": "nice", "reply_to_id": bad}),
            ("astra", "comment_moment", {"moment_id": mid, "text": "nice", "target_ids": [bad]}),
            ("astra", "like_moment", {"moment_id": mid, "target_ids": [bad]}),
            ("astra", "publish_moment", {"text": "a", "target_ids": [bad]}),
            ("astra", "publish_moment", {"text": "a", "source_ref": f"https://example.org/{bad}"}),
            ("astra", "send_message", {"text": "a", "target_ids": [bad]}),
            ("astra", "send_message", {"text": "a", "source_ref": f"https://example.org/{bad}"}),
            ("astra", "send_message", {"text": "a", "chat_id": f"dm:{bad}"}),
            ("astra", "react", {"target_message_id": in_main, "reaction": bad}),
            ("astra", "react", {"target_message_id": in_main, "reaction": "ok", "target_ids": [bad]}),
            ("astra", "react", {"chat_id": "room:lab", "target_message_id": in_room, "reaction": bad}),
            ("astra", "react", {"chat_id": "room:lab", "target_message_id": in_room, "reaction": "ok", "participants": [bad]}),
            (bad, "react", {"target_message_id": in_main, "reaction": "ok"}),
        ):
            with self.subTest(action=action, args=args), self.assertRaises(ValueError):
                self.substrate.invoke_object(actor, "app", action, args)
            self.assertEqual(stored(), before, (action, args))
        for args in ({"message_id": bad}, {"chat_id": bad}, {"target_ids": [bad]}):
            with self.subTest(incoming=args), self.assertRaises(ValueError):
                self.app_obj.ingest_incoming_message(sender_id="owner", text="hey", **args)
            self.assertEqual(stored(), before, args)

    def test_un_liking_a_moment_never_liked_declares_nothing(self) -> None:
        mid = self._act("carbon", "publish_moment", {"text": "late night"}, "w-1")[0].data["moment_id"]
        receipt, unliked = self._act("astra", "like_moment", {"moment_id": mid, "liked": False}, "w-2")
        self.assertTrue(receipt.ok)
        self.assertIsNone(declared_write(unliked))

    def test_a_reaction_in_a_room_and_an_arriving_room_message_declare_the_canonical_place(self) -> None:
        self._act("carbon", "create_room", {"room": "lab", "title": "Lab", "members": ["carbon", "astra"]}, "w-1")
        said, said_ev = self._act("carbon", "send_message", {"chat_id": "room:lab", "text": "hi"}, "w-1")
        _, reacted = self._act(
            "astra", "react", {"chat_id": "room:Lab", "target_message_id": said.data["id"], "reaction": "ok"}, "w-2"
        )
        self.assertEqual(declared_write(reacted), ((f"reaction:{said.data['id']}:astra:ok",), "chat:room:lab"))
        arrived = self.app_obj.ingest_incoming_message(
            sender_id="owner", text="hello", chat_id="room:Lab", persist_chat=False
        )
        self.assertEqual(declared_write(arrived), ((arrived.payload["message_id"],), "chat:room:lab"))
        self.assertEqual(follow_ups(self.substrate.events_since(0), said_ev), (reacted, arrived))

    def test_the_media_file_of_a_moment_is_declared_as_used(self) -> None:
        picture = self.personal_root / "sketch.png"
        picture.write_bytes(_make_png_bytes())
        uri = self.substrate.resolve_uri(picture).as_uri()
        pub, pub_ev = self._act(
            "carbon", "publish_moment", {"text": "look", "media": [{"kind": "link", "uri": str(picture)}]}, "w-1"
        )
        self.assertEqual(pub.data["used"], [uri])
        self.assertEqual(declared_write(pub_ev), ((pub.data["moment_id"],), ""))

    def test_each_persons_first_like_of_the_same_moment_is_declared(self) -> None:
        pub, _ = self._act("carbon", "publish_moment", {"text": "late night"}, "w-1")
        mid = pub.data["moment_id"]
        for n, person in enumerate(("astra", "luna", "neon")):
            _, liked = self._act(person, "like_moment", {"moment_id": mid}, f"w-{n + 2}")
            self.assertEqual(declared_write(liked), ((f"like:{mid}:{person}",), mid))

    def test_a_presence_text_is_not_a_write(self) -> None:
        # Nothing later can point at a presence line, so declaring it would count it as never read.
        for text in ("reading", ""):
            receipt, recorded = self._act("carbon", "set_presence", {"presence_text": text}, "w-1")
            self.assertTrue(receipt.ok)
            self.assertNotIn("wrote", receipt.data)
            self.assertIsNone(declared_write(recorded))
        self.assertEqual(self.app_obj.view("astra")["contacts"]["carbon"]["presence"], "")
        self._act("carbon", "set_presence", {"presence_text": "back"}, "w-2")
        self.assertEqual(self.app_obj.view("astra")["contacts"]["carbon"]["presence"], "back")
        self.assertEqual(write_follow_up_counts(self.substrate.events_since(0)), {})

    def test_follow_ups_of_messages_and_moments_come_from_others_or_from_a_later_burst(self) -> None:
        def events() -> list[WorldEvent]:
            return self.substrate.events_since(0)

        said, said_ev = self._act("carbon", "send_message", {"chat_id": "main", "text": "are you there?"}, "w-1")
        self._act("carbon", "send_message", {"chat_id": "main", "text": "hello?"}, "w-2")  # the same writer again
        self.assertEqual(follow_ups(events(), said_ev), ())
        self.assertEqual(write_follow_up_counts(events()), {"app": (2, 0)})

        reply = self.app_obj.ingest_incoming_message(sender_id="owner", text="yes", chat_id="main")
        self.assertEqual([ev.event_id for ev in follow_ups(events(), said_ev)], [reply.event_id])
        self.assertEqual(write_follow_up_counts(events()), {"app": (2, 2)})  # the arrival itself is not counted

        pub, pub_ev = self._act("carbon", "publish_moment", {"text": "built a thing"}, "w-3")
        mid = pub.data["moment_id"]
        _, own_like = self._act("carbon", "like_moment", {"moment_id": mid}, "w-3")  # her own next step
        self.assertEqual(follow_ups(events(), pub_ev), ())
        _, read_ev = self._act("astra", "mark_moments_read", {"moment_id": mid}, "w-4")
        _, cmt_ev = self._act("astra", "comment_moment", {"moment_id": mid, "text": "show me"}, "w-4")
        self.assertEqual(
            [ev.event_id for ev in follow_ups(events(), pub_ev)], [read_ev.event_id, cmt_ev.event_id]
        )
        # Astra's comment under the moment is content from someone else where Carbon's like sits.
        self.assertEqual([ev.event_id for ev in follow_ups(events(), own_like)], [cmt_ev.event_id])
        self._act("carbon", "create_room", {"room": "den", "title": "Den", "members": ["carbon", "astra"]}, "w-5")
        note, note_ev = self._act("carbon", "send_message", {"chat_id": "room:den", "text": "look"}, "w-5")
        _, react_ev = self._act(
            "astra", "react", {"chat_id": "room:den", "target_message_id": note.data["id"], "reaction": "ok"}, "w-6"
        )
        self.assertEqual([ev.event_id for ev in follow_ups(events(), note_ev)], [react_ev.event_id])

    def test_the_writers_own_later_additions_to_what_it_left_are_not_follow_ups(self) -> None:
        def events() -> list[WorldEvent]:
            return self.substrate.events_since(0)

        pub, pub_ev = self._act("carbon", "publish_moment", {"text": "built a thing"}, "w-1")
        mid = pub.data["moment_id"]
        _, room_ev = self._act(
            "carbon", "create_room", {"room": "den", "title": "Den", "members": ["carbon", "astra"]}, "w-1"
        )
        note, note_ev = self._act("carbon", "send_message", {"chat_id": "room:den", "text": "look"}, "w-1")
        on_note = {"chat_id": "room:den", "target_message_id": note.data["id"], "reaction": "ok"}
        # Later wakes of the same writer: liking, un-liking and liking its own moment again, commenting
        # on it, marking it read; reacting to its own message, repeating and withdrawing the reaction;
        # posting again into the room it created. None of these uses what it left.
        for n, (action, args) in enumerate((
            ("like_moment", {"moment_id": mid}),
            ("like_moment", {"moment_id": mid, "liked": False}),
            ("like_moment", {"moment_id": mid}),
            ("like_moment", {"moment_id": mid}),
            ("comment_moment", {"moment_id": mid, "text": "more soon"}),
            ("mark_moments_read", {"moment_id": mid}),
            ("react", on_note),
            ("react", on_note),
            ("react", {**on_note, "active": False}),
            ("react", on_note),
            ("send_message", {"chat_id": "room:den", "text": "anyone?"}),
        )):
            receipt, _ = self._act("carbon", action, args, f"w-{n + 2}")
            self.assertNotIn("used", receipt.data)
        self.assertEqual(follow_ups(events(), pub_ev), ())
        self.assertEqual(follow_ups(events(), note_ev), ())
        self.assertEqual(follow_ups(events(), room_ev), ())
        self.assertEqual({w.first_follow_up for w in world_writes(events())}, {None})
        # Citing the moment and the message from somewhere else, in another wake, is using them; it
        # counts from the moment someone else follows what that wake left.
        cited, cited_ev = self._act(
            "carbon",
            "publish_moment",
            {"text": "more on that", "target_ids": [mid, note.data["id"]]},
            "w-20",
        )
        self.assertEqual(cited.data["used"], [mid, note.data["id"]])
        own_reply, _ = self._act(  # replying to its own comment, like citing itself, grounds nothing
            "carbon", "comment_moment", {"moment_id": mid, "text": "and more", "target_ids": [mid]}, "w-22"
        )
        self.assertEqual(own_reply.data["used"], [mid])
        self.assertEqual(follow_ups(events(), pub_ev), ())
        self.assertEqual(follow_ups(events(), note_ev), ())
        self.assertEqual({w.followed_since for w in world_writes(events())}, {None})
        _, liked_ev = self._act("astra", "like_moment", {"moment_id": cited.data["moment_id"]}, "w-23")
        self.assertEqual(follow_ups(events(), cited_ev), (liked_ev,))
        self.assertEqual(follow_ups(events(), pub_ev), (cited_ev,))
        self.assertEqual(follow_ups(events(), note_ev), (cited_ev,))
        self.assertEqual(follow_ups(events(), room_ev), ())
        # The same citation in the wake that wrote them is not, even when it is picked up.
        fresh, fresh_ev = self._act("carbon", "publish_moment", {"text": "fresh"}, "w-24")
        above, _ = self._act(
            "carbon", "publish_moment", {"text": "see above", "target_ids": [fresh.data["moment_id"]]}, "w-24"
        )
        self._act("astra", "like_moment", {"moment_id": above.data["moment_id"]}, "w-25")
        self.assertEqual(follow_ups(events(), fresh_ev), ())

    def test_contact_dm_and_moments_struct_links_persist_and_survive_decay(self) -> None:
        pub = self.substrate.invoke_object(
            "carbon",
            "app",
            "publish_moment",
            {"text": "深夜调试通过"},
            caused_by={"kind": "wake", "ref_id": "wake-mom-1"},
        )
        mid = pub.data["moment_id"]
        self.assertGreater(self.topology.channel_weights("chat:main", mid)["struct"], 0.0)
        self.assertGreater(
            self.topology.channel_weights("chat:main", "moments:carbon")["struct"],
            0.0,
        )

        exo_mom = self.app_obj.ingest_incoming_moment(
            sender_id="astra",
            text="UI-2 联调就绪",
        )
        peer_mid = exo_mom.payload["moment_id"]
        peer_dm = self.app_obj.dm_node_for_contact("astra")
        self.assertEqual(peer_dm, "chat:dm:astra:carbon")
        self.assertGreater(self.topology.channel_weights(peer_dm, peer_mid)["struct"], 0.0)
        self.assertGreater(
            self.topology.channel_weights(peer_dm, "moments:astra")["struct"],
            0.0,
        )

        # Advance 100 hours: structural edges survive topology decay.
        self.clock.advance(100 * 3600.0)
        self.topology.materialize_decay(self.clock())
        self.assertGreater(
            self.topology.channel_weights(peer_dm, "moments:astra")["struct"],
            0.0,
        )
        topo_lines = [
            json.loads(line)
            for line in (self.persist_dir / "topology_log.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        self.assertTrue(any(r.get("channel") == "struct" for r in topo_lines))

    def test_fine_grained_contact_view_tracks_unreads_watermarks_and_rooms(self) -> None:
        self.commons.create_room(
            "core-dev",
            "Core Dev",
            creator_id="owner",
            members=["owner", "carbon"],
            workspace="harness-policy",
        )
        self.app_obj.ingest_incoming_message(
            sender_id="owner",
            text="帮我看下这段日志",
            chat_id="main",
        )
        mom_ev = self.app_obj.ingest_incoming_moment(
            sender_id="astra",
            text="新截图已上传",
        )
        mid = mom_ev.payload["moment_id"]

        snap = self.app_obj.view("carbon")
        self.assertEqual(snap["schema"], APP_OBJECT_SCHEMA)
        self.assertEqual(snap["contacts"]["owner"]["direct"]["unread_dm_count"], 1)
        self.assertIn("帮我看下这段日志", snap["contacts"]["owner"]["direct"]["last_message_excerpt"])
        self.assertEqual(snap["contacts"]["astra"]["unread_moments_count"], 1)
        self.assertEqual(snap["contacts"]["astra"]["latest_moment_id"], mid)
        self.assertEqual(
            snap["contacts"]["owner"]["channel_bounds"]["shared_explicit_rooms"],
            [{"room": "core-dev", "vis": ["owner", "carbon"]}],
        )
        self.assertEqual(snap["contacts"]["astra"]["channel_bounds"]["shared_explicit_rooms"], [])

        self.substrate.invoke_object(
            "carbon",
            "app",
            "mark_moments_read",
            {"moment_ids": [mid]},
            caused_by={"kind": "wake", "ref_id": "wake-read-1"},
        )
        snap_after = self.app_obj.view("carbon")
        self.assertEqual(snap_after["contacts"]["astra"]["unread_moments_count"], 0)
        self.assertEqual(snap_after["moments"]["watermark"], mid)

    def _new_records(self, seen: int) -> list[tuple[str, str, tuple[str, ...]]]:
        return [(ev.kind, ev.action, tuple(sorted(ev.vis))) for ev in self.substrate.events_since(seen)]

    def _last_seq(self) -> int:
        return self.substrate.events_since(0)[-1].seq

    def test_a_private_conversation_is_visible_to_its_two_participants_and_to_nobody_else(self) -> None:
        mid = self.moments.publish("carbon", text="a public post")["moment"]["id"]
        start, dm, both = self._last_seq(), "dm:astra:luna", ("astra", "luna")
        sent, _ = self._act(
            "astra", "send_burst", {"chat_id": dm, "bubbles": ["SECRET-1", "SECRET-2"], "source_moment_id": mid}, "w-1"
        )
        self._act("luna", "react", {"chat_id": dm, "target_message_id": sent.data["id"], "reaction": "ok"}, "w-2")
        self._act("luna", "send_message", {"chat_id": dm, "text": "SECRET-3", "participants": ["reed"]}, "w-2")
        self.app_obj.ingest_incoming_message(sender_id="luna", text="SECRET-4", chat_id=dm, source_moment_id=mid)
        self.assertCountEqual(self._new_records(start), [
            ("object.invoked", "send_burst", both), ("object.invoked", "send_bubble", both), ("object.reference", "", both),
            ("object.invoked", "react", both), ("object.invoked", "send_message", both),
            ("object.exogenous", "", both), ("object.reference", "", both),
        ])
        for other in ("carbon", "owner", "reed"):  # this app's own agent and the owner are not in it either
            self.assertEqual([ev for ev in self.substrate.events_since(start) if is_visible_to(other, vis=ev.vis)], [])
            self.assertEqual(self.substrate.events_since(start, actor_id=other), [])
        for other in ("carbon", "owner", "reed", ""):
            shown = json.dumps(self.app_obj.view(other))
            self.assertNotIn("SECRET", shown)
            self.assertNotIn("luna", shown)  # not even that she is there: nothing public says so
        for one, peer in (both, both[::-1]):
            contacts = self.app_obj.view(one)["contacts"]
            block = contacts[peer]["direct"]
            self.assertEqual((block["last_message_excerpt"], sorted(block["vis"])), ("SECRET-4", list(both)))
            # Astra is a member of the space, luna is known from this conversation alone.
            self.assertEqual(contacts[peer].get("vis"), {"luna": ["astra", "luna"]}.get(peer))
            self.assertNotIn("SECRET", json.dumps({**contacts[peer], "direct": None}))
            self.assertNotIn("SECRET", json.dumps({c: v for c, v in contacts.items() if c != peer}))
        # The moment it was written from is still everyone's.
        self.assertIn(mid, [n.node_id for n in self.topology.expose_neighbors("app", k=9, vis_filter="reed")])

    def test_the_owners_conversation_is_visible_to_the_owner_and_its_agent_only(self) -> None:
        start = self._last_seq()
        self.app_obj.ingest_incoming_message(sender_id="owner", text="SECRET-1", chat_id="main")
        self._act("carbon", "send_message", {"text": "SECRET-2"}, "w-1")
        self.assertEqual({vis for _, _, vis in self._new_records(start)}, {("carbon", "owner")})
        for one, peer in (("carbon", "owner"), ("owner", "carbon")):
            block = self.app_obj.view(one)["contacts"][peer]["direct"]
            self.assertEqual((block["last_message_excerpt"], sorted(block["vis"])), ("SECRET-2", ["carbon", "owner"]))
        for other in ("astra", ""):
            self.assertNotIn("SECRET", json.dumps(self.app_obj.view(other)))
        # What is recorded for everyone when the object is mounted again holds none of it.
        self.substrate.register_object(self.app_obj)
        mounted = self.substrate.events_since(0)[-1]
        self.assertEqual((mounted.kind, mounted.vis), ("object.registered", ("*",)))
        self.assertNotIn("SECRET", json.dumps(mounted.to_dict()))

    def test_a_message_the_host_says_is_between_the_owner_and_another_agent_stays_between_them(self) -> None:
        start = self._last_seq()
        arrived = self.app_obj.ingest_incoming_message(
            sender_id="owner", text="SECRET", chat_id="main", participants=["owner", "astra"]
        )
        self._act("astra", "react", {"target_message_id": arrived.payload["message_id"], "reaction": "ok"}, "w-1")
        self.assertEqual({vis for _, _, vis in self._new_records(start)}, {("astra", "owner")})
        self.assertNotIn("SECRET", json.dumps(self.app_obj.view("carbon")))
        self.assertEqual(self.app_obj.view("astra")["contacts"]["owner"]["direct"]["last_message_excerpt"], "SECRET")

    def test_what_is_in_a_room_is_visible_to_those_the_room_store_lets_read_it(self) -> None:
        start = self._last_seq()
        self._act("astra", "create_room", {"room": "lab", "title": "Lab", "members": ["astra", "luna"]}, "w-1")
        said, _ = self._act("astra", "send_message", {"chat_id": "room:Lab", "text": "SECRET", "participants": ["reed"]}, "w-1")
        self._act("luna", "react", {"chat_id": "room:lab", "target_message_id": said.data["id"], "reaction": "ok"}, "w-2")
        self._act("luna", "room_info", {"room": "lab"}, "w-2")
        self._act("astra", "set_room_workspace", {"room": "lab", "workspace": "ws"}, "w-2")
        self.app_obj.ingest_incoming_message(sender_id="luna", text="SECRET", chat_id="room:lab", persist_chat=False)
        self.assertEqual({vis for _, _, vis in self._new_records(start)}, {("astra", "luna")})
        for other in ("carbon", "reed", ""):
            self.assertNotIn("lab", json.dumps(self.app_obj.view(other)))
        view = self.app_obj.view("luna")
        self.assertEqual([r["vis"] for r in view["rooms"] if r["room"] == "lab"], [["astra", "luna"]])
        self.assertEqual(view["contacts"]["astra"]["channel_bounds"]["shared_explicit_rooms"],
                         [{"room": "lab", "vis": ["astra", "luna"]}])

        start = self._last_seq()  # a record is visible to the members there are when it is made
        self._act("astra", "add_room_member", {"room": "lab", "member_id": "reed"}, "w-3")
        self._act("astra", "remove_room_member", {"room": "lab", "member_id": "luna"}, "w-3")
        self.assertEqual([vis for _, _, vis in self._new_records(start)],
                         [("astra", "luna", "reed"), ("astra", "reed")])

        start = self._last_seq()  # a room without a member list can be read by everyone, and so can its records
        self._act("astra", "create_room", {"room": "square", "title": "Square"}, "w-4")
        self._act("astra", "send_message", {"chat_id": "room:square", "text": "hello all"}, "w-4")
        self.assertEqual({vis for _, _, vis in self._new_records(start)}, {("*",)})
        square = next(r for r in self.app_obj.view("reed")["rooms"] if r["room"] == "square")
        self.assertNotIn("vis", square)

    def test_moments_and_presence_are_visible_to_everyone_and_reading_marks_to_the_reader(self) -> None:
        start = self._last_seq()
        mid = self._act("carbon", "publish_moment", {"text": "a public post"}, "w-1")[0].data["moment_id"]
        self._act("astra", "comment_moment", {"moment_id": mid, "text": "nice"}, "w-2")
        self._act("astra", "like_moment", {"moment_id": mid}, "w-2")
        self._act("astra", "set_presence", {"presence_text": "busy"}, "w-2")
        self.app_obj.ingest_incoming_moment(sender_id="luna", text="another")
        records = self._new_records(start)
        self.assertEqual(len(records), 6)  # with the structural one of the moment
        self.assertEqual({vis for _, _, vis in records}, {("*",)})
        start = self._last_seq()
        self._act("astra", "mark_moments_read", {"moment_ids": [mid]}, "w-3")
        self._act("astra", "open_dm", {"moment_id": mid}, "w-3")
        self.assertEqual({vis for _, _, vis in self._new_records(start)}, {("astra",)})

    def test_a_private_reply_is_a_follow_up_and_counts_in_the_reading_though_others_cannot_see_it(self) -> None:
        dm = "dm:astra:luna"
        _, said = self._act("astra", "send_message", {"chat_id": dm, "text": "are you there?"}, "w-1")
        _, reply = self._act("luna", "send_message", {"chat_id": dm, "text": "yes"}, "w-2")
        events = self.substrate.events_since(0)
        self.assertEqual(follow_ups(events, said), (reply,))
        counts = write_follow_up_counts(events)
        self.assertEqual(counts, {"app": (2, 1)})
        as_public = [replace(ev, vis=("*",)) for ev in events]
        self.assertEqual(write_follow_up_counts(as_public), counts)
        readings = []
        for records in (events, as_public):
            field = ObjectiveBroadcastField()
            field.register_prior(self.app_obj.spec())
            for ev in records:
                field.ingest_event(ev)
            field.set_write_counts("app", *write_follow_up_counts(records)["app"])
            field.update_calibration("app")
            readings.append(field.vector("app"))
        self.assertEqual(readings[0], readings[1])
        self.assertEqual(readings[0]["follow_up"], 0.5)

    def test_every_action_is_declared_and_every_declaration_is_accepted(self) -> None:
        self.assertIsInstance(self.app_obj, DeclaresActions)
        parameters = check_form(self, self.app_obj.declared_actions("carbon"))
        self.assertEqual(set(parameters), set(DECLARED_ACTIONS))
        self.assertEqual(len(parameters), self.app_obj.spec().declared_action_count)
        with self.assertRaises(ValueError):
            self.substrate.invoke_object("carbon", "app", "fly", {})
        page, cites = "https://example.org/a", ["thought-1"]
        mid = self._act("astra", "publish_moment", {"text": "a post"}, "w-1")[0].data["moment_id"]
        cmt = self._act("astra", "comment_moment", {"moment_id": mid, "text": "more"}, "w-1")[0].data["comment"]["id"]
        note = self._act("astra", "send_message", {"chat_id": "main", "text": "hi"}, "w-1")[0].data["id"]
        sending = {"chat_id": "main", "source_moment_id": mid, "source_ref": page, "uris": [page], "target_ids": cites}
        media = [{"kind": "link", "uri": page, "title": "A", "mime": "text/html"}]
        calls = [
            ("send_burst", {**sending, "bubbles": ["one", "two"], "pacing_s": [0, 1.5]}),
            ("send_message", {**sending, "text": "one", "pacing_s": 1}),
            ("react", {"chat_id": "main", "target_message_id": note, "reaction": "ok", "active": True, "target_ids": cites}),
            ("react", {"chat_id": "main", "target_seq": 1, "reaction": "+1"}),
            ("set_presence", {"presence_text": "busy", "target_ids": cites}),
            ("publish_moment", {"text": "a", "media": media, "source_ref": page, "uris": [page], "target_ids": cites}),
            ("like_moment", {"moment_id": mid, "liked": True, "target_ids": cites}),
            ("comment_moment", {"moment_id": mid, "text": "nice", "reply_to_id": cmt, "target_ids": cites}),
            ("mark_moments_read", {"moment_ids": [mid]}),
            ("open_dm", {"moment_id": mid, "chat_id": "main"}),
            ("create_room", {"room": "lab", "title": "Lab", "members": ["carbon"], "workspace": "ws"}),
            ("room_info", {"room": "lab"}),
            ("add_room_member", {"room": "lab", "member_id": "astra"}),
            ("remove_room_member", {"room": "lab", "member_id": "astra"}),
            ("set_room_workspace", {"room": "lab", "workspace": None}),
        ]
        check_calls(self, parameters, calls)
        for action, args in calls:
            with self.subTest(action=action):
                self.assertTrue(self._act("carbon", action, args, "w-2")[0].ok)
            for name in parameters[action].get("required", ()):
                # These three do something else without it: a title names the room, nothing is marked, a workspace is unbound.
                if action not in ("create_room", "mark_moments_read", "set_room_workspace"):
                    with self.subTest(action=action, without=name), self.assertRaises((TypeError, ValueError, KeyError)):
                        self._act("carbon", action, {k: v for k, v in args.items() if k != name}, "w-2")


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
        substrate = SharedSubstrate(self.root / "personal", persist_dir=self.root / "world", clock=self.clock)
        topology = EventTopologyGraph(
            log_path=self.root / "world" / "topology_log.jsonl",
            clock=self.clock,
        )
        substrate.subscribe(topology.ingest_event)
        app_obj = AppWorldObject(
            substrate=substrate,
            persist_dir=self.root / "world" / "app_store",
            moments=self.store,
            chats=chats,
            primary_agent_id="astra",
            clock=self.clock,
        )
        substrate.register_object(app_obj, caused_by={"kind": "wake", "ref_id": "wake-init"})

        try:
            pub = self.store.publish("astra", text="调好明暗主题了")
            mid = pub["moment_id"]

            # Owner clicks open_dm then cancels without sending: 0 messages, 0 ref edges.
            dm_route = self.store.dispatch({"op": "open_dm", "actor_id": "owner", "moment_id": mid})
            self.assertTrue(dm_route["ok"])
            self.assertEqual(dm_route["chat_id"], "main")
            self.assertEqual(dm_route["peer_id"], "astra")
            self.assertEqual(dm_route["source_moment_id"], mid)
            self.assertEqual(chats.read("main"), [])
            self.assertEqual(topology.channel_weights(mid, "chat:main")["ref"], 0.0)

            # Now owner actually sends via host.say with source_moment_id:
            # verify pre-persisted user row + pending metadata stash -> SQLite reopen + Moment->DM ref edge.
            recorded_calls: list[tuple[str, str, str | None]] = []

            class _FakeLife:
                def __init__(self) -> None:
                    self.identity = ident
                    self.chats = chats
                    self.app_world_object = app_obj

                def say(self, chat_id: str, text: str, *, wait: bool = False, files=(), client_id=None):
                    del wait, files
                    recorded_calls.append((chat_id, text, client_id))
                    return {"queued": f"job-{len(recorded_calls)}", "chat": chat_id}

            fake_life = _FakeLife()
            server = SimpleNamespace(
                _w2a_moments_store=self.store,
                _w2a_app_object=app_obj,
                world_substrate=substrate,
            )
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
            self.assertGreater(topology.channel_weights(mid, "chat:main")["ref"], 0.0)

            # Owner sends a second DM sharing an in-bounds local artifact file via uris -> has_shared_artifact=True.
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
                        "uris": ["draft.md"],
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
            topology.close()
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

        substrate = SharedSubstrate(
            personal_dir,
            persist_dir=self.root / "world_nomodel",
            clock=self.clock,
        )
        topology = EventTopologyGraph(
            log_path=self.root / "world_nomodel" / "topology_log.jsonl",
            clock=self.clock,
        )
        substrate.subscribe(topology.ingest_event)
        preview_stub = _ReadOnlyPreviewStub(substrate, self.clock)

        life_obj = Life(ident, model=None, clock=self.clock, orient_on_start=False)
        app_obj = AppWorldObject(
            substrate=substrate,
            persist_dir=self.root / "world_nomodel" / "app_store",
            moments=self.store,
            chats=life_obj.chats,
            primary_agent_id=ident.id,
            clock=self.clock,
        )
        substrate.register_object(app_obj, caused_by={"kind": "wake", "ref_id": "wake-nomodel"})
        server = SimpleNamespace(
            _w2a_moments_store=self.store,
            _w2a_app_object=app_obj,
            world_substrate=substrate,
            browser_world_object=preview_stub,
        )
        try:
            pub = self.store.publish(ident.id, text="动态转私聊无模型压测")
            mid = pub["moment_id"]

            # open_dm + cancel -> 0 messages, 0 ref edges.
            self.store.dispatch({"op": "open_dm", "actor_id": "owner", "moment_id": mid})
            self.assertEqual(life_obj.chats.read("main"), [])
            self.assertEqual(topology.channel_weights(mid, "chat:main")["ref"], 0.0)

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
                        "uris": ["notes.txt"],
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

            # Verify SharedSubstrate incoming_message & ref events match exact persisted msg_id.
            inc_ev = next(
                e
                for e in reversed(substrate.events_since(0))
                if e.kind == "object.exogenous"
                and (e.payload or {}).get("exogenous_kind") == "incoming_message"
            )
            self.assertEqual(inc_ev.payload["message_id"], msg_id)
            self.assertEqual(inc_ev.caused_by, {"kind": "exogenous", "ref_id": msg_id})
            self.assertGreater(topology.channel_weights(mid, "chat:main")["ref"], 0.0)

            # Owner preview by original msg-<12hex> works even though model never started.
            prev_res = agent_host.artifact_preview(server, {"message_id": msg_id})
            self.assertTrue(prev_res["ok"])
            self.assertEqual(prev_res["source_id"], msg_id)
            self.assertIn("Persisted across unconfigured model failure.", prev_res["text_excerpt"])
        finally:
            life_obj.close()
            life_obj.chats.close()
            topology.close()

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
        substrate = SharedSubstrate(
            self.root / "personal_dedup",
            persist_dir=self.root / "world_dedup",
            clock=self.clock,
        )
        topology = EventTopologyGraph(
            log_path=self.root / "world_dedup" / "topology_log.jsonl",
            clock=self.clock,
        )
        substrate.subscribe(topology.ingest_event)
        life_obj = Life(
            ident,
            model=lambda *_a, **_kw: stub_model,
            clock=self.clock,
            orient_on_start=False,
        )
        app_obj = AppWorldObject(
            substrate=substrate,
            persist_dir=self.root / "world_dedup" / "app_store",
            moments=self.store,
            chats=life_obj.chats,
            primary_agent_id=ident.id,
            clock=self.clock,
        )
        substrate.register_object(app_obj, caused_by={"kind": "wake", "ref_id": "wake-dedup"})
        server = SimpleNamespace(
            _w2a_moments_store=self.store,
            _w2a_app_object=app_obj,
            world_substrate=substrate,
        )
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
            self.assertGreater(topology.channel_weights(mid, "chat:main")["ref"], 0.0)

            # Direct Life.say / Session.turn without host.say still writes its user row normally.
            direct_res = life_obj.say("main", "不经 host.say 直接发送", wait=True)
            self.assertEqual(direct_res["answer"], "直调回复也正常")
            rows_after = life_obj.chats.read("main")
            self.assertEqual(len([r for r in rows_after if r.get("event") == "user"]), 2)
            self.assertEqual(len([r for r in rows_after if r.get("event") == "reply"]), 2)
        finally:
            life_obj.close()
            life_obj.chats.close()
            topology.close()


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


class ArtifactPreviewHostBridgeTests(unittest.TestCase):
    """Contract §3.5 + #754/#755/#758: owner-locked api['artifact_preview'] bridge."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = _Clock()
        self.personal = self.root / "personal"
        self.personal.mkdir(parents=True, exist_ok=True)
        self.doc_path = self.personal / "notes" / "architecture.txt"
        self.doc_path.parent.mkdir(parents=True, exist_ok=True)
        self.doc_path.write_text("Wave 2 zero-stub architecture summary.", encoding="utf-8")

        self.outside_path = self.root / "outside_secret.txt"
        self.outside_path.write_text("TOP_SECRET_DO_NOT_LEAK", encoding="utf-8")

        self.substrate = SharedSubstrate(
            self.personal,
            persist_dir=self.root / "world",
            clock=self.clock,
        )
        self.commons = CommonsSpace(self.root / "commons", clock=self.clock)
        self.commons.register_member("carbon", "Carbon")
        self.commons.register_member("opus", "Opus")
        self.moments = MomentsStore(self.root / "moments", clock=self.clock)
        self.app_obj = AppWorldObject(
            substrate=self.substrate,
            persist_dir=self.root / "world" / "app_store",
            moments=self.moments,
            commons=self.commons,
            primary_agent_id="carbon",
            clock=self.clock,
        )
        self.substrate.register_object(
            self.app_obj,
            caused_by={"kind": "wake", "ref_id": "wake-preview"},
        )
        self.preview_stub = _ReadOnlyPreviewStub(self.substrate, self.clock)
        self.server = SimpleNamespace(
            world_substrate=self.substrate,
            _w2a_app_object=self.app_obj,
            _w2a_moments_store=self.moments,
            browser_world_object=self.preview_stub,
            background={"agent": SimpleNamespace(get_commons=lambda: self.commons)},
        )

    def tearDown(self) -> None:
        self.commons.close()
        self._tmp.cleanup()

    def test_rejects_raw_paths_missing_source_or_dual_sources_and_handles_missing_browser(self) -> None:
        for bad_req in (
            {},
            {"uri": self.doc_path.as_uri()},
            {"path": str(self.doc_path)},
            {"moment_id": "mom-1", "uri": self.doc_path.as_uri()},
            {"moment_id": "mom-1", "message_id": "seq:1"},
        ):
            with self.subTest(bad_req=bad_req), self.assertRaises(Problem) as ctx:
                agent_host.artifact_preview(self.server, bad_req)
            self.assertEqual(ctx.exception.code, "bad_request")

        server_no_browser = SimpleNamespace(
            world_substrate=self.substrate,
            _w2a_app_object=self.app_obj,
            _w2a_moments_store=self.moments,
        )
        unavail = agent_host.artifact_preview(server_no_browser, {"moment_id": "mom-missing"})
        self.assertFalse(unavail["ok"])
        self.assertFalse(unavail["available"])
        self.assertEqual(unavail["error"], "browser_object_unavailable")

    def test_moment_and_multi_bubble_message_previews_normalize_local_uris_and_enforce_owner_acl(
        self,
    ) -> None:
        # 1. Agent publishes a Moment referencing a relative workspace path -> canonical file:// in WorldEvent + has_shared_artifact=True.
        mom_rec = self.substrate.invoke_object(
            "carbon",
            "app",
            "publish_moment",
            {"text": "刚写完架构笔记", "source_ref": "notes/architecture.txt"},
            target_ids=("https://example.org/inspo",),
            caused_by={"kind": "wake", "ref_id": "wake-share-1"},
        )
        self.assertIs(mom_rec.data["has_shared_artifact"], True)
        self.assertIs(mom_rec.data["moment"]["has_shared_artifact"], True)
        pub_ev = next(
            e for e in reversed(self.substrate.events_since(0)) if e.action == "publish_moment"
        )
        self.assertEqual(pub_ev.uris, (self.doc_path.resolve().as_uri(),))
        self.assertIn("https://example.org/inspo", pub_ev.target_ids)
        mid = mom_rec.data["moment_id"]
        before_ev_count = len(self.substrate.events_since(0))

        res_mom = agent_host.artifact_preview(
            self.server,
            {"viewer": "spoofed_peer", "moment_id": mid},
        )
        self.assertTrue(res_mom["ok"])
        self.assertEqual(res_mom["viewer"], "owner")
        self.assertEqual(res_mom["source_kind"], "moment")
        self.assertEqual(res_mom["source_id"], mid)
        self.assertEqual(res_mom["canonical_uri"], self.doc_path.resolve().as_uri())
        self.assertIn("Wave 2 zero-stub architecture summary.", res_mom["text_excerpt"])
        self.assertEqual(len(self.substrate.events_since(0)), before_ev_count)

        # 2. Multi-bubble send_burst in main chat: preview works on bubble index 1 (opaque msg-<hex> ID)!
        burst_rec = self.substrate.invoke_object(
            "carbon",
            "app",
            "send_burst",
            {
                "chat_id": "main",
                "bubbles": ["主人给你看份草稿", "点下面卡片就能只读预览"],
                "uris": [str(self.doc_path)],
            },
            caused_by={"kind": "wake", "ref_id": "wake-share-2"},
        )
        second_msg_id = burst_rec.data["bubbles"][1]["id"]
        self.assertTrue(second_msg_id.startswith("msg-"))
        res_msg = agent_host.artifact_preview(self.server, {"message_id": second_msg_id})
        self.assertTrue(res_msg["ok"])
        self.assertEqual(res_msg["source_kind"], "message")
        self.assertEqual(res_msg["source_id"], second_msg_id)
        self.assertEqual(res_msg["canonical_uri"], self.doc_path.resolve().as_uri())

        # 3. Share inside a peer-only explicit Commons room (excluding owner) MUST be denied to owner!
        self.commons.create_room(
            "peer-lab",
            "Peer Lab",
            creator_id="carbon",
            members=["carbon", "opus"],
        )
        peer_burst = self.substrate.invoke_object(
            "carbon",
            "app",
            "send_burst",
            {
                "chat_id": "room:peer-lab",
                "bubbles": ["peer-only draft"],
                "uris": [self.doc_path.as_uri()],
            },
            caused_by={"kind": "wake", "ref_id": "wake-peer-only"},
        )
        peer_room_msg_id = peer_burst.data["id"]
        denied_room = agent_host.artifact_preview(self.server, {"message_id": peer_room_msg_id})
        self.assertFalse(denied_room["ok"])
        self.assertNotIn("Wave 2 zero-stub", json.dumps(denied_room))

        # 4. Malicious Moment pointing outside authorized roots -> blocked with zero byte leakage.
        evil_ev = self.app_obj.ingest_incoming_moment(
            sender_id="opus",
            text="check this out",
            source_ref=self.outside_path.as_uri(),
        )
        evil_mid = evil_ev.payload["moment_id"]
        denied_outside = agent_host.artifact_preview(self.server, {"moment_id": evil_mid})
        self.assertFalse(denied_outside["ok"])
        self.assertNotIn("TOP_SECRET_DO_NOT_LEAK", json.dumps(denied_outside))


if __name__ == "__main__":
    unittest.main()
