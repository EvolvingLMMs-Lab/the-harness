"""The chat: one conversation with each participant, and a conversation contains its messages.

A conversation is `/App/chat/<participant>` (`exchange.participant_name`), a message in it `/App/chat/<participant>/<number>`,
numbered from 1 in the order they were created. That is the order in which they were said, but for those that were said before the App
had them (`KEPT`). A conversation that has such before or between others says in `order` how its messages follow each other: the first and
the last number of messages that do so by their numbers, `[first, last]`, and then those that follow these. `place_of` and `number_at` read it.
How many such messages there are is in `earlier`.

The content of a message is named fields, one of them `blocks`, content blocks in the order they were said (`harness_agent.world.blocks`). What is no text is an
attachment, an object that the message contains (`attachments`). What is given with a `text` is the same as with one block of text.

The program `send` of the chat sends a message and `read` reads messages; both are for every object. A message whose content names an object
in the field `ABOUT`, by its path, contains a link to that object, `about`, which the message itself creates. The path is one of this world, so
it is not sent out with the message. The other programs are steps of these and of what the App hands in, and only the object that needs a step
may call it.

External events for the chat: `MESSAGE`, a participant sent a message, whose fields are the content; `SENT` or
`NOT_SENT` for a message that was sent out, with `{"message": fields}` if the platform says what else belongs to it now, such as what it is called
there; and `CHANGED`, a message became another where it was said. The object of each is the message. The chat sends out `MESSAGE`. `KEPT`, which
no participant can bring about, has what was said before this world had it, `{"conversations": [{"participant": participant,
"messages": [...]}, ...]}`, each message with its fields as they were and the `event` it was created for; the object is the chat. `NAMED`,
which no participant can bring about either, says what the account that this App is of is called on a platform: the participant is that
account itself, and the content `{"name": name}`. `accounts` gives these. That is nothing that happened to another object, so nobody is told of it.

`IN_BLOCKS`, which no participant can bring about, has messages of an earlier version be as they are now (`attachments.all_as_now`). What is given for an event has
the paths of the `attachments` that were created with it, if there are any.

The content of `CHANGED` says in `change` what was done, and the message itself writes it down (`_changed`):

- `EDITED`, with the new `text`, which takes the place of the words. The message has it from then on, and in `edited` when that was.
- `WITHDRAWN`: whoever is in the conversation cannot read it any more. `withdrawn` is when that was; what it said stays.
- `REACTION`, with the `reaction` as text, and `removed` if it is taken back. `reactions` has each with its `participant`.

The participant is who did it, None if the platform does not say. Only who sent a message edits or withdraws it, so for another whom the platform
lets do that it is None. For what is so already nobody is told anything. The group chat has the same event.

A private conversation of a connected platform that an earlier App took for a group is in the group chat. With the next message of the
participant the conversation creates the messages of that group in itself, before the new one, once (`_bring_from_group`); `was_group` says that it did.
"""

from __future__ import annotations

from collections.abc import Iterable
from heapq import merge
from typing import Any

from harness_agent.world import blocks
from harness_agent.app import attachments, exchange
from harness_agent.app.component import ANYONE, Component, having, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering

NAME = "chat"
MESSAGE = "message"
CHANGED = "changed"
KEPT = "kept"
NAMED = "named"
ABOUT = "about"  # the field of a content with the path of an object, and the name of the link to it

# What was done with a message that `CHANGED`.
EDITED = "edited"
WITHDRAWN = "withdrawn"
REACTION = "reaction"

# The states of a message, besides `SENT` and `NOT_SENT`.
RECEIVED = "received"
SENDING = "sending"

READABLE = ("sender", "content", "time", "state", "reason", "edited", "withdrawn", "reactions")  # what a message holds besides its programs

READ = 50  # messages at once, if the reader does not say
READ_AT_MOST = 100

# What the programs take that several have.
PARTICIPANT = {"participant": '{"platform": text, "account": text}'}
CONTENT = {"content": 'a text; or a list of content blocks as in the Agent Client Protocol, such as {"type": "text", "text": text}, and for a file, a picture or whatever '
                      'else an object of the world gives by its program `read` {"type": "resource_link", "uri": path of that object, "name": text}, which is '
                      'sent as it is then; or named fields with these as "blocks" or with "text", and "about": path if the message belongs to an object, such as a workspace of the Terminal: it then contains '
                      'a link to that object. The path is not sent. Other named fields are'}
