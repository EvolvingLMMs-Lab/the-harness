"""The Agent as a world begins with it: an object with its content and its own programs, which contains the behavior tree, the blackboard
and the memory, and besides these what it wears, its look among it (`accessories`).

It creates them by `start`, which is executed when the world begins. The Agent of a world that began with an earlier one becomes this one by
`renew`, once: `renewed` has it executed.

Its programs are for itself, whether a node calls them or the model does. At first no other object may call them, but for the App those by which what it wears comes and goes. Who may is for the
Agent to say, by `permit`. `tick` is executed for the
events the Agent waits for: an external event, a clock event at each interval, and a signal that arrives at its current location, but for those of the
Agent itself and of what it contains. If it is a clock event, the walk would trigger no node, and nothing is new of what the nodes are running with, `tick` changes nothing and does not go on (`_has_something_to_do`); so what is there all the time,
as a signal is, has a node that waits for it triggered at the next one. What comes by one change of the world has it executed once, and it calls itself for what of that is for another
tick (`executions`). It only says that it goes on; the walk is done by whoever is handed the execution
(`executions`), and so are the calls of `call_in_order`. `measure`, `trigger`, `wake`, `conclude`, `determine` and `split` are steps of that."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from harness_agent.world import blocks
from harness_agent.agent import accessories, adjacent, behavior_tree, blackboard, context, memory, situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.context import CONTEXTS, EXECUTED, OWN_TOOLS, QUEUED, TICKS
from harness_agent.agent.nodes import CONCLUDE, DETERMINE, IN_ORDER, MEASURE, SPLIT, TICK, TRIGGER, WAKE
from harness_agent.agent.tick import GOING_ON, RUNNING, Waited, Written, awaited, begins, in_progress, signals_asked_for, written_tree
from harness_agent.app.component import NOBODY, InitialAgent, having, mine, native, only, takes
from harness_agent.app.consent import RENEWED
from harness_agent.app.given import unused
from harness_agent.app.installing import APP
from harness_agent.app.participants import participant_of
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, SIGNAL, Event, World, WorldError, WorldObject
from harness_agent.world.backends import ANY, held_by
from harness_agent.world.programs import shortened, sizes_for_bytes

START = "start"
RENEW = "renew"
CREATE = "create"
PERMIT = "permit"
# What whoever has a world begin gives the Agent, the arguments of `renew` and until `start` has made objects of them fields of the content: a
# text that a node of its own writes to the context of each wake, what the Agent had recorded before it had this memory, `[{"text", "time"}, ...]`,
# and what it wears, `[{"name", "content"}, ...]`.
FIRST_RECORD = "first_record"
EARLIER_RECORDS = "earlier_records"
ACCESSORIES = "accessories"
# In the content of the Agent: up to which version it and its nodes were brought (`executions`). What a version brings is brought to a world once: what
# is changed or removed after that is not put back. A world begins with all of it.
BROUGHT = "brought"
VERSION = 10

# CHOICE, REPLACEABLE: seconds from one clock event the Agent waits for to the next. One in which nothing is to be done takes some milliseconds and writes nothing.
CLOCK_INTERVAL = 1.0


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    me.create(behavior_tree.NAME, behavior_tree.content(me.id()))
    me.create(blackboard.NAME, blackboard.content(me.id()))
    me.create(memory.NAME, memory.content(me.id()))
    own = me.content()
    text, earlier, worn = own.pop(FIRST_RECORD, None), own.pop(EARLIER_RECORDS, None), own.pop(ACCESSORIES, ())
    accessories.create(me, worn)
    if earlier:
        me.call(mine(me, memory.NAME), "keep", {"records": earlier})
    me.call(mine(me, behavior_tree.NAME), "plant", {} if text is None else {"record": me.call(mine(me, memory.NAME), "create", {"text": text})})
    permissions = {name: rule if name == START else rule | {me.id(): True} for name, rule in own["permissions"].items()}
    me.change(own | {"permissions": permissions})
    me.wait(EXTERNAL_EVENT, TICK, together=True)
    me.wait(SIGNAL, TICK, without=me.path(), together=True)
    _wait_for_the_clock(me)


def _wait_for_the_clock(me: Any) -> None:
    """From now on the Agent waits for one time of the clock after another, at the present interval, whatever it waited for before."""
    for wait in me.content().get("waits", []):
        if wait["event"] == CLOCK_EVENT and wait["program"] == TICK:
            me.cancel_wait(**wait)
    me.wait(CLOCK_EVENT, TICK, time=me.time() + CLOCK_INTERVAL, together=True, every=CLOCK_INTERVAL)


def _renew(me: Any, arguments: dict[str, Any]) -> None:
    """The Agent of an earlier version becomes this one, as if a world began with it and with what is given. Of what it was only its current
    location stays."""
    for wait in me.content().get("waits", []):
        me.cancel_wait(**wait)
    me.change(_content(me.id(f"/{APP}")) | arguments | {name: value for name, value in me.content().items() if name in ("waits", "location")})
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
        start.call(world.path(agent), RENEW, given())
    for one in left:
        one.end()
    return earlier


def _has_something_to_do(me: Any) -> bool:
    """Whether a tick in which nothing came would trigger a node, or has to bring the Agent of an earlier version to this one, or changes what is kept of the nodes that are running (`GOING_ON`): an execution
    that one waits for has ended, or a leaf is to be stopped, or to be waited for again. This only reads, by the same measures and the same walk as the tick.
    It is asked each second. The tree and the signals are read again only when the world has changed."""
    world = me.world

    def read() -> tuple[WorldObject, bool, Written, list[dict[str, Any]], Waited]:
        agent = world.resolve(me.path())
        written = written_tree(world, world.resolve(behavior_tree.NAME, agent))
        own = me.content()
        going_on = own.get(GOING_ON, {})
        waited = awaited(world, going_on, written.tree)
        goes_on = len(waited) == len(going_on) and all(one.returns == RUNNING for one in waited.values())
        return agent, own.get(BROUGHT, 0) >= VERSION and goes_on, written, blackboard.signals(me, blackboard.received(me, signals_asked_for(written.tree), me.location())), waited

    agent, is_as_kept, written, signals, waited = world.read_once("Agent", read)
    if not is_as_kept:
        return True
    returned: dict[str, str] = {}
    return begins(written.at(world.time()).root, {"items": [*blackboard.always(me), *signals]}, lambda node: in_progress(world, agent, node, nothing_came=True), waited, returned) or any(
        one.stopped == (returned.get(path) == RUNNING) for path, one in waited.items())


def _tick(me: Any, arguments: dict[str, Any]) -> int | None:
    """What came goes on as a tick, an item for each. A clock event is none, and if there is nothing to do by it the execution is over, without a number. The Agent calls this in a tick for the rest of what came by one change (`executions`); then the external event is as the
    first of these ticks was given it. Gives the number of the execution."""
    events, number, cause = [one for one in arguments["events"] if one["event"] != CLOCK_EVENT], me.execution()["number"], me.execution()["cause"]
    if not events and not _has_something_to_do(me):
        return None
    if cause["kind"] == "call":
        before = me.content()[TICKS][str(only_in(me, me.id(), TICK))]
        # From now on this one has the rest, however the other ends.
        me.change(context.of_tick(context.of_tick(me.content(), cause["number"], rest=[]), number, **{name: before.get(name) for name in ("event", "since", "at", "received", "created")}))
    else:
        for one in events:
            if one["event"] == EXTERNAL_EVENT and one["value"]["kind"] == RENEWED:
                _gain(me, CREATE)
        event = sizes_for_bytes(next((one["value"] for one in events if one["event"] == EXTERNAL_EVENT), None))
        # What has arrived did so at one location. All that is received there is kept with it: the Agent can be at another one when the tick is walked.
        arrived = {one["value"]["object"]["path"]: one["value"]["strength"] for one in events if one["event"] == SIGNAL}
        at = next((one["value"].get("at") for one in events if one["event"] == SIGNAL), None)
        received = _received_at(me, at) | arrived if at is not None else None
        # By these it is found what of it a wake in progress brought about (`executions`). There is a context of each until it ends.
        created = [one["value"]["object"]["path"] for one in events if one["event"] == SIGNAL and one["value"].get("created")]
        during = sorted(map(int, me.content()[CONTEXTS]))
        me.change(context.of_tick(me.content(), number, event=event, since=number, at=at, received=received, created=created, during=during))
    me.go_on([situation.of_event(one["event"], one["value"], one["id"] if "id" in one else _id_in_the_event(me, one["value"]) if one["event"] == EXTERNAL_EVENT else None) for one in events])
    return number


def _id_in_the_event(me: Any, value: dict[str, Any]) -> str | None:
    """The id of the object that an external event is about, also if that was removed by the event; None if it is about none, or there was none at that path."""
    if (path := value["object"]) is None or (id := me.id(path)) is not None:
        return None if path is None else id
    for one in me.world.executions(before=me.execution()["number"], latest_first=True):
        if (gone := next((change.object.id for change in one.changed if change.how == "removed" and change.path == path), None)) is not None:
            return gone
        if isinstance(one.cause, Event) and one.path == f"/{APP}":  # the first of that change
            break
    return None


def _received_at(me: Any, location: str) -> dict[str, float]:
    if me.path(location) is None:  # it is gone
        return {}
    return blackboard.received(me, signals_asked_for(written_tree(me.world, me.world.resolve(mine(me, behavior_tree.NAME))).tree), location)


def _measure(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Write all that is measured to the blackboard: what `came` and this tick is for, and the `quantities` there are besides (`blackboard.quantities`), as they were measured in
    this step. Gives what is on the blackboard. The calls that each of the `wakes` in progress has made so far, and the participants that what came is of, are kept beside it, for
    what is written to a context and to the records; and the `rest` of what came, for when this tick is cut short."""
    number, came = only_in(me, me.id(), TICK), arguments["came"]
    event = me.content().get(TICKS, {}).get(str(number), {}).get("event") or {}
    of = [(one["what"].startswith(situation.EXTERNAL) and event.get("participant")) or _participant(me, one["object"]) for one in came]
    me.change(context.of_tick(me.content(), number, wakes=arguments.get("wakes", {}), rest=arguments.get("rest", []),
                              participants=[one for place, one in enumerate(of) if one is not None and one not in of[:place]]))
    found = {"items": [*came, *arguments.get("quantities", [])]}
    me.call(mine(me, blackboard.NAME), "write", found)
    return found


