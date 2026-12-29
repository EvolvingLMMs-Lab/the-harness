"""Moments: the posts of the participants, and a post contains its comments and likes.

A post that is sent out from here is `/App/moments/<number>`, one that came in `/App/moments/<platform>:<id>`
(`post_name`), after what its platform calls it. In a post, a comment is `<number>`, the like of another participant has
the name of the participant (`exchange.participant_name`), and the one that is sent out from here is `like`. Each of them
holds the `participant` it is from; what is sent out from here is from the object that asked for it, `{"object": path}`.
The programs `send`, `comment`, `like` and `read` of moments are for every object. The other programs are steps of
these and of what the App hands in, and only the object that needs a step may call it.

Moments sends out `POST`, `COMMENT` and `LIKE`: `object` is what was created, for the latter two in the post they
belong to, whose participant is the `participant`, None if it was sent out from here. `content` is that of the post or
the comment, None for a like. External events for moments: `POST`, with what the platform calls it and its content,
`{"id": text, "post": fields}`; `COMMENT`, with its content, and `LIKE`, in which `object` is the post and
`participant` the one who did it; and `SENT` or `NOT_SENT` for what was sent out. The object of each is the post, the comment or
the like. `SENT` can have the content `{"id": text}`, what the platform calls it, which the object keeps as its `id`.

The content of a post or a comment is as that of a message (`chat`): named fields with `blocks`, and what is no text is an attachment, an object that the
post or the comment contains. `IN_BLOCKS` is as in the chat.

A post has the name its platform gave it, so one that comes in again is found by it. A comment or a like that comes in again is
found by the `id` of the event.
"""

from __future__ import annotations

from typing import Any

from harness_agent.world import blocks
from harness_agent.app import attachments
from harness_agent.app.conversations import A_CONTENT, READ, READ_AT_MOST, RECEIVED, SENDING, settle
from harness_agent.app.component import ANYONE, Component, given_name, having, mine, native, only, takes
from harness_agent.app.exchange import NOT_SENT, SENT, created_for, event_key, exchanged, participant_name, remembering
from harness_agent.world.parameters import A_PATH, A_TEXT, A_TIME, or_null, up_to

NAME = "moments"
POST = "post"
COMMENT = "comment"
LIKE = "like"  # also the name of the like that is sent out from here, which a post has once

# What the programs take that several have.
ONE_POST = {"post": ("the name or the path of a post", A_PATH)}
# What the platform of moments takes (`harness_agent.runtime.world_moments`). That is less than a message can have.
OF_A_POST = {"content": ('a text; or a list of content blocks as in the Agent Client Protocol: {"type": "text", "text": text}, and for a picture that an object of the world '
                        'gives by its program `read` {"type": "resource_link", "uri": path of that object, "name": text}, which is sent as it is then, or for a link that '
                        'with the address as "uri"; or named fields with these as "blocks" or with "text". A post has no other files and no other fields', A_CONTENT)}
OF_A_COMMENT = {"content": ('a text; or {"text": text}. A comment has nothing else', A_TEXT | {"type": ["string", "object"]})}
BACK = {"since": ("only what came after this time, in seconds since the epoch", or_null(A_TIME)),
        "before": ("what the result before this one gave as `before`", or_null(A_TEXT)),
        "limit": (f"how many at most, up to {READ_AT_MOST}; {READ} if not given", up_to(READ_AT_MOST))}


def post_name(platform: str, id: str) -> str:
    """The name the object of a post that came in has, written as the name of a participant is."""
    return participant_name({"platform": platform, "account": id})


def _moments(app: str) -> dict[str, Any]:
    return {"posts": 0, "last": None} | having(
        send=(native("moments.send"), ANYONE), comment=(native("moments.comment"), ANYONE), like=(native("moments.like"), ANYONE),
        read=(native("moments.read"), ANYONE), receive=(native("moments.receive"), only(app)))


def _post(fields: dict[str, Any], moments: str, given: list[dict[str, Any]]) -> dict[str, Any]:
    return fields | {"comments": 0, "last": None} | having(
        **attachments.containing(given, only(moments)),
        read=(native("moments.read_one"), ANYONE), read_components=(native("moments.post.read_components"), ANYONE),
        comment=(native("moments.post.comment"), only(moments)), like=(native("moments.post.like"), only(moments)),
        receive=(native("moments.post.receive"), only(moments)), settle=(native("moments.settle"), only(moments)))


def _comment_or_like(fields: dict[str, Any], moments: str, post: str, given: list[dict[str, Any]]) -> dict[str, Any]:
    programs = attachments.containing(given, only(post)) | {"read": (native("moments.read_one"), ANYONE), "settle": (native("moments.settle"), only(moments))}
    if fields["kind"] == LIKE:
        programs["send_again"] = (native("moments.like.send_again"), only(post))
    return fields | having(**programs)


