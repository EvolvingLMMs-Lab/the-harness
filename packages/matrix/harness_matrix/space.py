"""An Agent Space Protocol channel backed by Matrix local account sync.

What is said in any unencrypted room that the account has joined is handed on. Whose messages come in is decided by the agent's App."""

import argparse
import asyncio
from collections import deque
from hashlib import sha256
import json
import os
from pathlib import Path

from agent_space.space import Failed, Refused, Space, SqliteStore, Uncertain
from harness.sdk import space_media as media

from .transport import MatrixAPI, MatrixError

RECENT = 100
RETENTION = 90 * 86400
POLL_MS = 25_000
VERBS = ["matrix.send", "matrix.reply"]
TEXT = media.message(4096)
KINDS = {"m.image": "image/jpeg", "m.audio": "audio/ogg", "m.video": "video/mp4", "m.file": "application/octet-stream"}
VOCABULARY = {
    "namespaces": {"matrix": {"version": "0.1.0", "line": "A Matrix account in its rooms"}},
    "types": {
        "matrix.account": {"line": "The configured Matrix user and its connection state."},
        "matrix.room": {"line": "A joined, unencrypted Matrix room."},
        "matrix.message": {"line": "A message received in a room: text, a picture, a sound, a film or a file."},
    },
    "verbs": {
        verb: {
            "line": line, "object": object_type, "params": TEXT, "effect": "send", "stale": "allow",
            "default": {"end": "refused", "reason": {"code": "matrix.room_unavailable"}},
            "outcomes": ["done", "refused", "failed", "unknown"],
            "reasons": ["matrix.room_unavailable", "matrix.api_error", "matrix.delivery_unknown"],
        }
        for verb, line, object_type in (
            ("matrix.send", "Send plain text to a room.", "matrix.room"),
            ("matrix.reply", "Reply to a message in its room.", "matrix.message"),
        )
    },
    "events": {
        "matrix.online": {"line": "The verified Matrix account is online."},
        "matrix.message": {"line": "A message arrived from another user."},
        "matrix.sent": {"line": "Matrix confirmed a sent message."},
    },
}


