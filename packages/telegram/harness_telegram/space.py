"""A Telegram Bot account as an Agent Space Protocol channel.

Uses Telegram Bot API HTTPS long-polling (`getUpdates`) over the Python standard
library so users can connect a local Ghost Bot without a public IP, webhook URL,
or tunneling setup. Bot tokens live only in `HARNESS_TELEGRAM_TOKEN` and memory.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time
from typing import Any

from agent_space.space import Refused, Space, SqliteStore
from agent_space.util import now

from .transport import DEFAULT_API_BASE, TelegramAPI, normalize_api_base

PAIRING_SECONDS = 3600
OWNER_CODE_SECONDS = 600
RECENT = 30
DEDUP_LIMIT = 4096
POLL_TIMEOUT = 25
DM_POLICIES = ("pairing", "allowlist", "open", "off")
GROUP_MODES = ("mention", "all")

TEXT = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 4096}},
    "required": ["text"],
    "additionalProperties": False,
}

VOCABULARY = {
    "namespaces": {
        "telegram": {"version": "0.1.0", "line": "A Telegram Bot account: its groups and private chats (Bot API)"},
    },
    "types": {
        "telegram.account": {"line": "The Telegram bot account the agent speaks as: its id, username and online state."},
        "telegram.chat": {
            "line": "A group the account was let into, or a private chat: `kind` group or private, `mode` "
                    "mention or all for a group.",
        },
        "telegram.message": {
            "line": "A message in a chat: `from`, `name`, `text`, `addressed` (it names the account, or "
                    "is meant for it), `reply_to`.",
        },
    },
    "verbs": {
        "telegram.reply": {
            "line": "Reply to a message, in its chat, quoting it.",
            "object": "telegram.message",
            "params": TEXT,
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "telegram.unknown_message"}},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["telegram.unknown_message", "telegram.auth_failed", "telegram.api_error",
                        "telegram.transport", "telegram.delivery_unknown"],
        },
        "telegram.send": {
            "line": "Send a message to a chat (a group it is in, or a private chat).",
            "object": "telegram.chat",
            "params": TEXT,
            "effect": "send",
            "default": {"end": "refused", "reason": {"code": "telegram.unknown_chat"}},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["telegram.unknown_chat", "telegram.auth_failed", "telegram.api_error",
                        "telegram.transport", "telegram.delivery_unknown"],
        },
        "telegram.owner_code": {
            "line": "A one-time code that binds the owner's Telegram account: the owner sends it to the bot "
                    "in a private message within ten minutes.",
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "telegram.pair": {
            "line": "Approve a stranger's pairing request by its code.",
            "params": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "telegram.unpair": {
            "line": "Revoke a person's pairing.",
            "params": {"type": "object", "properties": {"user": {"type": "string"}}, "required": ["user"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "telegram.groups": {
            "line": "The groups the bot has seen, entered or not.",
            "effect": "read",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "telegram.enter_group": {
            "line": "Let the account into a group: mode mention (woken when named) or all.",
            "params": {
                "type": "object",
                "properties": {"group": {"type": "string"}, "mode": {"enum": list(GROUP_MODES)}},
                "required": ["group"],
            },
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "telegram.leave_group": {
            "line": "Take the account out of a group (it stays a member on Telegram).",
            "params": {"type": "object", "properties": {"group": {"type": "string"}}, "required": ["group"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
    },
    "events": {
        "telegram.message": {"line": "A message arrived in a chat the account is in (not its own).", "perceived": "all"},
        "telegram.changed": {"line": "A message in a chat the account is in was edited (`change`: edited, `text`).", "perceived": "all"},
        "telegram.membership": {"line": "The bot was added to a group on Telegram, or removed from it (`member`).", "perceived": "all"},
        "telegram.sent": {"line": "The account sent a message.", "perceived": "all"},
        "telegram.pairing_requested": {
            "line": "A stranger asked to talk to the account: `user`, `code`, `expires`.",
            "perceived": "all",
        },
        "telegram.paired": {"line": "A person was paired, or unpaired.", "perceived": "all"},
        "telegram.owner_bound": {"line": "The owner's Telegram account was bound.", "perceived": "all"},
        "telegram.online": {"line": "The account is online, or went offline (`online`).", "perceived": "all"},
        "telegram.connection_failed": {"line": "Polling Telegram failed; the error is preserved.", "perceived": "all"},
        "telegram.notification_failed": {"line": "Sending an owner or pairing notification failed.", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "The recent messages, one per line."}},
    "pages": {
        "telegram": {
            "line": "How to talk in Telegram",
            "text": "Reply to the message that named you with telegram.reply(message, text), in its chat. "
                    "telegram.send(chat, text) starts a message in a chat; it counts as sending to someone and "
                    "may need the owner's approval. A message whose outcome is unknown may have arrived: "
                    "look at the chat before sending it again.",
        },
    },
}

OWNER_VERBS = [
    "telegram.owner_code",
    "telegram.pair",
    "telegram.unpair",
    "telegram.groups",
    "telegram.enter_group",
    "telegram.leave_group",
]
MEMBER_VERBS = ["telegram.reply", "telegram.send"]

# Account JSON keys, beside the validator and serializer. Credentials belong only in
# HARNESS_TELEGRAM_TOKEN and are never written to the account JSON file.
CONFIG = {
    "identity": "The agent identity this account belongs to.",
    "dm": "Stranger policy: pairing, allowlist, open or off (default pairing).",
    "api_base": "Telegram Bot API base URL (default https://api.telegram.org).",
    "groups": "Allowed group chat IDs mapped to mention or all.",
    "known_groups": "Discovered group chat IDs mapped to group titles.",
    "owner": "The bound owner's Telegram user ID, or null.",
    "paired": "Telegram user IDs allowed to send private messages.",
    "pending": "Pairing codes mapped to user, name and expiry in Unix seconds.",
    "owner_codes": "One-time owner binding codes mapped to Unix expiry seconds.",
    "offset": "Persisted getUpdates offset (next update_id to poll), or null.",
}


class Settings:
    """Non-secret account fields, polling offset, and channel policy state."""

    def __init__(self, path: Path | None):
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError("the account configuration must be a JSON object")
        self.identity = data.get("identity")
        self.dm = data.get("dm", "pairing")
        if self.dm not in DM_POLICIES:
            raise ValueError(f"dm is one of {DM_POLICIES}, not {self.dm!r}")
        self.api_base = normalize_api_base(data.get("api_base"))
        self.groups: dict[str, str] = {str(k): v for k, v in (data.get("groups") or {}).items()}
        if any(not isinstance(k, str) or v not in GROUP_MODES for k, v in self.groups.items()):
            raise ValueError("groups maps chat IDs to mention or all")
        self.known_groups: dict[str, str] = {str(k): str(v) for k, v in (data.get("known_groups") or {}).items()}
        owner = data.get("owner")
        self.owner: str | None = str(owner) if owner not in (None, "") else None
        self.paired: list[str] = [str(u) for u in (data.get("paired") or [])]
        self.pending: dict[str, dict[str, Any]] = dict(data.get("pending") or {})
        self.owner_codes: dict[str, float] = dict(data.get("owner_codes") or {})
        offset = data.get("offset")
        if offset is not None and (not isinstance(offset, int) or isinstance(offset, bool)):
            raise ValueError("offset must be an integer or null")
        self.offset: int | None = offset

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Explicit allowlist ensures HARNESS_TELEGRAM_TOKEN is never serialized to disk.
        data = {key: getattr(self, key) for key in CONFIG}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def prune(self) -> None:
        t = time.time()
        self.pending = {c: p for c, p in self.pending.items() if p["expires"] > t}
        self.owner_codes = {c: e for c, e in self.owner_codes.items() if e > t}


def _is_in(member: Any) -> bool | None:
    """Whether what Telegram says of a member of a group (`ChatMember`) is that it is in it; None if it says nothing."""
    status = member.get("status") if isinstance(member, dict) else None
    if status is None:
        return None
    return bool(member.get("is_member")) if status == "restricted" else status not in ("left", "kicked")


def _sender_name(sender: dict[str, Any], fallback: str) -> str:
    parts = [p.strip() for p in (sender.get("first_name"), sender.get("last_name")) if isinstance(p, str) and p.strip()]
    if parts:
        return " ".join(parts)
    username = sender.get("username")
    if isinstance(username, str) and username.strip():
        return f"@{username.strip()}"
    return fallback


def _extract_text_and_mention(
    message: dict[str, Any],
    *,
    self_id: str | None,
    username: str | None,
) -> tuple[str | None, bool]:
    """Return message text (from text or caption) and whether the bot was @-mentioned."""
    if isinstance(message.get("text"), str):
        raw_text = message["text"]
        entities = message.get("entities")
    elif isinstance(message.get("caption"), str):
        raw_text = message["caption"]
        entities = message.get("caption_entities")
    else:
        return None, False

    text = raw_text.strip()
    if not text:
        return None, False

    mentioned = False
    target_mention = f"@{username.lower()}" if username else None
    entity_list = [e for e in entities if isinstance(e, dict)] if isinstance(entities, list) else []
    for entity in entity_list:
        etype = entity.get("type")
        if etype == "mention" and target_mention:
            offset, length = entity.get("offset"), entity.get("length")
            if isinstance(offset, int) and isinstance(length, int) and offset >= 0 and length > 0:
                if raw_text[offset:offset + length].lower() == target_mention:
                    mentioned = True
        elif etype == "text_mention" and self_id:
            ent_user = entity.get("user")
            if isinstance(ent_user, dict) and str(ent_user.get("id")) == self_id:
                mentioned = True

    if not mentioned and not entity_list and username:
        if re.search(rf"(?<![\w.])@{re.escape(username)}(?![\w.])", raw_text, re.IGNORECASE):
            mentioned = True

    return text, mentioned


class TelegramSpace:
    """Telegram Bot account, policy gate, long-polling loop, and ASP verbs/events."""

    def __init__(
        self,
        token: str,
        *,
        settings: Settings,
        api_base: str = DEFAULT_API_BASE,
        data: Path | None = None,
        owner_identity: str | None = None,
        api: TelegramAPI | None = None,
        poll_timeout: int = POLL_TIMEOUT,
    ):
        self.settings = settings
        self.owner_identity = owner_identity
        self.api = api if api is not None else TelegramAPI(token, api_base)
        self.poll_timeout = poll_timeout
        self.online = False
        self.self_id: str | None = None
        self.username: str | None = None
        self.nickname = ""
        self.error: str | None = None
        self.sent_ids: deque[str] = deque(maxlen=500)
        self.sent_count: dict[str, int] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.order: deque[str] = deque(maxlen=RECENT * 10)
        self._seen_order: deque[str] = deque()
        self._seen: set[str] = set()
        self._private: set[str] = set()
        self._background: set[asyncio.Task[Any]] = set()
        self._closing = False

        store = SqliteStore(str(data / "record.db")) if data else None
        profile: dict[str, Any] = {
            "role": "member",
            "owner": "owner",
            "forbidden": {"verb": "telegram.owner_code", "role": "member"},
        }
        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The account's owner, through the host: every verb.",
                                  "verbs": ["*"], "consent": True},
                        "member": {"line": "The agent in the chats: reply and send.", "verbs": MEMBER_VERBS},
                        "guest": {"line": "Reads only.", "verbs": []},
                    },
                    "default_role": "member",
                    "outside": True,
                    "grace_seconds": 300,
                },
                "forms": ["text"],
            },
            vocabulary=VOCABULARY,
            store=store,
            keep_seconds=90 * 86400 if store else None,
            hello={"inspector.profile": profile},
        )
        h = self.space.handlers
        h.observe, h.admit = self._observe, self._admit
        h.verbs.update({
            "telegram.reply": self._reply,
            "telegram.send": self._send,
            "telegram.owner_code": self._owner_code,
            "telegram.pair": self._pair,
            "telegram.unpair": self._unpair,
            "telegram.groups": self._groups,
            "telegram.enter_group": self._enter_group,
            "telegram.leave_group": self._leave_group,
        })

    # -- ASP admission, observation & verbs -------------------------------------------------

    def _admit(self, request: dict[str, Any]) -> str:
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the identity this account belongs to may take the owner role")
        return request["role"]

    def _allowed(self, chat: str) -> bool:
        kind, _, target = chat.partition(":")
        if kind == "group":
            return target in self.settings.groups
        return kind == "private" and (
            target == self.settings.owner
            or target in self.settings.paired
            or (self.settings.dm == "open" and target in self._private)
        )

    def _chats(self) -> list[dict[str, Any]]:
        chats: list[dict[str, Any]] = [
            {
                "id": f"group:{g}",
                "type": "telegram.chat",
                "kind": "group",
                "group": g,
                "mode": m,
                "name": self.settings.known_groups.get(g, g),
                "sent": self.sent_count.get(f"group:{g}", 0),
            }
            for g, m in sorted(self.settings.groups.items())
        ]
        people = set(self.settings.paired) | self._private
        if self.settings.owner:
            people.add(self.settings.owner)
        chats.extend(
            {
                "id": f"private:{u}",
                "type": "telegram.chat",
                "kind": "private",
                "user": u,
                "owner": u == self.settings.owner,
                "sent": self.sent_count.get(f"private:{u}", 0),
            }
            for u in sorted(people)
            if self._allowed(f"private:{u}")
        )
        return chats

    def _observe(self, ctx: Any) -> dict[str, Any]:
        account: dict[str, Any] = {
            "id": "account",
            "type": "telegram.account",
            "user": self.self_id,
            "username": self.username,
            "nickname": self.nickname,
            "online": self.online,
            "confirmed": now(),
        }
        if self.error:
            account["error"] = self.error
        recent = [
            self.messages[m]
            for m in list(self.order)[-RECENT:]
            if m in self.messages and self._allowed(self.messages[m]["chat"])
        ]
        out: dict[str, Any] = {"structure": {"things": [account, *self._chats(), *recent]},
                               "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['name']}: {m['text']}" for m in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    async def _reply(self, ctx: Any) -> dict[str, Any]:
        message = self.messages.get(ctx.object or "")
        if message is None or not self._allowed(message["chat"]):
            raise Refused("telegram.unknown_message", f"no message {ctx.object} in the chats it is in")
        return await self._deliver(ctx, message["chat"], ctx.args["text"], reply_to_id=int(message["message_id"]))

    async def _send(self, ctx: Any) -> dict[str, Any]:
        chat = ctx.object or ""
        if not self._allowed(chat):
            raise Refused("telegram.unknown_chat", f"{chat} is not a chat the account is in")
        return await self._deliver(ctx, chat, ctx.args["text"])

    async def _deliver(
        self,
        ctx: Any,
        chat: str,
        text: str,
        *,
        reply_to_id: int | None = None,
    ) -> dict[str, Any]:
        _, _, target = chat.partition(":")
        chat_id: int | str = int(target) if target.lstrip("-").isdigit() else target
        receipt = await self.api.send_message(chat_id, text, reply_to_message_id=reply_to_id)
        mid = str(receipt["message_id"])
        self.sent_ids.append(f"{target}:{mid}")
        self.sent_count[chat] = self.sent_count.get(chat, 0) + 1
        ctx.emit("telegram.sent", {"chat": chat, "message_id": mid, "text": text}, things=[chat])
        return {"result": {"message_id": mid, "message": f"msg:{target}:{mid}", "chat": chat}}

    def _owner_code(self, ctx: Any) -> dict[str, Any]:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self.settings.prune()
        self.settings.owner_codes = {code: time.time() + OWNER_CODE_SECONDS}
        self.settings.save()
        return {
            "result": {
                "code": code,
                "expires": int(self.settings.owner_codes[code]),
                "how": "send this code to the bot in a private Telegram message",
            },
        }

    def _pair(self, ctx: Any) -> dict[str, Any]:
        self.settings.prune()
        request = self.settings.pending.pop(ctx.args["code"].strip().upper(), None)
        if request is None:
            raise Refused("telegram.no_request", "no pairing request has that code (it may have expired)")
        if request["user"] not in self.settings.paired:
            self.settings.paired.append(request["user"])
        self.settings.save()
        ctx.emit("telegram.paired", {"user": request["user"], "paired": True}, things=[f"private:{request['user']}"])
        return {"result": {"user": request["user"]}}

    def _unpair(self, ctx: Any) -> dict[str, Any]:
        user = str(ctx.args["user"])
        if user not in self.settings.paired:
            raise Refused("telegram.not_paired", f"{user} is not paired")
        self.settings.paired.remove(user)
        self.settings.save()
        ctx.emit("telegram.paired", {"user": user, "paired": False})
        return {"result": {"user": user}}

    def _groups(self, ctx: Any) -> dict[str, Any]:
        all_ids = sorted(set(self.settings.known_groups) | set(self.settings.groups))
        groups = [
            {
                "group": gid,
                "name": self.settings.known_groups.get(gid, gid),
                "entered": self.settings.groups.get(gid),
            }
            for gid in all_ids
        ]
        return {"result": {"groups": groups}}

    def _enter_group(self, ctx: Any) -> dict[str, Any]:
        group = str(ctx.args["group"])
        mode = ctx.args.get("mode", "mention")
        if mode not in GROUP_MODES:
            raise Refused("telegram.group_mode", "group mode is mention or all")
        self.settings.groups[group] = mode
        self.settings.save()
        return {"result": {"group": group, "mode": mode}}

    def _leave_group(self, ctx: Any) -> dict[str, Any]:
        group = str(ctx.args["group"])
        if self.settings.groups.pop(group, None) is None:
            raise Refused("telegram.not_entered", "the account is not in that group here")
        self.settings.save()
        return {"result": {"group": group}}

    # -- Telegram long-polling & inbound routing --------------------------------------------

    def _set_online(self, online: bool) -> None:
        if online:
            self.error = None
        if online != self.online:
            self.online = online
            self.space.emit(
                "telegram.online",
                {"online": online, "user": self.self_id, "username": self.username},
                things=["account"],
                source="outside",
            )

    def _remember_group(self, chat: dict[str, Any]) -> None:
        gid = str(chat["id"])
        title = chat.get("title") or chat.get("username") or gid
        if isinstance(title, str) and title and self.settings.known_groups.get(gid) != title:
            self.settings.known_groups[gid] = title
            self.settings.save()

    def _mark_seen(self, keys: list[str]) -> bool:
        if any(key in self._seen for key in keys):
            return False
        for key in keys:
            self._seen.add(key)
            self._seen_order.append(key)
        while len(self._seen_order) > DEDUP_LIMIT:
            self._seen.discard(self._seen_order.popleft())
        return True

    def _on_update(self, update: dict[str, Any]) -> None:
        if not isinstance(update, dict):
            return
        uid = update.get("update_id")
        if isinstance(uid, int) and not isinstance(uid, bool):
            if not self._mark_seen([f"update:{uid}"]):
                return

        member = update.get("my_chat_member")
        if isinstance(member, dict):
            chat = member.get("chat") or {}
            if isinstance(chat, dict) and chat.get("type") in ("group", "supergroup") and chat.get("id") is not None:
                gid = str(chat["id"])
                was, is_in = (_is_in(member.get(which)) for which in ("old_chat_member", "new_chat_member"))
                if is_in is False:
                    if gid in self.settings.known_groups:
                        del self.settings.known_groups[gid]
                        self.settings.save()
                else:
                    self._remember_group(chat)
                if is_in is not None and was != is_in:  # else it only may do other things there now
                    self.space.emit("telegram.membership",
                                    {"chat": f"group:{gid}", "member": is_in, "group_name": chat.get("title") or gid},
                                    things=[f"group:{gid}"], source="outside")

        edited = update.get("edited_message")
        if isinstance(edited, dict):
            self._on_edited(edited)

        message = update.get("message")
        if isinstance(message, dict):
            self._on_message(message)

    def _on_edited(self, message: dict[str, Any]) -> None:
        """A message is another now. It is told of the chats whose messages are."""
        sender, chat, mid = message.get("from"), message.get("chat"), message.get("message_id")
        if not isinstance(sender, dict) or not isinstance(chat, dict) or None in (mid, sender.get("id"), chat.get("id")):
            return
        user, chat_id = str(sender["id"]), str(chat["id"])
        if chat.get("type") in ("group", "supergroup"):
            name = f"group:{chat_id}"
            allowed = chat_id in self.settings.groups
        else:
            name = f"private:{user}"
            allowed = chat.get("type") == "private" and (self._allowed(name) or self.settings.dm == "open")
        text, _ = _extract_text_and_mention(message, self_id=self.self_id, username=self.username)
        if not allowed or user == self.self_id or text is None:
            return
        id = f"msg:{chat_id}:{mid}"
        if id in self.messages:
            self.messages[id]["text"] = text
        self.space.emit("telegram.changed", {"chat": name, "message": id, "change": "edited", "text": text, "from": f"telegram:{user}"},
                        things=[id, name], source="outside")

    def _on_message(self, message: dict[str, Any]) -> None:
        sender = message.get("from")
        chat = message.get("chat")
        mid = message.get("message_id")
        if not isinstance(sender, dict) or not isinstance(chat, dict) or mid is None:
            return
        if sender.get("id") is None or chat.get("id") is None:
            return
        user = str(sender["id"])
        chat_id = str(chat["id"])
        chat_type = chat.get("type")
        if self.self_id and user == self.self_id:
            return
        if chat_type not in ("private", "group", "supergroup"):
            return

        if not self._mark_seen([f"msg:{chat_id}:{mid}"]):
            return

        if chat_type in ("group", "supergroup"):
            self._remember_group(chat)

        text, mentioned = _extract_text_and_mention(message, self_id=self.self_id, username=self.username)
        if text is None:
            return

        reply_msg = message.get("reply_to_message")
        reply_id: str | None = None
        reply_to_bot = False
        if isinstance(reply_msg, dict) and reply_msg.get("message_id") is not None:
            reply_id = str(reply_msg["message_id"])
            reply_from = (reply_msg.get("from") or {}).get("id")
            reply_to_bot = (
                (self.self_id is not None and reply_from is not None and str(reply_from) == self.self_id)
                or f"{chat_id}:{reply_id}" in self.sent_ids
            )

        named = mentioned or reply_to_bot
        name = _sender_name(sender, user)

        if chat_type in ("group", "supergroup"):
            mode = self.settings.groups.get(chat_id)
            if mode is not None:
                self._record(f"group:{chat_id}", chat_id, message, user, name, text, reply_id, named,
                             named or mode == "all")
            return

        # Private chat: owner code binding -> owner/paired/open -> pairing -> ignore
        self.settings.prune()
        if text in self.settings.owner_codes:
            self.settings.owner_codes.clear()
            self.settings.owner = user
            self.settings.pending = {c: p for c, p in self.settings.pending.items() if p["user"] != user}
            self.settings.save()
            self.space.emit("telegram.owner_bound", {"user": user}, things=["account"], source="outside")
            self._spawn(self.api.send_message(int(user) if user.lstrip("-").isdigit() else user,
                                              "You are bound as the owner."))
            return

        if user == self.settings.owner or user in self.settings.paired or self.settings.dm == "open":
            self._private.add(user)
            self._record(f"private:{user}", chat_id, message, user, name, text, reply_id, named, True)
            return

        if self.settings.dm == "pairing":
            code = next((c for c, p in self.settings.pending.items() if p["user"] == user), None)
            if code is None:
                code = secrets.token_hex(3).upper()
                expires = int(time.time() + PAIRING_SECONDS)
                self.settings.pending[code] = {"user": user, "name": name, "expires": expires}
                self.settings.save()
                self.space.emit(
                    "telegram.pairing_requested",
                    {"user": user, "name": name, "code": code, "expires": expires},
                    source="outside",
                )
                self._spawn(
                    self.api.send_message(
                        int(user) if user.lstrip("-").isdigit() else user,
                        f"Pairing code {code}: the owner approves it within an hour; "
                        "until then messages are not kept.",
                    )
                )

    def _record(
        self,
        chat: str,
        chat_id: str,
        message: dict[str, Any],
        user: str,
        name: str,
        text: str,
        reply_id: str | None,
        named: bool,
        addressed: bool,
    ) -> None:
        mid = str(message["message_id"])
        thing: dict[str, Any] = {
            "id": f"msg:{chat_id}:{mid}",
            "type": "telegram.message",
            "chat": chat,
            "message_id": mid,
            "from": f"telegram:{user}",
            "name": name,
            "text": text,
            "time": now(),
        }
        if reply_id is not None:
            thing["reply_to"] = f"msg:{chat_id}:{reply_id}"
        if chat.startswith("group:"):
            thing["group_name"] = self.settings.known_groups.get(chat_id, chat_id)
        self.messages[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.messages) > (self.order.maxlen or RECENT * 10):
            self.messages.pop(next(iter(self.messages)))
        self.space.emit(
            "telegram.message",
            {
                **{k: v for k, v in thing.items() if k not in ("id", "type")},
                "message": thing["id"],
                "named": named,
                "addressed": addressed,
                "owner": user == self.settings.owner,
            },
            things=[thing["id"], chat],
            source="outside",
        )

    def _spawn(self, coro: Any) -> None:
        async def notify() -> None:
            try:
                await coro
            except Exception as error:
                self.space.emit("telegram.notification_failed", {"error": self.api.redact(str(error))},
                                source="outside")

        task = asyncio.get_running_loop().create_task(notify())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def poll_once(self) -> None:
        """Fetch one batch of updates and persist the next offset."""
        updates = await self.api.get_updates(
            offset=self.settings.offset,
            timeout=self.poll_timeout,
            allowed_updates=["message", "edited_message", "my_chat_member"],
        )
        max_uid = None
        for update in updates:
            uid = update.get("update_id")
            if isinstance(uid, int) and not isinstance(uid, bool):
                max_uid = uid if max_uid is None else max(max_uid, uid)
            self._on_update(update)
        if max_uid is not None and (self.settings.offset is None or max_uid + 1 > self.settings.offset):
            self.settings.offset = max_uid + 1
            self.settings.save()

    async def run_polling(self) -> None:
        """Authenticate via `getMe` and long-poll `getUpdates` with exponential backoff."""
        wait = 0.5
        while not self._closing:
            try:
                if self.self_id is None:
                    me = await self.api.get_me()
                    self.self_id = str(me["id"])
                    self.username = me.get("username") or None
                    self.nickname = me.get("first_name") or self.username or ""
                self._set_online(True)
                await self.poll_once()
                wait = 0.5
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.error = self.api.redact(str(error) or type(error).__name__)
                self._set_online(False)
                self.space.emit("telegram.connection_failed", {"error": self.error}, source="outside")
                if not self._closing:
                    await asyncio.sleep(wait)
                    wait = min(wait * 2, 30.0)

    async def serve(self, listen: str, ready=None) -> None:
        """Start the ASP space listener and Telegram long-polling loop."""
        listener = await self.space.listen(listen)
        task = asyncio.create_task(self.run_polling())
        if ready:
            ready(listener.address)
        try:
            await self.space.wait_closed()
        finally:
            self._closing = True
            self._set_online(False)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            for pending in list(self._background):
                pending.cancel()
            await asyncio.gather(*self._background, return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="the-harness space telegram", description="A Telegram Bot channel")
    parser.add_argument("--api-base", help="Telegram Bot API base URL (default https://api.telegram.org)")
    parser.add_argument("--config", help="the account's non-secret settings and pairings (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    parser.add_argument("--init", action="store_true", help="write --config with --identity and --dm and exit")
    parser.add_argument("--identity", help="the identity this account belongs to (with --init)")
    parser.add_argument("--dm", choices=DM_POLICIES, help="the private-chat policy")
    parser.add_argument("--poll-timeout", type=int, default=POLL_TIMEOUT, help="getUpdates long-poll seconds")
    args = parser.parse_args(argv)
    try:
        settings = Settings(Path(args.config) if args.config else None)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if args.api_base:
        try:
            settings.api_base = normalize_api_base(args.api_base)
        except ValueError as error:
            parser.error(str(error))
    elif os.environ.get("HARNESS_TELEGRAM_API_BASE"):
        try:
            settings.api_base = normalize_api_base(os.environ["HARNESS_TELEGRAM_API_BASE"])
        except ValueError as error:
            parser.error(str(error))
    if args.dm:
        settings.dm = args.dm
    if args.init:
        if not args.config:
            parser.error("--init needs --config")
        settings.identity = args.identity or settings.identity
        settings.save()
        print(json.dumps({
            "config": args.config,
            "identity": settings.identity,
            "dm": settings.dm,
            "api_base": settings.api_base,
        }))
        return 0
    token = os.environ.get("HARNESS_TELEGRAM_TOKEN", "").strip()
    if not token:
        parser.error("HARNESS_TELEGRAM_TOKEN is required")
    data = Path(args.data) if args.data else None
    if data:
        data.mkdir(parents=True, exist_ok=True)
    channel = TelegramSpace(
        token,
        settings=settings,
        api_base=settings.api_base,
        data=data,
        owner_identity=args.owner,
        poll_timeout=args.poll_timeout,
    )

    def ready(address: str) -> None:
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    try:
        asyncio.run(channel.serve(args.listen, ready))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
