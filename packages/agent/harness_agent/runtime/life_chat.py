"""The conversations of an agent's world, in the chat and in the group chat, and what is outside it: the person at the frontends and the
platforms that packages connect (`places.channels`).

In: what a participant sends is a message in the world, whoever it is and however it comes (`said`, `handed_over`). Nothing else is done
with it here: the Agent is ticked by the event.

Out: what the Agent sends is a message in the world too, and `send_out` has the platform send it.

The frontends read the conversations in the world, and nothing is executed for it. A conversation is known to them by a short id, `MAIN` for the
one with the person at a frontend. A message is a record as they draw it: `event` is "reply" if the Agent sent it and "user" if anybody
else did, `seq` which one it is in the order they were said (`app.chat.place_of`), `id` its path and `state` what
became of it. What is kept outside the world is only up to where the person has read each conversation, and by what a frontend called what it
sent.

A message can be about an object, such as a workspace: it contains a link to it (`app.chat`). Where a function here takes `about`, the path of
an object, it is only for the messages that contain a link to that, with the numbers they have in the conversation.

On a connected platform a participant is known as `{"platform": the id of the place, "account": account}` and a group as
`{"platform": the id of the place, "group": what the platform calls the chat}`. A platform calls a private chat by what its package declares, "private:"
if it declares nothing, and the account (`LifeChat._private`). What came from there is kept whole: the message is the text and, as `entry`, the
rest of what the platform handed over.

What a platform tells later of a message, and that the agent is in a group now or no longer, are external events too, if its package declares
which events of it these are (`places.channels`). The App knows a message by its path and the platform by a name of its own, so `located` looks it up.

What was said before the world had it is in files of an earlier version, or in a world that was put aside. It comes in by events for the
chat, as few as can hold it (`bring_over`, `bring_from`).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.world import blocks
from harness_agent.world.blocks import BLOCKS
from harness_agent.agent.nodes import TICK
from harness_agent.agent.situation import came
from harness_agent.agent.wake import FAILED, STOPPED, Wake
from harness_agent.app import AGENT, APP, NOT_SENT, SENT, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.chat import (ABOUT as OBJECT, CHANGED, EDITED, KEPT, MESSAGE, NAME as CHAT, NAMED, REACTION, READABLE, SENDING, WITHDRAWN, number_at,
                                    place_of)
from harness_agent.app.attachments import STORED, stored
from harness_agent.app.group_chat import JOINED, NAME as GROUP_CHAT, NOT_JOINED, group_name
from harness_agent.memory.state import read, save
from harness_agent.places.channels import PRIVATE
from harness_agent.places.chats import ATTACHMENT_BYTES, MAIN
from harness_agent.runtime import contents, earlier_files
from harness_agent.runtime.life_calendar import AGENT_ITSELF, PERSON
from harness_agent.runtime.world_exchange import PLATFORM
from harness_agent.runtime.world_outside import INTERRUPTED, Held, NotDone, Request
from harness_agent.world import NoSuchObject, Occurred, WorldError
from harness_agent.world.objects import TOGETHER
from harness_agent.world.programs import VALUE_SIZE, size_of

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

_LOG = logging.getLogger(__name__)
AT_ONCE = 100  # messages of a group of a world that was put aside, in one event
BROUGHT = "chat-brought.json"  # in the world: that what was said in files of an earlier version is in it
CALLED = 512  # messages of the frontends of which it is known what they called them
SEARCHED = 2000  # messages of a conversation at most that are looked through, for words or for one that its platform names
WITH_THE_PERSON = f"/{APP}/{CHAT}/{participant_name(PERSON)}"
CHANGES = ("edited", "withdrawn", "reactions")  # what became of a message where it was said, as it holds it
# Fields of the content of a message that a frontend draws.
DRAWN = ("source_moment_id", "burst_id", "burst_index", "uris", "source_ref", "reply_to", OBJECT)


def _reason(outcome: dict[str, Any]) -> str:
    """Why a platform did not do what it was asked for."""
    reason = outcome.get("reason")
    said = (reason.get("code"), reason.get("text")) if isinstance(reason, dict) else (reason,)
    return ": ".join(str(part) for part in (outcome.get("end"), *said) if part)


def _handed_over(content: dict[str, Any]) -> dict[str, Any]:
    """What the platform said of a message."""
    data = content["entry"].get("data") if isinstance(content.get("entry"), dict) else None
    return data if isinstance(data, dict) else {}


def _on_one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def _parts(conversations: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Conversations with their messages, in parts that one event can bring: one value holds each, and the signals of all that it has created
    are given to one execution. A conversation that is too long goes on in the next part."""
    signal = VALUE_SIZE // TOGETHER  # as much of a value as one signal may take
    most = VALUE_SIZE - signal * size_of(exchanged(CHAT, KEPT, content={"conversations": []}))
    part, size = [], 0
    for one in conversations:
        head = max(signal, size_of(one | {"messages": []}))
        messages = None
        for message in one["messages"] or [None]:
            more = 0 if message is None else max(signal * (1 + (OBJECT in message["content"]) + len(message["content"].get("files") or blocks.others_in(message["content"]))),
                                                    size_of(message))  # a link is one more object, and so is each attachment
            if part and size + more + (head if messages is None else 0) > most:
                yield part
                part, size, messages = [], 0, None
            if messages is None:
                messages, size = [], size + head
                part.append(one | {"messages": messages})
            messages += [] if message is None else [message]
            size += more
    if part:
        yield part


