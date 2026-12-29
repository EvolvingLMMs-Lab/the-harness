"""What the tests of a `Life` have in place of the model, and how they have the Agent and the person at a frontend do something in its world."""

from __future__ import annotations

import threading
from datetime import datetime

from harness.sdk import SpendingLimit
from harness_agent.agent import Reply
from harness_agent.agent.nodes import WAKE
from harness_agent.app import exchanged
from harness_agent.app.consent import ALLOW
from harness_agent.runtime.life_calendar import CALENDAR
from harness_agent.runtime.who import PERSON
from harness_agent.world import Call, Refused
from harness_agent.world.programs import From, allows


class StandIn:
    """In place of the model of a life. It is asked as one is: `answer(context, call, stopped)` gives the reply, which is nothing if the test says
    nothing else. `asked` has every context it was given."""

    def __init__(self, life):
        self.life, self.asked = life, []
        self.answer = lambda context, call, stopped: Reply()
        self.usage = {"cost_usd": 0.01}  # what each execution says that it used

    def __call__(self, context, *, on_begin, call):
        stopped = threading.Event()
        model = self.life.world_model
        execution = model.begin(None, on_stop=stopped.set)
        if execution is None:
            raise SpendingLimit()
        on_begin(execution)
        call.asked()
        self.asked.append(context)
        try:
            return self.answer(context, call, stopped)
        finally:
            model.report(execution, self.usage, finished=True)

    def texts(self, records=True):
        """What the nodes wrote for each wake whose first context this was, as one text; or without the records, which have what was there earlier."""
        return ["\n".join(entry["text"] for entry in context if "text" in entry and (records or not entry["text"].startswith("The memory contains "))) for context in self.asked if all(entry["from"] == "node" for entry in context)]


def asked(path, program, **arguments):
    """A call as a model asks for it."""
    return {"path": path, "program": program, "arguments": arguments}


def allow(life, path="/App/terminal", program="execute", participant=PERSON):
    """A participant, the person at a frontend if none is given, lets the Agent call a program from now on."""
    occurred = life._world_event(exchanged(path.split("/")[2], ALLOW, participant=participant, object=path, content={"program": program}))
    assert occurred.entered, occurred.reason


def as_agent(life, path, program, /, **arguments):
    """Have the Agent call a program, as it does in a wake. Gives the result and raises why it failed."""
    with life._world_lock:
        world = life.world
        agent, obj = world.resolve("/Agent"), world.resolve(path)
        if not allows(world._permissions(obj), agent, obj, program):
            raise Refused(f"{path!r} does not let '/Agent' call {program!r}")
        with world._executing() as tree:
            result = tree.execute(Call(0, agent, "/Agent", WAKE), obj, program, arguments, From(world.location(agent)))
        world._send_out()
        world._arrive()
        life._world_changed()
        return result


def not_by_the_agent(records):
    """The executions but those the Agent called, as a wake has what is there read, with all that these called."""
    left_out, found = set(), []
    for one in records:
        if isinstance(one.cause, Call) and (one.cause.path == "/Agent" or one.cause.number in left_out):
            left_out.add(one.number)
        else:
            found.append(one)
    return found


def given(record):
    """The arguments of an execution, to compare what is done for one object and for another. Of a signal, which has the id of its object and a strength of its own, only that it arrived."""
    return [one["event"] for one in record.arguments["events"]] if "events" in record.arguments else record.arguments


def opened(life):
    """A life that is not started has no world until this."""
    if life.world is None:
        life._open_world()
    return life


def _done(life, program, by, entry=None, **given):
    opened(life)
    if by == "agent":
        return as_agent(life, CALENDAR, program, **given, **({} if entry is None else {"entry": entry}))
    participant = PERSON if by == "owner" else {"platform": "harness", "account": by}
    event = exchanged("calendar", program, participant=participant, content=given, object=entry)
    occurred = life.world_event(event, wait=20) if life.alive else life._world_event(event)
    assert occurred.entered, occurred.reason
    return life.world_happened(occurred)["object"]


def add(life, text, time, *, until=None, by="owner", **more):
    """Create an entry; gives its row."""
    at = time.timestamp() if isinstance(time, datetime) else time
    if until is not None:
        more["lasts"] = (until.timestamp() if isinstance(until, datetime) else until) - at
    return life.calendar.find(_done(life, "create", by, text=text, time=at, **more))


def change(life, entry, *, by="owner", **given):
    _done(life, "change", by, entry, **given)
    return life.calendar.find(entry)


def remove(life, entry, *, by="owner"):
    _done(life, "remove", by, entry)
