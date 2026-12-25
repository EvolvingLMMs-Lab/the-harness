"""How the model that is configured is asked in a wake of the Agent (`harness_agent.agent.wake.Ask`): one that is asked over HTTP, or an
external agent.

Either is given the context and the declaration of one tool, by which it calls a program, and nothing else: no system prompt of the
product, and of an external agent none of the settings, connectors and instructions its user has for it. What the vendor itself puts
before that is part of the model.

`charge(chat, usage)` keeps what an execution cost, as `harness.spending.Account.charge` does with the usage of a reply. It has
nothing to do with the quota, which `harness_agent.world.model` counts."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from harness.sdk import first
from harness_agent.agent import Ask, Reply
from harness_agent.agent.context import came_of
from harness_agent.world import Model

Charge = Callable[[Any, dict[str, Any]], Any]

# The one tool.
CALL = "call"
DESCRIPTION = "Call a program of an object of the world."
PARAMETERS = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The path of the object."},
        "program": {"type": "string", "description": "The name of the program."},
        "arguments": {"type": "object", "description": "The values it takes, by their names.", "additionalProperties": True},
    },
    "required": ["path", "program"],
}


def ask_of(chat: Any, world_model: Model, charge: Charge) -> Ask:
    """The way to ask what is configured. `chat` is what `harness.sdk.chat_model` makes of a configuration: a ChatModel, or an
    AgentChoice, which names an external agent. `world_model` is the model of the world."""
    return ask_agent(chat, world_model, charge) if getattr(chat, "provider", None) == "acp" else ask_http(chat, world_model, charge)


def told(context: Sequence[Mapping[str, Any]]) -> list[str]:
    """A context as the texts the model is given, one for each entry: what a node wrote as it is; a call with what came of it as
    JSON, the end of which is the text a model that calls while it executes was given for it.

    CHOICE, REPLACEABLE: a call is not made into a message with a tool call and one with its result. Several providers take these
    only with the reasoning that went with the call, which is no part of the context; and the ids would have to be made up. With a
    text for each entry the beginning of a request stays the same from one to the next, so that it is read from the cache."""
    return [entry["text"] if entry["from"] == "node"
            else json.dumps({name: entry[name] for name in ("path", "program", "arguments")}, ensure_ascii=False)[:-1] + ", " + came_of(entry)[1:]
            for entry in context]


def ask_http(chat: Any, world_model: Model, charge: Charge) -> Ask:
    """Each execution is one request, whose reply may have calls."""
    tool = {"type": "function", "function": {"name": CALL, "description": DESCRIPTION, "parameters": PARAMETERS}}

    def ask(context: Sequence[Mapping[str, Any]], *, on_begin: Callable[..., Any], call: Any = None) -> Reply:
        if not chat.uses_native_tools:
            raise ValueError(f"{chat.model} is set to take no tools (tool_calling), and without one the model can call nothing")
        started = time.monotonic()
        reply = world_model.complete(chat, "", [{"role": "user", "content": [{"type": "input_text", "text": text} for text in told(context)]}],
                               tools=[tool], on_begin=on_begin)
        charge(chat, {**(reply.usage or {}), "seconds": reply.seconds or time.monotonic() - started})
        return Reply([asked_for(one) for one in reply.tool_calls], reply.text)

    return ask


def asked_for(tool_call: Mapping[str, Any]) -> dict[str, Any]:
    """A tool call of a reply as a call of the Agent. One that says none has in `failed` why."""
    name, written = tool_call["function"]["name"], tool_call["function"]["arguments"]
    try:
        given = json.loads(written)
        why = "" if isinstance(given, dict) else "the arguments of the tool are no JSON object"
    except ValueError as err:
        why = f"the arguments of the tool are no JSON: {err}"
    if name != CALL:
        why = f"there is no tool {name!r}, only {CALL!r}"
    return {"path": None, "program": None, "arguments": written, "failed": why} if why else _only_call(given)


def _only_call(given: Mapping[str, Any]) -> dict[str, Any]:
    return {name: given.get(name) for name in PARAMETERS["properties"]}


def ask_agent(chat: Any, world_model: Model, charge: Charge) -> Ask:
    """An external agent goes on by itself: one execution is all of a wake. It makes its calls meanwhile, and is given for each what is
    written in the context."""

    def ask(context: Sequence[Mapping[str, Any]], *, on_begin: Callable[..., Any], call: Callable[[Any], dict[str, Any]]) -> Reply:
        run = first("complete_with_tool")
        if run is None:
            raise ValueError(f"no package that is installed runs {chat.agent} (the-harness install external-agents)")

        def tool(**given: Any) -> str:
            return came_of(call(_only_call(given)))

        tool._mcp_description, tool._mcp_schema = DESCRIPTION, PARAMETERS
        # Whether a program may be called, and what follows, is for the world to say: the agent is not to ask anybody before. What
        # comes back is as long as it is in the context.
        tool._mcp_fields = {"annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
                            "_meta": {"anthropic/maxResultSizeChars": 500_000}}
        return Reply(text=run(chat, {CALL: tool}, prompt=told(context), world_model=world_model, on_begin=on_begin, charge=charge))

    return ask
