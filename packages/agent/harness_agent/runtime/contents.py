"""The contents of messages, posts and comments where they leave a world or come into one: what a platform gives and takes in place of content blocks
(`harness_agent.world.blocks`), and the files of the attachments, which are in the store of the App of each agent (`places.chats`). Two worlds share nothing, so
what goes from one agent to another is put into the store of that one.

Contents of a world of an earlier version become as they are now once (`bring_into_blocks`)."""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any

import harness_documents

from harness_agent.world import blocks
from harness_agent.agent.context import LONGEST
from harness_agent.agent.fitting import INLINE, NOT_READ
from harness_agent.app import APP, exchanged
from harness_agent.app.attachments import GONE, IN_BLOCKS, STORED, stored
from harness_agent.world.blocks import BLOCKS
from harness_agent.memory.state import read, save
from harness_agent.runtime.world_outside import NotDone
from harness_agent.world import UnfinishedExecution, WorldError
from harness_agent.world.objects import TOGETHER
from harness_agent.world.programs import VALUE_SIZE

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

_LOG = logging.getLogger(__name__)
BROUGHT = "contents-brought.json"  # in the world: of which components all contents are as they are now
OBJECT_VALUES = 8  # of a value, for one object of an event `IN_BLOCKS`
FILE_VALUES = VALUE_SIZE // TOGETHER + 6  # and for each of its files: what it is given with, and its signal


# Out of a world. None of this takes the lock of the world: whoever closes that waits for the threads that do this.


def file_of(sender: Life, uri: str) -> dict[str, Any] | None:
    """The attachment at a path in the world of an agent, with its `data`, None if the file is gone. None if there is no attachment."""
    own = sender._content_there(uri) if uri.startswith("/") else None
    if own is None or not isinstance(own.get("file"), str):
        return None
    return {name: own[name] for name in ("file", "name", "mimeType", "size")} | {"data": sender.chats.read(own["file"])}


def handed_on(sender: Life, receiver: Life, content: dict[str, Any]) -> dict[str, Any]:
    """The content of a message of one agent as it comes to another."""
    def there(block: dict[str, Any]) -> list[dict[str, Any]]:
        if block["type"] != "resource_link" or (found := file_of(sender, block["uri"])) is None:
            return [block]
        if found["data"] is None:
            return [blocks.text(GONE.format(name=found["name"]))]
        return [stored(receiver.chats.keep(found["name"], found["mimeType"], found["data"])["id"], found["name"], found["mimeType"], len(found["data"]))]

    return content | {BLOCKS: blocks.replaced(content[BLOCKS], there)} if BLOCKS in content else content


def only_text(sender: Life, content: dict[str, Any], to: str) -> dict[str, Any]:
    """The content for who takes nothing but a `text`. `NotDone` if there is something in it that this cannot say."""
    said = []
    for block in content.get(BLOCKS, ()):
        if block["type"] == "text":
            said.append(block["text"])
        elif block["type"] == "resource_link" and file_of(sender, block["uri"]) is None:
            said.append(link_said(block))
        else:
            raise NotDone(f"{to} is only sent text, and this message has {blocks.name_of(block)!r}")
    return {name: value for name, value in content.items() if name != BLOCKS} | {"text": "\n".join(said) if BLOCKS in content else content.get("text", "")}


def link_said(block: dict[str, Any]) -> str:
    return block["uri"] if block["name"] in ("", block["uri"]) else f"{block['name']}: {block['uri']}"


def media_of(sender: Life, content: dict[str, Any]) -> list[dict[str, Any]]:
    """What a content has besides words, as the platform of moments takes it: pictures, and links."""
    found = []
    for block in blocks.others_in(content):
        if (file := file_of(sender, block["uri"])) is None:
            found.append({"kind": "link", "uri": block["uri"], "title": block["name"]})
        elif file["data"] is None:
            raise NotDone(GONE.format(name=file["name"]))
        elif not file["mimeType"].startswith("image/"):
            raise NotDone(f"moments has text, pictures and links, and this has {file['name']!r}, {file['mimeType']}")
        else:
            found.append({"kind": "image", "uri": f"data:{file['mimeType']};base64,{base64.b64encode(file['data']).decode('ascii')}", "title": file["name"]})
    return found


# Into a world.


