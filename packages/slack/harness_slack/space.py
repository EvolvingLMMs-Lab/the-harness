"""One Slack installation, owned by one ASP identity, on a single asyncio loop.

Every message of a person that reaches the bot is handed on, with whether it is `addressed` to it: a direct message, a mention, or an
answer in a thread it is in. Who comes in is decided by the agent's App."""

import argparse
import asyncio
from collections import deque
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

from agent_space.space import Failed, Refused, Space, SqliteStore, Uncertain
from harness.sdk import space_media as media

from .transport import SlackAPI, SlackError

RECENT = 256
TEXT = media.message(4000)
REACTION = {"type": "object", "properties": {"emoji": {"type": "string", "minLength": 1, "maxLength": 100}},
            "required": ["emoji"], "additionalProperties": False}
HISTORY = {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 15}},
           "additionalProperties": False}
VOCABULARY = {
    "namespaces": {"slack": {"version": "0.1.0", "line": "One Slack bot installation"}},
    "types": {
        "slack.account": {"line": "The bot user and connection status."},
        "slack.chat": {"line": "A channel or direct conversation in which something was said."},
        "slack.message": {"line": "An incoming message."},
    },
    "verbs": {
        verb: {
            "line": line, "object": target, "params": params, "effect": effect, "stale": "allow",
            "default": {"end": "refused", "reason": {"code": "slack.unavailable"}},
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["slack.unavailable", "slack.api_error", "slack.delivery_unknown"],
        }
        for verb, line, target, params, effect in (
            ("slack.send", "Post a message in this chat.", "slack.chat", TEXT, "send"),
            ("slack.reply", "Reply in the original thread or DM.", "slack.message", TEXT, "send"),
            ("slack.react", "Add an emoji by name, without colons.", "slack.message", REACTION, "send"),
            ("slack.read_history", "Read recent channel or DM messages.", "slack.chat", HISTORY, "read"),
        )
    },
    "forms": {"text": {"media": "text/plain", "line": "Available Slack chat IDs."}},
    "events": {
        "slack.online": {"line": "The Socket Mode connection changed."},
        "slack.message": {"line": "A message of a person; `addressed` if it is a DM, a mention or an answer in a thread the bot is in."},
        "slack.changed": {"line": "A message that was handed on was edited or deleted (`change`: edited, withdrawn)."},
        "slack.sent": {"line": "Slack confirmed a message."},
        "slack.reacted": {"line": "Slack confirmed a reaction."},
    },
}


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


