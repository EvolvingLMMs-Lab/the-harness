"""Offline tests for examples/minimal-channel."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import tomllib
import unittest

PKG_ROOT = Path(__file__).resolve().parent.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from minimal_channel.space import EchoSpace  # noqa: E402


class _Ctx:
    def __init__(self, *, obj: str | None = None, args: dict | None = None):
        self.object = obj
        self.args = args or {}
        self.forms = ["text"]
        self.emitted: list[tuple[str, dict]] = []

    def emit(self, event: str, data: dict, things=None):
        self.emitted.append((event, data))


class MinimalChannelTests(unittest.TestCase):
    def test_channel_toml_declares_all_required_sections_and_secret_env(self):
        data = tomllib.loads((PKG_ROOT / "spaces/echo.toml").read_text(encoding="utf-8"))
        channel = data["channel"]
        for section in ("fields", "login", "groups", "owner", "pairing", "messages"):
            self.assertIn(section, channel)
        secret_fields = [f for f in channel["fields"] if f.get("kind") == "secret"]
        self.assertEqual(len(secret_fields), 1)
        self.assertEqual(secret_fields[0]["env"], "HARNESS_ECHO_TOKEN")

    def test_owner_binding_pairing_groups_and_reply_roundtrip(self):
        async def scenario():
            space = EchoSpace(prefix="[echo]")

            # 1. Owner binds via one-time code
            code_res = await space._owner_code(_Ctx())
            code = code_res["result"]["code"]
            self.assertIsNone(space.receive_inbound(chat="private:alice", user="alice", text=code))
            self.assertEqual(space.owner_user, "alice")

            # 2. Stranger gets pairing code, owner approves
            self.assertIsNone(space.receive_inbound(chat="private:bob", user="bob", text="hi"))
            self.assertEqual(len(space.pending_pairings), 1)
            pair_code = next(iter(space.pending_pairings))
            await space._pair(_Ctx(args={"code": pair_code}))
            self.assertIn("bob", space.paired_users)

            # 3. Group entry & mention filtering
            await space._enter_group(_Ctx(args={"group": "dev", "mode": "mention"}))
            msg = space.receive_inbound(chat="group:dev", user="bob", text="hello", named=False)
            self.assertIsNotNone(msg)
            self.assertFalse(msg["addressed"])
            named_msg = space.receive_inbound(chat="group:dev", user="bob", text="@bot hi", named=True)
            self.assertTrue(named_msg["addressed"])

            # 4. Reply & send produce outbound records
            reply_res = await space._reply(_Ctx(obj=named_msg["id"], args={"text": "pong"}))
            self.assertEqual(reply_res["result"]["text"], "[echo] pong")
            send_res = await space._send(_Ctx(obj="private:alice", args={"text": "status ok"}))
            self.assertEqual(send_res["result"]["chat"], "private:alice")

            # 5. Observe renders chats and messages
            obs = space._observe(_Ctx())
            self.assertIn("text", obs["forms"])
            self.assertIn("@bot hi", obs["forms"]["text"]["data"])

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
