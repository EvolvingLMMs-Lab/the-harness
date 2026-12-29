"""An object that contains what was said in it, and the messages in it. The chat, the group chat and the objects of what participants connected (`connected`) all
use this: whoever is told of a message anywhere finds the same.

The messages are numbered from 1 in the order they were created. That is the order in which they were said, but for those that were said before the App
had them (`KEPT`). An object that has such before or between others says in `order` how its messages follow each other: the first and
the last number of messages that do so by their numbers, `[first, last]`, and then those that follow these. `place_of` and `number_at` read it.
How many such messages there are is in `earlier`.

The content of a message is named fields, one of them `blocks`, content blocks in the order they were said (`harness_agent.world.blocks`). What is no text is an
attachment, an object that the message contains (`attachments`). What is given with a `text` is the same as with one block of text.

What was done with a message where it was said is the event `CHANGED`. Its content says in `change` what that was, and the message itself writes it down (`changed`):

- `EDITED`, with the new `text`, which takes the place of the words. The message has it from then on, and in `edited` when that was.
- `WITHDRAWN`: whoever is in the conversation cannot read it any more. `withdrawn` is when that was; what it said stays.
- `REACTION`, with the `reaction` as text, and `removed` if it is taken back. `reactions` has each with its `participant`.

The participant is who did it, None if the platform does not say. Only who sent a message edits or withdraws it, so for another whom the platform
lets do that it is None. For what is so already nobody is told anything.

`Made` gives the content of a new message: from its fields, the ids of what it is in, and what it is to be given for its attachments."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from heapq import merge
from typing import Any

from harness_agent.world import blocks
from harness_agent.app import attachments, exchange
from harness_agent.app.component import mine, takes
from harness_agent.app.attachments import ABOUT
from harness_agent.app.exchange import created_for, participant_name, remembering
from harness_agent.world.parameters import A_TIME, SOME_FIELDS, WHOLE, or_null, up_to

MESSAGE = "message"
CHANGED = "changed"
KEPT = "kept"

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
A_CONTENT = {"type": ["string", "array", "object"], "items": SOME_FIELDS, "minLength": 1}  # a content, which mostly is a text
CONTENT = {"content": ('a text; or a list of content blocks as in the Agent Client Protocol, such as {"type": "text", "text": text}, and for a file, a picture or whatever '
                      'else an object of the world gives by its program `read` {"type": "resource_link", "uri": path of that object, "name": text}, which is '
                      'sent as it is then, with "./" before a path that does not begin with "/" if there is a ":" in its first name; or named fields with these as "blocks" or with "text", and "about": path if the message belongs to an object, such as a workspace of the Terminal: it then contains '
                      'a link to that object. The path is not sent', A_CONTENT)}
MESSAGES = {"since": ("only what came after this time, in seconds since the epoch", or_null(A_TIME)),
            "before": ("only messages that precede the one with this number", or_null(WHOLE)),
            "limit": (f"how many at most, up to {READ_AT_MOST}; {READ} if not given", up_to(READ_AT_MOST))}

# Gives the content of a message of an object, `made(me, fields, given)`.
Made = Callable[[Any, dict[str, Any], list[dict[str, Any]]], dict[str, Any]]


# The order of the messages, from the content of the object they are in.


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
    """The content of an object in which one more message was said."""
    number = own["messages"] + 1
    return own | {"messages": number} | ({"order": _in_runs([number], own["order"])} if "order" in own else {})


def _first(own: dict[str, Any], count: int) -> list[list[int]]:
    """The runs of so many messages from the first."""
    runs = []
    for first, last in placed(own):
        if count <= 0:
            break
        runs.append([first, min(last, first + count - 1)])
        count -= last - first + 1
    return runs


# What the object does in which something is said.


def contained(me: Any, path: Any) -> str:
    """The path from the top level of an object in this one, which the arguments name by its path."""
    found = me.given_path(path) if isinstance(path, str) else None
    if found is None or not found.startswith(me.path() + "/"):
        raise ValueError(f"{me.path()!r} contains no {path!r}")
    return found


def change_message(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Have a message do with itself what the event `CHANGED` says. Gives what happened, None if it was so already."""
    path = contained(me, value["object"])
    change = value["content"] | {"participant": value["participant"]}
    if not me.call(path, "settle", {"change": change}):
        return None
    return {"kind": CHANGED, "object": path, "change": change["change"]}


