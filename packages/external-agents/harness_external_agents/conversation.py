"""One prompt to an external agent over ACP, for the model of a world: `complete_acp_with_tool`. The agent is as its user has it, with its own tools,
settings, instructions and mode; what is given (`tool_bridge.HostToolServer`) is there besides.

Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import ExitStack, suppress
import json
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import threading
import time
from types import SimpleNamespace
from typing import Any

from harness.sdk import Preempted, SpendingLimit

from .acp import CLOSE_SECONDS, TERMINAL_EXIT, TERMINAL_OUTPUT, AcpError, Connection, PermissionRequest, is_acp_host_bridge_tool
from .acp_runtime import configure_session
from .adapters import Adapter, adapter_of
from .content import Takes, folder_of_one, for_prompt, only_reads, takes
from .session import ANSWER_SECONDS
from .tool_bridge import HostToolServer


LOG = logging.getLogger(__name__)
# While a prompt goes on without the agent telling its cost, what it used is estimated this often.
REPORT_SECONDS = 5.0
# Seconds for an agent to say that a prompt it was told to cancel is over. Then its process is ended.
CANCEL_SECONDS = 8.0
# Tokens of one result that the agent hands to its model whole. What a call returns is cut before it gets there, to
# `tool_bridge.MAX_RESULT_CHARS`; no character is more tokens than this counts.
RESULT_TOKENS = 480_000
# Updates that tell how the session is set up. An agent can send them at any time, and they do not say that its model has begun.
OF_THE_SESSION = ("available_commands_update", "current_mode_update", "config_option_update", "session_info_update")


def _begin_execution(world_model: Any, chat: Any, agent: str, model: str | None) -> Any:
    """Have the agent's world let one prompt to `agent` begin (None outside such a world). SpendingLimit when not."""
    if world_model is None:
        return None
    execution = world_model.begin(SimpleNamespace(agent=agent, model=model, prices=getattr(chat, "prices", None)))
    if execution is None:
        raise SpendingLimit()
    return execution


def _prompt_tokens(answer: dict | None) -> dict[str, int]:
    """The tokens an agent says a prompt used, as a model's usage has them. What it does not say of the cache is not there."""
    usage = (answer or {}).get("usage") or {}
    new, read, written = (int(usage.get(key) or 0) for key in ("inputTokens", "cachedReadTokens", "cachedWriteTokens"))
    cache = {name: value for name, key, value in (("cached_tokens", "cachedReadTokens", read), ("cache_write_tokens", "cachedWriteTokens", written)) if usage.get(key) is not None}
    return {"input_tokens": new + read + written, **cache, "output_tokens": int(usage.get("outputTokens") or 0)}


def _text_of(tool: dict[str, Any]) -> str:
    """What a tool call gave, as text."""
    said = [str(inner.get("text") or "") for one in tool.get("content") or () if isinstance(one, dict) and one.get("type") == "content"
            and isinstance(inner := one.get("content"), dict) and inner.get("type") == "text"]
    raw = tool.get("rawOutput")
    return "\n".join(said) or "".join(tool.get(TERMINAL_OUTPUT, ())) or (raw if isinstance(raw, str) else "" if raw is None else json.dumps(raw, ensure_ascii=False))


def _told(tool: dict[str, Any]) -> dict[str, Any]:
    """What is known of a tool call of the agent, for whoever asked it: `id`, `title`, `kind`, the `paths` it is about, `input`, and of one that is over
    the `output`, or in `failed` why it did not succeed. Of a command that was executed to its end there is the `exit_code`, if the agent says it, and always the `output`. If it says what
    it changed in files (a content of the type `diff`, agentclientprotocol.com/protocol/tool-calls), `changes` are these: of each the `path`, and the text `before`, None if there was none, and `after`.
    That can be only a piece of the file."""
    paths = [one.get("path") for one in (*(tool.get("locations") or ()), *(tool.get("content") or ())) if isinstance(one, dict)]
    told = {"id": tool.get("toolCallId"), "title": str(tool.get("title") or tool.get("name") or tool.get("kind") or "tool"), "kind": str(tool.get("kind") or "other"),
            "paths": list(dict.fromkeys(path for path in paths if isinstance(path, str) and path)), "input": tool.get("rawInput")}
    ended = {"exit_code": tool[TERMINAL_EXIT], "output": _text_of(tool)} if TERMINAL_EXIT in tool else {}
    if tool.get("status") == "completed":
        changes = [{"path": one["path"], "before": one.get("oldText"), "after": one["newText"]} for one in tool.get("content") or () if isinstance(one, dict) and one.get("type") == "diff"
                   and isinstance(one.get("path"), str) and isinstance(one.get("newText"), str) and isinstance(one.get("oldText"), (str, type(None)))]
        return told | {"output": _text_of(tool)} | ended | ({"changes": changes} if changes else {})
    return told | ({"failed": _text_of(tool) or "it failed"} | ended if tool.get("status") == "failed" else {})


