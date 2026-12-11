"""Offline Discord channel tests over a local mock Gateway WebSocket + REST server and ASP."""

from __future__ import annotations

import asyncio
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import tomllib
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
PKG = Path(__file__).resolve().parents[1]
for path in (str(ROOT / "src"), str(PKG)):
    if path not in sys.path:
        sys.path.insert(0, path)

from agent_space import End, Participant, generate_key  # noqa: E402
from agent_space.space import Refused  # noqa: E402
from agent_space.transport import listen  # noqa: E402

from harness_discord import space as discord  # noqa: E402
from harness_discord.transport import DiscordAPI, chunk_message  # noqa: E402


class MockDiscordServer:
    """Local mock Discord REST API + Gateway WebSocket server."""

    def __init__(self, token: str = "Bot.TEST_SECRET_TOKEN", bot_id: str = "888001",
                 username: str = "harness_discord_bot"):
        self.token = token
        self.bot_id = bot_id
        self.username = username
        self.sent: list[dict] = []
        self.reactions: list[tuple[str, str, str]] = []
        self.heartbeats: int = 0
        self.identifies: list[dict] = []
        self.send_mode = "ok"
        self._msg_seq = 1000
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.api_base = ""
        self.gateway_url = ""
        self._listener = None
        self._gw_conns: list = []

    async def start(self) -> tuple[str, str]:
        self._listener = await listen("ws://127.0.0.1:0", self._accept_gw)
        self.gateway_url = self._listener.address

        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                return

            def _reply_json(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def _handle(self, method: str) -> None:
                if self.headers.get("Authorization") != f"Bot {parent.token}":
                    self._reply_json(401, {"code": 0, "message": "401: Unauthorized"})
                    return
                path = urlparse(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length else b""
                body = json.loads(raw_body.decode("utf-8")) if raw_body else None

                if method == "GET" and path.endswith("/gateway/bot"):
                    self._reply_json(200, {"url": parent.gateway_url})
                    return
                if method == "POST" and path.endswith("/users/@me/channels"):
                    rid = str((body or {}).get("recipient_id") or "")
                    self._reply_json(200, {"id": f"dm_{rid}"})
                    return
                if method == "POST" and "/messages" in path:
                    if parent.send_mode == "api_error":
                        self._reply_json(400, {"code": 50006, "message": "Cannot send an empty message"})
                        return
                    if parent.send_mode == "bad_json":
                        raw = b"bad-json"
                        self.send_response(500)
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    if parent.send_mode == "drop":
                        self.connection.close()
                        return
                    parent._msg_seq += 1
                    mid = str(parent._msg_seq)
                    cid = path.split("/channels/")[1].split("/messages")[0]
                    rec = {"id": mid, "channel_id": cid, **(body or {})}
                    parent.sent.append(rec)
                    self._reply_json(200, rec)
                    return
                if method == "PUT" and "/reactions/" in path:
                    parts = path.split("/")
                    cid, mid, emoji = parts[-5], parts[-3], parts[-2]
                    parent.reactions.append((cid, mid, emoji))
                    self._reply_json(200, {})
                    return
                self._reply_json(404, {"message": "Not Found"})

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_PUT(self) -> None:
                self._handle("PUT")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.api_base = f"http://{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.api_base, self.gateway_url

    def _accept_gw(self, conn) -> None:
        self._gw_conns.append(conn)
        conn.on_message = lambda text: self._on_gw_msg(conn, text)
        conn.on_close = lambda: self._gw_conns.remove(conn) if conn in self._gw_conns else None
        asyncio.get_running_loop().call_later(
            0.02, lambda: not conn.closed and conn.send({"op": 10, "d": {"heartbeat_interval": 80}})
        )

    def _on_gw_msg(self, conn, text: str) -> None:
        frame = json.loads(text)
        op = frame.get("op")
        if op == 1:
            self.heartbeats += 1
            conn.send({"op": 11})
        elif op == 2:
            self.identifies.append(frame.get("d") or {})
            conn.send({
                "op": 0, "s": 1, "t": "READY",
                "d": {"user": {"id": self.bot_id, "username": self.username}},
            })
            conn.send({
                "op": 0, "s": 2, "t": "GUILD_CREATE",
                "d": {
                    "id": "g1", "name": "Dev Server",
                    "channels": [{"id": "c1", "type": 0, "name": "general"}],
                    "threads": [{"id": "t1", "type": 11, "name": "issue-584"}],
                },
            })

    def push_dispatch(self, event_type: str, data: dict) -> None:
        frame = {"op": 0, "s": 10, "t": event_type, "d": data}
        for conn in list(self._gw_conns):
            conn.send(frame)

    def force_reconnect(self) -> None:
        frame = {"op": 7, "d": None}
        for conn in list(self._gw_conns):
            conn.send(frame)

    def push_dm(self, user_id: str, content: str, *, username: str = "alice",
                attachments: list | None = None) -> str:
        self._msg_seq += 1
        mid = str(self._msg_seq)
        self.push_dispatch("MESSAGE_CREATE", {
            "id": mid,
            "channel_id": f"dm_{user_id}",
            "author": {"id": user_id, "username": username, "bot": False},
            "content": content,
            "attachments": attachments or [],
            "mentions": [],
        })
        return mid

    def push_guild_msg(self, channel_id: str, user_id: str, content: str, *, mention_bot: bool = False,
                       referenced_message: dict | None = None, attachments: list | None = None) -> str:
        self._msg_seq += 1
        mid = str(self._msg_seq)
        mentions = [{"id": self.bot_id, "username": self.username}] if mention_bot else []
        self.push_dispatch("MESSAGE_CREATE", {
            "id": mid,
            "guild_id": "g1",
            "channel_id": channel_id,
            "author": {"id": user_id, "username": f"user_{user_id}", "bot": False},
            "content": content,
            "mentions": mentions,
            "referenced_message": referenced_message,
            "attachments": attachments or [],
        })
        return mid

    async def close(self) -> None:
        for conn in list(self._gw_conns):
            conn.drop()
        if self._listener is not None:
            await self._listener.close()
            self._listener = None
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


class World:
    def __init__(self, *, dm: str = "pairing", groups: dict[str, str] | None = None,
                 owner: str | None = None, paired: list[str] | None = None):
        self.initial = {"identity": "default", "dm": dm, "groups": groups or {},
                        "owner": owner, "paired": paired or []}

    async def __aenter__(self):
        self.folder = tempfile.TemporaryDirectory()
        self.config_path = Path(self.folder.name) / "discord.json"
        self.server = MockDiscordServer()
        api_base, gw_url = await self.server.start()
        self.initial["api_base"] = api_base
        self.initial["gateway_url"] = gw_url
        self.config_path.write_text(json.dumps(self.initial), encoding="utf-8")
        self.settings = discord.Settings(self.config_path)
        self.owner_key = generate_key()
        self.channel = discord.DiscordSpace(
            self.server.token,
            settings=self.settings,
            api_base=api_base,
            gateway_url=gw_url,
            owner_identity=self.owner_key.identity,
        )
        self.listening = asyncio.Event()
        self.task = asyncio.create_task(self.channel.serve("ws://127.0.0.1:0", self._ready))
        await asyncio.wait_for(self.listening.wait(), 10)
        await self.until(lambda: self.channel.online)
        self.member = await Participant.connect(self.address, key=generate_key())
        await self.member.join("member")
        self.events: list[dict] = []
        self.member.on("event", self.events.append)
        await self.member.subscribe()
        self.owners: list[Participant] = []
        return self

    def _ready(self, address: str) -> None:
        self.address = address
        self.listening.set()

    async def owner(self) -> Participant:
        p = await Participant.connect(self.address, key=self.owner_key)
        await p.join("owner")
        self.owners.append(p)
        return p

    async def until(self, ready, seconds: float = 10.0) -> bool:
        for _ in range(int(seconds / 0.02)):
            if ready():
                return True
            await asyncio.sleep(0.02)
        raise AssertionError("it did not happen")

    def messages(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "discord.message"]

    async def __aexit__(self, *exc) -> None:
        for p in self.owners:
            await p.close()
        await self.member.close()
        await self.channel.space.close()
        await asyncio.wait_for(self.task, 10)
        await self.server.close()
        self.folder.cleanup()


def run(coro):
    return asyncio.run(coro)


class DeclarationAndChunkingTests(unittest.TestCase):
    def test_channel_toml_declares_required_fields(self):
        pkg = tomllib.loads((PKG / "package.toml").read_text(encoding="utf-8"))
        self.assertEqual(pkg["package"]["name"], "discord")
        decl = tomllib.loads((PKG / "spaces" / "discord.toml").read_text(encoding="utf-8"))
        self.assertEqual(decl["entry"], "harness_discord.space:main")
        ch = decl["channel"]
        self.assertEqual([f["id"] for f in ch["fields"]], ["token", "dm", "api_base", "gateway_url"])
        self.assertEqual(ch["fields"][0]["env"], "HARNESS_DISCORD_TOKEN")
        self.assertEqual(ch["login"]["online"], "discord.online")
        self.assertEqual(ch["groups"]["list"], "discord.groups")
        self.assertEqual(ch["messages"]["reply"], "discord.reply")

    def test_cli_init_and_token_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "dc.json"
            with redirect_stdout(io.StringIO()):
                rc = discord.main(["--init", "--config", str(cfg), "--identity", "default", "--dm", "open"])
            self.assertEqual(rc, 0)
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved["dm"], "open")
            self.assertNotIn("token", saved)
            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    discord.main(["--init"])

        api = DiscordAPI("SECRET_BOT_TOKEN", "http://127.0.0.1:1")
        self.assertEqual(api.redact("err with SECRET_BOT_TOKEN"), "err with [redacted]")
        with self.assertRaises(Refused):
            run(DiscordAPI("", "https://discord.com/api/v10").get_gateway_bot())

    def test_chunk_message_preserves_fenced_code_blocks(self):
        self.assertEqual(chunk_message("short", limit=2000), ["short"])
        code = "```python\n" + "\n".join(f"x_{i} = {i}" for i in range(60)) + "\n```"
        chunks = chunk_message(code, limit=120)
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 120)
            self.assertEqual(chunk.count("```") % 2, 0, f"unbalanced fence in chunk: {chunk!r}")


