"""The chat: one conversation with each participant, and a conversation contains its messages.

A conversation is `/App/chat/<participant>` (`exchange.participant_name`), a message in it `/App/chat/<participant>/<number>`,
numbered from 1 in the order they were created. That is the order in which they were said, but for those that were said before the App
had them (`KEPT`). A conversation that has such before or between others says in `order` how its messages follow each other: the first and
the last number of messages that do so by their numbers, `[first, last]`, and then those that follow these. `place_of` and `number_at` read it.
How many such messages there are is in `earlier`.

The program `send` of the chat sends a message and `read` reads messages; both are for every object. A message whose content names an object
in the field `ABOUT`, by its path, contains a link to that object, `about`, which the message itself creates. The path is one of this world, so
it is not sent out with the message. The other programs are steps of these and of what the App hands in, and only the object that needs a step
may call it.

External events for the chat: `MESSAGE`, a participant sent a message, whose fields are the content; and `SENT` or
`NOT_SENT` for a message that was sent out. The object of each is the message. The chat sends out `MESSAGE`. `KEPT`, which
no participant can bring about, has what was said before this world had it, `{"conversations": [{"participant": participant,
"messages": [...]}, ...]}`, each message with its fields as they were and the `event` it was created for; the object is the chat. `NAMED`,
which no participant can bring about either, says what the account that this App is of is called on a platform: the participant is that
account itself, and the content `{"name": name}`. `accounts` gives these. That is nothing that happened to another object, so nobody is told of it.
"""

from __future__ import annotations

from collections.abc import Iterable
from heapq import merge
from typing import Any

from harness_agent.app import exchange
from harness_agent.app.component import ANYONE, Component, having, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering

NAME = "chat"
MESSAGE = "message"
KEPT = "kept"
NAMED = "named"
ABOUT = "about"  # the field of a content with the path of an object, and the name of the link to it

# The states of a message, besides `SENT` and `NOT_SENT`.
RECEIVED = "received"
SENDING = "sending"

READ = 50  # messages at once, if the reader does not say
READ_AT_MOST = 100

# What the programs take that several have.
PARTICIPANT = {"participant": '{"platform": text, "account": text}'}
CONTENT = {"content": '{"text": text}, with "about": path if the message belongs to an object, such as a workspace of the Terminal: it then contains '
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


def _message(fields: dict[str, Any], chat: str, conversation: str) -> dict[str, Any]:
    links = {"point": (native("chat.message.point"), only(conversation))} if ABOUT in fields["content"] else {}
    return fields | having(read=(native("chat.message.read"), ANYONE), settle=(native("chat.message.settle"), only(chat)), **links)


# Programs of the chat.


@takes(PARTICIPANT | CONTENT)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message: `participant`, `content`, which is named fields with the `text`. Gives the path of the message."""
    name = _conversation_with(me, arguments["participant"])
    return me.call(name, "send", {"content": arguments["content"], "sender": {"object": me.caller()["path"]}})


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
    if value["kind"] == MESSAGE:
        path = me.call(_conversation_with(me, value["participant"]), "receive",
                       {"content": value["content"], "event": event_key(value)})
    elif value["kind"] in (SENT, NOT_SENT):
        path = me.path(value["object"])
        if path is None or not path.startswith(me.path() + "/"):
            raise ValueError(f"the chat contains no {value['object']!r}")
        me.call(path, "settle", {"state": value["kind"], "reason": (value["content"] or {}).get("reason")})
    elif value["kind"] == KEPT and value["participant"] is None:
        for one in value["content"]["conversations"]:
            me.call(_conversation_with(me, one["participant"]), "keep", {"messages": one["messages"]})
        path = me.path()
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the chat")
    return {"kind": value["kind"], "object": path}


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
    own, event = me.content(), arguments["event"]
    if name := created_for(own, event):
        return me.path(name)
    return _create_message(me, arguments["content"], own["participant"], RECEIVED, event)


def _send_message(me: Any, arguments: dict[str, Any]) -> str:
    path = _create_message(me, arguments["content"], arguments["sender"], SENDING)
    content = {name: value for name, value in arguments["content"].items() if name != ABOUT}
    me.send(exchanged(NAME, MESSAGE, participant=me.content()["participant"], content=content, object=path))
    return path


def _keep(me: Any, arguments: dict[str, Any]) -> None:
    """Create messages that were said before, as they were. Each has its place by its time, after what was said here at the same time."""
    own, container = me.content(), me.id("..")
    messages, before = sorted(arguments["messages"], key=_time), own["messages"]
    if not messages:
        return
    events, found = [], []
    for number, message in enumerate(messages, before + 1):
        if (event := message.pop("event", None)) is not None:
            events.append([event, str(number)])
        me.create(str(number), _message(message, container, me.id()))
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


def _create_message(me: Any, content: Any, sender: dict[str, str], state: str, event: str | None = None) -> str:
    if not isinstance(content, dict) or not isinstance(content.get("text"), str):
        raise ValueError("the content of a message is named fields, one of them its text")
    if ABOUT in content:
        content = content | {ABOUT: _whole_path(me, content[ABOUT])}
    own = me.content()
    number = own["messages"] + 1
    me.change(remembering(_with_one_more(own), event, str(number)))
    me.create(str(number), _message({"sender": sender, "content": content, "time": me.time(), "state": state}, me.id(".."), me.id()))
    _point(me, number, content)
    return me.path(str(number))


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
    return {name: value for name, value in me.content().items() if name in ("sender", "content", "time", "state", "reason")}


def _contain_link(me: Any, arguments: dict[str, Any]) -> None:
    """Contain a link to what the message is about."""
    me.create(ABOUT, {"link": arguments["id"]})


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    """What became of a message that was sent out. It stays, and is not sent again."""
    own = me.content()
    if own["state"] != SENDING:
        raise ValueError(f"the message is not being sent: it is {own['state']}")
    reason = arguments["reason"]
    me.change(own | {"state": arguments["state"]} | ({} if reason is None else {"reason": reason}))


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
})
