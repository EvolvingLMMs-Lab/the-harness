"""The chat: one conversation with each participant on this host, and a conversation contains its messages.

A conversation is `/App/chat/<participant>` (`exchange.participant_name`), a message in it `/App/chat/<participant>/<number>` (`conversations`). What is said by way of something
that a participant connected is in the object of that (`connected`), and not here.

The program `send` of the chat sends a message and `read` reads messages; both are for every object. Nothing is sent to the account that this App itself is of: that is no other
participant. A message whose content names an object
in the field `ABOUT`, by its path, contains a link to that object, `about`, which the message itself creates. The path is one of this world, so
it is not sent out with the message. Who may write here is decided by the chat itself (`admission`): at first it is everyone. The other programs are steps of these and
of what the App hands in, and only the object that needs a step may call it.

External events for the chat: `MESSAGE`, a participant sent a message, whose fields are the content; `SENT` or
`NOT_SENT` for a message that was sent out, with `{"message": fields}` if the platform says what else belongs to it now, such as what it is called
there; and `CHANGED`, a message became another where it was said. The object of each is the message. The chat sends out `MESSAGE`. `KEPT`, which
no participant can bring about, has what was said before this world had it, `{"conversations": [{"participant": participant,
"messages": [...]}, ...]}`, each message with its fields as they were and the `event` it was created for; the object is the chat. `NAMED`,
which no participant can bring about either, says what the account that this App is of is called on a platform: the participant is that
account itself, and the content `{"name": name}`. `accounts` gives these. That is nothing that happened to another object, so nobody is told of it.

`IN_BLOCKS`, which no participant can bring about, has messages of an earlier version be as they are now (`attachments.all_as_now`). What is given for an event has
the paths of the `attachments` that were created with it, if there are any.

In an earlier version conversations by way of a connected platform were here. One of these stays as it is, and goes on in the object of that connection: with `MOVED`, which no participant
can bring about, it contains a link to where that is, `NOW_IN`, and nothing is sent in it any more."""

from __future__ import annotations

from typing import Any

from harness_agent.app import admission, attachments, conversations
from harness_agent.app.admission import PEOPLE
from harness_agent.app.component import ANYONE, Component, having, mine, native, only, takes
from harness_agent.app.conversations import (ABOUT, CHANGED, CONTENT, EDITED, KEPT, MESSAGE, MESSAGES, REACTION, READABLE, RECEIVED, SENDING, WITHDRAWN,  # noqa: F401
                                             change_message, contained, number_at, place_of)
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name

NAME = "chat"
NAMED = "named"
MOVED = "moved"
NOW_IN = "now_in"  # the name of the link to where a conversation goes on

PARTICIPANT = {"participant": '{"platform": text, "account": text}'}


def _chat(app: str) -> dict[str, Any]:
    return {"accounts": {}} | admission.fields() | having(
        send=(native("chat.send"), ANYONE), read=(native("chat.read"), ANYONE), accounts=(native("chat.accounts"), ANYONE),
        receive=(native("chat.receive"), only(app)), **admission.programs(NAME, app))


def _conversation(participant: dict[str, str], chat: str) -> dict[str, Any]:
    return {"participant": participant, "messages": 0} | having(
        send=(native("chat.conversation.send"), only(chat)), read=(native("chat.conversation.read"), ANYONE),
        receive=(native("chat.conversation.receive"), only(chat)), keep=(native("chat.conversation.keep"), only(chat)))


def _message(me: Any, fields: dict[str, Any], given: list[dict[str, Any]]) -> dict[str, Any]:
    links = attachments.containing(given, only(me.id())) | (
        {"point": (native("chat.message.point"), only(me.id()))} if ABOUT in fields["content"] else {})
    return fields | having(read=(native("chat.message.read"), ANYONE), settle=(native("chat.message.settle"), only(me.id(mine(me, "..")))), **links)


# Programs of the chat.


