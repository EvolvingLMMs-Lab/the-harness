"""The showcase: the works participants publish, as this world has them, and a work contains the comments on it.

What the works are shared on is outside the world. A work is `/App/showcase/<number>`, a comment on it
`/App/showcase/<number>/<number>`, each numbered from 1 in the order they were created. A work has a title, a kind, and
either a body, which is text or bytes, or an object of this world that is the work: then it contains the link
`/App/showcase/<number>/link` to that object. It can have a summary, the name of a file it would be, and tags. Who
published a work, and nobody else, can publish another in its place, which keeps its path and its comments, and can remove it.

What can be installed is a work too, which whoever makes it published: its program `request_install` asks the App for it (`installing`), and `read` gives what it `installs` and which connections
of that there are, `installed`. Those that come with the App are created when the world begins, or by the event `OFFERED` in one that has begun, which no participant can bring about: `{"works": [work, ...]}`,
each with what it `installs`, `{"what", "title", "declared", "settings", "needs"}`. The same `what` is one work, however often it is offered. They are of this world alone and are shared with nobody, and
neither is a comment on one.

The programs `publish`, `comment`, `remove` and `read` of the showcase are for every object. The others are steps of these and
of what the App hands in, and only the object that needs a step may call it.

External events for the showcase: `WORK`, a participant published the work that is the content, in place of the one that `object`
names if there is one; `COMMENT`, a participant commented on the work that `object` names, with the text as the content; `REMOVE`, a
participant removed the work that `object` names; and `SENT` or `NOT_SENT` for what was sent out. The showcase sends out the
same three kinds: a work with the path of the object in place of the body if it is one, and a comment with the path of its own,
which begins with that of the work. The object of each event is the work or the comment. `KEPT`, which no participant can bring about, has
a work of an earlier world, or with `object` a comment on that work: the content is the work or the comment, with its `publisher` or
`commenter`, its `state` and the `reason` if there is one. If it was being sent out then, it is now.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import Any

from harness_agent.world import blocks
from harness_agent.app.component import ANYONE, NOBODY, Component, given_object, having, mine, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering
from harness_agent.world.backends import READ_AS_TEXT

NAME = "showcase"
WORK = "work"
COMMENT = "comment"
REMOVE = "remove"
KEPT = "kept"
OFFERED = "offered"
INSTALLS = "installs"  # the field of a work with what it installs, and the program of the showcase that gives it to the App
REQUEST_INSTALL = "request_install"
LINK = "link"  # the name of the link in a work

# The states of a work: one of somebody else is `PUBLISHED` when it comes in.
PUBLISHING = "publishing"
PUBLISHED = "published"
NOT_PUBLISHED = "not published"
REMOVING = "removing"
# The states of a comment, besides `SENT` and `NOT_SENT`.
RECEIVED = "received"
SENDING = "sending"

# What becomes of a work or a comment that was sent out. None: it is removed.
_SETTLED = {PUBLISHING: {SENT: PUBLISHED, NOT_SENT: NOT_PUBLISHED}, SENDING: {SENT: SENT, NOT_SENT: NOT_SENT},
            REMOVING: {SENT: None, NOT_SENT: PUBLISHED}}

# What a work can have besides its title, its kind, and its body or the object it is.
MORE = ("summary", "name", "tags")
# What is another once another work is published in its place. The bytes of a body are kept as base64, in `bytes`.
_OF_A_WORK = ("title", "kind", "body", "bytes", "object", *MORE, "reason", INSTALLS)

READ = 20  # works or comments at once, if the reader does not say
READ_AT_MOST = 100

# What the programs take that several have.
ONE_WORK = {"work": "the path of a work"}
LAST = {"before": "only those with a lower number than this",
        "limit": f"how many at most, up to {READ_AT_MOST}; {READ} if not given"}


def _showcase(app: str) -> dict[str, Any]:
    return {"works": 0} | having(
        publish=(native("showcase.publish"), ANYONE), comment=(native("showcase.comment"), ANYONE),
        remove=(native("showcase.remove"), ANYONE), read=(native("showcase.read"), ANYONE),
        receive=(native("showcase.receive"), only(app)), **{INSTALLS: (native(f"showcase.{INSTALLS}"), only(app))})


def offering(content: dict[str, Any], works: list[dict[str, Any]]) -> dict[str, Any]:
    """The initial content of the showcase of a world that begins with these works."""
    start = having(start=(native("showcase.start"), NOBODY))
    return content | {"startup": "start", OFFERED: works} | {field: content[field] | start[field] for field in start} if works else content


def _work(fields: dict[str, Any], showcase: str) -> dict[str, Any]:
    return fields | {"comments": 0} | having(
        read=(native("showcase.work.read"), ANYONE), **{READ_AS_TEXT: (native(f"showcase.work.{READ_AS_TEXT}"), ANYONE)}, summary=(native("showcase.work.summary"), ANYONE),
        point=(native("showcase.work.point"), only(showcase)), comment=(native("showcase.work.comment"), only(showcase)),
        change=(native("showcase.work.change"), only(showcase)), receive=(native("showcase.work.receive"), only(showcase)), settle=(native("showcase.settle"), only(showcase)),
        **({REQUEST_INSTALL: (native(f"showcase.work.{REQUEST_INSTALL}"), ANYONE)} if INSTALLS in fields else {}))


def _comment(fields: dict[str, Any], showcase: str) -> dict[str, Any]:
    return fields | having(read=(native("showcase.comment.read"), ANYONE), settle=(native("showcase.settle"), only(showcase)))


# Programs of the showcase.


@takes(optional={
        "title": "text; needed, except with nothing but `work`", "kind": "text, such as markdown, html, image or text; needed like the title",
        "body": "text or bytes; this or `object`", "object": "the path of the object that is the work; this or `body`",
        "summary": "text", "name": "the name of the file it would be, such as rain.md", "tags": "a list of texts",
        "work": "the path of a work of yours, which this one takes the place of; with nothing else, that work is published as it is"})
def _publish(me: Any, arguments: dict[str, Any]) -> str:
    """Publish a work: `title`, `kind`, and its `body` or an `object`, the path of it; also `summary`, `name` and
    `tags`. With `work`, the path of one of the caller, it takes the place of that; with nothing else, that work is published as it is, such
    as one that was not published before. Gives the path of the work."""
    _check(arguments, ("title", "kind", "body", "object", "work", *MORE))
    if set(arguments) == {"work"}:
        work = me.call(mine(me, _name(me, arguments["work"])), "read", {"limit": 1})["work"]
        arguments = {name: work[name] for name in ("title", "kind", "body", "object", *MORE) if name in work} | arguments
    if ("body" in arguments) == ("object" in arguments):
        raise ValueError("a work has a body or is an object, one of them")
    content, who = dict(arguments), {"object": me.caller()["path"]}
    instead = _own_work(me, content.pop("work"), who) if "work" in content else None
    return _publish_as(me, content, who, PUBLISHING, instead)


def _publish_as(me: Any, content: dict[str, Any], who: dict[str, str], state: str, instead: str | None = None) -> str:
    """Have a work of this world, created or in place of the one with the name `instead`, and send it out if it is being published. Gives its
    path."""
    target = None
    if "object" in content:
        path = given_object(me, _text(content, "object"))
        target, content = me.id(path), content | {"object": path}
    name = _create_work(me, content, who, state) if instead is None else _replace_work(me, instead, content, state)
    if target is not None:
        me.call(mine(me, name), "point", {"id": target})
    if state == PUBLISHING:
        me.send(exchanged(NAME, WORK, content=content, object=mine(me, name)))
    return mine(me, name)


@takes(ONE_WORK | {"text": "text"})
def _comment_on(me: Any, arguments: dict[str, Any]) -> str:
    """Comment on a `work`, given by its path: `text`. Gives the path of the comment."""
    _check(arguments, ("work", "text"))
    return me.call(mine(me, _name(me, arguments.get("work"))), "comment",
                   {"text": _text(arguments, "text"), "commenter": {"object": me.caller()["path"]}})


@takes({"work": "the path of a work you published"})
def _remove(me: Any, arguments: dict[str, Any]) -> None:
    """Remove a `work` the caller published, given by its path. It is there until it is gone everywhere."""
    _check(arguments, ("work",))
    name = _own_work(me, arguments.get("work"), {"object": me.caller()["path"]})
    me.call(mine(me, name), "change", {"state": REMOVING})
    me.send(exchanged(NAME, REMOVE, object=mine(me, name)))


@takes(optional={"work": "the path of a work, to read all of it with its last comments; without it the last works"} | LAST)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last works, the earliest of them first, as `works`: at most `limit`, and only those with a lower number than
    `before`. They are without what they consist of. With a `work`, given by its path, all of that work, and in the same
    way the last `comments` on it. `before` in the result is what to give for those that precede, None if there are no
    more."""
    if "work" in arguments:
        asked = dict(arguments)
        return me.call(mine(me, _name(me, asked.pop("work"))), "read", asked)
    works, before = _last(me, WORK, me.content()["works"], arguments, "summary")
    return {"works": works, "before": before}


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought. Gives its kind and the work or the comment."""
    kind, participant, content = value["kind"], value["participant"], value["content"]
    if kind in (WORK, COMMENT, REMOVE):
        participant_name(participant)  # it is one
    if kind == WORK:
        _check(content, ("title", "kind", "body", *MORE))
        if "body" not in content:
            raise ValueError("the body of the work is missing")
        event = event_key(value)
        if value["object"] is not None:
            path = mine(me, _replace_work(me, _own_work(me, value["object"], participant), content, PUBLISHED))
        elif (existing := created_for(me.content(), event)) is not None:
            if (path := me.path(mine(me, existing))) is not None:
                _replace_work(me, _own_work(me, path, participant), content, PUBLISHED)
        else:
            path = mine(me, _create_work(me, content, participant, PUBLISHED, event))
    elif kind == COMMENT:
        _check(content, ("text",))
        path = me.call(mine(me, _name(me, value["object"])), "receive",
                       {"comment": {"text": _text(content, "text"), "commenter": participant}, "event": event_key(value)})
    elif kind == REMOVE:
        me.remove(_own_work(me, value["object"], participant))
        path = None
    elif kind == OFFERED and participant is None:
        return _offer(me, content["works"])
    elif kind == KEPT and participant is None:
        path = _keep(me, dict(content), value["object"])
    elif kind in (SENT, NOT_SENT):
        path = _inside(me, value["object"])
        if me.call(path, "settle", {"kind": kind, "reason": (content or {}).get("reason")}) is None:
            me.remove(_name(me, path))
            path = None
    else:
        raise ValueError(f"nothing of the kind {kind!r} happens to the showcase")
    return {"kind": kind, "object": path}


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    own = me.content()
    works = own.pop(OFFERED)
    me.change(own)
    _offer(me, works)


def _offer(me: Any, works: list[dict[str, Any]]) -> None:
    """What can be installed now. One that is here already becomes what it is now. Nobody is told of it."""
    offers = {what: name for what, name in me.content().get("offers", {}).items() if me.path(mine(me, name)) is not None}
    for one in works:
        what, content = one[INSTALLS]["what"], {name: value for name, value in one.items() if name != "publisher"}
        if (name := offers.get(what)) is None:
            offers[what] = _create_work(me, content, one["publisher"], PUBLISHED)
        else:
            _replace_work(me, name, content, PUBLISHED)
    me.change(me.content() | {"offers": offers, "offered": [one[INSTALLS]["what"] for one in works]})


def _installs(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """What a work installs, by what that is called or by the path of the work; None if it is not offered."""
    own, what = me.content(), arguments["what"]
    if isinstance(what, str) and "/" in what:
        path = me.given_path(what)
        what = next((one for one, name in own.get("offers", {}).items() if mine(me, name) == path), None)
    return me.call(mine(me, own["offers"][what]), "read", {"limit": 1})["work"][INSTALLS] if what in own.get("offered", ()) else None


def _keep(me: Any, kept: dict[str, Any], work: str | None) -> str:
    """Create a work of an earlier world, or a comment on one. Gives its path."""
    if work is not None:
        return me.call(mine(me, _name(me, work)), "receive", {"comment": kept, "event": None})
    publisher, state, reason = kept.pop("publisher"), kept.pop("state"), kept.pop("reason", None)
    path = _publish_as(me, kept, publisher, state)
    if reason is not None:
        me.call(path, "change", {"state": state, "reason": reason})
    return path


def _create_work(me: Any, content: dict[str, Any], publisher: dict[str, str], state: str, event: str | None = None) -> str:
    """Create a work and give its name."""
    content, own = _checked_work(content), me.content()
    number = own["works"] + 1
    # One that was created before there was `remove` has it from its next work on.
    programs = {"programs": own["programs"] | {"remove": native("showcase.remove")}, "permissions": own["permissions"] | {"remove": ANYONE}}
    me.change(remembering(own | programs | {"works": number}, event, str(number)))
    me.create(str(number), _work(content | {"publisher": publisher, "time": me.time(), "state": state}, me.id()))
    return str(number)


def _replace_work(me: Any, name: str, content: dict[str, Any], state: str) -> str:
    """Have another content in place of what a work has, and give its name."""
    me.call(mine(me, name), "change", {"content": _checked_work(content), "state": state})
    return name


def _checked_work(content: dict[str, Any]) -> dict[str, Any]:
    """What a participant says of a work, as the work keeps it."""
    for name in ("title", "kind"):
        _text(content, name)
    for name in {"summary", "name", "object"} & set(content):
        _text(content, name)
    tags = content.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise ValueError("the tags are a list of texts")
    if isinstance(content.get("body"), bytes):
        content = {name: value for name, value in content.items() if name != "body"} | {
            "bytes": base64.b64encode(content["body"]).decode("ascii")}
    elif "body" in content:
        _text(content, "body", empty=True)
    return content


def same_work_content(own: Mapping[str, Any], content: Mapping[str, Any], *, checked: bool = False) -> bool:
    """Whether `own` holds the same work fields (other than `reason` and `state`) as `content`."""
    if not checked:
        try:
            content = _checked_work(dict(content))
        except ValueError:
            return False
    return {name: own[name] for name in _OF_A_WORK if name in own and name != "reason"} == content


def body_of(content: dict[str, Any]) -> str | bytes | None:
    """The body of a work with this content; None if the work is an object."""
    if "bytes" not in content:
        return content.get("body")
    try:
        return base64.b64decode(content["bytes"], validate=True)
    except binascii.Error:
        return b""


def _own_work(me: Any, path: Any, participant: dict[str, str]) -> str:
    """The name of the work at a path, which this participant published and which is not on its way out."""
    name = _name(me, path)
    work = me.call(mine(me, name), "summary")
    if work["publisher"] != participant:
        raise ValueError(f"only who published {path!r} can publish another in its place, or remove it")
    if work["state"] in (PUBLISHING, REMOVING):
        raise ValueError(f"{path!r} is {work['state']} now; try again once it is not")
    return name


def _inside(me: Any, path: Any) -> str:
    """The path of something the showcase contains, from the top level."""
    found = None if path is None else me.given_path(path)
    if found is None or not found.startswith(me.path() + "/"):
        raise ValueError(f"the showcase contains no {path!r}")
    return found


def _name(me: Any, path: Any) -> str:
    """The name of the work at a path."""
    name = _inside(me, path)[len(me.path()) + 1:]
    if "/" in name:
        raise ValueError(f"{path!r} is not a work")
    return name


# Programs of a work.


def _point(me: Any, arguments: dict[str, Any]) -> None:
    """Contain a link to the object that is the work, and no other."""
    if me.id(mine(me, LINK)) is not None:
        me.remove(LINK)
    me.create(LINK, {"link": arguments["id"]})


def _change_work(me: Any, arguments: dict[str, Any]) -> None:
    """Have this state, and with a `content` that in place of the one it has. The same content is no change."""
    own, content = me.content(), arguments.get("content")
    if content is not None:
        same = same_work_content(own, content, checked=True)
        if same and own["state"] == arguments["state"]:
            return
        own = {name: value for name, value in own.items() if name not in _OF_A_WORK} | content | ({} if same else {"changed": me.time()})
        if "object" not in content and me.id(mine(me, LINK)) is not None:
            me.remove(LINK)
    me.change(own | {name: arguments[name] for name in ("state", "reason") if name in arguments})


def _send_comment(me: Any, arguments: dict[str, Any]) -> str:
    if INSTALLS in me.content():  # only this world has the work
        return _create_comment(me, arguments, SENT)
    path = _create_comment(me, arguments, SENDING)
    me.send(exchanged(NAME, COMMENT, content={"text": arguments["text"]}, object=path))
    return path


def _receive_comment(me: Any, arguments: dict[str, Any]) -> str:
    event = arguments["event"]
    if name := created_for(me.content(), event):
        return me.path(mine(me, name))
    comment = dict(arguments["comment"])
    return _create_comment(me, comment, comment.pop("state", RECEIVED), event)


def _create_comment(me: Any, fields: dict[str, Any], state: str, event: str | None = None) -> str:
    own = me.content()
    number = own["comments"] + 1
    me.change(remembering(own | {"comments": number}, event, str(number)))
    me.create(str(number), _comment(fields | {"time": me.time(), "state": state}, me.id(mine(me, ".."))))
    return mine(me, str(number))


@takes()
def _summary(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """The work without what it consists of. `comments` is how many there are."""
    return _fields(me, "title", "kind", *MORE, "publisher", "time", "changed", "state", "reason", "comments")


@takes(optional=LAST)
def _read_work(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    comments, before = _last(me, COMMENT, me.content()["comments"], arguments, "read")
    work = {WORK: me.path()} | _fields(me, "title", "kind", *MORE, "body", "object", "publisher", "time", "changed", "state", "reason", INSTALLS)
    if INSTALLS in work:
        connections = (me.reads(mine(me, "../.."), "connections") or {}).get("connections", [])
        work["installed"] = [one["connection"] for one in connections if one.get("what") == work[INSTALLS]["what"] and one.get("state") != "disconnected"]
    if "bytes" in (own := me.content()):
        work["body"] = body_of(own)
    return {"work": work, "comments": comments, "before": before}


@takes(optional={"settings": "named fields, of the `settings` that it installs with"})
def _request_install(me: Any, arguments: dict[str, Any]) -> int:
    """Ask for it to be installed. Gives the number of the request, which the App has; a participant answers it, and gives what it `needs`."""
    _check(arguments, ("settings",))
    return me.call(mine(me, "../.."), "request", {"program": "install", "arguments": {"what": me.content()[INSTALLS]["what"]} | arguments, "by": me.caller()})


@takes()
def _read_work_as_text(me: Any, _arguments: dict[str, Any]) -> None:
    """The same for the body of a work as for a file (`world.backends.read_as_text`)."""
    own = me.content()
    if (body := body_of(own)) is None:
        raise ValueError(f"the work is the object {own['object']!r}, which is read itself")
    me.go_on(blocks.of_bytes(body if isinstance(body, bytes) else body.encode("utf-8", "surrogatepass"), own.get("name") or own["title"], me.path()))


# Programs of a comment, and of both.


@takes()
def _read_comment(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return _fields(me, "text", "commenter", "time", "state", "reason")


def _settle(me: Any, arguments: dict[str, Any]) -> str | None:
    """What became of a work or a comment that was sent out. It stays, and is not sent again. Gives the state it has now; None if it
    is to be removed."""
    own, reason = me.content(), arguments["reason"]
    if own["state"] not in _SETTLED:
        raise ValueError(f"{me.path()!r} is not being sent: it is {own['state']}")
    state = _SETTLED[own["state"]][arguments["kind"]]
    if state is not None:
        me.change({name: value for name, value in own.items() if name != "reason"} | {"state": state}
                  | ({} if reason is None else {"reason": reason}))
    return state


def _fields(me: Any, *names: str) -> dict[str, Any]:
    own = me.content()
    return {name: own[name] for name in names if name in own}


def _last(me: Any, what: str, last: int, arguments: dict[str, Any], program: str) -> tuple[list[dict[str, Any]], int | None]:
    """What `program` gives of the last objects in this one that are numbered up to `last`, each with its path as
    `what`, and the number before which there are more. One that was removed is passed over."""
    _check(arguments, ("before", "limit"))
    before, limit = arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    if before is not None and type(before) is not int:
        raise ValueError("before is a number")
    number = last if before is None else max(0, min(before - 1, last))
    found: list[dict[str, Any]] = []
    while number and len(found) < limit:
        if (path := me.path(mine(me, str(number)))) is not None:
            found.insert(0, {what: path} | me.call(path, program))
        number -= 1
    return found, number + 1 if number else None


def _check(given: Any, known: tuple[str, ...]) -> None:
    if not isinstance(given, dict):
        raise ValueError(f"named fields are given, not {given!r}")
    if unknown := set(given) - set(known):
        raise ValueError(f"not among {', '.join(known)}: {', '.join(sorted(unknown))}")


def _text(given: dict[str, Any], name: str, empty: bool = False) -> str:
    value = given.get(name)
    if not isinstance(value, str) or not (empty or value.strip()):
        raise ValueError(f"the {name} is text{'' if empty else ' and not empty'}")
    return value


SHOWCASE = Component(NAME, _showcase, "receive", {
    "showcase.publish": _publish,
    "showcase.comment": _comment_on,
    "showcase.remove": _remove,
    "showcase.read": _read,
    "showcase.receive": _receive,
    "showcase.settle": _settle,
    "showcase.start": _start,
    f"showcase.{INSTALLS}": _installs,
    f"showcase.work.{REQUEST_INSTALL}": _request_install,
    "showcase.work.read": _read_work,
    f"showcase.work.{READ_AS_TEXT}": _read_work_as_text,
    "showcase.work.summary": _summary,
    "showcase.work.point": _point,
    "showcase.work.change": _change_work,
    "showcase.work.comment": _send_comment,
    "showcase.work.receive": _receive_comment,
    "showcase.comment.read": _read_comment,
}, open=("publish", "comment", "remove", "read"))
