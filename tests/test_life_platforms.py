"""The spaces that packages serve for platforms, connected to the life of an agent. Whatever reaches an account is handed on by its package, whoever it is from, and the object of the connection decides whether
it comes in; what the Agent sends goes to whom it is allowed to be sent. The spaces, the connections and the life are real, with the code by which each package receives and sends; what is
behind it is a stand-in."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import sys
import threading
import types
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from test_life_chat import PERSON_THERE, TalkCase  # first: it finds the packages
from test_life_world import _ROOT, until

PACKAGES = ("slack", "telegram", "email", "discord", "feishu", "qq", "dingtalk", "matrix", "github", "watch")
for _name in PACKAGES:
    if str(_ROOT / "packages" / _name) not in sys.path:
        sys.path.insert(0, str(_ROOT / "packages" / _name))
if importlib.util.find_spec("websockets") is None:  # only what connects to DingTalk needs it, and nothing connects here
    _names = "websockets", "websockets.asyncio", "websockets.asyncio.client", "websockets.exceptions"
    sys.modules.update({name: types.ModuleType(name) for name in _names})
    sys.modules["websockets.asyncio.client"].connect, sys.modules["websockets.exceptions"].WebSocketException = object, OSError

from harness_agent.app.admission import ASK_FIRST
from harness_agent.app.connected import message_called
from harness_agent.memory.state import read
from harness_agent.places import channels
from harness_agent.runtime.world_outside import EVERY
from harness_dingtalk import space as dingtalk
from harness_dingtalk.space import DingTalkSpace
from harness_discord import space as discord
from harness_email import space as email
from harness_email.mailbox import Mailbox
from harness_email.space import EmailSpace
from harness_feishu import space as feishu
from harness_github import space as github
from harness_matrix import space as matrix
from harness_matrix.space import MatrixChannel
from harness_qq import space as qq
from harness_qq.space import QQSpace
from harness_slack import space as slack
from harness_slack.space import SlackChannel
from harness_telegram import space as telegram
from harness_watch import feed

SECRET = "zebra tulip"  # what a stranger says
PICTURE = {"type": "resource", "resource": {"uri": "a.png", "mimeType": "image/png", "blob": base64.b64encode(b"\x89PNG").decode()}}


class PlatformCase(TalkCase):
    KIND = PACKAGE = ""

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
        self.connects()

    def connects(self):
        """The person connects the account: who comes in is as it is at first for the package."""
        address = self.do(lambda: self.space.space.listen("ws://127.0.0.1:0")).address
        self.S, self.declared = f"/App/{self.KIND}", channels.declared(self.KIND)
        self.ada.register_outside(EVERY, "connect", lambda request: ("sent", {}))
        ways, lists = channels.admitted_by(self.declared, {})
        self.enters(self.ada, "App", "install", participant=self.PERSON, content={"what": self.KIND, "name": self.KIND, "title": self.KIND.title(), "declared": channels.for_the_world(self.declared),
                                                                                "admission": ways, "admitted": lists})
        self.ada._open_place({"id": self.KIND, "kind": "space", "channel": self.KIND, "title": self.KIND.title(), "address": address})
        self.addCleanup(lambda: self.ada.places[self.KIND].close())
        self.is_online()
        self.assertTrue(until(lambda: self.ada.connected.state(self.KIND) == "connected"))

    PERSON = PERSON_THERE

    def is_online(self):
        """The platform lets the account in."""
        self.assertTrue(until(lambda: self.ada.places[self.KIND].online))
        self.do(lambda: self.space.space.emit(self.declared["login"]["online"], {"online": True, "user": "me"}, source="outside"))

    def do(self, function):
        """Have the thread of the space do something, and give what it gives."""
        async def done():
            found = function()
            return await found if asyncio.iscoroutine(found) else found

        return asyncio.run_coroutine_threadsafe(done(), self.loop).result(20)

    def who(self, account):
        return {"platform": self.KIND, "account": account}

    def own(self, path=""):
        return self.content(self.ada, f"{self.S}{path}")

    def asking(self):
        """The requests of those who wait to be let in."""
        return [name for what in ("people", "groups") for name in self.own()["asking"][what].values()]

    def everyone(self):
        self.enters(self.ada, self.KIND, "admission", participant=self.PERSON, content={"people": "everyone", "groups": "everyone"})

    def answer(self, admitted):
        self.enters(self.ada, self.KIND, "admit", participant=self.PERSON, content={"request": self.asking()[0], "admitted": admitted})

    def there(self, path):
        """The texts in a thing, by its path below the connection."""
        try:
            return [text for _, text, _ in self.talk(self.ada, f"{self.KIND}/{path}")]
        except Exception:  # noqa: BLE001  it is not there yet
            return []

    def sends(self, path, program, **arguments):
        path = self.call(self.ada, f"{self.S}{path}", program, **arguments)
        return self.becomes(self.ada, path, "sent", "not sent")


class Strangers:
    """What is so on every platform where somebody can say something: a stranger's words are no message, and the Agent does not get them, until a participant has let them in."""

    WHERE = ""  # the thing that what the stranger says is in, below the connection
    ANSWERS = "reply"  # how it is answered there

    def test_a_stranger_does_not_come_in(self):
        asked, given = [], self.ada._world_event
        with mock.patch.object(self.ada, "_world_event", lambda value: (asked.append(value["kind"]), given(value))[1]):
            self.do(lambda: self.stranger(SECRET))
            self.assertTrue(until(self.asking), "the object of the connection records that somebody came")
            self.assertIn("message", asked)  # the package handed it on
        self.settled(self.ada)
        [request] = self.asking()
        self.assertEqual(self.there(self.WHERE), [])
        self.assertEqual((self.names(self.ada, "/App/chat"), self.groups()), (["harness:@user", "harness:bo"], []))
        self.assertEqual([self.talk(self.ada, f"chat/{name}") for name in ["harness:@user", "harness:bo"]], [[], []])
        shown = [self.call(self.ada, path, "read") for path in (self.S, f"{self.S}/{request}")]
        with self.ada._world_lock:
            shown += [one.result for one in self.ada.world.executions(0) if not one.path.startswith(f"{self.S}/{request}/")]
            for path in ("/App", self.S, f"{self.S}/{request}"):
                shown.append(self.content(self.ada, path))
        self.assertNotIn(SECRET, json.dumps(shown, default=str))
        self.assertEqual(self.sent(), 0)  # and nobody was answered

        self.answer(True)
        self.assertTrue(until(lambda: any(SECRET in one for one in self.there(self.WHERE))))  # what was said meanwhile is said now
        with self.ada._world_lock:
            message = self.content(self.ada, f"{self.S}/{self.WHERE}/1")
        self.assertIsNotNone(message_called(message["content"]))

    def test_nothing_is_sent_to_who_is_refused(self):
        self.do(lambda: self.stranger("first"))
        self.assertTrue(until(self.asking))
        self.answer(True)
        self.assertTrue(until(lambda: self.there(self.WHERE)))
        self.assertEqual(self.answers()["state"], "sent")
        self.assertEqual(self.sent(), 1)
        self.enters(self.ada, self.KIND, "admit", participant=self.PERSON, content={"admitted": False} | self.which())
        with self.assertRaisesRegex(Exception, "let in|refused|not admitted"):
            self.answers()
        self.assertEqual(self.sent(), 1)

    def which(self):
        return {"people": [self.who(self.STRANGER_)]}

    def answers(self):
        return self.sends(f"/{self.WHERE}/1", "reply", content={"text": "hello"})


class SlackTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "slack", "U9", "dm:U9"

    def made_space(self):
        self.api = SimpleNamespace(call=mock.AsyncMock(side_effect=lambda method, **fields: {"ok": True, "channel": fields.get("channel"), "ts": "900.00"}))
        space = SlackChannel(self.api, "T1", "U1", self.owner, self.folder)
        space.online = True
        return space

    def stranger(self, text):
        self.receives(text=text)

    def receives(self, **event):
        self.space.receive({"type": "event_callback", "team_id": "T1", "authorizations": [{"is_bot": True, "user_id": "U1", "team_id": "T1"}],
                            "event": {"type": "message", "user": "U9", "channel": "D9", "channel_type": "im", "text": "hi", "ts": "100.00"} | event})

    def sent(self):
        return self.api.call.await_count

    def test_a_channel(self):
        """Of a channel only what is for the account is heard, and what is edited or deleted there is another here too."""
        self.do(lambda: self.receives(type="message", channel="C1", channel_type="channel", text="to the others", ts="101.00"))
        self.do(lambda: self.receives(type="app_mention", channel="C1", channel_type="channel", text="<@U1> tea?", ts="102.00"))
        self.assertTrue(until(self.asking))
        self.answer(True)
        self.assertTrue(until(lambda: self.there("group:C1") == ["<@U1> tea?"]))
        self.do(lambda: self.receives(subtype="message_changed", channel="C1", hidden=True, message={"type": "message", "user": "U9", "ts": "102.00", "text": "<@U1> cake?"}))
        self.assertTrue(until(lambda: self.there("group:C1") == ["<@U1> cake?"]))
        self.do(lambda: self.receives(subtype="message_deleted", hidden=True, channel="C1", deleted_ts="102.00", ts="103.00"))
        self.assertTrue(until(lambda: "withdrawn" in self.own("/group:C1/1")))


class TelegramTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "telegram", "901", "private:901"

    def made_space(self):
        self.api = SimpleNamespace(redact=str, send_message=mock.AsyncMock(return_value={"message_id": 50}), send_file=mock.AsyncMock(return_value={"message_id": 51}),
                                   get_file=mock.AsyncMock(return_value=b"\xff\xd8"))
        return telegram.TelegramSpace("t", settings=telegram.Settings(None), api=self.api)

    def stranger(self, text):
        self.update(message=self.said(text))

    def said(self, text=None, **more):
        return {"message_id": 3, "chat": {"id": 901, "type": "private"}, "from": {"id": 901, "first_name": "Lin"}} | ({"text": text} if text else {}) | more

    def update(self, **update):
        self.space._on_update(update)

    def sent(self):
        return self.api.send_message.await_count

    def test_the_groups_it_is_in_and_a_message_that_is_edited(self):
        self.everyone()
        chat = {"id": -5, "type": "supergroup", "title": "Tea"}
        for before, status, state in (("left", "member", "joined"), ("member", "kicked", "not joined"), ("kicked", "administrator", "joined")):
            self.do(lambda: self.update(my_chat_member={"chat": chat, "old_chat_member": {"status": before}, "new_chat_member": {"status": status}}))
            self.assertTrue(until(lambda: "group:-5" in self.names(self.ada, self.S) and self.own("/group:-5")["state"] == state), state)
        for where, name in ((chat, "group:-5"), ({"id": 901, "type": "private"}, "private:901")):
            self.do(lambda: self.update(message=self.said("at 4", chat=where)))
            self.do(lambda: self.update(edited_message=self.said("at 5", chat=where, edit_date=1)))
            self.assertTrue(until(lambda: self.there(name) == ["at 5"]))
            self.assertIn("edited", self.own(f"/{name}/1"))

    def test_a_picture_goes_both_ways(self):
        self.everyone()
        self.do(lambda: self.update(message=self.said(caption="look", photo=[{"file_id": "p", "file_size": 2}])))
        self.assertTrue(until(lambda: self.there(self.WHERE)))
        path = f"{self.S}/{self.WHERE}/1"
        content = self.own(f"/{self.WHERE}/1")["content"]
        self.assertEqual([one["type"] for one in content["blocks"]], ["text", "resource_link"])
        [attached] = self.names(self.ada, path)  # it is an object that the message contains
        self.assertEqual(base64.b64decode(self.call(self.ada, f"{path}/{attached}", "read")["data"]), b"\xff\xd8")
        message = self.sends(f"/{self.WHERE}", "send", content={"blocks": [{"type": "text", "text": "like this"}, content["blocks"][1]]})
        self.assertEqual(message["state"], "sent", message)
        self.assertEqual((self.api.send_message.await_args.args, self.api.send_file.await_args.args[1].data), ((901, "like this"), b"\xff\xd8"))


class DiscordTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "discord", "u9", "private:u9"

    def made_space(self):
        self.api = SimpleNamespace(redact=str, send_message=mock.AsyncMock(return_value={"id": "70"}), create_dm=mock.AsyncMock(return_value="dm9"), add_reaction=mock.AsyncMock(return_value=None))
        space = discord.DiscordSpace("t", settings=discord.Settings(None), api=self.api)
        space.self_id = "1"
        return space

    def stranger(self, text):
        self.receives(content=text)

    def receives(self, **message):
        self.space._on_message({"id": "5", "channel_id": "dm9", "author": {"id": "u9", "username": "lin"}, "mentions": [], "attachments": []} | message)

    def sent(self):
        return self.api.send_message.await_count

    def test_a_channel_is_in_its_server(self):
        self.do(lambda: self.space._remember_channel({"id": "c1", "name": "green"}, "Tea house", "g1"))
        self.do(lambda: self.receives(guild_id="g1", channel_id="c1", content="for everyone"))
        self.assertTrue(until(self.asking))
        self.assertEqual(self.own(f"/{self.asking()[0]}")["group"], "group:c1")
        self.answer(True)
        self.assertTrue(until(lambda: self.there("server:g1/group:c1") == ["for everyone"]))
        self.assertEqual([self.own(path)["name"] for path in ("/server:g1", "/server:g1/group:c1")], ["Tea house", "#green"])
        number = self.call(self.ada, f"{self.S}/server:g1/group:c1/1", "react", emoji="+1")
        self.assertTrue(until(lambda: self.call(self.ada, f"{self.S}/server:g1/group:c1/1", "read", act=number)["state"] == "done"))
        self.api.add_reaction.assert_awaited_once_with("c1", "5", "+1")


class FeishuTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "feishu", "ou_9", "private:ou_9"

    def made_space(self):
        self.api = SimpleNamespace(send_text=mock.AsyncMock(return_value={"message_id": "om_out"}))
        space = feishu.FeishuSpace("cli", app_secret="fixture-only", settings=feishu.Settings(None), api=self.api, events=SimpleNamespace())
        space.self_id = "ou_bot"
        return space

    def stranger(self, text):
        self.space._on_event({"schema": "2.0", "header": {"event_type": "im.message.receive_v1", "event_id": "ev_1"}, "event": {
            "sender": {"sender_id": {"open_id": "ou_9"}, "sender_type": "user"},
            "message": {"message_id": "om_1", "chat_id": "oc_1", "chat_type": "p2p", "message_type": "text", "content": json.dumps({"text": text}), "mentions": []}}})

    def sent(self):
        return self.api.send_text.await_count


class QQTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "qq", "55", "private:55"

    def made_space(self):
        space = QQSpace("ws://127.0.0.1:1")
        self.calls, space.self_id = [], "1"

        async def call(action, params):
            self.calls.append((action, params))
            return {"status": "ok", "data": {"message_id": 700 + len(self.calls)}}

        space._call = call
        return space

    def stranger(self, text):
        self.space._on_message({"post_type": "message", "message_type": "private", "user_id": 55, "message_id": 4, "sender": {"nickname": "Lin"}, "message": [{"type": "text", "data": {"text": text}}]})

    def sent(self):
        return len(self.calls)


class DingTalkTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "dingtalk", "lin", "private:cid-1"

    def made_space(self):
        self.reply = mock.AsyncMock(return_value=None)
        return DingTalkSpace(SimpleNamespace(reply=self.reply), clock=lambda: 10)

    def stranger(self, text):
        self.space.receive("d1", {"conversationType": "1", "conversationId": "cid-1", "senderId": "lin", "senderNick": "Lin", "chatbotUserId": "robot", "msgId": "m1", "msgtype": "text",
                                  "text": {"content": text}, "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=x", "sessionWebhookExpiredTime": 20_000})

    def sent(self):
        return self.reply.await_count

    def test_a_file_cannot_be_sent(self):
        """The platform takes text here, and that is said."""
        self.everyone()
        self.do(lambda: self.stranger("hi"))
        self.assertTrue(until(lambda: self.there(self.WHERE)))
        file = self.ada.chats.keep("a.png", "image/png", b"\x89PNG")
        message = self.sends(f"/{self.WHERE}/1", "reply", content={"blocks": [{"type": "resource_link", "uri": f"attachment:{file['id']}", "name": "a.png", "mimeType": "image/png"}]})
        self.assertEqual((message["state"], self.sent()), ("not sent", 0))
        self.assertIn("a.png", message["reason"])


class MatrixTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "matrix", "@lin:example.org", "!tea:example.org"

    def made_space(self):
        self.api = SimpleNamespace(base="https://example.org", send=mock.AsyncMock(return_value="$out"))
        space = MatrixChannel(self.api, "@bot:example.org", self.owner, self.folder)
        space.joined.add("!tea:example.org")
        space.online = True
        return space

    def stranger(self, text):
        self.space.receive("!tea:example.org", {"event_id": "$1", "type": "m.room.message", "sender": "@lin:example.org", "content": {"msgtype": "m.text", "body": text}}, set())

    def sent(self):
        return self.api.send.await_count

    def which(self):
        return {"people": [], "groups": ["!tea:example.org"]}


class EmailTests(Strangers, PlatformCase):
    KIND, STRANGER_, WHERE = "email", "ada@example.net", "private:ada@example.net"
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

    async def mail(self, text, by="Ada <ADA@example.net>", cc=None):
        await self.space.poll_once()  # what is there already is told to nobody
        number = len(self.mails) + 1
        copy = f"Cc: {cc}\r\n" if cc else ""
        self.mails[number] = f"From: {by}\r\nTo: me@example.org\r\n{copy}Subject: Tea\r\nMessage-ID: <{number}@example.net>\r\n\r\n{text}".encode()
        await self.space.poll_once()

    def stranger(self, text):
        return self.mail(text)

    def sent(self):
        return self.smtp.send_message.call_count

    def test_mail_with_one_other_person_and_with_more(self):
        self.everyone()
        self.do(lambda: self.mail("only for you"))
        self.do(lambda: self.mail("for both", cc="bob@example.net"))
        [folder] = self.space.mailbox.list_folders()["folders"]
        name = f"folder:{folder['id']}" if ":" not in folder["id"] else folder["id"]
        self.assertTrue(until(lambda: self.there(self.WHERE) and self.there(name)))
        self.assertEqual(["only for you" in self.there(self.WHERE)[0], "for both" in self.there(name)[0]], [True, True])
        self.assertEqual(self.own(f"/{name}/1")["sender"], self.own(f"/{self.WHERE}/1")["sender"])  # the same participant in both

        self.assertEqual(self.sends(f"/{self.WHERE}", "send", content={"text": "Thanks"})["state"], "sent")
        letter, = self.smtp.send_message.call_args.args
        self.assertEqual([str(letter[field]) for field in ("To", "Subject", "In-Reply-To")], ["ada@example.net", "Re: Tea", "<1@example.net>"])
        refused = self.sends(f"/{name}", "send", content={"text": "all"})
        self.assertIn("A folder is nobody", refused["reason"])
        self.assertEqual((refused["state"], self.sent()), ("not sent", 1))

    def test_a_letter_to_an_address(self):
        """It is a program of the account, and whom it is to is admitted by it."""
        number = self.call(self.ada, self.S, "send_email", to="Bob@example.net", subject="Tea", body="Shall we?")
        self.assertTrue(until(lambda: self.call(self.ada, self.S, "read", act=number)["state"] == "done"))
        self.assertEqual(self.smtp.send_message.call_args.kwargs["to_addrs"], ["Bob@example.net"])
        self.do(lambda: self.mail("Yes", by="bob@example.net"))
        self.assertTrue(until(lambda: self.there("private:bob@example.net")))
        self.assertEqual(self.asking(), [])


