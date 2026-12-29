"""The App of a world that an earlier version stored, and what it contains, as the present version creates them.

Each object has the programs that one has now, with who may call them, and the fields that go with them. What is in it stays, and so does what participants decided on its `open`
programs, if they could decide on them there; if they could not, that is as it is at first. A component that has more to do does it itself next, by its program `renewed` (`Component`). The objects whose programs were the same in every version are not named here.

What is in the objects is written as it is now (`written_as_now`), and what a message, a post or a comment has besides words is an attachment that it contains (`attachments`)."""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import Any

from harness_agent.app import attachments, installing
from harness_agent.app.chat import CHAT, conversation
from harness_agent.app.consent import PERMIT
from harness_agent.app.initial_state import AGENT, APP, COMPONENTS, component_content
from harness_agent.app.moments import MOMENTS
from harness_agent.app.terminal import OPEN_THERE, TERMINAL, workspace
from harness_agent.world import Upgrading, World, WorldObject
from harness_agent.world.backends import native_name
from harness_agent.world.blocks import BLOCKS

_MADE_BY = ("sender", "publisher", "commenter", "creator")  # what `by` was called, by the component; in the moments `participant`
Pictures = Callable[[str], "list[dict[str, Any]] | None"]  # of a post by its name, as files of the store of the App; None if that is not known


def _by(own: dict[str, Any], was: Collection[str]) -> dict[str, Any]:
    return {"by" if name in was else name: value for name, value in own.items()}


def written_as_now(own: dict[str, Any]) -> dict[str, Any]:
    """The content of an object that a component created, in the words of now: who made it is `by`, and what it says is in blocks, those for its files with what the store calls
    them. One that is so already stays as it is."""
    kinds = {name.partition(".")[0] for program in (own.get("programs") or {}).values() if (name := native_name(program)) is not None}
    if not kinds:  # no component created it
        return own
    own = _by(own, (*_MADE_BY, "participant") if "moments" in kinds else _MADE_BY)
    if isinstance(own.get("said"), list):  # what is held until it is decided who comes in
        own["said"] = [_by(one, _MADE_BY) | {"content": attachments.as_now(one["content"])} for one in own["said"]]
    if "coming" in own:  # tasks that have not appeared
        own["coming"] = {number: one | {"task": _by(one["task"], _MADE_BY)} for number, one in own["coming"].items()}
    if isinstance(own.get("content"), dict) and "settle" in own["programs"]:  # a message, a post or a comment
        own["content"] = attachments.as_now(own["content"])
    return own


def as_now(own: dict[str, Any], fresh: dict[str, Any], decided: Collection[str] = ()) -> dict[str, Any]:
    """The content of an object that an earlier version created with its `own`, as a `fresh` one is now. Of the programs that were `decided` on, who may call them stays."""
    permissions = {name: own["permissions"][name] for name in decided if name in own["permissions"] and name in fresh["programs"]}
    return {name: value for name, value in fresh.items() if name != "startup"} | own | {"programs": fresh["programs"], "permissions": fresh["permissions"] | permissions}


def _decided(own: dict[str, Any], open: Collection[str]) -> Collection[str]:
    return open if PERMIT in own["programs"] else ()


def upgrade(world: World, state: Upgrading, consenting: list[dict[str, str]], is_here: Callable[[dict[str, Any] | None], bool], pictures: Pictures) -> None:
    """Have the App and its components be as they are now. The consent of the participants `consenting` counts where nobody had one, and that of whoever connected it for a workspace. `is_here` says whether a
    machine is this computer. `pictures` gives those of a post of which a world only knew that there are some."""
    app, agent = world.resolve(f"/{APP}"), world.resolve(f"/{AGENT}").id
    own = world.content(app)
    state.change(app, as_now(own, installing.content(own["receive"], consenting, agent), _decided(own, installing.OPEN)))
    for component in COMPONENTS:
        obj = world.resolve(f"/{APP}/{component.name}")
        own = written_as_now(world.content(obj))
        state.change(obj, as_now(own, component_content(component, app.id, consenting, agent), _decided(own, component.open)))
        if component.renewed is not None and world.begun():
            state.begins(obj, component.renewed)
        for name, inside in list(world.components(obj)):
            was = world.content(inside)
            if component is MOMENTS and BLOCKS not in was["content"] and was["content"].get("media") and (files := pictures(name)) is not None:
                was |= {"content": {part: value for part, value in was["content"].items() if part != "media"} | {"files": files}}
            own = written_as_now(was)
            if component is CHAT and "messages" in own:  # what is there besides is who asks to come in
                own = as_now(own, conversation(own["participant"], obj.id))
            elif component is TERMINAL:
                own = {"here": is_here(own["place"].get("ssh"))} | own
                own = as_now(own, workspace({}, obj.id, agent, [own["by"]]), _decided(own, OPEN_THERE))
            _written(world, state, inside, own)
    for name, connection in list(world.components(app)):
        if name not in {component.name for component in COMPONENTS}:
            _written(world, state, connection, written_as_now(world.content(connection)))


def _written(world: World, state: Upgrading, obj: WorldObject, own: dict[str, Any]) -> None:
    """Have an object of the App be so, with attachments for its files, and what it contains be written as it is now."""
    inside = list(world.components(obj))
    given: list[dict[str, Any]] = []
    if isinstance(own.get("content"), dict) and BLOCKS in own["content"]:
        content, given = attachments.laid_out(own["content"], world.path(obj))
        own = own | {"content": content}
    if own != world.content(obj):
        state.change(obj, own)
    for _, one in inside:
        _written(world, state, one, written_as_now(world.content(one)))
    for one in given:
        state.create(obj, one["name"], attachments.of_the_store(one))
