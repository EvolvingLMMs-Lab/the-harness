"""What an agent looks like, where there is no world to say it: before one begins, and for whoever begins with the look of another.

The page where it is dressed (`partner_studio.js`) draws a picture from a recipe and keeps the recipe in the PNG, in a chunk of its own (`partner_recipe.js`). That is only what the Agent wears
when its world begins, or when a world of an earlier version gets objects for it. After that it wears what it contains (`harness_agent.agent.accessories`), and it is drawn from that alone.

An agent without a picture has the look that its id gives it (`birthFace` there). `born_with` finds the same for an id; a test compares the two."""

from __future__ import annotations

import json
import struct
import zlib
from typing import Any

from harness_agent.agent.accessories import ALSO, DRAWN, SEEDS, fields, parts

PNG = b"\x89PNG\r\n\x1a\n"
RECIPE = b"gbRC"
_FIRST = len(PNG) + 25  # where a chunk can be: after the first one, which says what picture it is and is of this length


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


NAMES = {"hair": "hair", "wear": "clothes", "face": "face", "eyes": "eyes"}  # CHOICE, REPLACEABLE: what these are called at first; an accessory is called what it is drawn as
# From which of what is worn the numbers are taken that all is drawn from: they are the same in all of one look (`partner_recipe.js`).
_FROM = {"template": ("face", "hair", "wear", "eyes"), "seed": ("face", "hair", "wear", "eyes"), "birthSeed": ("eyes", "face", "hair", "wear")}


def worn_in(recipe: dict[str, Any]) -> list[dict[str, Any]] | None:
    """What is worn in a recipe, each `{"name", "content"}`. An accessory that is none is left out, and so is a color of one that is none. None if a picture is not drawn from such a recipe."""
    if recipe.get("version") != 6 or recipe.get("variation") != 1:
        return None
    colors = recipe.get("colors") if isinstance(recipe.get("colors"), dict) else {}

    def one(field: str, value: str) -> dict[str, Any]:
        return {field: value, "colors": {part: colors[f"{field}.{part}"] for part in parts(field, value) if f"{field}.{part}" in colors}}

    try:
        found = [{"name": name, "content": fields({also: recipe[also] for also in (*ALSO.get(field, ()), *SEEDS) if also in recipe} | one(field, recipe[field]))}
                 for field, name in NAMES.items() if recipe.get(field)]
    except (ValueError, TypeError, KeyError):
        return None
    decor = recipe.get("decor")
    for value in dict.fromkeys(one for one in decor if isinstance(one, str) and one in DRAWN["decor"]) if isinstance(decor, list) else ():
        try:
            content = fields(one("decor", value))
        except ValueError:
            content = fields({"decor": value})
        found.append({"name": value, "content": content})
    return found


def recipe_of(worn: list[dict[str, Any]]) -> dict[str, Any]:
    """The recipe of what is worn, `{"name", <fields>}` each, for whoever begins with it."""
    last = {field: one for one in worn for field in NAMES if isinstance(one.get(field), str) and one[field] in DRAWN[field]}
    decor = [one for one in worn if isinstance(one.get("decor"), str) and one["decor"] in DRAWN["decor"]]
    seeds = {name: next((last[field][name] for field in among if name in last.get(field, {})), None) for name, among in _FROM.items()}
    colors = {f"{field}.{part}": color for field, one in [*last.items(), *(("decor", one) for one in decor)] for part, color in (one.get("colors") or {}).items() if part in parts(field, one[field])}
    return ({"version": 6, "variation": 1} | {name: value for name, value in seeds.items() if value is not None}
            | {name: one[name] for field, one in last.items() for name in (field, *ALSO.get(field, ())) if name in one}
            | {"decor": list(dict.fromkeys(one["decor"] for one in decor)), "colors": colors})


def wearing(png: bytes, worn: list[dict[str, Any]]) -> bytes:
    """The picture with the recipe of what is worn, for whoever begins with it. What it shows is as it was drawn."""
    data = json.dumps(recipe_of(worn), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    start, end = found[:2] if (found := _chunk(png)) else (_FIRST, _FIRST)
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


_SHORT = ["buzz", "fade", "swept", "ivy", "air", "curtain", "wave", "spike", "fringe", "quiff", "shag", "curl", "part", "brush", "mushroom", "pixie",
          "hawk", "cloud", "undercut", "bowl", "comet", "flick", "tuft", "split"]


def born_with(id: str) -> list[dict[str, Any]]:
    """What is worn in the look that an id gives (`birthFace`, and `makeFace`, `sample` and `freeExtras` for that)."""
    number = 17
    for letter in id:
        number = 31 * number + ord(letter) & _WORD
    seed = _derive(_derive(_INITIAL, f"gb/{number:x}"), "look/1")
    look, art, cloth, cut = (_Draws(one) for one in (seed, _derive(seed, "adorn/0"), _derive(seed, "fabric/0"), _derive(seed, "hair/0")))
    soft, strong = (character := look.of("character")) < .40, character > .70
    fantasy = look.of("setting") < (.37 if soft else .135 if strong else .21)
    if cut.of("lengthClass") < (.826 if soft else .101 if strong else .451):
        hair = cut.one("longCut", ["long", "ringlets", "page", "bob", "long", "bob", "ringlets", "long", "bun", "braid", "tails"])
    else:
        hair = cut.one("short", _SHORT[16:] if cut.of("extra") < .33 else _SHORT[4 if soft else 0:16])
    clothes = cloth.one("wear", ["robe", "east", "tech", "maid", "school", "coat", "robe", "east", "scarf"] if fantasy else
                        ["hoodie", "hoodie", "shirt", "tee", "jacket", "knit", "coat", "suit", "school", "scarf", "turtleneck", "jacket", "tee"])
    return worn_in({"version": 6, "variation": 1, "template": -1, "seed": f"{number:x}", "birthSeed": _derive(seed, "birth"), "hair": hair, "bangs": hair, "wear": clothes, "face": "base", "eyes": "base",
                    "decor": _accessories(look, art, cloth, soft, strong, fantasy)})


def _accessories(look: _Draws, art: _Draws, cloth: _Draws, soft: bool, strong: bool, fantasy: bool) -> list[str]:
    if look.of("plain") < .263:
        return []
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
    return [one for one in found if one]


__all__ = ["born_with", "recipe", "recipe_of", "wearing", "worn_in"]
