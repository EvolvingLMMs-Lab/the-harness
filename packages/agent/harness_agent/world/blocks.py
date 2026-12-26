"""Content blocks: how content is written wherever it goes from one place to another here, in a message, in what a program gives, and in a
context. They are the `ContentBlock` of the Agent Client Protocol, version 1 (schema 1.39.1), which are those of the Model Context Protocol:

- `{"type": "text", "text"}`;
- `{"type": "image", "data": base64, "mimeType", "uri"?}` and `{"type": "audio", "data": base64, "mimeType"}`;
- `{"type": "resource", "resource": {"uri", "mimeType"?, "text" or "blob": base64}}`: whatever else is there itself, such as a document or a video;
- `{"type": "resource_link", "uri", "name", "mimeType"?, "size"?}`: what is somewhere else, where the reader can read it.

What the protocol has no field for is in its field `_meta`, under `META`: the `name` of the file that a content is, and where it is, as `uri`, for an
audio, which has none.

A content of a message, a post or a comment is named fields, one of them `BLOCKS`, a list of these in the order they were said (`content_of`).
Nothing here knows of a world. Standard library only."""

from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
from collections.abc import Callable, Iterable, Iterator
from typing import Any

BLOCKS = "blocks"
META = "harness"
UNKNOWN = "application/octet-stream"
# What must be there for each kind.
_FIELDS = {"text": ("text",), "image": ("data", "mimeType"), "audio": ("data", "mimeType"), "resource_link": ("uri", "name"), "resource": ()}

# By the end of a name, for those that `mimetypes` does not know, or knows otherwise on another computer.
_TYPES = {
    "md": "text/markdown", "markdown": "text/markdown", "txt": "text/plain", "log": "text/plain", "csv": "text/csv", "tsv": "text/tab-separated-values",
    "json": "application/json", "jsonl": "application/x-ndjson", "yaml": "application/yaml", "yml": "application/yaml", "toml": "application/toml",
    "html": "text/html", "htm": "text/html", "xml": "application/xml", "css": "text/css", "js": "text/javascript", "mjs": "text/javascript",
    "ts": "text/x-typescript", "py": "text/x-python", "sh": "text/x-shellscript", "sql": "application/sql", "ini": "text/plain", "svg": "image/svg+xml",
    "pdf": "application/pdf", "rtf": "application/rtf", "epub": "application/epub+zip", "eml": "message/rfc822",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsm": "application/vnd.ms-excel.sheet.macroenabled.12",
    "xlsb": "application/vnd.ms-excel.sheet.binary.macroenabled.12", "xls": "application/vnd.ms-excel", "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "doc": "application/msword", "ppt": "application/vnd.ms-powerpoint", "zip": "application/zip", "gz": "application/gzip",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "flac": "audio/flac", "m4a": "audio/mp4", "mp4": "video/mp4", "mov": "video/quicktime",
    "webm": "video/webm", "mkv": "video/x-matroska"}
_TEXTUAL = {"application/json", "application/x-ndjson", "application/yaml", "application/toml", "application/xml", "application/sql", "application/javascript",
            "application/x-sh", "image/svg+xml"}


# One block.


def text(said: str) -> dict[str, Any]:
    return {"type": "text", "text": said}


def link(uri: str, name: str, mime_type: str | None = None, size: int | None = None, **meta: Any) -> dict[str, Any]:
    found = {"type": "resource_link", "uri": uri, "name": name} | ({} if mime_type is None else {"mimeType": mime_type}) | ({} if size is None else {"size": size})
    return found | {"_meta": {META: meta}} if meta else found


def is_block(value: Any) -> bool:
    """Whether a value is a content block of the protocol."""
    if not isinstance(value, dict) or not isinstance(value.get("type"), str) or value["type"] not in _FIELDS:
        return False
    if not all(isinstance(value.get(field), str) for field in _FIELDS[value["type"]]):
        return False
    if value["type"] != "resource":
        return True
    there = value.get("resource")
    return isinstance(there, dict) and isinstance(there.get("uri"), str) and any(isinstance(there.get(field), str) for field in ("text", "blob"))


def as_blocks(value: Any) -> list[dict[str, Any]] | None:
    """The blocks that a value is, one or a list of them; None if it is something else."""
    if is_block(value):
        return [value]
    return value if isinstance(value, list) and value and all(map(is_block, value)) else None


