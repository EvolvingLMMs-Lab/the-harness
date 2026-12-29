"""Offline Telegram channel tests over a local mock Bot API HTTP server and ASP."""

from __future__ import annotations

import asyncio
import base64
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
PKG = Path(__file__).resolve().parents[1]
for path in (str(ROOT / "src"), str(PKG)):
    if path not in sys.path:
        sys.path.insert(0, path)

from agent_space import End, Participant, generate_key  # noqa: E402
from agent_space.space import Failed, Refused  # noqa: E402

from harness_telegram import space as telegram  # noqa: E402
from harness_telegram.transport import TelegramAPI  # noqa: E402


class MockTelegramServer:
    """Local HTTP server implementing Telegram Bot API (`getMe`, `getUpdates`, `sendMessage`)."""

    def __init__(self, token: str = "123456:TEST_SECRET_TOKEN", bot_id: int = 999001,
                 username: str = "harness_test_bot"):
        self.token = token
        self.bot_id = bot_id
        self.username = username
        self.lock = threading.Condition()
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self._next_update_id = 100
        self._next_message_id = 500
        self.get_me_mode = "ok"
        self.get_updates_mode = "ok"
        self.send_mode = "ok"
        self.retry_after = 2
        self.flooded: list[float] = []  # when each getUpdates was answered 429
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.api_base = ""

    def start(self) -> str:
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
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length else b""
                form = (self.headers.get("Content-Type") or "").startswith("multipart/")
                body = {"raw": raw_body} if form else json.loads(raw_body.decode("utf-8")) if raw_body else None
                if parsed.path.startswith(f"/file/bot{parent.token}/"):
                    held = parent.files.get(parsed.path.partition(parent.token + "/")[2])
                    self.send_response(200 if held is not None else 404)
                    self.send_header("Content-Length", str(len(held or b"")))
                    self.end_headers()
                    self.wfile.write(held or b"")
                    return

                prefix = f"/bot{parent.token}/"
                if not parsed.path.startswith(prefix):
                    self._reply_json(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                    return
                endpoint = parsed.path[len(prefix):]
                with parent.lock:
                    parent.requests.append((method, endpoint, body))

                if endpoint == "getMe":
                    if parent.get_me_mode == "unauthorized":
                        self._reply_json(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                        return
                    if parent.get_me_mode == "drop":
                        self.connection.close()
                        return
                    self._reply_json(200, {
                        "ok": True,
                        "result": {"id": parent.bot_id, "is_bot": True, "first_name": "Harness Bot",
                                   "username": parent.username},
                    })
                    return

                if endpoint == "getFile":
                    self._reply_json(200, {"ok": True, "result": {"file_path": body["file_id"]}})
                    return

                if endpoint == "getUpdates":
                    if parent.get_updates_mode == "unauthorized":
                        self._reply_json(401, {"ok": False, "error_code": 401, "description": "Unauthorized"})
                        return
                    if parent.get_updates_mode == "flood":
                        with parent.lock:
                            parent.flooded.append(time.monotonic())
                        self._reply_json(429, {"ok": False, "error_code": 429, "description": f"Too Many Requests: retry after {parent.retry_after}",
                                               "parameters": {"retry_after": parent.retry_after}})
                        return
                    if parent.get_updates_mode == "error":
                        self._reply_json(502, {"ok": False, "error_code": 502, "description": "Bad Gateway"})
                        return
                    if parent.get_updates_mode == "drop":
                        self.connection.close()
                        return
                    req_offset = (body or {}).get("offset")
                    wait_s = min(float((body or {}).get("timeout") or 0), 0.15)
                    with parent.lock:
                        def ready_updates() -> list[dict]:
                            if req_offset is None:
                                return list(parent.updates)
                            return [u for u in parent.updates if u["update_id"] >= req_offset]

                        matched = ready_updates()
                        if not matched and wait_s > 0:
                            parent.lock.wait(timeout=wait_s)
                            matched = ready_updates()
                    self._reply_json(200, {"ok": True, "result": matched})
                    return

                if endpoint.startswith("send"):
                    if parent.send_mode == "api_error":
                        self._reply_json(400, {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})
                        return
                    if parent.send_mode == "bad_json":
                        raw = b"not-json"
                        self.send_response(500)
                        self.send_header("Content-Type", "text/plain")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    if parent.send_mode == "missing_id":
                        self._reply_json(200, {"ok": True, "result": {"chat": {"id": (body or {}).get("chat_id")}}})
                        return
                    if parent.send_mode == "drop":
                        self.connection.close()
                        return
                    with parent.lock:
                        parent._next_message_id += 1
                        mid = parent._next_message_id
                        record = {**(body or {}), "method": endpoint, "message_id": mid}
                        parent.sent.append(record)
                    self._reply_json(200, {
                        "ok": True,
                        "result": {
                            "message_id": mid,
                            "chat": {"id": (body or {}).get("chat_id")},
                            "text": (body or {}).get("text"),
                        },
                    })
                    return

                self._reply_json(404, {"ok": False, "error_code": 404, "description": "Not Found"})

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.api_base = f"http://{host}:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.api_base

    def close(self) -> None:
        with self.lock:
            self.lock.notify_all()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def push_update(self, payload: dict) -> int:
        with self.lock:
            self._next_update_id += 1
            uid = self._next_update_id
            self.updates.append({"update_id": uid, **payload})
            self.lock.notify_all()
            return uid

    def push_private_message(self, user_id: int, text: str, *, first_name: str = "Alice",
                             username: str = "alice") -> int:
        with self.lock:
            self._next_message_id += 1
            mid = self._next_message_id
        return self.push_update({
            "message": {
                "message_id": mid,
                "from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username},
                "chat": {"id": user_id, "type": "private", "first_name": first_name, "username": username},
                "date": 1700000000,
                "text": text,
            },
        })

    def push_group_message(self, group_id: int, user_id: int, text: str, *, title: str = "Test Group",
                           mention_bot: bool = False, reply_to_message: dict | None = None,
                           first_name: str = "Bob", use_caption: bool = False) -> int:
        with self.lock:
            self._next_message_id += 1
            mid = self._next_message_id
        entities = []
        full_text = text
        if mention_bot:
            tag = f"@{self.username}"
            if tag not in full_text:
                full_text = f"{tag} {text}".strip()
            offset = full_text.index(tag)
            entities.append({"type": "mention", "offset": offset, "length": len(tag)})
        msg: dict = {
            "message_id": mid,
            "from": {"id": user_id, "is_bot": False, "first_name": first_name},
            "chat": {"id": group_id, "type": "supergroup", "title": title},
            "date": 1700000000,
        }
        if use_caption:
            msg["caption"] = full_text
            if entities:
                msg["caption_entities"] = entities
        else:
            msg["text"] = full_text
            if entities:
                msg["entities"] = entities
        if reply_to_message is not None:
            msg["reply_to_message"] = reply_to_message
        self.push_update({"message": msg})
        return mid

    def push_my_chat_member(self, group_id: int, *, title: str = "Test Group", status: str = "member", before: dict | None = None) -> int:
        return self.push_update({
            "my_chat_member": {
                "chat": {"id": group_id, "type": "supergroup", "title": title},
                "from": {"id": 1, "is_bot": False, "first_name": "Admin"},
                "date": 1700000000,
                **({"old_chat_member": before} if before else {}),
                "new_chat_member": {"user": {"id": self.bot_id, "is_bot": True}, "status": status},
            },
        })


class World:
    def __init__(self, **earlier):
        """`earlier`: what a file has that an earlier version wrote."""
        self.initial = {"identity": "default", **earlier}

    async def __aenter__(self):
        self.folder = tempfile.TemporaryDirectory()
        self.config_path = Path(self.folder.name) / "telegram.json"
        self.server = MockTelegramServer()
        api_base = self.server.start()
        self.initial["api_base"] = api_base
        self.config_path.write_text(json.dumps(self.initial), encoding="utf-8")
        self.settings = telegram.Settings(self.config_path)
        self.channel = telegram.TelegramSpace(
            self.server.token,
            settings=self.settings,
            api_base=api_base,
            poll_timeout=1,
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
        return self

    def _ready(self, address: str) -> None:
        self.address = address
        self.listening.set()

    async def until(self, ready, seconds: float = 10.0) -> bool:
        for _ in range(int(seconds / 0.02)):
            if ready():
                return True
            await asyncio.sleep(0.02)
        raise AssertionError("it did not happen")

    def messages(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "telegram.message"]

    async def __aexit__(self, *exc) -> None:
        await self.member.close()
        await self.channel.space.close()
        await asyncio.wait_for(self.task, 10)
        self.server.close()
        self.folder.cleanup()


def run(coro):
    return asyncio.run(coro)


class DeclarationAndCLITests(unittest.TestCase):
    def test_channel_toml_declares_required_fields_and_tables(self):
        pkg_decl = tomllib.loads((PKG / "package.toml").read_text(encoding="utf-8"))
        self.assertEqual(pkg_decl["package"]["name"], "telegram")
        self.assertRegex(pkg_decl["package"]["harness"], r"^>=\d+\.\d+(?:\.\d+)?,<2$")

        space_decl = tomllib.loads((PKG / "spaces" / "telegram.toml").read_text(encoding="utf-8"))
        self.assertEqual(space_decl["entry"], "harness_telegram.space:main")
        channel = space_decl["channel"]
        field_ids = [f["id"] for f in channel["fields"]]
        self.assertEqual(field_ids, ["token", "dm", "api_base"])
        token_field = channel["fields"][0]
        self.assertEqual(token_field["kind"], "secret")
        self.assertEqual(token_field["env"], "HARNESS_TELEGRAM_TOKEN")
        self.assertTrue(token_field["required"])
        self.assertEqual(channel["login"]["online"], "telegram.online")
        self.assertEqual(channel["groups"]["list"], "telegram.groups")
        self.assertEqual(channel["admission"], {"way": "dm"})
        self.assertEqual(channel["messages"]["event"], "telegram.message")
        self.assertLessEqual({channel["messages"]["changed"], channel["groups"]["member"]}, set(telegram.VOCABULARY["events"]))
        self.assertEqual(channel["messages"]["reply"], "telegram.reply")
        self.assertEqual(channel["messages"]["send"], "telegram.send")

    def test_cli_init_writes_non_secret_config_and_rejects_bad_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "tg.json"
            with redirect_stdout(io.StringIO()):
                rc = telegram.main(["--init", "--config", str(cfg), "--identity", "default",
                                    "--api-base", "http://127.0.0.1:9999/"])
            self.assertEqual(rc, 0)
            saved = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(saved["identity"], "default")
            self.assertEqual(saved["api_base"], "http://127.0.0.1:9999")
            self.assertNotIn("token", saved)

            with redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    telegram.main(["--init"])
                with self.assertRaises(SystemExit):
                    telegram.main(["--init", "--config", str(cfg), "--api-base", "ftp://bad.example"])


class LoginPollingAndBackoffTests(unittest.TestCase):
    def test_login_persists_offset_and_never_writes_token(self):
        async def go():
            async with World() as w:
                self.assertTrue(w.channel.online)
                self.assertEqual(w.channel.self_id, str(w.server.bot_id))
                self.assertEqual(w.channel.username, w.server.username)

                uid1 = w.server.push_private_message(55, "hello")
                await w.until(lambda: w.settings.offset == uid1 + 1)
                saved = json.loads(w.config_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["offset"], uid1 + 1)
                self.assertNotIn(w.server.token, w.config_path.read_text(encoding="utf-8"))

                # Duplicate update_id is ignored
                w.channel._on_update({"update_id": uid1, "message": {
                    "message_id": 9999, "from": {"id": 55, "first_name": "A"},
                    "chat": {"id": 55, "type": "private"}, "text": "dup",
                }})
                await asyncio.sleep(0.05)
                self.assertEqual([one["data"]["text"] for one in w.messages()], ["hello"])
                self.assertEqual(w.server.sent, [])  # nobody is answered by the space itself

        run(go())

    def test_transient_poll_error_backs_off_redacts_token_and_recovers(self):
        async def go():
            async with World() as w:
                w.server.get_updates_mode = "error"
                await w.until(lambda: not w.channel.online and any(
                    e["type"] == "telegram.connection_failed" for e in w.events
                ))
                err_ev = next(e for e in w.events if e["type"] == "telegram.connection_failed")
                self.assertNotIn(w.server.token, err_ev["data"]["error"])

                w.server.get_updates_mode = "ok"
                await w.until(lambda: w.channel.online)

        run(go())

    def test_a_poll_told_to_wait_waits_as_long_as_telegram_says(self):
        async def go():
            async with World() as w:
                w.server.get_updates_mode = "flood"
                await w.until(lambda: len(w.server.flooded) >= 2)
                first, second = w.server.flooded[:2]
                self.assertGreaterEqual(second - first, w.server.retry_after - 0.1)  # not the half second of its own backoff
                w.server.get_updates_mode = "ok"
                await w.until(lambda: w.channel.online)

        run(go())

    def test_what_telegram_says_to_wait_is_kept_with_the_failure(self):
        async def answer(method, endpoint, **_):
            return {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 12", "parameters": {"retry_after": 12}}

        async def go():
            with self.assertRaises(Failed) as ctx:
                await TelegramAPI("999:SECRET_TOKEN", request_json=answer).get_updates()
            self.assertEqual(ctx.exception.data, {"error_code": 429, "retry_after": 12})

        run(go())

    def test_token_is_redacted_in_transport_errors(self):
        api = TelegramAPI("999:SECRET_TOKEN", "http://127.0.0.1:1")
        self.assertEqual(api.redact("failed at http://127.0.0.1:1/bot999:SECRET_TOKEN/getMe"),
                         "failed at http://127.0.0.1:1/bot[redacted]/getMe")

        async def go():
            with self.assertRaises(Refused) as ctx:
                await TelegramAPI("", "https://api.telegram.org").get_me()
            self.assertEqual(ctx.exception.code, "telegram.auth_failed")

        run(go())


class ArrivingTests(unittest.TestCase):
    def test_every_message_is_handed_on_whoever_sent_it(self):
        async def go():
            async with World(dm="off", owner="900", paired=["901"], groups={"-1": "all"}) as w:
                w.server.push_private_message(902, "who are you?", first_name="Stranger")
                w.server.push_private_message(900, "hello bot")
                w.server.push_group_message(-100456, 77, "nobody let it in here", title="Other Group")
                await w.until(lambda: len(w.messages()) == 3)
                stranger, known, group = (one["data"] for one in w.messages())
                self.assertEqual((stranger["chat"], stranger["from"], stranger["name"], stranger["addressed"]), ("private:902", "telegram:902", "Stranger", True))
                self.assertEqual(set(stranger), set(known))  # nothing says that one of them is somebody else than the other
                self.assertEqual((group["chat"], group["group_name"], group["addressed"]), ("group:-100456", "Other Group", False))
                self.assertEqual(w.server.sent, [])
                saved = json.loads(w.config_path.read_text(encoding="utf-8"))  # and what an earlier version wrote is still there
                self.assertEqual([saved[name] for name in ("dm", "owner", "paired", "groups")], ["off", "900", ["901"], {"-1": "all"}])

        run(go())

    def test_a_file_is_told_with_the_message_and_in_its_order(self):
        async def go():
            async with World() as w:
                w.server.files["photos/1.jpg"] = b"\xff\xd8jpeg"
                w.server.push_update({"message": {"message_id": 1, "from": {"id": 5, "first_name": "Ana"}, "chat": {"id": 5, "type": "private"}, "caption": "look",
                                                  "photo": [{"file_id": "small", "file_size": 1}, {"file_id": "photos/1.jpg", "file_size": 6}]}})
                w.server.push_update({"message": {"message_id": 2, "from": {"id": 5, "first_name": "Ana"}, "chat": {"id": 5, "type": "private"}, "voice": {"file_id": "gone"}}})
                w.server.push_private_message(5, "after them")
                await w.until(lambda: len(w.messages()) == 3)
                photo, voice, text = (one["data"] for one in w.messages())
                self.assertEqual([one["type"] for one in photo["blocks"]], ["text", "image"])
                self.assertEqual((photo["text"], base64.b64decode(photo["blocks"][1]["data"])), ("look", b"\xff\xd8jpeg"))
                self.assertIn("voice.ogg was not got", voice["blocks"][0]["text"])
                self.assertNotIn(w.server.token, json.dumps(voice))
                self.assertEqual(text["text"], "after them")

        run(go())

    def test_a_token_that_is_refused_is_told_as_that(self):
        async def go():
            async with World() as w:
                w.server.get_me_mode, w.server.get_updates_mode = "unauthorized", "unauthorized"
                await w.until(lambda: any(e["type"] == "telegram.online" and e["data"].get("login") is False for e in w.events))

        run(go())


class ChangeTests(unittest.TestCase):
    def test_added_to_a_group_and_removed(self):
        async def go():
            async with World() as w:
                def told():
                    return [e["data"] for e in w.channel.space.store.read() if e["type"] == "telegram.membership"]

                w.server.push_my_chat_member(-5, title="Tea", before={"status": "left"})
                w.server.push_my_chat_member(-5, title="Tea", status="administrator", before={"status": "member"})
                w.server.push_my_chat_member(-5, title="Tea", status="kicked", before={"status": "administrator"})
                w.server.push_my_chat_member(-5, title="Tea", status="left", before={"status": "kicked"})
                w.server.push_my_chat_member(-6, title="Cake", status="left", before={"status": "restricted", "is_member": True})
                w.server.push_private_message(1, "done")
                await w.until(lambda: len(told()) == 3 and w.messages())
                self.assertEqual([(one["chat"], one["member"]) for one in told()], [("group:-5", True), ("group:-5", False), ("group:-6", False)])
                self.assertNotIn("-5", w.settings.known_groups)

        run(go())

    def test_an_edited_message_is_told(self):
        async def go():
            async with World() as w:
                def edit(chat, user, text):
                    kind = "private" if chat > 0 else "supergroup"
                    w.server.push_update({"edited_message": {"message_id": 7, "from": {"id": user, "first_name": "A"}, "text": text, "edit_date": 1,
                                                             "chat": {"id": chat, "type": kind, "title": "Tea"}}})

                edit(-5, w.server.bot_id, "its own")
                edit(901, 901, "at 5"), edit(-5, 77, "at 6")
                await w.until(lambda: any(e["type"] == "telegram.changed" and e["data"]["text"] == "at 6" for e in w.channel.space.store.read()))
                self.assertEqual([e["data"] for e in w.channel.space.store.read() if e["type"] == "telegram.changed"], [
                    {"chat": "private:901", "message": "msg:901:7", "change": "edited", "text": "at 5", "from": "telegram:901"},
                    {"chat": "group:-5", "message": "msg:-5:7", "change": "edited", "text": "at 6", "from": "telegram:77"}])
                asked = [body["allowed_updates"] for _, endpoint, body in w.server.requests if endpoint == "getUpdates"]
                self.assertIn("edited_message", asked[0])

        run(go())


class GroupAndSendingTests(unittest.TestCase):
    def test_groups_discovery_mention_and_reply(self):
        async def go():
            async with World() as w:
                w.server.push_my_chat_member(-100123, title="Dev Group", status="member")
                await w.until(lambda: "-100123" in w.settings.known_groups)
                self.assertEqual((await w.member.act("telegram.groups")).result["groups"], [{"group": "-100123", "name": "Dev Group"}])
                w.server.push_group_message(-100123, 77, "random chatter", title="Dev Group")
                await w.until(lambda: len(w.messages()) == 1)
                self.assertFalse(w.messages()[0]["data"]["named"])
                self.assertFalse(w.messages()[0]["data"]["addressed"])

                # @bot mention
                mid_mention = w.server.push_group_message(-100123, 77, "please check",
                                                          title="Dev Group", mention_bot=True)
                await w.until(lambda: len(w.messages()) == 2)
                named = w.messages()[1]["data"]
                self.assertTrue(named["named"])
                self.assertTrue(named["addressed"])

                # Reply to the mention message quotes reply_to_message_id
                rep = await w.member.act("telegram.reply", named["message"], {"text": "on it"})
                self.assertIs(rep.end, End.DONE)
                last_sent = w.server.sent[-1]
                self.assertEqual(last_sent["chat_id"], -100123)
                self.assertEqual(last_sent["reply_to_message_id"], mid_mention)

                # User replies to the bot's message -> addressed=True
                w.server.push_group_message(
                    -100123, 78, "thanks", title="Dev Group",
                    reply_to_message={"message_id": int(rep.result["message_id"]),
                                      "from": {"id": w.server.bot_id, "is_bot": True}},
                )
                await w.until(lambda: len(w.messages()) == 3)
                self.assertTrue(w.messages()[2]["data"]["named"])
                self.assertTrue(w.messages()[2]["data"]["addressed"])

        run(go())

    def test_a_mention_after_an_emoji_is_a_mention(self):
        # Telegram counts where an entity is in UTF-16 code units: an emoji outside the BMP is two of them and one character
        tag = "@harness_test_bot"

        def said(text, offset, field="text"):
            entities = "entities" if field == "text" else "caption_entities"
            return telegram._extract_text_and_mention({field: text, entities: [{"type": "mention", "offset": offset, "length": len(tag)}]},
                                                      self_id="999001", username="harness_test_bot")[1]

        self.assertTrue(said(f"aa {tag} plain", 3))
        self.assertTrue(said(f"\U0001F606 {tag} one emoji", 3))
        self.assertTrue(said(f"\U0001F30F\U0001F606 {tag} two", 5))
        self.assertTrue(said(f"\U0001F606 {tag} caption", 3, "caption"))
        self.assertTrue(said(f"\u4f60\u597d {tag} inside the BMP", 3))
        self.assertFalse(said(f"\U0001F606 @somebody_else_bot {tag}", 3))  # the entity is somebody else's name
        self.assertFalse(said(f"\U0001F606 {tag}", 300))

        async def go():
            async with World() as w:
                text = f"\U0001F606 {tag} are you there"
                w.server.push_update({"message": {"message_id": 41, "from": {"id": 77, "first_name": "Bob"}, "chat": {"id": -100123, "type": "supergroup", "title": "Dev Group"},
                                                  "text": text, "entities": [{"type": "mention", "offset": 3, "length": len(tag)}]}})
                await w.until(lambda: len(w.messages()) == 1)
                heard = w.messages()[0]["data"]
                self.assertEqual((heard["text"], heard["named"], heard["addressed"]), (text, True, True))

        run(go())

    def test_send_outcomes_and_refusals(self):
        async def go():
            async with World() as w:
                send = lambda: w.member.act("telegram.send", "group:-100123", {"text": "ping"})  # noqa: E731
                self.assertIs((await send()).end, End.DONE)

                w.server.send_mode = "api_error"
                out = await send()
                self.assertEqual((out.end, out.reason.code), (End.FAILED, "telegram.api_error"))

                for mode in ("bad_json", "missing_id", "drop"):
                    w.server.send_mode = mode
                    out = await send()
                    self.assertEqual((out.end, out.reason.code), (End.UNKNOWN, "telegram.delivery_unknown"), mode)

                unknown_chat = await w.member.act("telegram.send", "-100999", {"text": "ping"})
                self.assertEqual((unknown_chat.end, unknown_chat.reason.code), (End.REFUSED, "telegram.unknown_chat"))

                unknown_msg = await w.member.act("telegram.reply", "999999", {"text": "ping"})
                self.assertEqual((unknown_msg.end, unknown_msg.reason.code), (End.REFUSED, "telegram.unknown_message"))

        run(go())

    def test_a_message_that_is_not_recent_is_answered_and_files_are_sent(self):
        async def go():
            async with World() as w:
                out = await w.member.act("telegram.reply", "msg:-100123:7", {"text": "look", "blocks": [
                    {"type": "text", "text": "look"}, {"type": "image", "mimeType": "image/png", "data": "iVBORw=="},
                    {"type": "resource", "resource": {"uri": "notes.txt", "mimeType": "text/plain", "text": "tea"}}]})
                self.assertIs(out.end, End.DONE, out)
                self.assertEqual([one["method"] for one in w.server.sent], ["sendMessage", "sendPhoto", "sendDocument"])
                self.assertEqual([one.get("reply_to_message_id") for one in w.server.sent], [7, None, None])
                self.assertIn(b'filename="notes.txt"', w.server.sent[2]["raw"])
                self.assertEqual(out.result["message"], f"msg:-100123:{w.server.sent[0]['message_id']}")

        run(go())

    def test_serve_subprocess_prints_space_address_and_connects(self):
        server = MockTelegramServer()
        api_base = server.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "tg.json"
                cfg.write_text(json.dumps({"identity": "default", "api_base": api_base}),
                               encoding="utf-8")
                env = {
                    **os.environ,
                    "HARNESS_TELEGRAM_TOKEN": server.token,
                    "PYTHONPATH": f"{ROOT / 'src'}{';' if sys.platform.startswith('win') else ':'}{PKG}",
                }
                proc = subprocess.Popen(
                    [sys.executable, "-m", "harness.space.serve", "telegram",
                     "--config", str(cfg), "--api-base", api_base, "--poll-timeout", "1"],
                    cwd=str(ROOT),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                try:
                    line = proc.stdout.readline()
                    ready = json.loads(line)
                    self.assertIn("space", ready)

                    async def check_space():
                        client = await Participant.connect(ready["space"], key=generate_key())
                        try:
                            await client.join("member")
                            obs = await client.observe()
                            account = next(t for t in obs["structure"]["things"] if t["id"] == "account")
                            self.assertEqual(account["type"], "telegram.account")
                        finally:
                            await client.close()

                    run(check_space())
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main()
