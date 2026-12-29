"""The group chat: the groups of this host the agent is or was in or asked to join, and a group contains its messages. The groups of what a participant connected are in the
object of that (`connected`).

A group is known by its platform and what the platform calls it, `{"platform": text, "group": text}`. It is
`/App/group_chat/<group>` (`group_name`), a message in it `/App/group_chat/<group>/<number>`, numbered from 1 in the
order they were created. Whether the agent is in a group is a part of the content of the group, its `state`. The
programs `send`, `read`, `join` and `leave` of the group chat are for every object. What groups are heard is decided by the group chat itself (`admission`): at
first it is all that the agent is in. The other programs are steps of these and of what the App hands in, and only the object that needs a step may call it.

The group chat sends out `MESSAGE`, with the content `{"group": group, "message": fields}`, and `JOIN` and `LEAVE`, with
`{"group": group}`; `object` is the message or the group. External events for it:

- `MESSAGE` with the same content, which a participant sent in a group. A platform hands on only what is sent in the
  groups the agent is in, so the agent is in that one, whatever was known before.
- `EARLIER` with `{"group": group, "messages": [{"participant": participant, "id": id, "message": fields}, ...]}`: messages that
  were sent in a group the agent is in and could not be handed on when they were, the first of them first. Each is the
  same one as in a `MESSAGE` from this participant with this `id`.
- `SENT` or `NOT_SENT` for what was sent out. With `{"message": fields}` the platform says what else belongs to the
  message now that it is sent, such as what it is called there. A group that was to be joined is so with `SENT`, and
  one that was to be left is left with it; with `NOT_SENT` it is as it was before.
- `CHANGED` for a message, as in the chat (`harness_agent.app.chat`).
- `IN_BLOCKS` and `MOVED`, as in the chat.
- `JOINED` and `NOT_JOINED` with `{"group": group}`, and a `reason` if there is one: the agent is in the group now, or no
  longer, whoever brought that about.
- `KEPT`, which no participant can bring about, has messages of a group of an earlier world, each with its fields as they were and the `event` it
  was created for: `{"group": group, "state": state, "messages": [...]}`.

The object of `MESSAGE` is the message, of `EARLIER` the group, and of the others the message or the group.
"""

from __future__ import annotations

from typing import Any

from harness_agent.app import admission, attachments, conversations
from harness_agent.app.admission import GROUPS
from harness_agent.app.chat import MOVED, contain_where, elsewhere, still_here
from harness_agent.app.conversations import ABOUT, CHANGED, CONTENT, KEPT, MESSAGE, MESSAGES, RECEIVED, SENDING, change_message, contained
from harness_agent.app.component import ANYONE, Component, having, mine, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name
from harness_agent.world.parameters import A_TEXT, fields_of

NAME = "group_chat"
JOIN = "join"
LEAVE = "leave"

EARLIER = "earlier messages"
JOINED = "joined"
NOT_JOINED = "not joined"

# The states of a group, besides `JOINED` and `NOT_JOINED`. The agent is in a group until it has left it.
JOINING = "joining"
LEAVING = "leaving"
_IN = (JOINED, LEAVING)

GROUP = {"group": ('{"platform": text, "group": text}', fields_of(platform=A_TEXT, group=A_TEXT) | {"format": "group"})}  # what the programs take that is a group


def group_name(group: Any) -> str:
    """The name the object of a group has: `platform:group`, written as the name of a participant is."""
    if not isinstance(group, dict) or set(group) != {"platform", "group"}:
        raise ValueError(f"a group is a platform and what it calls the group, not {group!r}")
    return participant_name({"platform": group["platform"], "account": group["group"]})


def _group_chat(app: str) -> dict[str, Any]:
    return admission.fields() | having(send=(native("group_chat.send"), ANYONE), read=(native("group_chat.read"), ANYONE),
                  join=(native("group_chat.join"), ANYONE), leave=(native("group_chat.leave"), ANYONE),
                  receive=(native("group_chat.receive"), only(app)), **admission.programs(NAME, app))


def _group(group: dict[str, str], group_chat: str) -> dict[str, Any]:
    return {"group": group, "state": NOT_JOINED, "messages": 0} | having(
        send=(native("group_chat.group.send"), only(group_chat)), read=(native("group_chat.group.read"), ANYONE),
        join=(native("group_chat.group.join"), only(group_chat)), leave=(native("group_chat.group.leave"), only(group_chat)),
        receive=(native("group_chat.group.receive"), only(group_chat)), keep=(native("group_chat.group.keep"), only(group_chat)),
        settle=(native("group_chat.group.settle"), only(group_chat)))


