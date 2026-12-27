"""The chat: the conversations with each participant on this host, and a conversation contains its messages.

A conversation is `/App/chat/<participant>` (`exchange.participant_name`), a message in it `/App/chat/<participant>/<number>` (`conversations`). What is said by way of something
that a participant connected is in the object of that (`connected`), and not here. When a world begins there is one with each participant on this host, with no message in it (`new_conversation`);
one with a participant who is here only later is created when something is first said in it.

A participant can branch from any message of a conversation with it: that begins one more, `/App/chat/<participant>:<key>`. It contains a link to that message, `BRANCHED_FROM`, and its own
messages. What was said up to there is not copied: it is still in the conversation in which it was said, whose program `read` gives it (`_read_branch`). So a branch can be branched from too. The message
itself is part of what was said before the branch, unless the participant sent it: then what the branch begins with is in its place. Nothing in the other conversation is changed, and both go on.
Within a branch `content["branched"]` says since when it is there, `time`, and whether that message is part of it, `with_it`.
An object of this world begins one in the same way, by `send` of the chat with that message as the `object`; for this world it is then who sent what the branch begins with.
CHOICES, REPLACEABLE: a branch is beside the conversation that it is from, and not in it; it begins with its first message, by one event, and is not there before; `send` of the chat without an
`object` sends in the one that is no branch.

The program `send` of the chat sends a message and `read` reads messages; both are for every object. A conversation has both too, and its `send` is for whoever may call that of the chat. Nothing is sent to the account that this App itself is of: that is no other
participant. A message whose content names an object
in the field `ABOUT`, by its path, contains a link to that object, `about`, which the message itself creates. The path is one of this world, so
it is not sent out with the message. Who may write here is decided by the chat itself (`admission`): at first it is everyone. The other programs are steps of these and
of what the App hands in, and only the object that needs a step may call it.

External events for the chat: `MESSAGE`, a participant sent a message, whose fields are the content; it is in the conversation that is the `object`, in a branch from the message that is the `object`, or
without one in the conversation that is no branch (`said_in`). `SENT` or
`NOT_SENT` for a message that was sent out, with `{"id": id}` if that is the `id` of the event with which it came to the participant, which both messages hold then, and with `{"message": fields}` if the platform says what else belongs to it now, such as what it is called
there; and `CHANGED`, a message became another where it was said. The object of these is the message. The chat sends out `MESSAGE`. `KEPT`, which
no participant can bring about, has what was said before this world had it, `{"conversations": [{"participant": participant,
"messages": [...]}, ...]}`, each message with its fields as they were and the `event` it was created for, and of a branch also `"branch"`, `{"name", "from_": the path of the message, "time", "with_it"}`;
the object is the chat. `NAMED`,
which no participant can bring about either, says what the account that this App is of is called on a platform: the participant is that
account itself, and the content `{"name": name}`. `accounts` gives these. That is nothing that happened to another object, so nobody is told of it.

`IN_BLOCKS`, which no participant can bring about, has messages of an earlier version be as they are now (`attachments.all_as_now`). What is given for an event has
the paths of the `attachments` that were created with it, if there are any.

In an earlier version conversations by way of a connected platform were here. One of these stays as it is, and goes on in the object of that connection: with `MOVED`, which no participant
can bring about, it contains a link to where that is, `NOW_IN`, and nothing is sent in it any more."""

from __future__ import annotations

import hashlib
from typing import Any

from harness_agent.app import admission, attachments, conversations
from harness_agent.app.admission import PEOPLE
from harness_agent.app.component import ANYONE, Component, having, mine, native, only, takes
from harness_agent.app.conversations import (ABOUT, CHANGED, CONTENT, EDITED, KEPT, MESSAGE, MESSAGES, REACTION, READ, READABLE, RECEIVED, SENDING, WITHDRAWN,  # noqa: F401
                                             change_message, contained, number_at, place_of)
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name

NAME = "chat"
NAMED = "named"
MOVED = "moved"
NOW_IN = "now_in"  # the name of the link to where a conversation goes on
BRANCHED_FROM = "branched_from"  # the name of the link to the message that a conversation branches from
_INSIDE = "inside"  # the program of the chat that is for what it contains
_RENEWED = "renewed"