class GitHubTests(PlatformCase):
    KIND = "github"
    WHERE = "repository:acme%2Fapp/thread:acme%2Fapp#7"

    def made_space(self):
        self.written, self.comments = [], []
        self.settings = github.Settings(None)
        space = github.GitHubSpace(settings=self.settings, repos="acme/app", gh=self.gh, clock=lambda: datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc))
        self.updated = None
        return space

    def gh(self, args, body=None):
        first = args[0]
        if first == "user":
            return {}, {"login": "octo"}
        if first == "-X":
            self.written.append((args[2], body))
            return {}, {"html_url": "https://github.com/acme/app/issues/7#issuecomment-9", "created_at": "2026-12-01T10:30:00Z"}
        if "/issues?" in first and self.updated:
            return {}, [{"number": 7, "title": "Broken", "updated_at": self.updated, "created_at": "2026-12-01T09:30:00Z", "html_url": "https://github.com/acme/app/issues/7", "state": "open",
                         "url": "https://api.github.com/repos/acme/app/issues/7", "user": {"login": "lin", "type": "User"}, "comments": len(self.comments), "body": "It broke"}]
        if "/comments" in first:
            return {}, list(self.comments)
        return {}, []

    def polls(self, updated=None):
        self.updated = updated
        rows, _ = self.space._take()
        for row in rows:
            self.space._record(row)

    def stranger(self, text):
        self.comments = [{"id": 2, "created_at": "2026-12-01T09:50:00Z", "body": text, "user": {"login": "lin", "type": "User"}, "html_url": "https://github.com/acme/app/issues/7#issuecomment-2"}]
        self.polls()
        self.polls("2026-12-01T10:00:00Z")

    def sent(self):
        return len(self.written)

    test_a_stranger_does_not_come_in = Strangers.test_a_stranger_does_not_come_in

    def test_what_is_written_there_is_a_program_of_the_issue(self):
        self.everyone()
        self.do(lambda: self.stranger("Is it fixed?"))
        self.assertTrue(until(lambda: self.there(self.WHERE) == ["Is it fixed?"]))
        self.assertEqual([self.own(path)["name"] for path in ("/repository:acme%2Fapp", f"/{self.WHERE}")], ["acme/app", "#7 Broken"])
        self.assertNotIn("send", self.ada.world.programs(self.ada.world.resolve(f"{self.S}/{self.WHERE}")))
        path = f"{self.S}/{self.WHERE}"
        number = self.call(self.ada, path, "comment", text="Yes")
        self.assertTrue(until(lambda: self.call(self.ada, path, "read", act=number)["state"] == "done"), self.call(self.ada, path, "read", act=number))
        self.assertEqual(self.written, [("repos/acme/app/issues/7/comments", {"body": "Yes"})])


