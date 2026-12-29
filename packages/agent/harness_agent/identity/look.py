"""What an agent looks like where there is no world to say it: before one begins, and for whoever begins with the look of another.

A new agent wears what was chosen for it, else what its id gives it (`born_with`). A picture of an agent that is given away has with it what is worn there, in a chunk of its own in the PNG (`wearing`):
the world of whoever adopts it begins with that. All of these are fields that a picture is drawn by (`harness_agent.agent.accessories`); how it is drawn from them is for the page that shows it."""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from collections.abc import Iterable, Mapping
from typing import Any

from harness_agent.agent.accessories import DRAWN, fields

PNG = b"\x89PNG\r\n\x1a\n"
WORN = b"gbRC"
_FIRST = len(PNG) + 25  # where a chunk can be: after the first one, which says what picture it is and is of this length


def _chunk(png: bytes) -> tuple[int, int, bytes] | None:
    """Where the chunk with what is worn begins and ends, and what is in it."""
    if not isinstance(png, bytes | bytearray) or not png.startswith(PNG):
        return None
    at = len(PNG)
    while at + 12 <= len(png):
        length, kind = struct.unpack_from(">I4s", png, at)
        end = at + 12 + length
        if end > len(png) or struct.unpack_from(">I", png, end - 4)[0] != zlib.crc32(png[at + 4:end - 4]) or kind == b"IEND":
            return None
        if kind == WORN and length:
            return at, end, bytes(png[at + 8:end - 4])
        at = end
    return None


NAMES = {"hair": "hair", "wear": "clothes", "face": "face", "eyes": "eyes"}  # CHOICE, REPLACEABLE: what these are called at first; an accessory is called what it is drawn as


def named(worn: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What a new agent wears of these, `{"name", "content"}` each: those that can be drawn, and of what is not an accessory the last."""
    found: dict[str, dict[str, Any]] = {}
    for one in worn:
        try:
            content = fields(one)
        except (ValueError, TypeError, AttributeError):
            continue
        name = next((name for field, name in NAMES.items() if field in content), content.get("decor"))
        found.pop(name, None)
        found[name] = content
    return [{"name": name, "content": content} for name, content in found.items()]


def worn_with(png: bytes) -> list[dict[str, Any]]:
    """What came with a picture, for a new agent to wear; nothing if it is only a picture."""
    try:
        value = json.loads(found[2].decode("utf-8")) if (found := _chunk(png)) else None
    except ValueError:
        return []
    return named(value) if isinstance(value, list) else []


def wearing(png: bytes, worn: Iterable[Mapping[str, Any]]) -> bytes:
    """The picture with what is worn, for whoever begins with it. What it shows is as it was drawn."""
    data = json.dumps([one["content"] for one in named(worn)], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    start, end = found[:2] if (found := _chunk(png)) else (_FIRST, _FIRST)
    return png[:start] + struct.pack(">I", len(data)) + WORN + data + struct.pack(">I", zlib.crc32(WORN + data)) + png[end:]


# CHOICES, REPLACEABLE: what an id chooses among, and that every second agent has an accessory.
_HAIR = [one for one in DRAWN["hair"] if one != "bare" and not one[1:].isdigit()]  # p0 to p7 are those of the looks of models
_CLOTHES = [one for one in DRAWN["wear"] if not one[1:].isdigit()]
_ACCESSORIES = ("round", "rect", "wire", "music", "beret", "beanie", "baseball", "specks", "mole", "tie")


def born_with(id: str) -> list[dict[str, Any]]:
    """What an agent of this id wears for which nothing was chosen: always the same."""
    def number(what: str) -> int:
        return int.from_bytes(hashlib.sha256(f"{what}/{id}".encode()).digest()[:8], "big")

    seeds = {"template": -1, "seed": f"{number('seed'):x}", "birthSeed": hashlib.sha256(id.encode()).hexdigest()}
    hair, clothes = (among[number(what) % len(among)] for what, among in (("hair", _HAIR), ("clothes", _CLOTHES)))
    accessories = [_ACCESSORIES[number("accessory") // 2 % len(_ACCESSORIES)]] if number("accessory") % 2 else []
    return named([{"hair": hair, "bangs": hair} | seeds, {"wear": clothes} | seeds, {"face": "base"} | seeds, {"eyes": "base"} | seeds, *({"decor": one} for one in accessories)])


__all__ = ["born_with", "named", "wearing", "worn_with"]