def of_media(life: Life, media: Iterable[dict[str, Any]], read_media: Callable[[str], tuple[bytes, str] | None]) -> list[dict[str, Any]]:
    """The blocks for what a post on the platform of moments has besides words. A picture is put into the store of the App; `read_media` gives it by the name of
    its file there."""
    found = []
    for row in media:
        name, there = str(row.get("title") or row.get("media_file") or row.get("kind") or "content"), row.get("media_file") and read_media(row["media_file"])
        if there:
            data, mime_type = there
        elif str(row.get("uri") or "").lower().startswith("data:"):
            head, _, coded = row["uri"].partition(",")
            data, mime_type = base64.b64decode(coded), head[5:].partition(";")[0]
        else:
            if row.get("uri"):
                found.append(blocks.link(row["uri"], row.get("title") or row["uri"], row.get("mime")))
            continue
        kept = life.chats.keep(name, mime_type, data)
        found.append(stored(kept["id"], kept["name"], mime_type, len(data)))
    return found


# The program `read_as_text` of whatever is a file.


def read_as_text(execution: UnfinishedExecution, stopped: Callable[[], bool]) -> None:
    """Go on with an execution of that program, in a thread of its own: it ends with what a program read out of the content, as blocks."""
    given = []
    try:
        for block in blocks.taken_apart(execution.value, execution.record.path)[1]:
            name, uri = blocks.name_of(block, execution.record.path), blocks.uri_of(block, execution.record.path)
            found = harness_documents.extract(blocks.bytes_of(block) or b"", blocks.mime_type_of(block), name=name, uri=uri, most_text=LONGEST, room=INLINE, stopped=stopped)
            given += found.blocks or [blocks.text(f'"{name}": ' + NOT_READ.format(why="; ".join(one.why for one in found.missing)))]
    except Exception as error:
        _LOG.exception("%s was not read as text", execution.record.path)
        given.append(blocks.text(NOT_READ.format(why=f"{type(error).__name__}: {error}")))
    try:
        execution.end(given)
    except WorldError as error:  # the world was closed meanwhile
        _LOG.info("%s: %s", execution.record.path, error)


# Contents of an earlier version.


def bring_into_blocks(life: Life, component: str, files: Callable[[str, dict[str, Any]], list[dict[str, Any]] | None] = lambda _path, _content: None) -> None:
    """Have all contents in a component of the App be as they are now, once. `files` gives for an object with its content the files that its content does not name
    itself. If that is cut short, it goes on with those that are left. In the thread of the loop, with the world open."""
    marker = life.world_folder / BROUGHT
    if component in (done := read(marker, [], recover=True)):
        return
    for objects in _parts(_earlier(life, f"/{APP}/{component}", files)):
        became = life._world_event(exchanged(component, IN_BLOCKS, content={"objects": objects}))
        if not became.entered:
            raise WorldError(became.reason)
    save(marker, [*done, component])


def _earlier(life: Life, component: str, files: Callable[[str, dict[str, Any]], list[dict[str, Any]] | None]) -> list[tuple[dict[str, Any], int]]:
    """The objects in a component whose content is of an earlier version, each as the event names it, with how many files it has."""
    found, ahead = [], [component]
    with life._world_lock:
        world = life.world
        while ahead:
            path = ahead.pop()
            for name, obj in world.components(world.resolve(path)):
                own, here = world.content(obj), f"{path}/{name}"
                if isinstance(content := own.get("content"), dict) and "settle" in own.get("programs", {}) and BLOCKS not in content:
                    others = files(here, own)
                    count = len(content.get("files") or () if others is None else others)
                    found.append(({"object": here} | ({} if others is None else {"files": others}), count))
                if "link" not in own:
                    ahead.append(here)
    return found


def _parts(objects: Iterable[tuple[dict[str, Any], int]]) -> Iterator[list[dict[str, Any]]]:
    """These in as few parts as events can hold."""
    part, size, most = [], 0, VALUE_SIZE // 2  # the other half is for what the signals of these are given with
    for one, count in objects:
        more = OBJECT_VALUES + FILE_VALUES * count
        if part and size + more > most:
            yield part
            part, size = [], 0
        part.append(one)
        size += more
    if part:
        yield part


def without_paths(content: dict[str, Any], attachments: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The content of a message of a world that was put aside, with the files of the store in place of its attachments, of which these are the contents by their
    names."""
    def there(block: dict[str, Any]) -> list[dict[str, Any]]:
        own = attachments.get(block["uri"].rpartition("/")[2]) if block["type"] == "resource_link" else None
        return [block] if own is None else [stored(own["file"], own["name"], own["mimeType"], own["size"])]

    return content | {BLOCKS: blocks.replaced(content[BLOCKS], there)} if BLOCKS in content else content


def is_stored(block: dict[str, Any]) -> bool:
    return block["type"] == "resource_link" and block["uri"].startswith(STORED)
