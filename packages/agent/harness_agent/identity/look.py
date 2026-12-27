"""What a picture of an agent says of what it wears, for an agent whose world has no objects for that yet.

The page where it is dressed (`partner_studio.js`) draws a picture from a recipe and keeps the recipe in the PNG, in a chunk of its own (`partner_recipe.js`). `decor` and the colors
of that are only what the Agent wears when its world begins, or when a world of an earlier version gets objects for it. After that it wears what it contains
(`harness_agent.agent.accessories`), and a picture is drawn with that in place of them.

An agent without a picture has the look that its id gives it (`birthFace` there). `born_with` finds the same accessories for an id; a test compares the two."""

from __future__ import annotations

import json
import struct
import zlib
from typing import Any

from harness_agent.agent.accessories import DRAWN, fields

PNG = b"\x89PNG\r\n\x1a\n"
RECIPE = b"gbRC"
_DECOR = "decor."  # the beginning of the name of a color of an accessory


def _chunk(png: bytes) -> tuple[int, int, bytes] | None:
    """Where the chunk with the recipe begins and ends, and what is in it."""
    if not isinstance(png, bytes | bytearray) or not png.startswith(PNG):
        return None
    at = len(PNG)
    while at + 12 <= len(png):
        length, kind = struct.unpack_from(">I4s", png, at)
        end = at + 12 + length
        if end > len(png) or struct.unpack_from(">I", png, end - 4)[0] != zlib.crc32(png[at + 4:end - 4]) or kind == b"IEND":
            return None
        if kind == RECIPE and length:
            return at, end, bytes(png[at + 8:end - 4])
        at = end
    return None


def recipe(png: bytes) -> dict[str, Any] | None:
    """The recipe that a picture was drawn from; None if there is none in it."""
    if (found := _chunk(png)) is None:
        return None
    try:
        value = json.loads(found[2].decode("utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def worn_in(recipe: dict[str, Any]) -> list[dict[str, Any]]:
    """The accessories of a recipe, each `{"name", "content"}`. What is none, or has no color, is left out."""
    decor, colors = recipe.get("decor"), recipe.get("colors")
    colors = {name.removeprefix(_DECOR): color for name, color in colors.items() if name.startswith(_DECOR)} if isinstance(colors, dict) else {}
    found = []
    for one in dict.fromkeys(one for one in decor if isinstance(one, str) and one in DRAWN) if isinstance(decor, list) else ():
        try:
            content = fields(one, colors)
        except ValueError:
            content = fields(one)
        found.append({"name": one, "content": content})
    return found


def wearing(png: bytes, accessories: list[dict[str, Any]]) -> bytes:
    """The picture with a recipe that has these accessories, for whoever begins with it. What it shows is as it was drawn."""
    found, own = _chunk(png), recipe(png)
    if own is None:
        return png
    drawn = [one for one in accessories if one.get("decor") in DRAWN]
    colors = {name: color for name, color in (own.get("colors") or {}).items() if not name.startswith(_DECOR)}
    colors |= {f"{_DECOR}{part}": color for one in drawn for part, color in one.get("colors", {}).items()}
    data = json.dumps(own | {"decor": list(dict.fromkeys(one["decor"] for one in drawn)), "colors": colors}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    start, end, _ = found
    return png[:start] + struct.pack(">I", len(data)) + RECIPE + data + struct.pack(">I", zlib.crc32(RECIPE + data)) + png[end:]


# The draws of `partner_face.js`: each is of a seed and the name of what is drawn, and of no other draw.

_INITIAL = "11ce2467e7745937b67f8d665d0af567cbb6887734bfa1a981618c66efc283a0"
_WORD = 0xffffffff


def _derive(seed: str, tag: str) -> str:
    x = 0x811c9dc5
    for letter in f"{tag}:{seed}":
        x = (x ^ ord(letter)) * 16777619 & _WORD
    words = []
    for at in range(0, len(seed), 8):
        x = (x ^ int(seed[at:at + 8], 16)) * 0x85ebca6b & _WORD
        x = (x ^ x >> 13) * 0xc2b2ae35 & _WORD
        words.append(f"{x ^ x >> 16:08x}")
    return "".join(words)


class _Draws:
    def __init__(self, seed: str) -> None:
        self._seed = seed

    def of(self, name: str) -> float:
        return int(_derive(self._seed, name)[:8], 16) / 4294967296

    def one(self, name: str, among: list[Any]) -> Any:
        return among[int(self.of(name) * len(among))]


def born_with(id: str) -> list[dict[str, Any]]:
    """The accessories in the look that an id gives (`birthFace`, and `sample` and `freeExtras` for that)."""
    number = 17
    for letter in id:
        number = 31 * number + ord(letter) & _WORD
    seed = _derive(_derive(_INITIAL, f"gb/{number:x}"), "look/1")
    look, art, cloth = (_Draws(one) for one in (seed, _derive(seed, "adorn/0"), _derive(seed, "fabric/0")))
    if look.of("plain") < .263:
        return []
    soft, strong = (character := look.of("character")) < .40, character > .70
    fantasy = look.of("setting") < (.37 if soft else .135 if strong else .21)
    head = art.of("head")
    hat = art.one("hat", ["cap", "hood", "beret", "beanie"]) if head < .139 else ""
    ornament = art.one("ornament", [0, 1, 2, 3, 5, 6, 2] if fantasy else [0, 6, 6, 6, 2, 6, 1]) if head < .408 and not hat else None
    ridge = not hat and ornament not in (1, 3, 5) and art.of("ridge") < (.62 if fantasy else .104)
    headphones = not hat and not ridge and ornament is None and art.of("music") < .154
    cover = art.one("coverType", ["mask", "mask", "patch"]) if art.of("cover") < .056 else ""
    glasses = art.one("frame", ["rect", "wire", "round", "round", "shade"]) if not cover and art.of("glasses") < .283 else ""
    beard = art.one("beardType", ["full", "stubble", "chin", "mustache"]) if not cover and art.of("beard") < (.213 if strong else .01 if soft else .043) else ""
    found = [glasses, headphones and "music", "baseball" if hat == "cap" else hat, cover, beard, art.of("freckles") < .13 and "specks", art.of("mole") < .095 and "mole", ridge and "ridge",
             not headphones and art.of("ear") < .222 and "drops", ornament is not None and "ornament", cloth.of("bow") < (.31 if fantasy else .057) and "tieBow"]
    return [{"name": one, "content": fields(one)} for one in found if one]


__all__ = ["born_with", "recipe", "wearing", "worn_in"]