class WatchTests(PlatformCase):
    """Nobody speaks there: what is told are news of what they are of."""

    KIND = "wandb"

    def made_space(self):
        return feed.WatchSpace(SimpleNamespace(namespace="wandb", event="wandb.run", poll=60, event_line="", item_line="", login_text="", problem=None), settings=feed.Settings(None))

    def test_news_of_a_run(self):
        self.assertNotIn("send", self.ada.world.programs(self.ada.world.resolve(self.S)))
        item = feed.Item("k1", [{"kind": "project", "id": "ji/paint", "name": "paint"}, {"kind": "run", "id": "ji/paint/r2", "name": "r2"}], "W&B paint: run r2 crashed", {"url": "https://wandb.ai/ji/paint/runs/r2"})
        self.do(lambda: self.space._record(item))
        path = "/project:ji%2Fpaint/run:ji%2Fpaint%2Fr2"
        self.assertTrue(until(lambda: "project:ji%2Fpaint" in self.names(self.ada, self.S) and self.names(self.ada, f"{self.S}/project:ji%2Fpaint")))
        self.assertEqual([(one["text"], one["url"]) for one in self.own(path)["news"]], [("W&B paint: run r2 crashed", "https://wandb.ai/ji/paint/runs/r2")])


class DeclaredTests(unittest.TestCase):
    def test_what_can_be_done_there_is_a_program_of_what_it_is_done_with(self):
        """By the vocabularies that the spaces have: what is for the login, for a frontend, or for sending a message is no program of its own."""
        kinds = channels.kinds()[0]
        spaces = {"slack": slack, "telegram": telegram, "discord": discord, "feishu": feishu, "qq": qq, "dingtalk": dingtalk, "matrix": matrix, "email": email}
        found = {kind: {of: sorted(programs) for of, programs in channels.for_the_world(kinds[kind], space.VOCABULARY)["programs"].items()} for kind, space in spaces.items()}
        found["github"] = {of: sorted(programs) for of, programs in channels.for_the_world(kinds["github"], github.build_vocabulary())["programs"].items()}
        self.assertEqual(found, {
            "slack": {"chat": ["read_history"], "message": ["react"]}, "telegram": {}, "discord": {"message": ["react"]}, "qq": {}, "dingtalk": {}, "matrix": {},
            "feishu": {"chat": ["send_card", "stream_start"], "message": ["react", "reply_card", "unreact"], "card": ["stream_finish", "stream_update"]},
            "email": {"": ["create_draft", "list_folders", "send_email"], "folder": ["search_mailbox"], "message": ["mark_read", "move_folder", "read_message"]},
            "github": {"repository": ["file", "search", "tree"], "thread": ["comment", "mark_read", "read", "reply"]}})

    def test_strangers_are_asked_about_at_first_on_every_platform(self):
        """As it was before there were objects of the App for them: whoever writes first waits for a participant. On those with lists, only those come in who are on them, or ask."""
        kinds, problems = channels.kinds()
        self.assertEqual(problems, {})
        speak = {kind for kind, one in kinds.items() if one["messages"]}
        self.assertEqual(speak, {"slack", "telegram", "discord", "feishu", "qq", "dingtalk", "matrix", "email", "github"})
        for kind in sorted(speak):
            with self.subTest(kind):
                ways, lists = channels.admitted_by(kinds[kind], {})
                self.assertEqual((ways, {what: list(one) for what, one in lists.items()}), ({"people": ASK_FIRST, "groups": ASK_FIRST}, {"people": [], "groups": []}))

    def test_a_repository_given_by_its_address_comes_in_by_the_name_its_comments_have(self):
        """What is watched and what is let in from the beginning are the same repositories, however they were given."""
        given = "Org/Plain, https://github.com/org/extra, https://github.com/Org/Url.git, github.com/org/short/"
        ways, lists = channels.admitted_by(channels.kinds()[0]["github"], {"repos": given})
        watched = [repo.lower() for repo in github.parse_repos(given)]
        self.assertEqual(([one["group"] for one in lists["groups"]], watched, ways["groups"]), (watched, ["org/plain", "org/extra", "org/url", "org/short"], ASK_FIRST))


del PlatformCase, TalkCase


if __name__ == "__main__":
    unittest.main()
