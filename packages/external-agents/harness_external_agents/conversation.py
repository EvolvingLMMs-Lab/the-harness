"""One prompt to an external agent over ACP, for the model of a world: `complete_acp_with_tool`, in a session whose only tools are those that are
given (`tool_bridge.HostToolServer`). The agent's own tools are off (`restricted`).

Standard library only.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue
import tempfile
import time
from types import SimpleNamespace
from typing import Any

from harness.sdk import Preempted, SpendingLimit

from .acp import AcpError
from .acp_runtime import (
    PEERS,
    SharedAcpPeer,
    SharedPeerPool,
    apply_claude_model_env,
    configure_session,
    is_claude_agent,
    merge_session_meta,
)
from .restricted import check_own_tools, one_tool_launch
from .tool_bridge import (
    HostToolServer,
    session_meta,
)


# While a prompt goes on without the agent telling its cost, what it used is estimated this often.
REPORT_SECONDS = 5.0


# Never map non-owner (`authority == "other"`) or shared-room sessions into a vendor "plan"
# workflow mode (e.g. Claude Code's plan mode) or permissive mode (`auto`/`full`/`yolo`).
# Select the strictest non-plan asking/read-only mode advertised by the ACP adapter
# (`read-only` on Codex ACP, `ask` where offered, `default` on AGY & Claude Code ACP).
RESTRICTED_MODES = ("read-only", "readonly", "ask", "default")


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


class _BlankAcpCollector:
    """Minimal fail-closed ACP handler for zero-context, zero-tool single-turn blank completion."""

    def __init__(self, shared: SharedAcpPeer) -> None:
        self._shared = shared
        self._updates: Queue = Queue()

    def on_acp_update(self, update: dict) -> None:
        self._updates.put(update)

    def on_acp_permission(self, identifier, _params: dict) -> None:
        # Fail-closed: blank maintenance never grants tool, file, or shell permissions.
        try:
            self._shared.reply(identifier, result={"outcome": {"outcome": "cancelled"}})
        except Exception:
            pass

    def on_acp_elicitation(self, identifier, _params: dict) -> None:
        try:
            self._shared.reply(identifier, result={"action": "decline"})
        except Exception:
            pass

    def on_acp_lost(self, problem: str) -> None:
        self._updates.put({"_lost": str(problem or "connection lost")})


# Seconds for an agent to say that a prompt it was told to cancel is over. Then its process is ended.
CANCEL_SECONDS = 8.0


class _OneToolCollector(_BlankAcpCollector):
    """The handler of a session whose only tool needs no permission: whatever asks for one is told no, and the prompt goes on."""

    def on_acp_permission(self, identifier, params: dict) -> None:
        no = next((row.get("optionId") for row in params.get("options") or () if row.get("kind") == "reject_once"), None)
        try:
            self._shared.reply(identifier, result={"outcome": {"outcome": "selected", "optionId": no} if no else {"outcome": "cancelled"}})
        except Exception:
            pass


def complete_acp_with_tool(
    chat: Any,
    tools: dict[str, Callable[..., str]],
    launch: Callable[[], tuple[list[str], dict[str, str] | None, str | None]],
    *,
    prompt: Sequence[str],
    world_model: Any,
    on_begin: Callable[[Any], Any],
    charge: Callable[[Any, dict], Any] | None = None,
    peer_pool: SharedPeerPool | None = None,
) -> str:
    """One prompt in a session of its own to an agent whose only `tools` are these, which it uses while it executes. Gives what
    it says.

    `chat` names it (`agent`, `model`, `reasoning_effort`; an AgentChoice). It is told `prompt`, a block of text each, and nothing
    else of the product or its user. ValueError if its own tools cannot be turned off (`restricted.OWN_TOOLS`).

    It is one execution of the model of a world: SpendingLimit when that may not begin, or the quota runs out meanwhile,
    Preempted when it is stopped, each once the agent has said that it is over. `on_begin(execution)` is called before anything that
    takes long: only then `launch()` gives the command, the environment and the way to sign in, and the process starts.
    `charge(chat, usage)` is given what it used, once, if the agent was asked. There is no limit of time."""
    agent, model = str(chat.agent), chat.model if chat.model and chat.model != "default" else None
    check_own_tools(agent)
    execution = _begin_execution(world_model, chat, agent, chat.model)
    used: dict[str, Any] = {"cost_usd": 0.0}
    asked = False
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
            folder = Path(after.enter_context(tempfile.TemporaryDirectory(prefix="harness-one-tool-", ignore_cleanup_errors=True)))
            (folder / "cwd").mkdir()
            go_on()
            argv, environment, auth_method = launch()
            argv, environment, credentials = one_tool_launch(agent, argv, environment, folder / "home")
            if credentials is not None:
                after.callback(credentials.unlink, missing_ok=True)
            environment = apply_claude_model_env(agent, environment, model)
            pool = peer_pool if peer_pool is not None else PEERS
            shared = pool.borrow(agent, argv, environment, auth_method, scope_key="one_tool")
            keep = False
            after.callback(lambda: pool.give_back(shared, keep=keep))
            peer = shared.ensure_peer()
            go_on()
            server = HostToolServer(tools)
            after.callback(server.close)
            meta = session_meta(agent, list(tools), restrict_builtin_tools=True)
            if is_claude_agent(agent):
                # The option of the Agent SDK for `--no-session-persistence`; its adapter hands it on.
                meta = merge_session_meta(meta, {"claudeCode": {"options": {"persistSession": False}}})
            opening = peer.request("session/new", {"cwd": str(folder / "cwd"), "mcpServers": [server.mcp_server_spec(timeout=0)], "_meta": meta})
            while not opening.done():
                go_on()
                time.sleep(0.02)
            session = opening.result()
            sid = str(session["sessionId"])
            collector = _OneToolCollector(shared)
            shared.register(sid, collector)
            after.callback(shared.unregister, sid, close_remote=True)
            configure_session(peer, sid, session, agent=agent, model=model,
                              effort=chat.reasoning_effort if chat.reasoning_effort != "default" else None,
                              model_options=getattr(chat, "model_options", None), asking_modes=RESTRICTED_MODES)
            go_on()
            answering = peer.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text} for text in prompt]})
            asked, used, reported, cancelled, chunks = True, {}, time.monotonic(), None, []
            while not answering.done() or not collector._updates.empty():
                now = time.monotonic()
                if report := now - reported >= REPORT_SECONDS:
                    reported = now
                try:
                    go_on(report)
                except (SpendingLimit, Preempted):
                    if cancelled is None:
                        cancelled = now
                        peer.notify("session/cancel", {"sessionId": sid})
                    elif now - cancelled >= CANCEL_SECONDS:
                        pool.release(shared, close=True)
                        raise
                try:
                    update = collector._updates.get(timeout=0.05)
                except Empty:
                    continue
                if update.get("sessionUpdate") == "agent_message_chunk":
                    chunks.append(str((update.get("content") or {}).get("text") or ""))
                amount = update.get("cost") or {}
                if update.get("sessionUpdate") == "usage_update" and amount.get("currency") == "USD" and amount.get("amount"):
                    used["cost_usd"], reported = float(amount["amount"]), 0.0
            try:
                answer = answering.result()
            except AcpError:
                if not used:  # a provider that refuses uses nothing
                    asked, used = False, {"cost_usd": 0.0}
                raise
            used.update(_prompt_tokens(answer))
            # A process keeps nothing of a session that was closed. Codex writes it to its home, which is only for this one.
            keep = is_claude_agent(agent) and (shared.capabilities.get("sessionCapabilities") or {}).get("close") is not None
            go_on()
            if answer.get("stopReason") == "cancelled":
                raise RuntimeError(f"{agent} cancelled the prompt itself")
            return "".join(chunks).strip()
    finally:
        used["seconds"] = time.monotonic() - began
        world_model.report(execution, used, finished=True)
        if asked and charge is not None:
            charge(chat, used)
