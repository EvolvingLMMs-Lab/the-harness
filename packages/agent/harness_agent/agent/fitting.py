"""What a model can be given of the contents of a context. What it does not take as it is, or has no room for, becomes something it does take: of a document the text
that a program reads out of it (`harness_documents`), and of anything else where it is and what it is. The context has that then in its place, so what is
in the context is what the model is given.

What is known of a model is a `Takes`. Whoever asks the model makes it, once it is known and before anything is sent (`wake.Ask`). Nothing here knows of a world,
and nothing here is read of an object: the content is the one in the context."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import harness_documents

from harness_agent.world import blocks

# Characters of base64 of one content, and of the images of all pages of one document where no other limit is known: as much as the bridge to the external agents passes on
# (`harness_external_agents.tool_bridge.MAX_IMAGE_B64_CHARS`).
INLINE = 8_000_000

# What is said of a content that the model is not given as it is. Only what is so.
IS = '"{name}", {uri}, {mime_type}, {size}.'
NOT_TAKEN = "This model does not take content of this kind."
TOO_LARGE = "It is larger than what can be given to this model at once."
NOT_READ = "No text was read out of it: {why}."
IN_FILE = "Its content is in the file that the link leads to."
SAID = 'The content of "{name}", {uri}:\n{text}'


@dataclass
class Takes:
    """`block(block)` says whether the model is given a content block as it is. `room` is how many characters of all that is given to it at once are left, None if there is
    no limit that is known. `file(data, name)` puts a content into a file that the model can open itself, and gives its `uri`; None if it can open none."""

    block: Callable[[dict[str, Any]], bool]
    room: int | None = None
    file: Callable[[bytes, str], str] | None = None


class Given(list):
    """The entries of a context, as whoever asks the model is given them. `for_model(takes)` gives them as they are in the context once each content is one that this
    model takes; it can take long. `results` is the same for what the calls return that the model makes while it executes, if that is another way."""

    def __init__(self, entries: list[dict[str, Any]], fitted: Callable[[Takes, Takes | None], list[dict[str, Any]]]) -> None:
        super().__init__(entries)
        self._fitted = fitted

    def for_model(self, takes: Takes, results: Takes | None = None) -> list[dict[str, Any]]:
        return self._fitted(takes, results)


def room_for_contents(takes: Takes, entries: list[list[dict[str, Any]]]) -> Takes:
    """What is left for contents once all text among these blocks has its place."""
    if takes.room is None:
        return takes
    return Takes(takes.block, takes.room - sum(_length(block) for entry in entries for block in entry if blocks.encoded(block) is None), takes.file)


def _length(block: dict[str, Any]) -> int:
    return len(json.dumps(block))


def fit(content: list[dict[str, Any]], takes: Takes, uri: str, longest: int, stopped: Callable[[], Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Some blocks as the model can be given them, and for those of which a program read the text that text, by where they are. `uri` is where a block is that does not
    say it, and `longest` how many characters of text one content may have. `takes.room` is less afterwards by what they take."""
    read: dict[str, str] = {}
    fitted: list[dict[str, Any]] = []
    for block in content:
        if block["type"] == "text" or blocks.encoded(block) is None and takes.block(block):
            fitted.append(block)
        elif (said := blocks.said_in(block)) is not None:  # text can always be given
            fitted.append(blocks.text(SAID.format(name=blocks.name_of(block, uri), uri=blocks.uri_of(block, uri), text=said)))
        elif block["type"] == "resource_link":
            fitted.append(_link(block, takes))
        elif takes.block(block) and _has_room(block, takes):
            fitted.append(block)
        else:
            fitted += _instead(block, takes, uri, longest, stopped, read)
    return fitted, read


def _link(link: dict[str, Any], takes: Takes) -> dict[str, Any]:
    """A link, as text where a link is no content of its own."""
    return link if takes.block(link) else blocks.text(f"{link['name']}: {link['uri']}")


def _has_room(block: dict[str, Any], takes: Takes) -> bool:
    if takes.room is None:
        return True
    if (length := _length(block)) > takes.room:
        return False
    takes.room -= length
    return True


def _instead(block: dict[str, Any], takes: Takes, uri: str, longest: int, stopped: Callable[[], Any], read: dict[str, str]) -> list[dict[str, Any]]:
    data, name, uri, mime_type = blocks.bytes_of(block) or b"", blocks.name_of(block, uri), blocks.uri_of(block, uri), blocks.mime_type_of(block)
    why = TOO_LARGE if takes.block(block) else NOT_TAKEN
    file = takes.file(data, name) if takes.file is not None else None
    link = _link(blocks.link(file or uri, name, mime_type, len(data), **({} if file is None else {"path": uri})), takes)
    where = [IN_FILE] if file is not None else []
    if harness_documents.kind_of(mime_type, name) is not None:
        sees = takes.block({"type": "image", "mimeType": "image/png", "data": ""})
        found = harness_documents.extract(data, mime_type, name=name, uri=uri, most_text=longest, stopped=stopped,
                                          room=0 if not sees else INLINE if takes.room is None else max(0, takes.room - longest))
        if found.blocks:
            text = next((said for one in found.blocks if one["type"] == "resource" and (said := blocks.said_in(one)) is not None), "")
            read[uri] = text
            if takes.room is not None:
                takes.room -= sum(map(_length, found.blocks))
            given = blocks.replaced(found.blocks, lambda one: [one] if one["type"] != "resource" or takes.block(one) else [blocks.text(blocks.said_in(one))])
            return [*given, link, *map(blocks.text, where)]
        why = NOT_READ.format(why="; ".join(one.why for one in found.missing))
    said = IS.format(name=name, uri=uri, mime_type=mime_type, size=blocks.size_said(len(data)))
    return [link, blocks.text(" ".join([said, why, *where]))]
