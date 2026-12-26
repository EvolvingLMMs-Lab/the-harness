"""Contract tests for connected-channel local attachments entering the world as content blocks (`harness_agent.runtime.life_chat`)."""

from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_life_contents import ContentCase, GIF  # first: it finds the packages
from test_life_world import until

from harness_agent.places import chats as chats_module
from harness_agent.runtime import world_ask
from harness_agent.world import blocks

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class ChannelAttachmentTests(ContentCase):
    def _write_temp_file(self, name: str, data: bytes) -> Path:
        folder = Path(tempfile.mkdtemp(prefix="harness_channel_att_"))
        self.addCleanup(lambda: (folder / name).unlink(missing_ok=True) or folder.rmdir())
        target = folder / name
        target.write_bytes(data)
        return target

    def test_private_message_with_text_and_image_stores_attachment_block(self):
        self.connected(self.ada)
        photo = self._write_temp_file("photo.png", PNG)
        att = {"kind": "image", "image_key": "img_1", "path": str(photo), "name": "photo.png", "mime": "image/png", "size": len(PNG)}
        self.ada.tell("echo", self.entry("private:u1", "check this", attachments=[att]))
        self.comes(self.ada, "chat/echo:u1", ({"platform": "echo", "account": "u1"}, "check this", "received"))

        msg = self.content(self.ada, "/App/chat/echo:u1/1")
        msg_blocks = msg["content"]["blocks"]
        self.assertEqual([(b["type"], b.get("name")) for b in msg_blocks], [("text", None), ("resource_link", "photo.png")])
        self.assertEqual(msg_blocks[1]["uri"], "/App/chat/echo:u1/1/attachment-1")
        self.assertEqual(msg_blocks[1]["mimeType"], "image/png")

        # Deleting the channel's local cache file does not break reading from the Agent's store.
        photo.unlink()
        self.assertEqual(self.holds(self.ada, "/App/chat/echo:u1/1/attachment-1"), PNG)

        [chat_row] = [row for row in self.ask("chats")["chats"] if row.get("place") == "echo"]
        [record] = self.ask("chat", chat=chat_row["chat"])["records"]
        self.assertEqual(record["text"], "check this")
        self.assertEqual([(f["name"], f["type"], f["size"]) for f in record["files"]], [("photo.png", "image/png", len(PNG))])

    def test_image_only_private_message_has_resource_link_without_text_block(self):
        self.connected(self.ada)
        photo = self._write_temp_file("only.gif", GIF)
        att = {"kind": "image", "image_key": "img_2", "path": str(photo), "name": "only.gif", "mime": "image/gif"}
        self.ada.tell("echo", self.entry("private:u1", "", attachments=[att]))
        self.comes(self.ada, "chat/echo:u1", ({"platform": "echo", "account": "u1"}, "", "received"))

        msg_blocks = self.content(self.ada, "/App/chat/echo:u1/1")["content"]["blocks"]
        self.assertEqual([b["type"] for b in msg_blocks], ["resource_link"])
        self.assertEqual(self.holds(self.ada, "/App/chat/echo:u1/1/attachment-1"), GIF)

    def test_group_message_with_image_stores_attachment_block(self):
        self.connected(self.ada)
        photo = self._write_temp_file("group.png", PNG)
        att = {"kind": "image", "image_key": "img_g", "path": str(photo), "name": "group.png", "mime": "image/png"}
        self.ada.tell("echo", self.entry("group:g1", "in group", attachments=[att]))
        name = "group_chat/echo:group%3Ag1"
        self.comes(self.ada, name, ({"platform": "echo", "account": "u1"}, "in group", "received"))

        msg_blocks = self.content(self.ada, f"/App/{name}/1")["content"]["blocks"]
        self.assertEqual([(b["type"], b.get("name")) for b in msg_blocks], [("text", None), ("resource_link", "group.png")])
        self.assertEqual(self.holds(self.ada, f"/App/{name}/1/attachment-1"), PNG)

    def test_incoming_channel_image_reaches_model_as_image_block_and_degrades_when_no_vision(self):
        from harness_agent.agent import Reply

        seen_vision: list[list[dict]] = []
        seen_text_only: list[list[dict]] = []
        vision_chat = SimpleNamespace(images=True, takes_files=False)
        text_chat = SimpleNamespace(images=False, takes_files=False)

        def capture_vision(context, _call, _stopped):
            seen_vision.append(world_ask.told(context.for_model(world_ask.over_http(vision_chat))))
            return Reply()

        self.ada.given_ask.answer = capture_vision
        self.connected(self.ada)
        photo = self._write_temp_file("wake.png", PNG)
        att = {"kind": "image", "image_key": "img_w", "path": str(photo), "name": "wake.png", "mime": "image/png"}
        self.ada.tell("echo", self.entry("private:u1", "describe this", message="msg:1", attachments=[att]))
        self.assertTrue(until(lambda: bool(seen_vision), 15))
        self.settled(self.ada)

        image_blocks = [b for b in seen_vision[0] if b["type"] == "image"]
        self.assertEqual(len(image_blocks), 1)
        self.assertEqual(image_blocks[0]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(image_blocks[0]["data"]), PNG)

        def capture_text_only(context, _call, _stopped):
            seen_text_only.append(world_ask.told(context.for_model(world_ask.over_http(text_chat))))
            return Reply()

        self.ada.given_ask.answer = capture_text_only
        self.ada.tell("echo", self.entry("private:u2", "no vision", message="msg:2", attachments=[att]))
        self.assertTrue(until(lambda: bool(seen_text_only), 15))

        self.assertEqual([b for b in seen_text_only[0] if b["type"] == "image"], [])
        self.assertTrue(any("wake.png" in (blocks.said_in(b) or "") for b in seen_text_only[0]))

    def test_invalid_duplicate_remote_and_oversized_attachments_are_skipped_safely(self):
        self.connected(self.ada)
        photo = self._write_temp_file("dup.png", PNG)
        empty = self._write_temp_file("empty.png", b"")
        big = self._write_temp_file("big.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        missing = str(photo.parent / "does-not-exist.png")

        attachments = [
            {"kind": "image", "path": str(photo), "name": "dup.png", "mime": "image/png"},
            {"kind": "image", "path": str(photo), "name": "dup2.png", "mime": "image/png"},  # duplicate path
            {"kind": "image", "path": missing, "name": "missing.png", "mime": "image/png"},
            {"kind": "image", "path": str(photo.parent), "name": "dir", "mime": "image/png"},
            {"kind": "image", "path": str(empty), "name": "empty.png", "mime": "image/png"},
            {"kind": "image", "url": "https://cdn.example.com/remote.png", "filename": "remote.png"},
            {"kind": "image", "path": str(big), "name": "big.png", "mime": "image/png"},
            "not-a-dict",
        ]
        with mock.patch("harness_agent.runtime.life_chat.ATTACHMENT_BYTES", len(PNG) + 8):
            self.ada.tell("echo", self.entry("private:u1", "mixed", attachments=attachments))
            self.comes(self.ada, "chat/echo:u1", ({"platform": "echo", "account": "u1"}, "mixed", "received"))

        msg_blocks = self.content(self.ada, "/App/chat/echo:u1/1")["content"]["blocks"]
        links = [b for b in msg_blocks if b["type"] == "resource_link"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["name"], "dup.png")
        self.assertEqual(self.holds(self.ada, links[0]["uri"]), PNG)
        self.assertGreater(chats_module.ATTACHMENT_BYTES, 0)


if __name__ == "__main__":
    unittest.main()
