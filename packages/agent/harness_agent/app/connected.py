"""What participants connected: an object of the App for each connection, such as an account on a platform or a server of tools.

What is on the other side is changed by others too, so it is outside the world and no object. The object, `/App/<name>`, holds what the App got of it: which kinds of things
there are, what each can be asked to do, and what of them came here. The programs for all of that are the same for every connection. What differs is
the declaration, which whoever provides the connection gives (`DECLARED`):

- `things`: the kinds of things there are, by its own words, each with the kind it is `in`, None if that is the connection itself;
- `programs`: by the kind of a thing, "" for the connection itself and `MESSAGE` for a message, what can be done with it: by the name of each program the `verb` it has outside, the
  `effect`, what it is `about`, what it `takes` (`world.backends.takes`), with `gives` the kind of thing its result is if it is one of its own, and with `to` which argument names the
  account that something is said to;
- `messages`, if participants speak there: whether it can `send` and `reply`, what the name of a `private` conversation begins with, before the account, the `kind` of thing it is, with
  `any_case` that an account is the same however it is written in capitals, and with `hears` what is heard of a group as long as no participant says something else (`admission.ADDRESSED`);
- a `description`.

It can come again and be another: then programs that are new are such as they are at first, whatever participants decided on others.

A thing is an object that contains the ones in it, `/App/<name>/<thing>/<thing>`, and is there once something of it came. What comes says where it is: `in`, the things from the outermost
to the innermost, each `{"kind", "id": what it is called there, "name"}`. What a participant said is a message in the innermost one (`conversations`). Whatever else is told
of a thing is written in it, as one of its `news`.

Every object here has a program `read`, which gives what is in the world and asks nothing outside. A declared program writes down in its object that it was called, among its `acts`, and returns the
number at once. What came of it comes back as an event and is written there, or is one more object in this one. The programs `send` of the connection and of what is said in, and `reply` of a message, create a message.

The object decides whose messages come in (`admission`), and to whom one can be sent: to those that are admitted, and where everyone is, to those who wrote before. To write to
somebody else is the program `begin`; whoever is written to so is admitted. Nothing is sent to one that waits to be let in, that was refused, or that is not listed where only those come in who are.
With `each` in the `admission` every message waits until a participant allows it.

Participants decide on each program (`consent`): on those of the connection by their names, on those of all things of a kind as `<kind>/<program>`. CHOICE, REPLACEABLE: at first the Agent may call
all but `admit` and `read_request`; what a participant has it ask for first is asked for by `request` of the connection.

External events for it. Participants bring about `MESSAGE`, `CHANGED`, `SETTINGS`, and what is for the consent; nobody else than the App's own side of the connection brings about these:
`STATE`, with `{"state", "reason", "account"}`; `DECLARED`; `NEWS`; `JOINED` and `NOT_JOINED`; `SENT` and `NOT_SENT` for a message; `DONE` and `NOT_DONE` for what a program asked for; `KEPT`, what was
said before; and `WENT_ON`, that a conversation of the chat or the group chat of an earlier version goes on here. It sends out `CONNECT`, `DISCONNECT`, `SETTINGS`, `MESSAGE` and `ACT`.

CHOICE, REPLACEABLE: that a connection which is cut for a while changes nothing here; what is asked for meanwhile fails with the reason."""

from __future__ import annotations

import re
from typing import Any

from harness_agent.world import blocks
from harness_agent.app import admission, attachments, conversations
from harness_agent.app.admission import EVERYONE, GROUPS, LISTED, PEOPLE
from harness_agent.app.component import ANYONE, NOBODY, given_object, having, mine, native, only, takes
from harness_agent.app.consent import (AGENT, ANY_OBJECT, CONSENT, CONSENTING, CONSENTS, DECIDED, NO_OBJECT, PERMIT, REQUEST, THE_AGENT, Permissions, answer, as_permission, ask_for,
                                       closed, counts, permitting, receive_consent, requesting_any)
from harness_agent.app.conversations import ABOUT, CHANGED, CONTENT, KEPT, MESSAGE, MESSAGES, RECEIVED, SENDING, change_message, contained
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name
from harness_agent.world.backends import Native

NAME = "connected"  # what the programs are registered under

STATE = "state"
DECLARED = "declared"
NEWS = "news"
JOINED = "joined"
NOT_JOINED = "not joined"
DONE = "done"
NOT_DONE = "not done"
SETTINGS = "settings"
WENT_ON = "went on"
CONNECT = "connect"
DISCONNECT = "disconnect"
ACT = "act"

# The states of a connection.
CONNECTING = "connecting"
CONNECTED = "connected"
NOT_CONNECTED = "not connected"  # and `reason` says why
DISCONNECTED = "disconnected"  # by a participant, or whoever they let

WAITING = "waiting for consent"  # the state of a message, besides those there are in every conversation
ASKED = "asked"  # of an act, until it is `DONE` or `NOT_DONE`

ACTS = 50  # that are kept of one object; those that are not over stay
KEPT_NEWS = 50
SHOWN = 10  # of either in a list, and of the requests
LISTED_AT_ONCE = 50

# Which of these three may call a program at first; every other one the Agent.
AT_FIRST = {"read": ANY_OBJECT, "send": ANY_OBJECT, "begin": THE_AGENT, "admit": NO_OBJECT, "read_request": NO_OBJECT}
_INSIDE = "inside"  # the program of the connection that is for what it contains
FIELDS = ("what", "title", "settings", "connected_by", "time", "state", "since", "reason", "account")


