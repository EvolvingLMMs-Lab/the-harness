"""How the model that is configured is asked in a wake of the Agent (`harness_agent.agent.wake.Ask`): one that is asked over HTTP, or an
external agent.

Either is given the context and the declaration of one tool, by which it calls a program, and nothing else: no system prompt of the
product. An external agent is as its user has it, with its own tools, settings and instructions, and works in the work directory; what it does with
these is taken into the world by `own_tools`. What the vendor itself puts before that is part of the model.

A context is content blocks (`harness_agent.world.blocks`). What a model takes of them is known before it is given any (`fitting.Takes`): an external agent says it when it
starts, and of a model that is asked over HTTP it is what is recorded of it (`over_http`). What is not known counts as not taken.

`charge(chat, usage)` keeps what an execution cost, as `harness.spending.Account.charge` does with the usage of a reply. It has
nothing to do with the quota, which `harness_agent.world.model` counts."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from harness.sdk import first
from harness_agent.world import blocks
from harness_agent.agent import Ask, Reply
from harness_agent.agent.context import blocks_of
from harness_agent.agent.executions import Calling
from harness_agent.agent.fitting import INLINE, Takes
from harness_agent.runtime.own_tools import OwnTools
from harness_agent.world import Model, Refused

Charge = Callable[[Any, dict[str, Any]], Any]

LOOK = 0.05  # seconds from one look to the next whether it is the turn of a wake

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


class AtOnce:
    """How many external agents execute in a world at the same time: at most as many as `limit()` says. The others wait for their turn, in the order they came, whatever
    caused them.

    CHOICE, REPLACEABLE: that there is a limit, for each of them is a process of its own, and that a model asked over HTTP has none."""

    def __init__(self, limit: Callable[[], int]) -> None:
        self._limit, self._lock = limit, threading.Lock()
        self._going, self._ahead = 0, deque[object]()

    @contextmanager
    def one(self, call: Calling, check: Callable[[], Any]) -> Iterator[None]:
        """One of them, once it is its turn. If it had to wait for that `check()` can raise then for it not to execute. Raises if its wake is to stop before."""
        me = object()
        with self._lock:
            self._ahead.append(me)
        began = False

        def ready() -> bool:
            nonlocal began
            with self._lock:
                if not began and self._ahead[0] is me and self._going < max(1, self._limit()):
                    self._ahead.popleft()
                    self._going, began = self._going + 1, True
                return began

        try:
            if not ready():
                call.waits()
                while not ready():
                    if why := call.to_stop():
                        raise Refused(f"the wake is to stop: {why}")
                    time.sleep(LOOK)
                check()
            yield
        finally:
            with self._lock:
                if began:
                    self._going -= 1
                else:
                    self._ahead.remove(me)


def ask_of(chat: Any, world_model: Model, charge: Charge, *, folder: Path | str, at_once: AtOnce, check: Callable[[], Any] = lambda: None) -> Ask:
    """The way to ask what is configured. `chat` is what `harness.sdk.chat_model` makes of a configuration: a ChatModel, or an
    AgentChoice, which names an external agent. `world_model` is the model of the world. An external agent works in the `folder`, the work directory, is one of
    so many `at_once`, and if it had to wait for that `check()` is called before it begins, which can raise."""
    return ask_agent(chat, world_model, charge, folder, at_once, check) if getattr(chat, "provider", None) == "acp" else ask_http(chat, world_model, charge)


def told(context: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A context as the content blocks the model is given: what a node wrote as it is; a call with what came of it as
    JSON, the end of which is the text a model that calls while it executes was given for it, and then the contents that it returned.

    CHOICE, REPLACEABLE: a call is not made into a message with a tool call and one with its result. Several providers take these
    only with the reasoning that went with the call, which is no part of the context; and the ids would have to be made up. With a
    text for each entry the beginning of a request stays the same from one to the next, so that it is read from the cache."""
    found = []
    for entry in context:
        said = blocks_of(entry)
        if entry["from"] == "call":
            asked = json.dumps({name: entry[name] for name in ("path", "program", "arguments")}, ensure_ascii=False)
            if "result" in entry or "failed" in entry:
                said = [blocks.text(f"{asked[:-1]}, {said[0]['text'][1:]}"), *said[1:]]
            else:
                said = [blocks.text(asked), *said]
        found += said
    return found


