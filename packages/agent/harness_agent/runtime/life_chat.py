"""The messages of the chat and the group chat of an agent's world, and what is outside it: the person at the frontends, the platforms
that packages connect (`places.channels`), and the behaviour tree.

In: what a participant sends is a message in the world before anything else is done with it. What came by a connected platform, and
what another agent sent, is then given to the behaviour tree as the event it knows (`message_came`). What the person at a frontend
says in the main conversation is answered by the turn the route begins, and no event is made of it (`LifeChat.said`).

Out: what the agent says is a message in the world first, sent by its Agent, and `LifeChat.send_out` has the platform send it. The
model does not call `send` itself yet for what it says by ending a turn or with its other tools: `Life._deliver` and `Life.act` do it
for the model. Once only the call counts, that goes.

On a connected platform a participant is known as `{"platform": the id of the place, "account": what follows "private:"}` and a group as
`{"platform": the id of the place, "group": what the platform calls the chat}`. What came from there is kept whole: the message is the text
and, as `entry`, the rest of what the platform handed over.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import APP, NOT_SENT, SENT, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.chat import KEPT, MESSAGE, NAME as CHAT, SENDING
from harness_agent.app.exchange import EVENTS_KEPT, event_key
from harness_agent.app.group_chat import JOINED, NAME as GROUP_CHAT, group_name
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.world_exchange import ANSWER, PLATFORM
from harness_agent.runtime.world_outside import INTERRUPTED, NotDone, Request
from harness_agent.world import NoSuchObject, Occurred, WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

CAME = "chat.message"  # what the tree knows a message of another participant on this host as
AT_ONCE = 100  # messages of a world that was put aside, in one event
ABOUT = ("sender", "content", "time", "state", "reason")  # what a message holds besides its programs


def _with(platform: str, thing: str) -> tuple[str, dict[str, Any]]:
    """The component that a chat of a connected platform belongs to, and the participant or the group it is with."""
    kind, _, account = thing.partition(":")
    if kind == "private":
        return CHAT, {"participant": {"platform": platform, "account": account}}
    return GROUP_CHAT, {"group": {"platform": platform, "group": thing}}


def _path(component: str, who: dict[str, Any]) -> str:
    return f"/{APP}/{component}/{group_name(who['group']) if 'group' in who else participant_name(who['participant'])}"


def _reason(outcome: dict[str, Any]) -> str:
    """Why a platform did not do what it was asked for."""
    reason = outcome.get("reason")
    said = (reason.get("code"), reason.get("text")) if isinstance(reason, dict) else (reason,)
    return ": ".join(str(part) for part in (outcome.get("end"), *said) if part)


class LifeChat:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._answered: deque[str | None] = deque(maxlen=EVENTS_KEPT)  # the events of messages that a turn was begun for
        self._told_closed = False
        self._sent = threading.Condition()
        self._later: dict[str, Callable[[dict[str, Any]], None]] = {}  # by the path of a message: who is told what became of it
        self._outcomes: dict[str, dict[str, Any] | None] = {}  # the same of those somebody waits for; None until it is known

    def _warn(self, reason: str | None) -> None:
        """Say that something is not in the world. As long as there is no world this is said once."""
        closed = self._life.world is None
        if not (closed and self._told_closed):
            self._life._world_warning(f"what is said is not in the world: {reason}")
        self._told_closed = closed

    # In.

    def said(self, event: Callable[..., Occurred], text: str, *, files: tuple | list = (), id: str | None = None, **more: Any) -> None:
        """The person at a frontend says something in the main conversation, and the caller has it answered. `event(component, kind,
        content=, id=)` has it occur as what the person did. `files` are ids of attachments: a message holds what they are and their
        ids, by which `Chats.attachments` of the main conversation has them; the files stay where they are."""
        content = {"text": text, **more}
        if files:
            content["files"] = [{name: row.get(name) for name in ("id", "name", "type", "size")}
                                for row in self._life.chats.attachments(MAIN, list(files))]
        id = id or uuid.uuid4().hex
        self._answered.append(event_key({"kind": MESSAGE, "participant": PERSON, "id": id}))
        occurred = event(CHAT, MESSAGE, content=content, id=id)
        if not occurred.entered:
            self._warn(occurred.reason)

    def handed_over(self, place: str | None, entry: dict[str, Any]) -> tuple:
        """The item for the loop of the life for what a place pushed. If it is a message that a participant sent, it goes into the world
        first and from there where it always went; if the world does not take it, it goes there all the same."""
        value = self._as_event(place, entry)
        if value is None:
            return "event", place, entry

        def occurred(became: Occurred) -> None:  # in the loop
            if became.entered:
                self._life._world_look()
            elif not self._life.closing.is_set():
                self._warn(became.reason)
                self._life._event(place, entry)

        return "world_event", value, occurred

    def _as_event(self, place: str | None, entry: dict[str, Any]) -> dict[str, Any] | None:
        """The external event for a message that came by a connected platform. None if the entry is something else: not what the
        platform declares as the event of a message, or without anybody who sent it, as a notification is, or the agent's own."""
        declared, data = self._life.channel_kinds.get(place), entry.get("data")
        if not declared or place == PLATFORM or entry.get("type") != declared["messages"]["event"] or not isinstance(data, dict):
            return None
        thing, id = data.get("chat"), data.get("message")
        if not isinstance(thing, str) or not thing.removeprefix("private:") or self._life._own(place, entry):
            return None
        component, who = _with(place, thing)
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        content: dict[str, Any] = {"text": text, "entry": entry | {"data": data | ({"text": None} if text else {})}}  # it is there once
        if component == GROUP_CHAT:
            by = data.get("from")
            if not isinstance(by, str) or not (account := by.removeprefix(f"{declared.get('kind') or place}:")):
                return None
            who, content = {"participant": {"platform": place, "account": account}}, who | {"message": content}
        return exchanged(component, MESSAGE, content=content, id=id if isinstance(id, str) and id else None, **who)

    def _to_be_told(self, path: str) -> tuple[str, dict[str, Any]] | None:
        """The platform a message came by and the event it is for the tree. None if a turn was begun for it, or it came before."""
        with self._life._world_lock:
            world = self._life.world
            try:
                message = world.resolve(path)
            except NoSuchObject:
                return None
            around = world.container(message)
            content, container = world.content(message)["content"], world.content(around)
            taken = next((one for one in world.executions(object=around, program="receive", latest_first=True) if one.result == path), None)
        if taken is None or all(change.how != "created" for change in taken.changed):
            return None
        name = path.rpartition("/")[2]
        if any(key in self._answered for key, made in container.get("events", ()) if made == name):
            return None
        who = container.get("participant") or container["group"]
        if who["platform"] == PLATFORM:  # what is called `entry` in the content is then of whoever sent it, and says nothing
            if "group" in who:
                return None
            return PLATFORM, {"type": CAME, "source": "outside", "data": {
                "chat": f"private:{who['account']}", "from": f"{PLATFORM}:{who['account']}", "name": who["account"],
                "text": content["text"], "message": path, "addressed": True, "owner": False}}
        if (entry := content.get("entry")) is None:  # it did not come by a platform that a package connects
            return None
        return who["platform"], entry | {"data": entry["data"] | ({"text": content["text"]} if content["text"] else {})}

    # Out.

    def has(self, platform: str | None, thing: str | None) -> bool:
        """Whether the world has a conversation or a group for a chat of a platform."""
        if not platform or not thing or not thing.removeprefix("private:"):
            return False
        component, who = _with(platform, thing)
        with self._life._world_lock:
            try:
                return self._life.world is not None and self._life.world.resolve(_path(component, who)) is not None
            except NoSuchObject:
                return False

    def say(self, chat: str, platform: str, thing: str, text: str) -> None:
        """Send a message, for the turn in `chat`, and do not wait for what becomes of it."""
        try:
            self._send(chat, *_with(platform, thing), {"text": text})
        except (WorldError, sqlite3.Error) as error:
            self._warn(str(error))

    def _send(self, chat: str, component: str, who: dict[str, Any], content: dict[str, Any]) -> str:
        life = self._life
        with life._world_lock:
            me = life._agent_in_world()
            life._world_asker.turn = chat, life.levels.get(chat, "own")
            try:
                return me.call(f"/{APP}/{component}", "send", who | {"content": content})
            finally:
                del life._world_asker.turn
                life._world_changed()

    def act(self, chat: str, place: Any, verb: str, obj: Any, args: Any, *, said_in: str | None = None,
            later: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any] | None:
        """What `place.act` does and gives. But what the platform declares as sending a message is sent from the world: this waits until
        the platform did it. The loop does not wait if it can be told by `later`; then this gives None. `said_in` is the chat of the
        platform that a message to be replied to is in, if that is not the one `chat` is about."""
        life = self._life
        names = (life.channel_kinds.get(place.id) or {}).get("messages") or {}
        if not verb or verb not in (names.get("send"), names.get("reply")) or not isinstance(args, dict) or not isinstance(args.get("text"), str):
            return place.act(verb, args, obj)
        reply = verb != names.get("send")
        thing = (said_in or self._said_in(chat, place)) if reply else obj
        if life.world is None or not isinstance(thing, str) or not thing:
            self._warn("this agent has no open world" if life.world is None else f"it is not known where {obj!r} was said")
            return place.act(verb, args, obj)
        component, who = _with(place.id, thing)
        try:
            if component == GROUP_CHAT:
                self._in_group(who)
            with self._sent:  # what becomes of it is not told before it is known who is told
                path = self._send(chat, component, who, args | ({"reply_to": obj} if reply else {}))
                if later is not None and threading.get_ident() == life._loop_thread_ident:
                    self._later[path] = later
                    return None
                self._outcomes[path] = None
        except (WorldError, sqlite3.Error) as error:
            return {"end": "refused", "reason": {"code": "world", "text": str(error)}}
        return self._outcome(path)

    def _said_in(self, chat: str, place: Any) -> str | None:
        """The chat of the platform that the turn in `chat` is about."""
        meta, running = self._life.chats.meta(chat), self._life.current.get(chat)
        if meta.get("place") == place.id:
            return meta.get("thing")
        return running.data.get("said_in") if running is not None else None

    def _in_group(self, who: dict[str, Any]) -> None:
        """A chat of a platform that the agent has is a group it is in, also if nothing was said there since the world began."""
        life = self._life
        if not self.has(who["group"]["platform"], who["group"]["group"]):
            joined = exchanged(GROUP_CHAT, JOINED, content=who)
            life.world_event(joined, wait=ANSWER) if life.alive else life._world_event(joined)

    def _outcome(self, path: str) -> dict[str, Any]:
        life = self._life
        while True:
            with self._sent:
                if self._sent.wait_for(lambda: self._outcomes[path] is not None, 1.0) or life.closing.is_set():
                    return self._outcomes.pop(path) or {"end": "unknown", "reason": {"code": "harness.closed", "text": INTERRUPTED}}
            with life._world_lock:
                if life.world is None:
                    return {"end": "unknown", "reason": {"code": "world", "text": "the world was closed"}}

    def send_out(self, request: Request) -> tuple[str, dict[str, Any]]:
        """Have the platform of the participant or the group send a message (`Performer`)."""
        value, life = request.value, self._life
        if value["component"] == GROUP_CHAT:
            group, content = request.content["group"], request.content["message"]
            platform, thing = group["platform"], group["group"]
        else:
            content, platform = request.content, value["participant"]["platform"]
            thing = f"private:{value['participant']['account']}"
        place, action = life.places.get(platform), self._action(platform, thing, content)
        if place is None or action is None:
            outcome = {"end": "refused", "reason": {"code": "closed", "text": f"nothing here sends to the platform {platform!r}"}}
        else:
            request.begin()  # it is not known whether a platform tells two apart
            verb, obj, args = action
            try:
                outcome = place.act(verb, args, obj)
            except Exception as error:
                outcome = {"end": "failed", "reason": {"code": "harness.error", "text": f"{type(error).__name__}: {error}"}}
        with self._sent:
            tell = self._later.pop(value["object"], None)
            if value["object"] in self._outcomes:
                self._outcomes[value["object"]] = outcome
                self._sent.notify_all()
        if tell is not None:
            tell(outcome)
        if outcome.get("end") != "done":
            raise NotDone(_reason(outcome))
        return SENT, {}

    def _action(self, platform: str, thing: str, content: dict[str, Any]) -> tuple[str, Any, dict[str, Any]] | None:
        """The verb, the object and the arguments by which a platform sends a message; None if it has none. With `reply_to`, what the
        platform calls a message, it is a reply to that one if the platform has replies."""
        names = (self._life.channel_kinds.get(platform) or {}).get("messages") or {}
        args = dict(content)
        message = args.pop("reply_to", None)
        if message is not None and names.get("reply"):
            return names["reply"], message, args
        return (names["send"], thing, args) if names.get("send") else None

    # A world that was put aside.

    def bring_from(self, aside: Path, comes_again: Callable[[dict[str, str]], bool]) -> None:
        """Create the conversations of a world that was put aside, and its groups on connected platforms, in this one, with all their
        messages as they were. One that was being sent then was not sent. `comes_again(group)`: its platform has the messages of a group."""
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())
        try:
            for component in (CHAT, GROUP_CHAT):
                key = store.component(store.top, component)
                for _, held in [] if key is None else list(store.components(key)):
                    own = store.content(held)
                    who = {name: own[name] for name in ("participant", "group", "state") if name in own}
                    if component == GROUP_CHAT and comes_again(own["group"]):
                        continue
                    events = {name: event for event, name in own.get("events", ())}
                    found = sorted(store.components(held), key=lambda one: int(one[0]))
                    for first in range(0, max(len(found), 1), AT_ONCE):
                        messages = [self._as_it_was(store.content(message), events.get(name)) for name, message in found[first:first + AT_ONCE]]
                        became = self._life._world_event(exchanged(component, KEPT, content=who | {"messages": messages}))
                        if not became.entered:
                            raise WorldError(became.reason)
        finally:
            store.close()

    @staticmethod
    def _as_it_was(own: dict[str, Any], event: str | None) -> dict[str, Any]:
        message = {name: own[name] for name in ABOUT if name in own} | ({} if event is None else {"event": event})
        return message | {"state": NOT_SENT, "reason": INTERRUPTED} if own["state"] == SENDING else message


# The lines of the chat in the tables of `world_onward`, and what `group_platforms` has for the groups on connected platforms.


def message_came(life: Life, happened: dict[str, Any]) -> bool:
    """A participant sent a message: what a place pushed goes on as it came, and what another agent sent is `CAME`. It is asked again if
    the world was closed meanwhile."""
    with life._world_lock:
        if life.world is None:
            return False
        told = life.world_chat._to_be_told(happened["object"])
    if told is not None:
        life._event(*told)
    return True


def may_send(life: Life, chat: str, path: str, arguments: dict[str, Any]) -> None:
    """A message to a connected platform passes what every action of a turn there passes (`Life.act`)."""
    who = arguments.get("group" if path.split("/")[2] == GROUP_CHAT else "participant")
    content = arguments.get("content")
    if not isinstance(who, dict) or not isinstance(content, dict) or (place := life.places.get(str(who.get("platform")))) is None:
        return
    thing = str(who["group"]) if "group" in who else f"private:{who.get('account')}"
    if (action := life.world_chat._action(place.id, thing, content)) is None:
        return
    outcome = life.act(chat, *action, place=place, does=lambda *_: {"end": "done"})
    if outcome.get("end") != "done":
        raise WorldError(_reason(outcome))
