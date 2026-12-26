"""The context: what the model is given in one wake, and nothing else.

A context is a value in the content of the Agent and no object: `contexts` has one for each wake that goes on, by the number of its
execution. It is a list of entries from two sources. A node writes, before it wakes the model: `{"from": "node", "text": text}`. And
each call the model asks for is written there with what came of it, `{"from": "call", "path", "program", "arguments", "result"}`, or in
place of the result `"failed"`, the reason why there is none.

Of a wake in which something the model put out was received the number is also in the field `answered`, until the context is dropped.

What a node writes is kept by the number of the tick until the wake takes it over (`take`). `drop` ends a context.

All that is always written, whatever happened, is text in this file, and is only what is so."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from harness_agent.agent import situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import WAKE
from harness_agent.app.component import takes

CONTEXTS = "contexts"
ANSWERED = "answered"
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
GO_ON = "Other wakes of {path} that are still in progress as this is written:\n{wakes}"
GOES_ON = "- begun at {clock}, caused by: {what}{about}"
CAUSED = "What caused this wake: {what}{about}, with the value {value:g}."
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
    return drop(content | {CONTEXTS: content[CONTEXTS] | {str(wake): content[CONTEXTS].get(str(tick), [])}}, tick)


def drop(content: dict[str, Any], number: int) -> dict[str, Any]:
    return content | {CONTEXTS: {name: entries for name, entries in content[CONTEXTS].items() if name != str(number)},
                      ANSWERED: [one for one in content[ANSWERED] if one != number]}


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
    """Write what a record says. If there is none at this path, nothing is written, and the wake follows all the same."""
    path = me.path(arguments["record"])
    text = None if path is None else me.call("memory", "read", {"record": path}).get("text")
    return "" if text is None else _write_text(me, RECORDED.format(path=path, text=text))


@takes()
def _write_cause(me: Any, _arguments: dict[str, Any]) -> str:
    """Write what caused the tick, and the instructions that come with the object this is about (`_instructions`)."""
    cause = situation.cause(me.call("blackboard", "read"))
    caused = CAUSED.format(what=cause["what"], about=_about(cause), value=cause["value"])
    return _write_text(me, "\n".join([caused, *_instructions(me, cause["object"])]))


def _about(cause: dict[str, Any]) -> str:
    return "" if cause["object"] is None else f", about {cause['object']}"


@takes()
def _write_wakes(me: Any, _arguments: dict[str, Any]) -> str:
    """Write which other wakes of the Agent are in progress now, what caused each, and when it began. If there are none, nothing is written.

    CHOICE, REPLACEABLE: that this is written, and what of each. It is the same for every wake, and is so when it is written."""
    wakes = []
    for number in sorted(map(int, me.content()[CONTEXTS])):  # there is one of each wake until it has ended, and that of this tick
        [begun] = me.executions(after=number - 1, limit=1)
        if begun["program"] == WAKE:
            cause = situation.cause(me.call("memory", "read", {"record": begun["arguments"]["record"]})["situation"])
            wakes.append(GOES_ON.format(clock=_clock(begun["time"]), what=cause["what"], about=_about(cause)))
    return _write_text(me, GO_ON.format(path=me.path(), wakes="\n".join(wakes))) if wakes else ""


def _instructions(me: Any, object: str | None) -> list[str]:
    """What an object and those say to which it contains links: of each, once, the field `instructions` that its program `read` gives, if it gives
    one.

    CHOICE, REPLACEABLE: that this is written with the cause, and only for that object and what a link of it leads to. It is the same for every
    object, and nothing else relies on it. An object that is gone, does not let the Agent read it, or has no such field adds nothing."""
    if object is None or (own := me.path(object)) is None:
        return []
    read = {path: me.reads(path, "read") for path in dict.fromkeys([own, *me.links(object).values()])}
    return [(OWN_INSTRUCTIONS if path == own else INSTRUCTED).format(path=path, object=object, text=found["instructions"]) for path, found in read.items()
            if isinstance(found, dict) and isinstance(found.get("instructions"), str) and found["instructions"]]


PROGRAMS = {"write": _write, "write_facts": _write_facts, "write_record": _write_record, "write_wakes": _write_wakes, "write_cause": _write_cause}
