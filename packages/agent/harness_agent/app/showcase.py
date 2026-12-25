"""The showcase: the works participants publish, as this world has them, and a work contains the comments on it.

What the works are shared on is outside the world. A work is `/App/showcase/<number>`, a comment on it
`/App/showcase/<number>/<number>`, each numbered from 1 in the order they were created. A work has a title, a kind, and
either a body, which is text, or an object of this world that is the work: then it contains the link
`/App/showcase/<number>/link` to that object. The programs `publish`, `comment` and `read` of the showcase are for every
object. The others are steps of these and of what the App hands in, and only the object that needs a step may call it.

External events for the showcase: `WORK`, a participant published a work, whose title, kind and body are the content;
`COMMENT`, a participant commented on the work that `object` names, with the text as the content; and `SENT` or
`NOT_SENT` for a work or a comment that was sent out. The showcase sends out both kinds, a work with the path of the
object in place of the body if it is one, and a comment with the path of its own, which begins with that of the work.
The object of each event is the work or the comment.
"""

from __future__ import annotations

from typing import Any

from harness_agent.app.component import ANYONE, Component, having, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering

NAME = "showcase"
WORK = "work"
COMMENT = "comment"
LINK = "link"  # the name of the link in a work

# The states of a work: one of somebody else is `PUBLISHED` when it comes in.
PUBLISHING = "publishing"
PUBLISHED = "published"
NOT_PUBLISHED = "not published"
# The states of a comment, besides `SENT` and `NOT_SENT`.
RECEIVED = "received"
SENDING = "sending"

# What becomes of a work or a comment that was sent out.
_SETTLED = {PUBLISHING: {SENT: PUBLISHED, NOT_SENT: NOT_PUBLISHED}, SENDING: {SENT: SENT, NOT_SENT: NOT_SENT}}

READ = 20  # works or comments at once, if the reader does not say
READ_AT_MOST = 100

# What the programs take that several have.
ONE_WORK = {"work": "the path of a work"}
LAST = {"before": "only those with a lower number than this",
        "limit": f"how many at most, up to {READ_AT_MOST}; {READ} if not given"}


def _showcase(app: str) -> dict[str, Any]:
    return {"works": 0} | having(
        publish=(native("showcase.publish"), ANYONE), comment=(native("showcase.comment"), ANYONE),
        read=(native("showcase.read"), ANYONE), receive=(native("showcase.receive"), only(app)))


def _work(fields: dict[str, Any], showcase: str) -> dict[str, Any]:
    return fields | {"comments": 0} | having(
        read=(native("showcase.work.read"), ANYONE), summary=(native("showcase.work.summary"), ANYONE),
        point=(native("showcase.work.point"), only(showcase)), comment=(native("showcase.work.comment"), only(showcase)),
        receive=(native("showcase.work.receive"), only(showcase)), settle=(native("showcase.settle"), only(showcase)))


def _comment(fields: dict[str, Any], showcase: str) -> dict[str, Any]:
    return fields | having(read=(native("showcase.comment.read"), ANYONE), settle=(native("showcase.settle"), only(showcase)))


# Programs of the showcase.


@takes({"title": "text", "kind": "text"},
       {"body": "text; this or `object`", "object": "the path of the object that is the work; this or `body`"})
def _publish(me: Any, arguments: dict[str, Any]) -> str:
    """Publish a work: `title`, `kind`, and its `body` or an `object`, the path of it from the top level. Gives the path
    of the work."""
    _check(arguments, ("title", "kind", "body", "object"))
    if ("body" in arguments) == ("object" in arguments):
        raise ValueError("a work has a body or is an object, one of them")
    content, target = dict(arguments), None
    if "object" in arguments:
        path = _text(arguments, "object")
        target = me.id(path) if path.startswith("/") else None
        if target is None:
            raise ValueError(f"there is no object {path!r}")
        content["object"] = me.path(path)
    name = _create_work(me, content, {"object": me.caller()["path"]}, PUBLISHING)
    if target is not None:
        me.call(name, "point", {"id": target})
    me.send(exchanged(NAME, WORK, content=content, object=me.path(name)))
    return me.path(name)


@takes(ONE_WORK | {"text": "text"})
def _comment_on(me: Any, arguments: dict[str, Any]) -> str:
    """Comment on a `work`, given by its path: `text`. Gives the path of the comment."""
    _check(arguments, ("work", "text"))
    return me.call(_name(me, arguments.get("work")), "comment",
                   {"text": _text(arguments, "text"), "commenter": {"object": me.caller()["path"]}})


