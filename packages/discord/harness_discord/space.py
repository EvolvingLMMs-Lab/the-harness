"""A Discord Bot account as an Agent Space Protocol channel.

Connects to Discord Gateway WebSocket (hello/heartbeat/identify/dispatch) and
REST API v10 using `agent_space.transport.connect` and Python stdlib `urllib`.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Any

from agent_space.space import Refused, Space, SqliteStore
from agent_space.transport import connect
from agent_space.util import now

from .transport import (
    DEFAULT_API_BASE,
    DiscordAPI,
    chunk_message,
    normalize_api_base,
    normalize_gateway_url,
)

PAIRING_SECONDS = 3600
OWNER_CODE_SECONDS = 600
RECENT = 30
DEDUP_LIMIT = 4096
DM_POLICIES = ("pairing", "allowlist", "open", "off")
GROUP_MODES = ("mention", "all")
# GUILDS (1<<0) | GUILD_MESSAGES (1<<9) | DIRECT_MESSAGES (1<<12) | MESSAGE_CONTENT (1<<15)
GATEWAY_INTENTS = (1 << 0) | (1 << 9) | (1 << 12) | (1 << 15)

TEXT = {
    "type": "object",
    "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 20000}},
    "required": ["text"],
    "additionalProperties": False,
}

VOCABULARY = {
    "namespaces": {
        "discord": {"version": "0.1.0", "line": "A Discord Bot account: guild channels, threads, and DMs"},
    },
    "types": {
        "discord.account": {"line": "The Discord bot account the agent speaks as: its id, username and online state."},
        "discord.chat": {
            "line": "A guild channel/thread the account was let into, or a DM: `kind` group or private, `mode` "
                    "mention or all for a group.",
        },
        "discord.message": {
            "line": "A message in a chat: `from`, `name`, `text`, `attachments`, `addressed`, `reply_to`.",
        },
    },
    "verbs": {
        "discord.reply": {
            "line": "Reply to a message, in its channel, quoting it (chunked safely at 2,000 chars).",
            "object": "discord.message",
            "params": TEXT,
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "discord.unknown_message"}},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["discord.unknown_message", "discord.auth_failed", "discord.api_error",
                        "discord.transport", "discord.delivery_unknown"],
        },
        "discord.send": {
            "line": "Send a message to a guild channel, thread, or DM (chunked safely at 2,000 chars).",
            "object": "discord.chat",
            "params": TEXT,
            "effect": "send",
            "default": {"end": "refused", "reason": {"code": "discord.unknown_chat"}},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["discord.unknown_chat", "discord.auth_failed", "discord.api_error",
                        "discord.transport", "discord.delivery_unknown"],
        },
        "discord.react": {
            "line": "Add an emoji reaction to a message.",
            "object": "discord.message",
            "params": {"type": "object", "properties": {"emoji": {"type": "string", "minLength": 1}},
                       "required": ["emoji"], "additionalProperties": False},
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "discord.unknown_message"}},
            "stale": "allow",
            "outcomes": ["done", "refused", "failed"],
        },
        "discord.owner_code": {
            "line": "A one-time code that binds the owner's Discord account: the owner sends it in a DM "
                    "within ten minutes.",
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "discord.pair": {
            "line": "Approve a stranger's pairing request by its code.",
            "params": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "discord.unpair": {
            "line": "Revoke a person's pairing.",
            "params": {"type": "object", "properties": {"user": {"type": "string"}}, "required": ["user"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "discord.groups": {
            "line": "Guild channels and threads the bot has seen, entered or not.",
            "effect": "read",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "discord.enter_group": {
            "line": "Let the account into a guild channel or thread: mode mention or all.",
            "params": {
                "type": "object",
                "properties": {"group": {"type": "string"}, "mode": {"enum": list(GROUP_MODES)}},
                "required": ["group"],
            },
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
        "discord.leave_group": {
            "line": "Take the account out of a guild channel or thread.",
            "params": {"type": "object", "properties": {"group": {"type": "string"}}, "required": ["group"]},
            "effect": "change",
            "default": {"end": "refused"},
            "stale": "allow",
        },
    },
    "events": {
        "discord.message": {"line": "A message arrived in a chat the account is in (not its own).", "perceived": "all"},
        "discord.sent": {"line": "The account sent a message.", "perceived": "all"},
        "discord.pairing_requested": {
            "line": "A stranger asked to talk to the account: `user`, `code`, `expires`.",
            "perceived": "all",
        },
        "discord.paired": {"line": "A person was paired, or unpaired.", "perceived": "all"},
        "discord.owner_bound": {"line": "The owner's Discord account was bound.", "perceived": "all"},
        "discord.online": {"line": "The account is online, or went offline (`online`).", "perceived": "all"},
        "discord.connection_failed": {"line": "Gateway connection failed; the error is preserved.", "perceived": "all"},
        "discord.notification_failed": {"line": "Sending an owner or pairing notification failed.", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "The recent messages, one per line."}},
    "pages": {
        "discord": {
            "line": "How to talk in Discord",
            "text": "Reply to the message that named you with discord.reply(message, text), in its channel. "
                    "discord.send(chat, text) starts a message in a channel, thread, or DM. Long replies are "
                    "chunked safely at 2,000 characters without breaking fenced code blocks.",
        },
    },
}

OWNER_VERBS = [
    "discord.owner_code",
    "discord.pair",
    "discord.unpair",
    "discord.groups",
    "discord.enter_group",
    "discord.leave_group",
]
MEMBER_VERBS = ["discord.reply", "discord.send", "discord.react"]

# Account JSON keys, beside the validator and serializer. Credentials belong only in
# HARNESS_DISCORD_TOKEN and are never written to the account JSON file.
CONFIG = {
    "identity": "The agent identity this account belongs to.",
    "dm": "Stranger policy: pairing, allowlist, open or off (default pairing).",
    "api_base": "Discord REST API base URL (default https://discord.com/api/v10).",
    "gateway_url": "Optional Gateway WebSocket override URL.",
    "groups": "Allowed guild channel/thread IDs mapped to mention or all.",
    "known_groups": "Discovered guild channel/thread IDs mapped to display names.",
    "owner": "The bound owner's Discord user ID, or null.",
    "paired": "Discord user IDs allowed to send direct messages.",
    "pending": "Pairing codes mapped to user, name and expiry in Unix seconds.",
    "owner_codes": "One-time owner binding codes mapped to Unix expiry seconds.",
}


class Settings:
    """Non-secret account fields and channel policy state."""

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
        self.gateway_url = normalize_gateway_url(data.get("gateway_url"))
        self.groups: dict[str, str] = {str(k): v for k, v in (data.get("groups") or {}).items()}
        if any(not isinstance(k, str) or v not in GROUP_MODES for k, v in self.groups.items()):
            raise ValueError("groups maps channel IDs to mention or all")
        self.known_groups: dict[str, str] = {str(k): str(v) for k, v in (data.get("known_groups") or {}).items()}
        owner = data.get("owner")
        self.owner: str | None = str(owner) if owner not in (None, "") else None
        self.paired: list[str] = [str(u) for u in (data.get("paired") or [])]
        self.pending: dict[str, dict[str, Any]] = dict(data.get("pending") or {})
        self.owner_codes: dict[str, float] = dict(data.get("owner_codes") or {})

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {key: getattr(self, key) for key in CONFIG}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def prune(self) -> None:
        t = time.time()
        self.pending = {c: p for c, p in self.pending.items() if p["expires"] > t}
        self.owner_codes = {c: e for c, e in self.owner_codes.items() if e > t}


def _attachment_meta(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        out.append({
            "id": str(item.get("id") or ""),
            "filename": str(item.get("filename") or ""),
            "size": int(item.get("size") or 0),
            "content_type": item.get("content_type"),
            "url": item.get("url"),
        })
    return out


class DiscordSpace:
    """Discord Bot account, Gateway WebSocket client, policy gate, and ASP verbs/events."""

    def __init__(
        self,
        token: str,
        *,
        settings: Settings,
        api_base: str = DEFAULT_API_BASE,
        gateway_url: str = "",
        data: Path | None = None,
        owner_identity: str | None = None,
        api: DiscordAPI | None = None,
    ):
        self.token = token.strip()
        self.settings = settings
        self.gateway_url = normalize_gateway_url(gateway_url or settings.gateway_url)
        self.owner_identity = owner_identity
        self.api = api if api is not None else DiscordAPI(self.token, api_base)
        self.conn = None
        self.online = False
        self.self_id: str | None = None
        self.username: str | None = None
        self.error: str | None = None
        self.sent_ids: deque[str] = deque(maxlen=500)
        self.sent_count: dict[str, int] = {}
        self.messages: dict[str, dict[str, Any]] = {}
        self.order: deque[str] = deque(maxlen=RECENT * 10)
        self._dm_channels: dict[str, str] = {}
        self._seen_order: deque[str] = deque()
        self._seen: set[str] = set()
        self._private: set[str] = set()
        self._background: set[asyncio.Task[Any]] = set()
        self._seq: int | None = None
        self._heartbeat_task: asyncio.Task[Any] | None = None
        self._closing = False

        store = SqliteStore(str(data / "record.db")) if data else None
        profile: dict[str, Any] = {
            "role": "member",
            "owner": "owner",
            "forbidden": {"verb": "discord.owner_code", "role": "member"},
        }
        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The account's owner, through the host: every verb.",
                                  "verbs": ["*"], "consent": True},
                        "member": {"line": "The agent in the chats: reply, send, and react.", "verbs": MEMBER_VERBS},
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
            "discord.reply": self._reply,
            "discord.send": self._send,
            "discord.react": self._react,
            "discord.owner_code": self._owner_code,
            "discord.pair": self._pair,
            "discord.unpair": self._unpair,
            "discord.groups": self._groups,
            "discord.enter_group": self._enter_group,
            "discord.leave_group": self._leave_group,
        })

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
                "type": "discord.chat",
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
                "type": "discord.chat",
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
            "type": "discord.account",
            "user": self.self_id,
            "username": self.username,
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
            raise Refused("discord.unknown_message", f"no message {ctx.object} in the chats it is in")
        return await self._deliver(
            ctx,
            message["chat"],
            ctx.args["text"],
            channel_id=message["channel_id"],
            reply_to_id=message["message_id"],
        )

    async def _send(self, ctx: Any) -> dict[str, Any]:
        chat = ctx.object or ""
        if not self._allowed(chat):
            raise Refused("discord.unknown_chat", f"{chat} is not a chat the account is in")
        return await self._deliver(ctx, chat, ctx.args["text"])

    async def _react(self, ctx: Any) -> dict[str, Any]:
        message = self.messages.get(ctx.object or "")
        if message is None or not self._allowed(message["chat"]):
            raise Refused("discord.unknown_message", f"no message {ctx.object} in the chats it is in")
        await self.api.add_reaction(message["channel_id"], message["message_id"], ctx.args["emoji"])
        return {"result": {"message_id": message["message_id"], "emoji": ctx.args["emoji"]}}

    async def _deliver(
        self,
        ctx: Any,
        chat: str,
        text: str,
        *,
        channel_id: str | None = None,
        reply_to_id: str | None = None,
    ) -> dict[str, Any]:
        kind, _, target = chat.partition(":")
        if channel_id is None:
            if kind == "group":
                channel_id = target
            else:
                channel_id = self._dm_channels.get(target)
                if not channel_id:
                    channel_id = await self.api.create_dm(target)
                    self._dm_channels[target] = channel_id

        chunks = chunk_message(text)
        sent_ids: list[str] = []
        for idx, chunk in enumerate(chunks):
            receipt = await self.api.send_message(
                channel_id,
                chunk,
                reply_to_message_id=reply_to_id if idx == 0 else None,
            )
            mid = str(receipt["id"])
            sent_ids.append(mid)
            self.sent_ids.append(mid)
        self.sent_count[chat] = self.sent_count.get(chat, 0) + len(sent_ids)
        ctx.emit(
            "discord.sent",
            {"chat": chat, "message_id": sent_ids[-1], "message_ids": sent_ids, "text": text},
            things=[chat],
        )
        return {"result": {"message_id": sent_ids[-1], "message_ids": sent_ids, "chat": chat}}

    def _owner_code(self, ctx: Any) -> dict[str, Any]:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self.settings.prune()
        self.settings.owner_codes = {code: time.time() + OWNER_CODE_SECONDS}
        self.settings.save()
        return {
            "result": {
                "code": code,
                "expires": int(self.settings.owner_codes[code]),
                "how": "send this code to the bot in a Discord direct message",
            },
        }

    def _pair(self, ctx: Any) -> dict[str, Any]:
        self.settings.prune()
        request = self.settings.pending.pop(ctx.args["code"].strip().upper(), None)
        if request is None:
            raise Refused("discord.no_request", "no pairing request has that code (it may have expired)")
        if request["user"] not in self.settings.paired:
            self.settings.paired.append(request["user"])
        self.settings.save()
        ctx.emit("discord.paired", {"user": request["user"], "paired": True}, things=[f"private:{request['user']}"])
        return {"result": {"user": request["user"]}}

    def _unpair(self, ctx: Any) -> dict[str, Any]:
        user = str(ctx.args["user"])
        if user not in self.settings.paired:
            raise Refused("discord.not_paired", f"{user} is not paired")
        self.settings.paired.remove(user)
        self.settings.save()
        ctx.emit("discord.paired", {"user": user, "paired": False})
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
            raise Refused("discord.group_mode", "group mode is mention or all")
        self.settings.groups[group] = mode
        self.settings.save()
        return {"result": {"group": group, "mode": mode}}

    def _leave_group(self, ctx: Any) -> dict[str, Any]:
        group = str(ctx.args["group"])
        if self.settings.groups.pop(group, None) is None:
            raise Refused("discord.not_entered", "the account is not in that channel/thread here")
        self.settings.save()
        return {"result": {"group": group}}

    # -- Gateway WebSocket ------------------------------------------------------------------

    def _set_online(self, online: bool) -> None:
        if online:
            self.error = None
        if online != self.online:
            self.online = online
            self.space.emit(
                "discord.online",
                {"online": online, "user": self.self_id, "username": self.username},
                things=["account"],
                source="outside",
            )

    def _remember_channel(self, channel: dict[str, Any], guild_name: str | None = None) -> None:
        cid = channel.get("id")
        if not cid:
            return
        ctype = channel.get("type")
        # 0: GUILD_TEXT, 5: GUILD_ANNOUNCEMENT, 10/11/12: threads
        if ctype not in (0, 5, 10, 11, 12, None):
            return
        name = str(channel.get("name") or cid)
        label = f"{guild_name} / #{name}" if guild_name else f"#{name}"
        if self.settings.known_groups.get(str(cid)) != label:
            self.settings.known_groups[str(cid)] = label
            self.settings.save()

    async def run_gateway(self) -> None:
        """Connect to Discord Gateway, heartbeat, identify, and reconnect with backoff."""
        wait = 0.5
        while not self._closing:
            try:
                url = self.gateway_url or await self.api.get_gateway_bot()
                sep = "&" if "?" in url else "?"
                address = f"{url}{sep}v=10&encoding=json"
                conn = await connect(address)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.error = self.api.redact(str(error) or type(error).__name__)
                self._set_online(False)
                self.space.emit("discord.connection_failed", {"error": self.error}, source="outside")
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30.0)
                continue

            wait = 0.5
            self.conn = conn
            closed = asyncio.get_running_loop().create_future()
            conn.on_message = lambda text: self._on_gateway_frame(conn, closed, text)
            conn.on_close = lambda: closed.done() or closed.set_result(None)
            try:
                await closed
            finally:
                if self._heartbeat_task is not None:
                    self._heartbeat_task.cancel()
                    await asyncio.gather(self._heartbeat_task, return_exceptions=True)
                    self._heartbeat_task = None
                self.conn = None
                self._set_online(False)

    def _on_gateway_frame(self, conn: Any, closed: asyncio.Future[Any], text: str) -> None:
        try:
            frame = json.loads(text)
        except ValueError:
            return
        if not isinstance(frame, dict):
            return
        if frame.get("s") is not None:
            self._seq = frame["s"]
        op = frame.get("op")
        data = frame.get("d")
        if op == 10 and isinstance(data, dict):
            interval = max(float(data.get("heartbeat_interval") or 41250) / 1000.0, 0.05)
            if self._heartbeat_task is not None:
                self._heartbeat_task.cancel()
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(conn, interval))
            conn.send({
                "op": 2,
                "d": {
                    "token": self.token,
                    "intents": GATEWAY_INTENTS,
                    "properties": {"os": sys.platform, "browser": "the-harness", "device": "the-harness"},
                },
            })
        elif op == 1:
            conn.send({"op": 1, "d": self._seq})
        elif op in (7, 9):
            if not closed.done():
                closed.set_result(None)
            conn.close()
        elif op == 0:
            self._on_dispatch(frame.get("t"), data)

    async def _heartbeat_loop(self, conn: Any, interval: float) -> None:
        try:
            while not self._closing and not conn.closed:
                await asyncio.sleep(interval)
                if conn.closed:
                    break
                conn.send({"op": 1, "d": self._seq})
        except asyncio.CancelledError:
            return

    def _on_dispatch(self, event_type: str | None, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if event_type == "READY":
            user = data.get("user") or {}
            if user.get("id"):
                self.self_id = str(user["id"])
                self.username = user.get("username") or self.self_id
                self._set_online(True)
            return
        if event_type == "GUILD_CREATE":
            gname = data.get("name")
            for ch in data.get("channels") or ():
                if isinstance(ch, dict):
                    self._remember_channel(ch, gname)
            for th in data.get("threads") or ():
                if isinstance(th, dict):
                    self._remember_channel(th, gname)
            return
        if event_type in ("CHANNEL_CREATE", "THREAD_CREATE"):
            self._remember_channel(data)
            return
        if event_type == "MESSAGE_CREATE":
            self._on_message(data)

    def _on_message(self, msg: dict[str, Any]) -> None:
        author = msg.get("author")
        if not isinstance(author, dict) or not author.get("id"):
            return
        user = str(author["id"])
        if author.get("bot") or (self.self_id and user == self.self_id):
            return
        mid = str(msg.get("id") or "")
        channel_id = str(msg.get("channel_id") or "")
        if not mid or not channel_id:
            return
        if mid in self._seen:
            return
        self._seen.add(mid)
        self._seen_order.append(mid)
        while len(self._seen_order) > DEDUP_LIMIT:
            self._seen.discard(self._seen_order.popleft())

        text = str(msg.get("content") or "").strip()
        attachments = _attachment_meta(msg.get("attachments"))
        if not text and not attachments:
            return
        name = str(author.get("global_name") or author.get("username") or user)
        guild_id = msg.get("guild_id")

        ref_msg = msg.get("referenced_message")
        reply_id = str(ref_msg["id"]) if isinstance(ref_msg, dict) and ref_msg.get("id") else None
        reply_to_bot = False
        if isinstance(ref_msg, dict):
            ref_author = (ref_msg.get("author") or {}).get("id")
            reply_to_bot = (
                (self.self_id is not None and ref_author is not None and str(ref_author) == self.self_id)
                or (reply_id is not None and reply_id in self.sent_ids)
            )

        mentions = [m for m in (msg.get("mentions") or ()) if isinstance(m, dict)]
        mentioned = bool(self.self_id) and (
            any(str(m.get("id")) == self.self_id for m in mentions)
            or f"<@{self.self_id}>" in text
            or f"<@!{self.self_id}>" in text
        )
        named = mentioned or reply_to_bot

        if guild_id is not None:
            mode = self.settings.groups.get(channel_id)
            if mode is not None:
                self._record(f"group:{channel_id}", channel_id, mid, user, name, text, attachments,
                             reply_id, named, named or mode == "all")
            return

        # Direct message
        self._dm_channels[user] = channel_id
        self.settings.prune()
        if text in self.settings.owner_codes:
            self.settings.owner_codes.clear()
            self.settings.owner = user
            self.settings.pending = {c: p for c, p in self.settings.pending.items() if p["user"] != user}
            self.settings.save()
            self.space.emit("discord.owner_bound", {"user": user}, things=["account"], source="outside")
            self._spawn(self.api.send_message(channel_id, "You are bound as the owner."))
            return

        if user == self.settings.owner or user in self.settings.paired or self.settings.dm == "open":
            self._private.add(user)
            self._record(f"private:{user}", channel_id, mid, user, name, text, attachments, reply_id, named, True)
            return

        if self.settings.dm == "pairing":
            code = next((c for c, p in self.settings.pending.items() if p["user"] == user), None)
            if code is None:
                code = secrets.token_hex(3).upper()
                expires = int(time.time() + PAIRING_SECONDS)
                self.settings.pending[code] = {"user": user, "name": name, "expires": expires}
                self.settings.save()
                self.space.emit(
                    "discord.pairing_requested",
                    {"user": user, "name": name, "code": code, "expires": expires},
                    source="outside",
                )
                self._spawn(
                    self.api.send_message(
                        channel_id,
                        f"Pairing code {code}: the owner approves it within an hour; "
                        "until then messages are not kept.",
                    )
                )

    def _record(
        self,
        chat: str,
        channel_id: str,
        mid: str,
        user: str,
        name: str,
        text: str,
        attachments: list[dict[str, Any]],
        reply_id: str | None,
        named: bool,
        addressed: bool,
    ) -> None:
        thing: dict[str, Any] = {
            "id": f"msg:{mid}",
            "type": "discord.message",
            "chat": chat,
            "channel_id": channel_id,
            "message_id": mid,
            "from": f"discord:{user}",
            "name": name,
            "text": text,
            "attachments": attachments,
            "time": now(),
        }
        if reply_id is not None:
            thing["reply_to"] = f"msg:{reply_id}"
        if chat.startswith("group:"):
            thing["group_name"] = self.settings.known_groups.get(channel_id, channel_id)
        self.messages[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.messages) > (self.order.maxlen or RECENT * 10):
            self.messages.pop(next(iter(self.messages)))
        self.space.emit(
            "discord.message",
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
                self.space.emit("discord.notification_failed", {"error": self.api.redact(str(error))},
                                source="outside")

        task = asyncio.get_running_loop().create_task(notify())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def serve(self, listen: str, ready=None) -> None:
        """Start the ASP space listener and Discord Gateway loop."""
        listener = await self.space.listen(listen)
        task = asyncio.create_task(self.run_gateway())
        if ready:
            ready(listener.address)
        try:
            await self.space.wait_closed()
        finally:
            self._closing = True
            self._set_online(False)
            task.cancel()
            if self.conn is not None:
                self.conn.close()
            await asyncio.gather(task, return_exceptions=True)
            for pending in list(self._background):
                pending.cancel()
            await asyncio.gather(*self._background, return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="the-harness space discord", description="A Discord Bot channel")
    parser.add_argument("--api-base", help="Discord REST API base URL (default https://discord.com/api/v10)")
    parser.add_argument("--gateway-url", help="Optional Gateway WebSocket override URL")
    parser.add_argument("--config", help="the account's non-secret settings and pairings (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    parser.add_argument("--init", action="store_true", help="write --config with --identity and --dm and exit")
    parser.add_argument("--identity", help="the identity this account belongs to (with --init)")
    parser.add_argument("--dm", choices=DM_POLICIES, help="the private-chat policy")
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
    if args.gateway_url is not None:
        try:
            settings.gateway_url = normalize_gateway_url(args.gateway_url)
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
            "gateway_url": settings.gateway_url,
        }))
        return 0
    token = os.environ.get("HARNESS_DISCORD_TOKEN", "").strip()
    if not token:
        parser.error("HARNESS_DISCORD_TOKEN is required")
    data = Path(args.data) if args.data else None
    if data:
        data.mkdir(parents=True, exist_ok=True)
    channel = DiscordSpace(
        token,
        settings=settings,
        api_base=settings.api_base,
        gateway_url=settings.gateway_url,
        data=data,
        owner_identity=args.owner,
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