class _Handler:
    """What the agent sends in its session goes into a queue; a permission it asks for is asked of `permit` in a thread of its own. What only reads the contents that were
    put into `files` for this execution may, once, and nobody is asked: they are what the agent was given. `refused` is whether it was told of anything that it may not."""

    def __init__(self, adapter: Adapter, permit: Callable[..., str | None] | None, files: Path) -> None:
        self.updates: Queue = Queue()
        self.refused = False
        self._adapter, self._permit, self._files = adapter, permit, files

    def on_update(self, update: dict, tool: dict | None) -> None:
        self.updates.put((update, tool))

    def on_lost(self, _reason: str) -> None:
        """The prompt, or what else was asked, ends with the reason."""

    def on_permission(self, request: PermissionRequest) -> None:
        once = request.of_kind("allow_once")
        if once is not None and (is_acp_host_bridge_tool(request.tool) or only_reads(request.tool, self._files)):
            request.answer(once)  # whether a program may be called is for the world to say
        else:
            threading.Thread(target=self._ask, args=(request,), name="acp-permission", daemon=True).start()

    def _ask(self, request: PermissionRequest) -> None:
        try:
            chosen = None if self._permit is None else self._permit(_told(request.tool), request.options, ANSWER_SECONDS)
            if chosen is None:
                chosen = self._adapter.refusal(request.options)
        except Exception as error:
            LOG.info("a permission is not given: %s", error)
            chosen = None
        self.refused |= not any(one["optionId"] == chosen and one["kind"].startswith("allow") for one in request.options)
        with suppress(OSError, RuntimeError):
            request.answer(chosen)