class GatewayOwnerAndPairingTests(unittest.TestCase):
    def test_heartbeat_and_reconnect_recovery(self):
        async def go():
            async with World() as w:
                await w.until(lambda: w.server.heartbeats >= 2)
                before_identifies = len(w.server.identifies)
                w.server.force_reconnect()
                await w.until(lambda: len(w.server.identifies) > before_identifies and w.channel.online)

        run(go())

    def test_owner_binding_and_dm_pairing_policies(self):
        async def go():
            async with World(dm="pairing") as w:
                owner = await w.owner()
                code = (await owner.act("discord.owner_code")).result["code"]
                w.server.push_dm("u_owner", code, username="owner")
                await w.until(lambda: any(e["type"] == "discord.owner_bound" for e in w.events))
                self.assertEqual(w.settings.owner, "u_owner")

                w.server.push_dm("u_stranger", "hi", username="stranger")
                await w.until(lambda: any(e["type"] == "discord.pairing_requested" for e in w.events))
                req = next(e for e in w.events if e["type"] == "discord.pairing_requested")["data"]
                await owner.act("discord.pair", args={"code": req["code"]})

                w.server.push_dm("u_stranger", "paired now", attachments=[
                    {"id": "att1", "filename": "log.txt", "size": 42, "content_type": "text/plain",
                     "url": "https://cdn.example/log.txt"},
                ])
                await w.until(lambda: len(w.messages()) == 1)
                msg = w.messages()[0]["data"]
                self.assertEqual(msg["chat"], "private:u_stranger")
                self.assertEqual(msg["attachments"][0]["filename"], "log.txt")

                await owner.act("discord.unpair", args={"user": "u_stranger"})
                w.server.push_dm("u_stranger", "blocked")
                await asyncio.sleep(0.1)
                self.assertEqual(len(w.messages()), 1)

        run(go())