PARTICIPANT = {"participant": '{"platform": text, "account": text}'}
SENT_TO = {"participant": PARTICIPANT["participant"] + "; it is sent in the conversation with that one which is no branch, if there is no `object`"}
OBJECT = {"object": "the path of a conversation with that one, to send in this, or of a message in one: this begins a branch from there"}


def _chat(app: str) -> dict[str, Any]:
    return {"accounts": {}} | admission.fields() | having(
        send=(native("chat.send"), ANYONE), read=(native("chat.read"), ANYONE), accounts=(native("chat.accounts"), ANYONE),
        receive=(native("chat.receive"), only(app)), **{_INSIDE: (native(f"chat.{_INSIDE}"), ANYONE)}, **admission.programs(NAME, app))


def _conversation(participant: dict[str, str], chat: str) -> dict[str, Any]:
    return {"participant": participant, "messages": 0} | having(
        send=(native("chat.conversation.send"), ANYONE), say=(native("chat.conversation.say"), only(chat)), read=(native("chat.conversation.read"), ANYONE),
        receive=(native("chat.conversation.receive"), only(chat)), keep=(native("chat.conversation.keep"), only(chat)))


def new_conversation(participant: dict[str, str], chat: str) -> tuple[str, dict[str, Any]]:
    """The name and the content of a conversation with a participant in which nothing was said, for the initial state. `chat` is the id of the chat."""
    return participant_name(participant), _conversation(participant, chat)


def _message(me: Any, fields: dict[str, Any], given: list[dict[str, Any]]) -> dict[str, Any]:
    links = attachments.containing(given, only(me.id())) | (
        {"point": (native("chat.message.point"), only(me.id()))} if ABOUT in fields["content"] else {})
    return fields | having(read=(native("chat.message.read"), ANYONE), settle=(native("chat.message.settle"), only(me.id(mine(me, "..")))), **links)


# Which conversation it is that something is said in.


def said_in(participant: dict[str, str], object: str | None, event: str) -> tuple[str, bool]:
    """The name of the conversation in which a participant says something about the `object` of the event `MESSAGE`, a path or None, and whether that begins a branch from this. `event` is what the
    event is remembered by, so one that comes again is in the same branch. A `ValueError` if it is no conversation with the participant, and no message in one."""
    name = participant_name(participant)
    if object is None:
        return name, False
    there, _, message = object.split("/", 3)[-1].partition("/")
    if there != name and not there.startswith(f"{name}:") or message and not message.isdecimal():
        raise ValueError(f"{object!r} is no conversation with {name!r}, and no message in one")
    return (f"{name}:{event[:12]}", True) if message else (there, False)


def goes_with(message: dict[str, Any], participant: dict[str, str]) -> bool:
    """Whether a message from which a branch of the conversation with a participant begins is a part of what was said before the branch."""
    return message["sender"] != participant


# Programs of the chat.


@takes(SENT_TO | CONTENT, OBJECT)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message: `participant`, `content`. With an `object`, a message in a conversation with that one, it begins a branch from there. Gives the path of the message."""
    participant = arguments["participant"]
    if unknown := set(arguments) - {"participant", "content", "object"}:
        raise ValueError(f"a message is not sent with {', '.join(sorted(unknown))}")
    _another(me, participant)
    if (object := arguments.get("object")) is None:
        name = _conversation_with(me, participant)
    else:
        object, execution = contained(me, object), me.execution()
        name, begins = said_in(participant, object, hashlib.blake2b(f"{execution['number']} {me.time()}".encode()).hexdigest())
        if begins:
            _branch(me, participant, name, object, me.time(), "object" not in me.call(object, "read")["sender"])
    return me.call(mine(me, name), "say", {"content": attachments.embedded(me, arguments["content"]), "sender": {"object": me.caller()["path"]}})


@takes(PARTICIPANT, MESSAGES)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read messages of the conversation with a `participant`; the rest is as for `read_messages`."""
    asked = dict(arguments)
    name = participant_name(asked.pop("participant"))
    return {"messages": [], "before": None} if me.path(mine(me, name)) is None else me.call(mine(me, name), "read", asked)