def is_text(mime_type: str) -> bool:
    return mime_type.startswith("text/") or mime_type in _TEXTUAL or mime_type.endswith(("+json", "+xml"))


def type_of(data: bytes, name: str = "", given: str | None = None) -> str:
    """The MIME type of a content: what its beginning says if that is certain, else what is `given`, else what the end of its name says; and if none of
    these says anything, whether it is text in UTF-8."""
    for begins, found in ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"),
                          (b"%PDF-", "application/pdf")):
        if data.startswith(begins):
            return found
    if data[:4] == b"RIFF" and data[8:12] in (b"WEBP", b"WAVE"):
        return "image/webp" if data[8:12] == b"WEBP" else "audio/wav"
    given = (given or "").partition(";")[0].strip().lower()
    if "/" in given and given != UNKNOWN:
        return given
    if (found := _TYPES.get(name.rpartition(".")[2].lower()) if "." in name else None) or (found := mimetypes.guess_type(name)[0]):
        return found
    return "text/plain" if b"\0" not in data and as_text(data) is not None else UNKNOWN


def as_text(data: bytes) -> str | None:
    """What bytes are as text in UTF-8, read strictly; None if they are none. No other encoding is guessed here."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def of_bytes(data: bytes, name: str, uri: str, given: str | None = None) -> dict[str, Any]:
    """The block that a content is, whose file has this name and is at this place."""
    mime_type, meta = type_of(data, name, given), {META: {"name": name}}
    if mime_type.startswith(("image/", "audio/")) and not is_text(mime_type):
        found = {"type": mime_type.partition("/")[0], "mimeType": mime_type, "data": base64.b64encode(data).decode("ascii")}
        return found | ({"uri": uri, "_meta": meta} if found["type"] == "image" else {"_meta": {META: {"name": name, "uri": uri}}})
    there: dict[str, Any] = {"uri": uri, "mimeType": mime_type}
    if is_text(mime_type) and (said := as_text(data)) is not None:
        there["text"] = said
    else:
        there["blob"] = base64.b64encode(data).decode("ascii")
    return {"type": "resource", "resource": there, "_meta": meta}


def _meta(block: dict[str, Any]) -> dict[str, Any]:
    found = (block.get("_meta") or {}).get(META)
    return found if isinstance(found, dict) else {}


def uri_of(block: dict[str, Any], otherwise: str = "") -> str:
    return (block.get("resource") or {}).get("uri") or block.get("uri") or _meta(block).get("uri") or otherwise


def name_of(block: dict[str, Any], otherwise: str = "") -> str:
    """The name of the file that a content is, and if nobody said it the last step of where it is."""
    return block.get("name") or _meta(block).get("name") or uri_of(block, otherwise).rstrip("/").rpartition("/")[2] or "content"


def mime_type_of(block: dict[str, Any]) -> str:
    if block["type"] == "text":
        return "text/plain"
    return (block.get("resource") or block).get("mimeType") or ("text/plain" if "text" in (block.get("resource") or {}) else UNKNOWN)


def encoded(block: dict[str, Any]) -> str | None:
    """The base64 in a block; None if it has none."""
    return block["resource"].get("blob") if block["type"] == "resource" else block.get("data") if block["type"] in ("image", "audio") else None


def said_in(block: dict[str, Any]) -> str | None:
    """The text in a block; None if it has none."""
    return block["text"] if block["type"] == "text" else block["resource"].get("text") if block["type"] == "resource" else None


def bytes_of(block: dict[str, Any]) -> bytes | None:
    """The content that is in a block; None if it only says where it is, or if it cannot be read."""
    if (said := said_in(block)) is not None:
        return said.encode("utf-8", "surrogatepass")
    if (found := encoded(block)) is None:
        return None
    try:
        return base64.b64decode(found, validate=True)
    except (binascii.Error, ValueError):
        return None


def in_short(block: dict[str, Any], otherwise: str = "") -> dict[str, Any]:
    """What a record keeps of a block: of a text the block itself, and of any other content where it is and the digest of it."""
    if block["type"] == "resource_link" or said_in(block) is not None:
        return block
    data = bytes_of(block) or b""
    return link(uri_of(block, otherwise), name_of(block, otherwise), mime_type_of(block), len(data), sha256=hashlib.sha256(data).hexdigest())


# Contents in a value.


def taken_apart(value: Any, uri: str = "") -> tuple[Any, list[dict[str, Any]]]:
    """A value that a program of the object at `uri` gave, as JSON without contents, and the contents that were in it as blocks, in their order. If the value
    is nothing but contents, or bytes, it is None. Else in the place of each there is `{"content": number, "mimeType", "size"}`: which one it is, from 1."""
    if isinstance(value, bytes):
        return None, [of_bytes(value, uri.rstrip("/").rpartition("/")[2], uri)]
    if (found := as_blocks(value)) is not None:
        return None, list(found)
    apart: list[dict[str, Any]] = []

    def there(item: Any, name: str) -> Any:
        if isinstance(item, bytes):
            apart.append(of_bytes(item, name, uri))
        elif isinstance(item, dict) and item.get("type") in ("image", "audio", "resource") and is_block(item):
            apart.append(item)
        elif isinstance(item, dict):
            called = item["name"] if isinstance(item.get("name"), str) and item["name"] else None
            return {field: there(inner, called or field) for field, inner in item.items()}
        elif isinstance(item, list):
            return [there(inner, name) for inner in item]
        else:
            return item
        return {"content": len(apart), "mimeType": mime_type_of(apart[-1]), "size": len(bytes_of(apart[-1]) or b"")}

    return there(value, uri.rstrip("/").rpartition("/")[2]), apart


def links_in(value: Any) -> Iterator[dict[str, Any]]:
    """Every `resource_link` in a value, in its order."""
    if isinstance(value, dict):
        if value.get("type") == "resource_link" and is_block(value):
            yield value
        else:
            for inner in value.values():
                yield from links_in(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from links_in(inner)


def data_of(value: Any) -> bytes:
    """The content that a value is which a program gave, as a file holds it. Several blocks are no one content."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    if (found := as_blocks(value)) is not None and len(found) == 1 and (data := bytes_of(found[0])) is not None:
        return data
    raise ValueError("what the object gives is not one content")


