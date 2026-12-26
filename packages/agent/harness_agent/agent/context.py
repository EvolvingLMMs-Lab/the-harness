"""The context: what the model is given in one wake, and nothing else.

A context is a value in the content of the Agent and no object: `contexts` has one for each wake that goes on, by the number of its
execution. It is a list of entries from two sources. A node writes, before it wakes the model: `{"from": "node", "text": text}`. And
each call the model asks for is written there with what came of it, `{"from": "call", "path", "program", "arguments", "result"}`, or in
place of the result `"failed"`, the reason why there is none.

Of a wake in which something the model put out was received the number is also in the field `answered`, until the context is dropped.

What the nodes of a tick write is kept by the number of the tick until that is over, whichever of them writes it. A wake begins with a copy of
what was written until then (`take`), so that what one node writes is there when another wakes the model, and each wake has a context of its own.
`drop` ends a context, and what was written in a tick.

What a node can write besides what the objects have is in the field `ticks`, by the number of the tick, for as long: the `event`, all that the
App gave of the external event; the `participant` that the cause is of; what `came`, of each thing what the App gave and what the object gave, which goes
into the record of the trigger when the wake begins; the `records` that were written; the calls that each of the `wakes` in progress had made (`AgentExecutions._calls`); and what was `read` for this
context, by the path of the object, with whether its instructions were in it. None of it is on the blackboard, so no condition judges it.

All that is always written, whatever happened, is text in this file, and is only what is so."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from harness_agent.agent import adjacent, behavior_tree, blackboard, memory, situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import WAKE
from harness_agent.agent.wake import shown
from harness_agent.app.component import takes

CONTEXTS = "contexts"
ANSWERED = "answered"
TICKS = "ticks"
CHAT = "/App/chat"  # what has the names of the accounts
TICK = "tick"  # the program of the Agent that is executed for a tick

FACTS = """\
This is a wake of the object {name}, whose path is {path}, in a world of objects. Its current location is {location}.
{name} contains the objects {components}.
What {name} can do is call programs of objects. A call consists of `path`, `program` and `arguments`: the path of an object, the name of \
one of its programs, and the values it takes by their names. A path that begins with / goes from the top level of the world, any other \
from the current location. What a call returns, or why it failed, is part of the next input.
The program `adjacent_objects` of {path} gives the objects at the current location and what their programs take.
Text that is no call reaches no object. Objects and participants are reached only by programs that are called with `call`: a message or a \
question that is given to any other tool reaches no participant. The wake ends with a reply that has no call.
As this is written the clock of the world shows {clock}."""

CALLED = "Participants call {name} by the name {called}."
RECORDED = "The record {path} says:\n{text}"
TRIGGERED = "The record {path} of a trigger:\n{record}"
PROGRAMS_THERE = "Programs of objects, by the paths of these, with what they take. What was said of one is not said again where another object has the same:\n{programs}"
CONTAINER = "What the program `read` of {path} gives, which contains {object}:\n{found}"
RELATED = "The memory contains {count} records. {written} of them are written here, and the program `find` of {path} gives the others.{records}"
GO_ON = "Other wakes of {path} that are still in progress as this is written:\n{wakes}"
GOES_ON = "- begun at {clock}, caused by: {what}{about}"
CALLS = "  its calls until now: {calls}"
CAUSED = "What caused this wake: {what}{about}, with the value {value:g}."
HAPPENED = "What the App gave of this event:\n{event}"
READ = "What the program `read` of {path} gives{asked}:\n{found}"
OWN_INSTRUCTIONS = "The instructions of {path} itself:\n{text}"
INSTRUCTED = "The instructions of {path}, to which {object} contains a link:\n{text}"


def written_by_node(text: str) -> dict[str, Any]:
    return {"from": "node", "text": text}


def of_call(call: dict[str, Any], **outcome: Any) -> dict[str, Any]:
    """The entry for a call with its `result` or why it `failed`. If that is too long as text, it is the beginning of that text."""
    return {"from": "call"} | call | {name: _cut(value) for name, value in outcome.items()}


# Characters of what one call came to, as the text of `came_of`. CHOICE, REPLACEABLE: it is as much as the bridge to the external agents
# passes on (`harness_external_agents.tool_bridge.MAX_RESULT_CHARS`), so that nothing cuts it once more.
LONGEST = 120_000


def came_of(entry: dict[str, Any]) -> str:
    """What a call came to, as the text the model is given for it: `{"result": ...}` or `{"failed": ...}`."""
    return _json({name: entry[name] for name in ("result", "failed") if name in entry})


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _cut(value: Any) -> Any:
    most = LONGEST - 20  # for what `came_of` puts around it
    if len(_json(value)) <= most:
        return value
    whole = value if isinstance(value, str) else _json(value)
    rest = f"... [{len(whole)} characters]"
    most, kept = most - len(rest), whole[:most]
    while (length := len(_json(kept))) > most:  # what is escaped is longer
        kept = kept[:len(kept) * most // length]
    return kept + rest


def _clock(time: float) -> str:
    """What the clock of the world shows, as it is everywhere in the world, and the same as people write it."""
    return f"{time:.0f} seconds since the epoch, {datetime.fromtimestamp(time).astimezone().isoformat(' ', 'seconds')}"


# On the content of the Agent, each giving another one.


def add(content: dict[str, Any], number: int, entry: dict[str, Any]) -> dict[str, Any]:
    contexts = content[CONTEXTS]
    return content | {CONTEXTS: contexts | {str(number): [*contexts.get(str(number), []), entry]}}


def take(content: dict[str, Any], tick: int, wake: int) -> dict[str, Any]:
    return content | {CONTEXTS: content[CONTEXTS] | {str(wake): content[CONTEXTS].get(str(tick), [])}}


def drop(content: dict[str, Any], number: int) -> dict[str, Any]:
    return content | {field: {name: kept for name, kept in content.get(field, {}).items() if name != str(number)} for field in (CONTEXTS, TICKS)} | {
        ANSWERED: [one for one in content[ANSWERED] if one != number]}


def of_tick(content: dict[str, Any], number: int, **fields: Any) -> dict[str, Any]:
    """Keep something for as long as a tick goes on."""
    ticks = content.get(TICKS, {})  # the Agent of an earlier world has none yet
    return content | {TICKS: ticks | {str(number): ticks.get(str(number), {}) | fields}}


def answered(content: dict[str, Any], number: int) -> dict[str, Any]:
    return content | {ANSWERED: [*content[ANSWERED], number]}


# Programs of the Agent. A node calls them, and nobody else can. Each gives the text it wrote.


def _write_text(me: Any, text: str) -> str:
    me.change(add(me.content(), only_in(me, me.id(), TICK), written_by_node(text)))
    return text


@takes({"text": "what to write to the context of the wake that follows in the same action"})
def _write(me: Any, arguments: dict[str, Any]) -> str:
    text = arguments.get("text")
    if set(arguments) != {"text"} or not isinstance(text, str):
        raise ValueError("what is written is a text")
    return _write_text(me, text)


@takes()
def _write_facts(me: Any, _arguments: dict[str, Any]) -> str:
    path = me.path()
    name = path.rpartition("/")[2]
    facts = FACTS.format(name=name, path=path, location=me.location(), components=", ".join(me.components()), clock=_clock(me.time()))
    called = _called(me)
    return _write_text(me, "\n".join([facts, *([CALLED.format(name=name, called=" and ".join(called))] if called else [])]))


def _called(me: Any) -> list[str]:
    """The names the Agent has for participants, as the App has them; none if it has none."""
    if me.path(CHAT) is None or "accounts" not in me.programs(CHAT):
        return []
    return list(dict.fromkeys(account["name"] for account in (me.reads(CHAT, "accounts") or {}).values()))


@takes({"record": "the path of a record of the memory"})
def _write_record(me: Any, arguments: dict[str, Any]) -> str:
    """Write what a record has: of one that the model created its text, of one of a trigger all that `memory` finds of it. If there is none at this path,
    nothing is written, and the wake follows all the same."""
    path = me.path(arguments["record"])
    if path is None:
        return ""
    record = me.call("memory", "read", {"record": path})
    me.change(of_tick(me.content(), only_in(me, me.id(), TICK), records=[*_of_this_tick(me).get("records", []), path]))
    if "text" in record:
        return _write_text(me, RECORDED.format(path=path, text=record["text"]))
    return _write_text(me, TRIGGERED.format(path=path, record=_json(memory.in_brief(record))))


@takes()
def _write_programs(me: Any, _arguments: dict[str, Any]) -> str:
    """Write which programs objects have, as `adjacent_objects` gives them, but by the paths of the objects.

    CHOICE, REPLACEABLE: of which objects. These, in this order: what the tick is about, and all that contains it; what the Agent contains; and what
    is at the current location, with what that contains, of each as many as `adjacent_objects` gives at once."""
    said: set[str] = set()
    programs: dict[str, Any] = {}

    def write(path: str) -> None:
        if path not in programs and path != "/":
            programs[path] = adjacent.programs_of(me, path, said)

    about = _cause(me)["object"]
    while about is not None and about != "/":
        if me.path(about) is not None:
            write(about)
        about = situation.container(about)
    own = me.path()
    for name in (behavior_tree.NAME, blackboard.NAME, memory.NAME):
        write(f"{own}/{name}")
    around, _ = adjacent.there(me, me.location())
    around = [f"{me.location().rstrip('/')}/{name}" for name in around]
    for path in around:
        write(path)
    for path in around:
        for name in adjacent.there(me, path)[0]:
            write(f"{path}/{name}")
    return _write_text(me, PROGRAMS_THERE.format(programs=_cut("\n".join(f"{_json(path)}: {_json(has)}" for path, has in programs.items()))))


@takes()
def _write_container(me: Any, _arguments: dict[str, Any]) -> str:
    """Write what the object that contains what the tick is about gives by its program `read`. So of a message it is the conversation. If it gives nothing,
    as when it has no such program, or one that has to be told more, nothing is written, and the wake follows all the same."""
    object = _cause(me)["object"]
    path = None if object is None else me.path(situation.container(object))
    if path in (None, "/") or (found := me.reads(path, "read")) is None:
        return ""
    return _write_text(me, CONTAINER.format(path=path, object=object, found=_read(me, path, found)))


def _read(me: Any, path: str, found: Any) -> str:
    """What the program `read` of an object gave, as text. That it was written is kept for the rest of the tick."""
    found = shown(found)
    kept = _cut(found)
    number = only_in(me, me.id(), TICK)
    instructed = isinstance(kept, dict) and bool(kept.get("instructions"))
    me.change(of_tick(me.content(), number, read=_of_this_tick(me).get("read", {}) | {path: instructed}))
    return _json(kept)


def _cause(me: Any) -> dict[str, Any]:
    return situation.cause(me.call("blackboard", "read"))


def _of_this_tick(me: Any) -> dict[str, Any]:
    return me.content().get(TICKS, {}).get(str(only_in(me, me.id(), TICK)), {})


def _about_this(me: Any) -> dict[str, Any]:
    """What a record has to be about to be about this tick, as `find` of the memory takes it: what the tick is about, and what of the objects that
    contain it is in the context; or for a tick that is about no object, the same cause."""
    cause = _cause(me)
    if cause["object"] is None:
        return {"cause": cause["what"]}
    return {"objects": list(dict.fromkeys([cause["object"], *_of_this_tick(me).get("read", {})]))}


@takes(optional={"objects": "a list of paths: only the records about these objects", "participant": "only the records about this participant; with `objects`, about either"})
def _write_records(me: Any, arguments: dict[str, Any]) -> str:
    """Write records of the memory, the latest first, each once, how many there are in all, and what gives the others. Those of triggers are only those
    in which something was done (`acted` of the memory). A node that is given `objects` or a `participant` has the last ones about these written. Else they
    are what these five finds give, each as many as `find` gives if it is not told how many:
    - with a text, about this tick (`_about_this`) or its participant;
    - of triggers, about this tick;
    - of triggers, about the same participant, but not about this tick;
    - with a text, about neither, so whatever the Agent recorded last;
    - of triggers, about neither, so whatever it did last.

    CHOICE, REPLACEABLE: that it is these. A record does not have to be about the same conversation: it is the Agent that goes on from one to the next."""
    number, path = only_in(me, me.id(), TICK), f"{me.path()}/{memory.NAME}"
    texts, triggers = {"kind": memory.TEXT}, {"kind": memory.OF_TRIGGER, "acted": True}
    if arguments:
        finds = [texts | arguments, triggers | arguments]
    else:
        about, of = _about_this(me), _of_this_tick(me).get("participant")
        either = about | ({} if of is None else {"participant": of})
        also = {"also": [one["record"] for one in _in_progress(me, about) if one["about_this"]]}
        finds = [texts | either | also, triggers | about, *([] if of is None else [triggers | {"participant": of, "without": about}]),
                 texts | {"without": either} | also, triggers | {"without": either}]
    before = _of_this_tick(me).get("records", [])
    found = {one["record"]: one for asked in finds for one in me.call(memory.NAME, "find", asked)["records"] if one["record"] not in before}
    latest = sorted(found, key=lambda one: int(one.rpartition("/")[2]), reverse=True)
    me.change(of_tick(me.content(), number, records=[*before, *latest]))
    lines = _cut("\n".join(_json(found[one]) for one in latest))
    return _write_text(me, RELATED.format(path=path, count=len(me.components(memory.NAME)), written=len(before) + len(latest), records=f"\n{lines}" if latest else ""))


@takes()
def _write_wakes(me: Any, _arguments: dict[str, Any]) -> str:
    """Write which other wakes of the Agent are in progress now, what caused each, and when it began; of one that is about the same as this tick also
    which calls it has made until now. If there are none, nothing is written.

    CHOICE, REPLACEABLE: that this is written, and what of each. It is the same for every wake, and is so when it is written."""
    wakes = []
    for one in _in_progress(me, _about_this(me)):
        wakes.append(GOES_ON.format(clock=_clock(one["time"]), what=one["cause"]["what"], about=_about(one["cause"])))
        if one["about_this"]:
            wakes.append(CALLS.format(calls=_json(_cut(one["calls"]))))
    return _write_text(me, GO_ON.format(path=me.path(), wakes="\n".join(wakes))) if wakes else ""


def _in_progress(me: Any, about: dict[str, Any]) -> list[dict[str, Any]]:
    """The other wakes that go on: when each began, its `cause`, the path of its `record`, the `calls` it has made, and whether it is `about_this`."""
    found, calls, scope = [], _of_this_tick(me).get("wakes", {}), memory.Scope(tuple(about.get("objects", ())), None, about.get("cause"))
    for number in sorted(map(int, me.content()[CONTEXTS])):  # there is one of each wake until it has ended, and that of this tick
        [begun] = me.executions(after=number - 1, limit=1)
        if begun["program"] == WAKE:
            record, made = begun["arguments"]["record"], calls.get(str(number), [])
            cause = situation.cause(me.call("memory", "read", {"record": record})["situation"])
            about_made = memory.about_of({"tick": 0, "cause": cause, "result": {"changed_by": [one for one in made if set(memory.CHANGES) & set(one)]}}, me.path())
            found.append({"time": begun["time"], "cause": cause, "record": record, "calls": made,
                          "about_this": memory.is_about(about_made, scope)})
    return found


@takes()
def _write_cause(me: Any, _arguments: dict[str, Any]) -> str:
    """Write what caused the tick: all that the App gave of it if it was an external event, what the object it is about gives by its program `read`, and
    the instructions that come with that object (`_instructions`). An object that gives nothing, or is gone, adds nothing."""
    return _write_text(me, _what_came(me, _cause(me)))


def _what_came(me: Any, item: dict[str, Any]) -> str:
    """The text about an item of the blackboard that came in this tick. What was read for it is kept, for the record of the trigger."""
    object, came = item["object"], {"object": item["object"]}
    texts = [CAUSED.format(what=item["what"], about=_about(item), value=item["value"])]
    event = (_of_this_tick(me).get("event") or {}) if item["what"].startswith(situation.EXTERNAL) else {}
    if event:
        came["event"] = event
        texts.append(HAPPENED.format(event=_json(_cut(event))))
    if object is not None and (path := me.path(object)) is not None:
        asked = event.get("read", {})
        if (found := me.reads(path, "read", asked)) is not None:
            came["read"] = shown(found)
            texts.append(READ.format(path=path, asked=f" with {_json(asked)}" if asked else "", found=_read(me, path, found)))
        texts += _instructions(me, object, {path for path, instructed in _of_this_tick(me).get("read", {}).items() if instructed})
    if len(came) > 1:
        each = {one["object"]: one for one in _of_this_tick(me).get("came", [])}
        each[object] = each.get(object, {}) | came  # an object can come by the event and by its signal
        me.change(of_tick(me.content(), only_in(me, me.id(), TICK), came=list(each.values())))
    return "\n".join(texts)


def _about(cause: dict[str, Any]) -> str:
    return "" if cause["object"] is None else f", about {cause['object']}"


def _instructions(me: Any, object: str, written: set[str]) -> list[str]:
    """What an object and those say to which it contains links: of each, once, the field `instructions` that its program `read` gives, if it gives
    one, but for those whose instructions are `written` already with all else that it gives.

    CHOICE, REPLACEABLE: that this is written with the cause, and only for that object and what a link of it leads to. It is the same for every
    object, and nothing else relies on it. An object that is gone, does not let the Agent read it, or has no such field adds nothing."""
    if (own := me.path(object)) is None:
        return []
    read = {path: me.reads(path, "read") for path in dict.fromkeys([own, *me.links(object).values()]) if path not in written}
    return [(OWN_INSTRUCTIONS if path == own else INSTRUCTED).format(path=path, object=object, text=found["instructions"]) for path, found in read.items()
            if isinstance(found, dict) and isinstance(found.get("instructions"), str) and found["instructions"]]


# In the order in which the first node calls them, `write_record` after the facts and only if there is a record at the beginning (`behavior_tree`).
PROGRAMS = {"write": _write, "write_facts": _write_facts, "write_record": _write_record, "write_programs": _write_programs, "write_container": _write_container,
            "write_records": _write_records, "write_wakes": _write_wakes, "write_cause": _write_cause}
