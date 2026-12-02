"""A mailbox as an MCP server (services/mail.py) against a fake IMAP server: Gmail signed in
to with XOAUTH2, another mailbox with its app password; nothing marked as read, a draft put
in the drafts folder and nothing sent."""
import email.message
import email.policy
import imaplib
import io
import json
import re
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness.services import mail


def message(uid, sender, subject, text=None, html=None, attachment=None, reply_to=None, message_id=None):
    built = email.message.EmailMessage()
    built["From"], built["To"], built["Subject"] = sender, "me@example.com", subject
    built["Date"] = f"Mon, {uid} Dec 2026 10:00:00 +0000"
    built["Message-ID"] = message_id or f"<m{uid}@example.com>"
    if reply_to:
        built["Reply-To"] = reply_to
    if html:
        built.set_content(html, subtype="html")
    else:
        built.set_content(text or "")
    if attachment:
        built.add_attachment(b"%PDF-1.4 ...", maintype="application", subtype="pdf", filename=attachment)
    return built.as_bytes()


class World:
    """What the fake server holds and what was asked of it."""

    def __init__(self, capabilities, folders, messages, password=None, tokens=()):
        self.capabilities, self.folders, self.messages = capabilities, folders, messages
        self.password, self.tokens = password, set(tokens)
        self.selects, self.searches, self.fetches, self.appended, self.said, self.auth = [], [], [], [], [], []

    def connect(self, server, port, **options):
        self.server = (server, port, bool(options.get("ssl_context")))
        return Imap(self)


def _unquote(text):
    return re.sub(r'\\(.)', r'\1', text[1:-1]) if text.startswith('"') else text


class Imap:
    """imaplib.IMAP4_SSL as the mailbox uses it."""

    def __init__(self, world):
        self.world, self.literal, self.selected = world, None, None
        self.capabilities = tuple(world.capabilities)

    def login(self, user, password):
        if password != self.world.password:
            raise imaplib.IMAP4.error("b'[AUTHENTICATIONFAILED] Invalid credentials'")
        self.world.auth.append(("LOGIN", user))
        return "OK", [b"logged in"]

    def authenticate(self, mechanism, answer):
        line = answer(b"")
        self.world.auth.append((mechanism, line))
        if line.split(b"Bearer ")[-1].rstrip(b"\x01") not in self.world.tokens:
            answer(b'{"status":"400"}')   # Gmail's error challenge, answered empty
            raise imaplib.IMAP4.error("AUTHENTICATE failed.")
        return "OK", [b"authenticated"]

    def capability(self):
        return "OK", [" ".join(self.world.capabilities).encode()]

    def xatom(self, name, *args):
        self.world.said.append((name, *args))
        return "OK", [b"ID completed"]

    def list(self):
        return "OK", [f'({flags}) "/" "{name}"'.encode() for flags, name in self.world.folders]

    def select(self, mailbox, readonly=False):
        name = _unquote(mailbox)
        self.world.selects.append((name, readonly))
        if name not in self.world.messages:
            return "NO", [b"no such mailbox"]
        self.selected = name
        return "OK", [str(len(self.world.messages[name])).encode()]

    def uid(self, command, *args):
        box = self.world.messages[self.selected]
        if command == "SEARCH":
            literal, self.literal = self.literal, None
            self.world.searches.append((args, literal))
            return "OK", [" ".join(str(uid) for uid in sorted(box)).encode()]
        uids, what = args
        self.world.fetches.append(what)
        data = []
        for uid in [int(uid) for uid in uids.split(",")]:
            if uid not in box:
                continue
            flags, raw = box[uid]
            body = raw if "BODY.PEEK[]" in what else raw.split(b"\n\n")[0] + b"\r\n\r\n"
            if uid % 2:   # FLAGS after the literal, as some servers send it
                data += [(f"{uid} (UID {uid} BODY[] {{{len(body)}}}".encode(), body), f" FLAGS ({flags}))".encode()]
            else:
                data += [(f"{uid} (UID {uid} FLAGS ({flags}) BODY[] {{{len(body)}}}".encode(), body), b")"]
        return "OK", data

    def append(self, mailbox, flags, date, data):
        self.world.appended.append((_unquote(mailbox), flags, data))
        return "OK", [b"APPEND completed"]

    def logout(self):
        return "BYE", [b"bye"]


def gmail_world():
    return World(("IMAP4REV1", "X-GM-EXT-1", "AUTH=XOAUTH2"),
                 [("\\HasNoChildren", "INBOX"), ("\\HasChildren \\Noselect", "[Gmail]"),
                  ("\\All \\HasNoChildren", "[Gmail]/All Mail"), ("\\Drafts \\HasNoChildren", "[Gmail]/Drafts")],
                 {"INBOX": {7: ("\\Seen", message(7, "Bob <bob@example.com>", "Lunch"))},
                  "[Gmail]/All Mail": {5: ("\\Seen", message(5, "Alice <alice@example.com>", "发票 November")),
                                       6: ("", message(6, "Alice <alice@example.com>", "发票 December"))},
                  "[Gmail]/Drafts": {}},
                 tokens={b"fresh"})