@takes({"participant": "only the objects that this one contains call this"})
def _inside(me: Any, arguments: dict[str, Any]) -> None:
    """What a conversation needs of the chat before something is sent in it."""
    if not me.caller()["path"].startswith(f"{me.path()}/"):
        raise ValueError(f"only what {me.path()!r} contains calls this")
    _another(me, arguments["participant"])


def _renewed(me: Any, _content: dict[str, Any]) -> None:
    """The conversations of a chat of an earlier version, too, get the programs that one has now."""
    for name in me.components():
        if ":" in name:
            me.call(mine(me, name), "receive", {_RENEWED: True})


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
        held = {"sender": value["participant"], "id": value.get("id"), "content": attachments.as_given(me, value["content"]), "event": event_key(value)} | (
            {} if value["object"] is None else {"object": contained(me, value["object"])})
        if (now := admission.judged(me.content(), PEOPLE, name := participant_name(value["participant"]))) != admission.IN:
            return _ask(me, name, held) if now == admission.ASKS else None
        path = _said(me, held)
        created = attachments.there(me, path)
    elif value["kind"] in (SENT, NOT_SENT):
        path, content = contained(me, value["object"]), value["content"] or {}
        me.call(path, "settle", {"state": value["kind"], "reason": content.get("reason"), "message": content.get("message"), "id": content.get("id")})
    elif value["kind"] == CHANGED:
        said_in(value["participant"], contained(me, value["object"]), "")  # a message of that one
        return change_message(me, value)
    elif value["kind"] == KEPT and value["participant"] is None:
        for one in value["content"]["conversations"]:
            name = _branch(me, one["participant"], **one["branch"]) if "branch" in one else _conversation_with(me, one["participant"])
            created += me.call(mine(me, name), "keep", {"messages": one["messages"]})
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
    object = held.get("object")
    name, begins = said_in(held["sender"], object, held["event"] or str(me.execution()["number"]))
    if object is None:
        _conversation_with(me, held["sender"])
    elif begins:
        _branch(me, held["sender"], name, object, me.time(), goes_with(me.call(object, "read"), held["sender"]))
    return me.call(mine(me, name), "receive", {"content": held["content"], "event": held["event"], "id": held.get("id")})


# CHOICE, REPLACEABLE: a branch has a name of its own as an object, and no title here; the frontends call it by its first message as long as nobody calls it something else.
def _branch(me: Any, participant: dict[str, str], name: str, from_: str, time: float, with_it: bool) -> str:
    """The name of a branch, which is created if there is none."""
    if me.path(mine(me, name)) is None:
        me.create(name, _conversation(participant, me.id()) | {"branched": {"time": time, "with_it": with_it}})
        me.call(mine(me, name), "receive", {BRANCHED_FROM: me.id(from_)})
    return name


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
    if BRANCHED_FROM in arguments:
        me.create(BRANCHED_FROM, {"link": arguments[BRANCHED_FROM]})
        return None
    if _RENEWED in arguments:
        own, now = me.content(), _conversation(me.content()["participant"], me.id(mine(me, "..")))
        return me.change(own | {field: own[field] | now[field] for field in ("programs", "permissions")})
    own, event = me.content(), arguments["event"]
    if name := created_for(own, event):
        return me.path(mine(me, name))
    return conversations.create_message(me, _message, arguments["content"], own["participant"], RECEIVED, event, id=arguments.get("id"))[0]


def contain_where(me: Any, id: str) -> None:
    """Contain a link to the object in which this goes on."""
    if me.path(mine(me, NOW_IN)) is None:
        me.create(NOW_IN, {"link": id})


def still_here(me: Any) -> None:
    """Refuse to send in what goes on in another object."""
    if (path := me.links().get(NOW_IN)) is not None:
        raise ValueError(f"nothing is sent in {me.path()!r} any more: it goes on in {path!r}")


