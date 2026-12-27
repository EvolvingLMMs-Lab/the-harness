"""One prompt to an external agent over ACP, for the model of a world: `complete_acp_with_tool`. The agent is as its user has it, with its own tools,
settings, instructions and mode; what is given (`tool_bridge.HostToolServer`) is there besides.

Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
import functools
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

from .acp import CLOSE_SECONDS, TERMINAL_EXIT, TERMINAL_OUTPUT, TERMINAL_WHOLE, AcpError, Connection, PermissionRequest, is_acp_host_bridge_tool, refusal
from .acp_runtime import apply_claude_model_env, configure_session, is_claude_agent
from .codex_config import is_codex_agent, parse_codex_config_env
from .content import Takes, folder_of_one, for_prompt, only_reads, takes
from .session import ANSWER_SECONDS
from .tool_bridge import HostToolServer, session_meta


LOG = logging.getLogger(__name__)
# While a prompt goes on without the agent telling its cost, what it used is estimated this often.
REPORT_SECONDS = 5.0
# Seconds for an agent to say that a prompt it was told to cancel is over. Then its process is ended.
CANCEL_SECONDS = 8.0
# Seconds for an agent to open a session (`session/new`) before its process is ended.
OPEN_SECONDS = 90.0
# Seconds of complete silence during a prompt (no forward-progress ACP updates, no host tool call or permission wait
# in flight) before cancelling; `TOOL_IDLE_SECONDS` applies while an own tool call of the agent is in progress, and
# `HOST_BUSY_SECONDS` bounds an in-flight host tool call or permission wait (longer than max `terminal.execute` 600s).
IDLE_SECONDS = 600.0
TOOL_IDLE_SECONDS = 1800.0
HOST_BUSY_SECONDS = 1800.0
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
    """The tokens an agent says a prompt used, as a model's usage has them."""
    usage = (answer or {}).get("usage") or {}
    new, read, written = (int(usage.get(key) or 0) for key in ("inputTokens", "cachedReadTokens", "cachedWriteTokens"))
    return {"input_tokens": new + read + written, "cached_tokens": read, "cache_write_tokens": written,
            "output_tokens": int(usage.get("outputTokens") or 0)}


def _whole_results(agent: str, environment: dict[str, str] | None) -> dict[str, str] | None:
    """The environment with which the agent hands to its model all that a call returns."""
    environment = dict(os.environ if environment is None else environment)
    if is_claude_agent(agent):
        environment["MAX_MCP_OUTPUT_TOKENS"] = str(RESULT_TOKENS)
    elif is_codex_agent(agent):
        environment["CODEX_CONFIG"] = json.dumps(parse_codex_config_env(environment) | {"tool_output_token_limit": RESULT_TOKENS}, ensure_ascii=False)
    return environment


def _text_of(tool: dict[str, Any]) -> str:
    """What a tool call gave, as text."""
    said = [str(inner.get("text") or "") for one in tool.get("content") or () if isinstance(one, dict) and one.get("type") == "content"
            and isinstance(inner := one.get("content"), dict) and inner.get("type") == "text"]
    raw = tool.get("rawOutput")
    return "\n".join(said) or "".join(tool.get(TERMINAL_OUTPUT, ())) or (raw if isinstance(raw, str) else "" if raw is None else json.dumps(raw, ensure_ascii=False))


def _told(tool: dict[str, Any]) -> dict[str, Any]:
    """What is known of a tool call of the agent, for whoever asked it: `id`, `title`, `kind`, the `paths` it is about, `input`, and of one that is over
    the `output`, or in `failed` why it did not succeed. Of a command that was executed to its end there is the `exit_code`, if the agent says it, and always the `output`."""
    paths = [one.get("path") for one in (*(tool.get("locations") or ()), *(tool.get("content") or ())) if isinstance(one, dict)]
    told = {"id": tool.get("toolCallId"), "title": str(tool.get("title") or tool.get("name") or tool.get("kind") or "tool"), "kind": str(tool.get("kind") or "other"),
            "paths": list(dict.fromkeys(path for path in paths if isinstance(path, str) and path)), "input": tool.get("rawInput")}
    ended = {"exit_code": tool[TERMINAL_EXIT], "output": _text_of(tool)} if TERMINAL_EXIT in tool else {}
    if tool.get("status") == "completed":
        return told | {"output": _text_of(tool)} | ended
    return told | ({"failed": _text_of(tool) or "it failed"} | ended if tool.get("status") == "failed" else {})


