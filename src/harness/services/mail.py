"""A mailbox as an MCP server over stdio, standard library only. It searches the mailbox,
reads a message, lists the folders and writes a draft into the drafts folder; no tool sends
mail: the user sends a draft from their mail app.

    python -m harness.services.mail gmail          Gmail, as the Google account signed in to for
                                                   the server HARNESS_MCP_NAME (the sign-in is
                                                   kept in HARNESS_MCP_CREDENTIALS, mcp_oauth)
    python -m harness.services.mail imap ADDRESS   another mailbox over IMAP: MAIL_PASSWORD is its
                                                   password, or the app password it makes for mail
                                                   apps (QQ Mail's and 163's authorization code);
                                                   MAIL_IMAP_SERVER is its server when the one of
                                                   its domain is not known (SERVERS, imap.<domain>)

It signs in when it is initialized, so a refused password is said when the server is added.
Every call connects (TLS, port 993), does its work and logs out. A message's id is
"<uid>:<folder>". Folders are examined (read only) and messages fetched with BODY.PEEK:
nothing is marked as read.
"""

import email
import email.message
import email.policy
import email.utils
import html.parser
import imaplib
import io
import json
import os
import re
import ssl
import sys
import time
from base64 import b64decode, b64encode
from contextlib import contextmanager

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# The IMAP server of a mail domain; another domain's is imap.<domain>.
SERVERS = {
    "gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com",
    "qq.com": "imap.qq.com", "vip.qq.com": "imap.qq.com", "foxmail.com": "imap.qq.com",
    "163.com": "imap.163.com", "126.com": "imap.126.com", "yeah.net": "imap.yeah.net",
    "aliyun.com": "imap.aliyun.com", "sina.com": "imap.sina.com", "sohu.com": "imap.sohu.com",
    "icloud.com": "imap.mail.me.com", "me.com": "imap.mail.me.com", "mac.com": "imap.mail.me.com",
    "yahoo.com": "imap.mail.yahoo.com", "aol.com": "imap.aol.com", "fastmail.com": "imap.fastmail.com",
    "zoho.com": "imap.zoho.com", "gmx.com": "imap.gmx.com",
}
# The folders of a special use (RFC 6154), by their flag.
ROLES = {"\\Drafts": "drafts", "\\Sent": "sent", "\\Trash": "trash", "\\Junk": "junk", "\\All": "all",
         "\\Archive": "archive", "\\Flagged": "flagged"}
# What a mailbox that marks no folder calls its drafts.
DRAFTS = ("Drafts", "Draft", "草稿箱", "草稿夹", "INBOX.Drafts", "INBOX/Drafts")
# The most of a message fetched, and of its text given.
FETCH_LIMIT = 20_000_000
TEXT_LIMIT = 30_000
# imaplib.IMAP4_SSL; a test puts a fake here.
IMAP = imaplib.IMAP4_SSL

