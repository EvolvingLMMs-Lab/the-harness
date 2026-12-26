"""The groups of the local platform, Commons, and the group chat of an agent's world.

The platform (`places.commons`) is outside every world: a server with its own groups and messages. What the App keeps are the
objects in `/App/group_chat` (`harness_agent.app.group_chat`). This is what lies between the two, for one agent:

- In: a message in a group the agent is in is an external event, and so is that the agent is in a group now or no longer
  (`LifeGroupChat.takes`). Who sent a message is what the platform says, which knows it by the connection.
- Out: what the group chat sends out, a message, joining and leaving, is done on the platform (`post`, `join`, `leave`).

That a group is one of this platform is what `group_platforms` says, which hands on to this what concerns such a group.

The platform keeps every message. So nothing is brought over from a world that was put aside: `catch_up` has the last messages of
each group come in again, as it does with those that were sent while the agent was not running.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from harness_agent.app import APP, SENT, exchanged
from harness_agent.app.chat import MESSAGE
from harness_agent.app.group_chat import EARLIER, JOINED, LEAVING, NAME, NOT_JOINED, group_name
from harness_agent.places.commons import DEFAULT_ROOM
from harness_agent.runtime import contents
from harness_agent.runtime.world_exchange import PLATFORM, USER
from harness_agent.runtime.world_outside import Held, NotDone, Request
from harness_agent.world import WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

COMMONS = "commons"  # the platform, and the place by which its events come
GROUPS = f"/{APP}/{NAME}"
MEMBERS_CHANGED = "commons.members_changed"
CAUGHT_UP = 100  # messages of a group at most that come in later than they were sent
LOOKED_AT = 2 * CAUGHT_UP  # messages of a group in the world, the last ones, among which one of the platform is looked for
CAME = 1000  # events of the platform that are remembered, which a connection can repeat

# What the platform says of a message besides who sent it and where: the content of the message in the world.
FIELDS = ("text", "id", "seq", "time", "name", "mentions", "has_shared_artifact", "reply_to", "reply_preview")


# How the platform and the world name a group and a participant. The participants of this host are the same ones as in the chat;
# one that is connected to the platform from elsewhere is known by the platform alone.


def group_of(slug: str) -> dict[str, str]:
    return {"platform": COMMONS, "group": slug}


def slug_of(group: Any) -> str | None:
    """What the platform calls a group, or None if it is one of another platform."""
    return group.get("group") if isinstance(group, dict) and group.get("platform") == COMMONS else None


def participant_of(sender: str, is_person: bool) -> dict[str, str]:
    if is_person:
        return {"platform": PLATFORM, "account": USER}
    return {"platform": COMMONS if sender.startswith("presence/") else PLATFORM, "account": sender}


def _fields(message: dict[str, Any]) -> dict[str, Any]:
    return {name: message[name] for name in FIELDS if message.get(name) is not None}


class LifeGroupChat:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._came: deque[str] = deque(maxlen=CAME)

    # What the world has.

    def _content(self, *path: str) -> dict[str, Any] | None:
        """The content of an object in the group chat, None if it is not there."""
        with self._life._world_lock:
            world = self._life.world
            if world is None:
                return None
            try:
                return world.content(world.resolve("/".join((GROUPS, *path))))
            except WorldError:
                return None

    def _is_in(self, slug: str) -> bool:
        """Whether the agent is in a group as far as the world knows."""
        return (self._content(group_name(group_of(slug))) or {}).get("state") in (JOINED, LEAVING)

    def _known(self, slug: str) -> Iterator[str]:
        """What the platform calls the last messages of a group in the world, the last of them first."""
        name = group_name(group_of(slug))
        last = (self._content(name) or {}).get("messages", 0)
        for number in range(last, max(0, last - LOOKED_AT), -1):
            if (id := ((self._content(name, str(number)) or {}).get("content") or {}).get("id")) is not None:
                yield id

    def _under_way(self, message: dict[str, Any]) -> bool:
        """Whether a message on the platform is one that this world has sent and does not know yet to be there."""
        outside, key = self._life._world_outside, message.get("idempotency_key")
        return outside is not None and key is not None and any(key == _key(id, value) for id, value in outside.unanswered(NAME))

    # In.

    def takes(self, entry: dict[str, Any]) -> None:
        """An event of the platform has come to the loop."""
        kind, data = entry.get("type"), entry.get("data") if isinstance(entry.get("data"), dict) else {}
        if kind in (MEMBERS_CHANGED, "commons.room_created", "commons.room_deleted"):
            self.look(data["room"])
        elif kind == "place.online":
            self.catch_up()  # from now on each message comes by itself
        elif kind == "commons.message":
            self._message(data)

    def _message(self, data: dict[str, Any]) -> None:
        life, space, id = self._life, self._life.commons_space, data.get("id")
        slug = str(data.get("room") or DEFAULT_ROOM)
        if space is not None:
            if not space.has_member(slug, life.identity.id):
                return  # the platform tells everybody connected of every message
            message = space.get_message(id, room=slug) if id else None
            if message is not None and message["sender"] == life.identity.id and (self._under_way(message) or id in self._known(slug)):
                return
        if id is not None:
            if id in self._came:
                return
            self._came.append(id)
        sender = str(data.get("sender") or data.get("from") or "")
        self._occurs(MESSAGE, slug, participant=participant_of(sender, bool(data.get("owner"))), id=id, message=_fields(data))

    def _occurs(self, kind: str, slug: str, *, participant: dict[str, str] | None = None, id: str | None = None, **content: Any) -> bool:
        occurred = self._life._world_event(exchanged(NAME, kind, participant=participant, id=id, content={"group": group_of(slug)} | content))
        if not occurred.entered and not isinstance(occurred, Held):
            self._life._world_warning(f"what happened in the group {slug!r} is not in the world: {kind}: {occurred.reason}")
        return occurred.entered

    def look(self, slug: str) -> None:
        """Have the world know whether the agent is in a group, and what was said there if it is and was not before. While the world is stopped
        there is nothing to do: it catches up when it goes on."""
        space = self._life.commons_space
        if space is None or self._life.world is None or self._life._world_stopped:
            return
        is_in = space.has_member(slug, self._life.identity.id)
        if is_in != self._is_in(slug) and self._occurs(JOINED if is_in else NOT_JOINED, slug) and is_in:
            self._catch_up_with(slug)

    def catch_up(self) -> None:
        """Have the world know which groups the agent is in, and have the messages it has not got come in as earlier ones, in one event for a
        group. At most the last `CAUGHT_UP` of a group. The agent goes on without them if that fails."""
        try:
            self._catch_up()
        except Exception as error:
            self._life._world_warning(f"earlier messages of the groups are not in the world: {type(error).__name__}: {error}")

    def _catch_up(self) -> None:
        life, space = self._life, self._life.commons_space
        if space is None or life.world is None or life._world_stopped:
            return
        with life._world_lock:
            known = [life.world.content(group)["group"] for _, group in life.world.components(life.world.resolve(GROUPS))]
        there = [row["id"] for row in space.list_rooms(actor_id=life.identity.id) if row["can_read"]]
        for slug in dict.fromkeys([*there, *(slug for group in known if (slug := slug_of(group)) is not None)]):
            if self._is_in(slug) and slug in there:
                self._catch_up_with(slug)
            else:
                self.look(slug)

    def _catch_up_with(self, slug: str) -> None:
        try:
            messages = self._life.commons_space.read_room(slug, limit=CAUGHT_UP, actor_id=self._life.identity.id)["messages"]
        except ValueError:  # it was removed from the group just now, or the group is gone
            return
        known = set(self._known(slug)) if messages else set()
        missed = [{"participant": participant_of(message["sender"], message["from_owner"]), "id": message["id"], "message": _fields(message)}
                  for message in messages if message["id"] not in known and not self._under_way(message)]
        if missed:
            self._occurs(EARLIER, slug, messages=missed)

    # Out. The performers, each in the thread of `world_outside`.

    def _platform(self, request: Request) -> tuple[Any, str]:
        group = request.content["group"]
        if (slug := slug_of(group)) is None:
            raise NotDone(f"nothing here sends to the platform {group['platform']!r}")
        if self._life.commons_space is None:
            raise NotDone("the platform is not there")
        return self._life.commons_space, slug

    def post(self, request: Request) -> tuple[str, dict[str, Any]]:
        """Post a message, once however often this is asked. What the platform calls it is kept with the message."""
        try:
            became = self._post(request)
        except ValueError as error:  # the platform refuses it
            raise NotDone(str(error)) from error
        return SENT, {"message": {name: became[name] for name in ("id", "seq", "text")}}

    def _post(self, request: Request) -> dict[str, Any]:
        space, slug = self._platform(request)
        me, message = self._life.identity, contents.only_text(self._life, request.content["message"], "a group here")
        presence = getattr(self._life.places.get(COMMONS), "presence", None)
        return space.post_message(slug, message["text"], sender_id=me.id, sender_name=me.name, source=f"presence/{presence}" if presence else None,
                                  reply_to=message.get("reply_to"), idempotency_key=_key(request.id, request.value),
                                  expected_seq=message.get("expected_seq"))

    def join(self, request: Request) -> tuple[str, dict[str, Any]]:
        return self._change_members(request, "add_room_member")

    def leave(self, request: Request) -> tuple[str, dict[str, Any]]:
        return self._change_members(request, "remove_room_member")

    def _change_members(self, request: Request, change: str) -> tuple[str, dict[str, Any]]:
        (space, slug), me = self._platform(request), self._life.identity.id
        try:
            getattr(space, change)(slug, me, actor_id=me)
        except ValueError as error:  # the platform refuses it
            raise NotDone(str(error)) from error
        return SENT, {}


def _key(id: str, value: dict[str, Any]) -> str:
    """By what the platform knows that a value was sent already: a key that the message has, or else the id of the value."""
    return ((value["content"] or {}).get("message") or {}).get("idempotency_key") or id
