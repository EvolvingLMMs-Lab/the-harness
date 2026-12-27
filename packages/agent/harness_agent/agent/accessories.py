"""What the Agent wears. An accessory is an object that the Agent contains and that is none of the three it is made of: there is no kind for it, and an Agent can have none or many.

They come and go by two programs of the Agent, `WEAR` and `TAKE_OFF`, which it calls itself. What a participant changes comes as an external event for the App, `ACCESSORIES`
(`harness_agent.app.installing`), and the App calls them.

What is in one is up to whoever makes it. Two ways to draw one are known where the Agent is drawn, by these fields; one without them is worn all the same, and is not in the picture:
- `decor`, one of `DRAWN`, with `colors`, `{part: "#rrggbb"}`, where the parts are that name itself and those in `PARTS`;
- `asset` and `mount`, a signed shape and where it is worn (`harness_avatar`).

CHOICES, REPLACEABLE: the names of the two programs, and these fields."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from harness_agent.agent import behavior_tree, blackboard, memory
from harness_agent.app.component import ANYONE, given_object, having, native, takes

WEAR = "wear"
TAKE_OFF = "take_off"
PROGRAMS = (WEAR, TAKE_OFF)
OWN_PARTS = (behavior_tree.NAME, blackboard.NAME, memory.NAME)  # without one of these it is no Agent

# As the page where a participant chooses them has them (`partner_face.js`), which a test compares.
DRAWN = {
    "round": "Round glasses", "rect": "Square glasses", "wire": "Wire glasses", "shade": "Sunglasses", "music": "Headphones", "beret": "Beret", "sun": "Sunflower", "fin": "Whale fins",
    "horns": "Dragon horns", "ears": "Cat ears", "stars": "Star clips", "crown": "Crown", "cap": "Frilled band", "bows": "Side bows", "knot": "Knot clip", "lace": "Cream ribbon",
    "silk": "Black ribbon", "gold": "Gold fringe", "silver": "Silver tassel", "prism": "Moon prism", "notes": "Music notes", "band": "Ruffle", "kbow": "Letter bow", "wings": "Bat wings",
    "blackBow": "Black bows", "hat": "Tilted hat", "badge": "Trefoil", "pearls": "Pearl chain", "fringe": "Blue tassel", "whiteBow": "White bow", "tailBow": "Braid bow",
    "goldDrop": "Gold earring", "starDrop": "Star earring", "hoop": "Gold hoops", "blueDrop": "Blue earrings", "silverDrop": "Silver earring", "sash": "Sea bow", "sunPin": "Sun pin",
    "tie": "Tie", "ice": "Crystal pin", "gem": "Star pendant", "bow": "Black bow tie", "seal": "Orbit pin", "frog": "Knot clasp", "crystal": "Diamond drop", "night": "Navy bow tie",
    "rainbow": "Rainbow tie", "initial": "Letter pin", "baseball": "Baseball cap", "beanie": "Beanie", "hood": "Hood", "mask": "Mask", "patch": "Eye patch", "specks": "Freckles",
    "mole": "Beauty mark", "chin": "Goatee", "full": "Beard", "mustache": "Moustache", "stubble": "Stubble",
    # These are drawn only in a look that has them of its own.
    "ridge": "Ear piece", "drops": "Studs", "ornament": "Hair clip", "tieBow": "Ribbon tie",
}
PARTS = {"sun": ("sunCore",)}  # besides the one that has the name itself
SHOWN = ("title", "decor", "colors", "asset", "mount")  # the fields that a picture is drawn by

_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_NOT_READ = ("programs", "parameters", "permissions", "location", "waits")


def fields(decor: str, colors: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What is in an accessory that is one of `DRAWN`. Of the `colors`, by the parts of any, those of its own are taken."""
    if decor not in DRAWN:
        raise ValueError(f"no accessory is drawn as {decor!r}")
    own = {part: (colors or {})[part] for part in (decor, *PARTS.get(decor, ())) if part in (colors or {})}
    if wrong := next((color for color in own.values() if not isinstance(color, str) or not _COLOR.fullmatch(color)), None):
        raise ValueError(f"a color is written as #rrggbb, not {wrong!r}")
    return {"title": DRAWN[decor], "decor": decor} | ({"colors": own} if own else {})


def shown(content: Mapping[str, Any]) -> dict[str, Any]:
    return {name: content[name] for name in SHOWN if name in content}


def create(me: Any, given: Iterable[Mapping[str, Any]]) -> None:
    """The Agent creates each in itself, `{"name", "content"}`."""
    for one in given:
        me.create(one["name"], _content(one["content"]))


def _content(given: Mapping[str, Any]) -> dict[str, Any]:
    """The content of an accessory. One that is given without programs can be read."""
    return dict(given) if "programs" in given else having(read=(native("Agent.accessories.read"), ANYONE)) | dict(given)


@takes()
def _read(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items() if name not in _NOT_READ}


@takes({"name": "what it is called from now on"},
       {"object": "the path of an object that is to be worn, in place of `content`. What its program `read` gives becomes the accessory, and it is removed by its program `remove`",
        "content": f"named fields, what the accessory is to hold. It is in the picture of you if `decor` among them is one of {', '.join(DRAWN)}; "
                   '`colors` gives it another color, `{the same name: "#rrggbb"}`'})
def _wear(me: Any, arguments: dict[str, Any]) -> str:
    """Wear an accessory. Gives its path."""
    if unknown := set(arguments) - set(_wear.parameters):
        raise ValueError(f"an accessory is not worn with {', '.join(sorted(unknown))}")
    if ("object" in arguments) == ("content" in arguments):
        raise ValueError("what is worn is given as `content` or as `object`")
    if "object" in arguments:
        path = given_object(me, arguments["object"])
        content = me.call(path, "read")
    else:
        path, content = None, arguments["content"]
    if not isinstance(content, dict):
        raise ValueError("what an accessory holds are named fields")
    create(me, [{"name": arguments["name"], "content": content}])
    if path is not None:
        me.call(path, "remove")
        if me.path(path) is not None:
            raise ValueError(f"{path!r} did not remove itself")
    return f"{me.path()}/{arguments['name']}"


@takes({"name": "of the accessory"})
def _take_off(me: Any, arguments: dict[str, Any]) -> None:
    """Take an accessory off. It is gone then."""
    if set(arguments) != {"name"}:
        raise ValueError("an accessory is taken off by its name")
    if arguments["name"] in OWN_PARTS:
        raise ValueError(f"{arguments['name']!r} is no accessory")
    me.remove(arguments["name"])


FUNCTIONS = {WEAR: _wear, TAKE_OFF: _take_off}
NATIVES = {"Agent.accessories.read": _read}