@takes(CONTENT)
def _send_message(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message in this conversation: `content`. Gives its path."""
    chat = mine(me, "..")
    if set(arguments) != {"content"}:
        raise ValueError("what is sent here has a content, and nothing else")
    if not me.lets(chat, "send"):
        raise ValueError(f"{me.path(chat)!r} does not let {me.caller()['path']!r} call 'send'")
    me.call(chat, _INSIDE, {"participant": me.content()["participant"]})
    return _say(me, {"content": attachments.embedded(me, arguments["content"]), "sender": {"object": me.caller()["path"]}})


def _say(me: Any, arguments: dict[str, Any]) -> str:
    """The same as the chat asks for it, which gives the `sender`."""
    still_here(me)
    path, content = conversations.create_message(me, _message, arguments["content"], arguments["sender"], SENDING)
    content = {name: value for name, value in content.items() if name != ABOUT}
    me.send(exchanged(NAME, MESSAGE, participant=me.content()["participant"], content=content, object=path))
    return path


def _keep(me: Any, arguments: dict[str, Any]) -> list[str]:
    return conversations.keep(me, _message, arguments["messages"])


@takes(optional=MESSAGES | {"before": MESSAGES["before"] + "; or that `read` gave as `before`"})
def _read_conversation(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    return conversations.read_messages(me, arguments) if "branched" not in me.content() else _read_branch(me, arguments)


def _read_branch(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """As `read_messages`, of a branch: what was said in it, and then what was said before it began, as the conversation it is from gives that. Of each of the latter it is said which conversation it
    is `in`, where it has its `number`, and `before` in the result is its path."""
    begins, before = me.links()[BRANCHED_FROM], arguments.get("before")
    (there, _, number), branched = begins.rpartition("/"), me.content()["branched"]
    if isinstance(before, str) and (path := me.given_path(before)) is not None and path.rpartition("/")[0] == me.path():
        before = int(path.rpartition("/")[2])
    about, asked = {BRANCHED_FROM: {"message": begins} | branched}, {name: value for name, value in arguments.items() if name not in ("before", "limit")}
    found: list[dict[str, Any]] = []
    until, first = int(number), []
    if isinstance(before, str):
        until = _precedes(me, before, begins)
    else:
        page = conversations.read_messages(me, arguments | {"before": before})
        if page["before"] is not None:
            return about | page
        found = page["messages"]
        if branched["with_it"]:
            message = me.call(begins, "read")
            if asked.get("since") is not None and (message["time"] is None or message["time"] <= asked["since"]):
                return about | {"messages": found, "before": None}
            first = [{"number": until, "in": there} | {name: message[name] for name in READABLE if name in message}]
    room = arguments.get("limit", READ) - len(found)
    page = me.call(there, "read", asked | {"before": until, "limit": max(room - len(first), 1)})  # one at least, to know whether there are more
    earlier = [{"in": there} | one for one in page["messages"]] + first
    if len(earlier) > room:
        shown = earlier[len(earlier) - room:] + found
        return about | {"messages": shown, "before": _place(shown[0])}
    rest = page["before"]
    return about | {"messages": earlier + found, "before": f"{there}/{rest}" if type(rest) is int else rest}


def _place(message: dict[str, Any]) -> int | str:
    """What to give as `before` for what precedes a message that `read` of a branch gave."""
    return f"{message['in']}/{message['number']}" if "in" in message else message["number"]


def _precedes(me: Any, before: str, begins: str) -> int | str:
    """What to give the conversation that a branch is from as `before`, for the path of a message that is there or in one that this is from. A `ValueError` if it was said after the branch began."""
    path, there = me.given_path(before), begins.rpartition("/")[0]
    if path is None or not path.rpartition("/")[2].isdecimal():
        raise ValueError(f"there is no message {before!r}")
    if path.rpartition("/")[0] != there:
        return path
    (one, number), (last, until) = ((me.call(message, "read"), int(message.rpartition("/")[2])) for message in (path, begins))
    if (one["time"] or 0.0, number) > (last["time"] or 0.0, until):
        raise ValueError(f"{path!r} is no message that precedes this conversation")
    return number


CHAT = Component(NAME, _chat, "receive", {
    "chat.send": _send,
    "chat.read": _read,
    "chat.receive": _receive,
    "chat.accounts": _accounts,
    f"chat.{_INSIDE}": _inside,
    "chat.conversation.send": _send_message,
    "chat.conversation.say": _say,
    "chat.conversation.read": _read_conversation,
    "chat.conversation.receive": _receive_message,
    "chat.conversation.keep": _keep,
    "chat.message.read": conversations.read_message,
    "chat.message.point": conversations.contain_link,
    "chat.message.settle": conversations.settle,
} | admission.natives(NAME, _becomes), open=("send", "read", "accounts", *admission.OPEN), renewed=_renewed)
