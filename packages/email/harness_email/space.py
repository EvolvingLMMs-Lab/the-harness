"""An owner-bound ASP space for selected IMAP folders and explicit SMTP submission.

Every mail is handed on, whoever wrote it. Whose mail comes in, and who is written to, is decided by the agent's App."""

import argparse
import asyncio
from collections import deque
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from agent_space.space import Failed, Refused, Space, SqliteStore
from harness.sdk import atomic_write, space_media as media

from .mailbox import Mailbox
from .mime import answering


def _verb(line, effect, *, target=None, required=(), **properties):
    return {
        "line": line, "effect": effect, "default": {"end": "refused"}, "stale": "allow",
        "outcomes": ["done", "refused", "failed", "unknown"],
        **({"object": target} if target else {}),
        "params": {"type": "object", "properties": properties, "required": list(required),
                   "additionalProperties": False},
    }


FOLDER = {"type": "string", "minLength": 1}
PRIVATE = "private:"  # and an address: the chat with the only other one of a mail. The others are in the chat of their folder
TEXT = media.message(50000)["properties"]
COMPOSE = {
    "required": ("to", "subject", "body"),
    "to": {"type": "string", "minLength": 1, "maxLength": 254},
    "subject": {"type": "string", "maxLength": 500},
    "body": {"type": "string", "minLength": 1, "maxLength": 50000},
}
VOCABULARY = {
    "namespaces": {"email": {"version": "0.1.0", "line": "A mailbox over IMAP and SMTP"}},
    "types": {
        "email.account": {"line": "IMAP connection status and selected folders."},
        "email.folder": {"line": "A selected IMAP folder and its chat ID."},
        "email.chat": {"line": "The mail that one address and this account wrote to each other alone: private: and the address."},
        "email.message": {"line": "Untrusted mail. Use its message handle for reading or changing it."},
    },
    "verbs": {
        "email.list_folders": _verb("List configured IMAP folders and the drafts destination.", "read",
                                    target="email.account"),
        "email.search_mailbox": _verb("Search a folder for text, newest first.", "read",
                                      target="email.folder", query={"type": "string", "maxLength": 500}),
        "email.read_message": _verb("Read message text without changing the seen flag.", "read", target="email.message"),
        "email.mark_read": _verb("Mark a message read, or unread with read=false.", "change", target="email.message",
                                 read={"type": "boolean"}),
        "email.move_folder": _verb("Move a message to another configured folder.", "change", target="email.message",
                                   required=("destination",), destination=FOLDER),
        "email.create_draft": _verb("Save a plain-text draft for one address.", "change", target="email.account", **COMPOSE),
        "email.send_email": _verb("Send plain text to one address over SMTP.", "send", **COMPOSE),
        "email.send": _verb("Write to the address of a private chat, as an answer to the last mail from there if there is one.",
                            "send", target="email.chat", required=("text",), subject=COMPOSE["subject"], **TEXT),
        "email.reply": _verb("Answer a mail that only its writer and this account have.", "send", target="email.message",
                             required=("text",), **TEXT),
    },
    "events": {
        "email.online": {"line": "IMAP connection status changed.", "perceived": "all"},
        "email.message": {"line": "New mail from outside the space.", "perceived": "all"},
    },
    "forms": {"text": {"line": "Recent mail.", "media": "text/plain"}},
}


def _record(data, owner, mailbox):
    """Keep separate ASP records for different folder permissions. Only carry over UID cursors."""
    root = data / sha256(f"{owner}:{mailbox.account}".encode()).hexdigest()
    current = root / "current"
    scope = json.dumps(sorted(mailbox.chats))
    previous = current.read_text(encoding="utf-8") if current.exists() else None

    def database(selection):
        return SqliteStore(root / (sha256(selection.encode()).hexdigest() + ".db"))

    store = database(scope)
    try:
        if previous != scope:
            if previous is not None:
                with closing(database(previous)) as prior:
                    store.set_meta("uids", prior.get_meta("uids") or "{}")
            atomic_write(current, scope, private=True)
        return store
    except BaseException:
        store.close()
        raise