def _participant(me: Any, path: str | None) -> dict[str, str] | None:
    """The participant that an object is of. Only what is in the App is of one."""
    return participant_of(me, path) if path is not None and path.startswith(memory.APP) else None


def _trigger(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """A `node` is triggered: it is recorded, and its thresholds change. Gives the path of the `record`, and the `condition` as it was."""
    tick = only_in(me, me.id(), TICK)
    of = me.content().get(TICKS, {}).get(str(tick), {}).get("participants") or [None]
    record = me.call(mine(me, memory.NAME), "record", {"node": arguments["node"], "tick": tick, "situation": me.call(mine(me, blackboard.NAME), "read"),
                                             "participant": of[0] if len(of) == 1 else of})
    return {"record": record, "condition": me.call(arguments["node"], "trigger", {"record": record})}


def _conclude(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """What a trigger led to is over: its `result` goes into the `record`. For a wake there is more, in this order: with `grown` its `nodes` grow
    (`behavior_tree`), and those that are to be determined `again` have the given `condition` from now on; with `settled` it is judged whether
    the model was due to be woken, and the thresholds of the `node` that woke it change, by its `condition` when it was triggered; and after the record the context of the wake is
    dropped. The model was due if and only if by its calls something `changed`, or a node grew or got another condition in place of that.
    All of it is one change of the world, or none of it if the tree has changed meanwhile: then this gives None. If the `node` is gone, or contains others now and has no
    condition, there is no threshold of it to change, and all else is done.

    Without a `result` nothing is over: a wake is about to begin, and what the node read for its context of what came goes into the record."""
    number = only_in(me, me.id(), TICK, WAKE)
    if "read" in arguments:  # what a program read out of contents that came: the beginning of each goes to where the record has that content
        came = me.call(arguments["record"], "read").get("came", [])
        for one in came:
            one["content"] = blocks.replaced(one.get("content", []), lambda block: [block, *(
                [{"type": "resource", "resource": {"uri": block["uri"], "mimeType": "text/plain", "text": arguments["read"][block["uri"]]}}]
                if block["type"] == "resource_link" and arguments["read"].get(block["uri"]) else [])])
        me.call(arguments["record"], "complete", {"came": shortened(came)})
        return None
    if "result" not in arguments:
        if came := me.content().get(TICKS, {}).get(str(number), {}).get("came"):
            me.call(arguments["record"], "complete", {"came": shortened(came)})
        return None
    result, grown, grows = arguments["result"], [], arguments.get("grown")
    # What grows, or that nothing does, was found by reading the tree. If that was rewritten since, or there are other nodes in it now, it is found again.
    if not _is_as_read(me, arguments):
        return None
    if grows is not None:
        if me.call(grows["under"], "read")["children"] != grows["beside"]:
            return None
        for one in grows["again"]:
            me.call(one["node"], "determine", {"condition": one["condition"]})
        grown = [*(one["node"] for one in grows["again"]),
                 *(me.call(mine(me, behavior_tree.NAME), "grow", {name: grows[name] for name in ("nodes", "under")}) if grows["nodes"] else ())]
    if arguments.get("settled"):
        due = arguments["changed"] or bool(grown)
        if me.path(arguments["node"]) is not None:
            me.call(arguments["node"], "settle", {"due": due, "condition": arguments["condition"]})
        result = result | {"due": due}
    changed = dict.fromkeys(path for one in result.get("changed_by", ()) for how in memory.CHANGES for path in one.get(how, ()))
    participants = [of for path in changed if (of := _participant(me, path)) is not None]
    if participants:
        result = result | {"participants": [one for place, one in enumerate(participants) if one not in participants[:place]]}
    me.call(arguments["record"], "complete", {"result": result})
    me.call(mine(me, memory.NAME), "record", {"completed": arguments["record"]})
    if str(number) in me.content()[CONTEXTS] and me.execution()["cause"]["program"] == WAKE:
        me.change(context.drop(me.content(), number))
    return {"grown": grown, "due": result.get("due")}


def _is_as_read(me: Any, arguments: dict[str, Any]) -> bool:
    """Whether the behavior tree was not rewritten since it was read, when that had been done as many times as `rewrites` says."""
    rewrites = arguments.get(behavior_tree.REWRITES)
    return rewrites is None or me.call(mine(me, behavior_tree.NAME), "grow", {"nodes": [], behavior_tree.REWRITES: rewrites}) is not None


def _determine(me: Any, arguments: dict[str, Any]) -> bool:
    """The `condition` of a `node` is determined anew. Or it is of a world that began with an earlier version, and gets the calls `before` it wakes
    the model that it has now. Without a node it is this Agent that gets what it has now: the programs that nodes call, those of the tree and of its `nodes`, and the node that
    writes the `record` it had at the beginning; or it is written up to which version all was `brought`, and with that the
    node for what a wake in progress brought about comes first in the Selector at the path `under`, or the Agent gets the programs for what it wears and `permit`, and creates the `accessories`
    it had before there were objects for them, or gets the program that calls others in order, and what is `taken` out of nodes is not in them any more (`behavior_tree`), or with none of these it waits for the clock as it does now. Gives whether it was done: not if the tree has changed meanwhile."""
    only_in(me, me.id(), TICK, WAKE)
    if not _is_as_read(me, arguments):
        return False
    if "node" in arguments:
        me.call(arguments["node"], "determine", {name: arguments[name] for name in ("before", "condition") if name in arguments})
        return True
    own = me.content()
    if BROUGHT in arguments:
        me.change(own | {BROUGHT: arguments[BROUGHT]})
        if ACCESSORIES in arguments:
            for name in (*accessories.PROGRAMS, PERMIT):
                _gain(me, name)
            for one in arguments[ACCESSORIES]:
                accessories.create(me, [one | {"name": unused(me.components(), one["name"])}])
            return True
        if "under" in arguments:
            me.call(mine(me, behavior_tree.NAME), "grow", {"under": arguments["under"], "nodes": [{"node": behavior_tree.of_own_doings(me.drawn), "position": 0}]})
            return True
        if "taken" in arguments:
            _gain(me, IN_ORDER)
            me.call(mine(me, behavior_tree.NAME), "grow", {"nodes": [], "taken": arguments["taken"]})
            return True
        _wait_for_the_clock(me)
        return True
    new = set(context.PROGRAMS) - set(own["programs"])
    me.change(own | {"programs": own["programs"] | {name: native(f"Agent.{name}") for name in new},
                     "permissions": own["permissions"] | {name: only(me.id()) for name in (*new, TICK)}})
    for node in arguments.get("nodes", ()):
        me.call(node, "determine", {"programs": True})
    me.call(mine(me, behavior_tree.NAME), "plant", {"programs": True} | ({"record": arguments["record"]} if arguments.get("record") is not None else {}))
    return True


def _split(me: Any, arguments: dict[str, Any]) -> list[str] | None:
    """A `node` is split into the given `nodes`. Or it was before, and with a `position` they are added to its parts there. Gives their paths; None if it is not done, as the tree has changed meanwhile."""
    only_in(me, me.id(), TICK, WAKE)
    if not _is_as_read(me, arguments):
        return None
    if "position" not in arguments:
        me.call(arguments["node"], "split")
    return me.call(mine(me, behavior_tree.NAME), "grow", {"under": arguments["node"], "nodes": [
        {"node": one, "position": place} for place, one in enumerate(arguments["nodes"], arguments.get("position", 0))]})


def _wake(me: Any, arguments: dict[str, Any]) -> None:
    """Begin a wake, with the context that the node has written."""
    tick = only_in(me, me.id(), TICK)
    me.change(context.take(me.content(), tick, me.execution()["number"]))
    me.go_on({"tick": tick, "node": arguments["node"], "record": arguments["record"], "condition": arguments["condition"]})


def _at_first(program: str, app: str) -> dict[str, bool]:
    """Who may call a program of the Agent besides itself until the Agent says otherwise (`_permit`).

    CHOICE, REPLACEABLE: that of all others only the App may call those for what it wears, so that a participant can put something on it."""
    return only(app) if program in accessories.PROGRAMS else NOBODY


def _gain(me: Any, program: str) -> None:
    """The Agent of a world that began before it had a program gets that one, and stays as it is otherwise."""
    own = me.content()
    if program not in own["programs"]:
        me.change(own | {"programs": own["programs"] | {program: native(f"Agent.{program}")}, "permissions": own["permissions"] | {program: _at_first(program, me.id(f"/{APP}")) | {me.id(): True}}})


@takes(optional={
    "permissions": '`{name of a program of yours: {path of an object, or "*" for all others: true or false}}`: whether that object may call it',
    "participants": f'`{{{" or ".join(map(repr, accessories.PROGRAMS))}: {{"platform:account" of a participant, or "*" for all others: true or false}}}}`: whether an object that may call it may do so for '
                    "that participant. One of whom nothing is said is let"})
def _permit(me: Any, arguments: dict[str, Any]) -> None:
    """Say who else may call your programs. All that you do not name stays as it is. You yourself may always call them, and nobody else may call this one.

    CHOICE, REPLACEABLE: its name, and that an object is named by its path."""
    if not arguments or (unknown := set(arguments) - set(_permit.parameters)):
        raise ValueError(f"what is said is {' or '.join(_permit.parameters)}" + (f", not {', '.join(sorted(unknown))}" if arguments else ""))
    own = me.content()
    permissions, participants = own["permissions"], own.get(accessories.PARTICIPANTS, {})
    for program, who in _said(arguments, "permissions", set(own["programs"]) - {PERMIT}).items():
        found = {ANY: ANY} | {path: me.id(at) for path in who if path != ANY and (at := me.given_path(path)) not in (None, "/")}
        if wrong := next((path for path in who if found.get(path) in (None, me.id())), None):
            raise ValueError(f"there is no other object {wrong!r}")
        permissions = permissions | {program: permissions[program] | {found[path]: may for path, may in who.items()}}
    for program, who in _said(arguments, "participants", set(accessories.PROGRAMS)).items():
        participants = participants | {program: participants.get(program, {}) | who}
    me.change(own | {"permissions": permissions} | ({accessories.PARTICIPANTS: participants} if participants else {}))


def _said(arguments: dict[str, Any], name: str, programs: set[str]) -> dict[str, dict[str, bool]]:
    said = arguments.get(name, {})
    if not isinstance(said, dict) or not all(isinstance(who, dict) and all(type(may) is bool for may in who.values()) for who in said.values()):
        raise ValueError(f"`{name}` are given as `{{program: {{who: true or false}}}}`")
    if wrong := sorted(set(said) - programs):
        raise ValueError(f"that is not to be said of {', '.join(map(repr, wrong))}")
    return said


@takes({"name": "of the object, which is at the top level then"},
       {"object": "the path of an object, in place of `content`: what is created is a file in the work directory that holds what the program `read` of that object gives, such as "
                  "an attachment of a message",
        "content": "named fields, what the object is to hold. `programs` among them are its programs by their names, each the text of Python source that "
                   "defines `run(me, arguments)`, and `parameters` says what they take. `permissions` says who may call them, "
                   '`{program: {id of an object, "." for the object itself, or "*" for all others: true or false}}`; without it every object may call all of them, but only the Agent `change_permissions` of a file'})
def _create(me: Any, arguments: dict[str, Any]) -> str:
    """Create an object. Gives its path."""
    if unknown := set(arguments) - set(_create.parameters):
        raise ValueError(f"an object is not created with {', '.join(sorted(unknown))}")
    if "object" in arguments and "content" in arguments:
        raise ValueError("what an object is to hold is given as `content` or as `object`, not as both")
    me.create_at_top_level(arguments["name"], held_by(me, arguments["object"]) if "object" in arguments else arguments.get("content"))
    return f"/{arguments['name']}"


@takes({"calls": 'a list of calls, each {"path", "program", "arguments"}'})
def _call_in_order(me: Any, arguments: dict[str, Any]) -> None:
    """Make some calls one after another, each when the one before is over. If one fails those after it are not made, and this fails; what was done by those before it stays. A path that does not begin with `/` goes from the
    current location that you have when the call is made."""
    calls = arguments["calls"]
    if not isinstance(calls, list) or not calls or not all(isinstance(one, dict) and set(one) <= {"path", "program", "arguments"} and isinstance(one.get("path"), str)
                                                           and isinstance(one.get("program"), str) and isinstance(one.get("arguments", {}), dict) for one in calls):
        raise ValueError("the calls are a list of them, one at least, each with a `path`, the name of a `program`, and `arguments` by their names")
    me.go_on([{"arguments": {}} | one for one in calls])  # the calls are made by `executions`


@takes({"step": "the name of an object at the current location, or `..` for what contains the current location"})
def _move(me: Any, arguments: dict[str, Any]) -> str:
    """Move the Agent by one step. Gives its current location."""
    return me.move(arguments["step"])


_PROGRAMS = {START: _start, TICK: _tick, MEASURE: _measure, TRIGGER: _trigger, WAKE: _wake, CONCLUDE: _conclude, DETERMINE: _determine, SPLIT: _split,
             CREATE: _create, IN_ORDER: _call_in_order, "move": _move, "adjacent_objects": adjacent.adjacent_objects, PERMIT: _permit} | accessories.FUNCTIONS | context.PROGRAMS


def _content(app: str) -> dict[str, Any]:
    # The Agent has no id yet by which the permissions could name it: `start` adds it.
    return {"startup": START, CONTEXTS: {}, EXECUTED: [], QUEUED: [], OWN_TOOLS: {}, TICKS: {}, GOING_ON: {}, BROUGHT: VERSION} | having(
        **{name: (native(f"Agent.{name}"), _at_first(name, app)) for name in _PROGRAMS})


INITIAL_AGENT = InitialAgent(_content, {f"Agent.{name}": program for name, program in (_PROGRAMS | {RENEW: _renew}).items()}
                             | behavior_tree.NATIVES | blackboard.NATIVES | memory.NATIVES | accessories.NATIVES)


def beginning(text: str | None = None, records: Iterable[dict[str, Any]] = (), worn: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """What an Agent begins with. A `text` becomes a record of its memory, and a node of its own there is at the beginning writes that record to the
    context of each wake. The `records`, each with a `text` and a `time`, are what it had recorded before: of
    these a node writes only what `write_records` finds, as of all others. What is `worn`, each a `name` and a `content`, it wears then."""
    given = {FIRST_RECORD: text, EARLIER_RECORDS: list(records), ACCESSORIES: list(worn)}
    return {name: value for name, value in given.items() if value}


def initial_agent(given: dict[str, Any]) -> InitialAgent:
    """The Agent of a world that is to begin, with what is given (`beginning`)."""
    return InitialAgent(lambda app: _content(app) | given, INITIAL_AGENT.natives)
