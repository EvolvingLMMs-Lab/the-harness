"""What passes between the App and the outside of the world, and how a participant is known.

Every value has the same five fields, whichever component it is for or from:

- `component`: the name of the component of the App.
- `kind`: what happened, or what is to be done. Each component has its own kinds, except for the two below.
- `participant`: who it is about, `{"platform": text, "account": text}`; None if nobody.
- `content`: named fields that belong to the kind; None if there are none.
- `object`: the path of the object it is about; None if there is none.

A value that is sent out names in `object` the object that waits to know what became of it. That comes back as an external
event with the same `component` and `object`. Its kind is `SENT` or `NOT_SENT`, the latter with the content
`{"reason": text}`. The browser and the Terminal ask for something that has a result, and have kinds of their own for it.

The program of a component that takes external events gives what happened, `{"kind": kind, "object": path}`: the kind is that
of the event, and the object is what it created or what it is about, None if that is gone. What is in the object is read
there. A program that knows nothing of such an event fails, and the event does not enter.
"""

from __future__ import annotations

import re
from typing import Any

SENT = "sent"
NOT_SENT = "not sent"


def exchanged(component: str, kind: str, *, participant: dict[str, str] | None = None,
              content: dict[str, Any] | None = None, object: str | None = None) -> dict[str, Any]:
    """The value of an external event for a component, or one that a component sends."""
    return {"component": component, "kind": kind, "participant": participant, "content": content, "object": object}


def participant_name(participant: Any) -> str:
    """The name an object about a participant has: `platform:account`, with `%`, `:` and `/` inside either
    written as `%25`, `%3A` and `%2F`. Two participants never have the same one."""
    if not isinstance(participant, dict) or set(participant) != {"platform", "account"}:
        raise ValueError(f"a participant is a platform and an account, not {participant!r}")
    parts = participant["platform"], participant["account"]
    if not all(isinstance(part, str) and part for part in parts):
        raise ValueError("the platform and the account of a participant are text and not empty")
    return ":".join(re.sub("[%:/]", lambda found: f"%{ord(found[0]):02X}", part) for part in parts)