def _message(me: Any, fields: dict[str, Any], given: list[dict[str, Any]]) -> dict[str, Any]:
    links = {"point": (native("chat.message.point"), only(me.id()))} if ABOUT in fields["content"] else {}
    return fields | having(**attachments.containing(given, only(me.id())), read=(native("group_chat.message.read"), ANYONE),
                           settle=(native("group_chat.message.settle"), only(me.id(mine(me, "..")))), **links)


# Programs of the group chat.


@takes(GROUP | CONTENT)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message in a `group`: `content`. Gives the path of the message."""
    return me.call(mine(me, _known(me, arguments["group"])), "send",
                   {"content": attachments.embedded(me, arguments["content"]), "sender": {"object": me.caller()["path"]}})


@takes(GROUP, MESSAGES)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read messages of a `group`, and the `state` of the group; the rest is as for `read_messages`."""
    asked = dict(arguments)
    name = group_name(asked.pop("group"))
    return {"state": NOT_JOINED, "messages": [], "before": None} if me.path(mine(me, name)) is None else me.call(mine(me, name), "read", asked)


@takes(GROUP)
def _join(me: Any, arguments: dict[str, Any]) -> str:
    """Join a `group`. Gives the path of the group."""
    name = _group_of(me, arguments["group"])
    me.call(mine(me, name), "join")
    return me.path(mine(me, name))


