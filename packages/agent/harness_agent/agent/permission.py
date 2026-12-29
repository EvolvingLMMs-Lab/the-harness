"""Who may call programs of the Agent, or of what it contains, is for the Agent to say, by a program `permit` that such an object has. It says two things, in the content of that object:
- `permissions`, which other objects may call a program, as every object of the world has it;
- `PARTICIPANTS`, for which participants an object that may call it can do so. A participant is no object of the world: what one does comes to the App, which calls the program and says for whom (`for_whom`).

One of whom nothing is said is let, and `*` stands for all of whom nothing is said, those to come among them. The Agent itself may always call its programs."""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Mapping
from typing import Any

from harness_agent.agent.callers import agent_of
from harness_agent.app.component import takes
from harness_agent.app.exchange import A_PARTICIPANT, is_participant, participant_name
from harness_agent.world.backends import ANY, Native
from harness_agent.world.parameters import YES_OR_NO, named, or_null

PERMIT = "permit"
PARTICIPANTS = "participants"  # `{program: {name of a participant, or "*" for all others: true or false}}`
PARTICIPANT = "participant"  # the argument by which whoever calls says for whom


def lets(own: Mapping[str, Any], program: str, participant: dict[str, str]) -> bool:
    """Whether a program may be called for a participant, by the content of the object."""
    who = own.get(PARTICIPANTS, {}).get(program, {})
    return who.get(participant_name(participant), who.get(ANY, True)) is True


def for_whom(program: str) -> Callable[[Native], Native]:
    """A program of this name that can be called for a participant: it is refused if the Agent does not let that one, and is executed without this argument."""
    def said(function: Native) -> Native:
        @functools.wraps(function)
        def asked(me: Any, arguments: dict[str, Any]) -> Any:
            if (by := arguments.get(PARTICIPANT)) is not None:
                if not is_participant(by):
                    raise ValueError(f"{by!r} is no participant")
                if not lets(me.content(), program, by):
                    raise ValueError(f"{me.path()!r} does not let {participant_name(by)} have it do {program!r}")
            return function(me, {name: value for name, value in arguments.items() if name != PARTICIPANT})

        asked.parameters = function.parameters | {PARTICIPANT: {"required": False, "about": "of a call that is made for a participant: who that is", "schema": or_null(A_PARTICIPANT)}}
        return asked

    return said


def permitting(for_participants: Collection[str], programs: Collection[str] | None = None) -> Native:
    """The program `permit` of an object. `programs` are those of which it says which objects may call them, all others of the object if not given, and `for_participants` those that can be called for one."""
    said_of = "a program of yours" if programs is None else " or ".join(map(repr, programs))

    @takes(optional={
        "permissions": (f'`{{{said_of}: {{path of an object, or "*" for all others: true or false}}}}`: whether that object may call it', named(named(YES_OR_NO))),
        PARTICIPANTS: (f'`{{{" or ".join(map(repr, for_participants))}: {{"platform:account" of a participant, or "*" for all others: true or false}}}}`: whether an object that may call it may do so for '
                      "that participant. One of whom nothing is said is let", named(named(YES_OR_NO)))})
    def permit(me: Any, arguments: dict[str, Any]) -> None:
        """Say who else may call the programs here. All that you do not name stays as it is. You yourself may always call them, and nobody else may call this one.

        CHOICE, REPLACEABLE: its name, and that an object is named by its path."""
        if not arguments or (unknown := set(arguments) - set(permit.parameters)):
            raise ValueError(f"what is said is {' or '.join(permit.parameters)}" + (f", not {', '.join(sorted(unknown))}" if arguments else ""))
        own, agent = me.content(), agent_of(me)
        permissions, participants = own["permissions"], own.get(PARTICIPANTS, {})
        for program, who in _said(arguments, "permissions", set(own["programs"]) - {PERMIT} if programs is None else programs).items():
            found = {ANY: ANY} | {path: me.id(at) for path in who if path != ANY and (at := me.given_path(path)) not in (None, "/")}
            if wrong := next((path for path in who if found.get(path) in (None, agent)), None):
                raise ValueError(f"there is no other object {wrong!r}")
            permissions = permissions | {program: permissions[program] | {found[path]: may for path, may in who.items()}}
        for program, who in _said(arguments, PARTICIPANTS, for_participants).items():
            participants = participants | {program: participants.get(program, {}) | who}
        me.change(own | {"permissions": permissions} | ({PARTICIPANTS: participants} if participants else {}))

    return permit


def _said(arguments: dict[str, Any], name: str, programs: Collection[str]) -> dict[str, dict[str, bool]]:
    said = arguments.get(name, {})
    if not isinstance(said, dict) or not all(isinstance(who, dict) and all(type(may) is bool for may in who.values()) for who in said.values()):
        raise ValueError(f"`{name}` are given as `{{program: {{who: true or false}}}}`")
    if wrong := sorted(set(said) - set(programs)):
        raise ValueError(f"that is not to be said of {', '.join(map(repr, wrong))}")
    return said
