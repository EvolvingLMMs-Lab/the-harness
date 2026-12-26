"""A QQ account as an Agent Space Protocol space, over OneBot 11.

The account's chats are the space's state. A OneBot 11 implementation (NapCat,
LLOneBot, Lagrange...) logs in to QQ and serves a forward WebSocket; this space is its client.
It is a space of its own, written on the SDK's space skeleton, not a worker behind the
translation layer.

Every message that reaches the account is handed on, whoever sent it and in whatever group. Whose messages come in, and who is written to, is
decided by the agent's App, which has the object of this account. A message is `named` when it @-mentions the account or answers a message
that it sent, and `addressed` when it is that or a private one.

Outcomes of sending (`qq.send`, `qq.reply`): OneBot's receipt `ok` is done (with the message
ID), `async` (accepted, not confirmed) is unknown with what is known, `failed` is failed with
OneBot's code; no receipt within 20 seconds, or the connection lost while waiting, is
unknown: the message was handed to OneBot and its delivery is not confirmed. Without a
connection to OneBot nothing is sent: refused, `qq.offline`. Sending is of effect class
`send` (to someone new); replying in the chat a message came from is `change`.

    python -m harness.space.serve qq --onebot ws://127.0.0.1:3001 --config qq.json --listen ws://127.0.0.1:7900
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
from collections import deque
from pathlib import Path
from typing import Any

from agent_space.space import Failed, Refused, Space, SqliteStore, Uncertain
from agent_space.transport import connect
from agent_space.util import now
from harness.sdk import space_media as media

RECEIPT_SECONDS = 20.0
RECENT = 30
FILES = {"image": ("image.jpg", "image/jpeg"), "record": ("voice.amr", "audio/amr"), "video": ("video.mp4", "video/mp4"), "file": ("file", "application/octet-stream")}

TEXT = media.message(4500)

VOCABULARY = {
    "namespaces": {"qq": {"version": "0.1.0", "line": "A QQ account: its groups and private chats (OneBot 11)"}},
    "types": {
        "qq.account": {"line": "The QQ account the agent speaks as: its number, nickname and whether it is online."},
        "qq.chat": {"line": "A group or a private chat in which the account got or sent a message: `kind` group or private."},
        "qq.message": {"line": "A message in a chat: `from`, `name`, `text`, `addressed` (it names the account, or "
                               "is meant for it), `reply_to`."},
    },
    "verbs": {
        "qq.reply": {"line": "Reply to a message, in its chat, quoting it.", "object": "qq.message", "params": TEXT,
                     "effect": "change", "default": {"end": "refused", "reason": {"code": "qq.unknown_message"}},
                     "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                     "reasons": ["qq.offline", "qq.unknown_message", "onebot.failed", "onebot.async",
                                 "onebot.timeout", "onebot.closed"]},
        "qq.send": {"line": "Send a message to a chat (a group it is in, or a private chat).", "object": "qq.chat",
                    "params": TEXT, "effect": "send", "default": {"end": "refused", "reason": {"code": "qq.unknown_chat"}},
                    "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                    "reasons": ["qq.offline", "qq.unknown_chat", "onebot.failed", "onebot.async", "onebot.timeout",
                                "onebot.closed"]},
        "qq.groups": {"line": "The groups the account is in.", "effect": "read",
                      "default": {"end": "done"}, "stale": "allow"},
    },
    "events": {
        "qq.message": {"line": "A message arrived in a chat the account is in (not its own).", "perceived": "all"},
        "qq.sent": {"line": "The account sent a message.", "perceived": "all"},
        "qq.online": {"line": "The account is online, or went offline (`online`).", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "The recent messages, one per line."}},
    "pages": {"qq": {"line": "How to talk in QQ",
                     "text": "Reply to a message with qq.reply(message, text), in its chat. "
                             "qq.send(chat, text) starts a message in a chat. A message whose outcome is unknown may have arrived: "
                             "look at the chat before sending it again."}},
}

MEMBER_VERBS = ["qq.groups", "qq.reply", "qq.send"]


class QQSpace:
    """The space and its OneBot client."""

    def __init__(self, onebot: str, *, token: str | None = None, data: Path | None = None,
                 owner_identity: str | None = None):
        self.onebot = onebot
        self.token = token
        self.owner_identity = owner_identity
        self.conn = None
        self.online = False
        self.self_id: str | None = None
        self.nickname = ""
        self.sent_ids: deque[str] = deque(maxlen=500)
        self.sent_count: dict[str, int] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self._chat_names: dict[str, str] = {}
        self._group_names: dict[str, str] = {}
        self._coming = media.InOrder()
        self.order: deque[str] = deque(maxlen=RECENT * 10)
        self._waiting: dict[str, asyncio.Future] = {}
        self._echo = 0
        self._closing = False
        store = SqliteStore(str(data / "record.db")) if data else None
        profile: dict[str, Any] = {"role": "member", "owner": "owner"}
        self.space = Space(
            capabilities={
                "state": "external", "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The host that has the account: every verb.", "verbs": ["*"],
                                  "consent": True},
                        "member": {"line": "The agent in the chats: reply and send.", "verbs": MEMBER_VERBS},
                        "guest": {"line": "Reads only.", "verbs": []},
                    },
                    "default_role": "member", "outside": True, "grace_seconds": 300},
                "forms": ["text"],
            },
            vocabulary=VOCABULARY, store=store, keep_seconds=90 * 86400 if store else None,
            hello={"inspector.profile": profile},
        )
        h = self.space.handlers
        h.observe = self._observe
        h.admit = self._admit
        h.verbs.update({"qq.reply": self._reply, "qq.send": self._send, "qq.groups": self._groups})

    # -- The space --------------------------------------------------------------------------

    def _admit(self, request):
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the identity this account belongs to may take the owner role")
        return request["role"]

    def _chats(self) -> list[dict[str, Any]]:
        return [{"id": chat, "type": "qq.chat", "kind": chat.partition(":")[0], "name": name, "sent": self.sent_count.get(chat, 0)}
                for chat, name in sorted(self._chat_names.items())]

    def _observe(self, ctx):
        account = {"id": "account", "type": "qq.account", "user": self.self_id, "nickname": self.nickname,
                   "online": self.online, "confirmed": now()}
        recent = [self.messages[m] for m in list(self.order)[-RECENT:] if m in self.messages]
        things = [account, *self._chats(), *recent]
        out: dict[str, Any] = {"structure": {"things": things}, "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['name']}: {m['text']}" for m in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    async def _reply(self, ctx):
        # What it is called says where it is only as long as it is known here: OneBot has one number for a message, whatever chat it is in.
        message = self.messages.get(ctx.object or "")
        if message is None:
            raise Refused("qq.unknown_message", f"it is not known any more in which chat {ctx.object} is")
        return await self._deliver(ctx, message["chat"], message["message_id"])

    async def _send(self, ctx):
        chat = ctx.object or ""
        kind, _, target = chat.partition(":")
        if kind not in ("group", "private") or not target.isdecimal():
            raise Refused("qq.unknown_chat", f"{chat} is not a chat")
        return await self._deliver(ctx, chat)

    async def _deliver(self, ctx, chat: str, reply_to: str | None = None):
        try:
            given = media.parts(ctx.args)
        except ValueError as error:
            raise Refused("qq.nothing", str(error)) from None
        kind, target = chat.split(":", 1)
        action = "send_group_msg" if kind == "group" else "send_private_msg"
        where = {"group_id": int(target)} if kind == "group" else {"user_id": int(target)}
        answers = [] if reply_to is None else [{"type": "reply", "data": {"id": reply_to}}]

        async def send(segment, first):
            receipt = await self._call(action, {**where, "message": [*(answers if first else []), segment]})
            return str((receipt.get("data") or {}).get("message_id"))

        async def words(text, first):
            return await send({"type": "text", "data": {"text": text}}, first)

        async def file(one, first):
            coded = "base64://" + base64.b64encode(one.data).decode("ascii")
            kind = {"image": "image", "audio": "record", "video": "video"}.get(one.mime_type.partition("/")[0], "file")
            return await send({"type": kind, "data": {"file": coded, **({"name": one.name} if kind == "file" else {})}}, first)

        ids = await media.deliver(given, words, file)
        self.sent_ids.extend(ids)
        for one in ids:
            self._known({"id": f"msg:{one}", "type": "qq.message", "chat": chat, "message_id": one, "name": self.nickname, "text": ctx.args["text"]})
        self.sent_count[chat] = self.sent_count.get(chat, 0) + len(ids)
        self._chat_names.setdefault(chat, target)
        ctx.emit("qq.sent", {"chat": chat, "message_id": ids[0], "text": ctx.args["text"]}, things=[chat])
        return {"result": {"message": f"msg:{ids[0]}", "message_id": ids[0], "chat": chat}}

    async def _call(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        """One OneBot action and its receipt, as an outcome."""
        if self.conn is None or self.conn.closed:
            raise Refused("qq.offline", "the account is not connected to OneBot; nothing was sent")
        self._echo += 1
        echo = f"asp-{self._echo}-{secrets.token_hex(3)}"
        waiter = asyncio.get_running_loop().create_future()
        self._waiting[echo] = waiter
        self.conn.send({"action": action, "params": params, "echo": echo})
        try:
            receipt = await asyncio.wait_for(waiter, RECEIPT_SECONDS)
        except asyncio.TimeoutError:
            raise Uncertain("onebot.timeout", f"no receipt from OneBot within {RECEIPT_SECONDS:g} s",
                            known={"handed_to_onebot": True}, unconfirmed=["delivered"]) from None
        except ConnectionError:
            raise Uncertain("onebot.closed", "the connection to OneBot closed before its receipt",
                            known={"handed_to_onebot": True}, unconfirmed=["delivered"]) from None
        finally:
            self._waiting.pop(echo, None)
        status = receipt.get("status")
        if status == "ok":
            return receipt
        if status == "async":
            raise Uncertain("onebot.async", "OneBot accepted it and did not confirm it",
                            known={"handed_to_onebot": True, "accepted": True}, unconfirmed=["delivered"])
        raise Failed("onebot.failed", f"OneBot answered {status} {receipt.get('retcode')}: "
                                      f"{receipt.get('wording') or receipt.get('msg') or ''}".strip(),
                     data={"retcode": receipt.get("retcode")})

    async def _groups(self, ctx):
        receipt = await self._call("get_group_list", {})
        groups = [{"group": str(g.get("group_id")), "name": g.get("group_name")} for g in receipt.get("data") or []]
        self._group_names.update({one["group"]: one["name"] for one in groups if one["name"]})
        return {"result": {"groups": groups}}

    # -- OneBot -----------------------------------------------------------------------------

    async def run_onebot(self) -> None:
        """Keep the connection to OneBot, reconnecting with backoff."""
        wait = 0.5
        while not self._closing:
            address = self.onebot + (("&" if "?" in self.onebot else "?") + f"access_token={self.token}" if self.token else "")
            try:
                conn = await connect(address)
            except Exception:
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30)
                continue
            wait = 0.5
            self.conn = conn
            closed = asyncio.get_running_loop().create_future()
            conn.on_message = self._on_onebot
            conn.on_close = lambda: closed.done() or closed.set_result(None)
            asyncio.get_running_loop().create_task(self._login())
            await closed
            self.conn = None
            for waiter in list(self._waiting.values()):
                if not waiter.done():
                    waiter.set_exception(ConnectionError("closed"))
            self._set_online(False)

    async def _login(self):
        try:
            info = await self._call("get_login_info", {})
        except Exception:
            return
        data = info.get("data") or {}
        self.self_id, self.nickname = str(data.get("user_id")), data.get("nickname", "")
        self._set_online(True)

    def _set_online(self, online: bool) -> None:
        if online != self.online:
            self.online = online
            self.space.emit("qq.online", {"online": online, "user": self.self_id}, things=["account"], source="outside")

    def _on_onebot(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if "echo" in msg and msg.get("echo") in self._waiting:
            waiter = self._waiting[msg["echo"]]
            if not waiter.done():
                waiter.set_result(msg)
            return
        post = msg.get("post_type")
        if post == "meta_event":
            status = (msg.get("status") or {})
            if msg.get("meta_event_type") == "heartbeat" and "online" in status:
                self._set_online(bool(status["online"]))
            return
        if post == "message":
            self._on_message(msg)

    def _on_message(self, msg: dict[str, Any]) -> None:
        user = str(msg.get("user_id"))
        if self.self_id and user == self.self_id:
            return  # its own message, echoed back
        segments = msg.get("message")
        if isinstance(segments, str):
            segments = [{"type": "text", "data": {"text": segments}}]
        # The segments come from an outside QQ user: a non-list payload, a non-dict segment, or
        # one without its "data" must be dropped, not raise out of the receive loop.
        segments = [s for s in segments if isinstance(s, dict)] if isinstance(segments, list) else []
        text = "".join((s.get("data") or {}).get("text", "") for s in segments if s.get("type") == "text").strip()
        mentioned = any(s.get("type") == "at" and str((s.get("data") or {}).get("qq")) == self.self_id for s in segments)
        reply_to = next((str((s.get("data") or {}).get("id")) for s in segments if s.get("type") == "reply"), None)
        named = mentioned or (reply_to is not None and reply_to in self.sent_ids)
        sender = msg.get("sender") or {}
        name = sender.get("card") or sender.get("nickname") or user
        # What OneBot names with an address is got from there.
        files = [(kind, one["data"]) for one in segments if (kind := FILES.get(one.get("type"))) and isinstance(one.get("data"), dict) and str(one["data"].get("url") or "").startswith(("https://", "http://"))]
        if not text and not files and not mentioned:
            return
        if msg.get("message_type") == "group":
            group = str(msg.get("group_id"))
            chat, group_name = f"group:{group}", str(msg.get("group_name") or self._group_names.get(group) or group)
        else:
            chat, group_name = f"private:{user}", None
        self._chat_names[chat] = group_name or name
        mid = str(msg.get("message_id"))
        thing = {"id": f"msg:{mid}", "type": "qq.message", "chat": chat, "message_id": mid, "from": f"qq:{user}",
                 "name": name, "text": text, "time": now(), **({"group_name": group_name} if group_name else {}), **({"reply_to": f"msg:{reply_to}"} if reply_to else {})}
        self._known(thing)
        self._coming.tell(lambda blocks: self.space.emit(
            "qq.message", {**{k: v for k, v in thing.items() if k not in ("id", "type")}, **media.in_blocks(text, blocks),
                           "message": thing["id"], "named": named, "addressed": named or group_name is None},
            things=[thing["id"], chat], source="outside"), [media.Coming(
                str(data.get("name") or data.get("file") or kind[0]).rpartition("/")[2][:120], kind[1], lambda url=data["url"]: media.fetch(url),
                int(data["file_size"]) if str(data.get("file_size") or "").isdecimal() else None) for kind, data in files])

    def _known(self, thing) -> None:
        self.messages[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.messages) > self.order.maxlen:
            self.messages.pop(next(iter(self.messages)))

    async def serve(self, listen: str, ready=None) -> None:
        task = asyncio.get_running_loop().create_task(self.run_onebot())
        listener = await self.space.listen(listen)
        if ready:
            ready(listener.address)
        try:
            await self.space.wait_closed()
        finally:
            self._closing = True
            self._coming.stop()
            task.cancel()
            if self.conn:
                self.conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="the-harness space qq", description="A QQ account (OneBot 11) as a space")
    parser.add_argument("--onebot", default=os.environ.get("HARNESS_QQ_ONEBOT", "ws://127.0.0.1:3001"),
                        help="the OneBot 11 implementation's forward WebSocket")
    parser.add_argument("--config", help="the account's settings (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    args = parser.parse_args(argv)
    data = Path(args.data) if args.data else None
    if data:
        data.mkdir(parents=True, exist_ok=True)
    space = QQSpace(args.onebot, token=os.environ.get("HARNESS_QQ_TOKEN"), data=data,
                    owner_identity=args.owner)

    def ready(address):
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    asyncio.run(space.serve(args.listen, ready))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
