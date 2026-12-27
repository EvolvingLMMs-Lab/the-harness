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
- `CHOOSE`, `{"request": number, "option": id}`: of a request that has `options`, one of these is chosen. No other kind answers such a one.
- `CONSENTING`, `{"add": [participant, ...], "remove": [participant, ...]}`: whose consent counts. One always stays.
- `ADMIT` and `ADMISSION` are for who may come in (`harness_agent.app.admission`).

If the consent of the participant does not count, the program fails and the event does not enter. What is so already changes nothing, and nobody is
told of it. Else the App tells the others the kind and the object, with the `program`, the `request` or both.

An object whose program nobody may call can have one, `request`, that every object may call. It writes down what is asked for among its `requests`
and returns at once: the `number` of the request, the `program` and the `arguments`, `where` that would be done, `by` whom it was asked and when,
`time`, and its `state`. Where it is for any of the programs of an object and of what that contains (`requesting_any`), it also has the `object`, and the program is
written as participants decide on it. The paths in the arguments go from where whoever asked was then, which is kept as `from`: they name the same when it is done later, and by
another. One that is `WAITING` stays until a participant answers it, however long that is. Then it has who did, `answered_by`, and
when, `answered`, and of one that was allowed the `result` of the program. The last `ANSWERED` of those that are answered stay.

A model that does something by tools of its own, as an external agent does, can ask for a permission itself. That is written among the `requests` too, by
the program `ASK`, which only a wake of the Agent calls and no model: what it is about is in the `arguments`, with the `options` that the model gives, each
`{"optionId", "name", "kind"}`. The wake waits for the answer, which has the `option` that was chosen, and it is `ALLOWED` or `REFUSED` by the kind of
that. One that nobody answered in time is `UNANSWERED`, and one whose wake was over before is `CANCELLED` (`ASK_NO_MORE`). The object executes nothing for it, and
that it was answered is told to nobody: whoever asked has the answer.

CHOICES, REPLACEABLE: which programs a participant can decide on (`Component.open`): those that the components of the App and the workspaces have for
other objects, and not those of what these contain. So whoever takes from the Agent the program `read` of the chat does not keep it from reading a
message by the program of that message. Of what a participant connected it is all programs that act (`connected`). Of the components only commands can be requested; what
else a participant disallows there is refused. What was allowed before a participant withdraws it, and has begun for the object, goes on.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from harness_agent.app.component import ANYONE, NOBODY, InitialAgent, mine, native, takes
from harness_agent.app.exchange import participant_name

ALLOW = "allow"
WITHDRAW = "withdraw"
ALLOW_ONCE = "allow once"
REFUSE = "refuse"
CHOOSE = "choose"
CONSENTING = "consenting"  # the kind of the event, and the field of the content
ADMIT = "admit"
ADMISSION = "admission"
CONSENTS = (ALLOW, WITHDRAW, ALLOW_ONCE, REFUSE, CHOOSE, CONSENTING, ADMIT, ADMISSION)

# No participant brings this about: an object of a world that began with an earlier version gets what one has now (`renewed`). The content is
# `{"consenting": [participant, ...]}` with what the component needs besides. With `"told": true` it is told to the others.
RENEWED = "renewed"

# Nor this: an object of a new world gets what participants had decided on the one at the same path in an earlier world. The content has `CONSENTING`,
# as `programs` who may call each, "anyone", "agent" or "nobody", and of an object that takes requests these. It is told to nobody.
DECIDED = "decided"

PERMIT = "permit"  # the program that changes the permissions
CONSENT = "consent"  # the program that answers a request
REQUEST = "request"  # the program that writes one down
ASK = "model_asks"  # that writes down what a model asks itself
ASK_NO_MORE = "model_asks_no_more"  # and says that it waits for no answer any more
ANSWERING = "answering"  # the field of a content with the participant who answers, while what was asked for by `requesting_any` is done
ADMITTING = "admitting"  # the program that has who may come in
_TAKES = {PERMIT: (ALLOW, WITHDRAW, CONSENTING, DECIDED), CONSENT: (ALLOW_ONCE, REFUSE, CHOOSE), ADMITTING: (ADMIT, ADMISSION)}

