"""Who may call the programs of an object of the App, as participants decide it.

The permissions of an object name objects, and no participant is one. So what participants allow is decided by the object: it has in its own
content the participants whose consent counts, `consenting`, and a program of its own that asks who it is and changes its permissions. It is the
same program for every object that has one and for every participant. The Agent has no part in it: no object but the one that contains it, and the
object itself, may call it.

A participant consents by an external event for a component. Its `object` is the component, which can be left out, or an object in it, such as a
workspace. The kinds, each with its content:

- `ALLOW`, `{"program": name}`: from now on the Agent may call the program; with `"anyone": true` every object may. With `"request": number` it was
  chosen for a request for that program, and that one is allowed too, in the same change: it is done once. If it was allowed already only the
  permissions change; if it was refused, or cannot be done, nothing does. No other request is answered by it.
- `WITHDRAW`, `{"program": name}`: no object may any more, but the object itself and the one that contains it. For a program that can be requested that
  is to be asked first.
- `ALLOW_ONCE`, `{"request": number}`: the object does once what was asked for, and its permissions stay.
- `REFUSE`, `{"request": number}`: it is not done.
- `CONSENTING`, `{"add": [participant, ...], "remove": [participant, ...]}`: whose consent counts. One always stays.
- `ADMIT` and `ADMISSION` are for who may come in by a platform. No object takes them yet.

If the consent of the participant does not count, the program fails and the event does not enter. What is so already changes nothing, and nobody is
told of it. Else the App tells the others the kind and the object, with the `program`, the `request` or both.

An object whose program nobody may call can have one, `request`, that every object may call. It writes down what is asked for among its `requests`
and returns at once: the `number` of the request, the `program` and the `arguments`, `where` that would be done, `by` whom it was asked and when,
`time`, and its `state`. One that is `WAITING` stays until a participant answers it, however long that is. Then it has who did, `answered_by`, and
when, `answered`, and of one that was allowed the `result` of the program. The last `ANSWERED` of those that are answered stay.

CHOICES, REPLACEABLE: which programs a participant can decide on (`Component.open`): those that the components of the App and the workspaces have for
other objects, and not those of what these contain. So whoever takes from the Agent the program `read` of the chat does not keep it from reading a
message by the program of that message. Only commands can be requested; what else a participant disallows is refused. What was allowed before a
participant withdraws it, and has begun for the object, goes on.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from harness_agent.app.component import ANYONE, NOBODY, InitialAgent, native
from harness_agent.app.exchange import participant_name

ALLOW = "allow"
WITHDRAW = "withdraw"
ALLOW_ONCE = "allow once"
REFUSE = "refuse"
CONSENTING = "consenting"  # the kind of the event, and the field of the content
ADMIT = "admit"
ADMISSION = "admission"
CONSENTS = (ALLOW, WITHDRAW, ALLOW_ONCE, REFUSE, CONSENTING, ADMIT, ADMISSION)

# No participant brings this about: an object of a world that began with an earlier version gets what one has now (`renewed`). The content is
# `{"consenting": [participant, ...]}` with what the component needs besides. With `"told": true` it is told to the others.
RENEWED = "renewed"

# Nor this: an object of a new world gets what participants had decided on the one at the same path in an earlier world. The content has `CONSENTING`,
# as `programs` who may call each, "anyone", "agent" or "nobody", and of an object that takes requests these. It is told to nobody.
DECIDED = "decided"

PERMIT = "permit"  # the program that changes the permissions
CONSENT = "consent"  # the program that answers a request
REQUEST = "request"  # the program that writes one down
_TAKES = {PERMIT: (ALLOW, WITHDRAW, CONSENTING, DECIDED), CONSENT: (ALLOW_ONCE, REFUSE)}

WAITING = "waiting"
ALLOWED = "allowed"
REFUSED = "refused"
ANSWERED = 50  # requests that are kept after they were answered

AGENT = f"/{InitialAgent.name}"


def closed(container: str) -> dict[str, bool]:
    """Who may call a program that no other object may: the object itself, and the one with this id, which contains it."""
    return NOBODY | {".": True, container: True}


def for_the_agent(container: str, agent: str) -> dict[str, bool]:
    """The same, and the Agent, by its id: as if a participant had allowed it."""
    return closed(container) | {agent: True}


def consented(content: dict[str, Any], name: str, container: str, consenting: Iterable[dict[str, str]]) -> dict[str, Any]:
    """The initial content of an object on which participants decide, whose native programs are registered as `<name>.<program>`."""
    return content | {CONSENTING: list(consenting), "programs": content["programs"] | {PERMIT: native(f"{name}.{PERMIT}")},
                      "permissions": content["permissions"] | {PERMIT: closed(container)}}


def requested(content: dict[str, Any], name: str, container: str) -> dict[str, Any]:
    """The same with the two programs for requests."""
    return content | {"requests": [], "last_request": 0,
                      "programs": content["programs"] | {program: native(f"{name}.{program}") for program in (REQUEST, CONSENT)},
                      "permissions": content["permissions"] | {REQUEST: ANYONE, CONSENT: closed(container)}}


# What `receive` of a component does with these events, before it does what only that component knows.


def receive_consent(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Have the object that a consent is about take it."""
    kind = value["kind"]
    program = next((program for program, kinds in _TAKES.items() if kind in kinds), None)
    path = me.path() if value["object"] is None else me.path(value["object"])
    if program is None or path is None or path != me.path() and not path.startswith(me.path() + "/"):
        raise ValueError(f"nothing of the kind {kind!r} happens to {value['object']!r} here")
    return me.call(path, program, {name: value[name] for name in ("kind", "participant", "content")})


