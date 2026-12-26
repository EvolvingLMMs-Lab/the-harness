"""What a message has besides words, for the packages whose spaces are accounts on platforms.

A space hands on what came, and takes what is to be sent, as content blocks of the Agent Client Protocol, version 1: `text`, `image`, `audio` and `resource`, with
the content in the block itself. A verb that sends a message takes `text`, all of its words, and where the platform takes more, `blocks`, all of it in the order it was said (`message`).

Standard library only."""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, NamedTuple
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
import uuid

LARGEST = 20 * 1024 * 1024  # bytes of one file, in or out
NOT_GOT = "The file {name} was not got: {why}."


class File(NamedTuple):
    name: str
    mime_type: str
    data: bytes


def message(longest: int) -> dict[str, Any]:
    """The parameters of a verb that sends a message, whose words are at most so long."""
    return {"type": "object", "properties": {"text": {"type": "string", "maxLength": longest},
                                             "blocks": {"type": "array", "items": {"type": "object"}, "description": "all of it as content blocks, if there is something that is no text"}},
            "required": ["text"], "additionalProperties": False}


def parts(args: dict[str, Any]) -> list[str | File]:
    """What a message consists of: its words, and between them its files. ValueError if there is nothing in it, or something that cannot be read."""
    found: list[str | File] = []
    for block in args.get("blocks") or [{"type": "text", "text": args.get("text") or ""}]:
        if block.get("type") == "text":
            if str(block.get("text") or "").strip():
                if found and isinstance(found[-1], str):
                    found[-1] += "\n" + block["text"]
                else:
                    found.append(block["text"])
            continue
        inner = block.get("resource") if block.get("type") == "resource" else block
        coded = (inner or {}).get("blob") or (inner or {}).get("data")
        try:
            data = inner["text"].encode() if coded is None and isinstance((inner or {}).get("text"), str) else base64.b64decode(coded or "", validate=True)
        except (binascii.Error, TypeError, KeyError):
            data = b""
        name = ((block.get("_meta") or {}).get("harness") or {}).get("name") or str((inner or {}).get("uri") or "file").rstrip("/").rpartition("/")[2] or "file"
        if not data:
            raise ValueError(f"the file {name} is empty or cannot be read")
        found.append(File(name, str(inner.get("mimeType") or "application/octet-stream"), data))
    if not found:
        raise ValueError("there is nothing in the message")
    return found


def block(file: File, uri: str = "") -> dict[str, Any]:
    """The content block that a file is."""
    coded, meta = base64.b64encode(file.data).decode("ascii"), {"harness": {"name": file.name}}
    kind = file.mime_type.partition("/")[0]
    if kind in ("image", "audio") and file.mime_type != "image/svg+xml":
        return {"type": kind, "mimeType": file.mime_type, "data": coded, "_meta": meta} | ({"uri": uri} if uri and kind == "image" else {})
    return {"type": "resource", "resource": {"uri": uri or file.name, "mimeType": file.mime_type, "blob": coded}, "_meta": meta}


async def deliver(given: list[str | File], send_text: Callable[[str, bool], Awaitable[Any]], send_file: Callable[[File, bool], Awaitable[Any]]) -> list[Any]:
    """Send the parts of a message one after another; each is told whether it is the first. Gives the receipts. If one is not sent after others were, the reason says so."""
    receipts: list[Any] = []
    for part in given:
        try:
            receipts.append(await (send_text if isinstance(part, str) else send_file)(part, not receipts))
        except Exception as error:
            if receipts and isinstance(getattr(error, "text", None), str):
                error.text = f"{len(receipts)} of {len(given)} parts were sent, and then: {error.text}"
            raise
    return receipts


def multipart(fields: dict[str, Any], files: dict[str, File]) -> tuple[str, bytes]:
    """A form with files: its content type and its bytes."""
    edge, out = uuid.uuid4().hex, []
    for name, value in fields.items():
        out.append(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, file in files.items():
        called = file.name.replace('"', "'").replace("\r", " ").replace("\n", " ")
        out.append(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"; filename="{called}"\r\nContent-Type: {file.mime_type}\r\n\r\n'.encode() + file.data + b"\r\n")
    return f"multipart/form-data; boundary={edge}", b"".join(out) + f"--{edge}--\r\n".encode()


class _Stays(HTTPRedirectHandler):
    def redirect_request(self, *_args: Any) -> None:
        return None


async def fetch(url: str, headers: dict[str, str] | None = None, *, timeout: float = 60.0) -> bytes:
    """What is at a URL that the platform gave. OSError if it cannot be got or is too large. With `headers`, which can have a token, no redirect is followed."""
    def read() -> bytes:
        if not url.startswith(("https://", "http://")):
            raise OSError("it is at no web address")
        with (build_opener(_Stays()).open if headers else urlopen)(Request(url, headers=headers or {}), timeout=timeout) as response:
            data = response.read(LARGEST + 1)
        if len(data) > LARGEST:
            raise OSError(f"it has more than {LARGEST // 1024 // 1024} MB")
        return data

    return await asyncio.to_thread(read)


class Coming(NamedTuple):
    """A file of a message that came: what is known of it before `get` gives what it holds."""

    name: str
    mime_type: str
    get: Callable[[], Awaitable[bytes]]
    size: int | None = None


class InOrder:
    """Has what comes be told in the order in which it came, also where something of it is got first. All of it is on one event loop."""

    def __init__(self) -> None:
        self._last: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()

    def tell(self, tell: Callable[[list[dict[str, Any]]], Any], files: Iterable[Coming] = (), redact: Callable[[str], str] = str) -> None:
        """Call `tell` with the blocks of the files, at once if nothing has to be waited for. A file that is not got is a text that says why."""
        files, before = list(files), self._last if self._last is not None and not self._last.done() else None
        if not files and before is None:
            tell([])
            return

        async def one(file: Coming) -> dict[str, Any]:
            try:
                if file.size is not None and file.size > LARGEST:
                    raise OSError(f"it has more than {LARGEST // 1024 // 1024} MB")
                return block(File(file.name, file.mime_type, await file.get()))
            except Exception as error:  # noqa: BLE001  whatever it is, the words are told all the same
                return {"type": "text", "text": NOT_GOT.format(name=file.name, why=redact(str(getattr(error, "text", None) or error) or type(error).__name__))}

        async def run() -> None:
            found = [await one(file) for file in files]
            if before is not None:
                await asyncio.wait([before])
            tell(found)

        self._last = task = asyncio.get_running_loop().create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def over(self) -> None:
        """Until all that came is told."""
        while self._tasks:
            await asyncio.wait(set(self._tasks))

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()


def in_blocks(text: str | None, files: list[dict[str, Any]]) -> dict[str, Any]:
    """The fields of the event of a message with its words and files."""
    return {"text": text or ""} | ({"blocks": [*([{"type": "text", "text": text}] if text else []), *files]} if files else {})


def merged(path: Any, values: dict[str, Any]) -> dict[str, Any]:
    """The settings of an account with these values, as they are to be written: whatever else its file has stays."""
    import json

    try:
        kept = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        kept = {}
    return (kept if isinstance(kept, dict) else {}) | values