def connection(name: str, app: str, agent: str | None, fields: dict[str, Any], people: str, groups: str) -> dict[str, Any]:
    """The content of a new one. `fields` are those of `FIELDS`, and whose consent counts, `CONSENTING`."""
    own = {"reason": None, "account": None, "declared": {}, "rules": {}, "requests": [], "last_request": 0, "acts": [], "last_act": 0, "news": [], "last_news": 0,
           } | admission.fields(people, groups) | fields | having(
        read=(native(f"{NAME}.read"), ANYONE), receive=(native(f"{NAME}.receive"), only(app)), **{
            _INSIDE: (native(f"{NAME}.{_INSIDE}"), ANYONE), PERMIT: (native(f"{NAME}.{PERMIT}"), closed(app)), REQUEST: (native(f"{NAME}.{REQUEST}"), ANYONE),
            CONSENT: (native(f"{NAME}.{CONSENT}"), closed(app))})
    own["admission"] |= {"each": False}
    return _laid(own, _of_connection(own, app, agent))


# What the declaration makes of the objects. All that concerns it is in the field `verbs` of each: by the names of its programs, what they are outside.


def _of_kind(own: dict[str, Any], kind: str, container: str, agent: str | None, taken: tuple[str, ...]) -> dict[str, Any]:
    """The programs for things of a kind. One that has the name of a program that every such object has here gets another."""
    found: dict[str, Any] = {"programs": {}, "permissions": {}, "parameters": {}, "verbs": {}}
    for name, one in ((own["declared"].get("programs") or {}).get(kind) or {}).items():
        name = f"{one['verb'].partition('.')[0]}_{name}" if name in taken else name
        found["programs"][name] = native(f"{NAME}.act")
        found["permissions"][name] = as_permission(own["rules"].get(f"{kind}/{name}" if kind else name, THE_AGENT), container, agent)
        found["parameters"][name] = one.get("takes") or {}
        found["verbs"][name] = {part: one[part] for part in ("verb", "gives", "to") if one.get(part)}
    return found


OF_CONNECTION = ("read", "receive", "send", "begin", "admit", "read_request", admission.ADMITTING, _INSIDE, PERMIT, REQUEST, CONSENT)
OF_THING = ("read", "receive", "say", "send")
OF_MESSAGE = ("read", "settle", "reply", "point", attachments.CONTAIN)


def _of_connection(own: dict[str, Any], app: str, agent: str | None) -> dict[str, Any]:
    found = _of_kind(own, "", app, agent, OF_CONNECTION)
    messages = own["declared"].get("messages") or {}
    speaks = [*(("send",) if messages.get("send") or messages.get("reply") else ()), *(("begin",) if messages.get("send") else ()), *(("admit", "read_request") if messages else ())]
    programs = {name: native(f"{NAME}.{name}") for name in speaks} | ({admission.ADMITTING: native(f"{NAME}.{admission.ADMITTING}")} if messages else {})
    return found | {"programs": found["programs"] | programs, "permissions": found["permissions"] | {
        name: closed(app) if name == admission.ADMITTING else as_permission(own["rules"].get(name, AT_FIRST[name]), app, agent) for name in programs},
        "verbs": found["verbs"] | {name: {} for name in programs}}


def _given(me: Any, own: dict[str, Any]) -> dict[str, Any]:
    """What the things of a connection are given to be as it says now."""
    top, agent, declared = me.id(), me.id(AGENT), own["declared"]
    return {"top": top, "messages": declared.get("messages") or {}, "kinds": {
        kind: _of_kind(own, kind, top, agent, OF_MESSAGE if kind == MESSAGE else OF_THING) for kind in {MESSAGE, *(declared.get("things") or {}), *(declared.get("programs") or {})} - {""}}}


def _laid(own: dict[str, Any], laid: dict[str, Any] | None) -> dict[str, Any]:
    """The content of an object with these programs, in place of those that an earlier declaration gave it."""
    laid, before = laid or {"programs": {}, "permissions": {}, "parameters": {}, "verbs": {}}, own.get("verbs", {})
    return own | {field: {name: one for name, one in own.get(field, {}).items() if name not in before} | laid[field] for field in ("programs", "permissions", "parameters")} | {"verbs": laid["verbs"]}


class _Rules(Permissions):
    """What participants decide is in `rules` of the connection, and the permissions of all that it is about follow it."""

    def __init__(self) -> None:
        super().__init__(())

    def open(self, own: dict[str, Any]) -> list[str]:
        kinds = own["declared"].get("programs") or {}
        return ["read", *(name for name in own["verbs"] if name != admission.ADMITTING), *(
            f"{kind}/{name}" for kind in kinds if kind for name in _of_kind(own, kind, "", None, OF_MESSAGE if kind == MESSAGE else OF_THING)["programs"])]

    def who(self, me: Any, own: dict[str, Any], program: str) -> str:
        return own["rules"].get(program, AT_FIRST.get(program, THE_AGENT))

    def let(self, me: Any, own: dict[str, Any], decided: dict[str, str]) -> dict[str, Any]:
        own = own | {"rules": own["rules"] | decided}
        own = _laid(own, _of_connection(own, me.id(mine(me, "..")), me.id(AGENT)))
        if "read" in decided:
            own["permissions"] = own["permissions"] | {"read": as_permission(decided["read"], me.id(mine(me, "..")), me.id(AGENT))}
        if any("/" in program for program in decided):
            _tell_things(me, own)
        return own


RULES = _Rules()


def _tell_things(me: Any, own: dict[str, Any]) -> None:
    given = _given(me, own)
    for name in _things(me):
        me.call(mine(me, name), "receive", {"laid": given})


def _things(me: Any) -> list[str]:
    """The names of the things in an object: a message, an attachment and a request have no `:` in theirs."""
    return [name for name in me.components() if ":" in name]