class SlackChannel:
    def __init__(self, api, team, bot, owner, data):
        if not owner:
            raise ValueError("Specify the owning ASP identity")
        self.api, self.team, self.bot, self.owner = api, team, bot, owner
        self.joined = asyncio.Event()
        self.online = False
        self.login_refused = None
        self.coming = media.InOrder()
        self.chats = {}
        self.recent = deque(maxlen=RECENT)
        self.threads = deque(maxlen=RECENT)
        # Never expose another identity's record.
        scope = json.dumps([team, bot, owner])
        store = SqliteStore(data / (sha256(scope.encode()).hexdigest() + ".db"))
        if not store.get_meta("space_id"):
            store.set_meta("space_id", "slack:" + uuid4().hex)
        self.space = Space(
            id=store.get_meta("space_id"),
            capabilities={
                "state": "external", "lifetime": "lasting", "forms": ["text"],
                "participants": {
                    "roles": {"owner": {"line": "The identity that owns this account.",
                                        "verbs": list(VOCABULARY["verbs"]), "consent": True}},
                    "default_role": "owner", "outside": True,
                },
            },
            vocabulary=VOCABULARY, store=store, keep_seconds=90 * 86400,
        )
        self.space.handlers.admit = self.admit
        self.space.handlers.observe = self.observe
        self.space.handlers.verbs.update({
            "slack.send": self.send, "slack.reply": self.reply,
            "slack.react": self.react, "slack.read_history": self.history,
        })
        for entry in store.read(start=max(1, store.head() - RECENT * 4)):
            if entry["type"] in ("slack.message", "slack.sent") and entry["data"].get("ts"):
                self.remember(entry["type"], entry["data"])

    def admit(self, request):
        if request.get("participant") != self.owner:
            raise Refused("forbidden", "Only the identity that owns this Slack account may join")
        self.joined.set()
        return "owner"

    def observe(self, ctx):
        account = {"id": "account", "type": "slack.account", "team": self.team,
                   "user": self.bot, "account": f"{self.team}/{self.bot}", "online": self.online}
        # Text is delivered on its own chat's event or via a chat-scoped read.
        result = {"structure": {"things": [
            account, *({"id": chat, "type": "slack.chat"} for chat in sorted(self.chats)),
            *({"id": m["message"], "type": "slack.message", "chat": m["chat"]} for m in self.recent),
        ]}}
        if "text" in ctx.forms:
            result["forms"] = {"text": {"media": "text/plain", "data": "\n".join(sorted(self.chats))}}
        return result

    def remember(self, kind, data):
        if kind == "slack.message":
            self.recent.append({name: value for name, value in data.items() if name != "blocks"})  # its text can change here, and not in the record
            self.chats[data["chat"]] = data["channel"]
        if data.get("kind") != "channel":  # one that the bot is in
            self.threads.append((data["channel"], data.get("thread_ts") or data["ts"]))

    def changed(self, event):
        """A message was edited or deleted. Slack also says that a message changed when it only shows it otherwise, as
        with the preview of a link; and it tells of messages that were not for this account. Only a recent
        one that was handed on, and that has another text now, is told."""
        now = event.get("message") if event["subtype"] == "message_changed" else None
        now = now if isinstance(now, dict) else {}
        # A deleted message that has replies stays in its thread as a tombstone.
        withdrawn = event["subtype"] == "message_deleted" or now.get("subtype") == "tombstone"
        message = f"slack:{event.get('channel')}:{event.get('deleted_ts') if event['subtype'] == 'message_deleted' else now.get('ts')}"
        known = next((m for m in self.recent if m["message"] == message), None)
        text = now.get("text")
        if known is None or known.get("withdrawn") or not withdrawn and (not isinstance(text, str) or text == known["text"]):
            return
        change = {"change": "withdrawn"} if withdrawn else {"change": "edited", "text": text, "from": known["from"]}
        self.coming.tell(lambda _files: self.space.emit("slack.changed", {"chat": known["chat"], "message": message} | change,
                                                        things=[known["chat"], message], source="outside"))
        known.update({"withdrawn": True} if withdrawn else {"text": text})

    def receive(self, payload):
        if (not isinstance(payload, dict) or payload.get("type") != "event_callback"
                or payload.get("team_id") != self.team):
            return
        auth = payload.get("authorizations")
        if not isinstance(auth, list) or not any(
            isinstance(a, dict) and a.get("is_bot") is True and a.get("user_id") == self.bot
            and a.get("team_id") == self.team for a in auth
        ):
            return
        event = payload.get("event")
        if isinstance(event, dict) and event.get("type") == "message" and event.get("subtype") in ("message_changed", "message_deleted"):
            return self.changed(event)
        if (not isinstance(event, dict) or event.get("type") not in ("message", "app_mention")
                or event.get("bot_id") or event.get("subtype") not in (None, "file_share") or event.get("hidden")):
            return
        user, channel, text = event.get("user"), event.get("channel"), event.get("text")
        ts, root = event.get("ts"), event.get("thread_ts")
        files = [one for one in event.get("files") or () if isinstance(one, dict) and one.get("url_private")]
        if (not matches(r"[UW][A-Z0-9]+", user) or user == self.bot or not matches(r"[CGD][A-Z0-9]+", channel)
                or not matches(r"[0-9]+\.[0-9]+", ts) or (root is not None and not matches(r"[0-9]+\.[0-9]+", root))
                or not isinstance(text, str) or not (text.strip() or files)):
            return
        if channel.startswith("D"):
            if event.get("channel_type") != "im" or event["type"] != "message":
                return
            # The declaration of the channel says that a private chat is named so (spaces/slack.toml).
            chat, kind = f"dm:{user}", "dm"
        elif event.get("channel_type") not in ("im", "mpim"):
            chat = f"group:{channel}"
            if event["type"] == "app_mention" or f"<@{self.bot}>" in text:
                kind = "mention"
            elif root and (channel, root) in self.threads:
                kind = "thread"
            else:
                kind = "channel"
        else:
            return
        # Slack can deliver both app_mention and message with different envelope IDs.
        message = f"slack:{channel}:{ts}"
        if any(m["message"] == message for m in self.recent):
            return
        data = {"message": message, "chat": chat, "channel": channel, "kind": kind,
                "ts": ts, "from": user, "name": user, "text": text,
                "addressed": kind != "channel", **({"thread_ts": root} if root else {})}
        if files:
            self.recent.append(dict(data))  # it is known before its files are here
        self.coming.tell(lambda blocks: self.came(data, blocks), [media.Coming(
            str(one.get("name") or one.get("title") or "file"), str(one.get("mimetype") or "application/octet-stream"),
            lambda url=one["url_private"]: self.api.file(url), one.get("size") if isinstance(one.get("size"), int) else None) for one in files])

    def came(self, data, blocks):
        self.recent = deque((one for one in self.recent if one["message"] != data["message"]), maxlen=RECENT)
        self.space.emit("slack.message", {**data, **media.in_blocks(data["text"], blocks)}, things=[data["chat"], data["message"]], source="outside")
        self.remember("slack.message", data)

    async def destination(self, chat):
        """The channel of a chat. That with a person is opened if there is none yet."""
        if not self.online:
            raise Refused("slack.unavailable", "Slack is not connected")
        if chat in self.chats:
            return self.chats[chat]
        if matches(r"group:[CG][A-Z0-9]+", chat):
            return chat.partition(":")[2]
        if not matches(r"dm:[UW][A-Z0-9]+", chat):
            raise Refused("slack.unavailable", f"{chat} is not a chat")
        channel = ((await self.call("conversations.open", users=chat.partition(":")[2])).get("channel") or {}).get("id")
        if not matches(r"D[A-Z0-9]+", channel):
            raise Failed("slack.api_error", "Slack opened no conversation with this person")
        self.chats[chat] = channel
        return channel

    def lookup(self, target):
        """What is known of a message. One that is not recent is known by what it is called: slack:<channel>:<time>."""
        known = next((one for one in reversed(self.recent) if one["message"] == target), None)
        if known is not None:
            return known
        found = re.fullmatch(r"slack:([CGD][A-Z0-9]+):([0-9]+\.[0-9]+)", target or "")
        if found is None:
            raise Refused("slack.unavailable", f"{target} is no message")
        chat = next((chat for chat, channel in self.chats.items() if channel == found[1]), f"group:{found[1]}")
        return {"message": target, "chat": chat, "channel": found[1], "ts": found[2], "kind": "dm" if found[1].startswith("D") else "channel"}

    async def call(self, method, **fields):
        try:
            return await self.api.call(method, **fields)
        except SlackError as error:
            if error.uncertain and method != "conversations.history":
                raise Uncertain("slack.delivery_unknown", str(error)) from None
            raise Failed("slack.api_error", str(error)) from None

    async def send(self, ctx):
        return await self.post(ctx, ctx.object)

    async def reply(self, ctx):
        message = self.lookup(ctx.object)
        root = message.get("thread_ts") or (message["ts"] if message["kind"] != "dm" else None)
        self.chats.setdefault(message["chat"], message["channel"])
        return await self.post(ctx, message["chat"], root)

    async def post(self, ctx, chat, root=None):
        try:
            given = media.parts(ctx.args)
        except ValueError as error:
            raise Refused("slack.nothing", str(error)) from None
        channel = await self.destination(chat)
        thread = {"thread_ts": root} if root else {}

        async def words(text, _first):
            response = await self.call("chat.postMessage", channel=channel, text=text, unfurl_links=False, unfurl_media=False, **thread)
            if response.get("channel") != channel or not matches(r"[0-9]+\.[0-9]+", response.get("ts")):
                raise Uncertain("slack.delivery_unknown", "Slack did not confirm a message ID in this chat")
            return response["ts"]

        async def file(one, _first):
            place = await self.call("files.getUploadURLExternal", filename=one.name, length=len(one.data))
            if not place.get("upload_url") or not place.get("file_id"):
                raise Failed("slack.api_error", "Slack gave no place for the file")
            try:
                await self.api.upload(place["upload_url"], one)
            except SlackError as error:
                raise Failed("slack.api_error", f"the file did not reach Slack: {error}") from None
            done = await self.call("files.completeUploadExternal", files=json.dumps([{"id": place["file_id"], "title": one.name}]), channel_id=channel, **thread)
            shares = ((done.get("files") or [{}])[0].get("shares") or {}) if isinstance(done.get("files"), list) else {}
            return next((row["ts"] for kind in shares.values() for rows in kind.values() for row in rows if matches(r"[0-9]+\.[0-9]+", row.get("ts"))), None)

        sent = [ts for ts in await media.deliver(given, words, file) if ts]
        if not sent:  # Slack says later in which message a file is
            result = {"chat": chat, "channel": channel, **thread}
            ctx.emit("slack.sent", result, things=[chat])
            return {"result": result}
        result = {"chat": chat, "message": f"slack:{channel}:{sent[0]}", "channel": channel, "ts": sent[0], **thread}
        ctx.emit("slack.sent", result, things=[chat])
        self.remember("slack.sent", result)
        return {"result": result}

    async def react(self, ctx):
        message = self.lookup(ctx.object)
        emoji = ctx.args["emoji"]
        await self.call("reactions.add", channel=message["channel"], timestamp=message["ts"], name=emoji)
        result = {"chat": message["chat"], "message": ctx.object, "emoji": emoji}
        ctx.emit("slack.reacted", result, things=[message["chat"], ctx.object])
        return {"result": result}

    async def history(self, ctx):
        channel = await self.destination(ctx.object)
        response = await self.call("conversations.history", channel=channel, limit=ctx.args.get("limit", 15))
        if not isinstance(response.get("messages"), list):
            raise Failed("slack.api_error", "Slack returned no message list")
        return {"result": {"chat": ctx.object, "messages": response["messages"]}}

    def status(self, online, refused=None):
        """`refused`: why Slack does not let the bot in, if it is that and no cut."""
        if self.online != online or refused != self.login_refused:
            self.online, self.login_refused = online, refused
            self.space.emit("slack.online", {"online": online, "account": f"{self.team}/{self.bot}", **({"login": False, "reason": refused} if refused else {})}, things=["account"], source="outside")

    async def session(self, socket):
        closed = asyncio.Event()

        def receive_frame(raw):
            nonlocal timeout
            if closed.is_set():
                return
            try:
                frame = json.loads(raw)
            except (ValueError, RecursionError):
                return
            if not isinstance(frame, dict):
                return
            kind = frame.get("type")
            if kind == "hello":
                timeout.cancel()
                # A dead network after laptop sleep may never produce a close frame.
                info = frame.get("debug_info")
                lifetime = info.get("approximate_connection_time") if isinstance(info, dict) else None
                duration = lifetime if isinstance(lifetime, int) and 0 < lifetime <= 86400 else 3600
                timeout = asyncio.get_running_loop().call_later(duration + 60, closed.set)
                self.status(True)
            elif kind == "disconnect":
                closed.set()
            elif isinstance(frame.get("envelope_id"), str):
                if kind == "events_api":
                    if not self.online:
                        return
                    self.receive(frame.get("payload"))
                # Confirm only after recording the event, or intentionally ignoring it.
                socket.send({"envelope_id": frame["envelope_id"]})

        # The SDK callbacks and all ASP handlers run on this event loop. Finish
        # closing the previous connection before requesting another socket URL.
        timeout = asyncio.get_running_loop().call_later(15, closed.set)
        try:
            socket.on_close = closed.set
            socket.on_message = receive_frame
            await closed.wait()
        finally:
            timeout.cancel()
            closed.set()
            self.status(False)
            await socket.aclose()

    async def gateway(self, sleep=asyncio.sleep):
        await self.joined.wait()
        delay = 1
        while True:
            started = asyncio.get_running_loop().time()
            retry_after = 0
            try:
                await self.session(await self.api.open_socket())
            except SlackError as error:
                print(f"Slack Socket Mode: {error}", file=sys.stderr, flush=True)
                retry_after = error.retry_after
                if error.code in ("invalid_auth", "account_inactive", "token_revoked", "token_expired", "not_authed", "not_allowed_token_type"):
                    self.status(False, f"Slack refuses the token: {error}")
            if asyncio.get_running_loop().time() - started >= 30:
                delay = 1
            await sleep(max(delay, retry_after))
            delay = min(60, delay * 2)

    async def serve(self, listen, ready):
        gateway = asyncio.create_task(self.gateway())
        closing = asyncio.create_task(self.space.wait_closed())
        try:
            listener = await self.space.listen(listen)
            ready(listener.address)
            done, _ = await asyncio.wait((gateway, closing), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self.online = False
            self.coming.stop()
            gateway.cancel()
            await asyncio.gather(gateway, return_exceptions=True)
            await self.space.close()
            await closing


async def start(api, args, data):
    auth = await api.call("auth.test")
    team, bot = auth.get("team_id"), auth.get("user_id")
    if not matches(r"T[A-Z0-9]+", team) or not matches(r"[UW][A-Z0-9]+", bot) or not auth.get("bot_id"):
        raise ValueError("SLACK_BOT_TOKEN must identify a workspace bot")
    channel = SlackChannel(api, team, bot, args.owner, data)
    await channel.serve(args.listen, lambda address: print(json.dumps({"space": address}), flush=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve a Slack Socket Mode channel")
    parser.add_argument("--owner", required=True, help="ASP identity allowed to enter")
    parser.add_argument("--config", type=Path, help="host account path for locating the local record")
    parser.add_argument("--data", type=Path, help="directory for the local record")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    args = parser.parse_args(argv)
    data = args.data or (args.config.with_suffix(".state") if args.config else None)
    if not data:
        parser.error("Specify --config or --data")
    bot, app = os.environ.get("SLACK_BOT_TOKEN", "").strip(), os.environ.get("SLACK_APP_TOKEN", "").strip()
    if not bot or not app:
        parser.error("Set SLACK_BOT_TOKEN and SLACK_APP_TOKEN")
    try:
        asyncio.run(start(SlackAPI(bot, app), args, data))
    except (SlackError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass
    return 0
