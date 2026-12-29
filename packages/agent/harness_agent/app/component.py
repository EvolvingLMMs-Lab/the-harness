"""How the objects a world begins with are written: a component of the App is a file with one `Component`, listed in
`initial_state.COMPONENTS`; the Agent is one `InitialAgent`."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from harness_agent.world.backends import Native
from harness_agent.world.parameters import takes  # noqa: F401  (`takes` is for the components)

# Who may call a program, as the permissions of an object say it.
ANYONE: dict[str, bool] = {"*": True}
NOBODY: dict[str, bool] = {"*": False}  # it is only executed for a startup or an event


def only(id: str) -> dict[str, bool]:
    """The object with this id and no other."""
    return NOBODY | {id: True}


def mine(me: Any, steps: str) -> str:
    """The path of what the object `me` itself contains, by its name, or of what contains that object, by `..`. It is the same wherever the current location of the object is."""
    return f"{me.path()}/{steps}"


def given_object(me: Any, path: Any) -> str:
    """The path from the top level of the object that a path in the arguments names, which is there."""
    found = me.given_path(path) if isinstance(path, str) and path else None
    if found in (None, "/"):
        raise ValueError(f"there is no object {path!r}")
    return found


def given_name(me: Any, given: Any) -> str | None:
    """The path from the top level of what is given in the arguments by its name in the object `me`, or by a path; None if there is nothing. It is a path if there is a `/` in it."""
    if not isinstance(given, str) or not given:
        return None
    return me.given_path(given) if "/" in given else me.path(mine(me, given))


def contained(me: Any, path: Any) -> str:
    """The path from the top level of an object in this one, which the arguments name by its path."""
    found = me.given_path(path) if isinstance(path, str) else None
    if found is None or not found.startswith(me.path() + "/"):
        raise ValueError(f"{me.path()!r} contains no {path!r}")
    return found


def component_name(me: Any, path: Any) -> str:
    """The name that an object, which the arguments name by its path, has directly in this one."""
    name = contained(me, path)[len(me.path()) + 1:]
    if "/" in name:
        raise ValueError(f"{path!r} is in something that {me.path()!r} contains")
    return name


def asked(me: Any, arguments: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """What a program is given, and who asked for it: the object that calls, or the participant when the object `me` itself calls, with an
    external event. From no other caller a participant is taken."""
    given, caller = dict(arguments), me.caller()
    if caller["id"] == me.id():
        return given, given.pop("participant")
    return given, {"object": caller["path"]}


# What the arguments hold.


def only_these(given: Any, *known: str) -> None:
    """Refuse what is no named fields, or has others than these."""
    if not isinstance(given, dict):
        raise ValueError(f"named fields are given, not {given!r}")
    if unknown := set(given) - set(known):
        raise ValueError(f"what can be given is {', '.join(known) or 'nothing'}, not {', '.join(sorted(unknown))}")


def text_in(given: Mapping[str, Any], name: str, empty: bool = False) -> str:
    """The text that is given under this name."""
    if not isinstance(value := given.get(name), str) or not (empty or value.strip()):
        raise ValueError(f"the {name} is text{'' if empty else ' and not empty'}")
    return value


def whole_number(given: Mapping[str, Any], name: str, otherwise: Any = None) -> Any:
    """The number that is given under this name, or `otherwise` if none is."""
    if (value := given.get(name)) is None:
        return otherwise
    if type(value) is not int:
        raise ValueError(f"{name} is a number, not {value!r}")
    return value


def limit_in(given: Mapping[str, Any], otherwise: int, at_most: int) -> int:
    """How many of something are asked for."""
    if not 1 <= (limit := whole_number(given, "limit", otherwise)) <= at_most:
        raise ValueError(f"the limit is a number from 1 to {at_most}")
    return limit


def last_of(things: Iterable[tuple[Any, dict[str, Any]]], limit: int, since: Any = None) -> tuple[list[dict[str, Any]], Any]:
    """The last of the things in an object, the earliest of them first: at most `limit`, and only those after the time `since`; and what to give as `before` for those
    that precede, None if there are no more. `things` gives them from the last one back, each after what `before` names it by, and is asked for no more than are needed."""
    if since is not None and type(since) not in (int, float):
        raise ValueError("since is a time")
    found: list[dict[str, Any]] = []
    first = None
    for name, thing in things:  # the time of the world goes on, so what precedes is not later
        if since is not None and (thing["time"] is None or thing["time"] <= since):
            break
        if len(found) == limit:
            return found[::-1], first
        found.append(thing)
        first = name
    return found[::-1], None


def native(name: str) -> dict[str, str]:
    """A program that is the function registered under this name (`Component.natives`)."""
    return {"native": name}


def having(**programs: tuple[Any, dict[str, bool]]) -> dict[str, Any]:
    """The fields of a content that hold its programs, each given with who may call it."""
    return {"programs": {name: program for name, (program, _) in programs.items()},
            "permissions": {name: who for name, (_, who) in programs.items()}}


@dataclass(frozen=True)
class Component:
    """One object that the App contains when a world begins.

    `content` gives the initial content of the object, from the id of the App. An initial content can name a
    `startup`, which creates what the object contains from the beginning. `receive` is the program of the object that
    the App calls with the value of an external event for this component (`exchange`); only the App should be
    allowed to call it. It returns what happened, `{"kind": what happened, "object": the path of the object it happened to}`
    with further fields where the kind has them, or None if nothing did that concerns another object. `object` is None if
    there is none; that is still something that happened. If it happened to a part of the content of that object which is no object
    itself, there is also `read`, the arguments with which the program `read` of the object gives that part. The `participant` of it is added to
    what it returns (`participants`). The App adds the name of the
    component as `component`, and the programs of other objects that wait for an external event are executed with this as the value. What came from
    outside reaches the component alone; who wants more calls a program of the object.
    `natives` are the functions behind the native programs of the object and of all that is ever
    created in it, by names that begin with the name of the component. `brought_in` has those of them that are the program `read` of an
    object which stands for something outside that a participant connected (`participants`).
    `open` are the programs for other objects, of which participants decide who may call them (`consent`). A component that has some also gets the
    program for that, and `receive` hands it the events by which they do. `at_first` are those of the `open` programs that the
    Agent may call and no other object, until a participant decides otherwise.
    `renewed` is the program of the object that is executed, before anything else happens, in a world that began with an earlier version, after its objects have the programs and the fields they have
    now (`upgrade`): for what only the component itself can say of what it contains. It is executed after each version, so it does nothing where all is as it is now.
    """

    name: str
    content: Callable[[str], dict[str, Any]]
    receive: str
    natives: Mapping[str, Native] = field(default_factory=dict)
    open: tuple[str, ...] = ()
    brought_in: tuple[str, ...] = ()
    at_first: tuple[str, ...] = ()
    renewed: str | None = None


@dataclass(frozen=True)
class InitialAgent:
    """The Agent when a world begins.

    `content` and `natives` are as for a `Component`, the names of the natives beginning with `Agent.`. A startup can
    have the object wait for external events, which it is told of as `Component.receive` says, and for the clock, and creates what it
    contains from the beginning.
    """

    content: Callable[[str], dict[str, Any]]
    natives: Mapping[str, Native] = field(default_factory=dict)
    name: ClassVar[str] = "Agent"
