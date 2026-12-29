"""The context: what the model is given in one wake, and nothing else.

A context is a value in the content of the Agent and no object: `contexts` has one for each wake that goes on, by the number of its
execution. It is a list of entries from two sources. A node writes, before it wakes the model: `{"from": "node", "text": text}`, with the `kind` of
what it wrote if it is one of `ORDER`. And
each call the model asks for is written there with what came of it, `{"from": "call", "path", "program", "arguments", "result"}`, or in
place of the result `"failed"`, the reason why there is none.

What the model is given for an entry are content blocks (`blocks_of`, `harness_agent.world.blocks`): `text`, `result` and `failed` are one block of text each, and in the field
`content` is a list of blocks. So what a node read or a call returned that is an image, a document or other bytes is in the context itself, as it was then: whoever gives
the context to the model reads no object. A result that is nothing but such blocks has no `result`; in another one there is in the place of each which one it is.
A content that the model does not take is replaced by one that it does before it is given to it (`fitting`).

Of a wake whose model has begun, or may have (`wake`), the number is also in the field `executed`, until the context is dropped. So is that of one
whose model has not begun yet in `queued`, until it begins. And what the model has done in it by tools of its own, as an external agent does, is in the field
`own_tools`, by the number: that is no part of the context, and is there for the record of the wake. So is in `used` how many tokens the model had used when it made its last call,
which is there only as long as it is known of any wake.

What the nodes of a tick write is kept by the number of the tick until that is over, whichever of them writes it. A wake begins with a copy of
what was written until then, in the order of `ORDER` (`take`), whichever node wrote it, so that what one node writes is there when another wakes the model, and each wake has a context of its own.
`drop` ends a context, and what was written in a tick.

What a node can write besides what the objects have is in the field `ticks`, by the number of the tick, for as long: the `event`, all that the
App gave of the external event; the `participants` that what came is of; what `came`, of each thing what the App gave and what the object gave, which goes
into the record of the trigger when the wake begins; the `records` that were written; and the calls that each of the `wakes` in progress had made
(`AgentExecutions._calls`). Of what came by the same change there is the number of the tick that is the first for it, `since`; the strengths of the signals that were
`received` by it, and which of these are of objects that were `created`; the numbers of the executions that had a context then, `during`; and the `rest` that this tick is not for. So that nothing is written twice into what one wake is given, whichever nodes write, there is also what was: what `caused` the tick; what was `read`, by the path of the object, with whether its instructions were in it and whether it is all that
the object gives; the paths of the objects of which the `programs` were; and what was `said` of these. None of it is on the blackboard, so no condition judges it.

What is written of what came is of each thing that came in the tick, or if a node names one (`write_came`) of that: what it is and what the App gave of it, what the
object gives, what the one that contains it gives, and the programs of all that contains it. The records are found once, for all of it together.

All that is always written, whatever happened, is text in this file, and is only what is so."""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from harness_agent.world import blocks
from harness_agent.agent import adjacent, behavior_tree, blackboard, memory, situation
from harness_agent.agent.callers import only_in
from harness_agent.agent.nodes import PARALLEL, TICK, WAKE, only_writes, there_or_gone, way_to_the_rest
from harness_agent.app import attachments
from harness_agent.app.component import mine, takes
from harness_agent.world.parameters import ANY_TEXT, A_PATH, A_TEXT, YES_OR_NO, or_null

CONTEXTS = "contexts"
EXECUTED = "executed"
QUEUED = "queued"
OWN_TOOLS = "own_tools"
USED = "used"
TICKS = "ticks"
CHAT = "/App/chat"  # what has the names of the accounts

# The kinds of what nodes write, in the order they have in a context when a wake begins: what always holds, a record of its own, the programs, what the object that
# contains what came gives, the records, the wakes in progress, then what is of none of these, and what is of each thing that came. What is of one kind is in
# the order it was written. CHOICE, REPLACEABLE: this order.
FACTS_KIND, RECORD_KIND, PROGRAMS_KIND, CONTAINER_KIND, RECORDS_KIND, WAKES_KIND, CAME_KIND = "facts", "record", "programs", "container", "records", "wakes", "came"
ORDER = (FACTS_KIND, RECORD_KIND, PROGRAMS_KIND, CONTAINER_KIND, RECORDS_KIND, WAKES_KIND, None, CAME_KIND)

