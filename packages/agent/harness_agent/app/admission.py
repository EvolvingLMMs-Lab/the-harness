"""Who may come in: whose messages become messages of this world, as the object that takes them decides it by its own content.

It is the same for the chat, the group chat and every object of what a participant connected. The content has

- `admission`, how it is decided of `people`, and apart from that of `groups`, who are not listed: `ASK_FIRST`, a participant whose consent counts is asked;
  `LISTED`, they do not come in; `EVERYONE`, they do;
- `admitted`, the `people` and the `groups` that are listed, by their names. One of a group can say what of it is heard, `hears`: `ALL`, or only what is
  `ADDRESSED` to the account. That is judged here too;
- `refused`, those that a participant did not let in, or not any more. Nothing is asked for them again;
- `asking`, those of whom a participant is asked, with the name of the request.

What somebody says that is not let in becomes no message. If it is to be asked, the object contains a request, `request-<number>`, which every object may read: who it is, since when, and how
much was said, and not what. That is in an object that the request contains, `words`, whose programs only the request calls; and `read_request` of the deciding object gives it to
those that participants let call that. What the same one says until it is answered is added there, and nobody is told of it once more. A request has no time after which it is over.
Once it is admitted all that was said becomes messages, in the order in which it was said.

CHOICE, REPLACEABLE: `WORDS` of them are in one such object, and then there is another one. One object for each would have a signal of its own arrive at the
Agent for each, so somebody who is not let in could have it wake the model time and again.

A participant whose consent counts decides, by the events of `consent`:

- `ADMIT`, `{"request": name}`: whom a request is of comes in, and with `"admitted": false` does not. Or `{"people": [participant, ...], "groups": [name, ...]}`: these come in from now on, and
  with `"admitted": false` not any more.
- `ADMISSION`, with any of `people` and `groups`, how it is decided, `hears`, `{group: ALL or ADDRESSED}`, and where the object has that, `each`, whether every message that is sent waits for a
  participant.

The program `admit` does the first for an object. At first only the App and the object itself may call it, and `read_request`; participants can allow the Agent either."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from harness_agent.app.component import ANYONE, given_name, having, mine, native, only, only_these, takes
from harness_agent.app.consent import ADMIT, ADMITTING, closed, counts
from harness_agent.app.exchange import participant_name
from harness_agent.world.backends import Native
from harness_agent.world.parameters import A_PATH, YES_OR_NO

PEOPLE = "people"
GROUPS = "groups"

ASK_FIRST = "ask first"
LISTED = "only those listed"
EVERYONE = "everyone"
WAYS = (ASK_FIRST, LISTED, EVERYONE)

ALL = "all"
ADDRESSED = "addressed"

# What is judged of something that was said.
IN, ASKS, OUT = "in", "asks", "out"

ARRIVED = "asks to come in"  # the kind of what happened then
PREFIX = "request-"
WORDS = 200  # in one object

# The states of a request.
WAITING = "waiting"
ADMITTED = "admitted"
REFUSED = "refused"

OPEN = ("admit", "read_request")

ONE_REQUEST = {"request": ("the name or the path of a request that is in this object", A_PATH)}  # what its programs take


def fields(people: str = EVERYONE, groups: str = EVERYONE) -> dict[str, Any]:
    """What an object begins with that decides who comes in."""
    return {"admission": {PEOPLE: people, GROUPS: groups}, "admitted": {PEOPLE: {}, GROUPS: {}}, "refused": {PEOPLE: {}, GROUPS: {}}, "asking": {PEOPLE: {}, GROUPS: {}}, "arrivals": 0}


def programs(name: str, container: str | None) -> dict[str, tuple[Any, dict[str, bool]]]:
    """Its programs for that, for `having`, registered as `<name>.<program>`."""
    return {ADMITTING: (native(f"{name}.{ADMITTING}"), closed(container)), "admit": (native(f"{name}.admit"), closed(container)),
            "read_request": (native(f"{name}.read_request"), closed(container))}


def way(own: Mapping[str, Any], what: str) -> str:
    return (own.get("admission") or {}).get(what, EVERYONE)


def listed(own: Mapping[str, Any], what: str, name: str) -> dict[str, Any] | None:
    """What is written of one that is admitted."""
    return ((own.get("admitted") or {}).get(what) or {}).get(name)


def is_refused(own: Mapping[str, Any], what: str, name: str) -> bool:
    return name in ((own.get("refused") or {}).get(what) or {})


def judged(own: Mapping[str, Any], what: str, name: str, addressed: bool = True, hears: str = ALL) -> str:
    """Whether what one of the `people` or in one of the `groups` says comes in. `hears` is what is heard of a group of which nothing else is said."""
    if not addressed and ((listed(own, what, name) or {}).get("hears") or hears) == ADDRESSED:
        return OUT
    if listed(own, what, name) is not None:
        return IN
    if is_refused(own, what, name):
        return OUT
    return {EVERYONE: IN, LISTED: OUT, ASK_FIRST: ASKS}[way(own, what)]


def with_admitted(own: dict[str, Any], what: str, name: str, one: dict[str, Any]) -> dict[str, Any]:
    """The content with one more that is let in."""
    own = {**fields(), **own}
    return own | {"admitted": own["admitted"] | {what: own["admitted"][what] | {name: {**(own["admitted"][what].get(name) or {}), **one}}},
                  "refused": own["refused"] | {what: {other: kept for other, kept in own["refused"][what].items() if other != name}}}


def _with_refused(own: dict[str, Any], what: str, name: str, one: dict[str, Any]) -> dict[str, Any]:
    own = {**fields(), **own}
    return own | {"admitted": own["admitted"] | {what: {other: kept for other, kept in own["admitted"][what].items() if other != name}},
                  "refused": own["refused"] | {what: own["refused"][what] | {name: one}}}


# Somebody comes who is not let in yet.


def waiting(own: Mapping[str, Any], what: str, name: str) -> str | None:
    """The name of the request of one that waits."""
    return ((own.get("asking") or {}).get(what) or {}).get(name)


def _asking(own: dict[str, Any], what: str, name: str, request: str | None) -> dict[str, Any]:
    others = {one: there for one, there in own["asking"][what].items() if one != name}
    return own | {"asking": own["asking"] | {what: others if request is None else others | {name: request}}}


def arrive(me: Any, what: str, name: str, who: dict[str, Any], held: dict[str, Any]) -> tuple[str, bool]:
    """Write down that somebody is there, and what was said. Gives the path of the request and whether it is a new one. `who` is shown of it."""
    own = {**fields(), **me.content()}
    if (there := waiting(own, what, name)) is None:
        number = own["arrivals"] + 1
        there = f"{PREFIX}{number}"
        me.change(_asking(own | {"arrivals": number}, what, name, there))
        me.create(there, who | {"what": what, "name": name, "time": me.time(), "last": me.time(), "said": 0, "state": WAITING} | having(
            read=(native("admission.request.read"), ANYONE), of=(native("admission.request.of"), only(me.id())), keep=(native("admission.request.keep"), only(me.id())),
            words=(native("admission.request.words"), only(me.id())), settle=(native("admission.request.settle"), only(me.id()))))
        me.call(mine(me, there), "keep", {"held": held})
        return mine(me, there), True
    me.call(mine(me, there), "keep", {"held": held})
    return mine(me, there), False


def _request_name(me: Any, name: Any) -> str:
    """The name of a request, from that or from its path."""
    path = given_name(me, name)
    found = path.removeprefix(me.path() + "/") if path is not None else ""
    if not found.startswith(PREFIX) or "/" in found:
        raise ValueError(f"{me.path()!r} has no request {name!r}")
    return found


# Becomes a message what was held: gives the path of what now contains it, None if there is none.
Becomes = Callable[[Any, dict[str, Any]], Any]


def natives(name: str, becomes: Becomes) -> dict[str, Native]:
    """The programs of an object that decides who comes in."""
    def settled(me: Any, given: dict[str, Any], by: Any) -> dict[str, Any] | None:
        let_in = given.get("admitted", True)
        if type(let_in) is not bool:
            raise ValueError("whether somebody is admitted is true or false")
        told = {"kind": ADMIT, "admitted": let_in}
        if "request" in given:
            there = _request_name(me, given["request"])
            what, who, state = me.call(mine(me, there), "of")
            if state == (now := ADMITTED if let_in else REFUSED):
                return None
            own = _asking({**fields(), **me.content()}, what, who, None)
            me.change((with_admitted if let_in else _with_refused)(own, what, who, {"time": me.time(), "by": by}))
            held = me.call(mine(me, there), "words") if let_in and state == WAITING else []
            me.call(mine(me, there), "settle", {"state": now, "by": by})
            into = [becomes(me, one) for one in held]
            return told | {"object": next((path for path in into if path is not None), mine(me, there))}
        own, before = me.content(), me.content()
        for what in (PEOPLE, GROUPS):
            for one in given.get(what, []):
                who = participant_name(one) if what == PEOPLE else one
                if not isinstance(who, str) or not who:
                    raise ValueError(f"no name of a group: {one!r}")
                if (listed(own, what, who) is not None) != let_in or not let_in and not is_refused(own, what, who):
                    own = (with_admitted if let_in else _with_refused)(own, what, who, {"time": me.time(), "by": by})
        if own == before:
            return None
        me.change(own)
        for what in (PEOPLE, GROUPS):  # those that wait and were named now
            for one in given.get(what, []):
                if (there := waiting(me.content(), what, participant_name(one) if what == PEOPLE else one)) is not None:
                    settled(me, {"request": there, "admitted": let_in}, by)
        return told | {"object": me.path()}

    def admitting(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
        kind, given, own = arguments["kind"], arguments["content"], {**fields(), **me.content()}
        counts(me, own, arguments["participant"])
        if kind == ADMIT:
            only_these(given, "request", PEOPLE, GROUPS, "admitted")
            return settled(me, given, arguments["participant"])
        only_these(given, PEOPLE, GROUPS, "hears", "each")
        if any(given.get(what, ASK_FIRST) not in WAYS for what in (PEOPLE, GROUPS)):
            raise ValueError(f"who comes in is decided by one of {', '.join(WAYS)}")
        new = own | {"admission": own["admission"] | {what: given[what] for what in (PEOPLE, GROUPS) if what in given}}
        for group, hears in given.get("hears", {}).items():
            if listed(new, GROUPS, group) is None or hears not in (ALL, ADDRESSED):
                raise ValueError(f"of a group that is admitted {ALL} is heard or what is {ADDRESSED}")
            new = with_admitted(new, GROUPS, group, {"hears": hears})
        if "each" in given:
            if "each" not in own["admission"] or type(given["each"]) is not bool:
                raise ValueError(f"{me.path()!r} sends its messages without asking for each")
            new = new | {"admission": new["admission"] | {"each": given["each"]}}
        if new == own:
            return None
        me.change(new)
        return {"kind": kind, "object": me.path()}

    @takes(ONE_REQUEST, {"admitted": ("false if it is refused", YES_OR_NO)})
    def admit(me: Any, arguments: dict[str, Any]) -> str:
        """Gives the path of what the messages are in now that were held."""
        only_these(arguments, "request", "admitted")
        return (settled(me, arguments, {"object": me.caller()["path"]}) or {"object": mine(me, _request_name(me, arguments["request"]))})["object"]

    @takes(ONE_REQUEST)
    def read_request(me: Any, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        """What was said until now by whom a request is of."""
        only_these(arguments, "request")
        return [{part: one[part] for part in ("by", "content", "time")} for one in me.call(mine(me, _request_name(me, arguments["request"])), "words")]

    return {f"{name}.{ADMITTING}": admitting, f"{name}.admit": admit, f"{name}.read_request": read_request}


# A request, and what was said.


@takes()
def _read(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items() if name in ("participant", "group", "title", "from", "time", "last", "said", "state")}


def _of(me: Any, _arguments: dict[str, Any]) -> list[str]:
    own = me.content()
    return [own["what"], own["name"], own["state"]]


def _keep(me: Any, arguments: dict[str, Any]) -> None:
    own, held = me.content(), arguments["held"]
    if held.get("event") is not None and any(held["event"] in me.call(mine(me, name), "events") for name in me.components()):
        return  # the platform repeats it
    name = f"words-{own['said'] // WORDS + 1}"
    if me.path(mine(me, name)) is None:
        me.create(name, {"said": []} | having(read=(native("admission.words.read"), only(me.id())), events=(native("admission.words.events"), only(me.id())),
                                              add=(native("admission.words.add"), only(me.id()))))
    me.call(mine(me, name), "add", held | {"time": me.time()})
    there = own.get("from", [])
    me.change(own | {"said": own["said"] + 1, "last": me.time()} | ({"from": [*there, held["by"]]} if "from" in own and held["by"] not in there else {}))


def _words(me: Any, _arguments: dict[str, Any]) -> list[dict[str, Any]]:
    return [one for name in sorted(me.components(), key=lambda name: int(name.rpartition("-")[2])) for one in me.call(mine(me, name), "read")]


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    me.change(me.content() | {"state": arguments["state"], "answered": me.time(), "answered_by": arguments["by"]})
    if arguments["state"] == ADMITTED:  # they are messages now
        for name in me.components():
            me.remove(name)


NATIVES: dict[str, Native] = {
    "admission.request.read": _read,
    "admission.request.of": _of,
    "admission.request.keep": _keep,
    "admission.request.words": _words,
    "admission.request.settle": _settle,
    "admission.words.read": lambda me, _arguments: me.content()["said"],
    "admission.words.events": lambda me, _arguments: [one["event"] for one in me.content()["said"] if one.get("event")],
    "admission.words.add": lambda me, held: me.change(me.content() | {"said": [*me.content()["said"], held]}),
}