def _is_progress_update(update: dict[str, Any], tool: dict[str, Any] | None = None) -> bool:
    """Whether an ACP `session/update` represents forward progress rather than metadata/heartbeat noise
    (such as `claude-agent-acp`'s periodic `tool_progress` `_meta.claudeCode.toolResponse.elapsedTimeSeconds`)."""
    if tool is not None:
        return True
    kind = update.get("sessionUpdate")
    if kind in ("agent_message_chunk", "agent_thought_chunk"):
        given = update.get("content")
        if not isinstance(given, dict):
            return False
        return given.get("type") not in (None, "text") or bool(given.get("text"))
    if kind == "tool_call":
        return True
    if kind == "tool_call_update":
        meta = update.get("_meta")
        if isinstance(meta, dict):
            delta, whole, ended, mcp = (
                meta.get(TERMINAL_OUTPUT),
                meta.get(TERMINAL_WHOLE),
                meta.get(TERMINAL_EXIT),
                meta.get("mcp_output_delta"),
            )
            has_stream = (
                (isinstance(delta, dict) and bool(delta.get("data")))
                or (isinstance(whole, dict) and bool(whole.get("data")))
                or isinstance(ended, dict)
                or (isinstance(mcp, dict) and bool(mcp.get("data")))
                or (isinstance(mcp, str) and bool(mcp))
            )
        else:
            has_stream = False
        return (
            has_stream
            or update.get("status") in ("completed", "failed")
            or bool(update.get("content"))
            or bool(update.get("locations"))
            or update.get("rawOutput") not in (None, "", [], {})
        )
    if kind == "plan":
        return bool(update.get("entries"))
    return False


def _host_tool_label(name: str, kwargs: dict[str, Any]) -> str:
    """Short diagnostic label for an in-flight host tool call (omits argument payloads)."""
    path, program = kwargs.get("path"), kwargs.get("program")
    if isinstance(path, str) and isinstance(program, str) and path and program:
        return f"{name}({path}.{program})"[:120]
    return str(name)[:120]


