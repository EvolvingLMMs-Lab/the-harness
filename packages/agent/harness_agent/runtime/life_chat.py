"""The conversations of an agent's world, and what is outside it: the person at the frontends. What participants connected is in `life_connected`.

In: what the person sends is a message in the world, whoever it is and however it comes (`said`). Nothing else is done
with it here: the Agent is ticked by the event.

The frontends read the conversations in the world, those of the chat, of the group chat and of all that is connected, and nothing is executed for it and nothing waited for (`Life.seeing_world`). A conversation is known to them by a short id, `MAIN` for the
one with the person at a frontend. A message is a record as they draw it: `event` is "reply" if the Agent sent it and "user" if anybody
else did, `seq` which one it is in the order they were said (`app.conversations.place_of`), `id` its path and `state` what
became of it. What is kept outside the world is only up to where the person has read each conversation, what the person calls a branch and whether it is listed. What
the person sent has as `client_id` the id that the frontend gave it.

The person can branch from a message of these conversations (`app.chat`). A branch has the messages of the conversations it is from, up to there, and then its own: `seq` counts all of them, and only its own are unread or
found in it. Before something is said in it there is none in the world. A frontend has it by `BRANCH` and the path of the message, reads there what was said until then, and what it says there begins the branch.

A message can be about an object, such as a workspace: it contains a link to it (`app.conversations`). Where a function here takes `about`, the path of
an object, it is only for the messages that contain a link to that, with the numbers they have in the conversation.

What was said before the world had it is in files of an earlier version, or in a world that was put aside. It comes in by events, as few as can hold it (`bring_over`, `bring_from`).
"""

from __future__ import annotations

import contextlib
import hashlib
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness.sdk import Problem
from harness_agent.world import blocks
from harness_agent.agent.nodes import TICK
from harness_agent.agent.wake import FAILED, NOT_BEGUN, STOPPED, Wake
from harness_agent.app import AGENT, APP, NOT_SENT, ObjectStore, exchanged, natives, participant_name
from harness_agent.app.chat import BRANCHED_FROM, NAME as CHAT, NAMED, NOW_IN, goes_with, said_in
from harness_agent.app.conversations import ABOUT as OBJECT, KEPT, MESSAGE, READABLE, SENDING, number_at, place_of
from harness_agent.app.attachments import STORED, stored
from harness_agent.app.exchange import created_for, event_key
from harness_agent.app.group_chat import NAME as GROUP_CHAT
from harness_agent.app.participants import MADE_BY
from harness_agent.memory.state import display_name, read, save
from harness_agent.places.chats import MAIN
from harness_agent.places.commons import reply_excerpt
from harness_agent.runtime import contents, earlier_files
from harness_agent.runtime.life_calendar import AGENT_ITSELF, PERSON
from harness_agent.runtime.world_exchange import PLATFORM
from harness_agent.runtime.world_outside import INTERRUPTED, Held
from harness_agent.world import NoSuchObject, Occurred, WorldError
from harness_agent.world.objects import TOGETHER
from harness_agent.world.programs import VALUE_SIZE, size_of

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

AT_ONCE = 100  # messages of a group of a world that was put aside, in one event
SHOWN = "chat-shown.json"  # in the world: what the person made of its branches in the lists
BROUGHT = "chat-brought.json"  # in the world: that what was said in files of an earlier version is in it
SEARCHED = 2000  # messages of a conversation at most that are looked through, for words or for one that its platform names
WITH_THE_PERSON = f"/{APP}/{CHAT}/{participant_name(PERSON)}"
BRANCH = "branch:"  # with the path of a message after it: the branch from there, before anything is said in it
MAIN_TITLE = "Main conversation"
TITLE = 80  # characters of the first message of a branch, as its title
CHANGES = ("edited", "withdrawn", "reactions")  # what became of a message where it was said, as it holds it
# Fields of the content of a message that a frontend draws.
DRAWN = ("source_moment_id", "burst_id", "burst_index", "uris", "source_ref", "reply_to", "reply_preview", OBJECT)


def _handed_over(content: dict[str, Any]) -> dict[str, Any]:
    """What the platform said of a message."""
    data = content["entry"].get("data") if isinstance(content.get("entry"), dict) else None
    return data if isinstance(data, dict) else {}


