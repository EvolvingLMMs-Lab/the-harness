"""One wake of the model: it is given the context, calls programs, and is given the context again with what came of the calls, until it asks for
no more.

How a model is asked is not known here. The code that opens the world gives a function, `Ask`."""

from __future__ import annotations

import base64
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from harness_agent.agent.tick import Tick
from harness_agent.world import ModelExecution, Refused, UnfinishedExecution, tokens_of


@dataclass(frozen=True)
class Reply:
    """What the model answers to a context: `calls`, each `{"path", "program", "arguments"}`, to be made in this order; or none. Bytes in the
    arguments are `{"$bytes": base64}`. One the model wrote so that it cannot be made has in `failed` why. The `text` it answers besides
    has no effect in the world; that there was some is recorded."""

    calls: Sequence[Mapping[str, Any]] = ()
    text: str = ""
    other: bool = False  # it gave something besides that is neither a call nor text, such as an image


# `ask(context, on_begin=on_begin, call=call)` has the model execute once with the entries of a context (`context`) as its only input, and
# gives the `Reply`. Before it asks the model it has the execution begin at `harness_agent.world.model`, as `Model.complete` does, and gives
# `on_begin` what begins there; it reports there what was used. If the model must not execute it raises, without a call of `on_begin`.
# `context` is a `fitting.Given`. Before anything of it is sent the `ask` says what the model takes and gives it what `context.for_model(takes)` gives; that can take
# long, so it does that once the execution has begun.
#
# Until it has either called that or raised, the event that led to the wake waits, so it does nothing before that takes long, and takes no
# lock that whoever has the event occur may hold.
#
# A model that is given what its calls return while it executes, as an external agent is, asks with `call`: `call({"path", "program",
# "arguments"})` makes one call and gives the entry that is now in the context (`context.blocks_of`), of which each content is one that the model takes. Any thread can use
# it, and there is one call at a time. Once the wake is to stop or is over it calls nothing, and says so in `failed`. Such an `ask` gives a
# `Reply` without calls in the end. What it does by tools of its own it says with `call.did`, and before `on_begin` it can wait for its turn
# after `call.waits` (`executions.Calling`).
#
# Whether the model has begun is kept in the world as soon as it is known, so it is there however the wake ends. An `ask` says `call.asked()` just before it sends the context
# out: from then on the model counts as begun. It says `call.refused()` if it is certain that the model did not begin with what was sent last, as when that was refused or nothing
# could be reached, and `call.answers()` when something comes back; that a call was used or `ask` returned says that too. What was cut off or stopped before anything came back
# stays as begun: CHOICE, REPLACEABLE, as it cannot be known here, and that the model is woken once more is all that comes of it if it is wrong. An `ask` that raises and has
# not said `call.asked()` had nothing sent.
Ask = Callable[..., Reply]

# How a wake ended.
DONE = "done"  # the model asked for no call
STOPPED = "stopped"  # whoever runs the world stopped the model, or the quota ran out while it was executing
FAILED = "failed"  # it began, and was not let execute again, or gave no reply; there is a `reason`
NOT_BEGUN = "not begun"  # the model did not begin: it was not let execute, or was not reached, or refused what it was sent; there is a `reason`
INTERRUPTED = "interrupted"  # the world was closed before the end


@dataclass(eq=False)
class Wake:
    """A wake and what came of it. `calls` are the entries of the context that calls wrote, in their order, whole; `made` are
    the same with their paths from the top level, for the record, and among them what the model did by tools of its own (`own_tool`), with what that `changed`
    besides objects whose programs it called in `changed_by`; `changed` the paths of the objects whose content changed by them, or that
    were created or removed. `tick` has the situation and the nodes that were triggered. `executed` is whether the model has begun (`Ask`),
    and `open_to_refusal` whether that is still taken back if it refuses. If it has, then when the wake has ended `grown` is the path of the node that grew from it, None if another node handles the
    situation, and `due` whether the model was due to be woken."""

    tick: Tick
    node: str  # the path of the node that began it
    record: str  # the path of the record of the trigger
    condition: list[dict[str, Any]]  # of that node, as it was when it was triggered
    execution: UnfinishedExecution | None = None
    model_executions: list[ModelExecution] = field(default_factory=list, repr=False)  # all of them, the last of which is perhaps going on
    used_before: dict[str, Any] = field(default_factory=dict)  # what is known of what was used when the world was closed (`used`)
    begun: bool = False  # the world let the model execute
    queued: bool = False  # it has to wait for its turn before that, or had to
    executed: bool = False
    open_to_refusal: bool = False
    said: bool = False  # the model gave something that is no call
    takes: Any = None  # what the model is given of what its calls return (`fitting.Takes`), once that is known
    stopping: str = ""  # why it is to stop (`AgentExecutions.stop`)
    over: bool = False  # nothing is called any more
    calling: threading.Lock = field(default_factory=threading.Lock, repr=False)  # held for one call
    calls: list[dict[str, Any]] = field(default_factory=list)
    made: list[dict[str, Any]] = field(default_factory=list)
    changed_by: list[dict[str, Any]] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    grown: str | None = None
    due: bool | None = None
    ended: str | None = None
    reason: str | None = None

    @property
    def model_execution(self) -> ModelExecution | None:
        """The present or the last one."""
        return self.model_executions[-1] if self.model_executions else None

    def used(self) -> dict[str, Any]:
        """The tokens that the model used in this wake up to now, as far as it is known (`tokens_of`)."""
        return tokens_of([self.used_before, *(one.usage for one in list(self.model_executions))])

    def to_stop(self) -> str:
        """Why no execution of the model and no call may follow, "" if one may. Also `Model.stop` of the present or the last one says so."""
        return self.stopping or (self.model_execution.stopped if self.model_execution is not None else "")

    def told(self) -> dict[str, Any]:
        """The result of the execution, which stays in its record."""
        from harness_agent.agent.context import for_record

        return {"tick": self.tick.number, "node": self.node, "ended": self.ended, "reason": self.reason, "calls": [for_record(one) for one in self.calls],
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

