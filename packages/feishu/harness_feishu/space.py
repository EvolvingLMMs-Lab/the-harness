"""A Feishu/Lark bot as an Agent Space Protocol channel.

The official SDK receives WebSocket events in a separate process; the space stays on the
host event loop. App secrets and tenant access tokens are never part of the account file.

Every message of a person that reaches the bot is handed on, and to every chat it is asked to it sends: who
comes in and who is written to is decided by the agent's App.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import mimetypes
import os
import signal
import sys
from collections import deque
from pathlib import Path
from typing import Any

from agent_space.space import Failed, Refused, Space, SqliteStore, Uncertain
from agent_space.util import now
from harness.sdk import space_media as media

from .transport import (
    CARD_HEADER_TEMPLATES,
    DEFAULT_STREAM_ELEMENT_ID,
    DOMAINS,
    FeishuAPI,
    WebSocketEvents,
    build_markdown_card,
)

RECENT = 30
DEDUP_LIMIT = 4096
STREAM_CARD_LIMIT = 100
CARD_TEXT_MAX = 30000

TEXT = media.message(4500)
REACT = {"type": "object", "properties": {"emoji": {"type": "string", "minLength": 1, "maxLength": 64}},
         "required": ["emoji"], "additionalProperties": False}
UNREACT = {"type": "object", "properties": {"reaction_id": {"type": "string", "minLength": 1, "maxLength": 128}},
           "required": ["reaction_id"], "additionalProperties": False}
CARD = {"type": "object",
        "properties": {
            "markdown": {"type": "string", "minLength": 1, "maxLength": CARD_TEXT_MAX},
            "title": {"type": "string", "maxLength": 200},
            "template": {"type": "string", "enum": list(CARD_HEADER_TEMPLATES)},
            "card": {"type": "object"},
        },
        "additionalProperties": False}
STREAM_START = {"type": "object",
                "properties": {
                    "text": {"type": "string", "maxLength": CARD_TEXT_MAX},
                    "title": {"type": "string", "maxLength": 200},
                    "template": {"type": "string", "enum": list(CARD_HEADER_TEMPLATES)},
                    "summary": {"type": "string", "maxLength": 200},
                    "reply_to": {"type": "string", "minLength": 1},
                },
                "additionalProperties": False}
STREAM_UPDATE = {"type": "object",
                 "properties": {"text": {"type": "string", "maxLength": CARD_TEXT_MAX}},
                 "required": ["text"], "additionalProperties": False}
STREAM_FINISH = {"type": "object",
                 "properties": {
                     "text": {"type": "string", "maxLength": CARD_TEXT_MAX},
                     "summary": {"type": "string", "maxLength": 200},
                 },
                 "additionalProperties": False}

VOCABULARY = {
    "namespaces": {"feishu": {"version": "0.1.0", "line": "A Feishu/Lark account: its groups and private chats (WebSocket)"}},
    "types": {
        "feishu.account": {"line": "The Feishu/Lark account the agent speaks as: its open ID, name and whether it is online."},
        "feishu.chat": {"line": "A group or a private chat in which the account got or sent a message: `kind` group or private."},
        "feishu.message": {"line": "A message in a chat: `from`, `name`, `text`, `addressed` (it names the account, or "
                               "is meant for it), `reply_to`."},
        "feishu.card": {"line": "A CardKit streaming card in a chat: `card_id`, `message_id`, `chat`, `element_id`, "
                            "`streaming`."},
    },
    "verbs": {
        "feishu.reply": {"line": "Reply to a message, in its chat, quoting it.", "object": "feishu.message", "params": TEXT,
                     "effect": "change", "default": {"end": "refused", "reason": {"code": "feishu.unknown_message"}},
                     "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                     "reasons": ["feishu.unknown_message", "feishu.auth_failed", "feishu.api_error",
                                 "feishu.delivery_unknown"]},
        "feishu.send": {"line": "Send a message to a chat (a group it is in, or a private chat).", "object": "feishu.chat",
                    "params": TEXT, "effect": "send", "default": {"end": "refused", "reason": {"code": "feishu.unknown_chat"}},
                    "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                    "reasons": ["feishu.unknown_chat", "feishu.auth_failed", "feishu.api_error",
                                "feishu.delivery_unknown"]},
        "feishu.react": {"line": "Add a Feishu emoji reaction to a message (e.g. Typing, OnIt, DONE, THUMBSUP).",
                         "object": "feishu.message", "params": REACT, "effect": "change",
                         "default": {"end": "refused", "reason": {"code": "feishu.unknown_message"}},
                         "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                         "reasons": ["feishu.unknown_message", "feishu.invalid_emoji", "feishu.auth_failed",
                                     "feishu.api_error", "feishu.delivery_unknown"]},
        "feishu.unreact": {"line": "Remove an emoji reaction from a message by its reaction_id.",
                           "object": "feishu.message", "params": UNREACT, "effect": "change",
                           "default": {"end": "refused", "reason": {"code": "feishu.unknown_message"}},
                           "stale": "allow", "outcomes": ["done", "refused", "failed"],
                           "reasons": ["feishu.unknown_message", "feishu.invalid_reaction", "feishu.auth_failed",
                                       "feishu.api_error", "feishu.transport"]},
        "feishu.send_card": {"line": "Send an interactive Card JSON 2.0 message to a chat (pass `markdown` or raw `card`).",
                             "object": "feishu.chat", "params": CARD, "effect": "send",
                             "default": {"end": "refused", "reason": {"code": "feishu.unknown_chat"}},
                             "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                             "reasons": ["feishu.unknown_chat", "feishu.invalid_card", "feishu.auth_failed",
                                         "feishu.api_error", "feishu.delivery_unknown"]},
        "feishu.reply_card": {"line": "Reply to a message with an interactive Card JSON 2.0 message (pass `markdown` or raw `card`).",
                              "object": "feishu.message", "params": CARD, "effect": "change",
                              "default": {"end": "refused", "reason": {"code": "feishu.unknown_message"}},
                              "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                              "reasons": ["feishu.unknown_message", "feishu.invalid_card", "feishu.auth_failed",
                                          "feishu.api_error", "feishu.delivery_unknown"]},
        "feishu.stream_start": {"line": "Create and send a CardKit streaming card to a chat (optionally replying to a message).",
                                "object": "feishu.chat", "params": STREAM_START, "effect": "send",
                                "default": {"end": "refused", "reason": {"code": "feishu.unknown_chat"}},
                                "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                                "reasons": ["feishu.unknown_chat", "feishu.unknown_message", "feishu.auth_failed",
                                            "feishu.api_error", "feishu.transport", "feishu.delivery_unknown"]},
        "feishu.stream_update": {"line": "Push the cumulative markdown text to an open CardKit streaming card.",
                                 "object": "feishu.card", "params": STREAM_UPDATE, "effect": "change",
                                 "default": {"end": "refused", "reason": {"code": "feishu.unknown_card"}},
                                 "stale": "allow", "outcomes": ["done", "refused", "failed"],
                                 "reasons": ["feishu.unknown_card", "feishu.stream_closed", "feishu.auth_failed",
                                             "feishu.api_error", "feishu.transport"]},
        "feishu.stream_finish": {"line": "Finalize a CardKit streaming card, optionally writing final text and disabling streaming mode.",
                                 "object": "feishu.card", "params": STREAM_FINISH, "effect": "change",
                                 "default": {"end": "refused", "reason": {"code": "feishu.unknown_card"}},
                                 "stale": "allow", "outcomes": ["done", "refused", "failed", "unknown"],
                                 "reasons": ["feishu.unknown_card", "feishu.stream_closed", "feishu.auth_failed",
                                             "feishu.api_error", "feishu.transport", "feishu.delivery_unknown"]},
        "feishu.groups": {"line": "The groups the account is in.", "effect": "read",
                      "default": {"end": "done"}, "stale": "allow"},
    },
    "events": {
        "feishu.message": {"line": "A message arrived in a chat the account is in (not its own).", "perceived": "all"},
        "feishu.sent": {"line": "The account sent a message.", "perceived": "all"},
        "feishu.online": {"line": "The account is online, or went offline (`online`).", "perceived": "all"},
        "feishu.connection_failed": {"line": "Connecting to Feishu/Lark failed; the error is preserved.",
                                     "perceived": "all"},
        "feishu.notification_failed": {"line": "Acknowledging a message failed.",
                                       "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "The recent messages, one per line."}},
    "pages": {"feishu": {"line": "How to talk in Feishu/Lark",
                     "text": "Reply to a message with feishu.reply(message, text), in its chat. "
                             "feishu.send(chat, text) starts a message in a chat. Use feishu.react / feishu.unreact for emoji acknowledgements, "
                             "feishu.send_card / feishu.reply_card for Card JSON 2.0 messages, and "
                             "feishu.stream_start / feishu.stream_update / feishu.stream_finish for progressive CardKit "
                             "streaming updates. A message whose outcome is unknown may have arrived: "
                             "look at the chat before sending it again."}},
}

MEMBER_VERBS = [
    "feishu.groups", "feishu.reply",
    "feishu.send",
    "feishu.react",
    "feishu.unreact",
    "feishu.send_card",
    "feishu.reply_card",
    "feishu.stream_start",
    "feishu.stream_update",
    "feishu.stream_finish",
]

# Account JSON keys, beside the validator and serializer. Credentials belong only in
# HARNESS_FEISHU_APP_SECRET; bearer tokens belong only in the API client's memory.
CONFIG = {
    "identity": "The agent identity this account belongs to.",
    "app_id": "The Feishu/Lark application ID.",
    "domain": "feishu or lark (default feishu).",
    "ack_emoji": "Optional Feishu emoji type automatically reacted on addressed incoming messages (empty disables).",
}


class Settings:
    """Non-secret account fields and channel policy state."""

    def __init__(self, path: Path | None):
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError("the account configuration must be a JSON object")
        self.identity = data.get("identity")
        self.app_id = data.get("app_id", "")
        self.domain = data.get("domain", "feishu")
        if self.domain not in DOMAINS:
            raise ValueError(f"domain is one of {DOMAINS}, not {self.domain!r}")
        ack_emoji = data.get("ack_emoji", "")
        if ack_emoji is None:
            ack_emoji = ""
        if not isinstance(ack_emoji, str):
            raise ValueError("ack_emoji must be a string")
        self.ack_emoji = ack_emoji.strip()

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = media.merged(self.path, {key: getattr(self, key) for key in CONFIG})
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


def _dictionary(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _text(message: dict, self_id: str | None) -> tuple[str | None, bool]:
    """Render supported text/post content; mentions use platform IDs, never text alone."""
    content = message.get("content")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (ValueError, TypeError):
            return None, False
    if not isinstance(content, dict):
        return None, False
    mentions = message.get("mentions")
    mentions = [m for m in mentions if isinstance(m, dict)] if isinstance(mentions, list) else []
    mentioned = bool(self_id) and any(_dictionary(m.get("id")).get("open_id") == self_id for m in mentions)
    replacements = {m["key"]: "@" + str(m.get("name") or "user") for m in mentions
                    if isinstance(m.get("key"), str) and m["key"]}

    def replace(text: str) -> str:
        # Longest first avoids @_user_1 corrupting @_user_10.
        for key in sorted(replacements, key=len, reverse=True):
            text = text.replace(key, replacements[key])
        return text

    kind = message.get("message_type")
    if kind == "text":
        value = content.get("text")
        return (replace(value).strip(), mentioned) if isinstance(value, str) else (None, False)
    if kind != "post":
        return None, False
    # Received posts may be flattened; localized send-shaped fixtures are also valid.
    if "content" not in content:
        content = next((v for v in content.values() if isinstance(v, dict) and "content" in v), {})
    title, rows = content.get("title"), content.get("content")
    if not isinstance(rows, list):
        return None, False
    lines = [title] if isinstance(title, str) and title else []
    for row in rows:
        if not isinstance(row, list):
            continue
        parts = []
        for node in row:
            if not isinstance(node, dict):
                continue
            if node.get("tag") in ("text", "a", "code_block", "md"):
                text = node.get("text", "")
                if isinstance(text, str):
                    href = node.get("href")
                    if node.get("tag") == "a" and isinstance(href, str) and href and href != text:
                        text = f"{text} ({href})" if text else href
                    parts.append(text)
            elif node.get("tag") == "at":
                user = node.get("user_id")
                if not isinstance(user, str):
                    continue
                if self_id and user == self_id:
                    mentioned = True
                parts.append(replacements.get(user, "@" + str(node.get("user_name") or user or "user")))
        lines.append("".join(parts))
    return replace("\n".join(lines)).strip(), mentioned


def _files(message: dict) -> list[tuple[str, str, str, str]]:
    """The files of a message: the key of each, what it is as Feishu asks for it, its name and its type."""
    try:
        content = json.loads(message["content"]) if isinstance(message.get("content"), str) else message.get("content")
    except ValueError:
        return []
    content, kind = _dictionary(content), message.get("message_type")
    if kind == "image" and content.get("image_key"):
        return [(content["image_key"], "image", "image.jpg", "image/jpeg")]
    if kind in ("file", "audio", "media") and content.get("file_key"):
        name = str(content.get("file_name") or {"audio": "voice.opus", "media": "video.mp4"}.get(kind, "file"))
        return [(content["file_key"], "file", name, {"audio": "audio/ogg", "media": "video/mp4"}.get(kind) or mimetypes.guess_type(name)[0] or "application/octet-stream")]
    if kind == "post":
        rows = content.get("content") or next((one.get("content") for one in content.values() if isinstance(one, dict) and "content" in one), None)
        return [(node["image_key"], "image", "image.jpg", "image/jpeg") for row in rows or () if isinstance(row, list) for node in row
                if isinstance(node, dict) and node.get("tag") == "img" and node.get("image_key")]
    return []


class FeishuSpace:
    """Feishu account and ASP verbs/events."""

    def __init__(self, app_id: str, *, app_secret: str, settings: Settings, domain: str = "feishu",
                 data: Path | None = None, owner_identity: str | None = None, api=None, events=None):
        self.settings, self.owner_identity = settings, owner_identity
        self.api = api if api is not None else FeishuAPI(app_id, app_secret, domain)
        self.events = events if events is not None else WebSocketEvents(app_id, app_secret, domain)
        self.online = False
        self.self_id: str | None = None
        self.nickname = ""
        self.error: str | None = None
        self.sent_ids: deque[str] = deque(maxlen=500)
        self.sent_count: dict[str, int] = {}
        self.messages: dict[str, dict] = {}
        self.order: deque[str] = deque(maxlen=RECENT * 10)
        self._seen_order: deque[str] = deque()
        self._seen: set[str] = set()
        self._chat_names: dict[str, str] = {}
        self._login_refused = False
        self._coming = media.InOrder()
        self._group_names: dict[str, str] = {}
        self._cards: dict[str, dict[str, Any]] = {}
        self._card_locks: dict[str, asyncio.Lock] = {}
        self._ack_reactions: dict[str, str | None] = {}
        self._background: set[asyncio.Task] = set()
        self._closing = False
        store = SqliteStore(str(data / "record.db")) if data else None
        self.space = Space(
            capabilities={
                "state": "external", "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The host that has the account: every verb.",
                                  "verbs": ["*"], "consent": True},
                        "member": {"line": "The agent in the chats: reply, send, react, cards and streaming.",
                                   "verbs": MEMBER_VERBS},
                        "guest": {"line": "Reads only.", "verbs": []},
                    },
                    "default_role": "member", "outside": True, "grace_seconds": 300,
                },
                "forms": ["text"],
            },
            vocabulary=VOCABULARY, store=store, keep_seconds=90 * 86400 if store else None,
            hello={"inspector.profile": {"role": "member", "owner": "owner"}},
        )
        h = self.space.handlers
        h.observe, h.admit = self._observe, self._admit
        h.verbs.update({"feishu.reply": self._reply, "feishu.send": self._send,
                        "feishu.react": self._react, "feishu.unreact": self._unreact,
                        "feishu.send_card": self._send_card, "feishu.reply_card": self._reply_card,
                        "feishu.stream_start": self._stream_start, "feishu.stream_update": self._stream_update,
                        "feishu.stream_finish": self._stream_finish,
                        "feishu.groups": self._groups})

    def _admit(self, request):
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the identity this account belongs to may take the owner role")
        return request["role"]

    def _chats(self) -> list[dict]:
        return [{"id": chat, "type": "feishu.chat", "kind": chat.partition(":")[0], "name": name, "sent": self.sent_count.get(chat, 0)}
                for chat, name in sorted(self._chat_names.items())]

    @staticmethod
    def _chat(chat: str | None) -> str:
        if (chat or "").partition(":")[0] not in ("group", "private") or not (chat or "").partition(":")[2]:
            raise Refused("feishu.unknown_chat", f"{chat} is not a chat")
        return chat

    def _message(self, called: str | None) -> dict:
        """What is known of a message; of one that is not recent only what it is called there."""
        if (known := self.messages.get(called or "")) is not None:
            return known
        if not (called or "").startswith("msg:") or not called[4:]:
            raise Refused("feishu.unknown_message", f"{called} is no message")
        return {"message_id": called[4:], "chat": None}

    def _observe(self, ctx):
        account = {"id": "account", "type": "feishu.account", "user": self.self_id,
                   "nickname": self.nickname, "online": self.online, "confirmed": now()}
        if self.error:
            account["error"] = self.error
        if self._login_refused:
            account["login"] = False
        recent = [self.messages[m] for m in list(self.order)[-RECENT:]
                  if m in self.messages]
        cards = [{k: v for k, v in card.items() if k != "sequence"}
                 for card in self._cards.values()]
        out = {"structure": {"things": [account, *self._chats(), *cards, *recent]}, "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['name']}: {m['text']}" for m in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    async def _reply(self, ctx):
        message = self._message(ctx.object)
        return await self._deliver(ctx, message["chat"], reply_to=message["message_id"],
                                   in_thread=bool(message.get("thread_id")))

    async def _send(self, ctx):
        chat = self._chat(ctx.object)
        return await self._deliver(ctx, chat)

    async def _deliver(self, ctx, chat: str | None, *, reply_to=None, in_thread=False):
        try:
            given = media.parts(ctx.args)
        except ValueError as error:
            raise Refused("feishu.nothing", str(error)) from None

        async def words(text, first):
            answers = first or chat is None  # one that is only known by what it is called is answered with all of it
            return await self.api.send_text(chat, text, reply_to=reply_to if answers else None, in_thread=in_thread and answers)

        async def file(one, first):
            answers = first or chat is None
            return await self.api.send_file(chat, one, reply_to=reply_to if answers else None, in_thread=in_thread and answers)

        receipts = await media.deliver(given, words, file)
        ids = [receipt["message_id"] for receipt in receipts]
        self.sent_ids.extend(ids)
        if chat is not None:
            self.sent_count[chat] = self.sent_count.get(chat, 0) + len(ids)
            self._chat_names.setdefault(chat, chat.partition(":")[2])
        if reply_to:
            self._clear_ack(reply_to)
        ctx.emit("feishu.sent", {"chat": chat, "message_id": ids[0], "text": ctx.args["text"]}, things=[chat] if chat else [])
        return {"result": {"message": f"msg:{ids[0]}", "message_id": ids[0], "chat": chat}}

    async def _react(self, ctx):
        message = self._message(ctx.object)
        emoji = ctx.args["emoji"].strip()
        if not emoji:
            raise Refused("feishu.invalid_emoji", "emoji must not be empty")
        data = await self.api.add_reaction(message["message_id"], emoji)
        reaction_id = data.get("reaction_id") if isinstance(data, dict) else None
        if not isinstance(reaction_id, str) or not reaction_id:
            raise Uncertain("feishu.delivery_unknown", "Feishu accepted the reaction without a reaction_id",
                            known={"accepted": True}, unconfirmed=["reaction_id"])
        return {"result": {"message_id": message["message_id"], "emoji": emoji, "reaction_id": reaction_id}}

    async def _unreact(self, ctx):
        message = self._message(ctx.object)
        reaction_id = ctx.args["reaction_id"].strip()
        if not reaction_id:
            raise Refused("feishu.invalid_reaction", "reaction_id must not be empty")
        await self.api.delete_reaction(message["message_id"], reaction_id)
        if self._ack_reactions.get(message["message_id"]) == reaction_id:
            self._ack_reactions.pop(message["message_id"], None)
        return {"result": {"message_id": message["message_id"], "reaction_id": reaction_id}}

    def _resolve_card(self, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
        has_card = "card" in args
        has_markdown = "markdown" in args
        if has_card == has_markdown:
            raise Refused("feishu.invalid_card", "pass either markdown or card, not both")
        if has_card:
            card = args["card"]
            if not isinstance(card, dict) or not card:
                raise Refused("feishu.invalid_card", "card must be a non-empty JSON object")
            return card, str(args.get("title") or "[card]")
        card = build_markdown_card(
            args["markdown"],
            title=args.get("title"),
            template=args.get("template", "blue"),
        )
        return card, args["markdown"]

    async def _deliver_card(self, ctx, chat: str, card: dict[str, Any], summary_text: str, *,
                            reply_to=None, in_thread=False):
        receipt = await self.api.send_card(chat, card, reply_to=reply_to, in_thread=in_thread)
        mid = receipt["message_id"]
        self.sent_ids.append(mid)
        if chat is not None:
            self.sent_count[chat] = self.sent_count.get(chat, 0) + 1
        if reply_to:
            self._clear_ack(reply_to)
        ctx.emit("feishu.sent", {"chat": chat, "message_id": mid, "text": summary_text, "msg_type": "interactive"},
                 things=[chat] if chat else [])
        return {"result": {"message_id": mid, "chat": chat}}

    async def _send_card(self, ctx):
        chat = self._chat(ctx.object)
        card, summary_text = self._resolve_card(ctx.args)
        return await self._deliver_card(ctx, chat, card, summary_text)

    async def _reply_card(self, ctx):
        message = self._message(ctx.object)
        card, summary_text = self._resolve_card(ctx.args)
        return await self._deliver_card(ctx, message["chat"], card, summary_text,
                                        reply_to=message["message_id"], in_thread=bool(message.get("thread_id")))

    def _register_card(self, card_id: str, message_id: str, chat: str, element_id: str) -> str:
        key = f"card:{card_id}"
        self._cards[key] = {
            "id": key,
            "type": "feishu.card",
            "card_id": card_id,
            "message_id": message_id,
            "chat": chat,
            "element_id": element_id,
            "streaming": True,
            "sequence": 0,
        }
        self._card_locks[key] = asyncio.Lock()
        while len(self._cards) > STREAM_CARD_LIMIT:
            evict = next((k for k, v in self._cards.items() if not v["streaming"]), None)
            if evict is None:
                break
            self._cards.pop(evict, None)
            self._card_locks.pop(evict, None)
        return key

    async def _stream_start(self, ctx):
        chat = self._chat(ctx.object)
        reply_mid = None
        in_thread = False
        reply_to = ctx.args.get("reply_to")
        if reply_to:
            msg_key = reply_to if reply_to.startswith("msg:") else f"msg:{reply_to}"
            message = self.messages.get(msg_key)
            if message is None or message["chat"] != chat:
                raise Refused("feishu.unknown_message", f"no message {reply_to} in {chat}")
            reply_mid = message["message_id"]
            in_thread = bool(message.get("thread_id"))
        initial_text = ctx.args.get("text", "")
        card = build_markdown_card(
            initial_text,
            title=ctx.args.get("title"),
            template=ctx.args.get("template", "blue"),
            streaming=True,
            element_id=DEFAULT_STREAM_ELEMENT_ID,
            summary=ctx.args.get("summary"),
        )
        created = await self.api.create_card(card)
        card_id = created["card_id"]
        receipt = await self.api.send_card(
            chat,
            {"type": "card", "data": {"card_id": card_id}},
            reply_to=reply_mid,
            in_thread=in_thread,
        )
        mid = receipt["message_id"]
        self.sent_ids.append(mid)
        self.sent_count[chat] = self.sent_count.get(chat, 0) + 1
        if reply_mid:
            self._clear_ack(reply_mid)
        card_key = self._register_card(card_id, mid, chat, DEFAULT_STREAM_ELEMENT_ID)
        ctx.emit("feishu.sent", {"chat": chat, "message_id": mid, "card_id": card_id,
                                 "text": initial_text, "msg_type": "interactive"},
                 things=[chat, card_key])
        return {"result": {"card": card_key, "card_id": card_id, "message_id": mid,
                           "chat": chat, "element_id": DEFAULT_STREAM_ELEMENT_ID}}

    async def _stream_update(self, ctx):
        card_key = ctx.object or ""
        state = self._cards.get(card_key)
        if state is None:
            raise Refused("feishu.unknown_card", f"no streaming card {card_key}")
        async with self._card_locks[card_key]:
            if not state["streaming"]:
                raise Refused("feishu.stream_closed", f"streaming card {card_key} is already finished")
            state["sequence"] += 1
            seq = state["sequence"]
            await self.api.update_card_content(state["card_id"], state["element_id"], ctx.args["text"], sequence=seq)
            return {"result": {"card": card_key, "card_id": state["card_id"], "sequence": seq}}

    async def _stream_finish(self, ctx):
        card_key = ctx.object or ""
        state = self._cards.get(card_key)
        if state is None:
            raise Refused("feishu.unknown_card", f"no streaming card {card_key}")
        async with self._card_locks[card_key]:
            if not state["streaming"]:
                raise Refused("feishu.stream_closed", f"streaming card {card_key} is already finished")
            effects: list[dict[str, Any]] = []
            if "text" in ctx.args:
                state["sequence"] += 1
                content_seq = state["sequence"]
                await self.api.update_card_content(state["card_id"], state["element_id"],
                                                   ctx.args["text"], sequence=content_seq)
                effects.append({
                    "kind": "content_updated",
                    "card": card_key,
                    "card_id": state["card_id"],
                    "element_id": state["element_id"],
                    "sequence": content_seq,
                })
            config: dict[str, Any] = {"streaming_mode": False}
            if "summary" in ctx.args:
                config["summary"] = {"content": ctx.args["summary"]}
            state["sequence"] += 1
            seq = state["sequence"]
            try:
                await self.api.update_card_settings(state["card_id"], {"config": config}, sequence=seq)
            except Failed as error:
                if effects:
                    raise Failed(error.code, error.text, effects=[*effects, *error.effects], data=error.data) from None
                raise
            except Uncertain as error:
                if effects:
                    raise Uncertain(error.code, error.text, known=error.known,
                                    unconfirmed=error.unconfirmed, effects=[*effects, *error.effects]) from None
                raise
            state["streaming"] = False
            return {"result": {"card": card_key, "card_id": state["card_id"], "sequence": seq, "streaming": False}}

    async def _groups(self, ctx):
        groups = await self.api.groups()
        self._group_names.update({g["group"]: g["name"] for g in groups})
        return {"result": {"groups": groups}}

    def _set_online(self, online: bool) -> None:
        if online:
            self.error = None
        if online != self.online:
            self.online = online
            self.space.emit("feishu.online", {"online": online, "user": self.self_id, **({"reason": self.error} if self.error else {})},
                            things=["account"], source="outside")

    def _on_event(self, envelope: dict) -> None:
        envelope = _dictionary(envelope)
        header, event = _dictionary(envelope.get("header")), _dictionary(envelope.get("event"))
        if header.get("event_type") != "im.message.receive_v1":
            return
        sender, message = _dictionary(event.get("sender")), _dictionary(event.get("message"))
        user = _dictionary(sender.get("sender_id")).get("open_id")
        mid, group = message.get("message_id"), message.get("chat_id")
        if (not isinstance(user, str) or not user or user == self.self_id
                or sender.get("sender_type") != "user" or not isinstance(mid, str) or not mid
                or not isinstance(group, str) or not group):
            return
        if message.get("chat_type") not in ("p2p", "group"):
            return
        text, mentioned = _text(message, self.self_id)
        files = _files(message)
        if text is None and not files:
            return
        keys = [f"message:{mid}"]
        eid = header.get("event_id")
        if isinstance(eid, str) and eid:
            keys.append(f"event:{eid}")
        if any(key in self._seen for key in keys):
            return
        for key in keys:
            self._seen.add(key)
            self._seen_order.append(key)
        while len(self._seen_order) > DEDUP_LIMIT:
            self._seen.discard(self._seen_order.popleft())
        reply_to = message.get("parent_id")
        named = mentioned or bool(reply_to and reply_to in self.sent_ids)
        name = sender.get("name") if isinstance(sender.get("name"), str) else user
        private = message["chat_type"] == "p2p"
        chat, addressed = f"private:{user}" if private else f"group:{group}", named or private
        self._chat_names[chat] = name if private else self._group_names.get(group, group)
        thing = {"id": f"msg:{mid}", "type": "feishu.message", "chat": chat, "message_id": mid,
                 "from": f"feishu:{user}", "name": name, "text": text or "", "time": now()}
        for key in ("parent_id", "root_id", "thread_id"):
            value = message.get(key)
            if isinstance(value, str) and value:
                thing[key] = value
        if "parent_id" in thing:
            thing["reply_to"] = f"msg:{thing['parent_id']}"
        if not private:
            thing["group_name"] = self._group_names.get(group, group)
        self.messages[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.messages) > self.order.maxlen:
            self.messages.pop(next(iter(self.messages)))
        self._coming.tell(lambda blocks: self.space.emit("feishu.message", {
            **{k: v for k, v in thing.items() if k not in ("id", "type")}, **media.in_blocks(text, blocks), "message": thing["id"], "named": named, "addressed": addressed},
            things=[thing["id"], chat], source="outside"), [media.Coming(called, kind, lambda key=key, what=what: self.api.resource(mid, key, what)) for key, what, called, kind in files])
        if addressed and self.settings.ack_emoji:
            self._ack_reactions[mid] = None
            while len(self._ack_reactions) > self.order.maxlen:
                self._ack_reactions.pop(next(iter(self._ack_reactions)))
            self._spawn(self._auto_ack(mid, self.settings.ack_emoji))

    async def _auto_ack(self, message_id: str, emoji: str) -> None:
        try:
            data = await self.api.add_reaction(message_id, emoji)
        except Exception:
            if self._ack_reactions.get(message_id) is None:
                self._ack_reactions.pop(message_id, None)
            raise
        reaction_id = data.get("reaction_id")
        if not isinstance(reaction_id, str) or not reaction_id:
            self._ack_reactions.pop(message_id, None)
            return
        if message_id not in self._ack_reactions:
            await self.api.delete_reaction(message_id, reaction_id)
            return
        self._ack_reactions[message_id] = reaction_id

    def _clear_ack(self, message_id: str) -> None:
        reaction_id = self._ack_reactions.pop(message_id, None)
        if isinstance(reaction_id, str) and reaction_id:
            self._spawn(self.api.delete_reaction(message_id, reaction_id))

    def _spawn(self, coro) -> None:
        async def notify():
            try:
                await coro
            except Exception as error:
                self.space.emit("feishu.notification_failed", {"error": str(error)}, source="outside")

        task = asyncio.get_running_loop().create_task(notify())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def run_events(self) -> None:
        wait = 0.5
        while not self._closing:
            try:
                info = await self.api.bot_info()
                self.self_id = info["open_id"]
                self.nickname = info.get("app_name", "")
                self._login_refused = False
                await self.events.run(self._on_event, self._set_online)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.error = str(error)
                # The app is not known, or its secret is another: that is no cut.
                if (getattr(error, "data", None) or {}).get("code") in (10003, 10014, 10015, 99991400) and not self._login_refused:
                    self._login_refused = True
                    self.space.emit("feishu.online", {"online": False, "login": False, "reason": self.error}, things=["account"], source="outside")
                print(f"Feishu/Lark connection failed: {self.error}", file=sys.stderr, flush=True)
                self.space.emit("feishu.connection_failed", {"error": self.error}, source="outside")
            finally:
                self._set_online(False)
            if not self._closing:
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30)

    async def serve(self, listen: str, ready=None) -> None:
        listener = await self.space.listen(listen)
        task = asyncio.create_task(self.run_events())
        if ready:
            ready(listener.address)
        try:
            await self.space.wait_closed()
        finally:
            self._closing = True
            task.cancel()
            await self.events.close()
            await asyncio.gather(task, return_exceptions=True)
            self._coming.stop()
            for pending in list(self._background):
                pending.cancel()
            await asyncio.gather(*self._background, return_exceptions=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="the-harness space feishu", description="A Feishu/Lark bot channel")
    parser.add_argument("--app-id", help="the Feishu/Lark application ID")
    parser.add_argument("--domain", choices=DOMAINS, help="feishu or lark")
    parser.add_argument("--config", help="the account's non-secret settings (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    parser.add_argument("--init", action="store_true", help="write --config with --identity and exit")
    parser.add_argument("--identity", help="the identity this account belongs to (with --init)")
    parser.add_argument("--ack-emoji", help="optional Feishu emoji type for automatic ACK reactions on addressed messages")
    args = parser.parse_args(argv)
    try:
        settings = Settings(Path(args.config) if args.config else None)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    settings.app_id = args.app_id or settings.app_id
    settings.domain = args.domain or settings.domain
    if args.ack_emoji is not None:
        settings.ack_emoji = args.ack_emoji.strip()
    if args.init:
        if not args.config:
            parser.error("--init needs --config")
        settings.identity = args.identity or settings.identity
        settings.save()
        print(json.dumps({"config": args.config, "identity": settings.identity}))
        return 0
    secret = os.environ.get("HARNESS_FEISHU_APP_SECRET", "")
    if not settings.app_id or not secret:
        parser.error("app_id and HARNESS_FEISHU_APP_SECRET are required")
    if importlib.util.find_spec("lark_oapi") is None:
        parser.error("install the Feishu channel dependencies: python -m pip install -r packages/feishu/requirements.txt")
    data = Path(args.data) if args.data else None
    if data:
        data.mkdir(parents=True, exist_ok=True)
    channel = FeishuSpace(settings.app_id, app_secret=secret, settings=settings, domain=settings.domain,
                          data=data, owner_identity=args.owner)

    def ready(address):
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    previous_sigterm = None
    if hasattr(signal, "SIGTERM"):
        def _handle_sigterm(_signum, _frame):
            raise SystemExit(0)

        try:
            previous_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
        except ValueError:
            previous_sigterm = None

    try:
        asyncio.run(channel.serve(args.listen, ready))
    except KeyboardInterrupt:
        return 0
    finally:
        if previous_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, previous_sigterm)
            except ValueError:
                pass
        close_sync = getattr(channel.events, "close_sync", None)
        if callable(close_sync):
            close_sync()
    return 0


if __name__ == "__main__":
    sys.exit(main())
