"""Bounded previews of untrusted MIME and plain-text outbound messages."""

from email import policy
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid
from html.parser import HTMLParser
import re

from harness.sdk import space_media as media

# MIME parsing is lazy. A broken header, part or HTML fragment must not stall polling.
_PARSE_ERRORS = (MessageError, ValueError, LookupError, TypeError, AttributeError,
                 AssertionError, RecursionError, OverflowError)


def _safe_text(text: str) -> str:
    # Some legacy charsets decode to unpaired surrogates, which ASP cannot encode as UTF-8.
    return re.sub(r"[\ud800-\udfff]", "�", text)


class _HTMLText(HTMLParser):
    hidden = {"head", "script", "style", "title"}

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.depth += 1
        elif tag in {"br", "p", "div", "li", "tr", "hr"}:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if not self.depth:
            self.text.append(data)


def _body(message: EmailMessage) -> str:
    part = message.get_body(("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        parser = _HTMLText()
        parser.feed(text)
        parser.close()
        text = "".join(parser.text)
    return _safe_text(text.strip()[:16000])


def has_parts(raw: bytes) -> bool:
    """Whether a mail, of which this is the beginning, is made of parts, so that something may be attached to it."""
    try:
        return BytesParser(policy=policy.default).parsebytes(raw, headersonly=True).get_content_maintype() == "multipart"
    except _PARSE_ERRORS:
        return False


def _files(message: EmailMessage, cut: bool = False) -> list[dict]:
    """The attachments, as content blocks. One that is larger than a file may be, or cannot be read, is a text that says so,
    and so is the one at which a mail that was `cut` ends: only its beginning is there."""
    found = []
    parts = list(message.iter_attachments()) if message.is_multipart() else []
    ends = message.get_payload()[-1] if cut and message.is_multipart() and message.get_payload() else None
    for part in parts:
        name = _safe_text(" ".join(str(part.get_filename() or "attachment").split()))[:120]
        if part is ends:
            found.append({"type": "text", "text": media.NOT_GOT.format(name=name, why="the mail is too large, and neither is what is attached after it")})
            continue
        try:
            data = part.get_payload(decode=True) if not part.is_multipart() else part.get_payload(0).as_bytes()
        except _PARSE_ERRORS:
            data = None
        if not data or len(data) > media.LARGEST:
            found.append({"type": "text", "text": media.NOT_GOT.format(name=name, why="it is too large" if data else "it is empty or cannot be read")})
        else:
            found.append(media.block(media.File(name, part.get_content_type() if not part.is_multipart() else "message/rfc822", data)))
    if cut and (not parts or parts[-1] is not ends):
        found.append({"type": "text", "text": "The mail is too large: what is attached after its beginning was not got."})
    return found


def _people(message: EmailMessage, *names: str) -> list[tuple[str, str]] | None:
    """The address, in lower case, and the name of everybody in these headers; None if not all of them can be read."""
    try:
        found = [one for name in names for header in message.get_all(name, ()) for one in header.addresses]
        if any(not one.username or not one.domain for one in found):
            return None
        return [(_safe_text(one.addr_spec).lower(), _safe_text(one.display_name)) for one in found]
    except _PARSE_ERRORS:
        return None


def _only_other(message: EmailMessage, me: str) -> dict:
    """`other`: who wrote a message, if that is the only one besides `me` among those who wrote it, whom it is to and who has a copy."""
    writers, others = _people(message, "From"), _people(message, "To", "Cc")
    if not writers or others is None:
        return {}
    addresses = {address for address, _ in (*writers, *others)} - {me.lower()}
    return {"other": writers[0][0]} if addresses == {writers[0][0]} else {}


def parse_message(raw: bytes, me: str = "", cut: bool = False) -> dict:
    """Decode a possibly truncated IMAP fetch without following links or opening attachments. `cut`: more of the mail was
    asked for than its preview, and still it is not whole."""
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
    except _PARSE_ERRORS:
        message = EmailMessage()

    def header(name):
        try:
            return _safe_text(" ".join(str(message.get(name, "")).split())[:1024])
        except _PARSE_ERRORS:
            return ""

    try:
        body = _body(message)
    except _PARSE_ERRORS:
        body = ""
    try:
        files = _files(message, cut)
    except _PARSE_ERRORS:
        files = []
    return {
        **({"files": files} if files else {}),
        "message_id": header("Message-ID"), "from": header("From"), "to": header("To"), "cc": header("Cc"),
        "writer": dict(zip(("address", "name"), (_people(message, "From") or [("", "")])[0])), **_only_other(message, me),
        "subject": header("Subject"), "date": header("Date"),
        "thread_headers": {"in_reply_to": header("In-Reply-To"), "references": header("References")},
        "snippet": " ".join(body.split())[:320], "body": body,
    }


def _address(value: str) -> Address:
    try:
        address = Address(addr_spec=value)
    except _PARSE_ERRORS:
        raise ValueError("Expected one email address") from None
    if not value.isascii() or not address.username or not address.domain or address.addr_spec != value:
        raise ValueError("Expected one bare ASCII email address")
    return address


def answering(message: dict) -> dict:
    """The subject and the headers by which a mail is shown as the answer to a message that was parsed."""
    subject, id = message["subject"], message["message_id"]
    earlier = message["thread_headers"]["references"] or message["thread_headers"]["in_reply_to"]
    # A header that was cut or is odd is left out: a mail without it still arrives.
    ids = [one for one in f"{earlier} {id}".split() if re.fullmatch(r"<[^<>\s]+>", one) and one.isascii()]
    return {"subject": subject if re.match(r"(?i)re:", subject) else f"Re: {subject}".strip(),
            **({"in_reply_to": id, "references": " ".join(ids)} if id in ids else {})}


def compose(sender: str, to: str, subject: str, body: str, in_reply_to: str = "", references: str = "", files=()) -> EmailMessage:
    """Build the same message for IMAP APPEND and explicit SMTP submission."""
    origin = _address(sender)
    message = EmailMessage(policy=policy.SMTP.clone(cte_type="7bit"))
    message["From"] = origin
    message["To"] = _address(to)
    message["Subject"] = subject
    # Reject encoded words that would change the subject shown during approval.
    if message["Subject"] != subject or "\x00" in subject or "".join(subject.splitlines()) != subject:
        raise ValueError("Subject must be a single line of plain text")
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=origin.domain)
    if in_reply_to:
        message["In-Reply-To"], message["References"] = in_reply_to, references
    message.set_content(body)
    for file in files:
        kind, _, what = file.mime_type.partition("/")
        message.add_attachment(file.data, maintype=kind, subtype=what or "octet-stream", filename=file.name)
    return message
