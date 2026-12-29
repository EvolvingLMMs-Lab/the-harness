"""What passes between the App and the outside of the world, and how a participant is known.

Every value has the same fields, whichever component it is for or from:

- `component`: the name of the component of the App.
- `kind`: what happened, or what is to be done. Each component has its own kinds, except for the two below.
- `participant`: who it is about, `{"platform": text, "account": text}`; None if nobody.
- `content`: named fields that belong to the kind; None if there are none.
- `object`: the path of the object it is about; None if there is none.
- `id`: only if there is one, what the platform calls this event. A platform can hand on an event more than once, when it had
  no answer or was connected again. One with the same `kind`, `participant` and `id` as before is the same event: it enters,
  and nothing is created for it again. One without an `id` is always another.

A value that is sent out names in `object` the object that waits to know what became of it. That comes back as an external
event with the same `component` and `object`. Its kind is `SENT` or `NOT_SENT`, the latter with the content
`{"reason": text}`. The browser and the Terminal ask for something that has a result, and have kinds of their own for it.

The program of a component that takes external events gives what happened, `{"kind": kind, "object": path}`: the kind is that
of the event, and the object is what it created or what it is about, None if that is gone. What is in the object is read
there. A program that knows nothing of such an event fails, and the event does not enter.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from harness_agent.app.component import mine
from harness_agent.world.parameters import A_TEXT, fields_of

SENT = "sent"
NOT_SENT = "not sent"

EVENTS_KEPT = 256  # what an object remembers of the events it created something for; a platform repeats what is recent


def exchanged(component: str, kind: str, *, participant: dict[str, str] | None = None,
              content: dict[str, Any] | None = None, object: str | None = None, id: str | None = None) -> dict[str, Any]:
    """The value of an external event for a component, or one that a component sends."""
    value = {"component": component, "kind": kind, "participant": participant, "content": content, "object": object}
    return value if id is None else value | {"id": id}


# An object whose components are numbered remembers in its own content, as `events`, for which event it created which of
# them last. So a repeated event is found without reading a component, and the content stays of a limited size.


def event_key(value: dict[str, Any]) -> str | None:
    """What the event with this value is remembered by, of the same length for all; None if it has no `id`."""
    if (id := value.get("id")) is None:
        return None
    if not isinstance(id, str) or not id:
        raise ValueError(f"the id of an event is text and not empty, not {id!r}")
    event = json.dumps([value["kind"], participant_name(value["participant"]), id])
    return hashlib.blake2b(event.encode(), digest_size=16).hexdigest()


def created_for(content: dict[str, Any], key: str | None) -> str | None:
    """The name of what an object with this content created for an event; None if it does not remember one."""
    return None if key is None else next((name for known, name in content.get("events", ()) if known == key), None)


def remembering(content: dict[str, Any], key: str | None, name: str) -> dict[str, Any]:
    """The content of an object that creates something with this name for an event."""
    return content if key is None else content | {"events": [*content.get("events", ()), [key, name]][-EVENTS_KEPT:]}


A_PARTICIPANT = fields_of(platform=A_TEXT, account=A_TEXT) | {"format": "participant"}  # how a program says that it takes one (`harness_agent.world.parameters`)


def once(me: Any, event: str | None, create: Callable[[], str]) -> str | None:
    """The path of what `create` creates in this object for an event, and gives the path of. For the same event nothing is created again; if it was removed since, that
    stays so, and there is none."""
    if name := created_for(me.content(), event):
        return me.path(mine(me, name))
    path = create()
    me.change(remembering(me.content(), event, path.rpartition("/")[2]))
    return path


def is_participant(value: Any) -> bool:
    """Whether a value names a participant. An object of the world, `{"object": path}`, is none."""
    return isinstance(value, dict) and set(value) == {"platform", "account"} and all(isinstance(part, str) and part for part in value.values())


def participant_name(participant: Any) -> str:
    """The name an object about a participant has: `platform:account`, with `%`, `:` and `/` inside either
    written as `%25`, `%3A` and `%2F`. Two participants never have the same one."""
    if not isinstance(participant, dict) or set(participant) != {"platform", "account"}:
        raise ValueError(f"a participant is a platform and an account, not {participant!r}")
    parts = participant["platform"], participant["account"]
    if not all(isinstance(part, str) and part for part in parts):
        raise ValueError("the platform and the account of a participant are text and not empty")
    return ":".join(re.sub("[%:/]", lambda found: f"%{ord(found[0]):02X}", part) for part in parts)