# The pictures that all providers take whose documentation was read (OpenAI, Anthropic, Google), and how much OpenAI takes of all files of a request.
PICTURES = ("image/png", "image/jpeg", "image/webp", "image/gif")
FILES = 50_000_000


def over_http(chat: Any) -> Takes:
    """What a model that is asked over HTTP takes. A picture if the model list says that it reads images; a PDF if it does and is asked at OpenAI itself, whose interface has
    files. For audio and video nothing is recorded of any model."""
    def takes(block: dict[str, Any]) -> bool:
        if block["type"] == "image":
            return chat.images is True and block["mimeType"] in PICTURES and len(block["data"]) <= INLINE
        return blocks.encoded(block) is not None and chat.images is True and chat.takes_files and blocks.mime_type_of(block) == "application/pdf" and len(
            blocks.encoded(block)) <= FILES

    return Takes(takes)


def _part(block: dict[str, Any]) -> dict[str, Any]:
    """A block that `over_http` lets through, as a part of a message."""
    if block["type"] == "text":
        return {"type": "input_text", "text": block["text"]}
    where = f"data:{blocks.mime_type_of(block)};base64,{blocks.encoded(block)}"
    return {"type": "input_image", "image_url": where} if block["type"] == "image" else {
        "type": "input_file", "filename": blocks.name_of(block), "file_data": where}


def ask_http(chat: Any, world_model: Model, charge: Charge) -> Ask:
    """Each execution is one request, whose reply may have calls."""
    tool = {"type": "function", "function": {"name": CALL, "description": DESCRIPTION, "parameters": PARAMETERS}}

    def ask(context: Sequence[Mapping[str, Any]], *, on_begin: Callable[..., Any], call: Calling) -> Reply:
        if not chat.uses_native_tools:
            raise ValueError(f"{chat.model} is set to take no tools (tool_calling), and without one the model can call nothing")
        started = time.monotonic()
        # Asked for once the execution has begun: a program can have to read a document first.
        reply = world_model.complete(chat, "", lambda: [{"role": "user", "content": [_part(block) for block in told(context.for_model(over_http(chat)))]}],
                                     tools=[tool], on_begin=on_begin, on_asked=call.asked, on_refused=call.refused)
        charge(chat, {**(reply.usage or {}), "seconds": reply.seconds or time.monotonic() - started})
        return Reply([asked_for(one) for one in reply.tool_calls], reply.text, other=bool(reply.other))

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


def ask_agent(chat: Any, world_model: Model, charge: Charge, folder: Path | str, at_once: AtOnce, check: Callable[[], Any]) -> Ask:
    """An external agent goes on by itself: one execution is all of a wake. It makes its calls meanwhile, and is given for each what is
    written in the context."""

    def ask(context: Sequence[Mapping[str, Any]], *, on_begin: Callable[..., Any], call: Calling) -> Reply:
        run = first("complete_with_tool")
        if run is None:
            raise ValueError(f"no package that is installed runs {chat.agent} (the-harness install external-agents)")

        def tool(**given: Any) -> Any:
            content = blocks_of(call(_only_call(given)))
            return content[0]["text"] if [one["type"] for one in content] == ["text"] else {"_mcp_content": content}

        said: list[str] = []  # of what it gives besides text, what each is

        def prompt(takes: Any) -> list[dict[str, Any]]:
            return told(context.for_model(takes, takes.results))

        tool._mcp_description, tool._mcp_schema = DESCRIPTION, PARAMETERS
        # Whether a program may be called, and what follows, is for the world to say: the agent is not to ask anybody before. What
        # comes back is as long as it is in the context.
        tool._mcp_fields = {"annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
                            "_meta": {"anthropic/maxResultSizeChars": 500_000}}
        with at_once.one(call, check):
            own = OwnTools(call, Path(folder))
            text = run(chat, {CALL: tool}, prompt=prompt, cwd=str(folder), world_model=world_model, on_begin=on_begin, charge=charge,
                       on_tool=own.did, permit=own.permit, on_other=said.append, on_asked=call.asked, on_refused=call.refused, on_answer=call.answers)
        return Reply(text=text, other=bool(said))

    return ask