class GuildChunkingAndOutcomesTests(unittest.TestCase):
    def test_guild_mention_all_chunked_reply_and_react(self):
        async def go():
            async with World() as w:
                owner = await w.owner()
                groups = (await owner.act("discord.groups")).result["groups"]
                self.assertEqual({g["group"] for g in groups}, {"c1", "t1"})

                await owner.act("discord.enter_group", args={"group": "c1", "mode": "mention"})
                w.server.push_guild_msg("c1", "u1", "ambient chat")
                await w.until(lambda: len(w.messages()) == 1)
                self.assertFalse(w.messages()[0]["data"]["addressed"])

                mid = w.server.push_guild_msg("c1", "u1", f"<@{w.server.bot_id}> help", mention_bot=True)
                await w.until(lambda: len(w.messages()) == 2)
                self.assertTrue(w.messages()[1]["data"]["named"])
                self.assertTrue(w.messages()[1]["data"]["addressed"])

                long_reply = "```py\n" + "\n".join(f"line_{i} = {i}" for i in range(250)) + "\n```"
                rep = await w.member.act("discord.reply", f"msg:{mid}", {"text": long_reply})
                self.assertIs(rep.end, End.DONE)
                self.assertGreaterEqual(len(rep.result["message_ids"]), 2)
                self.assertEqual(w.server.sent[-len(rep.result["message_ids"])]["message_reference"]["message_id"], mid)
                for s in w.server.sent[-len(rep.result["message_ids"]):]:
                    self.assertLessEqual(len(s["content"]), 2000)

                react_out = await w.member.act("discord.react", f"msg:{mid}", {"emoji": "👍"})
                self.assertIs(react_out.end, End.DONE)
                self.assertEqual(len(w.server.reactions), 1)

                await owner.act("discord.enter_group", args={"group": "t1", "mode": "all"})
                w.server.push_guild_msg("t1", "u2", "thread msg")
                await w.until(lambda: len(w.messages()) == 3)
                self.assertTrue(w.messages()[2]["data"]["addressed"])

                await owner.act("discord.leave_group", args={"group": "c1"})
                w.server.push_guild_msg("c1", "u1", "after leave", mention_bot=True)
                await asyncio.sleep(0.1)
                self.assertEqual(len(w.messages()), 3)

        run(go())

    def test_send_outcomes(self):
        async def go():
            async with World(groups={"c1": "mention"}) as w:
                send = lambda: w.member.act("discord.send", "group:c1", {"text": "hi"})  # noqa: E731
                self.assertIs((await send()).end, End.DONE)

                w.server.send_mode = "api_error"
                out = await send()
                self.assertEqual((out.end, out.reason.code), (End.FAILED, "discord.api_error"))

                for mode in ("bad_json", "drop"):
                    w.server.send_mode = mode
                    out = await send()
                    self.assertEqual((out.end, out.reason.code), (End.UNKNOWN, "discord.delivery_unknown"), mode)

                refused = await w.member.act("discord.send", "group:unknown", {"text": "hi"})
                self.assertEqual((refused.end, refused.reason.code), (End.REFUSED, "discord.unknown_chat"))

        run(go())


if __name__ == "__main__":
    unittest.main()
