"""What the Agent wears: its hair, clothes, face and eyes, and accessories. Each is an object that the Agent contains, beside its behavior tree, its blackboard and its memory. There is no kind for any of them,
and all come and go in the same way; an Agent can have none or many. That an Agent looks like something is of this world: whoever has the world begin gives it what it wears then.

They come and go by two programs of the Agent, `WEAR` and `TAKE_OFF`, which it calls itself. What a participant gives it comes as an external event for the App, `ACCESSORIES`
(`harness_agent.app.installing`): the App creates an object for that, and if the participant puts it on the Agent, the App calls them. Whether it may is for the Agent to say, by its program `permit`: its
permissions say which objects may call a program of it, and `PARTICIPANTS` in its content for which participants these two do something. Whoever calls them for a participant says for which.

What is worn is not gone when it is taken off: it is at the top level then, and can be worn again (`harness_agent.app.given`). While it is worn only the Agent may have it removed or passed on.

What is in one is up to whoever makes it. The ways to draw one that are known where the Agent is drawn are these fields; one without them is worn all the same, and is not in the picture. Only what
is worn is in the picture:
- one of the fields of `DRAWN` with a value of that, and `colors`, `{part: "#rrggbb"}` with the parts that `parts` gives. `ALSO` says which fields go with it. All that has `decor` is drawn, and of
  what has another of these fields the last;
- with these, `template`, `seed` and `birthSeed`: the rest of a look is drawn from these numbers. All of a look have them, so that what stays is drawn as before when one is taken off;
- `asset` and `mount`, a signed shape and where it is worn (`harness_avatar`);
- `picture`, the bytes of a PNG, which is shown in place of all else; `color`, a color or the name of one, which stands for the Agent where no picture does.

CHOICES, REPLACEABLE: the names of the two programs, and these fields."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from harness_agent.agent import behavior_tree, blackboard, memory
from harness_agent.app import given
from harness_agent.app.component import given_object, only, takes
from harness_agent.app.exchange import is_participant, participant_name
from harness_agent.world.backends import default_permissions

WEAR = "wear"
TAKE_OFF = "take_off"
PROGRAMS = (WEAR, TAKE_OFF)
PARTICIPANTS = "participants"  # `{program: {name of a participant, or "*" for all others: true or false}}`; one of whom it says nothing is let
OWN_PARTS = (behavior_tree.NAME, blackboard.NAME, memory.NAME)  # without one of these it is no Agent

# As the page where a participant chooses them has them (`partner_face.js`), which a test compares.
DRAWN = {
    "hair": {
        "bob": "Bob", "long": "Long", "ringlets": "Curls", "page": "Hime", "braid": "Braids", "bun": "Buns", "tails": "Ponytail", "buzz": "Buzz", "fade": "Fade", "swept": "Side sweep",
        "ivy": "Ivy", "air": "Tousled", "curtain": "Curtains", "wave": "Waves", "spike": "Spikes", "fringe": "Fringe", "quiff": "Quiff", "shag": "Wolf cut", "curl": "Perm", "part": "Side part",
        "brush": "Slick back", "mushroom": "Mushroom", "pixie": "Pixie", "hawk": "Mohawk", "cloud": "Cloud", "undercut": "Undercut", "bowl": "Bowl cut", "comet": "Arched bangs",
        "flick": "Flipped", "tuft": "Cowlick", "split": "Split", "bare": "Shaved", "p0": "Sea waves", "p1": "Long part", "p2": "Moon curls", "p3": "Twin buns", "p4": "Twin tails",
        "p5": "Side braid", "p6": "Spiral curls", "p7": "Short part",
    },
    "wear": {
        "hoodie": "Hoodie", "tee": "T-shirt", "shirt": "Shirt", "knit": "Knit", "coat": "Coat", "suit": "Suit", "school": "Sailor", "east": "Mandarin", "robe": "Robe", "tech": "Techwear",
        "maid": "Apron", "scarf": "Scarf", "turtleneck": "Turtleneck", "jacket": "Jacket", "p0": "Navy dress", "p1": "Gown", "p2": "Mantle", "p3": "Uniform", "p4": "Lace dress",
        "p5": "Porcelain", "p6": "Star cape", "p7": "Ribbed tee",
    },
    "face": {"base": "Original", "soft": "Round", "oval": "Oval", "slim": "Long", "heart": "Heart", "box": "Square"},
    "eyes": {"base": "Natural", "p0": "Ocean", "p1": "Amber", "p2": "Lilac", "p3": "Two-tone", "p4": "Sky", "p5": "Indigo", "p6": "Mauve", "p7": "Chestnut"},
    "decor": {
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
    },
}
ALSO = {"hair": ("bangs", "coveredHair")}  # each a value as of the field itself
SEEDS = {"template": lambda one: type(one) is int and -1 <= one <= 7, "seed": lambda one: isinstance(one, str) and re.fullmatch(r"[A-Za-z0-9-]{1,64}", one),
         "birthSeed": lambda one: isinstance(one, str) and re.fullmatch(r"[0-9a-f]{64}", one)}
_PARTS = {"hair": ("main", "shine"), "wear": ("main", "sleeve", "collar", "trim"), "face": ("skin", "blush"), "eyes": ("left", "right"), "sun": ("sun", "sunCore")}
SHOWN = ("title", *DRAWN, *(name for names in ALSO.values() for name in names), *SEEDS, "colors", "asset", "mount", "picture", "color")  # the fields that a picture is drawn by

_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def parts(field: str, value: str) -> tuple[str, ...]:
    """What of it has a color of its own."""
    return _PARTS.get(value, (value,)) if field == "decor" else _PARTS[field]


def fields(one: Mapping[str, Any]) -> dict[str, Any]:
    """The content for one that is drawn by a field of `DRAWN`, from that field and those that go with it. Of the `colors`, by the parts of any, those of its own are taken."""
    field = next((name for name in DRAWN if name in one), None)
    if field is None or one[field] not in DRAWN[field]:
        raise ValueError(f"nothing is drawn as {one.get(field)!r}" if field else f"what is drawn has one of the fields {', '.join(DRAWN)}")
    also, colors = {name: one[name] for name in ALSO.get(field, ()) if one.get(name) is not None}, one.get("colors") or {}
    if wrong := next((value for value in also.values() if value not in DRAWN[field]), None):
        raise ValueError(f"nothing is drawn as {wrong!r}")
    seeds = {name: one[name] for name in SEEDS if name in one}
    if wrong := next((name for name, value in seeds.items() if not SEEDS[name](value)), None):
        raise ValueError(f"{seeds[wrong]!r} is no {wrong}")
    own = {part: colors[part] for part in parts(field, one[field]) if part in colors}
    if wrong := next((color for color in own.values() if not isinstance(color, str) or not _COLOR.fullmatch(color)), None):
        raise ValueError(f"a color is written as #rrggbb, not {wrong!r}")
    return {"title": DRAWN[field][one[field]], field: one[field]} | also | seeds | ({"colors": own} if own else {})


def shown(content: Mapping[str, Any]) -> dict[str, Any]:
    return {name: content[name] for name in SHOWN if name in content}


def create(me: Any, worn: Iterable[Mapping[str, Any]]) -> None:
    """The Agent creates each in itself, `{"name", "content"}`."""
    for one in worn:
        me.create(one["name"], _worn(me, one["content"]))


def _worn(me: Any, content: Mapping[str, Any]) -> dict[str, Any]:
    """The content of what is worn: that others may not have it removed or passed on is only so while it is, so what its permissions said of that is kept."""
    own = given.to_give(content)
    permissions, closed = own.get("permissions") or default_permissions(), (given.WHOLE, given.REMOVE)
    return own | {"permissions": permissions | dict.fromkeys(closed, only(me.id())), given.NOT_WORN: {name: permissions[name] for name in closed if name in permissions}}


def _not_worn(content: Mapping[str, Any]) -> dict[str, Any]:
    """The content that it has again when it is taken off."""
    own = {name: value for name, value in content.items() if name != given.NOT_WORN}
    if given.NOT_WORN in content:
        permissions = {name: who for name, who in own["permissions"].items() if name not in (given.WHOLE, given.REMOVE)}
        own["permissions"] = permissions | content[given.NOT_WORN]
    return own


def _whole(me: Any, path: str) -> Any:
    """All that the object at a path holds, or if it has no program for that what it gives to be read."""
    return me.call(path, given.WHOLE if given.WHOLE in me.programs(path) else given.READ)


def _let(me: Any, program: str, arguments: Mapping[str, Any]) -> None:
    """Refuse what is asked for a participant whom the Agent does not let."""
    if (by := arguments.get("participant")) is None:
        return
    if not is_participant(by):
        raise ValueError(f"{by!r} is no participant")
    who = me.content().get(PARTICIPANTS, {}).get(program, {})
    if who.get(name := participant_name(by), who.get("*", True)) is not True:
        raise ValueError(f"{me.path()!r} does not let {name} have it do {program!r}")


_FOR = "of a call that is made for a participant: who that is"


@takes({"name": "what it is called from now on"},
       {"object": "the path of an object that is to be worn, in place of `content`: what its program `whole` gives, or `read` if it has no such program, becomes what you wear, and it is removed "
                  "by its program `remove`",
        "content": "named fields, what it is to hold. It is in the picture of you if one of these is among them: "
                   + "; ".join(f"`{field}`, one of {', '.join(f'{value} ({title})' for value, title in values.items())}" for field, values in DRAWN.items())
                   + '. `colors` gives it other colors, `{part: "#rrggbb"}`: the part of a `decor` is that same name, and those of the others are '
                   + "; ".join(f"of `{field}` {', '.join(_PARTS[field])}" for field in DRAWN if field in _PARTS)
                   + ". `bangs` goes with `hair` and has the same values. If several have the same field, all but `decor` is drawn from the last",
        "participant": _FOR})
def _wear(me: Any, arguments: dict[str, Any]) -> str:
    """Wear something: hair, clothes, a face, eyes, an accessory or whatever else. Gives its path."""
    if unknown := set(arguments) - set(_wear.parameters):
        raise ValueError(f"nothing is worn with {', '.join(sorted(unknown))}")
    if ("object" in arguments) == ("content" in arguments):
        raise ValueError("what is worn is given as `content` or as `object`")
    _let(me, WEAR, arguments)
    path = given_object(me, arguments["object"]) if "object" in arguments else None
    content = arguments["content"] if path is None else _whole(me, path)
    if not isinstance(content, dict):
        raise ValueError("what is worn holds named fields")
    create(me, [{"name": arguments["name"], "content": content}])
    if path is not None:
        me.call(path, given.REMOVE)
        if me.path(path) is not None:
            raise ValueError(f"{path!r} did not remove itself")
    return f"{me.path()}/{arguments['name']}"


@takes({"name": "of what you wear: that of an object that you contain"}, {"participant": _FOR})
def _take_off(me: Any, arguments: dict[str, Any]) -> str | None:
    """Take something off that you wear. It is at the top level then. Gives its path."""
    if set(arguments) - {"participant"} != {"name"}:
        raise ValueError("what is worn is taken off by its name")
    name = arguments["name"]
    if name in OWN_PARTS:
        raise ValueError(f"{name!r} is a part of you, and not worn")
    _let(me, TAKE_OFF, arguments)
    if name not in me.components():
        raise ValueError(f"nothing that is called {name!r} is worn")
    path = f"{me.path()}/{name}"
    # It can have changed its own programs, and is to come off all the same.
    held = _whole(me, path) if {given.WHOLE, given.READ} & set(me.programs(path)) else {}
    if not isinstance(held, dict):
        held = {}
    me.remove(name)
    programs = {one: source for one, source in held.get("programs", {}).items() if isinstance(source, str)}  # those of an earlier version were none that the top level knows
    return given.give(me, name, _not_worn(held | {"programs": programs}))


@takes()
def _read(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """What one of an earlier version is read by."""
    return {name: value for name, value in me.content().items() if name not in ("programs", "parameters", "permissions", "location", "waits")}


FUNCTIONS: dict[str, Callable[..., Any]] = {WEAR: _wear, TAKE_OFF: _take_off}
NATIVES = {"Agent.accessories.read": _read}