@takes(optional={"work": "the path of a work, to read all of it with its last comments; without it the last works"} | LAST)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last works, the earliest of them first, as `works`: at most `limit`, and only those with a lower number than
    `before`. They are without what they consist of. With a `work`, given by its path, all of that work, and in the same
    way the last `comments` on it. `before` in the result is what to give for those that precede, None if there are no
    more."""
    if "work" in arguments:
        asked = dict(arguments)
        return me.call(_name(me, asked.pop("work")), "read", asked)
    works, before = _last(me, WORK, me.content()["works"], arguments, "summary")
    return {"works": works, "before": before}


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought. Gives its kind and the work or the comment."""
    kind, participant, content = value["kind"], value["participant"], value["content"]
    if kind in (WORK, COMMENT):
        participant_name(participant)  # it is one
        _check(content, ("title", "kind", "body") if kind == WORK else ("text",))
        if kind == WORK:
            event = event_key(value)
            path = me.path(created_for(me.content(), event)
                           or _create_work(me, content | {"body": _text(content, "body", empty=True)}, participant, PUBLISHED, event))
        else:
            path = me.call(_name(me, value["object"]), "receive",
                           {"comment": {"text": _text(content, "text"), "commenter": participant}, "event": event_key(value)})
    elif kind in (SENT, NOT_SENT):
        path = _inside(me, value["object"])
        me.call(path, "settle", {"kind": kind, "reason": (content or {}).get("reason")})
    else:
        raise ValueError(f"nothing of the kind {kind!r} happens to the showcase")
    return {"kind": kind, "object": path}


def _create_work(me: Any, content: dict[str, Any], publisher: dict[str, str], state: str, event: str | None = None) -> str:
    """Create a work and give its name."""
    for name in content.keys() | {"title", "kind"}:
        _text(content, name, empty=name == "body")
    own = me.content()
    number = own["works"] + 1
    me.change(remembering(own | {"works": number}, event, str(number)))
    me.create(str(number), _work(content | {"publisher": publisher, "time": me.time(), "state": state}, me.id()))
    return str(number)


def _inside(me: Any, path: Any) -> str:
    """The path of something the showcase contains, from the top level."""
    found = None if path is None else me.path(path)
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
    """Contain a link to the object that is the work."""
    me.create(LINK, {"link": arguments["id"]})


def _send_comment(me: Any, arguments: dict[str, Any]) -> str:
    path = _create_comment(me, arguments, SENDING)
    me.send(exchanged(NAME, COMMENT, content={"text": arguments["text"]}, object=path))
    return path


def _receive_comment(me: Any, arguments: dict[str, Any]) -> str:
    event = arguments["event"]
    if name := created_for(me.content(), event):
        return me.path(name)
    return _create_comment(me, arguments["comment"], RECEIVED, event)


def _create_comment(me: Any, fields: dict[str, Any], state: str, event: str | None = None) -> str:
    own = me.content()
    number = own["comments"] + 1
    me.change(remembering(own | {"comments": number}, event, str(number)))
    me.create(str(number), _comment(fields | {"time": me.time(), "state": state}, me.id("..")))
    return me.path(str(number))


@takes()
def _summary(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """The work without what it consists of. `comments` is how many there are."""
    return _fields(me, "title", "kind", "publisher", "time", "state", "reason", "comments")


@takes(optional=LAST)
def _read_work(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    comments, before = _last(me, COMMENT, me.content()["comments"], arguments, "read")
    work = {WORK: me.path()} | _fields(me, "title", "kind", "body", "object", "publisher", "time", "state", "reason")
    return {"work": work, "comments": comments, "before": before}


# Programs of a comment, and of both.


@takes()
def _read_comment(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return _fields(me, "text", "commenter", "time", "state", "reason")


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    """What became of a work or a comment that was sent out. It stays, and is not sent again."""
    own, reason = me.content(), arguments["reason"]
    if own["state"] not in _SETTLED:
        raise ValueError(f"{me.path()!r} is not being sent: it is {own['state']}")
    me.change(own | {"state": _SETTLED[own["state"]][arguments["kind"]]} | ({} if reason is None else {"reason": reason}))


def _fields(me: Any, *names: str) -> dict[str, Any]:
    own = me.content()
    return {name: own[name] for name in names if name in own}


def _last(me: Any, what: str, last: int, arguments: dict[str, Any], program: str) -> tuple[list[dict[str, Any]], int | None]:
    """What `program` gives of the last objects in this one that are numbered up to `last`, each with its path as
    `what`, and the number before which there are more."""
    _check(arguments, ("before", "limit"))
    before, limit = arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    if before is not None and type(before) is not int:
        raise ValueError("before is a number")
    end = last if before is None else max(0, min(before - 1, last))
    start = max(0, end - limit)
    found = [{what: me.path(str(number))} | me.call(str(number), program) for number in range(start + 1, end + 1)]
    return found, start + 1 if start else None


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
    "showcase.read": _read,
    "showcase.receive": _receive,
    "showcase.settle": _settle,
    "showcase.work.read": _read_work,
    "showcase.work.summary": _summary,
    "showcase.work.point": _point,
    "showcase.work.comment": _send_comment,
    "showcase.work.receive": _receive_comment,
    "showcase.comment.read": _read_comment,
})