# Who may call a program, in the words that participants are told it with.
NO_OBJECT = "nobody"
THE_AGENT = "agent"
ANY_OBJECT = "anyone"

WAITING = "waiting"
ALLOWED = "allowed"
REFUSED = "refused"
UNANSWERED = "unanswered"
CANCELLED = "cancelled"
ANSWERED = 50  # requests that are kept after they were answered

AGENT = f"/{InitialAgent.name}"


def closed(container: str | None) -> dict[str, bool]:
    """Who may call a program that no other object may: the object itself, and the one with this id, which contains it. The App is contained in none."""
    return NOBODY | {".": True} | ({} if container is None else {container: True})


def container_of(me: Any) -> str | None:
    """The id of the object that contains this one, None if it is at the top level."""
    return None if me.path().count("/") == 1 else me.id(mine(me, ".."))


def who_may(allowed: Any, agent: str | None) -> str:
    """Which of the three it is, by what the permissions of an object say of a program."""
    allowed = allowed if isinstance(allowed, dict) else {}
    return ANY_OBJECT if allowed.get("*") is True else THE_AGENT if agent is not None and allowed.get(agent) is True else NO_OBJECT


def as_permission(who: str, container: str | None, agent: str | None) -> dict[str, bool]:
    """What the permissions say for one of the three."""
    return ANYONE if who == ANY_OBJECT else closed(container) if who == NO_OBJECT or agent is None else for_the_agent(container, agent)


class Permissions:
    """Which programs of an object participants decide on, and how it has what they decide: here its permissions say it themselves."""

    def __init__(self, open: Iterable[str]) -> None:
        self._open = tuple(open)

    def open(self, own: dict[str, Any]) -> list[str]:
        return [name for name in self._open if name in own["programs"]]

    def who(self, me: Any, own: dict[str, Any], program: str) -> str:
        return who_may(own["permissions"].get(program), me.id(AGENT))

    def let(self, me: Any, own: dict[str, Any], decided: dict[str, str]) -> dict[str, Any]:
        """The content with what was decided, and that done in whatever else has it."""
        return own | {"permissions": own["permissions"] | {program: as_permission(who, container_of(me), me.id(AGENT)) for program, who in decided.items()}}


def for_the_agent(container: str | None, agent: str) -> dict[str, bool]:
    """The same, and the Agent, by its id: as if a participant had allowed it."""
    return closed(container) | {agent: True}


def consented(content: dict[str, Any], name: str, container: str | None, consenting: Iterable[dict[str, str]]) -> dict[str, Any]:
    """The initial content of an object on which participants decide, whose native programs are registered as `<name>.<program>`."""
    return content | {CONSENTING: list(consenting), "programs": content["programs"] | {PERMIT: native(f"{name}.{PERMIT}")},
                      "permissions": content["permissions"] | {PERMIT: closed(container)}}


def requested(content: dict[str, Any], name: str, container: str | None, by_models: bool = True) -> dict[str, Any]:
    """The same with the programs for requests, and with those for what a model asks itself. `ASK` and `ASK_NO_MORE` look themselves at who calls (`by_a_wake`): the
    Agent can have no id yet."""
    who = {REQUEST: ANYONE, CONSENT: closed(container)} | ({ASK: ANYONE, ASK_NO_MORE: ANYONE} if by_models else {})
    return content | {"requests": [], "last_request": 0, "programs": content["programs"] | {program: native(f"{name}.{program}") for program in who},
                      "permissions": content["permissions"] | who}


def by_a_wake(me: Any) -> int:
    """Refuse whoever calls but a wake of the Agent. Gives the number of its execution. That it was not the model which asked for the call is seen to where
    the calls of the model are made (`harness_agent.agent.executions`)."""
    cause = me.execution()["cause"]
    if cause["kind"] != "call" or cause["object"] != me.id(AGENT) or cause["program"] != "wake":
        raise ValueError("only a wake of the Agent calls this")
    return cause["number"]


# What `receive` of a component does with these events, before it does what only that component knows.


