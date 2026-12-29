"""The App of a world that an earlier version stored, and what it contains, as the present version creates them.

Each object has the programs that one has now, with who may call them, and the fields that go with them. What is in it stays, and so does what participants decided on its `open`
programs, if they could decide on them there; if they could not, that is as it is at first. A component that has more to do does it itself next, by its program `renewed` (`Component`). The objects whose programs were the same in every version are not named here."""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any

from harness_agent.app import installing
from harness_agent.app.chat import CHAT, conversation
from harness_agent.app.consent import PERMIT
from harness_agent.app.initial_state import AGENT, APP, COMPONENTS, component_content
from harness_agent.app.terminal import OPEN_THERE, TERMINAL, workspace
from harness_agent.world import Upgrading, World


def as_now(own: dict[str, Any], fresh: dict[str, Any], decided: Collection[str] = ()) -> dict[str, Any]:
    """The content of an object that an earlier version created with its `own`, as a `fresh` one is now. Of the programs that were `decided` on, who may call them stays."""
    permissions = {name: own["permissions"][name] for name in decided if name in own["permissions"] and name in fresh["programs"]}
    return {name: value for name, value in fresh.items() if name != "startup"} | own | {"programs": fresh["programs"], "permissions": fresh["permissions"] | permissions}


def _decided(own: dict[str, Any], open: Collection[str]) -> Collection[str]:
    return open if PERMIT in own["programs"] else ()


def upgrade(world: World, state: Upgrading, consenting: list[dict[str, str]], is_here: Callable[[dict[str, Any] | None], bool]) -> None:
    """Have the App and its components be as they are now. The consent of the participants `consenting` counts where nobody had one, and that of whoever connected it for a workspace. `is_here` says whether a
    machine is this computer."""
    app, agent = world.resolve(f"/{APP}"), world.resolve(f"/{AGENT}").id
    own = world.content(app)
    state.change(app, as_now(own, installing.content(own["receive"], consenting, agent), _decided(own, installing.OPEN)))
    for component in COMPONENTS:
        obj = world.resolve(f"/{APP}/{component.name}")
        own = world.content(obj)
        state.change(obj, as_now(own, component_content(component, app.id, consenting, agent), _decided(own, component.open)))
        if component.renewed is not None and world.begun():
            state.begins(obj, component.renewed)
        for _, inside in list(world.components(obj)):
            own = world.content(inside)
            if component is CHAT and "messages" in own:  # what is there besides is who asks to come in
                state.change(inside, as_now(own, conversation(own["participant"], obj.id)))
            elif component is TERMINAL:
                own = {"here": is_here(own["place"].get("ssh"))} | own
                state.change(inside, as_now(own, workspace({}, obj.id, agent, [own["creator"]]), _decided(own, OPEN_THERE)))