MESSAGES = {"since": "only what came after this time, in seconds since the epoch",
            "before": "only messages that precede the one with this number",
            "limit": f"how many at most, up to {READ_AT_MOST}; {READ} if not given"}


def _chat(app: str) -> dict[str, Any]:
    return {"accounts": {}} | having(send=(native("chat.send"), ANYONE), read=(native("chat.read"), ANYONE), accounts=(native("chat.accounts"), ANYONE),
                                     receive=(native("chat.receive"), only(app)))


def _conversation(participant: dict[str, str], chat: str) -> dict[str, Any]:
    return {"participant": participant, "messages": 0} | having(
        send=(native("chat.conversation.send"), only(chat)), read=(native("chat.conversation.read"), ANYONE),
        receive=(native("chat.conversation.receive"), only(chat)), keep=(native("chat.conversation.keep"), only(chat)))


def _message(fields: dict[str, Any], chat: str, conversation: str, given: list[dict[str, Any]]) -> dict[str, Any]:
    links = attachments.containing(given, only(conversation)) | (
        {"point": (native("chat.message.point"), only(conversation))} if ABOUT in fields["content"] else {})
    return fields | having(read=(native("chat.message.read"), ANYONE), settle=(native("chat.message.settle"), only(chat)), **links)


# Programs of the chat.


@takes(PARTICIPANT | CONTENT)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message: `participant`, `content`. Gives the path of the message."""
    name = _conversation_with(me, arguments["participant"])
    return me.call(name, "send", {"content": attachments.embedded(me, arguments["content"]), "sender": {"object": me.caller()["path"]}})


@takes(PARTICIPANT, MESSAGES)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read messages of the conversation with a `participant`; the rest is as for `_read_conversation`."""
    asked = dict(arguments)
    name = participant_name(asked.pop("participant"))
    return {"messages": [], "before": None} if me.path(name) is None else me.call(name, "read", asked)


