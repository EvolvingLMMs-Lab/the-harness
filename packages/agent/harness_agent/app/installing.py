"""The programs of the App itself: it takes each external event and hands it to what it contains, and it connects what participants bring in.

Its content has the name of the program by which each of its objects takes the events that are for it, `receive`, and whose consent counts, `consenting`.

`install` creates the object of a connection (`connected`) and has it connected; `disconnect` has it disconnected: the object stays with all that is in it, and is the same one when it is connected again; and
`remove` removes it with all that it contains. What can be installed are the works of the showcase that say so. An account, a token or a code to scan is given outside the world, by a participant: until then
the connection is not connected, and says why. None of it is ever here.

CHOICE, REPLACEABLE: at first the Agent may call all three. Participants whose consent counts for the App can have it ask first (`consent`); then it asks by `request`.

External events for the App itself (`APP` as the component): `INSTALL`, `DISCONNECT` and `REMOVE`, of a participant whose consent counts here; what is for the consent; and `ADOPTED`, which no participant
can bring about: something that was connected before there were objects for that has one now, once, with what was decided on it then, and what was said by way of it goes on there; and `SAME`, which neither can:
what was installed turned out to be the account of a connection that was disconnected, so it is that one again, and there is no other. It sends out `REMOVE`.

And `ACCESSORIES`, of any participant: something is given to the Agent, and what it wears is changed (`harness_agent.agent.accessories`). The content is
`{"take_off": [name, ...], "give": [{"name", "content"}, ...], "wear": [{"name", "content"}, ...]}`. For each that is to `give` or to `wear` the App creates an object at the top level (`given`). To have one
taken off or worn it calls the programs of the Agent, in this order, so that one can be worn in place of another of that name, and says for whom. Whether that is done is for the Agent to say: if it does
not let it, what was given is there all the same, and what is told says so, `refused`. One that the Agent has taken off itself meanwhile is not taken off again, and one whose name it has given to
something else gets a number.

And `BEHAVIOR_TREE`, of any participant: the behavior tree of the Agent is rewritten (`harness_agent.agent.behavior_tree`). The content is `{"program": "add", "change" or "remove", "arguments": {...}}`, what
that program takes, with the paths from the top level on. The App calls it and says for whom. Whether that is done is for the tree to say: what it refuses does not enter, and why is the reason of that.

And `MEMORY`, of any participant, in the same way: a record of the memory of the Agent is changed or removed (`harness_agent.agent.memory`), with `"change"` or `"remove"` as the program."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from harness_agent.app import admission, connected, given as gifts
from harness_agent.app.admission import ASK_FIRST, GROUPS, PEOPLE
from harness_agent.app.component import ANYONE, NOBODY, having, mine, native, only_these, takes
from harness_agent.app.consent import (AGENT, ANSWERING, CONSENT, CONSENTING, CONSENTS, DECIDED, PERMIT, REQUEST, Permissions, answer, closed, consented, counts, for_the_agent, permitting,
                                       receive_consent, requested, requesting_any)
from harness_agent.app.connected import CONNECT, CONNECTED, CONNECTING, DISCONNECT, DISCONNECTED, NOT_CONNECTED
from harness_agent.app.exchange import exchanged, is_participant, participant_name
from harness_agent.world.backends import Native, WorldError
from harness_agent.world.parameters import A_PATH, A_TEXT, SOME_FIELDS, WHOLE

APP = "App"
INSTALL = "install"
REMOVE = "remove"
ADOPTED = "adopted"
SAME = "same"
ACCESSORIES = "accessories"
BEHAVIOR_TREE = "behavior_tree"
MEMORY = "memory"
OF_THE_AGENT = {BEHAVIOR_TREE: "node", MEMORY: "record"}  # what the Agent contains of which programs are called for participants, each with the argument by which these name what they are about
OPEN = (INSTALL, DISCONNECT, REMOVE)
SHOWCASE = "showcase"
INSTALLS = "installs"  # the program of the showcase that says what a work installs

def content(receive: Mapping[str, str], consenting: Iterable[dict[str, str]], agent: str | None = None) -> dict[str, Any]:
    """The initial content of the App. `agent` is the id of the Agent, None as long as there is none."""
    who = closed(None) if agent is None else for_the_agent(None, agent)
    own = having(start=(native(f"{APP}.start"), NOBODY), receive=(native(f"{APP}.receive"), NOBODY), connections=(native(f"{APP}.connections"), ANYONE),
                 **{name: (native(f"{APP}.{name}"), who) for name in OPEN})
    return {"startup": "start", "receive": dict(receive)} | requested(consented(own, APP, None, consenting), APP, None, by_models=False)


def _start(me: Any, _arguments: dict[str, Any]) -> None:
    me.wait("external event", "receive")


def _receive(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    value, receive = arguments["value"], me.content()["receive"]
    component = value["component"]
    if component == APP:
        happened = _receive_own(me, value)
        if happened is not None and is_participant(value["participant"]):
            happened = {"participant": value["participant"]} | happened
    elif isinstance(component, str) and component in receive:
        happened = me.call(mine(me, component), receive[component], value, given_from=me.given_from())
    else:
        raise ValueError(f"the App has no component {component!r}")
    return None if happened is None else happened | {"component": component}


def _receive_own(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    kind, given, by = value["kind"], value["content"] or {}, value["participant"]
    if kind in CONSENTS:
        return receive_consent(me, value)
    if kind in (INSTALL, DISCONNECT, REMOVE) and "reason" not in given:
        counts(me, me.content(), by)
        if kind == INSTALL:
            path = _installed(me, given, by, [by])
        else:
            path = me.given_path(value["object"]) if value["object"] is not None else None
            _disconnected(me, path) if kind == DISCONNECT else _removed(me, path)
        return {"kind": kind, "object": path if kind != REMOVE else None} | ({"name": path.rpartition("/")[2]} if kind == REMOVE else {})
    if kind == ACCESSORIES:
        return _worn(me, given, by)
    if kind in OF_THE_AGENT:
        return _called_for(me, kind, given, by)
    if by is not None:
        raise ValueError(f"no participant brings about what is {kind!r}")
    if kind == ADOPTED:
        return _adopted(me, given)
    if kind == SAME:
        _removed(me, given["instead_of"])
        return {"kind": kind, "object": _installed(me, {"connection": given["connection"], "settings": given.get("settings") or {}}, None, [])}
    if kind == DECIDED:
        return receive_consent(me, value)
    if kind in ("sent", "not sent"):  # what became of having something removed outside
        return None
    raise ValueError(f"nothing of the kind {kind!r} happens to the App")


def _worn(me: Any, given: dict[str, Any], by: Any) -> dict[str, Any] | None:
    """Give the Agent something, and have it take off and wear what it lets. Gives the paths of what is `taken_off`, of what is `given` and not worn, and of what is `worn`, and what was `refused`;
    None if there was nothing to do."""
    only_these(given, "take_off", "give", "wear")
    there, told = set(me.components(AGENT)), {"taken_off": [], "given": [], "worn": [], "refused": []}

    def asked(program: str, arguments: dict[str, Any]) -> str | None:
        try:
            return me.call(AGENT, program, arguments | ({} if by is None else {"participant": by}))
        except WorldError as error:
            told["refused"].append({"program": program, **arguments, "reason": str(error)})
            return None

    for name in given.get("take_off", []):
        if name in there and (path := asked("take_off", {"name": name})) is not None:
            there.remove(name)
            told["taken_off"].append(path)
    told["given"] += [gifts.give(me, one["name"], one["content"]) for one in given.get("give", [])]
    for one in given.get("wear", []):
        path, name = gifts.give(me, one["name"], one["content"]), gifts.unused(there, one["name"])
        if (worn := asked("wear", {"name": name, "object": path})) is None:
            told["given"].append(path)
        else:
            there.add(name)
            told["worn"].append(worn)
    told = {what: found for what, found in told.items() if found}
    new = [*told.get("given", []), *told.get("worn", [])]
    return {"kind": ACCESSORIES, "object": new[0] if len(new) == 1 else None} | told if told else None


def _called_for(me: Any, kind: str, given: dict[str, Any], by: Any) -> dict[str, Any]:
    """Call a program of what the Agent contains for a participant. Gives the `program` and the path of what was added, changed or removed, the `node` or the `record`."""
    only_these(given, "program", "arguments")
    program, arguments = given.get("program"), given.get("arguments")
    if not isinstance(arguments, dict) or "participant" in arguments:
        raise ValueError("the arguments are named fields, and for whom it is done is not among them")
    named = OF_THE_AGENT[kind]
    about = me.given_path(arguments[named]) if isinstance(arguments.get(named), str) else None  # what is removed has no path after that
    added = me.call(f"{AGENT}/{kind}", program, arguments | ({} if by is None else {"participant": by}), given_from=me.given_from())
    about = about or added
    return {"kind": kind, "object": me.path(about), "program": program, named: about}


# Installing.


def _connection(me: Any, path: Any) -> str:
    """The name of a connection at a path."""
    found = me.given_path(path) if isinstance(path, str) else None
    name = found.removeprefix(f"{me.path()}/") if found is not None else ""
    if not _is_connection(me, name):
        raise ValueError(f"{path!r} is no connection")
    return name


def _is_connection(me: Any, name: str) -> bool:
    return name in me.content().get("connections", [])


def _free(me: Any, what: str) -> str:
    """The name of a new object for what is installed: none here has it."""
    return gifts.unused(me.components(), what)


def _installed(me: Any, given: dict[str, Any], by: Any, consenting: list[dict[str, str]]) -> str:
    """Create a connection, or have one that was disconnected be connected again. Gives its path."""
    own, settings = me.content(), given.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("the settings are named fields")
    if (again := given.get("connection") or (mine(me, given["name"]) if _is_connection(me, given.get("name") or "") else None)) is not None:
        name = _connection(me, again)
        state = me.call(mine(me, name), "read")
        if state["state"] not in (DISCONNECTED, NOT_CONNECTED):
            raise ValueError(f"{mine(me, name)!r} is {state['state']}")
        me.call(mine(me, name), "receive", exchanged(name, CONNECT, content={"settings": state.get("settings", {}) | settings} | ({"connected_by": by, CONSENTING: consenting} if by is not None else {})))
        return mine(me, name)
    what = given.get("what")
    if not isinstance(what, str) or not what:
        raise ValueError("it is to be said what is installed")
    showcase = me.path(mine(me, SHOWCASE))
    offered = _offered(me, showcase, what) if showcase is not None and INSTALLS in me.programs(showcase) else None
    if offered is None and "declared" not in given:
        raise ValueError(f"nothing that can be installed is called {what!r}")
    offered = (offered or {}) | {name: given[name] for name in ("what", "title", "declared") if name in given and name != "what" or offered is None and name in given}
    name = given.get("name") or _free(me, offered["what"])
    if me.path(mine(me, name)) is not None:
        raise ValueError(f"there is an object {mine(me, name)!r} already")
    _create(me, own, name, {"what": offered["what"], "title": given.get("title") or offered.get("title") or offered["what"], "settings": settings, "declared": offered.get("declared") or {},
                            "connected_by": by, CONSENTING: consenting or own[CONSENTING], "state": NOT_CONNECTED},
            given.get("admission") or {}, given.get("admitted") or {}, ASK_FIRST)
    me.call(mine(me, name), "receive", exchanged(name, CONNECT, content={}))
    return mine(me, name)


def _offered(me: Any, showcase: str, what: Any) -> dict[str, Any] | None:
    """What the showcase says is installed by `what`: what that is called or, with a `/` in it, the path of the work."""
    if isinstance(what, str) and "/" in what and (what := me.given_path(what)) is None:
        return None
    return me.call(showcase, INSTALLS, {"what": what})


def _create(me: Any, own: dict[str, Any], name: str, fields: dict[str, Any], ways: dict[str, str], admitted: dict[str, Any], otherwise: str) -> None:
    if set(ways) - {PEOPLE, GROUPS} or any(way not in admission.WAYS for way in ways.values()):
        raise ValueError(f"who comes in is decided by one of {', '.join(admission.WAYS)}")
    now = me.time()
    new = connected.connection(name, me.id(), me.id(AGENT), {"time": now, "since": now} | fields, ways.get(PEOPLE, otherwise), ways.get(GROUPS, otherwise))
    for what in (PEOPLE, GROUPS):
        for one in admitted.get(what, []):
            one = one if isinstance(one, dict) and ("name" in one or "group" in one) else {"name": one}
            who = one.get("name", one.get("group"))
            who = participant_name({"platform": name, "account": who}) if what == PEOPLE else who
            new = admission.with_admitted(new, what, who, {"time": now, "by": fields.get("connected_by")} | {part: one[part] for part in ("hears", "mark") if part in one})
    me.change(own | {"receive": own["receive"] | {name: "receive"}, "connections": [*own.get("connections", []), name]})
    me.create(name, new)


def _disconnected(me: Any, path: Any) -> None:
    name = _connection(me, path)
    me.call(mine(me, name), "receive", exchanged(name, DISCONNECT))


def _removed(me: Any, path: Any) -> None:
    name, own = _connection(me, path), me.content()
    me.remove(name)
    me.change(own | {"receive": {one: program for one, program in own["receive"].items() if one != name}, "connections": [one for one in own["connections"] if one != name]})
    me.send(exchanged(APP, REMOVE, content={"name": name}))


def _adopted(me: Any, given: dict[str, Any]) -> None:
    """What was connected before there was an object for it."""
    name, own = given["name"], me.content()
    if me.path(mine(me, name)) is None:
        fields = {"what": given["what"], "title": given.get("title") or given["what"], "settings": given.get("settings") or {}, "declared": given.get("declared") or {}, "rules": given.get("rules") or {},
                  "connected_by": given.get("connected_by"), CONSENTING: given.get(CONSENTING) or own[CONSENTING], "state": given.get("state") or CONNECTING, "account": given.get("account")}
        _create(me, own, name, fields | {part: given[part] for part in ("requests", "last_request", "since", "time", "news", "last_news", "reason") if part in given},
                given.get("admission") or {}, given.get("admitted") or {}, admission.EVERYONE)
    for one in given.get("went_on", []):
        happened = me.call(mine(me, name), "receive", exchanged(name, connected.WENT_ON, content={part: one[part] for part in ("in", "person", "group", "before") if part in one}))
        component = one["before"].split("/")[2]
        me.call(mine(me, component), own["receive"][component], exchanged(component, "moved", object=one["before"], content={"to": me.id(happened["object"])}))


# The programs for others.


SAID = {"settings": ("named fields, of those that it says it has; none of them a secret: what is one is given by a participant, and not here", SOME_FIELDS)}


@takes(optional={"what": ("what a work of the showcase says that it installs, or the path of that work, which has a / in it", A_TEXT), "connection": ("in place of `what`: the path of one that is not connected any more, to have it connected again", A_PATH),
                 "title": ("what it is called", A_TEXT)} | SAID)
def _install(me: Any, arguments: dict[str, Any]) -> str:
    """Install something. Gives the path of the object of the connection."""
    only_these(arguments, *_install.parameters)
    if ("what" in arguments) == ("connection" in arguments):
        raise ValueError("either `what` or a `connection` is installed")
    by = me.content().get(ANSWERING)  # the participant who allows it, if one does now
    return _installed(me, arguments, by, [by] if by is not None else [])


CONNECTION = {"connection": ("the path of a connection", A_PATH)}


@takes(CONNECTION)
def _disconnect(me: Any, arguments: dict[str, Any]) -> None:
    """Disconnect it. It stays with what is in it."""
    _only_connection(arguments)
    _disconnected(me, arguments["connection"])


@takes(CONNECTION)
def _remove(me: Any, arguments: dict[str, Any]) -> None:
    """Remove it with all that it contains. That cannot be undone."""
    _only_connection(arguments)
    _removed(me, arguments["connection"])


def _only_connection(arguments: dict[str, Any]) -> None:
    if set(arguments) != {"connection"}:
        raise ValueError("a connection is given, and nothing else")


@takes(optional={"request": ("the number of a request, to read what became of it", WHOLE)})
def _connections(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """What is connected, and the last requests. It has not the name `read`: that would have it written in every wake for something that an object of the App tells."""
    own = me.content()
    if set(arguments) - {"request"}:
        raise ValueError("either all is given or one of the requests")
    if "request" in arguments:
        if (one := next((one for one in own.get("requests", []) if one["number"] == arguments["request"]), None)) is None:
            raise ValueError(f"the App has no request {arguments['request']!r}, or no longer")
        return one
    found = [{"connection": mine(me, name)} | {part: value for part, value in (me.reads(mine(me, name), "read") or {}).items() if part in ("what", "title", "state", "reason")} for name in own.get("connections", [])]
    return {"connections": found, "requests": [{part: one[part] for part in ("number", "program", "arguments", "state")} for one in own.get("requests", [])[-10:]]}


def _check(me: Any, own: dict[str, Any], program: Any, arguments: dict[str, Any], path: str) -> str:
    if program not in OPEN or path != me.path():
        raise ValueError(f"of the App {', '.join(OPEN)} are requested, not {program!r}")
    if program == INSTALL and "what" in arguments and (showcase := me.path(mine(me, SHOWCASE))) is not None and _offered(me, showcase, arguments["what"]) is None:
        raise ValueError(f"nothing that can be installed is called {arguments['what']!r}")
    if program != INSTALL:
        _only_connection(arguments)
        _connection(me, arguments["connection"])
    return program


def _asker(me: Any, by: Any) -> Any:
    """Who asks: a work of the showcase says for whom it does."""
    caller = me.caller()
    if by is None:
        return caller
    if caller is None or not caller["path"].startswith(f"{me.path()}/{SHOWCASE}/"):
        raise ValueError("only a work of the showcase asks for another")
    return by


def natives() -> dict[str, Native]:
    return {f"{APP}.start": _start, f"{APP}.receive": _receive, f"{APP}.connections": _connections, f"{APP}.{INSTALL}": _install, f"{APP}.{DISCONNECT}": _disconnect,
            f"{APP}.{REMOVE}": _remove, f"{APP}.{PERMIT}": permitting(Permissions(OPEN)), f"{APP}.{REQUEST}": requesting_any(_check, _asker), f"{APP}.{CONSENT}": answer}


__all__ = ["ACCESSORIES", "ADOPTED", "APP", "BEHAVIOR_TREE", "CONNECTED", "INSTALL", "OPEN", "REMOVE", "SAME", "content", "natives"]