class EmailSpace:
    def __init__(self, mailbox, owner, data):
        if not owner:
            raise ValueError("Specify the owning identity")
        self.mailbox, self.owner = mailbox, owner
        self.online = None
        self.joined = asyncio.Event()
        store = _record(data, owner, mailbox)
        # Keep the record identity stable so reconnecting clients resume at the right sequence.
        if not store.get_meta("space_id"):
            store.set_meta("space_id", "email:" + uuid4().hex)
        self.space = Space(
            id=store.get_meta("space_id"), store=store, keep_seconds=30 * 86400, vocabulary=VOCABULARY,
            capabilities={
                "state": "external", "lifetime": "lasting", "forms": ["text"],
                "participants": {
                    "roles": {"owner": {"line": "The owning identity.", "verbs": list(VOCABULARY["verbs"]),
                                        "consent": True}},
                    "default_role": "owner", "outside": True,
                },
            },
        )
        self.recent = deque(maxlen=30)
        self.last = {}  # by private chat: the last mail that came there
        for event in store.read():
            if event["type"] == "email.message":
                self.remember(event["data"])
        self.space.handlers.admit = self.admit
        self.space.handlers.observe = self.observe
        self.space.handlers.verbs.update(dict.fromkeys(VOCABULARY["verbs"], self.act))
        self.space.handlers.verbs.update({"email.send": self.send, "email.reply": self.reply})

    def remember(self, msg):
        msg = {name: value for name, value in msg.items() if name != "blocks"}
        self.recent.append(msg)
        if msg["chat"].startswith(PRIVATE):
            self.last[msg["chat"]] = msg

    def admit(self, request):
        if request.get("participant") != self.owner:
            raise Refused("forbidden", "Only the identity that owns this mailbox may join")
        self.joined.set()
        return "owner"

    def observe(self, ctx):
        things = [{"id": self.mailbox.account, "type": "email.account", "account": self.mailbox.account, "online": bool(self.online)},
                  *self.mailbox.list_folders()["folders"]]
        things.extend({"id": msg["message"], "type": "email.message", **msg} for msg in self.recent)
        out = {"structure": {"things": things}}
        if "text" in ctx.forms:
            lines = [f"[{msg['folder']}] {msg['text']}" for msg in self.recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    async def act(self, ctx):
        verb = VOCABULARY["verbs"][ctx.verb]
        action = getattr(self.mailbox, ctx.verb.split(".")[1])
        if "object" not in verb and ctx.object is not None:
            raise Refused("email.invalid", "Address the recipient with the to argument only")
        if verb.get("object") == "email.account" and ctx.object not in (None, self.mailbox.account):
            raise Refused("email.account", "Select this mailbox's account object")
        args = (ctx.object,) if verb.get("object") in ("email.folder", "email.message") else ()
        result = await asyncio.to_thread(action, *args, **ctx.args)
        return {"result": result}

    async def send(self, ctx):
        address = (ctx.object or "").removeprefix(PRIVATE)
        if address == ctx.object or not address:
            raise Refused("email.chat", "A folder is nobody a mail can go to. Write to an address with email.send_email")
        last = self.last.get(ctx.object)
        answers = answering(last) if last else {"subject": ""}
        if "subject" in ctx.args:  # another matter: no answer to the last mail
            answers = {"subject": ctx.args["subject"]}
        return await self.submit(ctx.object, address, ctx.args, answers)

    async def reply(self, ctx):
        msg = await asyncio.to_thread(self.mailbox.read_message, ctx.object)
        if "other" not in msg:
            raise Refused("email.several", "This mail has several people on it. Write to one of them with email.send_email")
        return await self.submit(PRIVATE + msg["other"], msg["other"], ctx.args, answering(msg))

    async def submit(self, chat, address, args, answers):
        try:
            given = media.parts(args)
        except ValueError as error:
            raise Refused("email.nothing", str(error)) from None
        files = [one for one in given if not isinstance(one, str)]
        sent = await asyncio.to_thread(self.mailbox.send_email, address, body="\n\n".join(one for one in given if isinstance(one, str)), **answers, **({"files": files} if files else {}))
        return {"result": {"chat": chat, **sent}}

    async def poll_once(self):
        store = self.space.store
        online = True
        cursors = json.loads(store.get_meta("uids") or "{}")
        for chat, folder in self.mailbox.chats.items():
            previous = cursors.get(chat)
            try:
                cursor, messages = await asyncio.to_thread(self.mailbox.poll, chat, previous)
            except (Failed, Refused):
                online = False
                continue
            if cursor == previous:
                continue
            # Append the record and advance its UID watermark in the same SQLite transaction.
            with store.transaction():
                cursors[chat] = cursor
                store.set_meta("uids", json.dumps(cursors))
                for msg in messages:
                    text, writer, files = f"{msg['from']} — {msg['subject']}\n{msg['snippet']}", msg.pop("writer"), msg.pop("files", [])
                    if "other" in msg:
                        msg.update(chat=PRIVATE + msg["other"])
                    else:
                        msg.update({"group_name": folder, "in": [{"kind": "folder", "id": chat, "name": folder}]})
                    # The same one is known by the same address, whatever chat a mail is in.
                    msg.update({"from": writer["address"] or msg["from"]}, name=writer["name"] or writer["address"] or msg["from"],
                               addressed="other" in msg, **media.in_blocks(text, files))
                    self.space.emit("email.message", msg, things=[msg["message"]], source="outside")
            for msg in messages:
                self.remember(msg)
        if self.online != online:
            self.online = online
            self.space.emit("email.online", {"online": online, "account": self.mailbox.account, **(
                {} if online else {"reason": self.mailbox.problem or "the mail server did not answer", **({"login": False} if self.mailbox.refused else {})})}, things=[self.mailbox.account], source="outside")

    async def poll(self):
        await self.joined.wait()
        delay = 60
        while True:
            await self.poll_once()
            delay = 60 if self.online else min(300, delay * 2)
            await asyncio.sleep(delay)

    async def serve(self, listen):
        listener = await self.space.listen(listen)
        print(json.dumps({"space": listener.address}), flush=True)
        polling = asyncio.create_task(self.poll())
        closing = asyncio.create_task(self.space.wait_closed())
        try:
            done, _ = await asyncio.wait((polling, closing), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            polling.cancel()
            await asyncio.gather(polling, return_exceptions=True)
            await self.space.close()
            await closing


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve an email account")
    parser.add_argument("--folders", default="INBOX", help="comma-separated IMAP folders")
    parser.add_argument("--drafts", default="Drafts", help="IMAP draft destination")
    parser.add_argument("--config", type=Path, help="host account path")
    parser.add_argument("--data", type=Path, help="directory for the local record and UID cursors")
    parser.add_argument("--owner", required=True, help="ASP identity allowed to enter the mailbox")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    args = parser.parse_args(argv)
    data = args.data or (args.config.with_suffix(".state") if args.config else None)
    if data is None:
        parser.error("Specify --data or --config for the local mail record")
    folders = [item.strip() for item in args.folders.split(",") if item.strip()]
    try:
        mailbox = Mailbox(folders, args.drafts)
        space = EmailSpace(mailbox, args.owner, data)
    except ValueError as error:
        parser.error(str(error))
    asyncio.run(space.serve(args.listen))
    return 0