class LifeChat:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._called: dict[str, str] = {}  # by the path of a message: what the frontend that sent it calls it
        self._file: Path | None = None
        self._named: dict[str, str] | None = None  # the account and its name as this world was told last, or had them
        self._read: dict[str, int] = {}  # by the path of a conversation: the number of the last message the person has seen
        # By the path of a conversation: up to which message it is known what they contain links to, how many of these were said before the world
        # had it, and the numbers of those that contain one, by the path it leads to.
        self._linked: dict[str, tuple[int, int, dict[str, list[int]]]] = {}

    def open(self, folder: Path) -> None:
        """The world was opened, in this folder. Its paths are those that `_read` names. What is there when this is kept for the first time
        has been read."""
        self._file = folder / "chat-read.json"
        self._called.clear()
        self._linked.clear()
        self._named = None
        if self._file.is_file():
            self._read = read(self._file, {}, recover=True)
        else:
            self._read = {path: number_at(own, own["messages"]) for path in self._all().values()
                          if (own := self._content(path) or {}).get("messages")}
            save(self._file, self._read)

    # What the messages are about.

    def object(self, about: Any) -> str | None:
        """The whole path of an object that messages can be about, None if none is given. A Problem if it is not there."""
        if about in (None, ""):
            return None
        life = self._life
        with life._world_lock:
            if life.world is None:
                return str(about)
            try:
                found = life.world.resolve(about) if isinstance(about, str) and about.startswith("/") else None
                if found is not None:
                    return life.world.path(found)
            except WorldError:
                pass
        raise Problem(f"there is no object {about!r}", "give the path of one, such as a workspace", code="no_object")

    def checked(self, content: Any) -> Any:
        """The content of a message that somebody sends, before it enters. What it is about has to be there, and if that is a workspace its
        instructions are read again, so that a wake which the message causes has them as they are."""
        if isinstance(content, (str, list)):  # as it is kept, also while the world is stopped
            try:
                content = blocks.content_of(content)
            except ValueError:  # the chat says what is wrong with it
                return content
        if not isinstance(content, dict) or OBJECT not in content:
            return content
        path = self.object(content[OBJECT])
        if path is None:
            return {name: value for name, value in content.items() if name != OBJECT}
        self._life.world_terminal.look(path)
        return content | {OBJECT: path}

    def _about(self, path: str, about: str) -> list[int]:
        """The numbers of the messages of a conversation that contain a link to an object, in the order they were created. The links are looked up
        once for each opening of the world, and then only those of the messages that are new; but all again when many came that were said
        before. With the lock of the world."""
        world, own = self._life.world, self._content(path) or {}
        last, earlier = own.get("messages", 0), own.get("earlier", 0)
        known, had, found = self._linked.get(path, (0, 0, None))
        if found is None or had != earlier:
            found, linked = {}, world.linked(world.resolve(path)) if last else ()
        else:
            linked = ((str(number), leads_to) for number in range(known + 1, last + 1)
                      for _, leads_to in world.links(world.resolve(f"{path}/{number}")))
        paths: dict[Any, str] = {}
        for name, leads_to in linked:
            path_there = paths.get(leads_to) or paths.setdefault(leads_to, world.path(leads_to))
            numbers = found.setdefault(path_there, [])
            if int(name) not in numbers[-1:]:
                numbers.append(int(name))
        self._linked[path] = last, earlier, found
        return found.get(about, [])

    # In.

    def said(self, event: Callable[..., Occurred], content: Any, *, id: str | None = None, **more: Any) -> tuple[Occurred, str]:
        """The person at a frontend sends a message. `event(component, kind, content=, id=)` has it occur as what the person did. The `content` is a text or a
        list of content blocks, in the order they were said. An attachment is in it as a `resource_link` whose `uri` is `STORED` and the id that `Chats.attach` gave
        it; the file stays where it is. Gives what became of it and the id it has. A Problem if it neither entered nor will."""
        def known(block: dict[str, Any]) -> list[dict[str, Any]]:
            if not contents.is_stored(block):
                return [block]
            [row] = self._life.chats.attachments([block["uri"].removeprefix(STORED)])
            return [stored(row["id"], row["name"], row["type"], row["size"])]

        try:
            content = blocks.content_of(content)
        except ValueError as error:
            raise Problem(str(error), "send a text or a list of content blocks", code="bad_request") from None
        content = more | content | {blocks.BLOCKS: blocks.replaced(content[blocks.BLOCKS], known)}
        id = id or uuid.uuid4().hex
        occurred = event(CHAT, MESSAGE, content=content, id=id)
        if not occurred.entered and not isinstance(occurred, Held):
            raise Problem(f"the message was not received: {occurred.reason}", "send it again", code="not_received")
        self.entered(id, occurred)
        self._life.chats.notify()
        return occurred, id

    def entered(self, id: str, occurred: Occurred) -> None:
        """The event of a message with this id has entered, if it has: the frontend that sent it knows it by that."""
        if occurred.entered:
            self._called[self._life.world_happened(occurred)["object"]] = id
            while len(self._called) > CALLED:
                del self._called[next(iter(self._called))]

    def name_account(self) -> None:
        """What the account of this agent is called on this host is in the chat as it is here. In the thread of the loop."""
        life, account = self._life, self._life.identity.id
        with life._world_lock:
            if life.world is None or life._world_stopped:  # it is done when the world goes on
                return
            called = {"account": account, "name": life.identity.name}
            if called == self._named:
                return
            self._named = called
            if (self._content(f"/{APP}/{CHAT}") or {}).get("accounts", {}).get(PLATFORM) == called:
                return
            occurred = life._world_event(exchanged(CHAT, NAMED, participant={"platform": PLATFORM, "account": account}, content={"name": called["name"]}))
            if not occurred.entered:
                life._world_warning(f"the App does not have the name of the agent: {occurred.reason}")

    def handed_over(self, place: str | None, entry: dict[str, Any]) -> tuple:
        """The item for the loop of the life for what a place pushed: a message that a participant sent is an external event."""
        value = self._as_event(place, entry)
        if value is None:
            return "event", place, entry
        of_another = value["kind"] in (CHANGED, NOT_JOINED)  # which may never have come here, and then this is nothing to be warned of

        def became(occurred: Occurred) -> None:
            if not (occurred.entered or of_another or isinstance(occurred, Held) or self._life.closing.is_set()):
                self._life._world_warning(f"what came from {place} is not in the world: {value['kind']}: {occurred.reason}")

        return "world_event", lambda: self._life._world_event(value), became

    def _private(self, platform: str) -> str:
        """What the name of a private chat begins with on a platform, as its package declares it; the account follows."""
        return ((self._life.channel_kinds.get(platform) or {}).get("messages") or {}).get("private") or PRIVATE

    def _with(self, platform: str, thing: str) -> tuple[str, dict[str, Any]]:
        """The component that a chat of a connected platform belongs to, and the participant or the group it is with."""
        if thing.startswith(private := self._private(platform)):
            return CHAT, {"participant": {"platform": platform, "account": thing.removeprefix(private)}}
        return GROUP_CHAT, {"group": {"platform": platform, "group": thing}}

    def _attachments(self, items: Any) -> list[dict[str, Any]]:
        """Store local attachment files handed over by a connected platform and return `resource_link` blocks for them."""
        if not isinstance(items, list):
            return []
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_path = item.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                continue
            try:
                resolved = Path(raw_path.strip()).resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                _LOG.warning("ignoring missing platform attachment: %s", raw_path)
                continue
            if not resolved.is_file():
                continue
            key = str(resolved)
            if key in seen:
                continue
            seen.add(key)
            try:
                with resolved.open("rb") as handle:
                    raw = handle.read(ATTACHMENT_BYTES + 1)
            except OSError as error:
                _LOG.warning("ignoring unreadable platform attachment %s: %s", resolved, error)
                continue
            if not raw or len(raw) > ATTACHMENT_BYTES:
                continue
            name = str(item.get("name") or resolved.name or "attachment")
            given_mime = str(item.get("mime") or item.get("type") or "")
            mime_type = blocks.type_of(raw, name, given_mime)
            try:
                kept = self._life.chats.keep(name, mime_type, raw)
            except (Problem, OSError) as error:
                _LOG.warning("failed to keep platform attachment %s: %s", resolved, error)
                continue
            found.append(stored(kept["id"], kept["name"], mime_type, len(raw)))
        return found

    def _as_event(self, place: str | None, entry: dict[str, Any]) -> dict[str, Any] | None:
        """The external event for what came by a connected platform. None if the entry is something else: not what the platform declares as the
        event of a message, of a change of one or of being in a group, or a message without anybody who sent it, as a notification is, or
        the agent's own."""
        declared, data, type = self._life.channel_kinds.get(place), entry.get("data"), entry.get("type")
        if not declared or place == PLATFORM or not type or not isinstance(data, dict) or self._life._own(place, entry):
            return None
        if not isinstance(thing := data.get("chat"), str) or not thing or thing == self._private(place):
            return None
        component, who = self._with(place, thing)
        if type == (declared.get("groups") or {}).get("member"):
            if component != GROUP_CHAT or not isinstance(data.get("member"), bool):
                return None
            return exchanged(GROUP_CHAT, JOINED if data["member"] else NOT_JOINED, content=who)
        messages, notifications = declared["messages"], declared.get("notifications") or {}
        account = data["from"].removeprefix(f"{declared.get('kind') or place}:") if isinstance(data.get("from"), str) else ""
        by = {"participant": {"platform": place, "account": account}} if account else {}
        id = data["message"] if isinstance(data.get("message"), str) and data["message"] else None
        if type == messages.get("changed"):
            change = {name: data[name] for name in ("change", "text", "reaction", "removed") if name in data}
            if id is None or change.get("change") not in (EDITED, WITHDRAWN, REACTION):
                return None
            content = {"message": id} | change
            who, content = (who, content) if component == CHAT else (by, who | content)
            return exchanged(component, CHANGED, content=content, **who)
        if type == notifications.get("event"):
            if data.get("what") not in notifications["said"]:
                return None
        elif type != messages["event"]:
            return None
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        others = self._attachments(data.get("attachments"))
        content = blocks.content_of({"text": text, BLOCKS: others}) | {"entry": entry | {"data": data | ({"text": None} if text else {})}}  # it is there once
        if component == GROUP_CHAT:
            if not by:
                return None
            who, content = by, who | {"message": content}
        return exchanged(component, MESSAGE, content=content, id=id, **who)

    def located(self, value: Any) -> Any:
        """The value of an external event as it can enter: one that says of a message that it changed, and names it as its platform does, with the path
        of that message. A `WorldError` if that is not here. When the event occurs, and not when it came: the message can be one that came
        just before. With the lock of the world."""
        if not isinstance(value, dict) or value.get("kind") != CHANGED or value.get("component") not in (CHAT, GROUP_CHAT) or value.get("object"):
            return value
        content = value.get("content") or {}
        try:
            name = participant_name(value.get("participant")) if value["component"] == CHAT else group_name(content.get("group"))
        except ValueError as error:
            raise WorldError(str(error)) from None
        path, id = f"/{APP}/{value['component']}/{name}", content.get("message")
        with self._reading():
            last = (self._content(path) or {}).get("messages", 0)
            for _, message, own in self._messages(path, range(last, max(0, last - SEARCHED), -1)) if id else ():
                if id in (own["content"].get("id"), _handed_over(own["content"]).get("message")):
                    return value | {"object": message}
        raise WorldError(f"the message that the platform calls {id!r} is not here")

    # Out.

    def send_out(self, request: Request) -> tuple[str, dict[str, Any]]:
        """Have the platform of the participant or the group send a message (`Performer`)."""
        value, life = request.value, self._life
        if value["component"] == GROUP_CHAT:
            group, content = request.content["group"], request.content["message"]
            platform, thing = group["platform"], group["group"]
            if self._with(platform, thing)[0] == CHAT:  # which an earlier version took for a group
                raise NotDone(f"this is a private conversation: what is for {thing.removeprefix(self._private(platform))!r} is sent by the chat")
        else:
            content, platform = request.content, value["participant"]["platform"]
            thing = self._private(platform) + value["participant"]["account"]
        content = contents.only_text(life, content, platform)
        place, action = life.places.get(platform), self._action(platform, thing, content)
        if place is None or action is None:
            raise NotDone(f"nothing here sends to the platform {platform!r}")
        request.begin()  # it is not known whether a platform tells two apart
        verb, obj, args = action
        outcome = place.act(verb, args, obj)
        if outcome.get("end") != "done":
            raise NotDone(_reason(outcome))
        called = outcome["result"].get("message") if isinstance(outcome.get("result"), dict) else None
        return SENT, {"message": {"id": called}} if isinstance(called, str) and called else {}

    def _action(self, platform: str, thing: str, content: dict[str, Any]) -> tuple[str, Any, dict[str, Any]] | None:
        """The verb, the object and the arguments by which a platform sends a message; None if it has none. With `reply_to`, what the
        platform calls a message, it is a reply to that one if the platform has replies."""
        names = (self._life.channel_kinds.get(platform) or {}).get("messages") or {}
        args = dict(content)
        message = args.pop("reply_to", None)
        if message is not None and names.get("reply"):
            return names["reply"], message, args
        return (names["send"], thing, args) if names.get("send") else None

    # The conversations as the frontends have them. Reading executes nothing.

    @staticmethod
    def chat_of(path: str) -> str:
        """What the frontends call the conversation or the group at a path."""
        return MAIN if path == WITH_THE_PERSON else f"c-{hashlib.blake2b(path.encode(), digest_size=8).hexdigest()}"

    def _all(self) -> dict[str, str]:
        """The paths of the conversations and groups by what the frontends call them. The groups of Commons have a page of their own."""
        from harness_agent.runtime.group_platforms import platform_of

        world, found = self._life.world, {MAIN: WITH_THE_PERSON}
        for component in [] if world is None else (CHAT, GROUP_CHAT):
            container = f"/{APP}/{component}"
            for name, held in world.components(world.resolve(container)):
                if component == CHAT or not platform_of(world.content(held)["group"]).has_messages:
                    found.setdefault(self.chat_of(f"{container}/{name}"), f"{container}/{name}")
        return found

    def path(self, chat: str) -> str:
        """The path of the conversation that the frontends call this. A Problem if there is none."""
        if chat == MAIN:
            return WITH_THE_PERSON
        with self._life._world_lock:
            if (path := self._all().get(chat)) is None:
                raise Problem(f"no conversation {chat!r}", "the-harness sessions lists them", code="no_chat")
            return path

    @contextlib.contextmanager
    def _reading(self) -> Iterator[None]:
        """Nothing changes in the world meanwhile, and what is read of it is read at once."""
        with self._life._world_lock, contextlib.nullcontext() if self._life.world is None else self._life.world.reading():
            yield

    def _content(self, path: str) -> dict[str, Any] | None:
        """The content of the object at a path. None if there is none or no world is open."""
        world = self._life.world
        try:
            return None if world is None else world.content(world.resolve(path))
        except NoSuchObject:
            return None

    def _places(self, path: str, first: int, last: int, about: str | None = None) -> Sequence[int]:
        """Which messages of a conversation there are from the one that is `first` in the order they were said to the one that is `last`, in that
        order; with `about`, of those that contain a link to that object."""
        if about is None or first > last:
            return range(first, last + 1)
        own = self._content(path)
        return [place for place in sorted(place_of(own, number) for number in self._about(path, about)) if first <= place <= last]

    def _messages(self, path: str, places: Iterable[int]) -> Iterator[tuple[int, str, dict[str, Any]]]:
        """The messages of a conversation at some places of the order they were said in: which one each is, its path and its content."""
        world = self._life.world
        if (own := self._content(path)) is None:
            return
        conversation = world.resolve(path)
        for place in places:
            name = str(number_at(own, place))
            yield place, f"{path}/{name}", world.content(world.resolve(name, conversation))

    def _record(self, place: int, path: str, own: dict[str, Any]) -> dict[str, Any]:
        """A message as the frontends draw it, from what `_messages` gives."""
        sender, content = own["sender"], own["content"]
        by = {"event": "reply"} if sender == AGENT_ITSELF else {"event": "user", "from_owner": sender == PERSON} | (
            {} if sender == PERSON else {"sender": participant_name(sender) if "account" in sender else sender["object"],
                                         "name": _handed_over(content).get("name") or sender.get("account")})
        called = {"client_id": self._called[path]} if path in self._called else {}
        text, files = self._drawn(path, content)
        return {"seq": place, "time": own["time"], "id": path, "message_id": path, "text": text, "state": own["state"], **({"files": files} if files else {}),
                **({"reason": own["reason"]} if own.get("reason") else {}), **by, **called,
                **{name: own[name] for name in CHANGES if own.get(name)}, **{name: content[name] for name in DRAWN if name in content}}

    def _drawn(self, path: str, content: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        """The words of a message, with its links to what is elsewhere, and its files, each `{"id", "name", "type", "size"}` with the id by which `Chats.attachments`
        has it."""
        if blocks.BLOCKS not in content:  # of an earlier version, in a world that does not go on yet
            return content["text"], content.get("files") or []
        said, files = [], []
        for block in content[blocks.BLOCKS]:
            own = (self._content(block["uri"]) or {}) if block["type"] == "resource_link" and block["uri"].startswith(f"{path}/") else {}
            if "file" in own:
                files.append({"id": own["file"], "name": own["name"], "type": own["mimeType"], "size": own["size"]})
            else:
                said.append(block["text"] if block["type"] == "text" else contents.link_said(block))
        return "\n".join(said), files

    def page(self, chat: str, *, after: int = 0, before: int | None = None, limit: int | None = None, about: str | None = None) -> dict[str, Any]:
        """The last messages of a conversation, the earliest first: only those after the one that is `after` and before the one that is `before` in the
        order they were said, and at most `limit`. `newest_seq` is up to where these are all there is."""
        with self._reading():
            path = self.path(chat)
            last = (self._content(path) or {}).get("messages", 0)
            highest = last if before is None else min(before - 1, last)
            places = self._places(path, max(0, after) + 1, highest, about)
            shown = places if limit is None else places[max(0, len(places) - limit):]
            records = [self._record(*message) for message in self._messages(path, shown)]
        return {"records": records, "has_more": len(shown) < len(places),
                "oldest_seq": records[0]["seq"] if records else None, "newest_seq": highest if highest > after else None}

    def last(self, chat: str) -> int:
        """How many messages there are."""
        with self._reading():
            return (self._content(self.path(chat)) or {}).get("messages", 0)

    def meta(self, chat: str, about: str | None = None) -> dict[str, Any]:
        """What the frontends know of a conversation besides its messages. `earlier` is how many of all of these were said before the world
        had the conversation: when it is another number than before, each `seq` is another too."""
        with self._reading():
            path = self.path(chat)
            unread = self._unread(path, about)
            if chat == MAIN:  # with the model that is chosen there
                about = {"kind": "main", "title": "Main conversation"} | self._life.chats.meta()
            else:
                about = {"kind": "place", **self._called_there(path)}
            earlier = (self._content(path) or {}).get("earlier", 0)
        return about | {"unread": len(unread), "last_unread_seq": unread[-1] if unread else None, "earlier": earlier}

    def _called_there(self, path: str) -> dict[str, Any]:
        """The platform and the name of a participant or a group."""
        own = self._content(path) or {}
        if (group := own.get("group")) is not None:
            platform, thing, name = group["platform"], group["group"], "group_name"
        else:
            platform, name = own["participant"]["platform"], "name"
            thing = self._private(platform) + own["participant"]["account"]
        last = next((said for _, _, message in self._messages(path, range(own["messages"], 0, -1)[:50])
                     if (entry := message["content"].get("entry")) and (said := (entry.get("data") or {}).get(name))), None)
        title = str(last or thing.removeprefix(self._private(platform)))
        place = self._life.places.get(platform)
        return {"place": platform, "thing": thing, "title": f"{place.row.get('title') or platform} · {title}" if place is not None else title}

    def _unread(self, path: str, about: str | None = None) -> list[int]:
        """What the Agent sent, or anybody in a conversation that is not with the person, since the person last read there: which messages of it
        these are, as `seq`."""
        whole = self._content(path) or {"messages": 0}
        last, read = whole["messages"], self._read.get(path)
        if read is None:  # what the person read when it was taken for a group is read
            was = whole.get("was_group")
            read = was["after"] + self._read.get(was["path"], 0) if was else 0
        first = max(place_of(whole, read), last - 100) + 1
        return [place for place, _, own in self._messages(path, self._places(path, first, last, about)) if own["sender"] != PERSON]

    def opened(self, chat: str, through: int | None = None) -> None:
        """The person has seen the messages up to the one that is `through`, or all there are."""
        with self._life._world_lock:
            if self._file is None:
                return
            path = self.path(chat)
            own = self._content(path) or {"messages": 0}
            seen = own["messages"] if through is None else min(through, own["messages"])
            if seen <= place_of(own, self._read.get(path, 0)):
                return
            self._read[path] = number_at(own, seen)
            save(self._file, self._read)
        self._life.chats.notify()

    def listing(self, q: str | None = None, about: str | None = None) -> list[dict[str, Any]]:
        """The conversations: the main one first, then by the last message, the latest first. `q`: only those whose title or messages hold
        that text, each with the place it was found (`match`). `about`: only those that have a message about it."""
        wanted, rows = _on_one_line(q).casefold(), []
        with self._reading():
            for chat, path in self._all().items():
                if not (page := self.page(chat, limit=1, about=about))["records"] and about is not None:
                    continue
                meta = self.meta(chat, about)
                title = meta.get("title") or chat
                match = None
                if wanted:
                    match = title if wanted in title.casefold() else next((hit["text"] for hit in self._find(path, wanted, 1, about)), None)
                    if match is None:
                        continue
                last = page["records"][-1] if page["records"] else None
                rows.append({name: meta.get(name) for name in ("kind", "place", "thing", "unread", "model", "effort", "model_options")}
                            | {"chat": chat, "title": title, "busy": bool(self._wakes(chat, about)), "updated": (last or {}).get("time") or meta.get("created") or 0,
                               "preview": _on_one_line((last or {}).get("text"))[:120], **({} if match is None else {"match": match})})
        rows.sort(key=lambda row: (row["chat"] != MAIN, -row["updated"]))
        return rows

    def find(self, wanted: str, limit: int, about: str | None = None) -> list[dict[str, Any]]:
        """The latest messages that hold a text: `{chat, title, seq, time, mine, text}`, the text around the place it was found."""
        needle, hits = _on_one_line(wanted).casefold(), []
        if not needle:
            return []
        with self._reading():
            for chat, path in self._all().items():
                title = self.meta(chat).get("title") or chat
                hits += [{"chat": chat, "title": title} | hit for hit in self._find(path, needle, limit, about)]
        return sorted(hits, key=lambda hit: -hit["time"])[:limit]

    def _find(self, path: str, needle: str, limit: int, about: str | None = None) -> list[dict[str, Any]]:
        last, hits = (self._content(path) or {}).get("messages", 0), []
        for place, _, own in self._messages(path, self._places(path, 1, last, about)[:-SEARCHED - 1:-1]):
            if len(hits) == limit:
                break
            text = _on_one_line(blocks.text_of(own["content"]))
            if (at := text.casefold().find(needle)) >= 0:
                start = max(0, at - 24)
                hits.append({"seq": place, "time": own["time"], "mine": own["sender"] == PERSON,
                             "text": ("…" if start else "") + text[start:at + len(needle) + 80]})
        return hits

    def has_any(self) -> bool:
        """Whether the person and the Agent have said anything."""
        with self._reading():
            return self.last(MAIN) > 0

    # What goes on.

    def replying(self) -> dict[str, list[Wake]]:
        """The conversations to which wakes that go on belong, with these: something that caused one is the conversation, or is in it."""
        executions, found = self._life._executions, {}
        for wake in [] if executions is None else executions.wakes:
            chats = {"/".join(path.split("/")[:4]) for path in self._caused_by(wake) if path.startswith((f"/{APP}/{CHAT}/", f"/{APP}/{GROUP_CHAT}/"))}
            for chat in dict.fromkeys(map(self.chat_of, sorted(chats))):
                found.setdefault(chat, []).append(wake)
        return found

    @staticmethod
    def _caused_by(wake: Wake) -> list[str]:
        """The paths of the objects that what caused a wake is about."""
        return [one["object"] for one in came(wake.tick.situation) if one["object"]] if wake.tick.situation else []

    def _wakes(self, chat: str, about: str | None = None) -> list[Wake]:
        """The wakes that go on for a conversation; with `about`, those that one of its messages about that object caused, or the object itself, as a
        workspace does when a command is over."""
        if about is None:
            return self.replying().get(chat, [])
        executions, path, found = self._life._executions, self.path(chat), []
        for wake in [] if executions is None else executions.wakes:
            objects = self._caused_by(wake)
            if any(f"{of}/".startswith(f"{about}/") for of in objects):
                found.append(wake)
            elif numbers := {int(of[len(path) + 1:].split("/")[0]) for of in objects if of.startswith(f"{path}/")}:
                with self._life._world_lock:
                    if not numbers.isdisjoint(self._about(path, about)):
                        found.append(wake)
        return found

    def stopping(self, chat: str, about: str | None = None) -> bool:
        """Whether all wakes that go on for a conversation are to stop."""
        wakes = self._wakes(chat, about)
        return bool(wakes) and all(wake.to_stop() for wake in wakes)

    def busy(self, chat: str, about: str | None = None) -> bool:
        return bool(self._wakes(chat, about))

    def live(self, chat: str, about: str | None = None) -> dict[str, Any] | None:
        """The wake that goes on for a conversation as a frontend draws it, with the last call it made; None if there is none."""
        wake = next((one for one in self._wakes(chat, about) if one.execution is not None), None)
        if wake is None:
            return None
        call = wake.made[-1] if wake.made else None
        return {"job": f"wake {wake.execution.number}", "text": "", "reasoning": "", "since": wake.execution.record.time,
                **({"step": {"skill": call["program"], "label": f"{call['path']} {call['program']}"}} if call else {})}

    def waiting(self, chat: str, about: str | None = None) -> list[dict[str, Any]]:
        """The messages of a conversation that enter when the world goes on."""
        path = self.path(chat)
        def files(content: dict[str, Any]) -> list[dict[str, Any]]:
            return content.get("files") or [{"id": one["uri"].removeprefix(STORED), "name": one["name"], "type": one.get("mimeType"), "size": one.get("size")}
                                            for one in blocks.others_in(content) if contents.is_stored(one)]

        return [{"id": value.get("id"), "text": blocks.text_of(value["content"]), "queued": one["time"], "files": files(value["content"]),
                 **({OBJECT: value["content"][OBJECT]} if OBJECT in value["content"] else {})}
                for one in self._life.entering() if (value := one["value"])["component"] == CHAT and value["kind"] == MESSAGE
                and f"/{APP}/{CHAT}/{participant_name(value['participant'])}" == path and about in (None, value["content"].get(OBJECT))]

    def stop(self, chat: str, about: str | None = None) -> bool:
        """Stop the wakes that go on for a conversation. Whether there was one."""
        wakes = self._wakes(chat, about)
        for wake in wakes:
            self._life._executions.stop(wake)
        if wakes:
            self._life.chats.notify()
        return bool(wakes)

    def answer_to(self, occurred: Occurred, timeout: float) -> dict[str, Any]:
        """What the Agent sent in a conversation until the wakes were over that a message there led to: the `answer`, which is None if it was
        nothing, and `interrupted` if a wake was stopped. A Problem if the model could not execute, or did not answer in time."""
        life = self._life
        path, _, number = life.world_happened(occurred)["object"].rpartition("/")
        until, ends = time.monotonic() + timeout, None
        while ends is None:
            seen = life.chats.version
            if life.closing.is_set():
                raise Problem("the agent was closed", "the-harness host restart starts it", code="closed")
            if (left := until - time.monotonic()) <= 0:
                raise Problem(f"there was no answer in {timeout:g} seconds", "it can still come: the-harness opens the conversation", code="no_answer")
            if (ends := self._ends(occurred)) is None:
                life.chats.wait_change(seen, timeout=min(left, 0.5))
        after = place_of(self._content(path), int(number))
        said = [record["text"] for record in self.page(self.chat_of(path), after=after)["records"] if record["event"] == "reply"]
        why = next((reason for ended, reason in ends if ended in (None, FAILED)), None)
        if not said and why:
            raise Problem(why, code="model")
        return {"answer": "\n\n".join(said) or None, "messages": said,
                **({"interrupted": "stopped"} if any(ended == STOPPED for ended, _ in ends) else {})}

    def _ends(self, occurred: Occurred) -> list[tuple[str | None, str | None]] | None:
        """How the wakes of the ticks of an event ended, and why. None if that is not known of all of them. One that did not begin has no end."""
        life, ends = self._life, []
        with life._world_lock:
            if life.world is None:
                return None
            ahead = list(occurred.executions)
            for number in ahead:
                tick = next(life.world.executions(number - 1, before=number + 1))
                if tick.path != f"/{AGENT}" or tick.program != TICK:
                    continue
                if tick.ended is None:
                    return None
                ahead += [tick.result["rest"]] if "rest" in (tick.result or {}) else []  # for what else came with it
                for told in (tick.result or {}).get("triggered", []):
                    if "wake" not in told:
                        ends += [(None, told["reason"])] if "reason" in told else []
                        continue
                    wake = next(life.world.executions(told["wake"] - 1, before=told["wake"] + 1))
                    if wake.ended is None:
                        return None
                    ends.append((wake.result["ended"], wake.result.get("reason")))
        return ends

    # What was said before this world had it.

    def bring_into_blocks(self) -> None:
        """The messages of a world of an earlier version are as they are now, once."""
        for component in (CHAT, GROUP_CHAT):
            try:
                contents.bring_into_blocks(self._life, component)
            except Exception as error:
                self._life._world_warning(f"messages of {component} are as an earlier version kept them: {type(error).__name__}: {error}")

    def bring_over(self) -> None:
        """What was said in the files of an earlier version, and is not in this world, comes into it, once: `BROUGHT` says that it was done. If that
        was cut short, what came in is found here again. The files stay as they are. The person has read all of it."""
        life, marker = self._life, self._file.with_name(BROUGHT) if self._file is not None else None
        if marker is None or marker.is_file():
            return
        try:
            if not (found := earlier_files.conversations(life.identity.directory)):
                return
            brought, there = [], []
            for one in found:
                new, known = self._not_here(one["participant"], one["messages"], also=one["also"])
                brought += [{"participant": one["participant"], "messages": new}] if new else []
                there.append((one, known))
            self._keep(brought)
            for one, known in there:
                self._has_read(f"/{APP}/{CHAT}/{participant_name(one['participant'])}", known, one["messages"][-1]["time"])
            save(self._file, self._read)
            save(marker, {"done": True})
        except Exception as error:
            life._world_warning(f"what was said before is not in the world: {type(error).__name__}: {error}")

    def _said_with(self, participant: dict[str, str]) -> list[dict[str, Any]]:
        """The messages of a conversation as they are, each with its `path`."""
        path = f"/{APP}/{CHAT}/{participant_name(participant)}"
        with self._reading():
            count = (self._content(path) or {}).get("messages", 0)
            return [own | {"path": message} for _, message, own in self._messages(path, range(1, count + 1))]

    def _not_here(self, participant: dict[str, str], messages: list[dict[str, Any]], *, also: Iterable[dict[str, str]] = (),
                  ) -> tuple[list[dict[str, Any]], list[str]]:
        """Those of some messages that are neither in the conversation with a participant nor in that with one of `also`, and the paths of the
        others."""
        here = [message for who in (participant, *also) for message in self._said_with(who)]
        known = earlier_files.matched(messages, here)
        return ([message for message, number in zip(messages, known) if number is None], [here[number]["path"] for number in known if number is not None])

    def _has_read(self, path: str, messages: list[str], until: float) -> None:
        """The person has read what was said in a conversation up to a time, and these messages; those that are in another are left out."""
        if not (own := self._content(path) or {}).get("messages"):
            return
        numbers = [int(name) for container, _, name in (message.rpartition("/") for message in messages) if container == path]
        with self._reading():
            last = next((place for place, _, one in self._messages(path, range(own["messages"], 0, -1)) if one["time"] <= until), None)
        if last is not None:
            numbers.append(number_at(own, last))
        self._read[path] = max([self._read.get(path, 0), *numbers], key=lambda number: place_of(own, number))

    def _keep(self, conversations: list[dict[str, Any]]) -> None:
        for part in _parts(conversations):
            became = self._life._world_event(exchanged(CHAT, KEPT, content={"conversations": part}))
            if not became.entered:
                raise WorldError(became.reason)

    def bring_from(self, aside: Path, comes_again: Callable[[dict[str, str]], bool]) -> None:
        """Create the conversations of a world that was put aside, and its groups on connected platforms, in this one, with all their
        messages as they were. One that was being sent then was not sent. `comes_again(group)`: its platform has the messages of a group."""
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())

        def held_in(component: str) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
            key = store.component(store.top, component)
            for _, held in [] if key is None else list(store.components(key)):
                own = store.content(held)
                events = {name: event for event, name in own.get("events", ())}
                yield own, [self._as_it_was(store.content(message), events.get(name), dict(store.components(message)), store)
                            for name, message in sorted(store.components(held), key=lambda one: int(one[0]))]

        try:
            brought = []  # what is here already came before this was cut short
            for own, messages in held_in(CHAT):
                new, known = self._not_here(own["participant"], messages)
                if new or not known:
                    brought.append({"participant": own["participant"], "messages": new, "was_group": own.get("was_group")})
            self._keep(brought)
            for own, messages in held_in(GROUP_CHAT):
                for first in range(0, max(len(messages), 1), AT_ONCE) if not comes_again(own["group"]) else ():
                    content = {"group": own["group"], "state": own["state"], "messages": messages[first:first + AT_ONCE]}
                    became = self._life._world_event(exchanged(GROUP_CHAT, KEPT, content=content))
                    if not became.entered:
                        raise WorldError(became.reason)
        finally:
            store.close()

    @staticmethod
    def _as_it_was(own: dict[str, Any], event: str | None, inside: dict[str, str], store: ObjectStore) -> dict[str, Any]:
        own = own | {"content": contents.without_paths(own["content"], {name: it for name, key in inside.items() if "file" in (it := store.content(key))})}
        message = {name: own[name] for name in READABLE if name in own} | ({} if event is None else {"event": event})
        return message | {"state": NOT_SENT, "reason": INTERRUPTED} if own["state"] == SENDING else message
