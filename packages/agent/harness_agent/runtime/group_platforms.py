"""Which code handles a group of the group chat: this follows from the platform in the group, `{"platform": platform, "group": group}`,
and from nothing else.

`PLATFORMS` is the one place that says it: the platforms of this host. The groups of what a participant connected are in the object of that, and not in the group chat; one that an
earlier version had there is of none of these (`NO_PLATFORM`). What the world sends out, and what is brought over from a world that was put aside, both ask here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from harness_agent.app.chat import MESSAGE
from harness_agent.app.group_chat import JOIN, LEAVE, NAME
from harness_agent.runtime import life_group_chat
from harness_agent.runtime.world_outside import NotDone, Request

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life


@dataclass(frozen=True)
class GroupPlatform:
    """`performers` do what the world sends out, by its kind. `has_messages`: the platform keeps them, and what a new world lacks comes from
    there again (`Life.group_chat.catch_up`). `here`: it is one of this host."""

    performers: Mapping[str, Callable[[Life, Request], tuple[str, dict[str, Any]]]]
    has_messages: bool
    here: bool = True


NO_PLATFORM = GroupPlatform({}, has_messages=False, here=False)
PLATFORMS = {
    life_group_chat.COMMONS: GroupPlatform(
        {MESSAGE: lambda life, request: life.group_chat.post(request), JOIN: lambda life, request: life.group_chat.join(request),
         LEAVE: lambda life, request: life.group_chat.leave(request)}, has_messages=True),
}


def platform_of(group: Any) -> GroupPlatform:
    platform = group.get("platform") if isinstance(group, dict) else None
    return PLATFORMS.get(platform, NO_PLATFORM) if isinstance(platform, str) else NO_PLATFORM


def register(life: Life) -> None:
    """Have what the group chat of this life sends out be sent by the platform of the group."""
    for kind in (MESSAGE, JOIN, LEAVE):
        life.register_outside(NAME, kind, partial(_send_out, life), repeatable=False)  # what may be done again does not `begin`


def _send_out(life: Life, request: Request) -> tuple[str, dict[str, Any]]:
    group, kind = request.content["group"], request.value["kind"]
    if (performer := platform_of(group).performers.get(kind)) is None:
        raise NotDone(f"nothing here sends to the platform {group['platform']!r}: {kind}")
    return performer(life, request)