TOOLS = [
    {"name": "search_mail",
     "description": "Find messages in the mailbox, newest first: sender, recipients, date, subject and whether "
                    "each is unread. On Gmail `query` takes Gmail's search operators (from:, to:, subject:, is:unread, "
                    "newer_than:7d, has:attachment, in:sent, label:...) and searches all mail; elsewhere it matches "
                    "text in the messages of `folder`. Without a query: the newest messages of the folder.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"},
         "folder": {"type": "string", "description": "a folder of list_folders; default: the inbox (on Gmail, "
                                                     "with a query: all mail)"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}}},
     "annotations": {"title": "Search mail", "readOnlyHint": True, "openWorldHint": True}},
    {"name": "read_mail",
     "description": "One message: its headers, its text (an HTML message as text) and its attachments' names. "
                    "Reading it does not mark it as read.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "the message's id, as search_mail gives it"}}, "required": ["id"]},
     "annotations": {"title": "Read a message", "readOnlyHint": True, "openWorldHint": True}},
    {"name": "list_folders",
     "description": "The mailbox's folders (on Gmail: its labels), with the role of the special ones: inbox, "
                    "sent, drafts, trash, junk, all, archive, flagged.",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"title": "List folders", "readOnlyHint": True, "openWorldHint": True}},
    {"name": "create_draft",
     "description": "Write a draft into the mailbox's drafts folder; nothing is sent: the user reviews and sends "
                    "it from their mail app. With `reply_to` (a message's id) it answers that message: its sender "
                    "is the recipient unless `to` says otherwise, its subject gets Re:, and the draft joins its thread.",
     "inputSchema": {"type": "object", "properties": {
         "to": {"type": "string", "description": "recipients, separated by commas"},
         "subject": {"type": "string"}, "body": {"type": "string", "description": "plain text"},
         "cc": {"type": "string"}, "reply_to": {"type": "string", "description": "the id of the message it answers"}},
         "required": ["body"]},
     "annotations": {"title": "Write a draft", "readOnlyHint": False, "destructiveHint": False,
                     "idempotentHint": False, "openWorldHint": True}},
]


class ToolError(Exception):
    """A call that failed, said to the caller as the tool's error."""


# -- IMAP's forms --------------------------------------------------------------------------

def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def decode_folder(name: str) -> str:
    """A folder name as IMAP gives it, in modified UTF-7 (RFC 3501 5.1.3), as text."""
    def part(match):
        text = match.group(1)
        if not text:
            return "&"
        return b64decode(text.replace(",", "/") + "=" * (-len(text) % 4)).decode("utf-16-be")
    return re.sub(r"&([A-Za-z0-9+,]*)-", part, name)


def encode_folder(name: str) -> str:
    """A folder name in modified UTF-7, as IMAP takes it."""
    out, pending = [], []

    def flush():
        if pending:
            encoded = b64encode("".join(pending).encode("utf-16-be")).decode().rstrip("=").replace("/", ",")
            out.append(f"&{encoded}-")
            pending.clear()

    for char in name:
        if 0x20 <= ord(char) <= 0x7E:
            flush()
            out.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(out)


_LIST = re.compile(rb'\((?P<flags>[^)]*)\)\s+(?P<sep>"(?:[^"\\]|\\.)*"|NIL)\s*(?P<name>.*)$')


def _unquote(raw: bytes) -> str:
    raw = raw.strip()
    if raw.startswith(b'"') and raw.endswith(b'"') and len(raw) > 1:
        raw = re.sub(rb'\\(.)', rb'\1', raw[1:-1])
    return raw.decode("utf-8", errors="replace")


def _id(uid, folder) -> str:
    return f"{uid}:{folder}"


def _split_id(identifier) -> tuple:
    uid, _, folder = str(identifier or "").partition(":")
    if not uid.isdigit() or not folder:
        raise ToolError(f"{identifier!r} is not a message's id: search_mail gives them")
    return uid, folder


def _header(message, name) -> str:
    try:
        value = message[name]
    except (ValueError, IndexError, TypeError):   # a header the parser cannot read
        value = message.get_all(name, [""])[0] if hasattr(message, "get_all") else ""
    return " ".join(str(value or "").split())


def _date(text) -> str:
    try:
        return email.utils.parsedate_to_datetime(text).isoformat()
    except (TypeError, ValueError, IndexError):
        return str(text or "")


class _Text(html.parser.HTMLParser):
    """The text of an HTML message: blocks on lines of their own, scripts and styles left out."""
    BLOCKS = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "hr"}
    HIDDEN = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def text_of_html(markup: str) -> str:
    parser = _Text()
    parser.feed(markup)
    parser.close()
    text = re.sub(r"[ \t\r\f\v ]+", " ", "".join(parser.parts))
    return re.sub(r"\n[ \n]*\n", "\n\n", "\n".join(line.strip() for line in text.split("\n"))).strip()


