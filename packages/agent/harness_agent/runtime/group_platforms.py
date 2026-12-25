"""Which code handles a group of the group chat: this follows from the platform in the group, `{"platform": platform, "group": group}`,
and from nothing else.

`PLATFORMS` is the one place that says it. A platform with code of its own has its line there; the groups of every other platform are
those of the platforms that packages connect, `CONNECTED`. What `world_onward` has for the group chat, what its world sends out, and
what is brought over from a world that was put aside all ask here. So a message is handled by one of them alone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from harness_agent.app.chat import MESSAGE
from harness_agent.app.group_chat import JOIN, LEAVE, NAME
from harness_agent.runtime import life_chat, life_group_chat
from harness_agent.runtime.world_outside import NotDone, Request
from harness_agent.world import NoSuchObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life


@dataclass(frozen=True)
class GroupPlatform:
    """`came(life, happened)` tells the behaviour tree of a message (`world_onward.HAPPENED`). `may` has the checks before a turn calls a
    program of the group chat, by its name (`world_onward.BEFORE`). `performers` do what the world sends out, by its kind. `has_messages`:
    the platform keeps them, and what a new world lacks comes from there again (`Life.group_chat.catch_up`)."""

    came: Callable[[Life, dict[str, Any]], Any]
    may: Mapping[str, Callable[[Life, str, str, dict[str, Any]], None]]
    performers: Mapping[str, Callable[[Life, Request], tuple[str, dict[str, Any]]]]
    has_messages: bool


CONNECTED = GroupPlatform(
    life_chat.message_came, {"send": life_chat.may_send}, {MESSAGE: lambda life, request: life.world_chat.send_out(request)}, has_messages=False)
PLATFORMS = {
    life_group_chat.COMMONS: GroupPlatform(
        life_group_chat.message_came,
        {"send": life_group_chat.may_send, JOIN: life_group_chat.may_join, LEAVE: life_group_chat.may_leave},
        {MESSAGE: lambda life, request: life.group_chat.post(request), JOIN: lambda life, request: life.group_chat.join(request),
         LEAVE: lambda life, request: life.group_chat.leave(request)}, has_messages=True),
}


def platform_of(group: Any) -> GroupPlatform:
    platform = group.get("platform") if isinstance(group, dict) else None
    return PLATFORMS.get(platform, CONNECTED) if isinstance(platform, str) else CONNECTED


def message_came(life: Life, happened: dict[str, Any]) -> Any:
    """A participant sent a message in a group, which is the object that contains the message."""
    with life._world_lock:
        if life.world is None:
            return False
        try:
            group = life.world.content(life.world.resolve(happened["object"].rpartition("/")[0]))["group"]
        except NoSuchObject:
            return None
    return platform_of(group).came(life, happened)


def may(program: str) -> Callable[[Life, str, str, dict[str, Any]], None]:
    def check(life: Life, chat: str, path: str, arguments: dict[str, Any]) -> None:
        if (one := platform_of(arguments.get("group")).may.get(program)) is not None:
            one(life, chat, path, arguments)

    return check


def register(life: Life) -> None:
    """Have what the group chat of this life sends out be sent by the platform of the group."""
    for kind in (MESSAGE, JOIN, LEAVE):
        life.register_outside(NAME, kind, partial(_send_out, life), repeatable=False)  # what may be done again does not `begin`


def _send_out(life: Life, request: Request) -> tuple[str, dict[str, Any]]:
    group, kind = request.content["group"], request.value["kind"]
    if (performer := platform_of(group).performers.get(kind)) is None:
        raise NotDone(f"nothing here sends to the platform {group['platform']!r}: {kind}")
    return performer(life, request)