@takes()
def _accounts(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """The account that this App is of on each platform, `{"account", "name"}` by the name of the platform."""
    return me.content().get("accounts", {})


def _named(me: Any, participant: Any, name: Any) -> None:
    participant_name(participant)
    if not isinstance(name, str) or not name.strip():
        raise ValueError("the name of an account is text and not empty")
    own = me.content()
    accounts = own.get("accounts", {}) | {participant["platform"]: {"account": participant["account"], "name": name.strip()}}
    program = having(accounts=(native("chat.accounts"), ANYONE))  # a chat of an earlier world has it from now on
    me.change(own | {"accounts": accounts} | {field: own[field] | program[field] for field in program})


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought. Gives its kind and the message."""
    if value["kind"] == NAMED:
        return _named(me, value["participant"], (value["content"] or {}).get("name"))
    if value["kind"] == attachments.IN_BLOCKS:
        return attachments.all_as_now(me, value)
    created: list[str] = []
    if value["kind"] == MESSAGE:
        path = me.call(_conversation_with(me, value["participant"]), "receive",
                       {"content": value["content"], "event": event_key(value)})
        created = attachments.there(me, path)
    elif value["kind"] in (SENT, NOT_SENT):
        path, content = contained(me, value["object"]), value["content"] or {}
        me.call(path, "settle", {"state": value["kind"], "reason": content.get("reason"), "message": content.get("message")})
    elif value["kind"] == CHANGED:
        return change_message(me, value, participant_name(value["participant"]))
    elif value["kind"] == KEPT and value["participant"] is None:
        for one in value["content"]["conversations"]:
            created += me.call(_conversation_with(me, one["participant"]), "keep", {"messages": one["messages"], "was_group": one.get("was_group")})
        path = me.path()
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the chat")
    return attachments.happened(value["kind"], path, created)


def contained(me: Any, path: Any) -> str:
    """The whole path of an object in this one."""
    found = me.path(path) if isinstance(path, str) else None
    if found is None or not found.startswith(me.path() + "/"):
        raise ValueError(f"{me.path()!r} contains no {path!r}")
    return found


def change_message(me: Any, value: dict[str, Any], within: str = "") -> dict[str, Any] | None:
    """Have a message do with itself what the event `CHANGED` says. Gives what happened, None if it was so already. `within`: it has to be in the
    object with this name."""
    path = contained(me, value["object"])
    if within and not path.startswith(f"{me.path()}/{within}/"):
        raise ValueError(f"{path!r} is not a message of {within!r}")
    change = value["content"] | {"participant": value["participant"]}
    if not me.call(path, "settle", {"change": change}):
        return None
    return {"kind": CHANGED, "object": path, "change": change["change"]}


def _conversation_with(me: Any, participant: Any) -> str:
    """The name of the conversation with a participant, which is created if there is none."""
    name = participant_name(participant)
    if me.path(name) is None:
        me.create(name, _conversation(participant, me.id()))
    return name


# The order of a conversation, from its content.


def placed(own: dict[str, Any]) -> list[list[int]]:
    """The runs of the messages in the order they were said."""
    return own.get("order") or ([[1, own["messages"]]] if own["messages"] else [])


def place_of(own: dict[str, Any], number: int) -> int:
    """Which one it is, counted from 1 in the order they were said, that has a number. 0 for a number that none has."""
    before = 0
    for first, last in placed(own):
        if first <= number <= last:
            return before + number - first + 1
        before += last - first + 1
    return 0


def number_at(own: dict[str, Any], place: int) -> int:
    """The number of the one that is at a place of that order."""
    for first, last in placed(own):
        if place <= last - first + 1:
            return first + place - 1
        place -= last - first + 1
    raise ValueError("the conversation has fewer messages")


def _in_runs(numbers: Iterable[int], after: list[list[int]]) -> list[list[int]]:
    runs = [list(run) for run in after]
    for number in numbers:
        if runs and runs[-1][1] == number - 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return runs


def _with_one_more(own: dict[str, Any]) -> dict[str, Any]:
    """The content of a conversation in which one more message was said."""
    number = own["messages"] + 1
    return own | {"messages": number} | ({"order": _in_runs([number], own["order"])} if "order" in own else {})


# Programs of a conversation.


def _receive_message(me: Any, arguments: dict[str, Any]) -> str:
    _bring_from_group(me, arguments["content"])
    own, event = me.content(), arguments["event"]
    if name := created_for(own, event):
        return me.path(name)
    return _create_message(me, arguments["content"], own["participant"], RECEIVED, event)[0]


def _send_message(me: Any, arguments: dict[str, Any]) -> str:
    path, content = _create_message(me, arguments["content"], arguments["sender"], SENDING)
    content = {name: value for name, value in content.items() if name != ABOUT}
    me.send(exchanged(NAME, MESSAGE, participant=me.content()["participant"], content=content, object=path))
    return path


def _bring_from_group(me: Any, content: Any) -> None:
    """Create here what was said in this conversation as long as it was taken for a group, if it was and that is not done yet. That group has the name
    the platform gives the chat, which a message has with what the platform handed over, as `entry`. It stays as it is. As long as one of its
    messages is being sent this waits for the next message: what becomes of that one is told to the group."""
    own, said_in = me.content(), _handed_over(content).get("chat")
    if "was_group" in own or not isinstance(said_in, str) or not said_in:
        return
    group = f"../../group_chat/{participant_name({'platform': own['participant']['platform'], 'account': said_in})}"
    if (path := me.path(group)) is None:
        return
    messages, before = [], {}
    while before is not None:
        page = me.call(group, "read", {"limit": READ_AT_MOST} | before)
        messages, before = page["messages"] + messages, None if page["before"] is None else {"before": page["before"]}
    if any(message["state"] == SENDING for message in messages):
        return
    _keep(me, {"messages": [_as_received(message) for message in messages], "was_group": {"path": path, "after": own["messages"]}})


def _handed_over(content: Any) -> dict[str, Any]:
    """What a connected platform says of a message."""
    entry = content.get("entry") if isinstance(content, dict) else None
    data = entry.get("data") if isinstance(entry, dict) else None
    return data if isinstance(data, dict) else {}


def _as_received(message: dict[str, Any]) -> dict[str, Any]:
    """A message as a group gives it to read, as `_keep` takes it, with the event it was created for, by which the platform can repeat it."""
    fields = {name: value for name, value in message.items() if name != "number"}
    if not isinstance(about := fields["content"].get(ABOUT, "/"), str) or not about:  # in a group this is a field like others
        fields["content"] = {name: value for name, value in fields["content"].items() if name != ABOUT}
    id = _handed_over(fields["content"]).get("message")
    if fields["state"] != RECEIVED or not isinstance(id, str) or not id:
        return fields
    return fields | {"event": event_key({"kind": MESSAGE, "participant": fields["sender"], "id": id})}


def _keep(me: Any, arguments: dict[str, Any]) -> list[str]:
    """Create messages that were said before, as they were. Gives the paths of their attachments. Each has its place by its time, after what was said here at the same time. One whose
    event created a message here already is that one. With `was_group` they are those of the group that this conversation was taken for."""
    own, container = me.content(), me.id("..")
    if arguments.get("was_group") is not None and "was_group" not in own:
        own["was_group"] = arguments["was_group"]
        me.change(own)
    messages = sorted((message for message in arguments["messages"] if created_for(own, message.get("event")) is None), key=_time)
    before = own["messages"]
    if not messages:
        return []
    events, found, created = [], [], []
    for number, message in enumerate(messages, before + 1):
        if (event := message.pop("event", None)) is not None:
            events.append([event, str(number)])
        message["content"], given = attachments.laid_out(attachments.as_now(message["content"]), f"{me.path()}/{number}")
        me.create(str(number), _message(message, container, me.id(), given))
        created += attachments.create_in(me, str(number), given)
        found.append((_time(message), number))
    left, later = before, []  # of those that were here only what was said after the first of these has another place
    while left:
        number = number_at(own, left)
        if (time := _time(me.call(str(number), "read"))) <= found[0][0]:
            break
        later.append((time, number))
        left -= 1
    order = _in_runs((number for _, number in merge(later[::-1], found, key=lambda one: one[0])), _first(own, left))
    own |= {"messages": before + len(messages), "earlier": own.get("earlier", 0) + len(messages)} | ({} if order == [[1, before + len(messages)]] else {"order": order})
    me.change(own | ({"events": [*events, *own.get("events", ())][-exchange.EVENTS_KEPT:]} if events else {}))
    for number, message in enumerate(messages, before + 1):
        _point(me, number, message["content"])
    return created


def _time(message: dict[str, Any]) -> float:
    return message["time"] or 0.0


def _first(own: dict[str, Any], count: int) -> list[list[int]]:
    """The runs of so many messages from the first."""
    runs = []
    for first, last in placed(own):
        if count <= 0:
            break
        runs.append([first, min(last, first + count - 1)])
        count -= last - first + 1
    return runs


def _create_message(me: Any, content: Any, sender: dict[str, str], state: str, event: str | None = None) -> tuple[str, dict[str, Any]]:
    """Create a message. Gives its path and the content it has."""
    content = blocks.content_of(content)
    if ABOUT in content:
        content = content | {ABOUT: _whole_path(me, content[ABOUT])}
    own = me.content()
    number = own["messages"] + 1
    content, given = attachments.laid_out(content, f"{me.path()}/{number}")
    me.change(remembering(_with_one_more(own), event, str(number)))
    me.create(str(number), _message({"sender": sender, "content": content, "time": me.time(), "state": state}, me.id(".."), me.id(), given))
    attachments.create_in(me, str(number), given)
    _point(me, number, content)
    return me.path(str(number)), content


def _whole_path(me: Any, about: Any) -> str:
    """The path of the object a message is about, which is there."""
    if not isinstance(about, str) or not about.startswith("/") or (path := me.path(about)) in (None, "/"):
        raise ValueError(f"a message is about an object that is there, given by its path from the top level, not {about!r}")
    return path


def _point(me: Any, number: int, content: dict[str, Any]) -> None:
    """Have a message create the link to what it is about. One to what is gone since an earlier world holds the path and leads nowhere."""
    if (about := content.get(ABOUT)) is not None:
        me.call(str(number), "point", {"id": me.id(about) or about})


@takes(optional=MESSAGES)
def _read_conversation(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last messages, the earliest of them first: at most `limit`, only those after the time `since`, and only
    those that precede the one with the number `before`. `before` in the result is what to give for those that precede
    these, None if there are no more."""
    if unknown := set(arguments) - {"since", "before", "limit"}:
        raise ValueError(f"messages are not read by {', '.join(sorted(unknown))}")
    since, before, limit = arguments.get("since"), arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    if since is not None and type(since) not in (int, float):
        raise ValueError("since is a time")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a message")
    own = me.content()
    found: list[dict[str, Any]] = []
    # From the last one back. The time of the world goes on, so what precedes a message is not later.
    for place in range(own["messages"] if before is None or before > own["messages"] else place_of(own, before) - 1, 0, -1):
        number = number_at(own, place)
        message = me.call(str(number), "read")
        if since is not None and (message["time"] is None or message["time"] <= since):
            break
        if len(found) == limit:
            return {"messages": found[::-1], "before": found[-1]["number"]}
        found.append({"number": number} | message)
    return {"messages": found[::-1], "before": None}


# Programs of a message.


@takes()
def _read_message(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items() if name in READABLE}


def _contain_link(me: Any, arguments: dict[str, Any]) -> None:
    """Contain a link to what the message is about."""
    me.create(ABOUT, {"link": arguments["id"]})


def _settle(me: Any, arguments: dict[str, Any]) -> Any:
    """What became of a message: of one that was sent out, which stays and is not sent again; or, with a `change`, what was done with it where it was
    said, and then this gives whether it is another now."""
    if attachments.IN_BLOCKS in arguments:
        return attachments.as_now_itself(me, arguments[attachments.IN_BLOCKS])
    own = me.content()
    if "change" in arguments:
        if (changed := _changed(own, arguments["change"], me.time())) == own:
            return False
        me.change(changed)
        return True
    if own["state"] != SENDING:
        raise ValueError(f"the message is not being sent: it is {own['state']}")
    if more := arguments.get("message"):
        own["content"] = _with(own["content"], more)
    reason = arguments["reason"]
    me.change(own | {"state": arguments["state"]} | ({} if reason is None else {"reason": reason}))


def _with(content: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    """A content with what else a platform says that belongs to it. A `text` is how the platform has the words."""
    content = attachments.as_now(content)
    if isinstance(more.get("text"), str) and more["text"] != blocks.text_of(content):
        content = blocks.with_text(content, more["text"])
    return content | {name: value for name, value in more.items() if name != "text"}


def _changed(own: dict[str, Any], change: dict[str, Any], time: float) -> dict[str, Any]:
    """The content of a message after a change, the same if it was so already."""
    what, participant = change.get("change"), change["participant"]
    if what == REACTION:
        participant_name(participant)  # it is one
        if not isinstance(change["reaction"], str) or not change["reaction"]:
            raise ValueError("a reaction is text and not empty")
        one, there = {"participant": participant, "reaction": change["reaction"]}, own.get("reactions", [])
        if (one in there) != bool(change.get("removed")):
            return own
        return own | {"reactions": [other for other in there if other != one] if change.get("removed") else [*there, one]}
    if participant not in (None, own["sender"]):
        raise ValueError("a message is edited or withdrawn by who sent it")
    if what == WITHDRAWN:
        return own if WITHDRAWN in own else own | {WITHDRAWN: time}
    if what != EDITED:
        raise ValueError(f"a message is not changed by {what!r}")
    if not isinstance(change.get("text"), str):
        raise ValueError("the text of an edited message is text")
    content = attachments.as_now(own["content"])
    return own if change["text"] == blocks.text_of(content) else own | {"content": blocks.with_text(content, change["text"]), EDITED: time}


CHAT = Component(NAME, _chat, "receive", {
    "chat.send": _send,
    "chat.read": _read,
    "chat.receive": _receive,
    "chat.accounts": _accounts,
    "chat.conversation.send": _send_message,
    "chat.conversation.read": _read_conversation,
    "chat.conversation.receive": _receive_message,
    "chat.conversation.keep": _keep,
    "chat.message.read": _read_message,
    "chat.message.point": _contain_link,
    "chat.message.settle": _settle,
}, open=("send", "read", "accounts"))