# Programs of moments.


@takes(OF_A_POST)
def _send(me: Any, arguments: dict[str, Any]) -> str:
    """Send one post: `content`. Gives the path of the post."""
    name = str(me.content()["posts"] + 1)
    content = _create_post(me, name, {"participant": {"object": me.caller()["path"]}, "content": attachments.embedded(me, arguments["content"]), "state": SENDING})
    me.send(exchanged(NAME, POST, content=content, object=mine(me, name)))
    return mine(me, name)


@takes(ONE_POST | OF_A_COMMENT)
def _comment(me: Any, arguments: dict[str, Any]) -> str:
    """Send one comment on a `post`, given by its name or path: `content`. Gives the path of the comment."""
    return me.call(_post_at(me, given_name(me, arguments["post"]), arguments["post"]), "comment",
                   {"content": attachments.embedded(me, arguments["content"]), "participant": {"object": me.caller()["path"]}})


@takes(ONE_POST)
def _like(me: Any, arguments: dict[str, Any]) -> str:
    """Like a `post`, given by its name or path. Gives the path of the like."""
    return me.call(_post_at(me, given_name(me, arguments["post"]), arguments["post"]), "like", {"participant": {"object": me.caller()["path"]}})


@takes(optional={"post": ("the name or the path of a post, to read it with its comments and likes; without it the last posts", A_PATH)} | BACK)
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read posts, or with a `post`, given by its name or path, that post and its `comments` and `likes`. Which of them,
    and `before` in the result, is as for `_read_back`; comments and likes are counted together."""
    asked = dict(arguments)
    if "post" not in asked:
        posts, before = _read_back(me, asked)
        return {"posts": posts, "before": before}
    path = _post_at(me, given_name(me, asked["post"]), asked.pop("post"))
    post = me.call(path, "read")
    del post["previous"]
    return {"post": {"name": path.rpartition("/")[2]} | post} | me.call(path, "read_components", asked)


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any]:
    """Take what an external event brought. Gives its kind and the post, the comment or the like."""
    kind, participant, content, created = value["kind"], value["participant"], value["content"], []
    if kind == attachments.IN_BLOCKS:
        return attachments.all_as_now(me, value)
    if kind == POST:
        participant_name(participant)  # it is one
        name, post = post_name(participant["platform"], content["id"]), attachments.as_given(me, content["post"])
        if me.path(mine(me, name)) is None:
            _create_post(me, name, {"participant": participant, "content": post, "state": RECEIVED})
        elif me.call(mine(me, name), "read")["participant"] != participant:
            raise ValueError(f"the post {name!r} is of another participant")
        path = mine(me, name)
        created = attachments.there(me, path)
    elif kind in (COMMENT, LIKE):
        if kind == COMMENT:
            content = attachments.as_given(me, content)
        path = me.call(_post_at(me, me.given_path(value["object"]), value["object"]), "receive",
                       {"kind": kind, "participant": participant, "content": content, "event": event_key(value)})
        created = attachments.there(me, path)
    elif kind in (SENT, NOT_SENT):
        path = me.given_path(value["object"])
        if path is None or not path.startswith(me.path() + "/"):
            raise ValueError(f"moments contains no {value['object']!r}")
        said = content or {}
        me.call(path, "settle", {"state": kind, "reason": said.get("reason"), "id": said.get("id")})
    else:
        raise ValueError(f"nothing of the kind {kind!r} happens to moments")
    return attachments.happened(kind, path, created)


def _create_post(me: Any, name: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Create a post. Gives the content it has."""
    own = me.content()
    content, given = attachments.laid_out(fields["content"], f"{me.path()}/{name}")
    me.change(own | {"posts": own["posts"] + 1, "last": name})
    me.create(name, _post(fields | {"content": content, "time": me.time(), "previous": own["last"]}, me.id(), given))
    attachments.create_in(me, name, given)
    return content


def _post_at(me: Any, path: str | None, post: Any) -> str:
    """The path of a post, which was given as `post`."""
    if path is None or path.rpartition("/")[0] != me.path():
        raise ValueError(f"there is no post {post!r}")
    return path


# Programs of a post.


def _receive_in_post(me: Any, arguments: dict[str, Any]) -> str:
    """A comment or a like of a participant, who likes a post once."""
    name, event = participant_name(arguments["participant"]), arguments["event"]
    if known := created_for(me.content(), event):
        return me.path(mine(me, known))
    if arguments["kind"] == COMMENT:
        name, _ = _create_comment(me, arguments, RECEIVED)
    else:
        _create_in_post(me, name, {"kind": LIKE, "participant": arguments["participant"], "state": RECEIVED}, event)
    return mine(me, name)


def _comment_on_post(me: Any, arguments: dict[str, Any]) -> str:
    return _send_from_post(me, COMMENT, *_create_comment(me, arguments, SENDING))