def qq_world():
    newsletter = message(11, "News <news@example.com>", "Weekly", attachment="report.pdf",
                         html="<html><head><style>p{}</style></head><body><p>Hello&nbsp;there</p>"
                              "<script>x()</script><p>Second</p></body></html>")
    question = message(12, "Carol <carol@example.com>", "A question", text="Can we meet?",
                       reply_to="carol.work@example.com", message_id="<q12@example.com>")
    return World(("IMAP4REV1", "ID", "AUTH=LOGIN"),
                 [("\\HasNoChildren", "INBOX"), ("\\HasNoChildren", mail.encode_folder("草稿箱")),
                  ("\\HasNoChildren", mail.encode_folder("已发送"))],
                 {"INBOX": {11: ("", newsletter), 12: ("\\Seen", question)}, "草稿箱": {}, "已发送": {}},
                 password="auth-code")


class MailboxTests(TestCase):
    def use(self, world):
        patch = mock.patch.object(mail, "IMAP", world.connect)
        patch.start()
        self.addCleanup(patch.stop)
        return world

    def test_gmail_is_signed_in_to_with_its_token_renewed_once_and_searched_with_its_operators(self):
        world, renewals = self.use(gmail_world()), []

        def sign_in(renew):
            renewals.append(renew)
            return "me@gmail.com", "fresh" if renew else "stale"

        gmail = mail.Mailbox("imap.gmail.com", sign_in=sign_in, title="Gmail")
        found = gmail.search("from:alice 发票 newer_than:30d", limit=10)
        self.assertEqual(world.server, ("imap.gmail.com", 993, True))
        self.assertEqual(renewals, [False, True])                    # the stale token refused: renewed once
        self.assertEqual(world.auth[-1], ("XOAUTH2", b"user=me@gmail.com\x01auth=Bearer fresh\x01\x01"))
        self.assertEqual(world.selects, [("[Gmail]/All Mail", True)])  # a query searches all mail, read only
        self.assertEqual(world.searches, [(("CHARSET", "UTF-8", "X-GM-RAW"), "from:alice 发票 newer_than:30d".encode())])
        self.assertEqual([(row["id"], row["subject"], row["unread"]) for row in found["messages"]],
                         [("6:[Gmail]/All Mail", "发票 December", True), ("5:[Gmail]/All Mail", "发票 November", False)])
        self.assertEqual(found["messages"][0]["from"], "Alice <alice@example.com>")
        self.assertTrue(all("PEEK" in what for what in world.fetches))  # nothing is marked as read
        # Without a query: the inbox's newest; ASCII words go quoted.
        self.assertEqual([row["subject"] for row in gmail.search()["messages"]], ["Lunch"])
        gmail.search("lunch")
        self.assertEqual(world.searches[-1], (("X-GM-RAW", '"lunch"'), None))
        # A sign-in that cannot be renewed says so.
        world.tokens.clear()
        with self.assertRaises(mail.ToolError) as refused:
            gmail.folders()
        self.assertIn("sign in to it again", str(refused.exception))

    def test_another_mailbox_signs_in_with_its_app_password_and_reads_without_marking_anything(self):
        world = self.use(qq_world())
        with self.assertRaises(mail.ToolError) as refused:
            mail.mailbox(["imap", "me@qq.com"], {"MAIL_PASSWORD": "my-qq-password"}).check()
        self.assertIn("authorization code", str(refused.exception))
        box = mail.mailbox(["imap", "me@qq.com"], {"MAIL_PASSWORD": "auth-code"})
        self.assertEqual(box.server, "imap.qq.com")
        box.check()
        self.assertIn(("ID", '("name" "The Harness" "version" "1")'), world.said)   # what 163 and 126 want
        self.assertEqual(mail.mailbox(["imap", "me@example.org"], {}).server, "imap.example.org")
        self.assertEqual(mail.mailbox(["imap", "me@example.org"], {"MAIL_IMAP_SERVER": "mail.example.org"}).server,
                         "mail.example.org")
        folders = box.folders()["folders"]
        self.assertEqual(folders, [{"name": "INBOX", "role": "inbox"}, {"name": "草稿箱", "role": None},
                                   {"name": "已发送", "role": None}])
        found = box.search(folder="INBOX")
        self.assertEqual([row["id"] for row in found["messages"]], ["12:INBOX", "11:INBOX"])
        read = box.read("11:INBOX")
        self.assertEqual((read["subject"], read["text"]), ("Weekly", "Hello there\n\nSecond"))
        self.assertEqual(read["attachments"], [{"name": "report.pdf", "type": "application/pdf", "size": 12}])
        self.assertTrue(all(readonly for _, readonly in world.selects))
        self.assertTrue(all("PEEK" in what for what in world.fetches))
        with self.assertRaises(mail.ToolError) as refused:
            box.read("99:INBOX")
        self.assertIn("search again", str(refused.exception))
        with self.assertRaises(mail.ToolError):
            box.read("not an id")
        with self.assertRaises(mail.ToolError) as refused:
            box.search(folder="Nowhere")
        self.assertIn("list_folders", str(refused.exception))

    def test_a_draft_answering_a_message_goes_into_the_drafts_folder_and_nothing_is_sent(self):
        world = self.use(qq_world())
        box = mail.mailbox(["imap", "me@qq.com"], {"MAIL_PASSWORD": "auth-code"})
        saved = box.draft(body="Yes, Tuesday works.", reply_to="12:INBOX")
        self.assertEqual(saved, {"saved": True, "folder": "草稿箱", "to": "carol.work@example.com", "cc": "",
                                 "subject": "Re: A question"})
        folder, flags, data = world.appended[0]
        self.assertEqual((folder, flags), (mail.encode_folder("草稿箱"), "(\\Draft \\Seen)"))
        draft = email.message_from_bytes(data, policy=email.policy.default)
        self.assertEqual((draft["From"], draft["To"], draft["In-Reply-To"], draft["References"]),
                         ("me@qq.com", "carol.work@example.com", "<q12@example.com>", "<q12@example.com>"))
        self.assertEqual(draft.get_content().strip(), "Yes, Tuesday works.")
        with self.assertRaises(mail.ToolError):                      # no header slips in through a field
            box.draft(to="bob@example.com\r\nBcc: eve@example.com", body="hi")
        with self.assertRaises(mail.ToolError):
            box.draft(body="to nobody")
        self.assertEqual(len(world.appended), 1)
        # Gmail marks its drafts folder; a new message goes there too.
        gmail = self.use(gmail_world())
        mail.Mailbox("imap.gmail.com", sign_in=lambda renew: ("me@gmail.com", "fresh")).draft(
            to="bob@example.com", subject="Hi", body="Hello")
        self.assertEqual(gmail.appended[0][0], "[Gmail]/Drafts")

    def test_folder_names_go_in_modified_utf7_both_ways(self):
        self.assertEqual(mail.decode_folder("~peter/mail/&U,BTFw-/&ZeVnLIqe-"), "~peter/mail/台北/日本語")  # RFC 3501
        for name in ("台北", "Entwürfe", "a&b", "Sent Items", "草稿箱/工作 & 生活"):
            self.assertEqual(mail.decode_folder(mail.encode_folder(name)), name)
        self.assertEqual(mail.encode_folder("a&b"), "a&-b")


