"""One wake of the model: it is given the context, calls programs, and is given the context again with what came of the calls, until it asks for
no more.

How a model is asked is not known here. The code that opens the world gives a function, `Ask`."""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from harness_agent.agent.tick import Tick
from harness_agent.world import ModelExecution, Refused, UnfinishedExecution


@dataclass(frozen=True)
class Reply:
    """What the model answers to a context: `calls`, each `{"path", "program", "arguments"}`, to be made in this order; or none. Bytes in the
    arguments are `{"$bytes": base64}`. The `text` it answers besides has no effect."""

    calls: Sequence[Mapping[str, Any]] = ()
    text: str = ""


# `ask(context, on_begin=on_begin)` has the model execute once with the entries of a context (`context`) as its only input, and gives the
# `Reply`. Before it asks the model it has the execution begin at `harness_agent.world.model`, as `Model.complete` does, and gives
# `on_begin` what begins there; it reports there what was used. If the model must not execute it raises, without a call of `on_begin`.
# Until it has either called that or raised, the event that led to the wake waits, so it does nothing before that takes long.
Ask = Callable[..., Reply]

# How a wake ended.
DONE = "done"  # the model asked for no call
STOPPED = "stopped"  # whoever runs the world stopped the model, or the quota ran out while it was executing
FAILED = "failed"  # it was not let execute again, or gave no reply; there is a `reason`
NOT_BEGUN = "not begun"  # the model was not let execute at all
INTERRUPTED = "interrupted"  # the world was closed before the end


@dataclass(eq=False)
class Wake:
    """A wake and what came of it. `calls` are the entries of the context that calls wrote, in their order, whole; `changed` the paths of the
    objects whose content changed by them, or that were created or removed. `tick` has the situation and the nodes that were triggered. `made` has the same calls with their
    paths from the top level, for the record. When it has ended with `DONE`, `grown` is the path of the node that grew from it, None if
    another node handles the situation, and `due` whether the model was due to be woken."""

    tick: Tick
    node: str  # the path of the node that began it
    record: str  # the path of the record of the trigger
    condition: list[dict[str, Any]]  # of that node, as it was when it was triggered
    execution: UnfinishedExecution | None = None
    model_execution: ModelExecution | None = None  # the present or the last one, for `Model.stop`
    begun: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)
    made: list[dict[str, Any]] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    grown: str | None = None
    due: bool | None = None
    ended: str | None = None
    reason: str | None = None

    def told(self) -> dict[str, Any]:
        """The result of the execution, which stays in its record."""
        return {"tick": self.tick.number, "node": self.node, "ended": self.ended, "reason": self.reason, "calls": self.calls,
                "changed": self.changed, "grown": self.grown, "due": self.due}


def given(value: Any) -> Any:
    """A value from the model, which writes JSON, as programs take it."""
    if isinstance(value, list):
        return [given(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {"$bytes"}:
            try:
                return base64.b64decode(value["$bytes"], validate=True)
            except (TypeError, ValueError):
                raise Refused("the bytes are not base64") from None
        return {name: given(item) for name, item in value.items()}
    return value


def shown(value: Any) -> Any:
    """A value of the world as a context can hold it: of bytes the text, or how many there are if they are none."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return f"[{len(value)} bytes]"
    if isinstance(value, list):
        return [shown(item) for item in value]
    if isinstance(value, dict):
        return {name: shown(item) for name, item in value.items()}
    return value
