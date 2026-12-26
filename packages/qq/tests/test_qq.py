"""The QQ space against the OneBot 11 simulator: who gets in, what is addressed, and one outcome
for every message sent."""

import asyncio
import unittest
from urllib.parse import urlparse

from agent_space import End, Participant, generate_key
from agent_space.transport import connect

from harness_qq import space as qq
from harness_qq.simulator import Simulator


class World:
    async def __aenter__(self):
        self.onebot = Simulator()
        await self.onebot.start()
        self.owner_key = generate_key()
        self.qq = qq.QQSpace(self.onebot.address, owner_identity=self.owner_key.identity)
        self.listening = asyncio.Event()
        self.task = asyncio.get_running_loop().create_task(self.qq.serve("ws://127.0.0.1:0", self._ready))
        await asyncio.wait_for(self.listening.wait(), 10)
        await self.until(lambda: self.qq.online)
        self.agent = await Participant.connect(self.address, key=generate_key())
        await self.agent.join("member")
        self.events = []
        self.agent.on("event", self.events.append)
        await self.agent.subscribe()
        return self

    def _ready(self, address):
        self.address = address
        self.listening.set()

    async def owner(self):
        p = await Participant.connect(self.address, key=self.owner_key)
        await p.join("owner")
        return p

    async def until(self, ready, seconds=10.0):
        for _ in range(int(seconds / 0.02)):
            if ready():
                return True
            await asyncio.sleep(0.02)
        raise AssertionError("it did not happen")

    def messages(self):
        return [e for e in self.events if e["type"] == "qq.message"]

    async def __aexit__(self, *exc):
        await self.agent.close()
        await self.qq.space.close()
        await asyncio.wait_for(self.task, 10)
        await self.onebot.close()


def run(coro):
    return asyncio.run(coro)


class Chats(unittest.TestCase):
    def test_every_message_is_handed_on_whoever_sent_it(self):
        async def go():
            async with World() as w:
                w.onebot.group_message(123, 7, "just talking")
                w.onebot.private_message(55, "who are you")
                await w.until(lambda: len(w.messages()) == 2)
                group, private = (one["data"] for one in w.messages())
                self.assertEqual((group["chat"], group["addressed"]), ("group:123", False))
                self.assertEqual((private["chat"], private["from"], private["addressed"]), ("private:55", "qq:55", True))
                self.assertEqual(w.messages()[0]["source"], "outside")
                self.assertEqual(w.onebot.sent, [])  # nobody is answered by the space itself
        run(go())

    def test_an_at_or_a_reply_to_its_message_addresses_it(self):
        async def go():
            async with World() as w:
                w.onebot.group_message(123, 7, "hey you", at_self=True)
                await w.until(lambda: len(w.messages()) == 1)
                named = w.messages()[0]
                self.assertTrue(named["data"]["named"] and named["data"]["addressed"])
                out = await w.agent.act("qq.reply", named["data"]["message"], {"text": "hello"})
                self.assertIs(out.end, End.DONE)
                sent = w.onebot.sent[-1]
                self.assertEqual((sent["action"], sent["group_id"]), ("send_group_msg", 123))
                self.assertEqual(sent["message"][0], {"type": "reply", "data": {"id": named["data"]["message_id"]}})
                w.onebot.group_message(123, 8, "answering the bot", reply_to=int(out.result["message_id"]))
                await w.until(lambda: len(w.messages()) == 2)
                self.assertTrue(w.messages()[1]["data"]["addressed"])
                # Its own message is an event of its own presence, not a message to react to.
                own = [e for e in w.events if e["type"] == "qq.sent"]
                self.assertTrue(own and own[0]["source"].startswith("presence/"))
        run(go())

    def test_a_file_is_one_message_more(self):
        async def go():
            async with World() as w:
                out = await w.agent.act("qq.send", "private:55", {"text": "look", "blocks": [
                    {"type": "text", "text": "look"}, {"type": "image", "mimeType": "image/png", "data": "iVBORw=="}]})
                self.assertIs(out.end, End.DONE)
                self.assertEqual([one["message"][0] for one in w.onebot.sent], [{"type": "text", "data": {"text": "look"}}, {"type": "image", "data": {"file": "base64://iVBORw=="}}])
                self.assertEqual(out.result["message"], f"msg:{out.result['message_id']}")
        run(go())


class Sending(unittest.TestCase):
    def setUp(self):
        self.receipt = qq.RECEIPT_SECONDS
        qq.RECEIPT_SECONDS = 0.5

    def tearDown(self):
        qq.RECEIPT_SECONDS = self.receipt

    def test_every_receipt_is_one_outcome(self):
        async def go():
            async with World() as w:
                send = lambda: w.agent.act("qq.send", "group:123", {"text": "hi"})  # noqa: E731
                self.assertIs((await send()).end, End.DONE)
                for mode, end, code in (("async", End.UNKNOWN, "onebot.async"), ("failed", End.FAILED, "onebot.failed"),
                                        ("silent", End.UNKNOWN, "onebot.timeout")):
                    w.onebot.mode = mode
                    out = await send()
                    self.assertEqual((out.end, out.reason.code), (end, code), mode)
                self.assertEqual(out.known, {"handed_to_onebot": True})
                self.assertEqual(out.unconfirmed, ["delivered"])
                w.onebot.mode = "drop"
                out = await send()
                self.assertEqual((out.end, out.reason.code), (End.UNKNOWN, "onebot.closed"))
                await w.onebot.close()
                await w.until(lambda: not w.qq.online and w.qq.conn is None)
                out = await send()
                self.assertEqual((out.end, out.reason.code), (End.REFUSED, "qq.offline"))
                out = await w.agent.act("qq.send", "group:none", {"text": "hi"})
                self.assertEqual((out.end, out.reason.code), (End.REFUSED, "qq.unknown_chat"))
        run(go())

    def test_closing_the_simulator_drops_active_kicked_and_in_flight_connections(self):
        async def go():
            sim = Simulator()
            address = await sim.start()
            port = urlparse(address).port
            first_closed = asyncio.Event()
            second_closed = asyncio.Event()
            first = await connect(address)
            first.on_close = first_closed.set
            for _ in range(200):
                if len(sim.connections) == 1:
                    break
                await asyncio.sleep(0.01)
            second = await connect(address)
            second.on_close = second_closed.set
            for _ in range(200):
                if len(sim.kicked) == 1 and len(sim.connections) == 1:
                    break
                await asyncio.sleep(0.01)
            self.assertEqual((len(sim.kicked), len(sim.connections)), (1, 1))

            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                await asyncio.sleep(0.02)
                closing = asyncio.create_task(sim.close())
                await asyncio.sleep(0.02)
                try:
                    writer.write(
                        b"GET / HTTP/1.1\r\n"
                        b"Host: 127.0.0.1\r\n"
                        b"Upgrade: websocket\r\n"
                        b"Connection: Upgrade\r\n"
                        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                        b"Sec-WebSocket-Version: 13\r\n\r\n"
                    )
                    await writer.drain()
                except (ConnectionError, OSError):
                    pass
                await asyncio.wait_for(closing, 1.5)
                await asyncio.wait_for(first_closed.wait(), 2.0)
                await asyncio.wait_for(second_closed.wait(), 2.0)
                await asyncio.sleep(0.05)
                self.assertEqual(sim.connections, [])
                self.assertEqual(sim.kicked, [])
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionError, OSError):
                    pass
        run(go())


if __name__ == "__main__":
    unittest.main()