# The content of a message, a post or a comment.


def content_of(given: Any) -> dict[str, Any]:
    """A content as it is kept, from what is given of it: a text, a list of blocks, or named fields with `BLOCKS` or with a `text`, and with what else belongs to it.
    A `text` that is empty is no block."""
    if isinstance(given, str):
        given = {"text": given}
    elif isinstance(given, list):
        given = {BLOCKS: given}
    if not isinstance(given, dict) or not (isinstance(given.get("text"), str) or BLOCKS in given):
        raise ValueError(f"the content is a list of content blocks, or named fields with `{BLOCKS}` or with a `text`")
    said = given.get(BLOCKS, [])
    if not isinstance(said, list) or not all(map(is_block, said)):
        raise ValueError(f"`{BLOCKS}` is a list of content blocks, as in the Agent Client Protocol: text, image, audio, resource_link and resource")
    before = [text(given["text"])] if given.get("text") else []
    return {name: value for name, value in given.items() if name not in ("text", BLOCKS)} | {BLOCKS: [*before, *said]}


def with_text(content: dict[str, Any], said: str) -> dict[str, Any]:
    """The same content with another text, where the first one was."""
    blocks = content[BLOCKS]
    place = next((number for number, block in enumerate(blocks) if block["type"] == "text"), 0)
    others = [block for block in blocks if block["type"] != "text"]
    before = sum(block["type"] != "text" for block in blocks[:place])
    return content | {BLOCKS: [*others[:before], *([text(said)] if said else []), *others[before:]]}


def text_of(content: Any) -> str:
    """All that is said in a content in words. One of an earlier version has only a `text`."""
    if not isinstance(content, dict):
        return ""
    return "\n".join(block["text"] for block in content[BLOCKS] if block["type"] == "text") if BLOCKS in content else str(content.get("text") or "")


def others_in(content: Any) -> list[dict[str, Any]]:
    """The blocks of a content that are no text."""
    return [block for block in content.get(BLOCKS, ()) if block["type"] != "text"] if isinstance(content, dict) else []


def replaced(blocks: Iterable[dict[str, Any]], by: Callable[[dict[str, Any]], Iterable[dict[str, Any]]]) -> list[dict[str, Any]]:
    return [one for block in blocks for one in by(block)]


def size_said(size: int) -> str:
    """How large something is, for a reader."""
    return f"{size} bytes" if size < 1000 else f"{size / 1000:.1f} kB" if size < 1_000_000 else f"{size / 1_000_000:.1f} MB"
