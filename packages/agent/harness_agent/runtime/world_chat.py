"""Which conversation it is in the world of another agent that something is said in.

Two agents that talk have each the conversation in their own world, and so each branch of it (`harness_agent.app.chat`). A message has another path in each, but the same `id`: what the
exchange called it when it was sent. A branch that somebody else began has its name from the `id` of the message that began it. So what is there is found by what is here.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from harness_agent.app import APP, participant_name
from harness_agent.app.chat import BRANCHED_FROM, MESSAGE, NAME, said_in
from harness_agent.app.conversations import number_at
from harness_agent.app.exchange import event_key, exchanged
from harness_agent.runtime.world_outside import NotDone
from harness_agent.world import NoSuchObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

CHAT = f"/{APP}/{NAME}"


def object_there(sender: Life, receiver: Life, path: str, platform: str) -> str | None:
    """The `object` with which the message at a path in the world of the sender enters that of the receiver: None if it is in no branch, the branch there, or if there is none yet the
    message that it begins from. `NotDone` if that one is not known there."""
    me, other = ({"platform": platform, "account": life.identity.id} for life in (sender, receiver))
    conversation, _, number = path.rpartition("/")
    with sender._world_lock:
        here = _Messages(sender, other)
        if (begins := here.begins(conversation)) is None:
            return None
        before = [(is_own, id) for message, is_own, id in here.of(conversation, before=int(number)) if id is not None]
        from_ = here.id(begins)
    with receiver._world_lock:
        there = _Messages(receiver, me)
        for is_own, id in before:
            if is_own:
                name, _ = said_in(me, f"{CHAT}/{participant_name(me)}/1", event_key(exchanged(NAME, MESSAGE, participant=me, id=id)))
                found = f"{CHAT}/{name}" if there.is_there(f"{CHAT}/{name}", id) else None
            else:
                found = (message := there.find(id)) and message.rpartition("/")[0]
            if found is not None:
                return found
        if from_ is None or (found := there.find(from_)) is None:
            raise NotDone("the message from which the conversation branches is not known there")
        return found


class _Messages:
    """The messages of the conversations with a participant in the world of a life, whose lock is held."""

    def __init__(self, life: Life, participant: dict[str, str]) -> None:
        self._life, self._name = life, participant_name(participant)
        outside = life._world_outside
        self._under_way = {} if outside is None else {path: id for id, path in outside.under_way().items()}

    def _content(self, path: str) -> dict[str, Any] | None:
        world = self._life.world
        try:
            return None if world is None else world.content(world.resolve(path))
        except NoSuchObject:
            return None

    def id(self, path: str) -> str | None:
        """What the exchange called a message; None if that is not known, as of one that an earlier version sent."""
        return (self._content(path) or {}).get("id") or self._under_way.get(path)

    def begins(self, conversation: str) -> str | None:
        """The path of the message from which a conversation branches; None if it is no branch."""
        if "branched" not in (self._content(conversation) or {}):
            return None
        world = self._life.world
        return world.path(dict(world.links(world.resolve(conversation)))[BRANCHED_FROM])

    def of(self, conversation: str, before: int | None = None) -> Iterator[tuple[str, bool, str | None]]:
        """The messages in the order they were said, up to the one with the number `before`: the path of each, whether it was sent from this world, and its `id`."""
        own = self._content(conversation) or {}
        for place in range(1, own.get("messages", 0) + 1):
            if (number := number_at(own, place)) == before:
                return
            path = f"{conversation}/{number}"
            yield path, "object" in self._content(path)["sender"], self.id(path)

    def find(self, id: str) -> str | None:
        """The path of the message with an `id`."""
        world = self._life.world
        for name, _ in [] if world is None else world.components(world.resolve(CHAT)):
            if name == self._name or name.startswith(f"{self._name}:"):
                for path, _, known in self.of(f"{CHAT}/{name}"):
                    if known == id:
                        return path
        return None

    def is_there(self, conversation: str, id: str) -> bool:
        """Whether a conversation is there, or will be when the message with this `id` enters."""
        return self._content(conversation) is not None or any(one["value"].get("id") == id for one in self._life.entering())