# Acts: what a program asked for outside, in the content of its object.


def _asked(me: Any, own: dict[str, Any], one: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """The content of an object with one more, and the number of that."""
    number, acts = own.get("last_act", 0) + 1, own.get("acts", [])
    over = [one["number"] for one in acts if one["state"] != ASKED][:max(0, len(acts) + 1 - ACTS)]
    return own | {"last_act": number, "acts": [*(one for one in acts if one["number"] not in over), {"number": number} | one | {"time": me.time(), "state": ASKED}]}, number


def _became(me: Any, own: dict[str, Any], given: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The content of an object after it is known what came of one, and the thing that the result is, if it is one."""
    one = next((one for one in own.get("acts", []) if one["number"] == given.get("number")), None)
    if one is None or one["state"] != ASKED:
        raise ValueError(f"{me.path()!r} did not ask for {given.get('number')!r}, or knows what came of it")
    done, thing = given["kind"] == DONE, None
    more: dict[str, Any] = {"state": given["kind"]} | ({"result": given.get("result")} if done else {"reason": given.get("reason")})
    if done and (gives := own["verbs"].get(one["program"], {}).get("gives")):
        thing = {"kind": gives, "id": f"{gives}:{one['number']}", "name": str(given.get("name") or one["program"]), "result": given.get("result")}
        more["result"] = {"object": f"{me.path()}/{thing_name(thing)}"}
    return own | {"acts": [one | more if one["number"] == given["number"] else one for one in own["acts"]]}, thing


def _act(me: Any, arguments: dict[str, Any]) -> int:
    """A declared program. Gives the number by which `read` of the same object tells what came of it."""
    program, own = me.execution()["program"], me.content()
    verb, takes_ = own["verbs"][program], own["parameters"].get(program, {})
    _check(program, takes_, arguments)
    top = "/".join(me.path().split("/")[:3])
    if me.path() == top:
        if own["state"] != CONNECTED:
            raise ValueError(_not_there(me, own))
        if "to" in verb:
            own = _spoken_to(me, own, PEOPLE, participant_name(_somebody(me, own, arguments[verb["to"]])), False,
                             me.caller()["id"] == me.id() or me.lets(me.path(), "begin"))
    else:
        me.call(top, _INSIDE, {"what": ACT})
    own, number = _asked(me, own, {"program": program, "arguments": arguments, "by": me.caller()})
    me.change(own)
    me.send(exchanged(top.rpartition("/")[2], ACT, object=me.path(), content={"number": number, "verb": verb["verb"], "object": _called(own), "arguments": arguments}))
    return number


def _somebody(me: Any, own: dict[str, Any], account: Any) -> dict[str, str]:
    """The participant that an account is there."""
    if not isinstance(account, str) or not account.strip():
        raise ValueError(f"no account is called {account!r}")
    any_case = (own["declared"].get("messages") or {}).get("any_case")
    return {"platform": me.path().rpartition("/")[2], "account": account.strip().lower() if any_case else account.strip()}


def _check(program: str, said: dict[str, Any], arguments: dict[str, Any]) -> None:
    if unknown := set(arguments) - set(said):
        raise ValueError(f"{program!r} takes {', '.join(said) or 'nothing'}, not {', '.join(sorted(unknown))}")
    if missing := [name for name, one in said.items() if one["required"] and name not in arguments]:
        raise ValueError(f"{program!r} needs {', '.join(missing)}")


def _called(own: dict[str, Any]) -> str | None:
    """What the thing or the message with this content is called outside."""
    if "content" not in own:
        return own.get("id")
    return message_called(own["content"])


def message_called(content: dict[str, Any]) -> str | None:
    entry = content.get("entry") if isinstance(content.get("entry"), dict) else {}
    data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
    return content.get("id") or data.get("message")


def _not_there(me: Any, own: dict[str, Any]) -> str:
    return f"{me.path()!r} is {own['state']}" + (f": {own['reason']}" if own.get("reason") else "")


# Things.


def thing_name(thing: dict[str, Any]) -> str:
    """The name of the object of a thing: what it is called there, after its kind if that says no more than a number or a word."""
    if not all(isinstance(thing.get(field), str) and thing[field] for field in ("kind", "id")):
        raise ValueError(f"a thing has a kind and is called something, not {thing!r}")
    name = re.sub("[%/]", lambda found: f"%{ord(found[0]):02X}", thing["id"])
    return name if ":" in name else f"{thing['kind']}:{name}"


def _thing(thing: dict[str, Any], given: dict[str, Any], container: str, more: dict[str, Any]) -> dict[str, Any]:
    speaks = given["messages"].get("send") or given["messages"].get("reply")
    who = NOBODY | {given["top"]: True, container: True}
    return _laid({"kind": thing["kind"], "id": thing["id"], "name": str(thing.get("name") or thing["id"]), "messages": 0} | more | having(
        read=(native(f"{NAME}.thing.read"), ANYONE), receive=(native(f"{NAME}.thing.receive"), who), say=(native(f"{NAME}.thing.say"), only(given["top"])),
        **({"send": (native(f"{NAME}.thing.send"), ANYONE)} if speaks and "whose" in more else {})), given["kinds"].get(thing["kind"]))


def _made(given: dict[str, Any]) -> conversations.Made:
    def made(me: Any, fields: dict[str, Any], files: list[dict[str, Any]]) -> dict[str, Any]:
        links = attachments.containing(files, only(me.id())) | ({"point": (native(f"{NAME}.message.point"), only(me.id()))} if ABOUT in fields["content"] else {})
        reply = {"reply": (native(f"{NAME}.message.reply"), ANYONE)} if given["messages"].get("reply") else {}
        return _laid(fields | having(read=(native(f"{NAME}.message.read"), ANYONE), settle=(native(f"{NAME}.message.settle"), NOBODY | {given["top"]: True, me.id(): True}),
                                     **reply, **links), given["kinds"].get(MESSAGE))
    return made


def _ensured(me: Any, thing: dict[str, Any], given: dict[str, Any], more: dict[str, Any] | None = None) -> str:
    """The name of the object of a thing in this one, which is created if there is none. It has the name that the thing has now."""
    name = thing_name(thing)
    if me.path(mine(me, name)) is None:
        me.create(name, _thing(thing, given, me.id(), more or {}))
    return name


def _receive_in_thing(me: Any, arguments: dict[str, Any]) -> Any:
    """What the connection hands on: to a thing `in` this one, or for this one. Gives what it became, or the path of the message."""
    if "laid" in arguments:
        given = arguments["laid"]
        me.change(_laid(me.content(), given["kinds"].get(me.content()["kind"])))
        for name in me.components():
            if ":" in name:
                me.call(mine(me, name), "receive", arguments)
            elif name.isdecimal():
                me.call(mine(me, name), "settle", {"laid": given["kinds"].get(MESSAGE)})
        return None
    given, more = arguments.get("given"), arguments.get("more") or {}
    if layers := arguments.get("in"):
        name = _ensured(me, layers[0], given, more if len(layers) == 1 else None)
        return me.call(mine(me, name), "receive", arguments | {"in": layers[1:]})
    own = me.content()
    if (called := arguments.get("name")) and called != own["name"]:
        me.change(own := own | {"name": called})
    if "go" in arguments:
        return _go(me, own, arguments["go"], arguments["yes"])
    if "said" in arguments:
        _bring(me, given)
        held = arguments["said"]
        if not own.get("wrote"):
            me.change(me.content() | {"wrote": True})
        if name := created_for(me.content(), held["event"]):
            return me.path(mine(me, name))
        return conversations.create_message(me, _made(given), held["content"], held["sender"], RECEIVED, held["event"])[0]
    if "kept" in arguments:
        created = conversations.keep(me, _made(given), arguments["kept"])
        me.change(me.content() | arguments.get("fields", {}))
        return created
    if "news" in arguments:
        own, number = _told(me, own, arguments["news"])
        me.change(own)
        return number
    if "became" in arguments:
        return _write_became(me, own, arguments["became"], given)
    if "state" in arguments:
        if own.get("state") == arguments["state"]:
            return None
        me.change(own | {"state": arguments["state"]})
        return True
    if "before" in arguments:
        me.change(own | {"before": arguments["before"]})
    return me.path()


def _write_became(me: Any, own: dict[str, Any], became: dict[str, Any], given: dict[str, Any]) -> dict[str, Any]:
    own, thing = _became(me, own, became)
    me.change(own)
    if thing is None:
        return {"object": me.path(), "read": {"act": became["number"]}}
    return {"object": mine(me, _ensured(me, thing, given, {"result": thing["result"]}))}


def _told(me: Any, own: dict[str, Any], news: dict[str, Any]) -> tuple[dict[str, Any], int | None]:
    """The content of an object with one more thing that was told of it, and the number; None if the platform told it before."""
    if news.get("id") is not None and any(one.get("id") == news["id"] for one in own.get("news", [])):
        return own, None
    number = own.get("last_news", 0) + 1
    return own | {"last_news": number, "news": [*own.get("news", []), {"number": number, "time": me.time()} | news][-KEPT_NEWS:]}, number


def _bring(me: Any, given: dict[str, Any]) -> None:
    """Create here what was said in this conversation as long as it was in the chat or the group chat, if it was and that is not done yet. That one stays as it is. As long as one of its
    messages is being sent this waits for the next message: what becomes of that one is told there."""
    if (path := (own := me.content()).get("before")) is None:
        return
    messages, before = [], {}
    while me.path(path) is not None and before is not None:
        page = me.call(path, "read", {"limit": conversations.READ_AT_MOST} | before)
        messages, before = page["messages"] + messages, None if page["before"] is None else {"before": page["before"]}
    if any(message["state"] == SENDING for message in messages):
        return
    me.change({name: value for name, value in own.items() if name != "before"} | {"was": path})
    conversations.keep(me, _made(given), [_as_received(message) for message in messages])


def _as_received(message: dict[str, Any]) -> dict[str, Any]:
    """A message as it was given to read, as `conversations.keep` takes it, with the event it was created for, by which the platform can repeat it."""
    fields = {name: value for name, value in message.items() if name in conversations.READABLE}
    if fields["state"] != RECEIVED or not isinstance(id := message_called(fields["content"]), str):
        return fields
    return fields | {"event": event_key({"kind": MESSAGE, "participant": fields["sender"], "id": id})}


READ_HERE = MESSAGES | {"news": "the number of one of its news, to read all of it", "act": "the number that a program of this object gave, to read what came of it"}


def _one_of(me: Any, own: dict[str, Any], arguments: dict[str, Any], *fields: str) -> Any:
    """What `read` gives of one of the numbered things in a content, None if it is not asked for one."""
    for field, what in (("news", "news"), ("act", "acts"), ("request", "requests")):
        if field in arguments:
            if set(arguments) != {field} or field not in fields:
                raise ValueError(f"with {field!r} nothing else is read")
            if (one := next((one for one in own.get(what, []) if one["number"] == arguments[field]), None)) is None:
                raise ValueError(f"{me.path()!r} has no {field} {arguments[field]!r}, or no longer")
            return one
    return None


def _last(own: dict[str, Any]) -> dict[str, Any]:
    """The last news and acts, in short."""
    news = [{name: value for name, value in one.items() if name != "data"} for one in own.get("news", [])[-SHOWN:]]
    acts = [{name: one[name] for name in ("number", "program", "arguments", "time", "state", "reason") if name in one} for one in own.get("acts", [])[-SHOWN:]]
    return ({"news": news} if news else {}) | ({"acts": acts} if acts else {})


def _contains(me: Any, before: Any = None) -> dict[str, Any]:
    """The things in an object, those that were created last."""
    names = _things(me)
    if before is not None:
        names = names[:names.index(before)] if before in names else []
    shown = names[-LISTED_AT_ONCE:]
    return {"contains": [mine(me, name) for name in shown]} | ({"before": shown[0]} if len(names) > len(shown) else {}) if names else {}


@takes(optional=READ_HERE)
def _read_thing(me: Any, arguments: dict[str, Any]) -> Any:
    """What there is of a thing here: what it is, the last of what was said, of its news and of what was asked for, and the things in it."""
    own = me.content()
    if (one := _one_of(me, own, arguments, "news", "act")) is not None:
        return one
    found = {name: own[name] for name in ("kind", "id", "name", "state", "participant", "result") if name in own}
    said = conversations.read_messages(me, arguments) if own["messages"] or "whose" in own or arguments else {}
    if own.get("before") is not None and not own["messages"]:
        found["before"] = own["before"]
    return found | said | _last(own) | _contains(me)


REPLY_TO = {"reply_to": "the path of a message in this object that it answers"}


def _trusted(me: Any) -> bool:
    """Whether what calls this is the connection or something it contains."""
    top, caller = "/".join(me.path().split("/")[:3]), me.caller()
    return caller is not None and f"{caller['path']}/".startswith(f"{top}/")


@takes(CONTENT, REPLY_TO)
def _send_in_thing(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message here. Gives its path."""
    known, top = {"content", "reply_to"}, "/".join(me.path().split("/")[:3])
    if _trusted(me):
        by, begins, content = arguments["by"], arguments["begins"], arguments["content"]
    else:
        if unknown := set(arguments) - known:
            raise ValueError(f"not among {', '.join(sorted(known))}: {', '.join(sorted(unknown))}")
        if not me.lets(top, "send"):
            raise ValueError(f"{top!r} does not let {me.caller()['path']!r} call 'send'")
        by, begins, content = me.caller(), me.lets(top, "begin"), attachments.embedded(me, arguments["content"])
    own, to = me.content(), arguments.get("reply_to")
    if to is not None:
        to = contained(me, to)
        if not to.rpartition("/")[2].isdecimal():
            raise ValueError(f"{to!r} is no message")
    door = me.call(top, _INSIDE, {"what": MESSAGE, "whose": own["whose"], "wrote": bool(own.get("wrote") or own.get("before")), "begins": begins})
    _bring(me, door["given"])
    path, content = conversations.create_message(me, _made(door["given"]), blocks.content_of(content) | ({} if to is None else {"reply_to": to}), {"object": by["path"]}, door["state"])
    if door["state"] == WAITING:
        me.call(top, _INSIDE, {"what": WAITING, "message": path, "text": blocks.text_of(content), "by": by})
    else:
        _go(me, me.content(), path.rpartition("/")[2], True)
    return path


def _go(me: Any, own: dict[str, Any], message: str, yes: bool) -> str:
    """A message is sent out, now that it may be; or it is not, as a participant refused it. Gives its path."""
    me.call(mine(me, message), "settle", {"yes": yes})
    if yes:
        content = {name: value for name, value in me.call(mine(me, message), "read")["content"].items() if name != ABOUT}
        to, last = content.pop("reply_to", None), None
        if to is None:  # some platforms only have an answer to a message
            before = range(own["messages"], max(0, own["messages"] - conversations.READ), -1)
            last = next((called for number in before if (one := me.call(mine(me, str(number)), "read"))["state"] == RECEIVED and (called := message_called(one["content"]))), None)
        me.send(exchanged(me.path().split("/")[2], MESSAGE, object=mine(me, message), content={
            "to": own["id"], "message": content, "reply_to": None if to is None else message_called(me.call(to, "read")["content"]), "last": last}))
    return mine(me, message)


def _say(me: Any, arguments: dict[str, Any]) -> str:
    """As the connection asks for it: `send` of a thing that has none for others, or not yet."""
    return _send_in_thing(me, arguments)


# Messages.


@takes(optional={"act": READ_HERE["act"]})
def _read_message(me: Any, arguments: dict[str, Any]) -> Any:
    own = me.content()
    if (one := _one_of(me, own, arguments, "act")) is not None:
        return one
    if arguments:
        raise ValueError(f"not among act: {', '.join(sorted(arguments))}")
    return conversations.read_message(me, {}) | _last(own)


@takes(CONTENT)
def _reply(me: Any, arguments: dict[str, Any]) -> str:
    """Answer a message, where it was said. Gives the path of the new message."""
    top = "/".join(me.path().split("/")[:3])
    if set(arguments) != {"content"}:
        raise ValueError("an answer has a content")
    if not me.lets(top, "send"):
        raise ValueError(f"{top!r} does not let {me.caller()['path']!r} call 'send'")
    return me.call(mine(me, ".."), "send", {"content": attachments.embedded(me, arguments["content"]), "reply_to": me.path(), "by": me.caller(), "begins": me.lets(top, "begin")})


def _settle(me: Any, arguments: dict[str, Any]) -> Any:
    """What becomes of a message; with `yes` whether one that waits is sent out."""
    if "laid" in arguments:
        return me.change(_laid(me.content(), arguments["laid"]))
    own = me.content()
    if "became" in arguments:
        return _write_became(me, own, arguments["became"], arguments["given"])
    if "yes" in arguments:
        if own["state"] == WAITING:
            me.change(own | ({"state": SENDING} if arguments["yes"] else {"state": NOT_SENT, "reason": "a participant refused it"}))
        return None
    return conversations.settle(me, arguments)


# The connection.


def _spoken_to(me: Any, own: dict[str, Any], what: str, name: str, wrote: bool, begins: bool) -> dict[str, Any]:
    """Whether something can be said to somebody, or in a group. Raises why not. Gives the content of the connection: whoever is written to first is admitted."""
    if admission.listed(own, what, name) is not None:
        return own
    why = "a participant refused it" if admission.is_refused(own, what, name) else "whether it is let in waits for a participant" if admission.waiting(own, what, name) else None
    if why is None and wrote and admission.way(own, what) == EVERYONE:
        return own
    if why is None and (what == GROUPS or admission.way(own, what) == LISTED):
        why = "it is not listed" if admission.way(own, what) != EVERYONE else None
        if why is None:
            return own
    if why is not None:
        raise ValueError(f"nothing is sent to {name!r} by {me.path()!r}: {why}")
    if not begins:
        raise ValueError(f"nothing was said by {name!r} yet, and {me.path()!r} does not let the caller call 'begin'; it can be asked for by 'request'")
    return admission.with_admitted(own, what, name, {"time": me.time(), "by": {"object": me.path()}})


@takes({"what": "only the objects that this one contains call this", "whose": "as they do", "wrote": "as they do", "begins": "as they do", "message": "as they do", "text": "as they do",
        "by": "as they do"})
def _inside(me: Any, arguments: dict[str, Any]) -> Any:
    """What the objects in a connection need of it: whether something goes out now (`ACT`), whether something can be said (`MESSAGE`), and that a message waits (`WAITING`)."""
    if not me.caller()["path"].startswith(f"{me.path()}/"):
        raise ValueError(f"only what {me.path()!r} contains calls this")
    own, what = me.content(), arguments["what"]
    if what == WAITING:
        there, _, message = arguments["message"].rpartition("/")
        return ask_for(me, own, program="send", arguments={"text": arguments["text"]}, object=there, where=None, by=arguments["by"],
                       calls=[there, "receive", {"go": message, "yes": True}], refused=[there, "receive", {"go": message, "yes": False}])
    if own["state"] != CONNECTED:
        raise ValueError(_not_there(me, own))
    if what == MESSAGE:
        [(who, name)] = arguments["whose"].items()
        new = _spoken_to(me, own, who, name, arguments["wrote"], arguments["begins"])
        if new != own:
            me.change(own := new)
        return {"state": WAITING if own["admission"].get("each") else SENDING, "given": _given(me, own)}
    return None


# Two fields, as there are accounts with a `/` in what they are called.
TO = {"to": "the path of what is in this object and is spoken in; this or `account`",
      "account": "what the platform calls the account of somebody; this or `to`"}


def _where_to(me: Any, own: dict[str, Any], arguments: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """The path of the conversation that `to` names, or of the one with an `account`, and what that one would be if there is none."""
    if ("to" in arguments) == ("account" in arguments):
        raise ValueError("it is said either `to` what is in this object, by its path, or to an `account`")
    if "to" in arguments:
        return contained(me, given_object(me, arguments["to"])), None
    messages, account = own["declared"].get("messages") or {}, _somebody(me, own, arguments["account"])["account"]
    thing = {"kind": messages.get("kind") or "chat", "id": f"{messages.get('private') or 'private:'}{account}", "name": account}
    return me.path(mine(me, thing_name(thing))), thing


@takes(CONTENT, TO)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one message to somebody who wrote here before or is admitted, or in a group. Gives the path of the message."""
    _check("send", _send.parameters, arguments)
    return _sent(me, arguments, False)


@takes(CONTENT, TO)
def _begin(me: Any, arguments: dict[str, Any]) -> str:
    """The same, also for somebody who never wrote."""
    _check("begin", _begin.parameters, arguments)
    return _sent(me, arguments, True)


def _sent(me: Any, arguments: dict[str, Any], begins: bool) -> str:
    own, by = me.content(), me.caller()
    if by["id"] == me.id():  # it was allowed for one that asked
        by = next((one["by"] for one in own["requests"] if one["arguments"] == arguments and one["program"] in ("send", "begin")), by)
        begins = True
    content, begins = attachments.embedded(me, arguments["content"]), begins or me.lets(me.path(), "begin")
    path, thing = _where_to(me, own, arguments)
    if path is None:
        who = _somebody(me, own, arguments["account"])
        path = mine(me, _ensured(me, thing, _given(me, own), {"whose": {PEOPLE: participant_name(who)}, "participant": who}))
    return me.call(path, "say", {"content": content, "by": by, "begins": begins})


def _check_request(me: Any, own: dict[str, Any], program: Any, arguments: dict[str, Any], path: str) -> str:
    """A program of this object, or of one that it contains, as participants decide on it."""
    if path != me.path():
        kind = MESSAGE if path.rpartition("/")[2].isdecimal() else me.call(path, "read", {"limit": 1}).get("kind")
        key = f"{kind}/{program}"
    else:
        key = program
    if key not in RULES.open(own) or key == "read":
        raise ValueError(f"{path!r} has no program {program!r} that is requested")
    said = me.programs(path, parameters=True).get(program)
    _check(program, said or {}, arguments)
    return key


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought. Gives what happened."""
    kind, content, own = value["kind"], value["content"] or {}, me.content()
    if kind in CONSENTS or kind == DECIDED:
        if kind == DECIDED and value["participant"] is not None:
            raise ValueError(f"no participant brings about what is {kind!r}")
        return receive_consent(me, value)
    if kind == CHANGED:
        return change_message(me, value)
    if kind == MESSAGE:
        return _come(me, own, value)
    if kind == SETTINGS:
        return _settings(me, own, value)
    if value["participant"] is not None:
        raise ValueError(f"no participant brings about what is {kind!r}")
    if kind == STATE:
        return _state(me, own, content)
    if kind in (CONNECT, DISCONNECT):
        return _asked_of(me, own, kind, content)
    if kind == DECLARED:
        if own["declared"] == content:
            return None
        own = own | {"declared": content}
        me.change(own := _laid(own, _of_connection(own, me.id(mine(me, "..")), me.id(AGENT))))
        _tell_things(me, own)
        return None
    if kind in (SENT, NOT_SENT) and value["object"] == me.path() and "number" not in content:  # it could not be begun to connect
        return _state(me, own, {"state": NOT_CONNECTED, "reason": content.get("reason")}) if kind == NOT_SENT and own["state"] == CONNECTING else None
    if kind in (SENT, NOT_SENT) and "number" not in content:
        path = contained(me, value["object"])
        me.call(path, "settle", {"state": kind, "reason": content.get("reason"), "message": content.get("message")})
        return {"kind": kind, "object": path}
    if kind in (DONE, NOT_SENT):
        return _what_came(me, own, value["object"], content | {"kind": DONE if kind == DONE else NOT_DONE})
    given = _given(me, own)
    if kind == NEWS:
        return _news(me, own, given, content)
    if kind in (JOINED, NOT_JOINED):
        path = _path_of(me, content["in"])
        if path is None and kind == NOT_JOINED:
            return None
        name = _ensured(me, content["in"][0], given, _more(content) if len(content["in"]) == 1 else None)
        if not me.call(mine(me, name), "receive", {"in": content["in"][1:], "given": given, "state": kind, "more": _more(content)}):
            return None
        return {"kind": kind, "object": _path_of(me, content["in"])}
    if kind in (KEPT, WENT_ON):
        what = {"kept": content["messages"], "fields": content.get("fields") or {}} if kind == KEPT else {"before": content["before"]}
        more = _more(content)
        name = _ensured(me, content["in"][0], given, more if len(content["in"]) == 1 else None)
        me.call(mine(me, name), "receive", {"in": content["in"][1:], "given": given, "more": more} | what)
        return {"kind": kind, "object": _path_of(me, content["in"])}
    raise ValueError(f"nothing of the kind {kind!r} happens to {me.path()!r}")


def _more(content: dict[str, Any]) -> dict[str, Any]:
    """What a thing has besides when it is created that something is said in."""
    if content.get("person") is not None:
        return {"whose": {PEOPLE: participant_name(content["person"])}, "participant": content["person"]}
    return {"whose": {GROUPS: content["group"]}} if content.get("group") else {}


def _path_of(me: Any, layers: list[dict[str, Any]]) -> str | None:
    return me.path(mine(me, "/".join(thing_name(one) for one in layers)))


def _come(me: Any, own: dict[str, Any], value: dict[str, Any]) -> dict[str, Any] | None:
    """A participant said something there. In a private conversation it is asked whether that one is admitted, and else whether the group is."""
    if own["state"] == DISCONNECTED:
        raise ValueError(_not_there(me, own))
    content, sender = value["content"], value["participant"]
    name = participant_name(sender)
    person, layers = content.get("person"), content["in"]
    what, whose = (PEOPLE, participant_name(person)) if person is not None else (GROUPS, content["group"])
    held = {"sender": sender, "content": attachments.as_given(me, content["message"]), "event": event_key(value), "in": layers} | {part: content[part] for part in ("person", "group") if content.get(part)}
    hears = (own["declared"].get("messages") or {}).get("hears", admission.ALL)
    if (now := admission.judged(own, what, whose, content.get("addressed", True) is not False, hears)) == admission.IN:
        path = _said(me, held)
        return attachments.happened(MESSAGE, path, attachments.there(me, path))
    if what == GROUPS:  # the group itself has come here, and what was said has not
        outer = layers[:next((place for place, one in enumerate(layers, 1) if one["id"] == whose), 1)]
        first = _ensured(me, outer[0], given := _given(me, own), _more(content) if len(outer) == 1 else None)
        me.call(mine(me, first), "receive", {"in": outer[1:], "given": given, "more": _more(content)})
    if now == admission.OUT:
        return None
    who = {"participant": sender, "title": content.get("title") or name} if what == PEOPLE else {"group": whose, "title": content.get("title") or whose, "from": []}
    path, new = admission.arrive(me, what, whose, who, held)
    return {"kind": admission.ARRIVED, "object": path} if new else None


def _said(me: Any, held: dict[str, Any]) -> str:
    """The path of the message that something becomes which was said."""
    layers, given, more = held["in"], _given(me, me.content()), _more(held)
    first = _ensured(me, layers[0], given, more if len(layers) == 1 else None)
    return me.call(mine(me, first), "receive", {"in": layers[1:], "given": given, "more": more, "name": layers[-1].get("name"),
                                      "said": {name: held[name] for name in ("sender", "content", "event")}})


def _becomes(me: Any, held: dict[str, Any]) -> str:
    return _said(me, held).rpartition("/")[0]


def _news(me: Any, own: dict[str, Any], given: dict[str, Any], content: dict[str, Any]) -> dict[str, Any] | None:
    if own["state"] == DISCONNECTED:
        raise ValueError(_not_there(me, own))
    if not (layers := content["in"]):
        own, number = _told(me, own, content["news"])
        me.change(own)
        path = me.path()
    else:
        first = _ensured(me, layers[0], given, _more(content) if len(layers) == 1 else None)
        number = me.call(mine(me, first), "receive", {"in": layers[1:], "given": given, "more": _more(content), "news": content["news"]})
        path = _path_of(me, layers)
    return None if number is None else {"kind": NEWS, "object": path, "read": {"news": number}}


def _what_came(me: Any, own: dict[str, Any], object: Any, became: dict[str, Any]) -> dict[str, Any]:
    """Have the object that asked for something write down what came of it."""
    if object == me.path():
        return {"kind": became["kind"]} | _write_became(me, own, became, _given(me, own))
    path = contained(me, object)
    program = {"settle": {"became": became, "given": _given(me, own)}} if path.rpartition("/")[2].isdecimal() else {"receive": {"in": [], "became": became, "given": _given(me, own)}}
    [(name, arguments)] = program.items()
    return {"kind": became["kind"]} | me.call(path, name, arguments)


def _state(me: Any, own: dict[str, Any], content: dict[str, Any]) -> dict[str, Any] | None:
    """It is connected or is not. One that a participant disconnected stays so until it is connected again (`CONNECT`)."""
    state, reason = content["state"], content.get("reason")
    if own["state"] == DISCONNECTED or state not in (CONNECTING, CONNECTED, NOT_CONNECTED):
        return None
    new = own | {"state": state, "reason": reason} | ({"account": content["account"]} if content.get("account") else {})
    if state != own["state"]:
        new["since"] = me.time()
    if new == own:
        return None
    me.change(new)
    return {"kind": state, "object": me.path()} if state != own["state"] and state != CONNECTING else None


def _asked_of(me: Any, own: dict[str, Any], kind: str, content: dict[str, Any]) -> dict[str, Any] | None:
    """The App has it connected, or disconnected."""
    state = CONNECTING if kind == CONNECT else DISCONNECTED
    if kind == DISCONNECT and own["state"] == state:
        return None
    me.change(own | {"state": state, "reason": None, "since": me.time()} | {name: content[name] for name in ("settings", "connected_by", CONSENTING, "title") if name in content})
    me.send(exchanged(me.path().rpartition("/")[2], kind, object=me.path(), content={"what": own["what"], "settings": content.get("settings", own["settings"])}))
    return {"kind": state, "object": me.path()}


def _settings(me: Any, own: dict[str, Any], value: dict[str, Any]) -> dict[str, Any] | None:
    """A participant whose consent counts has it look at something else there."""
    counts(me, own, value["participant"])
    settings = value["content"].get("settings")
    if not isinstance(settings, dict):
        raise ValueError("the settings are named fields")
    if settings == own["settings"]:
        return None
    me.change(own | {"settings": settings})
    me.send(exchanged(me.path().rpartition("/")[2], SETTINGS, object=me.path(), content={"settings": settings}))
    return {"kind": SETTINGS, "object": me.path()}


@takes(optional={"request": "the number of a request, to read what became of it", "act": READ_HERE["act"], "news": READ_HERE["news"],
                 "before": "of what it contains: only what came before this one, as it was given"})
def _read(me: Any, arguments: dict[str, Any]) -> Any:
    """What the connection is, how it stands, who comes in, what it contains, what its programs and those of the things there do, and the last of what was asked for."""
    own = me.content()
    if (one := _one_of(me, own, arguments, "news", "act", "request")) is not None:
        return one
    if unknown := set(arguments) - {"before"}:
        raise ValueError(f"not among request, act, news, before: {', '.join(sorted(unknown))}")
    declared = own["declared"]
    found = {name: own[name] for name in FIELDS if own.get(name) not in (None, {})}
    if declared.get("description"):
        found["description"] = declared["description"]
    if declared.get("messages"):
        found |= {"admission": own["admission"], "admitted": {what: sorted(own["admitted"][what]) for what in (PEOPLE, GROUPS)},
                  "asking": [mine(me, name) for what in (PEOPLE, GROUPS) for name in own["asking"][what].values()]}
    programs = {kind or ".": {name: one["about"] for name, one in each.items() if one.get("about")} for kind, each in (declared.get("programs") or {}).items() if each}
    return found | _contains(me, arguments.get("before")) | ({"programs": programs} if programs else {}) | _last(own) | (
        {"requests": [{name: one[name] for name in ("number", "program", "object", "arguments", "state") if name in one} for one in own["requests"][-SHOWN:]]} if own["requests"] else {})


NATIVES: dict[str, Native] = {
    f"{NAME}.read": _read,
    f"{NAME}.receive": _receive,
    f"{NAME}.send": _send,
    f"{NAME}.begin": _begin,
    f"{NAME}.act": _act,
    f"{NAME}.{_INSIDE}": _inside,
    f"{NAME}.{PERMIT}": permitting(RULES),
    f"{NAME}.{REQUEST}": requesting_any(_check_request),
    f"{NAME}.{CONSENT}": answer,
    f"{NAME}.thing.read": _read_thing,
    f"{NAME}.thing.receive": _receive_in_thing,
    f"{NAME}.thing.send": _send_in_thing,
    f"{NAME}.thing.say": _say,
    f"{NAME}.message.read": _read_message,
    f"{NAME}.message.reply": _reply,
    f"{NAME}.message.settle": _settle,
    f"{NAME}.message.point": conversations.contain_link,
} | admission.natives(NAME, _becomes)
BROUGHT_IN = (f"{NAME}.read",)  # it stands for something outside (`participants`)
