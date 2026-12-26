"""The spaces that packages serve for chat platforms, connected to the life of an agent: what a platform hands over is in the world as the
declaration of its package says, and what the Agent sends reaches the platform. The spaces, the connections and the life are real; Slack,
Telegram and the mail servers are stand-ins."""

from __future__ import annotations

import asyncio
import base64
import os
import sys
import threading
import tomllib
import unittest
from types import SimpleNamespace
from unittest import mock

from said import words
from test_life_chat import TalkCase  # first: it finds the packages
from test_life_world import _ROOT, until

for _name in ("slack", "telegram", "email"):
    if str(_ROOT / "packages" / _name) not in sys.path:
        sys.path.insert(0, str(_ROOT / "packages" / _name))

from harness_agent.memory.state import read
from harness_agent.places import channels
from harness_email.mailbox import Mailbox
from harness_email.space import EmailSpace
from harness_slack.space import SlackChannel
from harness_telegram.space import Settings, TelegramSpace


class PlatformCase(TalkCase):
    KIND = ""

    def setUp(self):
        super().setUp()
        from agent_space.identity import KeyPair

        self.folder = self.root / "platform"
        self.folder.mkdir()
        identity = self.ada.identity
        self.owner = KeyPair(base64.b64decode(read(identity.root / ".keys" / f"{identity.id}.json", None)["seed"])).identity
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.loop.call_soon_threadsafe(self.loop.stop), thread.join(5), self.loop.close()))
        self.space = self.do(self.made_space)
        self.addCleanup(lambda: self.do(self.space.space.close))
        address = self.do(lambda: self.space.space.listen("ws://127.0.0.1:0")).address
        declared = tomllib.loads((_ROOT / "packages" / self.KIND / "spaces" / f"{self.KIND}.toml").read_text(encoding="utf-8"))
        with mock.patch.object(channels, "declared", lambda kind: channels.checked(kind, kind, declared)):
            self.ada._open_place({"id": self.KIND, "kind": "space", "channel": self.KIND, "title": self.KIND.title(), "address": address})
        self.assertTrue(until(lambda: self.ada.places[self.KIND].online))
        self.addCleanup(lambda: self.ada.places[self.KIND].close())

    def do(self, function):
        """Have the thread of the space do something, and give what it gives."""
        async def done():
            found = function()
            return await found if asyncio.iscoroutine(found) else found

        return asyncio.run_coroutine_threadsafe(done(), self.loop).result(20)

    def who(self, account):
        return {"platform": self.KIND, "account": account}

    def send(self, account, text):
        path = self.call(self.ada, "/App/chat", "send", participant=self.who(account), content={"text": text})
        return self.becomes(self.ada, path, "sent", "not sent")

    def texts_of(self, name):
        return [text for _, text, _ in self.talk(self.ada, name)] if name.partition("/")[2] in self.names(self.ada, f"/App/{name.partition('/')[0]}") else []


class SlackTests(PlatformCase):
    KIND = "slack"

    def made_space(self):
        self.api = SimpleNamespace(call=mock.AsyncMock(side_effect=lambda method, **fields: {"ok": True, "channel": fields.get("channel"), "ts": "900.00"}))
        space = SlackChannel(self.api, "T1", "U1", ("C1", "U2"), self.owner, self.folder)
        space.online = True
        return space

    def comes_in(self, **event):
        self.do(lambda: self.space.receive({
            "type": "event_callback", "team_id": "T1", "authorizations": [{"is_bot": True, "user_id": "U1", "team_id": "T1"}],
            "event": {"type": "message", "user": "U2", "channel": "D2", "channel_type": "im", "text": "hi", "ts": "100.00"} | event}))

    def test_a_direct_message_and_a_channel(self):
        self.comes_in()
        self.comes_in(type="app_mention", channel="C1", channel_type="channel", text="<@U1> tea?", ts="101.00")
        self.comes(self.ada, "chat/slack:U2", (self.who("U2"), "hi", "received"))
        self.comes(self.ada, "group_chat/slack:group%3AC1", (self.who("U2"), "<@U1> tea?", "received"))
        self.assertEqual(self.send("U2", "hello")["state"], "sent")
        self.api.call.assert_awaited_once_with("chat.postMessage", channel="D2", text="hello", unfurl_links=False, unfurl_media=False)
        self.assertEqual(self.names(self.ada, "/App/chat"), ["slack:U2"])

        self.comes_in(subtype="message_changed", hidden=True, message={"type": "message", "user": "U2", "ts": "100.00", "text": "hi there"})
        self.assertTrue(until(lambda: self.texts_of("chat/slack:U2")[0] == "hi there"))
        self.comes_in(subtype="message_deleted", hidden=True, channel="C1", deleted_ts="101.00", ts="102.00")
        self.assertTrue(until(lambda: "withdrawn" in self.content(self.ada, "/App/group_chat/slack:group%3AC1/1")))