class MatrixChannel:
    def __init__(self, api, user_id, owner, data):
        self.api = api
        self.user_id = user_id
        self.names = {}
        self.login_refused = False
        self.coming = media.InOrder()
        self.owner = owner
        self.online = False
        self.recent = deque(maxlen=RECENT)
        data.mkdir(parents=True, exist_ok=True)
        scope = json.dumps([api.base, user_id, owner])
        store = SqliteStore(str(data / (sha256(scope.encode()).hexdigest() + ".db")))
        state = json.loads(store.get_meta("matrix_sync") or "{}")
        self.since = state.get("since")
        self.joined = set(state.get("joined", []))
        self.encrypted = set(state.get("encrypted", []))
        self.space = Space(
            capabilities={
                "state": "external", "lifetime": "lasting", "forms": ["text"],
                "participants": {
                    "roles": {"owner": {"line": "The identity that owns the account.",
                                        "verbs": VERBS, "consent": True}},
                    "default_role": "owner", "outside": True,
                },
            },
            vocabulary=VOCABULARY, store=store, keep_seconds=RETENTION,
        )
        for event in store.read():
            if event["type"] == "matrix.message":
                self.recent.append(event["data"])
        self.space.handlers.admit = self.admit
        self.space.handlers.observe = self.observe
        self.space.handlers.verbs.update({"matrix.send": self.send, "matrix.reply": self.reply})

    def admit(self, request):
        if request.get("participant") != self.owner:
            raise Refused("forbidden", "Only the identity that owns this Matrix account may join")
        return "owner"

    def rooms(self):
        return self.joined - self.encrypted

    def observe(self, ctx):
        rooms = self.rooms()
        messages = [message for message in self.recent if message["chat"] in rooms]
        response = {"structure": {"things": [
            {"id": "account", "type": "matrix.account", "user": self.user_id, "online": self.online,
             **({"login": False} if self.login_refused else {})},
            *({"id": room, "type": "matrix.room"} for room in sorted(rooms)),
            *({"id": message["message"], "type": "matrix.message", **message} for message in messages),
        ]}}
        if "text" in ctx.forms:
            response["forms"] = {"text": {"media": "text/plain", "data": "\n".join(
                f"[{message['chat']}] {message['from']}: {message['text']}" for message in messages
            ) or "(no messages)"}}
        return response

    async def send(self, ctx):
        return await self.deliver(ctx, ctx.object)

    async def reply(self, ctx):
        message = next((item for item in self.recent if item["message"] == ctx.object), None)
        if message is None:
            raise Refused("matrix.room_unavailable", "It is not known any more in which room that message is")
        return await self.deliver(ctx, message["chat"], reply_to=message["message"])

    async def deliver(self, ctx, room, reply_to=None):
        if not self.online or room not in self.rooms():
            raise Refused("matrix.room_unavailable", "The account is not in this room, or it is encrypted, or Matrix is not connected")
        try:
            given = media.parts(ctx.args)
        except ValueError as error:
            raise Refused("matrix.nothing", str(error)) from None
        answers = {"m.relates_to": {"m.in_reply_to": {"event_id": reply_to}}} if reply_to else {}
        place = iter(range(len(given)))

        async def send(body, first):
            # The same action has the same transaction, so the server does not post it twice.
            key = [ctx.presence.participant, ctx.id, *([number] if (number := next(place)) else [])]
            try:
                return await self.api.send(room, sha256(json.dumps(key).encode()).hexdigest(), body | (answers if first else {}))
            except MatrixError as error:
                if error.uncertain:
                    raise Uncertain("matrix.delivery_unknown", str(error)) from None
                raise Failed("matrix.api_error", str(error)) from None

        async def words(text, first):
            return await send({"msgtype": "m.text", "body": text}, first)

        async def file(one, first):
            kind = {"image": "m.image", "audio": "m.audio", "video": "m.video"}.get(one.mime_type.partition("/")[0], "m.file")
            try:
                url = await self.api.upload(one)
            except MatrixError as error:
                raise Failed("matrix.api_error", f"the file did not reach the server: {error}") from None
            return await send({"msgtype": kind, "body": one.name, "url": url, "info": {"mimetype": one.mime_type, "size": len(one.data)}}, first)

        result = {"chat": room, "message": (await media.deliver(given, words, file))[0]}
        ctx.emit("matrix.sent", result, things=[room])
        return {"result": result}

    async def sync_once(self, *, poll_ms=POLL_MS):
        batch = await self.api.sync(self.since, poll_ms=poll_ms)
        next_batch = batch.get("next_batch")
        if not isinstance(next_batch, str) or not next_batch:
            raise MatrixError(None)
        rooms = batch.get("rooms", {})
        joined = rooms.get("join", {})
        self.joined.difference_update(rooms.get("leave", {}))
        seen = {message["message"] for message in self.recent}
        for room, contents in joined.items():
            self.joined.add(room)
            timeline = contents.get("timeline", {}).get("events", [])
            state = [*contents.get("state", {}).get("events", []), *timeline,
                     *contents.get("state_after", {}).get("events", [])]
            self.names.update({room: str(event["content"]["name"]) for event in state if event.get("type") == "m.room.name" and (event.get("content") or {}).get("name")})
            if any(event.get("type") == "m.room.encryption" for event in state):
                self.encrypted.add(room)
            if room in self.encrypted or not self.since:
                continue
            for event in timeline:
                self.receive(room, event, seen)
        self.space.store.set_meta("matrix_sync", json.dumps({
            "since": next_batch, "joined": sorted(self.joined), "encrypted": sorted(self.encrypted),
        }))
        self.since = next_batch

    def receive(self, room, event, seen):
        if event.get("type") != "m.room.message" or event.get("sender") == self.user_id:
            return
        event_id, sender = event.get("event_id"), event.get("sender")
        content = event.get("content", {})
        body, kind, url = content.get("body"), content.get("msgtype"), content.get("url")
        is_file = kind in KINDS and isinstance(url, str) and url.startswith("mxc://")
        if (not (kind == "m.text" or is_file) or not isinstance(body, str) or not body.strip()
                or not isinstance(sender, str) or not isinstance(event_id, str) or not event_id or event_id in seen):
            return
        # A file has its name in `filename` if something is said with it, and else in `body`.
        text = body if not is_file or content.get("filename") not in (None, body) else ""
        message = {"chat": room, "message": event_id, "from": sender, "name": sender, "group_name": self.names.get(room, room),
                   "text": text, "addressed": True}
        info = content.get("info") if isinstance(content.get("info"), dict) else {}
        files = [media.Coming(str(content.get("filename") or body), str(info.get("mimetype") or KINDS[kind]), lambda: self.api.download(url),
                              info.get("size") if isinstance(info.get("size"), int) else None)] if is_file else []
        self.coming.tell(lambda blocks: self.space.emit("matrix.message", {**message, **media.in_blocks(text, blocks)}, things=[room, event_id], source="outside"), files)
        self.recent.append(message)
        seen.add(event_id)

    async def poll(self, *, verified=False):
        delay = 1
        while True:
            try:
                if not verified:
                    if await self.api.whoami() != self.user_id:
                        raise ValueError("MATRIX_USER_ID does not match the access token")
                    verified = True
                await self.sync_once()
            except MatrixError as error:
                refused = error.status in (401, 403)
                if self.online or refused and not self.login_refused:
                    self.login_refused = refused
                    self.space.emit("matrix.online", {"online": False, "user": self.user_id, "reason": str(error), **({"login": False} if refused else {})}, source="outside")
                self.online = False
                verified = verified and not refused
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
            else:
                if not self.online:
                    self.online, self.login_refused = True, False
                    self.space.emit("matrix.online", {"online": True, "user": self.user_id}, source="outside")
                delay = 1

    async def serve(self, listen, ready):
        try:
            if await self.api.whoami() != self.user_id:
                raise ValueError("MATRIX_USER_ID does not match the access token")
            listener = await self.space.listen(listen)
            ready(listener.address)
            polling = asyncio.create_task(self.poll(verified=True))
            closing = asyncio.create_task(self.space.wait_closed())
            try:
                await asyncio.wait((polling, closing), return_when=asyncio.FIRST_COMPLETED)
                if polling.done():
                    polling.result()
            finally:
                polling.cancel()
                closing.cancel()
                await asyncio.gather(polling, closing, return_exceptions=True)
        finally:
            self.coming.stop()
            await self.space.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve a Matrix chat account")
    parser.add_argument("--homeserver", default=os.environ.get("MATRIX_HOMESERVER"))
    parser.add_argument("--user-id", default=os.environ.get("MATRIX_USER_ID"))
    parser.add_argument("--owner", required=True, help="the ASP identity allowed to enter the space")
    parser.add_argument("--config", type=Path, help="the host account configuration path")
    parser.add_argument("--data", type=Path, help="directory for the local record and sync state")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    args = parser.parse_args(argv)
    token = os.environ.get("MATRIX_ACCESS_TOKEN", "").strip()
    if not args.homeserver or not args.user_id or not token:
        parser.error("Set the homeserver, Matrix user ID, and MATRIX_ACCESS_TOKEN")
    data = args.data or (args.config.with_suffix(".state") if args.config else None)
    if data is None:
        parser.error("Specify --data or --config for the sync state")
    try:
        channel = MatrixChannel(MatrixAPI(args.homeserver, token), args.user_id, args.owner, data)
        asyncio.run(channel.serve(args.listen, lambda address: print(json.dumps({"space": address}), flush=True)))
    except (ValueError, OSError, MatrixError) as error:
        parser.exit(1, f"{error}\n")
    except KeyboardInterrupt:
        pass
    return 0