FACTS = """\
This is a wake of the object {name}, whose path is {path}, in a world of objects. Its current location is {location}.
{name} contains the objects {components}.
{name} calls programs of objects with `call`. A call consists of `path`, `program` and `arguments`: the path of an object, the name of \
one of its programs, and the values it takes by their names. A path that begins with / goes from the top level of the world, any other \
from the current location of {name}, whether it is the `path` or among the `arguments`. What a call returns, or why it failed, is part of the next input.
The program `adjacent_objects` of {path} gives the objects at the current location and what their programs take.
Participants receive only what programs send them that are called with `call`. Text that is no call reaches no participant, and neither does a message \
or a question that is given to any other tool. The wake ends with a reply that has no call.
As this is written the clock of the world shows {clock}."""

CALLED = "Participants call {name} by the name {called}."
RECORDED = "The record {path} says:\n{text}"
TRIGGERED = "The record {path} of a trigger:\n{record}"
PROGRAMS_THERE = "Programs of objects, by the paths of these, with what they take. What was said of one is not said again where another object has the same:\n{programs}"
CONTAINER = "What the program `read` of {path} gives, which contains {object}:\n{found}"
RELATED = "The memory contains {count} records. {written} of them are written here, and the program `find` of {path} gives the others.{records}"
GO_ON = "Other wakes of {path} that are still in progress as this is written:\n{wakes}"
GOES_ON = "- begun at {clock}, caused by: {what}"
NOT_YET = "- since {clock}, caused by: {what}. The model has not begun to execute in it yet: it waits for others to end"
CALLS = "  its calls until now: {calls}"
CAUSED = "What caused this wake: {what}{about}{value}."
HAPPENED = "What the App gave of this event:\n{event}"
READ = "What the program `read` of {path} gives{asked}:\n{found}"
OWN_INSTRUCTIONS = "The instructions of {path} itself:\n{text}"
INSTRUCTED = "The instructions of {path}, to which {object} contains a link:\n{text}"


def written_by_node(text: str, kind: str | None = None) -> dict[str, Any]:
    return {"from": "node", "text": text} | ({} if kind is None else {"kind": kind})


def contents_by_node(content: list[dict[str, Any]]) -> dict[str, Any]:
    """The entry for contents that a node read."""
    return {"from": "node", "content": [_shortened(block) for block in content], "kind": CAME_KIND}


def of_call(call: dict[str, Any], **outcome: Any) -> dict[str, Any]:
    """The entry for a call with its `result` or why it `failed`. If that is too long as text, it is the beginning of that text."""
    return {"from": "call"} | call | {name: _cut(value) for name, value in outcome.items()}


def of_result(call: dict[str, Any], result: Any, path: str) -> dict[str, Any]:
    """The entry for a call of a program of the object at a path, with what it returned."""
    value, content = blocks.taken_apart(result, path)
    entry = {"from": "call"} | call if content and value is None else of_call(call, result=value)
    return entry | {"content": [_shortened(block) for block in content]} if content else entry


