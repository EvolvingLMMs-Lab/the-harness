"""The Agent as a world begins with it: its content, its own programs, and the three objects it contains, the behavior tree, the blackboard
and the memory.

It creates them by `start`, which is executed when the world begins. The Agent of a world that began with an earlier one becomes this one by
`renew`, once: `renewed` has it executed.

Its programs are for itself, whether a node calls them or the model does, and no other object may call them. `tick` is executed for the
events the Agent waits for: an external event, a clock event, and a signal that arrives at its current location, but for those of the
Agent itself and of what it contains. What comes by one change of the world has it executed once
(`situation`). It only says that it goes on; the walk is done by whoever is handed the execution
(`executions`). `measure`, `trigger`, `wake`, `conclude`, `determine` and `split` are steps of that."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from harness_agent.agent import adjacent, behavior_tree, blackboard, context, memory, situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.adjacent import LISTED
from harness_agent.agent.context import ANSWERED, CONTEXTS, TICK, TICKS
from harness_agent.agent.nodes import CONCLUDE, DETERMINE, MEASURE, SPLIT, TRIGGER, WAKE
from harness_agent.app.component import NOBODY, InitialAgent, having, native, only, takes
from harness_agent.app.consent import RENEWED
from harness_agent.app.participants import participant_of
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, World, WorldError
from harness_agent.world.programs import shortened

START = "start"
RENEW = "renew"
CREATE = "create"
# What whoever has a world begin gives the Agent, the arguments of `renew` and until `start` has made records of them fields of the content: a
# text that the first node writes to the context of each wake, and what the Agent had recorded before it had this memory, `[{"text", "time"}, ...]`.
FIRST_RECORD = "first_record"
EARLIER_RECORDS = "earlier_records"

# CHOICE, REPLACEABLE: seconds from one clock event the Agent waits for to the next. Not measured.
CLOCK_INTERVAL = 3600.0


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    me.create(behavior_tree.NAME, behavior_tree.content(me.id()))
    me.create(blackboard.NAME, blackboard.content(me.id()))
    me.create(memory.NAME, memory.content(me.id()))
    own = me.content()
    text, earlier = own.pop(FIRST_RECORD, None), own.pop(EARLIER_RECORDS, None)
    if earlier:
        me.call(memory.NAME, "keep", {"records": earlier})
    me.call(behavior_tree.NAME, "plant", {} if text is None else {"record": me.call(memory.NAME, "create", {"text": text})})
    permissions = {name: rule if name in (START, TICK) else rule | {me.id(): True} for name, rule in own["permissions"].items()}
    me.change(own | {"permissions": permissions})
    me.wait(EXTERNAL_EVENT, TICK, together=True)
    me.wait(SIGNAL, TICK, without=".", together=True)
    me.wait(CLOCK_EVENT, TICK, time=me.time() + CLOCK_INTERVAL, together=True)


def _renew(me: Any, arguments: dict[str, Any]) -> None:
    """The Agent of an earlier version becomes this one, as if a world began with it and with what is given. Of what it was only its current
    location stays."""
    for wait in me.content().get("waits", []):
        me.cancel_wait(**wait)
    me.change(_content("") | arguments | {name: value for name, value in me.content().items() if name in ("waits", "location")})
    _start(me, {})


def renewed(world: World, given: Callable[[], dict[str, Any]] = dict) -> bool:
    """Have the Agent of a world that began with one of an earlier version become this one, with what is `given` (`beginning`). That is one
    change of the world, and is done once. The earlier one did all it did by the execution of `start`, which goes on until it has executed
    this. Whether it was done now."""
    agent = world.resolve(f"/{InitialAgent.name}")
    left = [one for one in world.unfinished() if one.object == agent and one.record.program not in (TICK, WAKE)]
    earlier = TICK not in world.content(agent)["programs"]
    if earlier:
        start = next((one for one in left if one.record.program == START), None)
        if start is None:
            raise WorldError("the Agent is of an earlier version and has no execution that goes on")
        start.revise(lambda own: own | {"programs": own["programs"] | {RENEW: native(f"Agent.{RENEW}")},
                                        "permissions": own["permissions"] | {RENEW: only(agent.id)}})
        start.call(".", RENEW, given())
    for one in left:
        one.end()
    return earlier


def _tick(me: Any, arguments: dict[str, Any]) -> None:
    for one in arguments["events"]:
        if one["event"] == CLOCK_EVENT:
            me.wait(CLOCK_EVENT, TICK, time=one["value"] + CLOCK_INTERVAL, together=True)
        elif one["event"] == EXTERNAL_EVENT and one["value"]["kind"] == RENEWED:
            _gain(me, CREATE)
    event = next((one["value"] for one in arguments["events"] if one["event"] == EXTERNAL_EVENT), None)
    me.change(context.of_tick(me.content(), me.execution()["number"], event=event))
    me.go_on([situation.of_event(one["event"], one["value"]) for one in arguments["events"]])


def _measure(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Measure, and write all of it to the blackboard: all that
    `came` and led to the tick, the clock, the remaining quota, the strongest signal at the current location, and the `signals` that are asked
    for by the paths of their objects, those of them that are received there. Gives what is on the blackboard. The calls that each of the `wakes`
    in progress has made so far, and the participant that the cause is of, are kept beside it, for what is written to a context and to the records."""
    number, caused = only_in(me, me.id(), TICK), situation.caused(arguments["came"])
    event = me.content().get(TICKS, {}).get(str(number), {}).get("event") or {}
    of = event.get("participant") or _participant(me, arguments["came"][caused]["object"])
    me.change(context.of_tick(me.content(), number, wakes=arguments.get("wakes", {}), participant=of))
    items = [*arguments["came"], situation.item(situation.CLOCK, me.time())]
    if (left := me.remaining()) is not None:
        items.append(situation.item(situation.QUOTA, left))
    here = me.location()
    if (strongest := _strongest(me)) is not None:
        items.append(situation.item(situation.STRONGEST, strongest["strength"], strongest["object"]["path"]))
    for path in arguments["signals"]:
        if me.path(path) is not None and (strength := me.received(path, here)) > 0:
            items.append(situation.item(situation.RECEIVED, strength, path))
    found = {"items": items, "cause": caused}
    me.call(blackboard.NAME, "write", found)
    return found