def _on_one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def parts(conversations: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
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


def _began_from(store: ObjectStore, branch: str) -> tuple[str, int]:
    """The name of the conversation that a branch in a world that was put aside is from, and the number of the message."""
    message = store.content(store.component(branch, BRANCHED_FROM))["link"].partition("/")[2]
    conversation, number = store.entry(message)
    return store.entry(conversation)[1], int(number)


def _says(own: dict[str, Any]) -> str:
    """The first line of what an object says, by its content, or else its name."""
    content = own.get("content")
    said = (own.get("title"), own.get("name"), content if isinstance(content, str) else blocks.text_of(content), next((one["name"] for one in blocks.others_in(content) if one.get("name")), None), own.get("text"), own.get("url"))
    return next((line[:TITLE] for one in said if isinstance(one, str) and (line := _on_one_line(one.strip().partition("\n")[0]))), "")


class LifeChat:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._file: Path | None = None
        self._named: dict[str, str] | None = None  # the account and its name as this world was told last, or had them
        self._read: dict[str, int] = {}  # by the path of a conversation: the number of the last message the person has seen
        self._shown: dict[str, dict[str, Any]] = {}  # by the path of a branch: its `title`, if the person gave it one, and `hidden` if it is not to be listed
        # By the path of a conversation: up to which message it is known what they contain links to, how many of these were said before the world
        # had it, and the numbers of those that contain one, by the path it leads to.
        self._linked: dict[str, tuple[int, int, dict[str, list[int]]]] = {}
        self._linking = threading.Lock()  # while that is looked at

    def open(self, folder: Path) -> None:
        """The world was opened, in this folder. Its paths are those that `_read` names. What is there when this is kept for the first time
        has been read."""
        self._file = folder / "chat-read.json"
        with self._linking:
            self._linked.clear()
        self._named = None
        if self._file.is_file():
            self._read = read(self._file, {}, recover=True)
        else:
            self._read = {path: number_at(own, own["messages"]) for path in self._all().values()
                          if (own := self._content(path) or {}).get("messages")}
            save(self._file, self._read)
        self._shown = read(folder / SHOWN, {}, recover=True)

    # What an object is, for a person.

    def told(self, paths: Iterable[str]) -> dict[str, dict[str, Any]]:
        """What a person knows the objects at some paths by, for the frontends; of one that says nothing of itself, or is not there, there is nothing. `text`: the first
        line of what it says, or its name; `by`: the participant who made it; `path`: which object says that, itself or the one it is in; `time`, if it has one;
        `chat` and `seq`: the message that it is, or is in, if the frontends list that conversation; `file`: true for one that is attached. Executes nothing."""
        with self._reading():
            listed, found = set(self._all().values()), {}
            for path in dict.fromkeys(paths):
                if one := self._told(path, listed):
                    found[path] = one
        return found

    def _told(self, path: str, listed: set[str]) -> dict[str, Any]:
        steps, one, by = path.split("/"), {}, None
        while len(steps) > 3 and steps[1] in (AGENT, APP):  # up to what a component contains
            here = "/".join(steps)
            own = self._content(here) or {}
            if not one and (said := _says(own)):
                one = {"text": said, "path": here, **({"time": own["time"]} if type(own.get("time")) in (int, float) else {}), **({"file": True} if "file" in own else {})}
            by = by or next((of for name in MADE_BY if isinstance(of := own.get(name), dict) and (of == AGENT_ITSELF or "account" in of)), None)
            if "sender" in own and (conversation := here.rpartition("/")[0]) in listed:
                one |= {"chat": self.chat_of(conversation), "seq": self._seq(here)}
                break
            steps.pop()
        if one.get("text") and by:
            one["by"] = {"platform": PLATFORM, "account": self._life.identity.id} if by == AGENT_ITSELF else by
        return one if one.get("text") else {}

    # What the messages are about.

    def object(self, about: Any) -> str | None:
        """The whole path of an object that messages can be about, None if none is given. A Problem if it is not there."""
        if about in (None, ""):
            return None
        with self._life.seeing_world() as world:
            if world is None:
                return str(about)
            try:
                found = world.resolve(about) if isinstance(about, str) and about.startswith("/") else None
                if found is not None:
                    return world.path(found)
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
        before."""
        world, own = self._life.world_seen, self._content(path) or {}
        last, earlier = own.get("messages", 0), own.get("earlier", 0)
        with self._linking:
            known, had, found = self._linked.get(path, (0, 0, None))
            if found is None or had != earlier:
                known, found, linked = 0, {}, world.linked(world.resolve(path)) if last else ()
            else:
                linked = ((str(number), leads_to) for number in range(known + 1, last + 1)
                          for _, leads_to in world.links(world.resolve(f"{path}/{number}")))
            paths: dict[Any, str] = {}
            for name, leads_to in linked:
                path_there = paths.get(leads_to) or paths.setdefault(leads_to, world.path(leads_to))
                numbers = found.setdefault(path_there, [])
                if int(name) not in numbers[-1:]:
                    numbers.append(int(name))
            self._linked[path] = max(known, last), earlier, found
            return [number for number in found.get(about, []) if number <= last]  # another thread can have seen the world later

    # In.

    def sent_in(self, chat: str) -> str | None:
        """The object of the event by which the person says something in a conversation, None for the main one. A Problem if they say nothing there."""
        path = self.path(chat)
        if path != WITH_THE_PERSON and not chat.startswith(BRANCH) and not path.startswith(f"{WITH_THE_PERSON}:"):
            raise Problem("nothing is said here in this conversation", "open the main conversation", code="no_chat")
        return None if path == WITH_THE_PERSON else path.removeprefix(BRANCH)

    @staticmethod
    def chat_in(id: str, object: str | None = None) -> str:
        """What the frontends call the conversation in which a message with this id is that the person sent, once it has entered; also before that."""
        name, _ = said_in(PERSON, object, event_key(exchanged(CHAT, MESSAGE, participant=PERSON, id=id)))
        return LifeChat.chat_of(f"/{APP}/{CHAT}/{name}")

    def said(self, event: Callable[..., Occurred], content: Any, *, id: str | None = None, object: str | None = None, **more: Any) -> tuple[Occurred, str]:
        """The person at a frontend sends a message, in the conversation or from the message that `object` is (`sent_in`). `event(component, kind, content=, object=, id=)` has it occur as what the person did. The `content` is a text or a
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
        occurred = event(CHAT, MESSAGE, content=content, object=object, id=id)
        if not occurred.entered and not isinstance(occurred, Held):
            raise Problem(f"the message was not received: {occurred.reason}", "send it again", code="not_received")
        self._life.chats.notify()
        return occurred, id

    def replied(self, to: Any, passage: Any = None) -> dict[str, Any]:
        """The fields of a message that the person sends as a reply: the path of the message it is `to`, and what this quotes of that one, as in a room of Commons: the `passage`, or how it begins. Nothing
        if it is no reply. A Problem if there is no such message in a conversation with the person."""
        if not to:
            return {}
        with self._life.seeing_world():
            own = self._message_of(str(to))
            text, files = self._drawn(str(to), own["content"])
        return {"reply_to": to, "reply_preview": {"id": to, "sender": "owner" if own["sender"] == PERSON else self._life.identity.id,
                                                  "excerpt": reply_excerpt(text or ", ".join(file["name"] for file in files), str(passage or ""))}}

    def entered(self, id: str, occurred: Occurred) -> None:
        """The event of a message with this id has entered, if it has: the frontend that sent it knows it by that."""
        if occurred.entered and (happened := self._life.world_happened(occurred)) is not None:  # else it was not let in
            self._called[happened["object"]] = id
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

    # The conversations as the frontends have them. Reading executes nothing.

    @staticmethod
    def chat_of(path: str) -> str:
        """What the frontends call the conversation or the group at a path."""
        return MAIN if path == WITH_THE_PERSON else f"c-{hashlib.blake2b(path.encode(), digest_size=8).hexdigest()}"

    def _all(self) -> dict[str, str]:
        """The paths of the conversations and groups by what the frontends call them. The groups of Commons have a page of their own."""
        from harness_agent.runtime.group_platforms import platform_of

        world, found = self._life.world_seen, {MAIN: WITH_THE_PERSON}
        for component in [] if world is None else (CHAT, GROUP_CHAT):
            container = f"/{APP}/{component}"
            for name, held in world.components(world.resolve(container)):
                if ":" not in name or component == GROUP_CHAT and platform_of(world.content(held)["group"]).has_messages:  # a request to be let in is no conversation
                    continue
                if not self._goes_on(world.links(held)):
                    found.setdefault(self.chat_of(f"{container}/{name}"), f"{container}/{name}")
        for path in self._to_begin():
            found.setdefault(self.chat_of(path), path)
        for name in [] if world is None else self._life.connected.names():
            for path, own in self._life.connected.conversations(name):
                if own["messages"]:
                    found[self.chat_of(path)] = path
        return found

    def _goes_on(self, links: Any) -> bool:
        """Whether what was said in a conversation of an earlier version is by now in the object of the platform that it was on."""
        return any(name == NOW_IN and (self._life.world_seen.content(leads_to) or {}).get("messages") for name, leads_to in links)

    def path(self, chat: str) -> str:
        """The path of the conversation that the frontends call this. A Problem if there is none."""
        if chat == MAIN:
            return WITH_THE_PERSON
        with self._life.seeing_world():
            if chat.startswith(BRANCH):
                self._message_of(chat.removeprefix(BRANCH))
                return chat
            if (path := self._all().get(chat)) is None:
                raise Problem(f"no conversation {chat!r}", "the-harness sessions lists them", code="no_chat")
            return path

    def _content(self, path: str) -> dict[str, Any] | None:
        """The content of the object at a path. None if there is none or no world is open."""
        world = self._life.world_seen
        try:
            return None if world is None else world.content(world.resolve(path))
        except NoSuchObject:
            return None

    # Branches.

    def _message_of(self, path: str) -> dict[str, Any]:
        """The content of the message at a path in a conversation with the person. A Problem if there is none."""
        try:
            begins = said_in(PERSON, path, "")[1] and path.startswith(f"/{APP}/{CHAT}/")
        except ValueError:
            begins = False
        if not begins or (own := self._content(path)) is None:
            raise Problem(f"there is no message {path!r}", "give the id of one of a conversation with this agent", code="no_message")
        return own

    def _to_begin(self) -> dict[str, dict[str, Any]]:
        """The branches that begin when the world goes on, by the paths they will have: of each the value of the first event that is in it."""
        found: dict[str, dict[str, Any]] = {}
        for path, begins, _, value in self._to_enter():
            if begins and self._content(path) is None and self._content(value["object"]) is not None:
                found.setdefault(path, value)
        return found

    def _to_enter(self) -> Iterator[tuple[str, bool, float, dict[str, Any]]]:
        """What participants said and what enters when the world goes on: of each the path of the conversation in which it will be, whether it begins a branch, the time it came and the value of the event.
        What has entered just now is in the world already."""
        for one in self._life.entering():
            if (value := one["value"])["component"] == CHAT and value["kind"] == MESSAGE:
                with contextlib.suppress(ValueError):  # it will not enter
                    name, begins = said_in(value["participant"], value["object"], event_key(value) or "")
                    path = f"/{APP}/{CHAT}/{name}"
                    if created_for(self._content(path) or {}, event_key(value)) is None:
                        yield path, begins, one["time"], value

    def _begins(self, path: str) -> tuple[str, bool] | None:
        """The path of the message from which a conversation branches, and whether that is part of it; None if it is no branch."""
        if path.startswith(BRANCH):
            from_ = path.removeprefix(BRANCH)
        elif own := self._content(path):
            if "branched" not in own:
                return None
            world = self._life.world_seen
            return world.path(dict(world.links(world.resolve(path)))[BRANCHED_FROM]), own["branched"]["with_it"]
        elif value := self._to_begin().get(path):
            from_ = value["object"]
        else:
            return None
        return from_, goes_with(self._message_of(from_), PERSON)

    def _parts(self, path: str) -> list[tuple[str, dict[str, Any], int]]:
        """The conversations whose messages a conversation has, in their order and itself the last: of each its path, its content and how many of its messages, from the first."""
        own, begins = self._content(path) or {}, self._begins(path)
        if begins is None:
            return [(path, own, own.get("messages", 0))]
        (from_, _, number), with_it = begins[0].rpartition("/"), begins[1]
        *before, (_, theirs, _) = self._parts(from_)
        return [*before, (from_, theirs, place_of(theirs, int(number)) - (not with_it)), (path, own, own.get("messages", 0))]

    def _before(self, path: str) -> int:
        """How many messages a conversation has of those it is from: what its own first one comes after."""
        return sum(count for _, _, count in self._parts(path)[:-1])

    def _count(self, path: str) -> int:
        """How many messages a conversation has, with those of the ones it is from."""
        return sum(count for _, _, count in self._parts(path))

    def _seq(self, message: str) -> int:
        """Which one a message is in the conversation in which it was said."""
        path, _, number = message.rpartition("/")
        return self._before(path) + place_of(self._content(path), int(number))

    def branches(self, chat: str) -> list[dict[str, Any]]:
        """The others that begin from the messages that a conversation has: of each what the frontends call it, its `title`, the path of the message, `id`, and which one that is here, `seq`."""
        with self._life.seeing_world():
            return self._branches(self.path(chat))

    def _branches(self, path: str) -> list[dict[str, Any]]:
        world = self._life.world_seen
        if world is None or not path.removeprefix(BRANCH).startswith(WITH_THE_PERSON):
            return []
        found, parts = [], self._parts(path)
        for name, _ in world.components(world.resolve(f"/{APP}/{CHAT}")):
            if not (branch := f"/{APP}/{CHAT}/{name}").startswith(f"{WITH_THE_PERSON}:") or branch == path:
                continue
            message, _ = self._begins(branch)
            there, _, number = message.rpartition("/")
            before = 0
            for part, own, count in parts:
                if part == there and (place := place_of(own, int(number))) <= count:
                    found.append({"chat": self.chat_of(branch), "title": self._title(branch), "id": message, "seq": before + place})
                before += count
        return sorted(found, key=lambda one: one["seq"])

    def _title(self, path: str) -> str:
        """What a branch is called: as the person called it, or else by the first message in it."""
        if title := self._shown.get(path, {}).get("title"):
            return title
        if own := self._content(path):
            said = next((blocks.text_of(message["content"]) or next((one["name"] for one in blocks.others_in(message["content"]) if one.get("name")), "")
                         for *_, message in self._messages(path, [self._before(path) + 1])), "") if own.get("messages") else ""
        else:
            said = blocks.text_of(value["content"]) if (value := self._to_begin().get(path)) else ""
        return _on_one_line(said)[:TITLE]

    def show(self, chat: str, *, title: str | None = None, hidden: bool | None = None) -> None:
        """What the person makes of a branch in the lists: another `title`, the first message again if it is empty; or that it is not listed until something new is said in it or it is opened."""
        with self._life._world_lock:
            path = self.path(chat)
            if not path.startswith(f"{WITH_THE_PERSON}:") or self._file is None:
                raise Problem("only a branch gets another name or is not shown", "the-harness agent chats lists the conversations", code="no_branch")
            if title is not None:
                self._shown[path] = self._shown.get(path, {}) | {"title": _on_one_line(title)[:TITLE]}
            if hidden is not None:
                self._shown[path] = self._shown.get(path, {}) | {"hidden": hidden}
            save(self._file.with_name(SHOWN), self._shown)
        self._life.chats.notify()

    def _places(self, path: str, first: int, last: int, about: str | None = None) -> Sequence[int]:
        """Which messages of a conversation there are from the one that is `first` in the order they were said to the one that is `last`, in that
        order; with `about`, of those that contain a link to that object."""
        if about is None or first > last:
            return range(first, last + 1)
        found, before = [], 0
        for part, own, count in self._parts(path):
            found += [before + place for place in sorted(place_of(own, number) for number in self._about(part, about)) if place <= count]
            before += count
        return [place for place in found if first <= place <= last]

    def _messages(self, path: str, places: Iterable[int]) -> Iterator[tuple[int, str, dict[str, Any]]]:
        """The messages of a conversation at some places of the order they were said in: which one each is, its path and its content."""
        world, there, before = self._life.world_seen, [], 0
        for part, own, count in self._parts(path):
            if count:
                there.append((before, before + count, part, own, world.resolve(part)))
            before += count
        for place in places:
            begins, _, part, own, conversation = next(one for one in there if one[0] < place <= one[1])
            name = str(number_at(own, place - begins))
            yield place, f"{part}/{name}", world.content(world.resolve(name, conversation))

    def latest(self, path: str) -> list[tuple[str, dict[str, Any]]]:
        """The last messages of a conversation, the latest first, each with its path."""
        with self._life.seeing_world():
            last = self._count(path)
            return [(message, own) for _, message, own in self._messages(path, range(last, max(0, last - SEARCHED), -1))]

    def _record(self, place: int, path: str, own: dict[str, Any]) -> dict[str, Any]:
        """A message as the frontends draw it, from what `_messages` gives."""
        sender, content = own["sender"], own["content"]
        by = {"event": "reply"} if sender == AGENT_ITSELF else {"event": "user", "from_owner": sender == PERSON} | (
            {} if sender == PERSON else {"sender": participant_name(sender) if "account" in sender else sender["object"],
                                         "name": self._name(sender, _handed_over(content).get("name")) if "account" in sender else _handed_over(content).get("name")})
        called = {"client_id": own["id"]} if sender == PERSON and "id" in own else {}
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
        with self._life.seeing_world():
            path = self.path(chat)
            last = self._count(path)
            highest = last if before is None else min(before - 1, last)
            places = self._places(path, max(0, after) + 1, highest, about)
            shown = places if limit is None else places[max(0, len(places) - limit):]
            records = [self._record(*message) for message in self._messages(path, shown)]
        return {"records": records, "has_more": len(shown) < len(places),
                "oldest_seq": records[0]["seq"] if records else None, "newest_seq": highest if highest > after else None}

    def last(self, chat: str) -> int:
        """How many messages there are."""
        with self._life.seeing_world():
            return self._count(self.path(chat))

    def meta(self, chat: str, about: str | None = None) -> dict[str, Any]:
        """What the frontends know of a conversation besides its messages. `earlier` is how many of all of these were said before the world
        had the conversation: when it is another number than before, each `seq` is another too. `branched` is, of a branch,
        the conversation it is from, `{"chat", "title"}`, which message of that, `seq`, and after how many messages here it begins, `after`."""
        with self._life.seeing_world():
            path = self.path(chat)
            unread = self._unread(path, about)
            if chat == MAIN:  # with the model that is chosen there
                about = {"kind": "main", "title": MAIN_TITLE} | self._life.chats.meta()
            elif (begins := self._begins(path)) is not None:
                there = self.chat_of(begins[0].rpartition("/")[0])
                about = {"kind": "branch", "branched": {"chat": there, "title": MAIN_TITLE if there == MAIN else self._title(begins[0].rpartition("/")[0]), "seq": self._seq(begins[0]), "after": self._before(path)}} | self._life.chats.meta() | {
                    "title": self._title(path)}
            else:
                about = {"kind": "place", **self._called_there(path)}
            earlier = sum(own.get("earlier", 0) for _, own, _ in self._parts(path))
        return about | {"unread": len(unread), "last_unread_seq": unread[-1] if unread else None, "earlier": earlier}

    def _name(self, who: dict[str, str], said: str | None) -> str:
        """What the frontends call a participant: another agent here by its name, anybody else as the platform `said`, or by the account."""
        return display_name(self._life.identity.root / who["account"]) if who["platform"] == PLATFORM else said or who["account"]

    def _called_there(self, path: str) -> dict[str, Any]:
        """The platform and the name of a participant or a group."""
        own, place = self._content(path) or {}, path.split("/")[2]
        if place in (CHAT, GROUP_CHAT):
            who = own.get("participant") or own.get("group") or {"platform": "", "account": path.rpartition("/")[2]}
            place, called = who["platform"], who.get("account") or who.get("group")
            thing = f"private:{called}" if "account" in who else called
            title = next((said for _, _, message in self._messages(path, range(own.get("messages", 0), 0, -1)[:50])
                          if (said := _handed_over(message["content"]).get("name" if "account" in who else "group_name"))), None)
            title = self._name(who, title) if "account" in who else title or called
        else:
            thing, title = own.get("id"), own.get("name")
        connection = (self._life.connected.content(place) or {}).get("title") if place not in (CHAT, GROUP_CHAT) else None
        return {"place": place, "thing": thing, "title": f"{connection} · {title}" if connection else str(title)}

    def _unread(self, path: str, about: str | None = None) -> list[int]:
        """What the Agent sent, or anybody in a conversation that is not with the person, since the person last read there: which messages of it
        these are, as `seq`."""
        whole, before = self._content(path) or {"messages": 0}, self._before(path)
        last, read = whole["messages"], self._read.get(path)
        if read is None:  # of what was brought from where it was said before the person has read what they had there
            read = self._read.get(whole["was"], 0) if whole.get("was") else 0
        first = max(place_of(whole, read), last - 100) + 1
        return [place for place, _, own in self._messages(path, self._places(path, before + first, before + last, about)) if own["sender"] != PERSON]

    def opened(self, chat: str, through: int | None = None) -> None:
        """The person has seen the messages up to the one that is `through`, or all there are."""
        with self._life._world_lock:
            if self._file is None:
                return
            path = self.path(chat)
            own = self._content(path) or {"messages": 0}
            if self._shown.get(path, {}).get("hidden"):
                self.show(chat, hidden=False)
            seen = own["messages"] if through is None else min(through - self._before(path), own["messages"])
            if seen <= place_of(own, self._read.get(path, 0)):
                return
            self._read[path] = number_at(own, seen)
            save(self._file, self._read)
        self._life.chats.notify()

    def listing(self, q: str | None = None, about: str | None = None) -> list[dict[str, Any]]:
        """The conversations: the main one first, then by the last message, the latest first. The chat has one with each participant from the start: one with
        another than the person in which nothing was said is not among these. One that the person does not have shown is `hidden`. `q`: only those whose title or messages hold
        that text, each with the place it was found (`match`). `about`: only those that have a message about it."""
        wanted, rows = _on_one_line(q).casefold(), []
        with self._life.seeing_world():
            for chat, path in self._all().items():
                page, meta = self.page(chat, limit=1, about=about), self.meta(chat, about)
                if not page["records"] and (about is not None or meta["kind"] == "place"):
                    continue
                title = meta.get("title") or chat
                match = None
                if wanted:
                    match = title if wanted in title.casefold() else next((hit["text"] for hit in self._find(path, wanted, 1, about)), None)
                    if match is None:
                        continue
                last = page["records"][-1] if page["records"] else None
                rows.append({name: meta.get(name) for name in ("kind", "place", "thing", "unread", "model", "effort", "model_options")}
                            | {name: meta[name] for name in ("branched",) if name in meta} | ({"hidden": True} if self._shown.get(path, {}).get("hidden") and not meta["unread"] else {})
                            | {"chat": chat, "title": title, "busy": bool(self._wakes(chat, about)), "updated": (last or {}).get("time") or meta.get("created") or 0,
                               "preview": str((last or {}).get("text") or "").strip()[:120], **({} if match is None else {"match": match})})
        rows.sort(key=lambda row: (row["chat"] != MAIN, -row["updated"]))
        return rows

    def find(self, wanted: str, limit: int, about: str | None = None) -> list[dict[str, Any]]:
        """The latest messages that hold a text: `{chat, title, seq, time, mine, text}`, the text around the place it was found."""
        needle, hits = _on_one_line(wanted).casefold(), []
        if not needle:
            return []
        with self._life.seeing_world():
            for chat, path in self._all().items():
                title = self.meta(chat).get("title") or chat
                hits += [{"chat": chat, "title": title} | hit for hit in self._find(path, needle, limit, about)]
        return sorted(hits, key=lambda hit: -hit["time"])[:limit]

    def _find(self, path: str, needle: str, limit: int, about: str | None = None) -> list[dict[str, Any]]:
        """What was said before a branch began is found where it was said."""
        hits = []
        for place, _, own in self._messages(path, self._places(path, self._before(path) + 1, self._count(path), about)[:-SEARCHED - 1:-1]):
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
        with self._life.seeing_world():
            return self.last(MAIN) > 0

    # What goes on.

    def replying(self) -> dict[str, list[Wake]]:
        """The conversations to which wakes that go on belong, with these: something that caused one is the conversation, or is in it."""
        executions, found = self._life._executions, {}
        for wake in [] if executions is None else executions.wakes:
            chats = {conversation for path in self._life.steps.caused_by(wake) if (conversation := self._conversation_of(path)) is not None}
            for chat in dict.fromkeys(map(self.chat_of, sorted(chats))):
                found.setdefault(chat, []).append(wake)
        return found

    def _conversation_of(self, path: str) -> str | None:
        """The path of the conversation that an object is or is in: the innermost with a name of somebody or of a thing in it."""
        steps = path.split("/")
        if len(steps) < 4 or steps[1] != APP or steps[2] not in (CHAT, GROUP_CHAT) and steps[2] not in self._life.connected.names():
            return None
        last = max((place for place, step in enumerate(steps) if place > 2 and ":" in step), default=0)
        return "/".join(steps[:last + 1]) if last else None

    def _wakes(self, chat: str, about: str | None = None) -> list[Wake]:
        """The wakes that go on for a conversation; with `about`, those that one of its messages about that object caused, or the object itself, as a
        workspace does when a command is over."""
        if about is None:
            return self.replying().get(chat, [])
        executions, path, found = self._life._executions, self.path(chat), []
        for wake in [] if executions is None else executions.wakes:
            objects = self._life.steps.caused_by(wake)
            if any(f"{of}/".startswith(f"{about}/") for of in objects):
                found.append(wake)
            elif numbers := {int(of[len(path) + 1:].split("/")[0]) for of in objects if of.startswith(f"{path}/")}:
                with self._life.seeing_world():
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
        """The wake that goes on for a conversation as a frontend draws it, with where it is now (`LifeSteps.now`); None if there is none."""
        wake = next((one for one in self._wakes(chat, about) if one.execution is not None), None)
        if wake is None:
            return None
        return {"job": f"wake {wake.execution.number}", "text": "", "reasoning": "", "since": wake.execution.record.time} | self._life.steps.now(wake)

    def waiting(self, chat: str, about: str | None = None) -> list[dict[str, Any]]:
        """The messages of a conversation that enter when the world goes on."""
        def files(content: dict[str, Any]) -> list[dict[str, Any]]:
            return content.get("files") or [{"id": one["uri"].removeprefix(STORED), "name": one["name"], "type": one.get("mimeType"), "size": one.get("size")}
                                            for one in blocks.others_in(content) if contents.is_stored(one)]

        with self._life.seeing_world():
            path = self.path(chat)
            return [{"id": value.get("id"), "text": blocks.text_of(value["content"]), "queued": time_, "files": files(value["content"]),
                     **({OBJECT: value["content"][OBJECT]} if OBJECT in value["content"] else {})}
                    for there, _, time_, value in self._to_enter() if there == path and about in (None, value["content"].get(OBJECT))]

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
        if (happened := life.world_happened(occurred)) is None or happened["kind"] != MESSAGE:
            raise Problem("what was said waits until a participant lets it in", code="not_received")
        path = happened["object"].rpartition("/")[0]
        until, ends = time.monotonic() + timeout, None
        while ends is None:
            seen = life.chats.version
            if life.closing.is_set():
                raise Problem("the agent was closed", "the-harness host restart starts it", code="closed")
            if (left := until - time.monotonic()) <= 0:
                raise Problem(f"there was no answer in {timeout:g} seconds", "it can still come: the-harness opens the conversation", code="no_answer")
            if (ends := self._ends(occurred)) is None:
                life.chats.wait_change(seen, timeout=min(left, 0.5))
        with self._life.seeing_world():
            after = self._seq(happened["object"])
        said = [record["text"] for record in self.page(self.chat_of(path), after=after)["records"] if record["event"] == "reply"]
        why = next((reason for ended, reason in ends if ended in (None, FAILED, NOT_BEGUN)), None)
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
            by_platforms = [one for one in found if one["participant"]["platform"] != PLATFORM]
            life.connected.bring_over(by_platforms)
            for one in [one for one in found if one not in by_platforms]:
                new, known = self._not_here(*map(participant_name, (one["participant"], *one["also"])), messages=one["messages"])
                brought += [{"participant": one["participant"], "messages": new}] if new else []
                there.append((one, known))
            self._keep(brought)
            for one, known in there:
                self._has_read(f"/{APP}/{CHAT}/{participant_name(one['participant'])}", known, one["messages"][-1]["time"])
            save(self._file, self._read)
            save(marker, {"done": True})
        except Exception as error:
            life._world_warning(f"what was said before is not in the world: {type(error).__name__}: {error}")

    def _said_in(self, name: str) -> list[dict[str, Any]]:
        """The messages of a conversation of the chat as they are, each with its `path`."""
        path = f"/{APP}/{CHAT}/{name}"
        with self._life.seeing_world():
            return [own | {"path": message} for _, message, own in self._messages(path, range(self._before(path) + 1, self._count(path) + 1))]

    def _not_here(self, *names: str, messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
        """Those of some messages that are in none of the conversations with these names, and the paths of the others."""
        here = [message for name in names for message in self._said_in(name)]
        known = earlier_files.matched(messages, here)
        return ([message for message, number in zip(messages, known) if number is None], [here[number]["path"] for number in known if number is not None])

    def _has_read(self, path: str, messages: list[str], until: float) -> None:
        """The person has read what was said in a conversation up to a time, and these messages; those that are in another are left out."""
        if not (own := self._content(path) or {}).get("messages"):
            return
        numbers = [int(name) for container, _, name in (message.rpartition("/") for message in messages) if container == path]
        with self._life.seeing_world():
            last = next((place for place, _, one in self._messages(path, range(own["messages"], 0, -1)) if one["time"] <= until), None)
        if last is not None:
            numbers.append(number_at(own, last))
        self._read[path] = max([self._read.get(path, 0), *numbers], key=lambda number: place_of(own, number))

    def _keep(self, conversations: list[dict[str, Any]]) -> None:
        for part in parts(conversations):
            became = self._life._world_event(exchanged(CHAT, KEPT, content={"conversations": part}))
            if not became.entered:
                raise WorldError(became.reason)

    def bring_from(self, aside: Path, comes_again: Callable[[dict[str, str]], bool]) -> None:
        """Create the conversations of a world that was put aside, and its groups on connected platforms, in this one, with all their
        messages as they were. One that was being sent then was not sent. A branch begins from the message that was brought for the one it began from, so those come after what they are from.
        `comes_again(group)`: its platform has the messages of a group."""
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())

        def held_in(component: str) -> Iterator[tuple[str, dict[str, Any], dict[int, dict[str, Any]], tuple[str, int] | None]]:
            """Of each its name, its content and its messages by their numbers, and of a branch the name of what it is from and the number of the message."""
            key = store.component(store.top, component)
            for conversation, held in [] if key is None else list(store.components(key)):
                own = store.content(held)
                if "messages" not in own:  # a request to be let in
                    continue
                events = {name: event for event, name in own.get("events", ())}
                messages = {int(name): self._as_it_was(store.content(message), events.get(name), dict(store.components(message)), store)
                            for name, message in sorted((one for one in store.components(held) if one[0].isdecimal()), key=lambda one: int(one[0]))}
                yield conversation, own, messages, _began_from(store, held) if "branched" in own else None

        try:
            brought = []  # what is here already came before this was cut short
            held = {name: rest for name, *rest in held_in(CHAT)}
            for name, (own, messages, begins) in held.items():
                new, known = self._not_here(name, messages=list(messages.values()))
                if begins is None and (new or not known):
                    brought.append({"participant": own["participant"], "messages": new})
            self._keep(brought)
            there = {name for name, (_, _, begins) in held.items() if begins is None}
            while ready := [name for name, (_, _, begins) in held.items() if name not in there and begins[0] in there]:
                for name in ready:
                    self._bring_branch(name, *held[name], list(held[held[name][2][0]][1].items()))
                there.update(ready)
            self._shown = {f"/{APP}/{CHAT}/{name}": shown for name in there if (shown := read(aside / SHOWN, {}, recover=True).get(f"/{APP}/{CHAT}/{name}"))} | self._shown
            save(self._file.with_name(SHOWN), self._shown)
            for _, own, messages, _ in held_in(GROUP_CHAT):
                messages = list(messages.values())
                for first in range(0, max(len(messages), 1), AT_ONCE) if not comes_again(own["group"]) else ():
                    content = {"group": own["group"], "state": own["state"], "messages": messages[first:first + AT_ONCE]}
                    became = self._life._world_event(exchanged(GROUP_CHAT, KEPT, content=content))
                    if not became.entered:
                        raise WorldError(became.reason)
        finally:
            store.close()

    def _bring_branch(self, name: str, own: dict[str, Any], messages: dict[int, dict[str, Any]], begins: tuple[str, int], theirs: list[tuple[int, dict[str, Any]]]) -> None:
        """The same for one branch. `theirs` are the messages of what it is from, as they were: that has all of them by now."""
        here = self._said_in(begins[0])
        known = earlier_files.matched([message for _, message in theirs], here)
        from_ = here[known[next(place for place, (number, _) in enumerate(theirs) if number == begins[1])]]["path"]
        new, there = self._not_here(name, messages=list(messages.values()))
        if new or not there:
            self._keep([{"participant": own["participant"], "messages": new, "branch": {"name": name, "from_": from_} | own["branched"]}])

    @staticmethod
    def _as_it_was(own: dict[str, Any], event: str | None, inside: dict[str, str], store: ObjectStore) -> dict[str, Any]:
        own = own | {"content": contents.without_paths(own["content"], {name: it for name, key in inside.items() if "file" in (it := store.content(key))})}
        message = {name: own[name] for name in (*READABLE, "id") if name in own} | ({} if event is None else {"event": event})
        return message | {"state": NOT_SENT, "reason": INTERRUPTED} if own["state"] == SENDING else message