def create_message(me: Any, made: Made, content: Any, sender: dict[str, str], state: str, event: str | None = None,
                   own: dict[str, Any] | None = None, id: str | None = None) -> tuple[str, dict[str, Any]]:
    """Create a message; with `own` this object is that then, with one message more. `id` is what it is called where it was said, if that is the same for who sent it. Gives the path of the message and the content it has."""
    content = blocks.content_of(content)
    if ABOUT in content:
        _is_there(me, content[ABOUT])
    own = me.content() if own is None else own
    number = own["messages"] + 1
    content, given = attachments.laid_out(content, f"{me.path()}/{number}")
    me.change(remembering(_with_one_more(own), event, str(number)))
    me.create(str(number), made(me, {"sender": sender, "content": content, "time": me.time(), "state": state} | ({} if id is None else {"id": id}), given))
    attachments.create_in(me, str(number), given)
    _point(me, number, content)
    return mine(me, str(number)), content


def keep(me: Any, made: Made, messages: list[dict[str, Any]]) -> list[str]:
    """Create messages that were said before, as they were. Gives the paths of their attachments. Each has its place by its time, after what was said here at the same time. One whose
    event created a message here already is that one."""
    own = me.content()
    messages = sorted((message for message in messages if created_for(own, message.get("event")) is None), key=_time)
    before = own["messages"]
    if not messages:
        return []
    events, found, created = [], [], []
    for number, message in enumerate(messages, before + 1):
        if (event := message.pop("event", None)) is not None:
            events.append([event, str(number)])
        message["content"], given = attachments.laid_out(attachments.as_now(message["content"]), f"{me.path()}/{number}")
        me.create(str(number), made(me, message, given))
        created += attachments.create_in(me, str(number), given)
        found.append((_time(message), number))
    left, later = before, []  # of those that were here only what was said after the first of these has another place
    while left:
        number = number_at(own, left)
        if (time := _time(me.call(mine(me, str(number)), "read"))) <= found[0][0]:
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


def _is_there(me: Any, about: str) -> None:
    """Refuse a message about an object that is not there."""
    if me.path(about) in (None, "/"):
        raise ValueError(f"a message is about an object that is there, not {about!r}")


def _point(me: Any, number: int, content: dict[str, Any]) -> None:
    """Have a message create the link to what it is about. One to what is gone since an earlier world holds the path and leads nowhere."""
    if (about := content.get(ABOUT)) is not None:
        me.call(mine(me, str(number)), "point", {"id": me.id(about) or about})


def read_messages(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last messages, the earliest of them first: at most `limit`, only those after the time `since`, and only
    those that precede the one with the number `before`. `before` in the result is what to give for those that precede
    these, None if there are no more."""
    if unknown := set(arguments) - set(MESSAGES):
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
        message = me.call(mine(me, str(number)), "read")
        if since is not None and (message["time"] is None or message["time"] <= since):
            break
        if len(found) == limit:
            return {"messages": found[::-1], "before": found[-1]["number"]}
        found.append({"number": number} | message)
    return {"messages": found[::-1], "before": None}


# Programs of a message.


@takes()
def read_message(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in me.content().items() if name in READABLE}


def contain_link(me: Any, arguments: dict[str, Any]) -> None:
    """Contain a link to what the message is about."""
    me.create(ABOUT, {"link": arguments["id"]})


def settle(me: Any, arguments: dict[str, Any]) -> Any:
    """What became of a message: of one that was sent out, which stays and is not sent again; or, with a `change`, what was done with it where it was
    said, and then this gives whether it is another now."""
    if attachments.IN_BLOCKS in arguments:
        return attachments.as_now_itself(me, arguments[attachments.IN_BLOCKS])
    own = me.content()
    if "change" in arguments:
        if (new := changed(own, arguments["change"], me.time())) == own:
            return False
        me.change(new)
        return True
    if own["state"] != SENDING:
        raise ValueError(f"the message is not being sent: it is {own['state']}")
    if more := arguments.get("message"):
        own["content"] = _with(own["content"], more)
    reason = arguments["reason"]
    me.change(own | {"state": arguments["state"]} | ({} if reason is None else {"reason": reason}) | ({"id": arguments["id"]} if arguments.get("id") else {}))


def _with(content: dict[str, Any], more: dict[str, Any]) -> dict[str, Any]:
    """A content with what else a platform says that belongs to it. A `text` is how the platform has the words."""
    content = attachments.as_now(content)
    if isinstance(more.get("text"), str) and more["text"] != blocks.text_of(content):
        content = blocks.with_text(content, more["text"])
    return content | {name: value for name, value in more.items() if name != "text"}


def changed(own: dict[str, Any], change: dict[str, Any], time: float) -> dict[str, Any]:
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