class _Activity:
    """Tracks the last moment of forward progress in a prompt and any in-flight host work (host tool call or permission wait)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._busy: dict[object, tuple[str, float]] = {}
        self._last = time.monotonic()

    def touch(self) -> None:
        with self._lock:
            self._last = time.monotonic()

    def begin_busy(self, label: str = "host") -> object:
        token = object()
        now = time.monotonic()
        with self._lock:
            self._busy[token] = (label, now)
            self._last = now
        return token

    def end_busy(self, token: object) -> None:
        now = time.monotonic()
        with self._lock:
            self._busy.pop(token, None)
            self._last = now

    @contextmanager
    def busy(self, label: str = "host") -> Iterator[None]:
        token = self.begin_busy(label)
        try:
            yield
        finally:
            self.end_busy(token)

    def idle_for(self, now: float) -> float:
        """Seconds since the last progress, or 0.0 while host work is in flight."""
        with self._lock:
            if self._busy:
                return 0.0
            return max(0.0, now - self._last)

    def oldest_busy(self, now: float) -> tuple[str, float] | None:
        """The oldest in-flight host operation `(label, elapsed_seconds)`, or None when none is active."""
        with self._lock:
            if not self._busy:
                return None
            label, started = min(self._busy.values(), key=lambda item: item[1])
            return label, max(0.0, now - started)


def _tracked_tools(tools: dict[str, Any], activity: _Activity) -> dict[str, Any]:
    """Wrap host tool callables so in-flight host calls are tracked by the silence watchdog while preserving MCP metadata."""
    tracked: dict[str, Any] = {}
    for name, fn in tools.items():
        if callable(fn):
            @functools.wraps(fn)
            def wrapped(*args: Any, _fn: Callable[..., Any] = fn, _name: str = name, **kwargs: Any) -> Any:
                with activity.busy(_host_tool_label(_name, kwargs)):
                    return _fn(*args, **kwargs)

            tracked[name] = wrapped
        elif isinstance(fn, dict):
            tracked[name] = _tracked_tools(fn, activity)
        else:
            tracked[name] = fn
    return tracked


class _Handler:
    """What the agent sends in its session goes into a queue; a permission it asks for is asked of `permit` in a thread of its own. What only reads the contents that were
    put into `files` for this execution may, once, and nobody is asked: they are what the agent was given. `refused` is whether it was told of anything that it may not."""

    def __init__(self, agent: str, permit: Callable[..., str | None] | None, files: Path, activity: _Activity) -> None:
        self.updates: Queue = Queue()
        self.refused = False
        self._agent, self._permit, self._files, self._activity = agent, permit, files, activity

    def on_update(self, update: dict, tool: dict | None) -> None:
        if _is_progress_update(update, tool):
            self._activity.touch()
        self.updates.put((update, tool))

    def on_lost(self, _reason: str) -> None:
        """The prompt, or what else was asked, ends with the reason."""

    def on_permission(self, request: PermissionRequest) -> None:
        self._activity.touch()
        once = request.of_kind("allow_once")
        if once is not None and (is_acp_host_bridge_tool(request.tool) or only_reads(request.tool, self._files)):
            request.answer(once)  # whether a program may be called is for the world to say
        else:
            title = str(request.tool.get("title") or request.tool.get("name") or request.tool.get("kind") or "tool")
            token = self._activity.begin_busy(f"permission:{title}"[:120])
            try:
                threading.Thread(target=self._ask, args=(request, token), name="acp-permission", daemon=True).start()
            except BaseException:
                self._activity.end_busy(token)
                raise

    def _ask(self, request: PermissionRequest, token: object) -> None:
        try:
            try:
                chosen = None if self._permit is None else self._permit(_told(request.tool), request.options, ANSWER_SECONDS)
                if chosen is None:
                    chosen = refusal(self._agent, request.options)
            except Exception as error:
                LOG.info("a permission is not given: %s", error)
                chosen = None
            self.refused |= not any(one["optionId"] == chosen and one["kind"].startswith("allow") for one in request.options)
            with suppress(OSError, RuntimeError):
                request.answer(chosen)
        finally:
            self._activity.end_busy(token)


def complete_acp_with_tool(
    chat: Any,
    tools: dict[str, Callable[..., str]],
    launch: Callable[[], tuple[list[str], dict[str, str] | None, str | None]],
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
    `charge(chat, usage)` is given what it used, once, if the agent was asked. There is no total wall-clock limit while the agent makes progress,
    but a stalled session open (`OPEN_SECONDS`), silent prompt (`IDLE_SECONDS`, or `TOOL_IDLE_SECONDS` while an own tool call is open), or
    stuck host tool call / permission wait (`HOST_BUSY_SECONDS`) is cancelled and its process ended. When this returns or raises, the process has ended with all that it started.

    `on_tool(told)` is given each of its own tools that it says is over, as it says so (`_told`). `permit(told, options, seconds)` is asked, in a thread of
    its own, when it asks for a permission: it gives the id of the option that is chosen, or None if nobody answered in so many seconds. That
    one thing is then refused, by the option with which the agent goes on if it gives one. If it raises, or when the prompt is stopped, the agent is told that the
    request is cancelled. An agent can end the prompt because of something it may not do. That is an end like any other, with what it said until then.

    `on_other(type)` is called for each content it gives that is no text. Contents that it can only open as files are in a folder that is removed when the process has ended.

    `on_asked()` is called just before the agent is given the prompt, and `on_answer()` when it does anything for the first time then. `on_refused()` is called if it answers the
    prompt with an error before that, and was not told to stop: its model did not begin.

    An AcpError says in `limited` that a limit of the account is reached."""
    agent, model = str(chat.agent), chat.model if chat.model and chat.model != "default" else None
    execution = _begin_execution(world_model, chat, agent, chat.model)
    used: dict[str, Any] = {"cost_usd": 0.0}
    asked = heard = False
    began = time.monotonic()

    def go_on(report: bool = False) -> None:
        """Raise if it is to stop."""
        if report:
            world_model.report(execution, {**used, "seconds": time.monotonic() - began})
        if execution.stopped:
            raise SpendingLimit() if execution.stopped in ("quota", "paused") else Preempted()

    try:
        on_begin(execution)
        with ExitStack() as after:
            files = after.enter_context(folder_of_one())  # and so it is removed last, when the process has ended
            go_on()
            argv, environment, auth_method = launch()
            environment = apply_claude_model_env(agent, _whole_results(agent, environment), model)
            activity = _Activity()
            handler = _Handler(agent, permit, files, activity)
            connection = Connection(argv, cwd, handler, environment)
            after.callback(connection.close, seconds=CLOSE_SECONDS)
            connection.start(auth_method)
            go_on()
            server = HostToolServer(_tracked_tools(tools, activity))
            after.callback(server.close)
            can_have = (connection.capabilities.get("sessionCapabilities") or {}).get("additionalDirectories") is not None
            opening = connection.open({"cwd": str(cwd), **({"additionalDirectories": [str(files)]} if can_have else {}), "mcpServers": [server.mcp_server_spec(timeout=0)],
                                       "_meta": session_meta(agent, list(tools), kept=False)})
            open_began = time.monotonic()
            while not opening.done():
                go_on()
                if OPEN_SECONDS > 0 and time.monotonic() - open_began >= OPEN_SECONDS:
                    connection.close()
                    raise TimeoutError(f"{agent} did not open a session within {int(OPEN_SECONDS)}s")
                time.sleep(0.02)
            session = opening.result()
            connection.session_is(str(session["sessionId"]))
            configure_session(connection.peer, connection.session_id, session, agent=agent, model=model,
                              effort=chat.reasoning_effort if chat.reasoning_effort != "default" else None,
                              model_options=getattr(chat, "model_options", None))
            go_on()
            content = for_prompt(prompt, takes(agent, connection.capabilities, connection.version, files, lambda: server.protocol))
            go_on()
            on_asked()
            answering = connection.prompt(content)
            activity.touch()
            asked, used, reported, cancelled, timed_out, chunks = True, {}, time.monotonic(), None, None, []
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
                else:
                    if cancelled is None and not answering.done():
                        stuck = activity.oldest_busy(now)
                        if stuck is not None:
                            label, elapsed = stuck
                            if HOST_BUSY_SECONDS > 0 and elapsed >= HOST_BUSY_SECONDS:
                                timed_out = f"{agent} host call {label!r} made no progress for {int(elapsed)}s"
                        else:
                            limit = TOOL_IDLE_SECONDS if connection.has_active_own_tools() else IDLE_SECONDS
                            if limit > 0 and (idle := activity.idle_for(now)) >= limit:
                                timed_out = f"{agent} made no progress for {int(idle)}s"
                        if timed_out is not None:
                            LOG.warning("cancelling stalled wake: %s", timed_out)
                            cancelled = now
                            with suppress(OSError, RuntimeError):
                                connection.cancel()
                    elif timed_out is not None and not answering.done() and now - cancelled >= CANCEL_SECONDS:
                        connection.close()  # at once: it answers nothing
                        raise TimeoutError(timed_out)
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
                amount = update.get("cost") or {}
                if update.get("sessionUpdate") == "usage_update" and amount.get("currency") == "USD" and amount.get("amount"):
                    used["cost_usd"], reported = float(amount["amount"]), 0.0
            try:
                answer = answering.result()
            except AcpError:
                if timed_out is not None:
                    raise TimeoutError(timed_out) from None
                if not heard and cancelled is None:
                    on_refused()
                if not used:  # a provider that refuses uses nothing
                    asked, used = False, {"cost_usd": 0.0}
                raise
            except RuntimeError:
                if timed_out is not None:
                    raise TimeoutError(timed_out) from None
                raise
            used.update(_prompt_tokens(answer))
            go_on()
            if timed_out is not None:
                raise TimeoutError(timed_out)
            if answer.get("stopReason") == "cancelled" and not handler.refused:
                raise RuntimeError(f"{agent} cancelled the prompt itself")
            return "".join(chunks).strip()
    finally:
        used["seconds"] = time.monotonic() - began
        world_model.report(execution, used, finished=True)
        if asked and charge is not None:
            charge(chat, used)