class TelegramTests(PlatformCase):
    KIND = "telegram"

    def made_space(self):
        settings = Settings(None)
        settings.groups, settings.paired = {"-5": "all"}, ["901"]
        return TelegramSpace("t", settings=settings, api=SimpleNamespace(redact=str))

    def update(self, **update):
        self.do(lambda: self.space._on_update(update))

    def test_the_groups_it_is_in_and_a_message_that_is_edited(self):
        chat, path = {"id": -5, "type": "supergroup", "title": "Tea"}, "/App/group_chat/telegram:group%3A-5"
        for before, status, state in (("left", "member", "joined"), ("member", "kicked", "not joined"), ("kicked", "administrator", "joined")):
            self.update(my_chat_member={"chat": chat, "old_chat_member": {"status": before}, "new_chat_member": {"status": status}})
            self.assertTrue(until(lambda: self.groups() and self.content(self.ada, path)["state"] == state), state)
        for chat, name, account in ((chat, "group_chat/telegram:group%3A-5", 77), ({"id": 901, "type": "private"}, "chat/telegram:901", 901)):
            message = {"message_id": 3, "chat": chat, "from": {"id": account, "first_name": "Lin"}, "text": "at 4"}
            self.update(message=message)
            self.update(edited_message=message | {"text": "at 5", "edit_date": 1})
            self.assertTrue(until(lambda: self.texts_of(name) == ["at 5"]))
            self.assertIn("edited", self.content(self.ada, f"/App/{name}/1"))


class EmailTests(PlatformCase):
    KIND = "email"
    ENV = {"EMAIL_IMAP_HOST": "imap.example.org", "EMAIL_SMTP_HOST": "smtp.example.org", "EMAIL_USERNAME": "me@example.org", "EMAIL_PASSWORD": "fixture-only"}

    def made_space(self):
        for patch in (mock.patch.dict(os.environ, self.ENV), mock.patch("imaplib.IMAP4_SSL"), mock.patch("smtplib.SMTP_SSL")):
            made = patch.start()
            self.addCleanup(patch.stop)
            if "IMAP4" in str(getattr(patch, "attribute", "")):
                self.imap = made.return_value
            elif "SMTP" in str(getattr(patch, "attribute", "")):
                self.smtp = made.return_value
        self.mails: dict[int, bytes] = {}
        self.imap.login.return_value = self.imap.select.return_value = "OK", []
        self.imap.response.side_effect = lambda key: (key, [b"44" if key == "UIDVALIDITY" else b"1"])
        self.imap.uid.side_effect = lambda verb, uid, *_: ("OK", [b" ".join(b"%d" % one for one in self.mails)]) if verb == "SEARCH" else \
            ("OK", [(b"", self.mails[int(uid)]), b")"])
        return EmailSpace(Mailbox(("INBOX",), "Drafts"), self.owner, self.folder)

    def mail(self, text, by, to="me@example.org", cc=None):
        number = len(self.mails) + 1
        copy = f"Cc: {cc}\r\n" if cc else ""
        self.mails[number] = f"From: {by}\r\nTo: {to}\r\n{copy}Subject: Tea\r\nMessage-ID: <{number}@example.net>\r\n\r\n{text}".encode()
        self.do(self.space.poll_once)

    def test_mail_with_one_other_person_is_in_the_chat(self):
        self.do(self.space.poll_once)
        with mock.patch.object(self.ada.world_chat, "_with", self.as_before):  # what an earlier version made of the mail of anybody
            self.mail("from Ada", "Ada <ada@example.net>")
            self.mail("from Bob", "bob@example.net")
            folder = self.space.mailbox.list_folders()["folders"][0]["id"]
            name = f"group_chat/email:{folder.replace(':', '%3A')}"
            self.assertTrue(until(lambda: len(self.texts_of(name)) == 2))
        old = self.talk(self.ada, name)
        self.mail("only for you", "Ada <ADA@example.net>")
        self.mail("for both", "Ada <ada@example.net>", cc="bob@example.net")
        self.assertTrue(until(lambda: self.texts_of("chat/email:ada@example.net") and len(self.texts_of(name)) == 3))
        said, = self.texts_of("chat/email:ada@example.net")
        self.assertIn("only for you", said)
        self.assertEqual(self.talk(self.ada, name)[:2], old)
        self.assertEqual(self.talk(self.ada, name)[2][0], self.who("ada@example.net"))  # the same participant in both
        read = self.call(self.ada, "/App/group_chat", "read", group={"platform": "email", "group": folder})
        self.assertEqual([part in words(one["content"]) for one, part in zip(read["messages"], ("from Ada", "from Bob", "for both"))], [True] * 3)

        self.assertEqual(self.send("ada@example.net", "Thanks")["state"], "sent")
        letter, = self.smtp.send_message.call_args.args
        self.assertEqual([str(letter[field]) for field in ("To", "Subject", "In-Reply-To")], ["ada@example.net", "Re: Tea", "<3@example.net>"])
        path = self.call(self.ada, "/App/group_chat", "send", group={"platform": "email", "group": folder}, content={"text": "all"})
        refused = self.becomes(self.ada, path, "sent", "not sent")
        self.assertIn("A folder is nobody", refused["reason"])
        self.assertEqual(refused["state"], "not sent")
        self.assertEqual(self.smtp.send_message.call_count, 1)

    def as_before(self, platform, _thing):
        return "group_chat", {"group": {"platform": platform, "group": next(iter(self.space.mailbox.chats))}}


del PlatformCase, TalkCase


if __name__ == "__main__":
    unittest.main()
