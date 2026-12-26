"""A reply-only DingTalk channel backed by Agent Space Protocol.

Every text message that reaches the bot is handed on, whoever sent it. Whose messages come in is decided by the agent's App."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import time
from collections import OrderedDict
from pathlib import Path

from agent_space.space import Failed, Refused, Space, Uncertain
from agent_space.util import now

from .transport import DeliveryUnknown, Rejected, Stream, valid_reply_url

RECENT = 100
SEEN = 2048
TEXT_LIMIT = 4000

VOCABULARY = {
    "namespaces": {"dingtalk": {"version": "0.1.0", "line": "A DingTalk Stream Mode account"}},
    "types": {
        "dingtalk.account": {"line": "DingTalk channel connection status."},
        "dingtalk.chat": {"line": "A private or group conversation with a received message."},
        "dingtalk.message": {"line": "An incoming DingTalk text message."},
    },
    "verbs": {
        "dingtalk.reply": {
            "line": "Send a text reply to the DingTalk conversation of a received message.",
            "object": "dingtalk.message",
            "params": {
                "type": "object",
                "properties": {"text": {"type": "string", "minLength": 1, "maxLength": TEXT_LIMIT}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "effect": "send",
            "default": {"end": "refused"},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["dingtalk.unavailable", "dingtalk.reply_rejected", "dingtalk.delivery_unknown"],
        },
    },
    "events": {
        "dingtalk.online": {"line": "The Stream connection went online or offline.", "perceived": "all"},
        "dingtalk.connection_failed": {"line": "The Stream connection failed and will retry.", "perceived": "all"},
        "dingtalk.message": {"line": "A private text message or group mention arrived.", "perceived": "all"},
        "dingtalk.sent": {"line": "A reply was sent.", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "Recent received messages, one per line."}},
}


def _ident(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and not any(c.isspace() for c in value)


def _one_line(value):
    return " ".join(value.splitlines())


class DingTalkSpace:
    def __init__(self, stream, *, account=None, clock=time.time):
        self.stream = stream
        self._clock = clock
        self.account = account
        self._refused = False
        self.online = False
        self._messages = OrderedDict()
        self._replies = {}
        self._seen = OrderedDict()
        self.space = Space(
            capabilities={
                "state": "external", "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "member": {"line": "Reply to messages.", "verbs": ["dingtalk.reply"]},
                        "guest": {"line": "Read-only observer.", "verbs": []},
                    },
                    "default_role": "member", "outside": True,
                },
                "forms": ["text"],
            },
            vocabulary=VOCABULARY,
        )
        handlers = self.space.handlers
        handlers.observe = self._observe
        handlers.verbs["dingtalk.reply"] = self._reply

    def _observe(self, ctx):
        confirmed = now()
        account = {"id": "account", "type": "dingtalk.account", "online": self.online, "confirmed": confirmed,
                   **({"account": self.account} if self.account else {}), **({"login": False} if self._refused else {})}
        messages = list(self._messages.values())
        chats = {
            m["chat"]: {
                "id": m["chat"], "type": "dingtalk.chat",
                "kind": m["chat"].split(":", 1)[0],
            }
            for m in messages
        }
        value = {"structure": {"things": [account, *chats.values(), *messages]}, "confirmed": confirmed}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {_one_line(m['name'])}: {_one_line(m['text'])}" for m in messages]
            value["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines)}}
        return value

    def _set_online(self, online):
        if self.online != online:
            self.online = online
            self.space.emit("dingtalk.online", {"online": online, **({"account": self.account} if self.account else {})}, things=["account"], source="outside")

    def _connection_failed(self, refused=False):
        self.space.emit("dingtalk.connection_failed", {}, things=["account"], source="outside")
        if refused != self._refused:
            self._refused = refused
            if refused:
                self.space.emit("dingtalk.online", {"online": False, "login": False, "reason": "DingTalk refuses the app"}, things=["account"], source="outside")

    def receive(self, delivery, data):
        if data.get("msgtype") != "text":
            return
        user, group, mid = (data.get(k) for k in ("senderId", "conversationId", "msgId"))
        if not all(_ident(v) for v in (user, group, mid)) or user == data.get("chatbotUserId"):
            return
        text_obj = data.get("text")
        text = text_obj.get("content") if isinstance(text_obj, dict) else None
        if not isinstance(text, str) or not text.strip():
            return
        kind = data.get("conversationType")
        if kind == "1":
            chat = f"private:{group}"
        elif kind == "2" and data.get("isInAtList") is True:
            chat = f"group:{group}"
        else:
            return
        key = f"msg:{mid}"
        dedup = (("message", mid), ("delivery", delivery))
        if key in self._messages or any(k in self._seen for k in dedup):
            return
        for item in dedup:
            self._seen[item] = None
            if len(self._seen) > SEEN:
                self._seen.popitem(last=False)
        nick = data.get("senderNick")
        name = nick.strip()[:200] if isinstance(nick, str) and nick.strip() else user
        named = kind == "2"
        title = data.get("conversationTitle")
        content = {"chat": chat, **({"group_name": title.strip()[:200]} if named and isinstance(title, str) and title.strip() else {}), "message_id": mid, "from": f"dingtalk:{user}", "name": name,
                   "text": text.strip()[:TEXT_LIMIT], "named": named, "addressed": True, "time": now()}
        self._messages[key] = {"id": key, "type": "dingtalk.message", **content}
        # Reply credentials are never part of messages, events, receipts, or disk state.
        url, expires = data.get("sessionWebhook"), data.get("sessionWebhookExpiredTime")
        if type(expires) is int and expires > self._clock() * 1000 and valid_reply_url(url):
            self._replies[key] = (url, expires)
        if len(self._messages) > RECENT:
            oldest, _ = self._messages.popitem(last=False)
            self._replies.pop(oldest, None)
        self.space.emit("dingtalk.message", {**content, "message": key},
                        things=[key, chat], source="outside")

    async def _reply(self, ctx):
        key = ctx.object or ""
        target = self._replies.get(key)
        if target is None or target[1] <= self._clock() * 1000:
            self._replies.pop(key, None)
            raise Refused("dingtalk.unavailable", "No active reply session. Ask for a new DingTalk message.")
        url, _ = target
        chat = self._messages[key]["chat"]
        try:
            await self.stream.reply(url, ctx.args["text"])
        except Rejected:
            raise Failed("dingtalk.reply_rejected", "DingTalk rejected the reply.") from None
        except DeliveryUnknown:
            raise Uncertain("dingtalk.delivery_unknown", "Check DingTalk before retrying the reply.") from None
        ctx.emit("dingtalk.sent", {"chat": chat, "reply_to": key}, things=[key, chat])
        return {"result": {"chat": chat, "reply_to": key}}

    async def serve(self, listen, ready):
        listener = await self.space.listen(listen)
        connection = asyncio.create_task(self.stream.run(self.receive, self._set_online, self._connection_failed))
        close = asyncio.create_task(self.space.wait_closed())
        try:
            ready(listener.address)
            await asyncio.wait((connection, close), return_when=asyncio.FIRST_COMPLETED)
            if connection.done():
                connection.result()
        finally:
            connection.cancel()
            await self.space.close()
            await asyncio.gather(connection, close, return_exceptions=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m harness.space.serve dingtalk")
    parser.add_argument("--config", type=Path, help="Non-secret settings of the account (JSON)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    args = parser.parse_args(argv)
    client_id, secret = os.getenv("DINGTALK_CLIENT_ID"), os.getenv("DINGTALK_CLIENT_SECRET")
    if not client_id or not secret:
        parser.error("DINGTALK_CLIENT_ID and DINGTALK_CLIENT_SECRET are required")
    # Which app it is, without saying the ID: the same account again is known by it.
    channel = DingTalkSpace(Stream(client_id, secret), account=hashlib.sha256(client_id.encode()).hexdigest()[:16])

    def ready(address):
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    try:
        asyncio.run(channel.serve(args.listen, ready))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