@takes(PARTICIPANT | CONTENT)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message: `participant`, `content`. Gives the path of the message."""
    _another(me, arguments["participant"])
    name = _conversation_with(me, arguments["participant"])
    return me.call(mine(me, name), "send", {"content": attachments.embedded(me, arguments["content"]), "sender": {"object": me.caller()["path"]}})


@takes(PARTICIPANT, MESSAGES)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read messages of the conversation with a `participant`; the rest is as for `read_messages`."""
    asked = dict(arguments)
    name = participant_name(asked.pop("participant"))
    return {"messages": [], "before": None} if me.path(mine(me, name)) is None else me.call(mine(me, name), "read", asked)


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
        held = {"sender": value["participant"], "content": attachments.as_given(me, value["content"]), "event": event_key(value)}
        if (now := admission.judged(me.content(), PEOPLE, name := participant_name(value["participant"]))) != admission.IN:
            return _ask(me, name, held) if now == admission.ASKS else None
        path = _said(me, held)
        created = attachments.there(me, path)
    elif value["kind"] in (SENT, NOT_SENT):
        path, content = contained(me, value["object"]), value["content"] or {}
        me.call(path, "settle", {"state": value["kind"], "reason": content.get("reason"), "message": content.get("message")})
    elif value["kind"] == CHANGED:
        return change_message(me, value, participant_name(value["participant"]))
    elif value["kind"] == KEPT and value["participant"] is None:
        for one in value["content"]["conversations"]:
            created += me.call(mine(me, _conversation_with(me, one["participant"])), "keep", {"messages": one["messages"]})
        path = me.path()
    elif value["kind"] == MOVED and value["participant"] is None:
        me.call(contained(me, value["object"]), "receive", {"moved": value["content"]["to"]})
        return None
    else:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the chat")
    return attachments.happened(value["kind"], path, created)


def _ask(me: Any, name: str, held: dict[str, Any]) -> dict[str, Any] | None:
    who = held["sender"]
    path, new = admission.arrive(me, PEOPLE, name, {"participant": who, "title": who["account"]}, held)
    return {"kind": admission.ARRIVED, "object": path} if new else None


def _said(me: Any, held: dict[str, Any]) -> str:
    return me.call(mine(me, _conversation_with(me, held["sender"])), "receive", {"content": held["content"], "event": held["event"]})


def _becomes(me: Any, held: dict[str, Any]) -> str:
    return _said(me, held).rpartition("/")[0]


def _conversation_with(me: Any, participant: Any) -> str:
    """The name of the conversation with a participant, which is created if there is none."""
    name = participant_name(participant)
    if me.path(mine(me, name)) is None:
        elsewhere(me, participant)
        me.create(name, _conversation(participant, me.id()))
    return name


def _another(me: Any, participant: Any) -> None:
    """Refuse the account that this App itself is of."""
    name = participant_name(participant)
    if me.content().get("accounts", {}).get(participant["platform"], {}).get("account") == participant["account"]:
        raise ValueError(f"{name!r} is the account of this Agent itself: a message is for another participant")


def elsewhere(me: Any, one: dict[str, str]) -> None:
    """Refuse who or what is on a platform that a participant connected: that has an object of its own in the App."""
    if (path := me.path(mine(me, f"../{one['platform'].replace('%', '%25').replace('/', '%2F')}"))) is not None:
        raise ValueError(f"what is said there is in {path!r}")


# Programs of a conversation.


def _receive_message(me: Any, arguments: dict[str, Any]) -> str | None:
    if "moved" in arguments:
        return contain_where(me, arguments["moved"])
    own, event = me.content(), arguments["event"]
    if name := created_for(own, event):
        return me.path(mine(me, name))
    return conversations.create_message(me, _message, arguments["content"], own["participant"], RECEIVED, event)[0]


def contain_where(me: Any, id: str) -> None:
    """Contain a link to the object in which this goes on."""
    if me.path(mine(me, NOW_IN)) is None:
        me.create(NOW_IN, {"link": id})


def still_here(me: Any) -> None:
    """Refuse to send in what goes on in another object."""
    if (path := me.links().get(NOW_IN)) is not None:
        raise ValueError(f"nothing is sent in {me.path()!r} any more: it goes on in {path!r}")


def _send_message(me: Any, arguments: dict[str, Any]) -> str:
    still_here(me)
    path, content = conversations.create_message(me, _message, arguments["content"], arguments["sender"], SENDING)
    content = {name: value for name, value in content.items() if name != ABOUT}
    me.send(exchanged(NAME, MESSAGE, participant=me.content()["participant"], content=content, object=path))
    return path


def _keep(me: Any, arguments: dict[str, Any]) -> list[str]:
    return conversations.keep(me, _message, arguments["messages"])


_read_conversation = takes(optional=MESSAGES)(lambda me, arguments: conversations.read_messages(me, arguments))


CHAT = Component(NAME, _chat, "receive", {
    "chat.send": _send,
    "chat.read": _read,
    "chat.receive": _receive,
    "chat.accounts": _accounts,
    "chat.conversation.send": _send_message,
    "chat.conversation.read": _read_conversation,
    "chat.conversation.receive": _receive_message,
    "chat.conversation.keep": _keep,
    "chat.message.read": conversations.read_message,
    "chat.message.point": conversations.contain_link,
    "chat.message.settle": conversations.settle,
} | admission.natives(NAME, _becomes), open=("send", "read", "accounts", *admission.OPEN))
