"""The two objects a world begins with, the App and the Agent, and the components of the App."""

from __future__ import annotations

import functools
from collections.abc import Iterable
from typing import Any

from harness_agent.app import attachments
from harness_agent.app.browser import BROWSER
from harness_agent.app.chat import CHAT
from harness_agent.app.component import NOBODY, Component, InitialAgent, having
from harness_agent.app.consent import CONSENTS, DECIDED, PERMIT, RENEWED, consented, for_the_agent, permitting, receive_consent, renew
from harness_agent.app.terminal import TERMINAL
from harness_agent.app.group_chat import GROUP_CHAT
from harness_agent.app.moments import MOMENTS
from harness_agent.app.participants import reading, receiving
from harness_agent.app.calendar import CALENDAR
from harness_agent.app.showcase import SHOWCASE
from harness_agent.app.tasks import TASKS
from harness_agent.world.backends import Native, NoSuchObject
from harness_agent.world.objects import World

APP = "App"
AGENT = InitialAgent.name
STORAGE = "app"  # what the storage of the components is attached to a world as
AGENT_STORAGE = "agent"  # the storage of the top level that holds an `InitialAgent`

READS = ("read", "read_one")  # the last part of the name of a function that is the program `read` of an object

# The components of the App, in the order they are created. One is added by its file and a line here.
COMPONENTS: tuple[Component, ...] = (
    CHAT,
    BROWSER,
    TERMINAL,
    GROUP_CHAT,
    MOMENTS,
    CALENDAR,
    SHOWCASE,
    TASKS,
)

_START = """
def run(me, arguments):
    me.wait("external event", "receive")
"""
_RECEIVE = """
def run(me, arguments):
    value = arguments["value"]
    receive = me.content()["receive"]
    component = value["component"]
    if component not in receive:
        raise ValueError(f"the App has no component {component!r}")
    happened = me.call(component, receive[component], value)
    if happened is not None:
        return happened | {"component": component}
"""


def natives(components: Iterable[Component | InitialAgent] = COMPONENTS, files: attachments.Files | None = None) -> dict[str, Native]:
    """The functions behind the native programs of the components, or of the Agent, by name, for `ObjectStore`. `files` is the store of the App for the files of its
    messages (`attachments`)."""
    found: dict[str, Native] = attachments.natives(files or attachments.NoFiles())
    for component in components:
        for name, function in component.natives.items():
            if not name.startswith(component.name + "."):
                raise ValueError(f"the native program {name!r} is one of {component.name!r}, but is not named so")
            if isinstance(component, Component) and name.rpartition(".")[2] in READS:
                function = reading(function, name in component.brought_in)
            found[name] = function
        if isinstance(component, Component):
            receive = f"{component.name}.{component.receive}"
            if component.open:
                found[f"{component.name}.{PERMIT}"] = permitting(component.open)
                found[receive] = _receiving(component)
            if receive in found:  # it can be source in the content
                found[receive] = receiving(found[receive])
    return found


def _receiving(component: Component) -> Native:
    """What a component does with an external event: with a consent the same as every other, and with others what it does itself."""
    own = component.natives[f"{component.name}.{component.receive}"]

    @functools.wraps(own)
    def receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
        if value["kind"] in CONSENTS:
            return receive_consent(me, value)
        if value["kind"] not in (RENEWED, DECIDED):
            return own(me, value)
        content = value["content"]
        if value["participant"] is not None:
            raise ValueError(f"no participant brings about what is {value['kind']!r}")
        if value["kind"] == DECIDED:
            return receive_consent(me, value)
        if renew(me, _content(component, me.id(".."), content["consenting"], me.id(f"/{AGENT}")), component.open) and component.renewed is not None:
            component.renewed(me, content)
        return {"kind": RENEWED, "object": me.path()} if content.get("told") else None

    return receive


def _content(component: Component, app: str, consenting: Iterable[dict[str, str]], agent: str | None = None) -> dict[str, Any]:
    """`agent` is the id of the Agent, None as long as there is none."""
    content = component.content(app)
    if agent is not None:
        content |= {"permissions": content["permissions"] | dict.fromkeys(component.at_first, for_the_agent(app, agent))}
    return consented(content, component.name, app, consenting) if component.open else content


def create_initial_objects(world: World, components: Iterable[Component] = COMPONENTS,
                           agent: InitialAgent | None = None, consenting: Iterable[dict[str, str]] = ()) -> None:
    """Give a world that has not begun its initial objects: the App, at which external events enter, with its
    components, and the Agent. An `ObjectStore` with the `natives` of the components is attached to the world as
    `STORAGE`. With an `agent` a second one, with `natives([agent])`, is given to the world as `AGENT_STORAGE` in
    `top_level`, and holds the Agent and what is created in it; without, the Agent is an object with no content.
    The consent of the participants `consenting` counts for the components at first (`consent`).
    A world is opened with the same storages every time. In a world that has these objects already this does nothing."""
    if world.begun() or _has_app(world):
        return
    components, consenting = tuple(components), list(consenting)
    with world.initial_state() as state:
        app = state.create(None, APP, _app_content(components))
        state.attach(app, STORAGE)
        state.external_events_enter_at(app)
        created = [(component, state.create(app, component.name, _content(component, app.id, consenting))) for component in components]
        if agent is None:
            its = state.create(None, AGENT)
        else:
            its = state.create(None, AGENT, agent.content(app.id), stored_in=AGENT_STORAGE)
        for component, obj in created:
            if component.at_first:  # these name the Agent, which there is only now
                state.change(obj, _content(component, app.id, consenting, its.id))


def _app_content(components: tuple[Component, ...]) -> dict[str, Any]:
    return {"startup": "start", "receive": {component.name: component.receive for component in components},
            **having(start=(_START, NOBODY), receive=(_RECEIVE, NOBODY))}


def _has_app(world: World) -> bool:
    try:
        return world.resolve(f"/{APP}").backend == ""  # and is not a file of that name
    except NoSuchObject:
        return False