def _content(part) -> str:
    try:
        return part.get_content()
    except (LookupError, ValueError, AssertionError):   # an unknown or wrong charset
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")


# -- the mailbox ---------------------------------------------------------------------------

class Mailbox:
    """One mailbox at `server`: signed in to with `password`, or with `sign_in(renew)` →
    (address, access token) for XOAUTH2 (Gmail)."""

    def __init__(self, server, address=None, password=None, sign_in=None, title=None):
        self.server, self.address, self.password, self.sign_in = server, address, password, sign_in
        self.title = title or address or server

    # connecting

    def _authenticate(self, imap):
        if self.sign_in is None:
            if not self.password:
                raise ToolError(f"{self.title}: no password is set (MAIL_PASSWORD): give it the app password "
                                "the mailbox makes for mail apps")
            try:
                imap.login(self.address, self.password)
            except imaplib.IMAP4.error as error:
                raise ToolError(f"{self.title} refused the password ({_reason(error)}): give it the app password the "
                                "mailbox makes for mail apps (QQ Mail and 163 call it an authorization code), with "
                                "IMAP switched on in its settings") from None
            return
        for renew in (False, True):
            try:
                address, token = self.sign_in(renew)
            except Exception as error:  # noqa: BLE001 - the sign-in's own words say what to do
                raise ToolError(str(error)) from None
            self.address = address
            sent = []

            def answer(challenge, line=f"user={address}\x01auth=Bearer {token}\x01\x01".encode()):
                sent.append(challenge)
                return line if len(sent) == 1 else b""   # an error comes as a challenge: answer it empty
            try:
                imap.authenticate("XOAUTH2", answer)
                return
            except imaplib.IMAP4.error as error:
                if renew:
                    raise ToolError(f"{self.title} refused the sign-in ({_reason(error)}): sign in to it again") from None

    @contextmanager
    def session(self):
        try:
            imap = IMAP(self.server, 993, ssl_context=ssl.create_default_context(), timeout=30)
        except (OSError, imaplib.IMAP4.error) as error:
            raise ToolError(f"could not reach {self.server}: {error}") from None
        try:
            self._authenticate(imap)
            try:
                kind, data = imap.capability()
                if kind == "OK" and data and data[-1]:
                    imap.capabilities = tuple(data[-1].decode("ascii", errors="replace").upper().split())
            except imaplib.IMAP4.error:
                pass
            if "ID" in imap.capabilities:   # 163 and 126 serve only a client that says who it is (RFC 2971)
                try:
                    imap.xatom("ID", '("name" "The Harness" "version" "1")')
                except imaplib.IMAP4.error:
                    pass
            yield imap
        except (OSError, ssl.SSLError) as error:
            raise ToolError(f"{self.server}: the connection failed: {error}") from None
        except imaplib.IMAP4.error as error:
            raise ToolError(f"{self.server}: {_reason(error)}") from None
        finally:
            try:
                imap.logout()
            except (OSError, imaplib.IMAP4.error):
                pass

    def check(self) -> None:
        """Sign in once (and out): a ToolError says why it could not."""
        with self.session():
            pass

    # folders

    def _folders(self, imap) -> list:
        kind, data = imap.list()
        if kind != "OK":
            raise ToolError(f"{self.server} did not list its folders")
        found = []
        for item in data or ():
            line, literal = (item[0], item[1]) if isinstance(item, tuple) else (item, None)
            match = _LIST.match((line or b"").strip())
            if not match:
                continue
            flags = match["flags"].decode("ascii", errors="replace").split()
            if any(flag.lower() in ("\\noselect", "\\nonexistent") for flag in flags):
                continue
            raw = literal.decode("utf-8", errors="replace") if literal is not None else _unquote(match["name"])
            name = decode_folder(raw)
            role = "inbox" if name.upper() == "INBOX" else next(
                (ROLES[flag] for flag in flags if flag in ROLES), None)
            found.append({"name": "INBOX" if role == "inbox" else name, "role": role})
        return found

    def _role(self, imap, role):
        folders = self._folders(imap)
        found = next((folder["name"] for folder in folders if folder["role"] == role), None)
        if found is None and role == "drafts":
            names = {folder["name"]: folder["name"] for folder in folders}
            found = next((names[name] for name in DRAFTS if name in names), None)
        return found

    def _select(self, imap, folder):
        kind, data = imap.select(_quote(encode_folder(folder)), readonly=True)
        if kind != "OK":
            raise ToolError(f"no folder {folder!r} here: list_folders gives them")

    # messages

    def _search(self, imap, key=None, value=None) -> list:
        if key is None:
            kind, data = imap.uid("SEARCH", "ALL")
        elif value.isascii():
            kind, data = imap.uid("SEARCH", key, _quote(value))
        else:   # a query in another script goes as a UTF-8 literal
            imap.literal = value.encode("utf-8")
            kind, data = imap.uid("SEARCH", "CHARSET", "UTF-8", key)
        if kind != "OK":
            raise ToolError(f"{self.server} did not search: {_reason(data)}")
        return [int(uid) for uid in b" ".join(part for part in data if part).split() if uid.isdigit()]

    def _fetch(self, imap, uids, what) -> dict:
        """{uid: (the fetch's own items, the literal)} of a UID FETCH of `uids`."""
        kind, data = imap.uid("FETCH", ",".join(map(str, uids)), what)
        if kind != "OK":
            raise ToolError(f"{self.server} did not fetch: {_reason(data)}")
        found = {}
        for index, item in enumerate(data or ()):
            if not isinstance(item, tuple):
                continue
            items = item[0] + (data[index + 1] if index + 1 < len(data) and isinstance(data[index + 1], bytes) else b"")
            uid = re.search(rb"UID (\d+)", items)
            if uid:
                found[int(uid[1])] = (items.decode("utf-8", errors="replace"), item[1])
        return found

    def search(self, query="", folder="", limit=20) -> dict:
        try:
            limit = max(1, min(int(limit or 20), 50))
        except (TypeError, ValueError):
            raise ToolError("limit is a number from 1 to 50") from None
        query, folder = str(query or "").strip(), str(folder or "").strip()
        with self.session() as imap:
            gmail = "X-GM-EXT-1" in imap.capabilities
            if not folder:
                folder = (self._role(imap, "all") if gmail and query else None) or "INBOX"
            self._select(imap, folder)
            uids = self._search(imap, *(() if not query else ("X-GM-RAW", query) if gmail else ("TEXT", query)))
            newest = sorted(uids)[-limit:][::-1]
            fetched = self._fetch(imap, newest, "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS "
                                                "(FROM TO CC SUBJECT DATE)])") if newest else {}
        messages = []
        for uid in newest:
            if uid not in fetched:
                continue
            items, raw = fetched[uid]
            message = email.message_from_bytes(raw or b"", policy=email.policy.default)
            flags = re.search(r"FLAGS \(([^)]*)\)", items)
            messages.append({"id": _id(uid, folder), "from": _header(message, "from"), "to": _header(message, "to"),
                             "subject": _header(message, "subject"), "date": _date(_header(message, "date")),
                             "unread": "\\Seen" not in (flags[1].split() if flags else ())})
        return {"folder": folder, "found": len(uids), "messages": messages}

    def read(self, identifier) -> dict:
        uid, folder = _split_id(identifier)
        with self.session() as imap:
            self._select(imap, folder)
            fetched = self._fetch(imap, [uid], f"(UID BODY.PEEK[]<0.{FETCH_LIMIT}>)")
        if int(uid) not in fetched:
            raise ToolError(f"no message {identifier}: it was moved or deleted; search again")
        message = email.message_from_bytes(fetched[int(uid)][1] or b"", policy=email.policy.default)
        body = message.get_body(preferencelist=("plain", "html"))
        text = "" if body is None else _content(body)
        if body is not None and body.get_content_type() == "text/html":
            text = text_of_html(text)
        attachments = [{"name": part.get_filename() or "", "type": part.get_content_type(),
                        "size": len(part.get_payload(decode=True) or b"")} for part in message.iter_attachments()]
        return {"id": identifier, "folder": folder, "from": _header(message, "from"), "to": _header(message, "to"),
                "cc": _header(message, "cc"), "date": _date(_header(message, "date")),
                "subject": _header(message, "subject"), "text": text[:TEXT_LIMIT], "truncated": len(text) > TEXT_LIMIT,
                "attachments": attachments}

    def folders(self) -> dict:
        with self.session() as imap:
            return {"folders": self._folders(imap)}

    def draft(self, to="", subject="", body="", cc="", reply_to="") -> dict:
        to, subject, cc = str(to or "").strip(), str(subject or "").strip(), str(cc or "").strip()
        draft = email.message.EmailMessage(policy=email.policy.SMTP)
        with self.session() as imap:
            if reply_to:
                uid, folder = _split_id(reply_to)
                self._select(imap, folder)
                fetched = self._fetch(imap, [uid], "(UID BODY.PEEK[HEADER.FIELDS (FROM REPLY-TO SUBJECT MESSAGE-ID "
                                                   "REFERENCES)])")
                if int(uid) not in fetched:
                    raise ToolError(f"no message {reply_to}: it was moved or deleted; search again")
                original = email.message_from_bytes(fetched[int(uid)][1] or b"", policy=email.policy.default)
                to = to or _header(original, "reply-to") or _header(original, "from")
                if not subject:
                    subject = _header(original, "subject")
                    subject = subject if subject.lower().startswith("re:") else f"Re: {subject}".strip()
                answered = _header(original, "message-id")
                if answered:
                    draft["In-Reply-To"] = answered
                    draft["References"] = " ".join(filter(None, [_header(original, "references"), answered]))
            if not to:
                raise ToolError("to whom: give `to`, or `reply_to` a message to answer")
            drafts = self._role(imap, "drafts")
            if drafts is None:
                raise ToolError(f"{self.title} has no drafts folder")
            try:
                draft["From"] = self.address
                draft["To"] = to
                if cc:
                    draft["Cc"] = cc
                draft["Subject"] = subject
                draft["Date"] = email.utils.formatdate(localtime=True)
                draft["Message-ID"] = email.utils.make_msgid(domain=(self.address or "").rpartition("@")[2] or None)
                draft.set_content(str(body or ""))
                data = draft.as_bytes()
            except (ValueError, TypeError) as error:
                raise ToolError(f"the draft cannot be written: {error}") from None
            kind, answer = imap.append(_quote(encode_folder(drafts)), "(\\Draft \\Seen)",
                                       imaplib.Time2Internaldate(time.time()), data)
            if kind != "OK":
                raise ToolError(f"{self.server} did not keep the draft: {_reason(answer)}")
        return {"saved": True, "folder": drafts, "to": to, "cc": cc, "subject": subject}

    def call(self, name, arguments) -> dict:
        if name == "search_mail":
            return self.search(arguments.get("query"), arguments.get("folder"), arguments.get("limit", 20))
        if name == "read_mail":
            return self.read(arguments.get("id"))
        if name == "list_folders":
            return self.folders()
        if name == "create_draft":
            return self.draft(arguments.get("to"), arguments.get("subject"), arguments.get("body"),
                              arguments.get("cc"), arguments.get("reply_to"))
        raise ToolError(f"no tool {name!r}")