def renew(me: Any, fresh: Mapping[str, Any], open: Iterable[str]) -> bool:
    """An object of an earlier version gets what a `fresh` one has now: the programs it lacks, each with who may call it, the fields that go with
    them, and the permissions of the `open` programs that nobody may call at first. All else of it stays. False if it has that already."""
    own = me.content()
    if PERMIT in own["programs"]:
        return False
    new = [name for name in fresh["programs"] if name not in own["programs"]]
    changed = [*new, *(name for name in open if fresh["permissions"][name] != ANYONE)]
    me.change({name: value for name, value in fresh.items() if name in (CONSENTING, "requests", "last_request")} | own
              | {"programs": own["programs"] | {name: fresh["programs"][name] for name in new},
                 "permissions": own["permissions"] | {name: fresh["permissions"][name] for name in changed}})
    return True


# The programs.


def permitting(open: tuple[str, ...]) -> Callable[[Any, dict[str, Any]], dict[str, Any] | None]:
    """The program `PERMIT` of an object whose `open` programs participants decide on."""
    def permit(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
        kind, given, own = arguments["kind"], arguments["content"], me.content()
        if kind == DECIDED:
            _decided(me, own, given, open)
            return None
        _counts(me, own, arguments["participant"])
        if kind == CONSENTING:
            _only(given, "add", "remove")
            found = {participant_name(one): one for one in own[CONSENTING]} | {participant_name(one): one for one in given.get("add", [])}
            for one in given.get("remove", []):
                found.pop(participant_name(one), None)
            if not found:
                raise ValueError(f"there is a participant whose consent counts for {me.path()!r}")
            if (new := list(found.values())) == own[CONSENTING]:
                return None
            me.change(own | {CONSENTING: new})
            return {"kind": kind, "object": me.path()}
        _only(given, "program", *(("anyone", "request") if kind == ALLOW else ()))
        program, anyone = given["program"], given.get("anyone", False)
        if program not in open or program not in own["programs"] or type(anyone) is not bool:
            raise ValueError(f"whether {me.path()!r} lets others call {program!r} is not for a participant to say")
        who, agent = own["permissions"].get(program, {}), me.id(AGENT)
        if kind == WITHDRAW:
            new = closed(me.id(".."))
        elif anyone:
            new = ANYONE
        else:
            new = who if who.get(agent, who.get("*")) is True else who | {agent: True}
        told = {"kind": kind, "object": me.path(), "program": program}
        if "request" in given:
            asked = _request(me, own, given["request"], ALLOWED)
            if asked["program"] != program:
                raise ValueError(f"the request {given['request']} is for {asked['program']!r}")
            if asked["state"] == WAITING:
                own, done = _answered(me, asked, ALLOWED, arguments["participant"])
                told |= _of_request(asked) | done
        if new == who and "request" not in told:
            return None
        me.change(own | {"permissions": own["permissions"] | {program: new}})
        return told

    return permit


def _decided(me: Any, own: dict[str, Any], given: dict[str, Any], open: tuple[str, ...]) -> None:
    nobody = closed(me.id(".."))
    may = {"nobody": nobody, "agent": for_the_agent(me.id(".."), me.id(AGENT)), "anyone": ANYONE}
    me.change(own | {name: given[name] for name in (CONSENTING, "requests", "last_request") if name in own}
              | {"permissions": own["permissions"] | {name: may[who] for name, who in given["programs"].items() if name in open}})


def requesting(program: str, about: Any, check: Callable[[dict[str, Any]], Any], where: Callable[[dict[str, Any]], Any]) -> Any:
    """The program `REQUEST` for a `program` of the same object, `about` which it takes the same arguments. `check` raises if these are not such
    as it takes, and `where` gives from the content of the object where it does what it does."""
    def request(me: Any, arguments: dict[str, Any]) -> int:
        own, caller = me.content(), me.caller()
        check(arguments)
        number = own["last_request"] + 1
        asked = {"number": number, "program": program, "arguments": arguments, "where": where(own), "by": caller, "time": me.time(), "state": WAITING}
        me.change(own | {"last_request": number, "requests": [*own["requests"], asked]})
        return number

    request.parameters = about.parameters
    return request


def answer(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The program `CONSENT`: a request is allowed, and done by the object itself, or it is refused. A request is answered once."""
    kind, given, own = arguments["kind"], arguments["content"], me.content()
    _counts(me, own, arguments["participant"])
    _only(given, "request")
    asked = _request(me, own, given["request"], state := ALLOWED if kind == ALLOW_ONCE else REFUSED)
    if asked["state"] == state:
        return None
    own, done = _answered(me, asked, state, arguments["participant"])
    me.change(own)
    return {"kind": kind, "object": me.path()} | _of_request(asked) | done


def _request(me: Any, own: dict[str, Any], number: Any, state: str) -> dict[str, Any]:
    """The request with this number, which waits or has this state already."""
    asked = next((one for one in own.get("requests", []) if type(number) is int and one["number"] == number), None)
    if asked is None:
        raise ValueError(f"{me.path()!r} has no request {number!r}, or no longer")
    if asked["state"] not in (WAITING, state):
        raise ValueError(f"the request {number} was answered: it is {asked['state']}")
    return asked


def _of_request(asked: dict[str, Any]) -> dict[str, Any]:
    """What others are told of the request that was answered. It is no object, so also what `read` of the object takes to give it."""
    return {"request": asked["number"], "read": {"request": asked["number"]}}


def _answered(me: Any, asked: dict[str, Any], state: str, participant: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Do what was asked for if it is allowed. Gives the content of the object with the answer, and the `result`."""
    done = {"result": me.call(".", asked["program"], asked["arguments"])} if state == ALLOWED else {}
    own = me.content()
    answer = {"state": state, "answered_by": participant, "answered": me.time()} | done
    requests = [one | answer if one["number"] == asked["number"] else one for one in own["requests"]]
    over = [one["number"] for one in requests if one["state"] != WAITING][:-ANSWERED]
    return own | {"requests": [one for one in requests if one["number"] not in over]}, done


def _counts(me: Any, own: dict[str, Any], participant: Any) -> None:
    name = participant_name(participant)
    if name not in map(participant_name, own[CONSENTING]):
        raise ValueError(f"the consent of {name} does not count for {me.path()!r}")


def _only(given: Any, *known: str) -> None:
    if not isinstance(given, dict) or not set(given) <= set(known):
        raise ValueError(f"a consent of this kind has no more than {', '.join(known)}")
