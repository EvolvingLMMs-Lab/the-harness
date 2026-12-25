"""The chat: one conversation with each participant, and a conversation contains its messages.

A conversation is `/App/chat/<participant>` (`exchange.participant_name`), a message in it `/App/chat/<participant>/<number>`,
numbered from 1 in the order they were created. The program `send` of the chat sends a message and `read` reads
messages; both are for every object. A message whose content names an object in the field `ABOUT`, by its path, contains a link to that
object, `about`, which the message itself creates. The path is one of this world, so it is not sent out with the message. The other programs are steps of these and of what the App hands in, and only
the object that needs a step may call it.

External events for the chat: `MESSAGE`, a participant sent a message, whose fields are the content; and `SENT` or
`NOT_SENT` for a message that was sent out. The object of each is the message. The chat sends out `MESSAGE`. `KEPT`, which
no participant can bring about, has the messages of a conversation of an earlier world, `{"participant": participant,
"messages": [...]}`, each with its fields as they were and the `event` it was created for; the object is the conversation. `NAMED`, which no participant can bring
about either, says what the account that this App is of is called on a platform: the participant is that account itself, and the content
`{"name": name}`. `accounts` gives these. That is nothing that happened to another object, so nobody is told of it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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
            "before": "only messages with a lower number than this",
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
        name = _conversation_with(me, value["content"]["participant"])
        me.call(name, "keep", {"messages": value["content"]["messages"]})
        path = me.path(name)
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the chat")
    return {"kind": value["kind"], "object": path}


def _conversation_with(me: Any, participant: Any) -> str:
    """The name of the conversation with a participant, which is created if there is none."""
    name = participant_name(participant)
    if me.path(name) is None:
        me.create(name, _conversation(participant, me.id()))
    return name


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
    first = me.content()["messages"] + 1
    _keep_messages(me, arguments["messages"], lambda message, chat: _message(message, chat, me.id()))
    for number, message in enumerate(arguments["messages"], first):
        _point(me, number, message["content"])


def _keep_messages(me: Any, messages: list[dict[str, Any]], made: Callable[[dict[str, Any], str], dict[str, Any]]) -> None:
    """Create messages after those there are, as they were in an earlier world. `made` gives the content of one."""
    own, container = me.content(), me.id("..")
    for message in messages:
        number = own["messages"] + 1
        own = remembering(own | {"messages": number}, message.pop("event", None), str(number))
        me.create(str(number), made(message, container))
    me.change(own)


def _create_message(me: Any, content: Any, sender: dict[str, str], state: str, event: str | None = None) -> str:
    if not isinstance(content, dict) or not isinstance(content.get("text"), str):
        raise ValueError("the content of a message is named fields, one of them its text")
    if ABOUT in content:
        content = content | {ABOUT: _whole_path(me, content[ABOUT])}
    own = me.content()
    number = own["messages"] + 1
    me.change(remembering(own | {"messages": number}, event, str(number)))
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
    those with a lower number than `before`. `before` in the result is what to give for those that precede, None if
    there are no more."""
    if unknown := set(arguments) - {"since", "before", "limit"}:
        raise ValueError(f"messages are not read by {', '.join(sorted(unknown))}")
    since, before, limit = arguments.get("since"), arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    if since is not None and type(since) not in (int, float):
        raise ValueError("since is a time")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a message")
    last = me.content()["messages"]
    found: list[dict[str, Any]] = []
    # From the last one back. The time of the world goes on, so what precedes a message is not later.
    for number in range(last if before is None else min(before - 1, last), 0, -1):
        message = me.call(str(number), "read")
        if since is not None and (message["time"] is None or message["time"] <= since):
            break
        if len(found) == limit:
            return {"messages": found[::-1], "before": number + 1}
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