def blocks_of(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """What the model is given for an entry, but which call it was."""
    if entry["from"] == "node":
        said = [blocks.text(entry["text"])] if "text" in entry else []
    else:
        said = [blocks.text(came_of(entry))] if "result" in entry or "failed" in entry else []
    return said + entry.get("content", [])


def for_record(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry as it is recorded: of a content that is no text only where it is, and its digest."""
    return entry | {"content": [blocks.in_short(block, str(entry.get("path") or "")) for block in entry["content"]]} if "content" in entry else entry


def _shortened(block: dict[str, Any]) -> dict[str, Any]:
    """A text that is too long is cut as that of a call is."""
    if (said := blocks.said_in(block)) is None or len(said) <= LONGEST:
        return block
    cut = said[:LONGEST - 40] + f"... [{len(said)} characters]"
    return block | ({"text": cut} if block["type"] == "text" else {"resource": block["resource"] | {"text": cut}})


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
    """The context of a wake begins with what was written in the tick, in the order of `ORDER`. What is added later comes after that."""
    written = sorted(content[CONTEXTS].get(str(tick), []), key=lambda entry: ORDER.index(entry.get("kind")))
    return content | {CONTEXTS: content[CONTEXTS] | {str(wake): written}}


def drop(content: dict[str, Any], number: int) -> dict[str, Any]:
    return used(content, number, {}) | {field: {name: kept for name, kept in content[field].items() if name != str(number)} for field in (CONTEXTS, TICKS, OWN_TOOLS)} | {
        field: [one for one in content[field] if one != number] for field in (EXECUTED, QUEUED)}


def used(content: dict[str, Any], number: int, tokens: dict[str, Any]) -> dict[str, Any]:
    """What the model used in a wake up to now, for when the world is closed before the end of it."""
    every = {name: kept for name, kept in content.get(USED, {}).items() if name != str(number)} | ({str(number): tokens} if tokens else {})
    return {name: value for name, value in content.items() if name != USED} | ({USED: every} if every else {})


def of_tick(content: dict[str, Any], number: int, **fields: Any) -> dict[str, Any]:
    """Keep something for as long as a tick goes on."""
    ticks = content[TICKS]
    return content | {TICKS: ticks | {str(number): ticks.get(str(number), {}) | fields}}


def executed(content: dict[str, Any], number: int, has: bool) -> dict[str, Any]:
    """Whether the model has begun in a wake."""
    return content | {EXECUTED: [*(one for one in content[EXECUTED] if one != number), *([number] if has else [])]}


def queued(content: dict[str, Any], number: int, waits: bool) -> dict[str, Any]:
    """Whether the model still has to begin in a wake."""
    return content | {QUEUED: [*(one for one in content[QUEUED] if one != number), *([number] if waits else [])]}


def by_own_tool(content: dict[str, Any], number: int, entry: dict[str, Any]) -> dict[str, Any]:
    kept = content[OWN_TOOLS]
    return content | {OWN_TOOLS: kept | {str(number): [*kept.get(str(number), []), entry]}}


# Programs of the Agent. A node calls them, and nobody else can. Each gives the text it wrote.


class _Page:
    """What one call of a program writes, and what is kept of that for the rest of the tick (`TICKS`). All of it is written at the end, by one change of the content."""

    def __init__(self, me: Any) -> None:
        self.me, self.number, self.texts, self.contents = me, only_in(me, me.id(), TICK), [], []
        self.kept = dict(me.content()[TICKS].get(str(self.number), {}))

    def write(self, kind: str | None, text: str) -> None:
        if text:
            self.texts.append((kind, text))

    def written(self) -> str:
        content = of_tick(self.me.content(), self.number, **self.kept)
        for kind, text in self.texts:
            content = add(content, self.number, written_by_node(text, kind))
        if self.contents:  # of what the last text is about
            content = add(content, self.number, contents_by_node(self.contents))
        self.me.change(content)
        return "\n".join(text for _, text in self.texts)


def _write_text(me: Any, kind: str | None, text: str) -> str:
    page = _Page(me)
    page.write(kind, text)
    return page.written()


@takes({"text": ("what to write to the context of the wake that follows in the same action", ANY_TEXT)})
def _write(me: Any, arguments: dict[str, Any]) -> str:
    text = arguments.get("text")
    if set(arguments) != {"text"} or not isinstance(text, str):
        raise ValueError("what is written is a text")
    return _write_text(me, None, text)


@takes()
def _write_facts(me: Any, _arguments: dict[str, Any]) -> str:
    path = me.path()
    name = path.rpartition("/")[2]
    facts = FACTS.format(name=name, path=path, location=me.location(), components=", ".join(me.components()), clock=_clock(me.time()))
    called = _called(me)
    return _write_text(me, FACTS_KIND, "\n".join([facts, *([CALLED.format(name=name, called=" and ".join(called))] if called else [])]))


def _called(me: Any) -> list[str]:
    """The names the Agent has for participants, as the App has them; none if it has none."""
    if me.path(CHAT) is None or "accounts" not in me.programs(CHAT):
        return []
    return list(dict.fromkeys(account["name"] for account in (me.reads(CHAT, "accounts") or {}).values()))


@takes({"record": ("the path of a record of the memory", A_PATH)})
def _write_record(me: Any, arguments: dict[str, Any]) -> str:
    """Write what a record has: of one that the model created its text, of one of a trigger all that `memory` finds of it. If there is none at this path,
    or it is written already, nothing is, and the wake follows all the same."""
    path = me.given_path(arguments["record"])
    if path is None:
        return ""
    page = _Page(me)
    if path in (before := page.kept.get("records", [])):
        return ""
    record = me.call(mine(me, "memory"), "read", {"record": path})
    page.kept["records"] = [*before, path]
    page.write(RECORD_KIND, RECORDED.format(path=path, text=record["text"]) if "text" in record else TRIGGERED.format(path=path, record=_json(memory.in_brief(record))))
    return page.written()


@takes(optional={"came": ("false to leave out what the tick is about, and what contains that", YES_OR_NO)})
def _write_programs(me: Any, arguments: dict[str, Any]) -> str:
    """Write which programs objects have, as `adjacent_objects` gives them, but by the paths of the objects.

    CHOICE, REPLACEABLE: of which objects. These, in this order: what the tick is about, and all that contains it; what the Agent contains; and what
    is at the current location, with what that contains, of each as many as `adjacent_objects` gives at once."""
    if set(arguments) - {"came"} or type(arguments.get("came", True)) is not bool:
        raise ValueError("`came` is true or false")
    page = _Page(me)
    about = [path for one in _came(me) for path in _outwards(one["object"])] if arguments.get("came", True) else []
    own = me.path()
    around, _ = adjacent.there(me, me.location())
    around = [f"{me.location().rstrip('/')}/{name}" for name in around]
    _programs(page, [*about, *_to_put_away(me, [one["object"] for one in _came(me)] if about else []), *(f"{own}/{name}" for name in (behavior_tree.NAME, blackboard.NAME, memory.NAME)), *around,
                     *(f"{path}/{name}" for path in around for name in adjacent.there(me, path)[0])])
    return page.written()


CREATE = "create"  # the program of the Agent by which it makes a file in its work directory


def _to_put_away(me: Any, objects: Iterable[str | None]) -> list[str]:
    """The Agent, with its program `CREATE` alone, if one of these objects has attachments: with that it can have the content of one in a file."""
    return [f"{me.path()} {CREATE}"] if any(one is not None and me.path(one) is not None and attachments.there(me, one) for one in objects) else []


def _outwards(path: str | None) -> list[str]:
    """The path of an object and those of all that contain it."""
    found = []
    while path is not None and path != "/":
        found.append(path)
        path = situation.container(path)
    return found


def _programs(page: _Page, paths: Iterable[str]) -> None:
    before, said, own, paths = page.kept.get("programs", []), _Said(page.kept.get("said", ())), page.me.path(), list(dict.fromkeys(paths))
    programs = {}
    for path in paths:
        path, _, only = path.partition(" ") if path == f"{own} {CREATE}" else (path, "", "")
        if path not in before and page.me.path(path) is not None and not (only and own in paths):  # else all of its programs are written
            programs[path] = adjacent.programs_of(page.me, path, said, (only,) if only else ())
    if programs:
        page.write(PROGRAMS_KIND, PROGRAMS_THERE.format(programs=_cut("\n".join(f"{_json(path)}: {_json(has)}" for path, has in programs.items()))))
        page.kept |= {"programs": [*before, *programs], "said": sorted(said)}


class _Said(set[str]):
    """The texts that were said of programs, of each only as much as tells it from others, as they are kept in the content of the Agent."""

    @staticmethod
    def _name(text: str) -> str:
        return hashlib.blake2b(text.encode("utf-8", "surrogatepass"), digest_size=8).hexdigest()

    def __contains__(self, text: Any) -> bool:
        return super().__contains__(self._name(text))

    def add(self, text: str) -> None:
        super().add(self._name(text))


@takes()
def _write_container(me: Any, _arguments: dict[str, Any]) -> str:
    """Write what the object that contains what the tick is about gives by its program `read`. So of a message it is the conversation. If it gives nothing,
    as when it has no such program, or one that has to be told more, nothing is written, and the wake follows all the same."""
    page = _Page(me)
    page.write(CONTAINER_KIND, "\n".join(_containers(page, _came(me))))
    return page.written()


def _containers(page: _Page, came: list[dict[str, Any]]) -> list[str]:
    texts = []
    for object in [one["object"] for one in came if one["object"] is not None]:
        path = page.me.path(situation.container(object))
        if path not in (None, "/") and not _is_written(page, path) and (found := page.me.reads(path, "read")) is not None:
            texts.append(CONTAINER.format(path=path, object=object, found=_read(page, path, found)))
    return texts


def _is_written(page: _Page, path: str) -> bool:
    """Whether all that an object gives is written already."""
    return page.kept.get("read", {}).get(path, (False, False))[1]


def _read(page: _Page, path: str, found: Any, whole: bool = True) -> str:
    """What the program `read` of an object gave, as text. That it was written is kept for the rest of the tick."""
    value, content = blocks.taken_apart(found, path)
    page.contents += content
    kept, before = _cut(value), page.kept.get("read", {})
    instructed, all_of_it = before.get(path, (False, False))
    page.kept["read"] = before | {path: [instructed or isinstance(kept, dict) and bool(kept.get("instructions")), all_of_it or whole]}
    return _json(kept)


def _came(me: Any) -> list[dict[str, Any]]:
    return situation.came(me.call(mine(me, "blackboard"), "read"))


def _of_this_tick(me: Any) -> dict[str, Any]:
    return me.content()[TICKS].get(str(only_in(me, me.id(), TICK)), {})


def _about_this(me: Any) -> dict[str, Any]:
    """What a record has to be about to be about this tick, as `find` of the memory takes it: what the tick is about, and what of the objects that
    contain it is in the context; and for what came and is about no object, or the clock event if nothing came, the same cause."""
    causes = situation.causes(me.call(mine(me, "blackboard"), "read"))
    objects = [one["object"] for one in causes if one["object"] is not None]
    causes = [one["what"] for one in causes if one["object"] is None]
    return ({"objects": list(dict.fromkeys([*objects, *_of_this_tick(me).get("read", {})]))} if objects else {}) | (
        {"cause": list(dict.fromkeys(causes))} if causes else {})


@takes(optional={"objects": ("a list of paths: only the records about these objects", memory.OBJECTS), "participant": ("only the records about this participant; with `objects`, about either", memory.PARTICIPANTS)})
def _write_records(me: Any, arguments: dict[str, Any]) -> str:
    """Write records of the memory, the latest first, each once, how many there are in all, and what gives the others. Those of triggers are only those
    in which something was done (`acted` of the memory). A node that is given `objects` or a `participant` has the last ones about these written. Else they
    are what these five finds give, each as many as `find` gives if it is not told how many:
    - with a text, about this tick (`_about_this`) or its participants;
    - of triggers, about this tick;
    - of triggers, about the same participants, but not about this tick;
    - with a text, about neither, so whatever the Agent recorded last;
    - of triggers, about neither, so whatever it did last.

    A record that a node beside the way to the node that handles the rest writes (`behavior_tree`) is not written here: it is in a context if that node is triggered, and else it is not.

    CHOICE, REPLACEABLE: that it is these. A record does not have to be about the same conversation: it is the Agent that goes on from one to the next."""
    page, path = _Page(me), f"{me.path()}/{memory.NAME}"
    texts, triggers = {"kind": memory.TEXT}, {"kind": memory.OF_TRIGGER, "acted": True}
    if arguments:
        if "objects" in arguments:
            arguments = arguments | {"objects": memory.paths(me, arguments["objects"])}
        finds = [texts | arguments, triggers | arguments]
    else:
        about, of = _about_this(me), page.kept.get("participants")
        either = about | ({"participant": of} if of else {})
        also = {"also": [one["record"] for one in _in_progress(me, about) if one["about_this"]]}
        finds = [texts | either | also, triggers | about, *([triggers | {"participant": of, "without": about}] if of else []),
                 texts | {"without": either} | also, triggers | {"without": either}]
    before = page.kept.get("records", [])
    others = {*before, *_of_other_nodes(me)}
    found = {one["record"]: one for asked in finds for one in me.call(mine(me, memory.NAME), "find", asked)["records"] if one["record"] not in others}
    latest = sorted(found, key=lambda one: int(one.rpartition("/")[2]), reverse=True)
    page.kept["records"] = [*before, *latest]
    lines = _cut("\n".join(_json(found[one]) for one in latest))
    page.write(RECORDS_KIND, RELATED.format(path=path, count=len(me.components(path)), written=len(before) + len(latest), records=f"\n{lines}" if latest else ""))
    return page.written()


def _of_other_nodes(me: Any) -> list[str]:
    """The records that nodes write which are, in a Parallel, beside the way to the node that handles what no other does, each a certain one."""
    [root] = me.call(mine(me, behavior_tree.NAME), "read", {"only": True})
    read = functools.cache(lambda path: root if path == root["node"] else me.call(mine(me, behavior_tree.NAME), "read", {"node": path, "only": True})[0])
    way = way_to_the_rest(root["node"], read, lambda path, own: [f"{path}/{name}" for name in own["children"]]) or []
    beside = [read(f"{path}/{name}") for path, following in zip(way, way[1:]) if read(path)["kind"] == PARALLEL
              for name in read(path)["children"] if f"{path}/{name}" != following]
    return [node["action"]["arguments"]["record"] for node in beside if only_writes(node) and "record" in node["action"]["arguments"]]


@takes()
def _write_wakes(me: Any, _arguments: dict[str, Any]) -> str:
    """Write which other wakes of the Agent are in progress now, what caused each, and when it began; of one that is about the same as this tick also
    which calls it has made until now. If there are none, nothing is written.

    CHOICE, REPLACEABLE: that this is written, and what of each. It is the same for every wake, and is so when it is written."""
    wakes = []
    for one in _in_progress(me, _about_this(me)):
        wakes.append((NOT_YET if one["queued"] else GOES_ON).format(clock=_clock(one["time"]), what="; ".join(f"{came['what']}{_about(came)}" for came in one["came"])))
        if one["about_this"] and not one["queued"]:
            wakes.append(CALLS.format(calls=_json(_cut(one["calls"]))))
    return _write_text(me, WAKES_KIND, GO_ON.format(path=me.path(), wakes="\n".join(wakes))) if wakes else ""


def _in_progress(me: Any, about: dict[str, Any]) -> list[dict[str, Any]]:
    """The other wakes that go on: when each began, whether it is still `queued`, what `came` and caused it, the path of its `record`, the `calls` it has made, and whether it is `about_this`."""
    own, found, calls, scope = me.content(), [], _of_this_tick(me).get("wakes", {}), memory.Scope(tuple(about.get("objects", ())), (), tuple(about.get("cause", ())))
    for number in sorted(map(int, own[CONTEXTS])):  # there is one of each wake until it has ended, and that of this tick
        [begun] = me.executions(after=number - 1, limit=1)
        if begun["program"] == WAKE:
            record, made = begun["arguments"]["record"], calls.get(str(number), [])
            now = me.call(mine(me, "memory"), "read", {"record": record})["situation"]
            about_made = memory.about_of({"tick": 0, "cause": situation.cause(now), "result": {"changed_by": [one for one in made if set(memory.CHANGES) & set(one)]}}, me.path())
            found.append({"time": begun["time"], "came": situation.causes(now), "record": record, "calls": made, "queued": number in own[QUEUED],
                          "about_this": memory.is_about(about_made, scope)})
    return found


@takes()
def _write_cause(me: Any, _arguments: dict[str, Any]) -> str:
    """Write what caused the tick, of each thing that came: all that the App gave of it if it was an external event, what the object it is about gives by its program `read`, and
    the instructions that come with that object (`_instructions`). An object that gives nothing, or is gone, adds nothing. If nothing came it was a clock event."""
    page = _Page(me)
    page.write(CAME_KIND, "\n".join(_what_came(page, one) for one in _not_written(page, situation.causes(me.call(mine(me, "blackboard"), "read")))))
    return page.written()


@takes({"what": ("what came, as in a condition", A_TEXT)}, {
    "object": ("the path of the object it is about", or_null(A_PATH)), "id": ("the id of that object", or_null(A_TEXT)), "in": ("the path of what contains the object it is about", or_null(A_PATH)),
    "no_object": ("true for only what is about no object", or_null(YES_OR_NO))})
def _write_came(me: Any, arguments: dict[str, Any]) -> str:
    """Write what is of one thing that came, or of each that is named so: the programs of the object it is about and of all that contains it, what the one that contains it
    gives, and what caused the tick."""
    if set(arguments) - {"what", "object", "id", "in", "no_object"}:
        raise ValueError("what came is named by `what` and `object`, `in` or `no_object`")
    page = _Page(me)
    object, inside = (None if arguments.get(name) is None else there_or_gone(me.given_path, arguments[name]) for name in ("object", "in"))
    came = situation.found({"items": _came(me)}, arguments["what"], object, inside, arguments.get("id"), bool(arguments.get("no_object")))
    _programs(page, [*(path for one in came for path in _outwards(one["object"])), *_to_put_away(me, [one["object"] for one in came])])
    page.write(CONTAINER_KIND, "\n".join(_containers(page, came)))
    page.write(CAME_KIND, "\n".join(_what_came(page, one) for one in _not_written(page, came)))
    return page.written()


def _not_written(page: _Page, came: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What came and is not written yet. That it is now is kept."""
    before = page.kept.get("caused", [])
    left = [one for one in came if one not in before]
    page.kept["caused"] = [*before, *left]
    return left


def _what_came(page: _Page, item: dict[str, Any]) -> str:
    """The text about an item of the blackboard that came in this tick. What was read for it is kept, for the record of the trigger."""
    me, object, came = page.me, item["object"], {"object": item["object"]}
    texts = [CAUSED.format(what=item["what"], about=_about(item), value="" if item["value"] is None else f", with the value {item['value']:g}")]
    event = (page.kept.get("event") or {}) if item["what"].startswith(situation.EXTERNAL) else {}
    if event:
        came["event"] = event
        texts.append(HAPPENED.format(event=_json(_cut(event))))
    if object is not None and (path := me.path(object)) is not None:
        asked = event.get("read", {})
        if (found := me.reads(path, "read", asked)) is not None:
            value, content = blocks.taken_apart(found, path)
            came |= ({} if value is None and content else {"read": value}) | ({"content": [blocks.in_short(one, path) for one in content]} if content else {})
            if asked or not _is_written(page, path):
                texts.append(READ.format(path=path, asked=f" with {_json(asked)}" if asked else "", found=_read(page, path, found, whole=not asked)))
                if inside := _contained(page, path, found):
                    came["content"] = [*came.get("content", ()), *(blocks.in_short(one) for one in inside)]
        texts += _instructions(page, object)
    if len(came) > 1:
        each = {one["object"]: one for one in page.kept.get("came", [])}
        each[object] = each.get(object, {}) | came
        page.kept["came"] = list(each.values())
    return "\n".join(texts)


def _contained(page: _Page, path: str, found: Any) -> list[dict[str, Any]]:
    """Read each object to which what an object gave has a `resource_link`, and which that object itself contains, once and in the order of these, as a message contains its
    attachments. What they give is written after that. One that gives nothing leaves only the link. Gives the contents."""
    contents = []
    for link in blocks.links_in(found):
        there, before = page.me.path(link["uri"]) if link["uri"].startswith("/") else None, page.kept.get("read", {})
        if there is None or situation.container(there) != path or there in before or (given := page.me.reads(there, "read")) is None:
            continue
        value, content = blocks.taken_apart(given, there)
        page.contents += [blocks.text(READ.format(path=there, asked="", found="" if value is None else _json(_cut(value))).rstrip()), *content]
        page.kept["read"] = before | {there: [False, True]}
        contents += content
    return contents


def _about(cause: dict[str, Any]) -> str:
    return "" if cause["object"] is None else f", about {cause['object']}"


def _instructions(page: _Page, object: str) -> list[str]:
    """What an object and those say to which it contains links: of each, once, the field `instructions` that its program `read` gives, if it gives
    one, but for those whose instructions are `written` already with all else that it gives.

    CHOICE, REPLACEABLE: that this is written with the cause, and only for that object and what a link of it leads to. It is the same for every
    object, and nothing else relies on it. An object that is gone, does not let the Agent read it, or has no such field adds nothing."""
    me, texts = page.me, []
    if (own := me.path(object)) is None:
        return []
    for path in dict.fromkeys([own, *me.links(object).values()]):
        instructed, whole = page.kept.get("read", {}).get(path, (False, False))
        if not instructed and isinstance(found := me.reads(path, "read"), dict) and isinstance(found.get("instructions"), str) and found["instructions"]:
            texts.append((OWN_INSTRUCTIONS if path == own else INSTRUCTED).format(path=path, object=object, text=found["instructions"]))
            page.kept["read"] = page.kept.get("read", {}) | {path: [True, whole]}
    return texts


# Which node calls which of them is in `behavior_tree`.
PROGRAMS = {"write": _write, "write_facts": _write_facts, "write_record": _write_record, "write_programs": _write_programs, "write_container": _write_container,
            "write_records": _write_records, "write_wakes": _write_wakes, "write_cause": _write_cause, "write_came": _write_came}