def complete_acp_with_tool(
    chat: Any,
    tools: dict[str, Callable[..., str]],
    launch: Callable[[], tuple[list[str], dict[str, str], str | None]],
    *,
    prompt: Sequence[Any] | Callable[[Takes], Sequence[dict[str, Any]]],
    cwd: str | os.PathLike[str],
    world_model: Any,
    on_begin: Callable[[Any], Any],
    charge: Callable[[Any, dict], Any] | None = None,
    on_tool: Callable[[dict[str, Any]], Any] | None = None,
    permit: Callable[..., str | None] | None = None,
    on_other: Callable[[str], Any] | None = None,
    on_asked: Callable[[], Any] = lambda: None,
    on_refused: Callable[[], Any] = lambda: None,
    on_answer: Callable[[], Any] = lambda: None,
) -> str:
    """One prompt, in a process and a session of its own, to an agent that has `tools` besides its own and uses them while it executes. Gives what
    it says.

    `chat` names it (`agent`, `model`, `reasoning_effort`; an AgentChoice). It works in the folder `cwd`, and is told `prompt`, and
    nothing else of the product: texts, or a function that gives the content blocks for what the agent takes (`content.Takes`), once that is known.

    It is one execution of the model of a world: SpendingLimit when that may not begin, or the quota runs out meanwhile,
    Preempted when it is stopped, each once the agent has said that it is over. `on_begin(execution)` is called before anything that
    takes long: only then `launch()` gives the command, the environment and the way to sign in, and the process starts.
    `charge(chat, usage)` is given what it used, once, if the agent was asked. There is no limit of time. When this returns or raises, the process
    has ended with all that it started.

    `on_tool(told)` is given each of its own tools that it says is over, as it says so (`_told`). `permit(told, options, seconds)` is asked, in a thread of
    its own, when it asks for a permission: it gives the id of the option that is chosen, or None if nobody answered in so many seconds. That
    one thing is then refused, by the option with which the agent goes on if it gives one. If it raises, or when the prompt is stopped, the agent is told that the
    request is cancelled. An agent can end the prompt because of something it may not do. That is an end like any other, with what it said until then.

    `on_other(type)` is called for each content it gives that is no text. Contents that it can only open as files are in a folder that is removed when the process has ended.

    `on_asked()` is called just before the agent is given the prompt, and `on_answer()` when it does anything for the first time then. `on_refused()` is called if it answers the
    prompt with an error before that, and was not told to stop: its model did not begin.

    An AcpError says in `limited` that a limit of the account is reached."""
    agent, model = str(chat.agent), chat.model if chat.model and chat.model != "default" else None
    adapter = adapter_of(agent)
    execution = _begin_execution(world_model, chat, agent, chat.model)
    used: dict[str, Any] = {"cost_usd": 0.0}
    context: dict[str, int] = {}  # how many tokens its context has and can have, as it said last
    asked = heard = False
    began = time.monotonic()

    def go_on(report: bool = False) -> None:
        """Raise if it is to stop."""
        if report:
            world_model.report(execution, {**used, **context, "seconds": time.monotonic() - began})
        if execution.stopped:
            raise SpendingLimit() if execution.stopped in ("quota", "paused") else Preempted()

    try:
        on_begin(execution)
        with ExitStack() as after:
            files = after.enter_context(folder_of_one())  # and so it is removed last, when the process has ended
            go_on()
            argv, environment, auth_method = launch()
            handler = _Handler(adapter, permit, files)
            connection = Connection(argv, cwd, handler, adapter.with_whole_results(environment, RESULT_TOKENS))
            after.callback(connection.close, seconds=CLOSE_SECONDS)
            connection.start(auth_method)
            go_on()
            server = HostToolServer(tools)
            after.callback(server.close)
            can_have = (connection.capabilities.get("sessionCapabilities") or {}).get("additionalDirectories") is not None
            opening = connection.open({"cwd": str(cwd), **({"additionalDirectories": [str(files)]} if can_have else {}), "mcpServers": [server.mcp_server_spec(timeout=0)],
                                       "_meta": adapter.session_meta(tools, kept=False)})
            while not opening.done():
                go_on()
                time.sleep(0.02)
            session = opening.result()
            connection.session_is(str(session["sessionId"]))
            configure_session(connection.peer, connection.session_id, session, agent=agent, model=model,
                              effort=chat.reasoning_effort if chat.reasoning_effort != "default" else None,
                              model_options=getattr(chat, "model_options", None))
            go_on()
            content = for_prompt(prompt, takes(connection.capabilities, adapter.blobs(connection.info), files, lambda: server.protocol))
            go_on()
            on_asked()
            answering = connection.prompt(content)
            asked, used, reported, cancelled, chunks = True, {}, time.monotonic(), None, []
            while not answering.done() or not handler.updates.empty():
                now = time.monotonic()
                if report := now - reported >= REPORT_SECONDS:
                    reported = now
                try:
                    go_on(report)
                except (SpendingLimit, Preempted):
                    if cancelled is None:
                        cancelled = now
                        connection.cancel()
                    elif now - cancelled >= CANCEL_SECONDS:
                        connection.close()  # at once: it answers nothing
                        raise
                try:
                    update, tool = handler.updates.get(timeout=0.05)
                except Empty:
                    continue
                if not heard and update.get("sessionUpdate") not in OF_THE_SESSION:
                    heard = True
                    on_answer()
                if tool is not None and on_tool is not None and not is_acp_host_bridge_tool(tool):
                    on_tool(_told(tool))
                if update.get("sessionUpdate") == "agent_message_chunk":
                    given = update.get("content") or {}
                    chunks.append(str(given.get("text") or ""))
                    if on_other is not None and given.get("type") not in (None, "text"):
                        on_other(str(given["type"]))
                if update.get("sessionUpdate") == "usage_update" and update.get("used"):
                    context = {name: int(update[key]) for name, key in (("context_tokens", "used"), ("context_window", "size")) if update.get(key)}
                    reported = 0.0
                amount = update.get("cost") or {}
                if update.get("sessionUpdate") == "usage_update" and amount.get("currency") == "USD" and amount.get("amount"):
                    used["cost_usd"], reported = float(amount["amount"]), 0.0
            try:
                answer = answering.result()
            except AcpError:
                if not heard and cancelled is None:
                    on_refused()
                if not used:  # a provider that refuses uses nothing
                    asked, used = False, {"cost_usd": 0.0}
                raise
            used.update(_prompt_tokens(answer))
            go_on()
            if answer.get("stopReason") == "cancelled" and not handler.refused:
                raise RuntimeError(f"{agent} cancelled the prompt itself")
            return "".join(chunks).strip()
    finally:
        used["seconds"] = time.monotonic() - began
        world_model.report(execution, {**used, **context}, finished=True)
        if asked and charge is not None:
            charge(chat, used)