def _participant(me: Any, path: str | None) -> dict[str, str] | None:
    """The participant that an object is of. Only what is in the App is of one."""
    return participant_of(me, path) if path is not None and path.startswith(memory.APP) else None


def _strongest(me: Any) -> dict[str, Any] | None:
    """The strongest signal received at the current location that is not of the Agent itself or of what it contains."""
    own, offset = me.path(), 0
    while page := me.signals(limit=LISTED, offset=offset):
        for one in page:
            if not f"{one['object']['path']}/".startswith(f"{own}/"):
                return one
        offset += len(page)
    return None


def _trigger(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """A `node` is triggered: it is recorded, and its thresholds change. Gives the path of the `record`, and the `condition` as it was."""
    tick = only_in(me, me.id(), TICK)
    record = me.call(memory.NAME, "record", {"node": arguments["node"], "tick": tick, "situation": me.call(blackboard.NAME, "read"),
                                             "participant": me.content().get(TICKS, {}).get(str(tick), {}).get("participant")})
    return {"record": record, "condition": me.call(arguments["node"], "trigger", {"record": record})}


def _conclude(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """What a trigger led to is over: its `result` goes into the `record`. For a wake there is more, in this order: with `grown` a node grows
    (`behavior_tree`), or if it names a node as `again`, that one has the given `condition` from now on; with `settled` it is judged whether
    the model was due to be woken, and the thresholds of the `node` that woke it change; and after the record the context of the wake is
    dropped. The model was due if and only if by its calls something `changed`, or a node grew or got another condition in place of that.
    All of it is one change of the world, or none of it if the tree has changed meanwhile: then this gives None.

    Without a `result` nothing is over: a wake is about to begin, and what the node read for its context of what came goes into the record."""
    number = only_in(me, me.id(), TICK, WAKE)
    if "result" not in arguments:
        if came := me.content().get(TICKS, {}).get(str(number), {}).get("came"):
            me.call(arguments["record"], "complete", {"came": shortened(came)})
        return None
    result, grown = arguments["result"], None
    if arguments.get("grown") is not None:
        grown = _again(me, **arguments["grown"]) if "again" in arguments["grown"] else me.call(behavior_tree.NAME, "grow", arguments["grown"])
        if grown is None:
            return None
    if arguments.get("settled"):
        due = arguments["changed"] or grown is not None
        me.call(arguments["node"], "settle", {"due": due})
        result = result | {"due": due}
    changed = dict.fromkeys(path for one in result.get("changed_by", ()) for how in memory.CHANGES for path in one.get(how, ()))
    participants = [of for path in changed if (of := _participant(me, path)) is not None]
    if participants:
        result = result | {"participants": [one for place, one in enumerate(participants) if one not in participants[:place]]}
    me.call(arguments["record"], "complete", {"result": result})
    me.call(memory.NAME, "record", {"completed": arguments["record"]})
    if str(number) in me.content()[CONTEXTS] and me.execution()["cause"]["program"] == WAKE:
        me.change(context.drop(me.content(), number))
    return {"grown": grown, "due": result.get("due")}


def _again(me: Any, again: str, condition: list[dict[str, Any]], beside: list[str]) -> str | None:
    """As `grow` of the behavior tree, for a node that is there."""
    [root] = me.components(behavior_tree.NAME)
    if me.call(f"{behavior_tree.NAME}/{root}", "read")["children"] != beside:
        return None
    me.call(again, "determine", {"condition": condition})
    return again


def _determine(me: Any, arguments: dict[str, Any]) -> None:
    """The `condition` of a `node` is determined anew. Or it is of a world that began with an earlier version, and gets the calls `before` it wakes
    the model that it has now; this Agent gets the programs that these call."""
    only_in(me, me.id(), TICK, WAKE)
    if "before" in arguments:
        own = me.content()
        new = {call["program"] for call in arguments["before"]} & set(context.PROGRAMS) - set(own["programs"])
        if new:
            me.change(own | {"programs": own["programs"] | {name: native(f"Agent.{name}") for name in new},
                             "permissions": own["permissions"] | {name: only(me.id()) for name in new}})
        me.call(arguments["node"], "determine", {"before": arguments["before"]})
        return
    me.call(arguments["node"], "determine", {"condition": arguments["condition"]})


def _split(me: Any, arguments: dict[str, Any]) -> None:
    """A `node` is split into the given `children`."""
    only_in(me, me.id(), TICK, WAKE)
    me.call(arguments["node"], "split", {"children": arguments["children"]})


def _wake(me: Any, arguments: dict[str, Any]) -> None:
    """Begin a wake, with the context that the node has written."""
    tick = only_in(me, me.id(), TICK)
    me.change(context.take(me.content(), tick, me.execution()["number"]))
    me.go_on({"tick": tick, "node": arguments["node"], "record": arguments["record"], "condition": arguments["condition"]})


def _gain(me: Any, program: str) -> None:
    """The Agent of a world that began before it had a program gets that one, and stays as it is otherwise."""
    own = me.content()
    if program not in own["programs"]:
        me.change(own | {"programs": own["programs"] | {program: native(f"Agent.{program}")}, "permissions": own["permissions"] | {program: only(me.id())}})


@takes({"name": "of the object, which is at the top level then"},
       {"content": "named fields, what the object is to hold. `programs` among them are its programs by their names, each the text of Python source that "
                   "defines `run(me, arguments)`, and `parameters` says what they take. `permissions` says who may call them, "
                   '`{program: {id of an object, "." for the object itself, or "*" for all others: true or false}}`; without it every object may call all of them'})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create an object. Gives its path."""
    if unknown := set(arguments) - set(_create.parameters):
        raise ValueError(f"an object is not created with {', '.join(sorted(unknown))}")
    me.create_at_top_level(arguments["name"], arguments.get("content"))
    return me.path(f"/{arguments['name']}")


@takes({"step": "the name of an object at the current location, or `..` for what contains the current location"})
def _move(me: Any, arguments: dict[str, Any]) -> str:
    """Move the Agent by one step. Gives its current location."""
    return me.move(arguments["step"])


_PROGRAMS = {START: _start, TICK: _tick, MEASURE: _measure, TRIGGER: _trigger, WAKE: _wake, CONCLUDE: _conclude, DETERMINE: _determine, SPLIT: _split,
             CREATE: _create, "move": _move, "adjacent_objects": adjacent.adjacent_objects} | context.PROGRAMS


def _content(_app: str) -> dict[str, Any]:
    # The Agent has no id yet by which the permissions could name it: `start` adds it.
    return {"startup": START, CONTEXTS: {}, ANSWERED: [], TICKS: {}} | having(**{name: (native(f"Agent.{name}"), NOBODY) for name in _PROGRAMS})


INITIAL_AGENT = InitialAgent(_content, {f"Agent.{name}": program for name, program in (_PROGRAMS | {RENEW: _renew}).items()}
                             | behavior_tree.NATIVES | blackboard.NATIVES | memory.NATIVES)


def beginning(text: str | None = None, records: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """What an Agent begins with. A `text` becomes a record of its memory, and the node there is at the beginning writes that record to the
    context of each wake. The `records`, each with a `text` and a `time`, are what it had recorded before: of
    these a node writes only what `write_records` finds, as of all others."""
    records = list(records)
    return ({FIRST_RECORD: text} if text else {}) | ({EARLIER_RECORDS: records} if records else {})


def initial_agent(given: dict[str, Any]) -> InitialAgent:
    """The Agent of a world that is to begin, with what is given (`beginning`)."""
    return InitialAgent(lambda app: _content(app) | given, INITIAL_AGENT.natives)