@takes(GROUP)
def _leave(me: Any, arguments: dict[str, Any]) -> str:
    """Leave a `group`. Gives the path of the group."""
    name = _known(me, arguments["group"])
    me.call(mine(me, name), "leave")
    return me.path(mine(me, name))


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought. Gives its kind and the message or the group."""
    kind, content, created = value["kind"], value["content"], []
    if kind == attachments.IN_BLOCKS:
        return attachments.all_as_now(me, value)
    if kind == MOVED and value["participant"] is None:
        me.call(contained(me, value["object"]), "receive", {"moved": content["to"]})
        return None
    if kind == MESSAGE:
        content = content | {"message": attachments.as_given(me, content["message"])}
    elif kind == EARLIER:
        content = content | {"messages": [one | {"message": attachments.as_given(me, one["message"])} for one in content["messages"]]}
    if kind in (MESSAGE, EARLIER) and (now := admission.judged(me.content(), GROUPS, group_name(content["group"]))) != admission.IN:
        _group_of(me, content["group"])
        held = content["messages"] if kind == EARLIER else [{"participant": value["participant"], "id": value.get("id"), "message": content["message"]}]
        asked = [_arrive(me, content["group"], one) for one in held] if now == admission.ASKS else []
        return next((one for one in asked if one is not None), None)
    if kind == MESSAGE:
        path = _said(me, content["group"], {"content": content["message"], "sender": value["participant"], "event": event_key(value)})
        created = attachments.there(me, path)
    elif kind == EARLIER:
        name = _group_of(me, content["group"])
        for one in content["messages"]:
            created += attachments.there(me, me.call(mine(me, name), "receive", {"content": one["message"], "sender": one["participant"], "event": event_key({"kind": MESSAGE} | one)}))
        path = me.path(mine(me, name))
    elif kind in (SENT, NOT_SENT):
        path = contained(me, value["object"])
        me.call(path, "settle", {"state": kind, "reason": (content or {}).get("reason"), "message": (content or {}).get("message")})
    elif kind == CHANGED:
        return change_message(me, value)
    elif kind in (JOINED, NOT_JOINED):
        path = mine(me, _group_of(me, content["group"]) if kind == JOINED else _known(me, content["group"]))
        me.call(path, "settle", {"state": kind, "reason": content.get("reason")})
    elif kind == KEPT and value["participant"] is None:
        name = _group_of(me, content["group"])
        created = me.call(mine(me, name), "keep", {"messages": content["messages"], "state": content["state"]})
        path = me.path(mine(me, name))
    else:
        raise ValueError(f"nothing of the kind {kind!r} happens to the group chat")
    return attachments.happened(kind, path, created)


def _said(me: Any, group: Any, held: dict[str, Any]) -> str:
    return me.call(mine(me, _group_of(me, group)), "receive", {name: held[name] for name in ("content", "sender", "event")})


def _arrive(me: Any, group: Any, one: dict[str, Any]) -> dict[str, Any] | None:
    held = {"sender": one["participant"], "content": one["message"], "event": event_key({"kind": MESSAGE} | one), "group": group}
    path, new = admission.arrive(me, GROUPS, group_name(group), {"group": group, "title": group["group"], "from": []}, held)
    return {"kind": admission.ARRIVED, "object": path} if new else None


def _becomes(me: Any, held: dict[str, Any]) -> str:
    return _said(me, held["group"], held).rpartition("/")[0]


def _group_of(me: Any, group: Any) -> str:
    """The name of the object of a group, which is created if there is none."""
    name = group_name(group)
    if me.path(mine(me, name)) is None:
        elsewhere(me, group)
        me.create(name, _group(group, me.id()))
    return name


def _known(me: Any, group: Any) -> str:
    """The name of a group that there is an object for."""
    name = group_name(group)
    if me.path(mine(me, name)) is None:
        raise ValueError(f"the group {name!r} is not joined")
    return name


# Programs of a group.


def _join_group(me: Any, _arguments: dict[str, Any]) -> None:
    _ask(me, NOT_JOINED, JOINING, JOIN)


def _leave_group(me: Any, _arguments: dict[str, Any]) -> None:
    _ask(me, JOINED, LEAVING, LEAVE)


def _ask(me: Any, before: str, state: str, kind: str) -> None:
    own = me.content()
    if own["state"] != before:
        raise ValueError(f"the group is {own['state']}")
    own.pop("reason", None)
    me.change(own | {"state": state, "asked": kind})
    me.send(exchanged(NAME, kind, content={"group": own["group"]}, object=me.path()))


def _settle_group(me: Any, arguments: dict[str, Any]) -> None:
    """Whether the agent is in the group now: what became of joining or leaving it, or what the platform says of its
    own accord."""
    own, reason = me.content(), arguments["reason"]
    settled = _settled(own, arguments["state"]) | ({} if reason is None else {"reason": reason})
    if settled != own:
        me.change(settled)


def _settled(own: dict[str, Any], kind: str) -> dict[str, Any]:
    """The content of a group after `SENT`, `NOT_SENT`, `JOINED` or `NOT_JOINED`. The latter two can come before what became
    of joining or leaving, so that is still awaited, as `asked`, after them."""
    own, state = dict(own), own["state"]
    if kind in (JOINED, NOT_JOINED):
        if (kind == JOINED) == (state in _IN):
            return own
        own.pop("reason", None)  # of what is over
        return own | {"state": kind}
    asked = own.pop("asked", None)
    if asked is None:
        raise ValueError(f"the group is neither being joined nor left: it is {state}")
    if kind == SENT:
        return own | {"state": JOINED if asked == JOIN else NOT_JOINED}
    return own | {"state": {JOINING: NOT_JOINED, LEAVING: JOINED}.get(state, state)}


def _receive_message(me: Any, arguments: dict[str, Any]) -> str | None:
    """A message that a participant sent, which came in because the agent is in the group. One that came before tells
    nothing of now."""
    if "moved" in arguments:
        return contain_where(me, arguments["moved"])
    participant_name(arguments["sender"])  # it is one
    own, event = me.content(), arguments["event"]
    if name := created_for(own, event):
        return me.path(mine(me, name))
    return conversations.create_message(me, _message, arguments["content"], arguments["sender"], RECEIVED, event, _settled(own, JOINED))[0]


def _keep(me: Any, arguments: dict[str, Any]) -> list[str]:
    """Create messages as they were in an earlier world. Gives the paths of their attachments. What was asked for there, to join or to leave, is not known to
    have been done."""
    created = conversations.keep(me, _message, arguments["messages"])
    me.change(me.content() | {"state": JOINED if arguments["state"] in _IN else NOT_JOINED})
    return created


def _send_message(me: Any, arguments: dict[str, Any]) -> str:
    still_here(me)
    own = me.content()
    if own["state"] != JOINED:
        raise ValueError(f"the group is {own['state']}")
    path, content = conversations.create_message(me, _message, arguments["content"], arguments["sender"], SENDING)
    content = {name: value for name, value in content.items() if name != ABOUT}
    me.send(exchanged(NAME, MESSAGE, content={"group": own["group"], "message": content}, object=path))
    return path


@takes(optional=MESSAGES)
def _read_group(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    own = me.content()
    return {name: own[name] for name in ("state", "reason") if name in own} | conversations.read_messages(me, arguments)


GROUP_CHAT = Component(NAME, _group_chat, "receive", {
    "group_chat.send": _send,
    "group_chat.read": _read,
    "group_chat.join": _join,
    "group_chat.leave": _leave,
    "group_chat.receive": _receive,
    "group_chat.group.send": _send_message,
    "group_chat.group.read": _read_group,
    "group_chat.group.join": _join_group,
    "group_chat.group.leave": _leave_group,
    "group_chat.group.receive": _receive_message,
    "group_chat.group.keep": _keep,
    "group_chat.group.settle": _settle_group,
    "group_chat.message.read": conversations.read_message,
    "group_chat.message.settle": conversations.settle,
} | admission.natives(NAME, _becomes), open=("send", "read", "join", "leave", *admission.OPEN))
