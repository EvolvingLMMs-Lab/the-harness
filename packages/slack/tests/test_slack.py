"""Offline Slack Socket Mode checks with a real local ASP participant."""

import asyncio
import base64
import json
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agent_space import End, OutcomeError, Participant, generate_key, transport

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness_slack.space import SlackChannel, VOCABULARY, main
from harness_slack.transport import SlackError

ROOT = Path(__file__).resolve().parents[1]


def callback(**event):
    return {
        "type": "event_callback", "team_id": "T1",
        "authorizations": [{"is_bot": True, "user_id": "U1", "team_id": "T1"}],
        "event": {"type": "app_mention", "user": "U2", "channel": "C1",
                  "text": "<@U1> help", "ts": "100.00", **event},
    }


class SlackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.owner = generate_key()
        self.api = AsyncMock()
        self.channel = self.create()

    def create(self):
        channel = SlackChannel(self.api, "T1", "U1", self.owner.identity, self.data)
        self.addAsyncCleanup(channel.space.close)
        return channel

    def test_manifest_and_environment_only_credentials(self):
        package = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))["package"]
        self.assertRegex(package["harness"], r"^>=\d+\.\d+(?:\.\d+)?,<2$")
        channel = tomllib.loads((ROOT / "spaces/slack.toml").read_text(encoding="utf-8"))["channel"]
        self.assertEqual([f["id"] for f in channel["fields"]], ["allow"])
        self.assertLessEqual({channel["messages"]["event"], channel["messages"]["changed"]}, set(VOCABULARY["events"]))
        self.assertEqual(channel["messages"]["private"], "dm:")
        self.assertEqual({v: d["effect"] for v, d in VOCABULARY["verbs"].items()}, {
            "slack.send": "send", "slack.reply": "send", "slack.react": "send", "slack.read_history": "read",
        })
        self.assertEqual({channel["admission"][name] for name in ("people", "groups")}, {"allow"})
        args = ["--owner", self.owner.identity, "--config", str(self.data / "account.json")]
        with patch.dict("os.environ", {}, clear=True), patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                main(args)

    async def test_team_sender_and_thread_boundaries_survive_restart(self):
        channel = self.channel
        for rejected in (
            None, {}, callback() | {"team_id": "T2"}, callback() | {"authorizations": []},
            callback() | {"authorizations": [{"is_bot": True, "team_id": "T1", "user_id": "U3"}]},
            callback(user="U1"), callback(bot_id="B1"),
            callback(subtype="message_changed"), callback(text=None), callback(ts=[]),
            callback(type="message", channel="D2", channel_type="mpim"),
        ):
            channel.receive(rejected)
        self.assertFalse(channel.recent)
        channel.receive(callback())
        channel.receive(callback(type="message"))
        self.assertEqual(len(channel.recent), 1)
        space_id = channel.space.id
        await channel.space.close()
        channel = self.create()
        self.assertEqual(channel.space.id, space_id)
        channel.receive(callback())
        channel.receive(callback(type="message", text="reply", thread_ts="100.00", ts="101.00"))
        channel.receive(callback(type="message", channel="D2", channel_type="im"))
        # Whoever says something, and wherever, it is handed on; whether it comes in is not decided here.
        channel.receive(callback(type="message", channel="D9", channel_type="im", user="U9"))
        channel.receive(callback(channel="C2", type="message", text="to the others", thread_ts="100.00", ts="102.00"))
        self.assertEqual([(m["kind"], m["chat"], m["addressed"]) for m in channel.recent], [
            ("mention", "group:C1", True), ("thread", "group:C1", True), ("dm", "dm:U2", True), ("dm", "dm:U9", True), ("channel", "group:C2", False)])

    def told(self, kind="slack.changed"):
        return [entry["data"] for entry in self.channel.space.store.read() if entry["type"] == kind]

    async def test_a_message_that_is_edited_or_deleted_is_told(self):
        self.channel.receive(callback(type="message", channel="D2", channel_type="im", text="tea at 4"))
        self.channel.receive(callback(ts="101.00"))

        def changes(channel="D2", ts="100.00", **message):
            self.channel.receive(callback(type="message", subtype="message_changed", hidden=True, channel=channel, ts="200.00", user=None, text=None,
                                          message={"type": "message", "user": "U2", "ts": ts} | message))

        changes(text="tea at 4", attachments=[{}])  # it only looks otherwise
        changes(text="who knows", ts="99.00")  # one that was not handed on
        changes(text="who knows", channel="C1")
        self.assertEqual(self.told(), [])
        changes(text="tea at 5")
        changes(text="tea at 5")
        edited = {"chat": "dm:U2", "message": "slack:D2:100.00", "change": "edited", "text": "tea at 5", "from": "U2"}
        self.assertEqual(self.told(), [edited])
        for _ in range(2):
            self.channel.receive(callback(type="message", subtype="message_deleted", hidden=True, channel="D2", ts="201.00", deleted_ts="100.00"))
        changes(channel="C1", ts="101.00", subtype="tombstone", text="This message was deleted.")
        self.assertEqual(self.told()[1:], [{"chat": "dm:U2", "message": "slack:D2:100.00", "change": "withdrawn"},
                                           {"chat": "group:C1", "message": "slack:C1:101.00", "change": "withdrawn"}])
        self.assertEqual(self.told("slack.message")[0]["text"], "tea at 4")  # the record is what it was

    async def participant(self):
        listener = await self.channel.space.listen("ws://127.0.0.1:0")
        async with await Participant.connect(listener.address, key=generate_key()) as outsider:
            with self.assertRaises(OutcomeError) as denied:
                await outsider.join("owner")
            self.assertIn("forbidden", str(denied.exception))
        owner = await Participant.connect(listener.address, key=self.owner)
        self.addAsyncCleanup(owner.close)
        await owner.join("owner")
        return owner

    async def test_asp_effects_use_only_observed_destinations_and_thread_roots(self):
        owner = await self.participant()
        refused = await owner.act("slack.send", "group:C1", {"text": "offline"})
        self.assertEqual(refused.end, End.REFUSED)
        self.channel.online.is_now(True)
        for verb, target, fields in (
            ("send", "group:none", {"text": "no chat"}),
            ("send", "dm:none", {"text": "no person"}),
            ("reply", "msg:C1:33.44", {"text": "forged"}),
            ("react", "msg:C3:100.00", {"emoji": "eyes"}),
            ("read_history", "group:C1", {"channel": "C3"}),
        ):
            result = await owner.act(f"slack.{verb}", target, fields)
            self.assertEqual(result.end, End.REFUSED, result)
        self.api.call.assert_not_awaited()
        self.channel.receive(callback(thread_ts="99.00"))
        message = self.channel.recent[-1]["message"]
        self.api.call.return_value = {"ok": True, "channel": "C1", "ts": "110.00"}
        reply = await owner.act("slack.reply", message, {"text": "thread reply"})
        self.assertEqual(reply.end, End.DONE, reply)
        self.api.call.assert_awaited_with("chat.postMessage", channel="C1", text="thread reply",
                                          thread_ts="99.00", unfurl_links=False, unfurl_media=False)
        reaction = await owner.act("slack.react", message, {"emoji": "eyes"})
        self.assertEqual(reaction.end, End.DONE, reaction)
        self.api.call.assert_awaited_with("reactions.add", channel="C1", timestamp="100.00", name="eyes")
        sent = await owner.act("slack.send", "group:C1", {"text": "new"})
        self.assertEqual(sent.end, End.DONE, sent)
        self.assertEqual(sent.result["message"], "slack:C1:110.00")
        self.assertNotIn("thread_ts", self.api.call.await_args.kwargs)
        self.channel.receive(callback(type="message", text="follow up", ts="111.00", thread_ts="110.00"))
        self.assertEqual(self.channel.recent[-1]["ts"], "111.00")
        self.channel.receive(callback(type="message", channel="D2", channel_type="im"))
        self.api.call.return_value = {"ok": True, "messages": [{"ts": "105.00", "user": "U2", "text": "你好"}]}
        history = await owner.act("slack.read_history", "dm:U2", {"limit": 5})
        self.assertEqual(history.end, End.DONE, history)
        self.assertEqual(history.result["messages"][0]["text"], "你好")
        self.api.call.assert_awaited_with("conversations.history", channel="D2", limit=5)

    async def test_who_never_wrote_can_be_written_to_and_files_go_both_ways(self):
        self.channel.online.is_now(True)
        owner = await self.participant()
        picture = base64.b64encode(b"\x89PNG").decode()
        answers = {"conversations.open": {"channel": {"id": "D7"}}, "chat.postMessage": {"channel": "D7", "ts": "5.00"},
                   "files.getUploadURLExternal": {"upload_url": "https://files.slack.com/upload/v1/x", "file_id": "F1"}, "files.completeUploadExternal": {"files": [{"id": "F1"}]}}
        self.api.call.side_effect = lambda method, **_fields: {"ok": True} | answers[method]
        sent = await owner.act("slack.send", "dm:U7", {"text": "look", "blocks": [
            {"type": "text", "text": "look"}, {"type": "resource", "resource": {"uri": "a.png", "mimeType": "image/png", "blob": picture}}]})
        self.assertEqual((sent.end, sent.result["message"]), (End.DONE, "slack:D7:5.00"))
        self.assertEqual([call.args[0] for call in self.api.call.await_args_list], ["conversations.open", "chat.postMessage", "files.getUploadURLExternal", "files.completeUploadExternal"])
        self.assertEqual(self.api.upload.await_args.args[1].data, b"\x89PNG")
        self.api.file.return_value = b"\x89PNG"
        self.channel.receive(callback(type="message", subtype="file_share", channel="D7", channel_type="im", user="U7", text="and this", ts="6.00",
                                      files=[{"name": "b.png", "mimetype": "image/png", "url_private": "https://files.slack.com/b.png", "size": 4}]))
        self.channel.receive(callback(type="message", channel="D7", channel_type="im", user="U7", text="after it", ts="7.00"))
        await self.channel.coming.over()
        first, second = self.told("slack.message")
        self.assertEqual([one["type"] for one in first["blocks"]], ["text", "image"])
        self.assertEqual((first["blocks"][1]["data"], second["text"]), (picture, "after it"))

    async def test_ambiguous_send_is_never_retried(self):
        self.channel.online.is_now(True)
        owner = await self.participant()
        self.api.call.side_effect = [SlackError("lost", uncertain=True), {"ok": True},
                                     {"ok": True, "channel": "C2", "ts": "1.00"}, SlackError("not_in_channel")]
        for expected in (End.UNKNOWN, End.UNKNOWN, End.UNKNOWN, End.FAILED):
            receipt = await owner.act("slack.send", "group:C1", {"text": "hi"})
            self.assertEqual(receipt.end, expected, receipt)
            if expected == End.UNKNOWN:
                self.assertEqual(receipt.reason.code, "slack.delivery_unknown")
        self.assertEqual(self.api.call.await_count, 4)
        self.assertFalse(self.channel.threads)
        self.api.call.side_effect = None
        self.api.call.return_value = {"ok": True}
        receipt = await owner.act("slack.read_history", "group:C1", {})
        self.assertEqual(receipt.end, End.FAILED, receipt)

    async def test_serve_waits_for_owner_and_routes_dm_without_leaking_text_to_observe(self):
        accepted = asyncio.Queue()
        listener = await transport.listen("ws://127.0.0.1:0", accepted.put_nowait)
        self.addAsyncCleanup(listener.close)

        async def connect():
            return await transport.connect(listener.address)

        self.api.open_socket.side_effect = connect
        ready = asyncio.get_running_loop().create_future()
        serving = asyncio.create_task(self.channel.serve("ws://127.0.0.1:0", ready.set_result))
        try:
            async with asyncio.timeout(5):
                async with await Participant.connect(await ready, key=self.owner) as owner:
                    self.api.open_socket.assert_not_awaited()
                    await owner.join("owner")
                    server = await accepted.get()
                    ack = asyncio.Event()
                    server.on_message = lambda text: ack.set()
                    server.send({"type": "hello"})
                    server.send({"type": "events_api", "envelope_id": "dm",
                                 "payload": callback(type="message", channel="D2", channel_type="im", text="private text")})
                    await ack.wait()
                    observed = await owner.observe(["text"])
                    self.assertNotIn("private text", str(observed))
                    self.assertIn("dm:U2", str(observed))
                    self.api.call.return_value = {"ok": True, "channel": "D2", "ts": "111.00"}
                    result = await owner.act("slack.reply", self.channel.recent[-1]["message"], {"text": "hello"})
                    self.assertEqual(result.end, End.DONE, result)
                    self.api.call.assert_awaited_with("chat.postMessage", channel="D2", text="hello",
                                                      unfurl_links=False, unfurl_media=False)
        finally:
            serving.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await serving
        self.assertFalse(self.channel.online)

    async def test_failed_record_is_not_acknowledged_and_can_be_retried(self):
        socket = Mock(aclose=AsyncMock())
        session = asyncio.create_task(self.channel.session(socket))
        try:
            await asyncio.sleep(0)
            socket.on_message(json.dumps({"type": "hello"}))
            frame = json.dumps({"type": "events_api", "envelope_id": "message", "payload": callback()})
            with patch.object(self.channel.space, "emit", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    socket.on_message(frame)
            socket.send.assert_not_called()
            socket.on_message(frame)
            socket.send.assert_called_once_with({"envelope_id": "message"})
            self.assertEqual(len(self.channel.recent), 1)
        finally:
            socket.on_close()
            await session

    async def test_socket_acks_retries_and_shuts_down_with_real_websockets(self):
        accepted, acks = asyncio.Queue(), asyncio.Queue()
        listener = await transport.listen("ws://127.0.0.1:0", accepted.put_nowait)
        self.addAsyncCleanup(listener.close)
        delays = []

        async def sleep(delay):
            delays.append(delay)

        async def connect():
            if self.api.open_socket.await_count < 3:
                raise SlackError("down")
            return await transport.connect(listener.address)

        self.api.open_socket.side_effect = connect
        self.channel.admit({"participant": self.owner.identity})
        task = asyncio.create_task(self.channel.gateway(sleep=sleep))
        try:
            async with asyncio.timeout(5):
                for attempt in range(2):
                    server = await accepted.get()
                    server.on_message = lambda text: acks.put_nowait(json.loads(text))
                    server.send({"type": "hello"})
                    server.send_raw("bad JSON")
                    server.send({"type": "events_api", "envelope_id": "one", "payload": callback()})
                    server.send({"type": "interactive", "envelope_id": "two"})
                    self.assertEqual(await acks.get(), {"envelope_id": "one"})
                    self.assertEqual(await acks.get(), {"envelope_id": "two"})
                    self.assertTrue(self.channel.online)
                    if not attempt:
                        server.send({"type": "disconnect", "reason": "refresh_requested"})
                self.assertEqual(delays[:2], [1, 2])
                self.assertEqual(len(self.channel.recent), 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(self.channel.online)
        self.assertEqual(self.api.open_socket.await_count, 4)
