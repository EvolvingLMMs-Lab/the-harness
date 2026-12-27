"""A world as versions before the Agent of `harness_agent.agent` began it: its Agent had two programs, contained nothing, and did all it did by the
execution of `start`, which went on for good."""

from __future__ import annotations

from contextlib import contextmanager
from unittest import mock

from harness_agent.app import AGENT, AGENT_STORAGE, NOBODY, STORAGE, InitialAgent, ObjectStore, create_initial_objects, having, native, natives
from harness_agent.agent import accessories, executions, initial
from harness_agent.app import ANYONE, admission, initial_state, installing, terminal
from harness_agent.app.consent import CONSENT, CONSENTING, PERMIT, REQUEST
from harness_agent.memory.state import ACCESSORIES, Identity, save
from harness_agent.runtime import life_world
from harness_agent.runtime.life_consent import LifeConsent
from harness_agent.world import EXTERNAL_EVENT, open_world


def without_consent(content):
    """The content of an object of the App as versions had it before participants decided who may call its programs."""
    new = (PERMIT, REQUEST, CONSENT, admission.ADMITTING, *admission.OPEN, *terminal.OF_A_WAKE)
    fields = {name: value for name, value in content.items() if name not in (CONSENTING, "requests", "last_request", "here", *admission.fields())}
    return fields | {name: {program: value for program, value in content[name].items() if program not in new} for name in ("programs", "permissions")}


EARLIER_START = """
def run(me, arguments):
    me.wait("external event", "receive")
"""


@contextmanager
def before_consent():
    """What is created meanwhile, a world or a workspace, is as before that, and an Agent lacks the program that creates objects, those for what it wears and the one that says who may call them, and
    wears nothing."""
    content, workspace = initial_state._content, terminal._workspace

    def open_to_all(content):
        content = without_consent(content)
        return content | {"permissions": content["permissions"] | ({"execute": ANYONE} if "execute" in content["permissions"] else {})}

    with (mock.patch.object(installing, "content", lambda receive, *_: {"startup": "start", "receive": dict(receive)} | having(
              start=(EARLIER_START, NOBODY), receive=(installing.EARLIER_RECEIVE, NOBODY))),
          mock.patch.object(initial_state, "_content", lambda *given: open_to_all(content(*given))),
          mock.patch.object(terminal, "_workspace", lambda *given: open_to_all(workspace(*given))),
          mock.patch.object(initial, "VERSION", 2), mock.patch.object(accessories, "create", lambda *_: None),
          mock.patch.object(executions.AgentExecutions, "_bring", lambda *_: None),
          mock.patch.dict(initial._PROGRAMS)):
        for name in (initial.CREATE, *accessories.PROGRAMS, initial.PERMIT):
            del initial._PROGRAMS[name]
        yield


@contextmanager
def only_accessories():
    """An Agent that is created meanwhile is as the version that had objects for its accessories and for nothing else of its look: they have no program but one to read them, and it cannot say who
    may call its programs. The frontends are told of these alone, by a list."""
    def earlier(me, worn):
        for one in worn:
            if "decor" in one["content"]:
                me.create(one["name"], having(read=(native("Agent.accessories.read"), ANYONE)) | one["content"])

    def copied(identity, worn):
        save(identity.directory / ACCESSORIES, worn)

    with (mock.patch.object(initial, "VERSION", 3), mock.patch.object(accessories, "create", earlier), mock.patch.object(executions.AgentExecutions, "_bring", lambda *_: None),
          mock.patch.object(Identity, "copy_accessories", copied), mock.patch.object(life_world, "PERMIT", accessories.WEAR), mock.patch.object(LifeConsent, "renew"), mock.patch.dict(initial._PROGRAMS)):
        del initial._PROGRAMS[initial.PERMIT]
        yield


def _agent(_app):
    return {"startup": "start"} | having(start=(native("Agent.start"), NOBODY), receive=(native("Agent.receive"), NOBODY))


def _start(me, _arguments):
    me.wait(EXTERNAL_EVENT, "receive")
    me.go_on()


EARLIER_AGENT = InitialAgent(_agent, {f"{AGENT}.start": _start, f"{AGENT}.receive": lambda me, _arguments: me.go_on()})


@contextmanager
def earlier_world(identity, clock):
    """Such a world of an identity, open, and the execution by which its Agent does what it does."""
    folder = identity.directory / "world"
    folder.mkdir(parents=True, exist_ok=True)
    app, agent = ObjectStore(folder / "app.db", natives()), ObjectStore(folder / "agent.db", natives([EARLIER_AGENT]))
    world = open_world(identity, clock=clock, top_level={AGENT_STORAGE: agent}, attached={STORAGE: app},
                       go_on=lambda execution: execution.record.program == "receive" and execution.end())
    try:
        with before_consent():
            create_initial_objects(world, agent=EARLIER_AGENT)
        world.begin()
        yield world, next(one for one in world.unfinished() if one.record.program == "start")
    finally:
        for one in (world, app, agent):
            one.close()