def receive_consent(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Have the object that a consent is about take it."""
    kind = value["kind"]
    program = next((program for program, kinds in _TAKES.items() if kind in kinds), None)
    path = me.path() if value["object"] is None else me.given_path(value["object"])
    if program is None or path is None or path != me.path() and not path.startswith(me.path() + "/"):
        raise ValueError(f"nothing of the kind {kind!r} happens to {value['object']!r} here")
    return me.call(path, program, {name: value[name] for name in ("kind", "participant", "content")}, given_from=me.given_from())


def lacking(own: Mapping[str, Any], fresh: Mapping[str, Any]) -> list[str]:
    """The programs that a fresh object has now and one of an earlier version does not."""
    return [name for name in fresh["programs"] if name not in own["programs"]]


def renew(me: Any, fresh: Mapping[str, Any], open: Iterable[str]) -> bool:
    """An object of an earlier version gets what a `fresh` one has now: the programs it lacks, each with who may call it, the fields that go with
    them, and the permissions of the `open` programs that nobody may call at first, if participants could not decide on them yet. All else of it
    stays. False if it has that already."""
    own = me.content()
    if not (new := lacking(own, fresh)):
        return False
    changed = [*new, *(name for name in open if PERMIT in new and fresh["permissions"][name] != ANYONE)]
    me.change({name: value for name, value in fresh.items() if name != "startup"} | own
              | {"programs": own["programs"] | {name: fresh["programs"][name] for name in new},
                 "permissions": own["permissions"] | {name: fresh["permissions"][name] for name in changed}})
    return True


# The programs.


def permitting(open: tuple[str, ...] | Permissions) -> Callable[[Any, dict[str, Any]], dict[str, Any] | None]:
    """The program `PERMIT` of an object whose `open` programs participants decide on."""
    rules = Permissions(open) if isinstance(open, tuple) else open

    def permit(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
        kind, given, own = arguments["kind"], arguments["content"], me.content()
        if kind == DECIDED:
            _decided(me, own, given, rules)
            return None
        counts(me, own, arguments["participant"])
        if kind == CONSENTING:
            only_these(given, "add", "remove")
            found = {participant_name(one): one for one in own[CONSENTING]} | {participant_name(one): one for one in given.get("add", [])}
            for one in given.get("remove", []):
                found.pop(participant_name(one), None)
            if not found:
                raise ValueError(f"there is a participant whose consent counts for {me.path()!r}")
            if (new := list(found.values())) == own[CONSENTING]:
                return None
            me.change(own | {CONSENTING: new})
            return {"kind": kind, "object": me.path()}
        only_these(given, "program", *(("anyone", "request") if kind == ALLOW else ()))
        program, anyone = given["program"], given.get("anyone", False)
        if program not in rules.open(own) or type(anyone) is not bool:
            raise ValueError(f"whether {me.path()!r} lets others call {program!r} is not for a participant to say")
        who = rules.who(me, own, program)
        new = NO_OBJECT if kind == WITHDRAW else ANY_OBJECT if anyone or who == ANY_OBJECT else THE_AGENT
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
        me.change(rules.let(me, own, {program: new}))
        return told

    return permit


def _decided(me: Any, own: dict[str, Any], given: dict[str, Any], rules: Permissions) -> None:
    if "requests" in given:  # the wake that waited for an answer was of the other world
        given = given | {"requests": [one | {"state": CANCELLED, "answered": me.time()} if one["state"] == WAITING and "options" in one else one for one in given["requests"]]}
    open = rules.open(own)
    me.change(rules.let(me, own | {name: given[name] for name in (CONSENTING, "requests", "last_request") if name in own and name in given},
                        {name: who for name, who in given["programs"].items() if name in open}))


def requesting(program: str, about: Any, check: Callable[[dict[str, Any]], Any], where: Callable[[dict[str, Any]], Any]) -> Any:
    """The program `REQUEST` for a `program` of the same object, `about` which it takes the same arguments. `check` raises if these are not such
    as it takes, and `where` gives from the content of the object where it does what it does."""
    def request(me: Any, arguments: dict[str, Any]) -> int:
        own, caller = me.content(), me.caller()
        check(arguments)
        return ask_for(me, own, program=program, arguments=arguments, where=where(own), by=caller)

    request.parameters = about.parameters
    return request


def ask_for(me: Any, own: dict[str, Any], **asked: Any) -> int:
    """Write a request down. Gives its number. Its arguments are kept as they were given, so with them it is kept where the paths in them go from."""
    number = own["last_request"] + 1
    me.change(own | {"last_request": number, "requests": [*own["requests"], {"number": number} | asked | {"from": me.given_from(), "time": me.time(), "state": WAITING}]})
    return number


def requesting_any(check: Callable[[Any, dict[str, Any], str, dict[str, Any], str], str], asker: Callable[[Any, Any], Any] = lambda me, _by: me.caller()) -> Any:
    """The program `REQUEST` for any program of an object that participants decide on. `check(me, own, program, arguments, path)` raises if that is none, or these are not
    such arguments as it takes, and gives the program as participants decide on it. `asker` gives who asks, from what is given as `by`."""
    @takes({"program": "the name of a program that participants decide on"},
           {"arguments": "what it takes, by their names", "object": "the path of the object whose program it is, if it is one that this object contains",
            "by": "only of an object that hands a request on: who asked it"})
    def request(me: Any, arguments: dict[str, Any]) -> int:
        _known(arguments, request)
        given, own = arguments.get("arguments", {}), me.content()
        path = me.given_path(arguments["object"]) if "object" in arguments else me.path()
        if path is None or path != me.path() and not path.startswith(me.path() + "/") or not isinstance(given, dict):
            raise ValueError(f"{me.path()!r} contains no {arguments.get('object')!r}" if isinstance(given, dict) else "the arguments are given by their names")
        program = check(me, own, arguments["program"], given, path)
        return ask_for(me, own, program=program, arguments=given, object=path, where=None, by=asker(me, arguments.get("by")))

    return request


def _known(arguments: dict[str, Any], program: Any) -> None:
    if unknown := set(arguments) - set(program.parameters):
        raise ValueError(f"not among {', '.join(program.parameters)}: {', '.join(sorted(unknown))}")


def answer(me: Any, arguments: dict[str, Any]) -> dict[str, Any] | None:
    """The program `CONSENT`: a request is allowed, and done by the object itself, or it is refused; or an option of it is chosen. A request is answered once."""
    kind, given, own = arguments["kind"], arguments["content"], me.content()
    counts(me, own, arguments["participant"])
    if kind == CHOOSE:
        only_these(given, "request", "option")
        _choose(me, own, given, arguments["participant"])
        return None
    only_these(given, "request")
    asked = _request(me, own, given["request"], state := ALLOWED if kind == ALLOW_ONCE else REFUSED)
    if asked["state"] == state:
        return None
    own, done = _answered(me, asked, state, arguments["participant"])
    me.change(own)
    return {"kind": kind, "object": me.path()} | _of_request(asked) | done


def _choose(me: Any, own: dict[str, Any], given: dict[str, Any], participant: Any) -> None:
    chosen = next((one for one in _found(me, own, given["request"]).get("options", ()) if one["optionId"] == given.get("option")), None)
    if chosen is None:
        raise ValueError(f"the request {given['request']} has no option {given.get('option')!r}")
    state = ALLOWED if chosen["kind"].startswith("allow") else REFUSED
    asked = _request(me, own, given["request"], state, options=True)
    if asked["state"] == WAITING:
        me.change(_kept(own, asked["number"], {"state": state, "option": chosen["optionId"], "answered_by": participant, "answered": me.time()}))
    elif asked["option"] != chosen["optionId"]:
        raise ValueError(f"the request {asked['number']} was answered: {asked['option']!r} was chosen")


def asking(where: Callable[[dict[str, Any]], Any]) -> Callable[[Any, dict[str, Any]], int]:
    """The program `ASK`, given what it is about and the `options`. Gives the number of the request."""
    @takes({"command": "what the model asks to do by a tool of its own. A wake itself calls this, and its model cannot", "kind": "of tool", "paths": "a list of those it is about",
            "options": "a list of the answers there are, each `{\"optionId\": text, \"name\": text, \"kind\": text}`"})
    def ask(me: Any, arguments: dict[str, Any]) -> int:
        wake, own = by_a_wake(me), me.content()
        number, about = own["last_request"] + 1, {name: arguments[name] for name in ("command", "kind", "paths")}
        asked = {"number": number, "program": ASK, "arguments": about, "options": arguments["options"], "where": where(own), "by": me.caller(), "wake": wake,
                 "time": me.time(), "state": WAITING}
        me.change(own | {"last_request": number, "requests": [*own["requests"], asked]})
        return number

    return ask


@takes({"state": f"what it is then, such as {UNANSWERED!r} or {CANCELLED!r}. A wake itself calls this, and its model cannot"},
       {"request": "the number of the request that waits no more; all of the wake if not given"})
def ask_no_more(me: Any, arguments: dict[str, Any]) -> None:
    """The program `ASK_NO_MORE`: a `request` of the wake that calls, or all of them, that waits still has another `state` now."""
    wake, own, state = by_a_wake(me), me.content(), arguments["state"]
    if unknown := set(arguments) - set(ask_no_more.parameters):
        raise ValueError(f"a request waits no more by {', '.join(ask_no_more.parameters)}, not {', '.join(sorted(unknown))}")
    for one in own["requests"]:
        if one["state"] == WAITING and one.get("wake") == wake and arguments.get("request") in (None, one["number"]):
            own = _kept(own, one["number"], {"state": state, "answered": me.time()})
    me.change(own)


def _found(me: Any, own: dict[str, Any], number: Any) -> dict[str, Any]:
    asked = next((one for one in own.get("requests", []) if type(number) is int and one["number"] == number), None)
    if asked is None:
        raise ValueError(f"{me.path()!r} has no request {number!r}, or no longer")
    return asked


def _request(me: Any, own: dict[str, Any], number: Any, state: str, *, options: bool = False) -> dict[str, Any]:
    """The request with this number, which waits or has this state already."""
    asked = _found(me, own, number)
    if ("options" in asked) != options:
        raise ValueError(f"one of the options of the request {number} is to be chosen")
    if asked["state"] not in (WAITING, state):
        raise ValueError(f"the request {number} was answered: it is {asked['state']}")
    return asked


def _of_request(asked: dict[str, Any]) -> dict[str, Any]:
    """What others are told of the request that was answered. It is no object, so also what `read` of the object takes to give it."""
    return {"request": asked["number"], "read": {"request": asked["number"]}}


def _answered(me: Any, asked: dict[str, Any], state: str, participant: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Do what was asked for if it is allowed. Gives the content of the object with the answer, and the `result`."""
    if state == ALLOWED:  # what is done for one is written in it if it is not the program with these arguments
        path, program, arguments = asked.get("calls") or [asked.get("object") or me.path(), asked["program"].rpartition("/")[2], asked["arguments"]]
        if "object" in asked:
            me.change(me.content() | {ANSWERING: participant})
        done = {"result": me.call(path, program, arguments, given_from=asked.get("from"))}
    else:
        done = {}
        if (instead := asked.get("refused")) is not None:
            me.call(*instead)
    own = {name: value for name, value in me.content().items() if name != ANSWERING}
    return _kept(own, asked["number"], {"state": state, "answered_by": participant, "answered": me.time()} | done), done


def _kept(own: dict[str, Any], number: int, answer: dict[str, Any]) -> dict[str, Any]:
    requests = [one | answer if one["number"] == number else one for one in own["requests"]]
    over = [one["number"] for one in requests if one["state"] != WAITING][:-ANSWERED]
    return own | {"requests": [one for one in requests if one["number"] not in over]}


def counts(me: Any, own: dict[str, Any], participant: Any) -> None:
    name = participant_name(participant)
    if name not in map(participant_name, own[CONSENTING]):
        raise ValueError(f"the consent of {name} does not count for {me.path()!r}")


def only_these(given: Any, *known: str) -> None:
    if not isinstance(given, dict) or not set(given) <= set(known):
        raise ValueError(f"a consent of this kind has no more than {', '.join(known)}")