class ServerTests(TestCase):
    def test_it_speaks_mcp_signs_in_when_initialized_and_has_no_tool_that_sends(self):
        world = qq_world()
        server = mail.Server(mail.Mailbox("imap.qq.com", address="me@qq.com", password="wrong"))
        with mock.patch.object(mail, "IMAP", world.connect):
            refused = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertEqual(refused["error"]["code"], -32000)
            self.assertIn("refused the password", refused["error"]["message"])
            server.mailbox.password = "auth-code"
            out = io.StringIO()
            mail.serve(server, io.StringIO("\n".join(json.dumps(line) for line in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_mail", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "read_mail", "arguments": {"id": "x"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "send_mail", "arguments": {}}},
            ]) + "\nnot json\n"), out)
        answers = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([answer.get("id") for answer in answers], [1, 2, 3, 4, 5, None])
        self.assertEqual(answers[0]["result"]["protocolVersion"], "2025-06-18")
        tools = {tool["name"]: tool for tool in answers[1]["result"]["tools"]}
        self.assertEqual(set(tools), {"search_mail", "read_mail", "list_folders", "create_draft"})
        self.assertFalse(any("send" in name for name in tools))
        self.assertEqual([name for name, tool in tools.items() if not tool["annotations"]["readOnlyHint"]], ["create_draft"])
        self.assertEqual(answers[2]["result"]["structuredContent"]["messages"][0]["id"], "12:INBOX")
        self.assertTrue(answers[3]["result"]["isError"])
        self.assertEqual(answers[4]["error"]["code"], -32601)
        self.assertEqual(answers[5]["error"]["code"], -32700)

    def test_gmail_reads_its_sign_in_from_where_it_is_kept(self):
        with self.assertRaises(SystemExit):
            mail.mailbox(["gmail"], {})
        with self.assertRaises(SystemExit):
            mail.mailbox(["imap", "not-an-address"], {})
        import tempfile
        from pathlib import Path

        from harness.services import mcp_oauth
        from harness.settings import Credentials

        with tempfile.TemporaryDirectory() as folder:
            credentials = Credentials(Path(folder))
            credentials.keep(mcp_oauth.key("gmail"), json.dumps({"access_token": "t0k", "expires_at": None,
                                                                 "account": "me@gmail.com", "client": {}}))
            box = mail.mailbox(["gmail"], {"HARNESS_MCP_NAME": "gmail", "HARNESS_MCP_CREDENTIALS": folder})
            self.assertEqual((box.server, box.sign_in(False)), ("imap.gmail.com", ("me@gmail.com", "t0k")))