def _reason(error) -> str:
    if isinstance(error, (list, tuple)):
        error = b" ".join(part for part in error if isinstance(part, bytes))
    if isinstance(error, imaplib.IMAP4.error) and error.args:
        error = error.args[0]
    if isinstance(error, bytes):
        error = error.decode("utf-8", errors="replace")
    return " ".join(str(error).split())[:300] or "no reason given"


# -- MCP over stdio ------------------------------------------------------------------------

class Server:
    """The MCP side: initialize (which signs in once), tools/list and tools/call."""

    def __init__(self, mailbox: Mailbox):
        self.mailbox = mailbox

    def handle(self, message):
        if isinstance(message, list):
            answers = [answer for answer in map(self.handle, message) if answer is not None]
            return answers or None
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            return None if isinstance(message, dict) and "method" not in message else \
                _error(message.get("id") if isinstance(message, dict) else None, -32600, "not a JSON-RPC request")
        method, params, has_id = message["method"], message.get("params") or {}, "id" in message
        try:
            result = self._request(method, params if isinstance(params, dict) else {})
        except ToolError as error:
            return _error(message.get("id"), -32000, str(error)) if has_id else None
        except LookupError as error:
            return _error(message.get("id"), -32601, str(error)) if has_id else None
        return {"jsonrpc": "2.0", "id": message["id"], "result": result} if has_id else None

    def _request(self, method, params):
        if method == "initialize":
            self.mailbox.check()
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "the-harness-mail", "title": self.mailbox.title, "version": "1"}}
        if method == "ping" or method.startswith("notifications/"):
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments") or {}
            if name not in {tool["name"] for tool in TOOLS}:
                raise LookupError(f"no tool {name!r}")
            try:
                result = self.mailbox.call(name, arguments if isinstance(arguments, dict) else {})
            except ToolError as error:
                return {"content": [{"type": "text", "text": str(error)}], "isError": True}
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}],
                    "structuredContent": result, "isError": False}
        raise LookupError(f"method not found: {method}")


