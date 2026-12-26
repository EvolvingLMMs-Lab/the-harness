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
        for section in ("fields", "login", "groups", "admission", "messages", "things"):
            self.assertIn(section, channel)
        secret_fields = [f for f in channel["fields"] if f.get("kind") == "secret"]
        self.assertEqual(len(secret_fields), 1)
        self.assertEqual(secret_fields[0]["env"], "HARNESS_ECHO_TOKEN")

    def test_whatever_arrives_is_handed_on_and_answered(self):
        async def scenario():
            space = EchoSpace(prefix="[echo]")
            stranger = space.receive_inbound(chat="private:bob", user="bob", text="hi")
            self.assertEqual((stranger["from"], stranger["addressed"]), ("echo:bob", True))
            self.assertFalse(space.receive_inbound(chat="group:dev", user="bob", text="hello")["addressed"])
            named = space.receive_inbound(chat="group:dev", user="bob", text="@bot hi", named=True)
            self.assertTrue(named["addressed"])
            self.assertEqual(len([e for e in space.space.store.read() if e["type"] == "echo.message"]), 3)

            reply = await space._reply(_Ctx(obj=named["id"], args={"text": "pong"}))
            self.assertEqual((reply["result"]["text"], reply["result"]["reply_to"]), ("[echo] pong", named["id"]))
            sent = await space._send(_Ctx(obj="private:alice", args={"text": "status ok"}))
            self.assertEqual(sent["result"]["chat"], "private:alice")
            self.assertEqual((await space._groups(_Ctx()))["result"]["groups"], [{"group": "dev", "name": "dev"}])

            obs = space._observe(_Ctx())
            self.assertIn("@bot hi", obs["forms"]["text"]["data"])

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
