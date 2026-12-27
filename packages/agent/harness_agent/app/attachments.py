"""Attachments: the contents that a message, a post or a comment has besides words. Each is an object that this one contains, `attachment-<number>`, numbered
from 1 in their order, and in the content of this one its path is the `uri` of a `resource_link`. So nothing is there twice, and whoever reads the one
is told where to read the other.

An attachment is created by the object that contains it, in the change that created this. Its content says which file it is: `file`, by what the store of the App
calls it (`Files`), `name`, `mimeType` and `size`. The bytes stay in the store, which is how the content of these objects is kept. Its program `read` gives one
content block (`harness_agent.world.blocks`), and `read_as_text` what a program reads out of it (`world.backends`).

What comes in names a file of the store by a `resource_link` whose `uri` begins with `STORED`; a block that has its content in itself is put into the store
when the object is created. A link to anywhere else stays a link."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterable
from typing import Any, Protocol

from harness_agent.world import blocks
from harness_agent.app.component import ANYONE, given_object, having, mine, native, takes
from harness_agent.app.participants import ONLY, participant_of
from harness_agent.world.blocks import BLOCKS
from harness_agent.world.backends import READ_AS_TEXT, Native, read_as_text

STORED = "attachment:"  # followed by what the store calls a file
PREFIX = "attachment-"
CONTAIN = "contain"
ABOUT = "about"  # the field of a content with the path of an object, and the name of the link to it
GONE = "The file {name} cannot be got: it is not where the App kept it."


class Files(Protocol):
    """The store of the App for the files of its messages."""

    def read(self, id: str) -> bytes | None:
        """What a file holds; None if it is not there."""

    def keep(self, name: str, mime_type: str, data: bytes) -> dict[str, Any]:
        """Put a file there. Gives its `id` and its `name`."""


class NoFiles:
    """A store that has no files and takes none."""

    def read(self, id: str) -> None:
        return None

    def keep(self, name: str, mime_type: str, data: bytes) -> dict[str, Any]:
        raise ValueError("there is no place here for the files of a message")


def stored(id: str, name: str, mime_type: str | None = None, size: int | None = None) -> dict[str, Any]:
    """The block by which what comes in names a file of the store."""
    return blocks.link(STORED + id, name, mime_type, size)


def attachment(file: str, name: str, mime_type: str, size: int | None) -> dict[str, Any]:
    """The content of an attachment."""
    return {"file": file, "name": name, "mimeType": mime_type, "size": size} | having(
        read=(native("attachments.read"), ANYONE), **{READ_AS_TEXT: (native(f"attachments.{READ_AS_TEXT}"), ANYONE)})


def laid_out(content: dict[str, Any], path: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The content of an object that will be at this path, with links to its attachments, and what it is to be given for each to create it (`contain`)."""
    given: list[dict[str, Any]] = []

    def linked(block: dict[str, Any]) -> list[dict[str, Any]]:
        if block["type"] == "text" or block["type"] == "resource_link" and not block["uri"].startswith(STORED):
            return [block]
        name = f"{PREFIX}{len(given) + 1}"
        if block["type"] == "resource_link":
            given.append({"name": name, "file": block["uri"].removeprefix(STORED), "called": block["name"],
                          "mimeType": block.get("mimeType") or blocks.type_of(b"\0", block["name"]), "size": block.get("size")})
        else:
            data = blocks.bytes_of(block)
            if data is None:
                raise ValueError("the content of a block is not base64")
            given.append({"name": name, "block": block, "called": blocks.name_of(block), "mimeType": blocks.mime_type_of(block), "size": len(data)})
        return [blocks.link(f"{path}/{name}", given[-1]["called"], given[-1]["mimeType"], given[-1]["size"])]

    return content | {BLOCKS: blocks.replaced(content[BLOCKS], linked)}, given


def containing(given: list[dict[str, Any]], who: dict[str, bool]) -> dict[str, Any]:
    """The program by which an object creates its attachments, for `having`, if it has any. `who` may call it."""
    return {CONTAIN: (native(f"attachments.{CONTAIN}"), who)} if given else {}


def create_in(me: Any, name: str, given: list[dict[str, Any]]) -> list[str]:
    """Have an object that was created just now create its attachments. Gives their paths."""
    return me.call(mine(me, name), CONTAIN, {"attachments": given}) if given else []


def create_known(me: Any, given: list[dict[str, Any]]) -> list[str]:
    """This object creates its attachments, which are all files of the store."""
    for one in given:
        me.create(one["name"], attachment(one["file"], one["called"], one["mimeType"], one["size"]))
    return [f"{me.path()}/{one['name']}" for one in given]


