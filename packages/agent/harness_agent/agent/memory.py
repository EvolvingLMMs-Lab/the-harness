"""The memory: an object that the Agent contains. It contains records, each an object with a text and the time it was created, numbered
from 1 in the order they were created."""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

from harness_agent.app.component import ANYONE, having, native, only, takes

NAME = "memory"
FOUND = 20  # records at once, if the caller does not say
FOUND_AT_MOST = 100
LOOKED_AT = 200  # records at most, for one `find`


def content(agent: str) -> dict[str, Any]:
    return {"records": 0} | having(**{name: (native(f"Agent.memory.{name}"), only(agent)) for name in ("create", "find", "read")})


@takes({"text": "what the record says"})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create a record. Gives its path."""
    text = arguments.get("text")
    if set(arguments) != {"text"} or not isinstance(text, str) or not text:
        raise ValueError("a record is created with a text")
    own = me.content()
    name = str(own["records"] + 1)
    me.change(own | {"records": own["records"] + 1})
    me.create(name, {"text": text, "time": me.time()} | having(read=(native("Agent.memory.record.read"), ANYONE)))
    return me.path(name)


@takes(optional={"text": "only records with this in their text, in upper or lower case",
                 "since": "only what was recorded at this time or later, in seconds since the epoch",
                 "until": "only what was recorded at this time or earlier",
                 "before": "only records with a lower number than this",
                 "limit": f"how many at most, up to {FOUND_AT_MOST}; {FOUND} if not given"})
def _find(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last records, the latest of them first. `before` in the result is what to give to look on from there, None if there is no more;
    it can be a number also when few or no records are given, as at most `LOOKED_AT` are looked at."""
    if unknown := set(arguments) - set(_find.parameters):
        raise ValueError(f"records are not found by {', '.join(sorted(unknown))}")
    text, since, until, before = (arguments.get(name) for name in ("text", "since", "until", "before"))
    limit = arguments.get("limit", FOUND)
    if text is not None and not isinstance(text, str):
        raise ValueError("the text is text")
    if any(time is not None and type(time) not in (int, float) for time in (since, until)):
        raise ValueError("since and until are times")
    if before is not None and type(before) is not int:
        raise ValueError("before is the number of a record")
    if type(limit) is not int or not 1 <= limit <= FOUND_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {FOUND_AT_MOST}")
    last = me.content()["records"]
    if before is not None:
        last = min(last, before - 1)
    if until is not None:  # the time of the world goes on, so the records are in the order of their times
        last = bisect_right(range(1, last + 1), until, key=lambda number: me.call(str(number), "read")["time"])
    found: list[dict[str, Any]] = []
    for number in range(last, 0, -1):
        if len(found) == limit or last - number == LOOKED_AT:
            return {"records": found, "before": number + 1}
        record = me.call(str(number), "read")
        if since is not None and record["time"] < since:
            break
        if text is None or text.casefold() in record["text"].casefold():
            found.append({"record": me.path(str(number))} | record)
    return {"records": found, "before": None}


@takes({"record": "the path of the record"})
def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    path = me.path(arguments["record"])
    if path is None or path.rpartition("/")[0] != me.path():
        raise ValueError(f"the memory contains no {arguments['record']!r}")
    return me.call(path, "read")


@takes()
def _read_record(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    own = me.content()
    return {"text": own["text"], "time": own["time"]}


NATIVES = {"Agent.memory.create": _create, "Agent.memory.find": _find, "Agent.memory.read": _read, "Agent.memory.record.read": _read_record}