def _error(identifier, code, text) -> dict:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": text}}


def serve(server: Server, stdin, stdout) -> None:
    """Answer the messages of `stdin` (one a line) on `stdout` until it ends."""
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            answer = server.handle(json.loads(line))
        except ValueError as error:
            answer = _error(None, -32700, f"parse error: {error}")
        if answer is not None:
            stdout.write(json.dumps(answer, ensure_ascii=False) + "\n")
            stdout.flush()


def mailbox(argv, environ) -> Mailbox:
    """The mailbox the command line names (see the module's text)."""
    if argv[:1] == ["gmail"] and len(argv) == 1:
        from pathlib import Path

        from ..settings import Credentials
        from . import mcp_oauth

        name, folder = environ.get("HARNESS_MCP_NAME"), environ.get("HARNESS_MCP_CREDENTIALS")
        if not name or not folder:
            raise SystemExit("gmail: HARNESS_MCP_NAME and HARNESS_MCP_CREDENTIALS name its sign-in")
        credentials, bearer = Credentials(Path(folder)), None

        def sign_in(renew):
            nonlocal bearer
            bearer = bearer or mcp_oauth.Bearer(name, credentials)
            token = bearer(renew=renew)["Authorization"].removeprefix("Bearer ")
            account = mcp_oauth.state(name, credentials).get("account")
            if not account:
                raise ToolError(f"{name}: who signed in is not known: sign in to it again")
            return account, token

        return Mailbox(environ.get("MAIL_IMAP_SERVER") or "imap.gmail.com", sign_in=sign_in, title="Gmail")
    if argv[:1] == ["imap"] and len(argv) == 2 and "@" in argv[1]:
        address = argv[1].strip()
        domain = address.rpartition("@")[2].lower()
        return Mailbox(environ.get("MAIL_IMAP_SERVER") or SERVERS.get(domain) or f"imap.{domain}", address=address,
                       password=environ.get("MAIL_PASSWORD"))
    raise SystemExit("usage: python -m harness.services.mail gmail | imap ADDRESS")


def main(argv=None) -> int:
    server = Server(mailbox(sys.argv[1:] if argv is None else argv, os.environ))
    serve(server, io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"),
          io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