def from_files(files: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blocks for the files that a content of an earlier version names, `{"id", "name", "type", "size"}`."""
    return [stored(str(one["id"]), str(one.get("name") or one["id"]), one.get("type"), one.get("size") if type(one.get("size")) is int else None)
            for one in files if isinstance(one, dict) and one.get("id")]


def as_now(content: dict[str, Any]) -> dict[str, Any]:
    """A content of an earlier version as it is now: `text` and `files` are blocks."""
    if BLOCKS in content:
        return content
    files = content.get("files") if isinstance(content.get("files"), list) else []
    now = blocks.content_of({name: value for name, value in content.items() if name != "files"})
    return now | {BLOCKS: [*now[BLOCKS], *from_files(files)]}


IN_BLOCKS = "in blocks"  # the kind of the event by which contents of an earlier version become as they are now


def all_as_now(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """What a component does with the event `IN_BLOCKS`, which no participant can bring about: each object that it names, `{"objects": [{"object": path, "files"?:
    [...]}, ...]}`, has its content as it is now, with attachments for its files, or for the `files` that are given with it."""
    if value["participant"] is not None:
        raise ValueError(f"no participant brings about what is {IN_BLOCKS!r}")
    created: list[str] = []
    for one in value["content"]["objects"]:
        if (path := me.given_path(one["object"])) is None or not path.startswith(me.path() + "/"):
            raise ValueError(f"{me.path()!r} contains no {one['object']!r}")
        created += me.call(path, "settle", {IN_BLOCKS: one.get("files")})
    return happened(IN_BLOCKS, me.path(), created)


def as_now_itself(me: Any, files: list[dict[str, Any]] | None) -> list[str]:
    """This object has its content as it is now. Gives the paths of the attachments it created for that. If it is so already nothing changes."""
    own = me.content()
    if BLOCKS in own["content"]:
        return []
    content, given = laid_out(as_now(own["content"] | ({} if files is None else {"files": files})), me.path())
    me.change(own | {"content": content})
    return create_known(me, given)


def happened(kind: str, path: str | None, attachments: list[str] = ()) -> dict[str, Any]:
    """What a component gives of an external event, with the paths of the attachments that were created with it, if there are any."""
    return {"kind": kind, "object": path} | ({"attachments": list(attachments)} if attachments else {})


def there(me: Any, path: str) -> list[str]:
    """The paths of the attachments of an object."""
    return list(itertools.takewhile(lambda one: me.path(one) is not None, (f"{path}/{PREFIX}{number}" for number in itertools.count(1))))


# What is given to be said, and what is sent from here.


def is_address(uri: str) -> bool:
    """Whether the `uri` of a link is of something outside the world: it begins with the name of a scheme, as `https:` does. Any other is a path. So a path that does not begin with `/`, and
    whose first name has a `:` in it, is written with `./` before it, as every relative reference is (RFC 3986, 4.2)."""
    return re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", uri) is not None


def as_given(me: Any, content: Any) -> dict[str, Any]:
    """A content that is given in the arguments, with the paths in it from the top level: what it is `ABOUT`, which is there, and what its links lead to."""
    def linked(block: dict[str, Any]) -> list[dict[str, Any]]:
        if block["type"] != "resource_link" or is_address(block["uri"]):
            return [block]
        path = me.given_path(block["uri"])
        if path is None and not block["uri"].startswith("/"):
            raise ValueError(f"there is no object {block['uri']!r}")
        return [block | {"uri": path or block["uri"]}]

    content = blocks.content_of(content)
    if ABOUT in content:
        content = content | {ABOUT: given_object(me, content[ABOUT])}
    return content | {BLOCKS: blocks.replaced(content[BLOCKS], linked)}


def embedded(me: Any, content: Any) -> dict[str, Any]:
    """The content that the object which called this is to send, with what its links to objects of the world lead to in their place. What is sent is what the
    object gave at that moment. It is read by this object for the one that called: so that one has to be allowed to read it itself."""
    def there(block: dict[str, Any]) -> list[dict[str, Any]]:
        if block["type"] != "resource_link" or not block["uri"].startswith("/"):
            return [block]
        if (path := me.path(block["uri"])) in (None, "/"):
            raise ValueError(f"there is no object {block['uri']!r}")
        return contents_at(me, path, block["name"])

    content = as_given(me, content)
    return content | {BLOCKS: blocks.replaced(content[BLOCKS], there)}


def contents_at(me: Any, path: str, name: str | None = None) -> list[dict[str, Any]]:
    """The contents that the object at a path gives by its program `read`, if the object that called this may read it. What is no content is one, as JSON."""
    if not me.lets(path, "read"):
        raise ValueError(f"{path!r} does not let {me.caller()['path']!r} call 'read'")
    step = path.rpartition("/")[2]
    rest, found = blocks.taken_apart(me.call(path, "read"), path)
    if rest is not None:
        said = rest if isinstance(rest, str) else json.dumps(rest, ensure_ascii=False)
        found = [blocks.of_bytes(said.encode("utf-8"), step if isinstance(rest, str) else f"{step}.json", path, None if isinstance(rest, str) else "application/json"), *found]
    return [_named(one, name) for one in found] if name and len(found) == 1 else found


def _named(block: dict[str, Any], name: str) -> dict[str, Any]:
    if block["type"] in ("text", "resource_link"):
        return block
    meta = block.get("_meta") or {}
    return block | {"_meta": meta | {blocks.META: (meta.get(blocks.META) or {}) | {"name": name}}}


# The programs.


def natives(files: Files) -> dict[str, Native]:
    """The functions behind the programs of attachments, and of the objects that contain some, with the store that has their files."""

    @takes()
    def read(me: Any, arguments: dict[str, Any]) -> Any:
        """The content, as one block. If the file is gone it is a text that says so."""
        if arguments == {ONLY: True}:
            return participant_of(me, mine(me, ".."))
        own = me.content()
        if (data := files.read(own["file"])) is None:
            return blocks.text(GONE.format(name=own["name"]))
        return blocks.of_bytes(data, own["name"], me.path(), own["mimeType"])

    def contain(me: Any, arguments: dict[str, Any]) -> list[str]:
        known = []
        for one in arguments["attachments"]:
            if (block := one.get("block")) is not None:
                one = one | {"file": files.keep(one["called"], one["mimeType"], blocks.bytes_of(block))["id"]}
            known.append(one)
        return create_known(me, known)

    return {"attachments.read": read, f"attachments.{CONTAIN}": contain, f"attachments.{READ_AS_TEXT}": read_as_text}
