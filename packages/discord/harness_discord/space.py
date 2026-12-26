"""A Discord Bot account as an Agent Space Protocol channel.

Connects to Discord Gateway WebSocket (hello/heartbeat/identify/dispatch) and
REST API v10 using `agent_space.transport.connect` and Python stdlib `urllib`.

Every message of a person that reaches the bot is handed on, with the server and the channel it is in, and to every chat it is
asked to it sends: who comes in and who is written to is decided by the agent's App.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import sys
from typing import Any

from agent_space.space import Refused, Space, SqliteStore
from agent_space.transport import connect
from agent_space.util import now
from harness.sdk import space_media as media

from .transport import (
    DEFAULT_API_BASE,
    DiscordAPI,
    chunk_message,
    normalize_api_base,
    normalize_gateway_url,
)

RECENT = 30
DEDUP_LIMIT = 4096
# GUILDS (1<<0) | GUILD_MESSAGES (1<<9) | DIRECT_MESSAGES (1<<12) | MESSAGE_CONTENT (1<<15)
GATEWAY_INTENTS = (1 << 0) | (1 << 9) | (1 << 12) | (1 << 15)

TEXT = media.message(20000)

VOCABULARY = {
    "namespaces": {
        "discord": {"version": "0.1.0", "line": "A Discord Bot account: guild channels, threads, and DMs"},
    },
    "types": {
        "discord.account": {"line": "The Discord bot account the agent speaks as: its id, username and online state."},
        "discord.chat": {
            "line": "A guild channel or thread, or a DM, in which the account got or sent a message: `kind` group or private.",
        },
        "discord.message": {
            "line": "A message in a chat: `from`, `name`, `text`, `addressed`, `reply_to`.",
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
        "discord.groups": {
            "line": "Guild channels and threads the bot has seen.",
            "effect": "read",
            "default": {"end": "done"},
            "stale": "allow",
        },
    },
    "events": {
        "discord.message": {"line": "A message arrived in a chat the account is in (not its own).", "perceived": "all"},
        "discord.sent": {"line": "The account sent a message.", "perceived": "all"},
        "discord.online": {"line": "The account is online, or went offline (`online`).", "perceived": "all"},
        "discord.connection_failed": {"line": "Gateway connection failed; the error is preserved.", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "The recent messages, one per line."}},
    "pages": {
        "discord": {
            "line": "How to talk in Discord",
            "text": "Reply to a message with discord.reply(message, text), in its channel. "
                    "discord.send(chat, text) starts a message in a channel, thread, or DM. Long replies are "
                    "chunked safely at 2,000 characters without breaking fenced code blocks.",
        },
    },
}

MEMBER_VERBS = ["discord.groups", "discord.reply", "discord.send", "discord.react"]

# Account JSON keys, beside the validator and serializer. Credentials belong only in
# HARNESS_DISCORD_TOKEN and are never written to the account JSON file.
CONFIG = {
    "identity": "The agent identity this account belongs to.",
    "api_base": "Discord REST API base URL (default https://discord.com/api/v10).",
    "gateway_url": "Optional Gateway WebSocket override URL.",
    "known_groups": "Discovered guild channel/thread IDs mapped to display names.",
}


class Settings:
    """Non-secret account fields and channel policy state."""

    def __init__(self, path: Path | None):
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
        if not isinstance(data, dict):
            raise ValueError("the account configuration must be a JSON object")
        self.identity = data.get("identity")
        self.api_base = normalize_api_base(data.get("api_base"))
        self.gateway_url = normalize_gateway_url(data.get("gateway_url"))
        self.known_groups: dict[str, str] = {str(k): str(v) for k, v in (data.get("known_groups") or {}).items()}

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = media.merged(self.path, {key: getattr(self, key) for key in CONFIG})
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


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
    """Discord Bot account, Gateway WebSocket client, and ASP verbs/events."""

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
        self._chat_names: dict[str, str] = {}
        self._servers: dict[str, dict[str, str]] = {}  # by channel or thread: the server and the channel's own name
        self._login_refused = False
        self._coming = media.InOrder()
        self._seq: int | None = None
        self._heartbeat_task: asyncio.Task[Any] | None = None
        self._closing = False

        store = SqliteStore(str(data / "record.db")) if data else None
        profile: dict[str, Any] = {
            "role": "member",
            "owner": "owner",
        }
        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The host that has the account: every verb.",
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
            "discord.groups": self._groups,
        })

    def _admit(self, request: dict[str, Any]) -> str:
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the identity this account belongs to may take the owner role")
        return request["role"]

    def _chats(self) -> list[dict[str, Any]]:
        return [{"id": chat, "type": "discord.chat", "kind": chat.partition(":")[0], "name": name, "sent": self.sent_count.get(chat, 0)}
                for chat, name in sorted(self._chat_names.items())]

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
        if self._login_refused:
            account["login"] = False
        recent = [
            self.messages[m]
            for m in list(self.order)[-RECENT:]
            if m in self.messages
        ]
        out: dict[str, Any] = {"structure": {"things": [account, *self._chats(), *recent]},
                               "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [f"[{m['chat']}] {m['name']}: {m['text']}" for m in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    async def _reply(self, ctx: Any) -> dict[str, Any]:
        message = self.messages.get(ctx.object or "")
        if message is None:
            raise Refused("discord.unknown_message", f"it is not known any more in which channel {ctx.object} is")
        return await self._deliver(
            ctx,
            message["chat"],
            channel_id=message["channel_id"],
            reply_to_id=message["message_id"],
        )

    async def _send(self, ctx: Any) -> dict[str, Any]:
        chat = ctx.object or ""
        kind, _, target = chat.partition(":")
        if kind not in ("group", "private") or not target:
            raise Refused("discord.unknown_chat", f"{chat} is not a chat")
        return await self._deliver(ctx, chat)

    async def _react(self, ctx: Any) -> dict[str, Any]:
        message = self.messages.get(ctx.object or "")
        if message is None:
            raise Refused("discord.unknown_message", f"it is not known any more in which channel {ctx.object} is")
        await self.api.add_reaction(message["channel_id"], message["message_id"], ctx.args["emoji"])
        return {"result": {"message_id": message["message_id"], "emoji": ctx.args["emoji"]}}

    async def _deliver(
        self,
        ctx: Any,
        chat: str,
        *,
        channel_id: str | None = None,
        reply_to_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            given = media.parts(ctx.args)
        except ValueError as error:
            raise Refused("discord.nothing", str(error)) from None
        kind, _, target = chat.partition(":")
        if channel_id is None:
            if kind == "group":
                channel_id = target
            else:
                channel_id = self._dm_channels.get(target)
                if not channel_id:
                    channel_id = await self.api.create_dm(target)
                    self._dm_channels[target] = channel_id

        # A text that is too long for one message is several.
        given = [part for one in given for part in (chunk_message(one) if isinstance(one, str) else [one])]
        receipts = await media.deliver(
            given, lambda text, first: self.api.send_message(channel_id, text, reply_to_message_id=reply_to_id if first else None),
            lambda file, first: self.api.send_file(channel_id, file, reply_to_message_id=reply_to_id if first else None))
        sent_ids = [str(receipt["id"]) for receipt in receipts]
        self.sent_ids.extend(sent_ids)
        for one in sent_ids:
            self._known({"id": f"msg:{one}", "type": "discord.message", "chat": chat, "channel_id": channel_id, "message_id": one, "name": self.username or "", "text": ctx.args["text"]})
        self.sent_count[chat] = self.sent_count.get(chat, 0) + len(sent_ids)
        self._chat_names.setdefault(chat, target)
        ctx.emit(
            "discord.sent",
            {"chat": chat, "message_id": sent_ids[-1], "message_ids": sent_ids, "text": ctx.args["text"]},
            things=[chat],
        )
        return {"result": {"message": f"msg:{sent_ids[0]}", "message_id": sent_ids[-1], "message_ids": sent_ids, "chat": chat}}

    def _groups(self, ctx: Any) -> dict[str, Any]:
        return {"result": {"groups": [{"group": group, "name": name} for group, name in sorted(self.settings.known_groups.items())]}}

    # -- Gateway WebSocket ------------------------------------------------------------------

    def _set_online(self, online: bool) -> None:
        if online:
            self.error = None
        if online != self.online:
            self.online = online
            self.space.emit(
                "discord.online",
                {"online": online, "user": self.self_id, "username": self.username, **({"reason": self.error} if self.error else {})},
                things=["account"],
                source="outside",
            )

    def _refused(self, reason: str) -> None:
        """Discord does not let the bot in: that is no cut."""
        self.error = reason
        if not self._login_refused:
            self._login_refused = True
            self.online = False
            self.space.emit("discord.online", {"online": False, "login": False, "reason": reason}, things=["account"], source="outside")

    def _remember_channel(self, channel: dict[str, Any], guild_name: str | None = None, guild_id: str | None = None) -> None:
        cid = channel.get("id")
        if not cid:
            return
        ctype = channel.get("type")
        # 0: GUILD_TEXT, 5: GUILD_ANNOUNCEMENT, 10/11/12: threads
        if ctype not in (0, 5, 10, 11, 12, None):
            return
        name = str(channel.get("name") or cid)
        guild_id = guild_id or channel.get("guild_id")
        guild_name = guild_name or next((one["name"] for one in self._servers.values() if one["server"] == str(guild_id)), None)
        if guild_id:
            self._servers[str(cid)] = {"server": str(guild_id), "name": str(guild_name or guild_id), "channel": f"#{name}"}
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
                if (getattr(error, "data", None) or {}).get("code") == 401 or "401" in self.error[:40]:
                    self._refused(self.error)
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
                self._login_refused = False
                self._set_online(True)
            return
        if event_type == "GUILD_CREATE":
            gname = data.get("name")
            for ch in data.get("channels") or ():
                if isinstance(ch, dict):
                    self._remember_channel(ch, gname, data.get("id"))
            for th in data.get("threads") or ():
                if isinstance(th, dict):
                    self._remember_channel(th, gname, data.get("id"))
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
            where, known = f"group:{channel_id}", self._servers.get(channel_id) or {}
            layers = [{"kind": "server", "id": str(guild_id), "name": known.get("name") or str(guild_id)},
                      {"kind": "chat", "id": where, "name": known.get("channel") or self.settings.known_groups.get(channel_id, channel_id)}]
        else:
            where, layers = f"private:{user}", [{"kind": "chat", "id": f"private:{user}", "name": name}]
            self._dm_channels[user] = channel_id
        self._chat_names[where] = layers[-1]["name"]
        thing: dict[str, Any] = {
            "id": f"msg:{mid}",
            "type": "discord.message",
            "chat": where,
            "channel_id": channel_id,
            "message_id": mid,
            "from": f"discord:{user}",
            "name": name,
            "text": text,
            "time": now(),
            **({"reply_to": f"msg:{reply_id}"} if reply_id is not None else {}),
            **({"group_name": self.settings.known_groups.get(channel_id, channel_id)} if guild_id is not None else {}),
        }
        self._known(thing)
        self._coming.tell(lambda blocks: self.space.emit(
            "discord.message",
            {**{k: v for k, v in thing.items() if k not in ("id", "type")}, **media.in_blocks(text, blocks), "in": layers, "message": thing["id"],
             "named": named, "addressed": named or guild_id is None},
            things=[thing["id"], where],
            source="outside",
        ), [media.Coming(one["filename"] or "file", one["content_type"] or "application/octet-stream", lambda url=one["url"]: media.fetch(url), one["size"]) for one in attachments if one["url"]])

    def _known(self, thing: dict[str, Any]) -> None:
        self.messages[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.messages) > (self.order.maxlen or RECENT * 10):
            self.messages.pop(next(iter(self.messages)))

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
            self._coming.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="the-harness space discord", description="A Discord Bot channel")
    parser.add_argument("--api-base", help="Discord REST API base URL (default https://discord.com/api/v10)")
    parser.add_argument("--gateway-url", help="Optional Gateway WebSocket override URL")
    parser.add_argument("--config", help="the account's non-secret settings (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    parser.add_argument("--init", action="store_true", help="write --config with --identity and exit")
    parser.add_argument("--identity", help="the identity this account belongs to (with --init)")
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
    if args.init:
        if not args.config:
            parser.error("--init needs --config")
        settings.identity = args.identity or settings.identity
        settings.save()
        print(json.dumps({
            "config": args.config,
            "identity": settings.identity,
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
