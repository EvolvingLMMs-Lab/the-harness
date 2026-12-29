"""How the objects a world begins with are written: a component of the App is a file with one `Component`, listed in
`initial_state.COMPONENTS`; the Agent is one `InitialAgent`."""

from __future__ import annotations

from collections.abc import Callable, Mapping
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