def _like_post(me: Any, arguments: dict[str, Any]) -> str:
    """The one like that is sent out from here. If it was not sent, it can be asked for again."""
    if me.path(mine(me, LIKE)) is None:
        _create_in_post(me, LIKE, {"kind": LIKE, "participant": arguments["participant"], "state": SENDING})
    else:
        me.call(mine(me, LIKE), "send_again", arguments)
    return _send_from_post(me, LIKE, LIKE, None)


def _send_from_post(me: Any, kind: str, name: str, content: dict[str, Any] | None) -> str:
    participant, path = me.content()["participant"], mine(me, name)
    me.send(exchanged(NAME, kind, participant=None if "object" in participant else participant, content=content, object=path))
    return path


def _create_comment(me: Any, given: dict[str, Any], state: str) -> tuple[str, dict[str, Any]]:
    """Create a comment. Gives its name and the content it has."""
    content = blocks.content_of(given["content"])
    number = me.content()["comments"] + 1
    me.change(me.content() | {"comments": number})
    return str(number), _create_in_post(me, str(number), {"kind": COMMENT, "participant": given["participant"], "content": content, "state": state},
                                        given.get("event"))


def _create_in_post(me: Any, name: str, fields: dict[str, Any], event: str | None = None) -> dict[str, Any] | None:
    """Create a comment or a like. Gives the content it has, None for a like."""
    own = me.content()
    me.change(remembering(own | {"last": name}, event, name))
    given: list[dict[str, Any]] = []
    if "content" in fields:
        content, given = attachments.laid_out(fields["content"], f"{me.path()}/{name}")
        fields = fields | {"content": content}
    me.create(name, _comment_or_like(fields | {"time": me.time(), "previous": own["last"]}, me.id(mine(me, "..")), me.id(), given))
    attachments.create_in(me, name, given)
    return fields.get("content")


@takes(optional=BACK)
def _read_components(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    found, before = _read_back(me, arguments)
    kinds = [(one.pop("kind"), one) for one in found]
    return {"comments": [one for kind, one in kinds if kind == COMMENT], "likes": [one for kind, one in kinds if kind == LIKE],
            "before": before}


# Programs of a post, a comment or a like, and what moments and a post have in common.


def _read_back(me: Any, arguments: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """The last objects created in this one, the earliest of them first: at most `limit`, only those after the time
    `since`, and only those created before the one with the name `before`. The second value is what to give as `before`
    for those that precede, None if there are no more.

    This object holds the name of the last, and each the name of the previous one, so no other is read."""
    if unknown := set(arguments) - {"since", "before", "limit"}:
        raise ValueError(f"nothing is read by {', '.join(sorted(unknown))}")
    since, before, limit = arguments.get("since"), arguments.get("before"), arguments.get("limit", READ)
    if type(limit) is not int or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {READ_AT_MOST}")
    if since is not None and type(since) not in (int, float):
        raise ValueError("since is a time")
    if before is None:
        name = me.content()["last"]
    elif isinstance(before, str) and me.path(mine(me, before)) == mine(me, before):
        name = me.call(mine(me, before), "read")["previous"]
    else:
        raise ValueError(f"before is the name of something in {me.path()!r}, not {before!r}")
    found: list[dict[str, Any]] = []
    while name is not None:  # the time of the world goes on, so what precedes is not later
        one = me.call(mine(me, name), "read")
        if since is not None and (one["time"] is None or one["time"] <= since):
            break
        if len(found) == limit:
            return found[::-1], found[-1]["name"]
        found.append({"name": name} | one)
        name = found[-1].pop("previous")
    return found[::-1], None


@takes()
def _read_one(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items()
            if name in ("kind", "participant", "content", "time", "state", "reason", "previous")}


def _settle_and_name(me: Any, arguments: dict[str, Any]) -> Any:
    if attachments.IN_BLOCKS in arguments:
        return settle(me, arguments)
    settle(me, arguments)
    if (id := arguments["id"]) is not None:
        me.change(me.content() | {"id": id})


def _send_again(me: Any, arguments: dict[str, Any]) -> None:
    own = me.content()
    if own["state"] != NOT_SENT:
        raise ValueError(f"the post is liked already: the like is {own['state']}")
    own.pop("reason", None)
    me.change(own | {"state": SENDING, "participant": arguments["participant"]})


MOMENTS = Component(NAME, _moments, "receive", {
    "moments.send": _send,
    "moments.comment": _comment,
    "moments.like": _like,
    "moments.read": _read,
    "moments.receive": _receive,
    "moments.post.comment": _comment_on_post,
    "moments.post.like": _like_post,
    "moments.post.receive": _receive_in_post,
    "moments.post.read_components": _read_components,
    "moments.like.send_again": _send_again,
    "moments.read_one": _read_one,
    "moments.settle": _settle_and_name,
}, open=("send", "comment", "like", "read"))
