"""How the behavior tree changes by itself: the node that grows from a wake.

What is computed here only reads. The changes are made by a program of the behavior tree (`behavior_tree`).

Growth. When a wake ends, its situation is judged by the tree as it is then. If a node other than the last of the root handles it, nothing
grows. Else a leaf does, whose condition covers this one situation: the item that caused the tick, and which object it is about.

CHOICES, REPLACEABLE, all of them here:
- what the condition names of the object that the cause is about (`named`);
- that a node grown from a clock event also judges which signal is the strongest (`grown`);
- what a grown node does: nothing if the model asked for no call, and else the same as the last node of the root;
- the number below, which was not measured."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from harness_agent.agent import nodes, situation, thresholds
from harness_agent.agent.tick import FAILURE, SUCCESS, Node, walk
from harness_agent.agent.wake import Wake
from harness_agent.world import CLOCK_EVENT, World

JUST_CREATED = 600.0  # seconds before the tick


# Growth.


def handled(root: Node, now: dict[str, Any]) -> bool:
    """Whether a node other than the last of the root handles a situation: whether the walk of the others, if what they do succeeded, would
    end before it comes to the last."""
    others = replace(root, children=root.children[:-1])
    return walk(others, now, lambda _node, inside: SUCCESS if inside is None else inside()) != FAILURE


def grown(world: World, wake: Wake, root: Node) -> dict[str, Any]:
    """The leaf that grows from a wake. Its thresholds are inherited from the node that woke the model, as they were when it was triggered."""
    now, source = wake.tick.situation, wake.condition[0]

    def judgment(what: str, value: float, number: int, **about: Any) -> dict[str, Any]:
        threshold = thresholds.inherited(source["threshold"], nodes.kind_of(source), (what, thresholds.NOT_BELOW),
                                         world.drawn(f"{wake.record} {number}"), [value])
        return {"item": {"what": what} | about, "direction": thresholds.NOT_BELOW, "threshold": threshold}

    cause = situation.cause(now)
    condition = [judgment(cause["what"], cause["value"], 0, **named(world, wake, cause["object"]), cause=True)]
    if cause["what"] == CLOCK_EVENT:  # it is about no object, and with this alone nothing would be done for any clock event anywhere
        condition += [judgment(one["what"], one["value"], 1, object=one["object"]) for one in situation.found(now, situation.STRONGEST)]
    return {"kind": nodes.LEAF, "condition": condition, "action": root.children[-1].action if wake.calls else {"kind": nodes.NOTHING}}


def named(world: World, wake: Wake, path: str | None) -> dict[str, Any]:
    """How the condition names the object that the cause is about. An object that was created just before the tick is one of those that come
    anew each time, as the messages of a conversation do; no other situation would be about it. So what contains it is named, and the
    condition covers what is in there. Any other object is named itself."""
    if path is None or not _just_created(world, wake, path):
        return {"object": path}
    return {"in": situation.container(path)}


def _just_created(world: World, wake: Wake, path: str) -> bool:
    tick = wake.tick.execution.record
    for execution in world.executions(before=tick.number, latest_first=True):
        if execution.time < tick.time - JUST_CREATED:
            return False
        if any(change.how == "created" and change.path == path for change in execution.changed):
            return True
    return False
