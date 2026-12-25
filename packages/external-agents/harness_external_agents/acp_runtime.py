"""Shared ACP v1 runtime primitives: peer lifecycle, session configuration, and resume negotiation.

Single source of truth consumed by `AcpConversationRun` (a chat's agent) and `AcpSession`
(a task's agent).
Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import weakref

from harness.sdk import resolve_acp_model_choice

from .acp import Peer, client_capabilities

_BRACKET_MODEL_RE = re.compile(r"([^\[\]]+)\[([^\[\]]*=[^\[\]]*)\]")
_CONTEXT_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([km])")
_PERMISSIVE_ACP_MODES = frozenset({
    "full",
    "full-access",
    "full_access",
    "auto",
    "auto-edit",
    "auto_edit",
    "accept-edits",
    "acceptedits",
    "accept_edits",
    "yolo",
    "bypasspermissions",
    "bypass-permissions",
    "bypass_permissions",
    "dontask",
    "dont-ask",
    "dont_ask",
    "danger-full-access",
})


def is_claude_agent(agent: str | None) -> bool:
    """True when the ACP adapter identifier targets Claude Code."""
    return "claude" in str(agent or "").lower()


def claude_launch_model(agent: str | None, model: str | None) -> str | None:
    """Return the explicit non-default model ID to pin via `ANTHROPIC_MODEL` for a
    Claude Code ACP launch, or `None` when no override should be applied.

    `@agentclientprotocol/claude-agent-acp` ranks `ANTHROPIC_MODEL > ~/.claude/settings.json
    model > resumed transcript model` on `session/resume` and invokes `query.setModel(...)`
    when `settings.model` is set. Pinning `ANTHROPIC_MODEL` for explicit non-default models
    prevents a global `~/.claude/settings.json` default from forcing a transient `/model`
    ping-pong on every idle-hibernate resume.
    """
    if not is_claude_agent(agent) or not isinstance(model, str):
        return None
    clean = model.strip()
    if not clean or clean.lower() == "default":
        return None
    return clean


def apply_claude_model_env(
    agent: str | None,
    env: dict[str, str] | None,
    model: str | None,
) -> dict[str, str] | None:
    """Return a copy of `env` with `ANTHROPIC_MODEL` pinned for explicit non-default
    Claude Code ACP launches without mutating the caller's dict.

    When `env is None` and pinning applies, copies `os.environ` first so inherited
    environment variables are preserved. Returns `env` (copied when not `None`) untouched
    for non-Claude adapters or empty/`default` models.
    """
    out_env = dict(env) if env is not None else None
    pinned = claude_launch_model(agent, model)
    if pinned is None:
        return out_env
    if out_env is None:
        out_env = dict(os.environ)
    out_env["ANTHROPIC_MODEL"] = pinned
    return out_env


def flat_option_rows(option: dict | None) -> list[dict]:
    """Flatten ACP configOption choice dicts (handling both flat options and option groups)."""
    rows = [
        choice
        for item in (option or {}).get("options") or ()
        for choice in (item.get("options", [item]) if isinstance(item, dict) else ())
    ]
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("value"), str)]


def flat_option_values(option: dict | None) -> list[str]:
    """Flatten ACP configOption choices (handling both flat options and option groups)."""
    return [row["value"] for row in flat_option_rows(option)]


def resume_method(capabilities: dict | None) -> str | None:
    """Standard ACP v1 session resumption method: prefer lightweight `session/resume`,
    falling back to `session/load`."""
    caps = capabilities or {}
    lifecycle = caps.get("sessionCapabilities") or {}
    if lifecycle.get("resume") is not None:
        return "session/resume"
    if caps.get("loadSession") or lifecycle.get("load") is not None:
        return "session/load"
    return None


def system_prompt_channel(capabilities: dict | None) -> str | None:
    """Detect whether an ACP adapter supports protocol-native system prompt append.

    Returns:
    - ``"standard"`` when the adapter advertises standard ACP
      ``sessionCapabilities.systemPrompt`` (Claude Code, Codex, and future ACP v1/v2 adapters).
    - ``"antigravity_meta"`` when the adapter advertises
      ``_meta.antigravity.systemPrompt.append`` (Antigravity / ``agy acp``).
    - ``None`` otherwise (adapters without protocol-level system prompt support such as
      Cursor or Gemini CLI).
    """
    caps = capabilities if isinstance(capabilities, dict) else {}
    lifecycle = caps.get("sessionCapabilities")
    if isinstance(lifecycle, dict) and isinstance(lifecycle.get("systemPrompt"), dict):
        return "standard"
    meta = caps.get("_meta")
    if isinstance(meta, dict):
        agy = meta.get("antigravity")
        if isinstance(agy, dict):
            sp = agy.get("systemPrompt")
            if isinstance(sp, dict) and sp.get("append"):
                return "antigravity_meta"
    return None


def system_prompt_session_fields(channel: str | None, text: str) -> tuple[dict, dict]:
    """Build ``(extra_params, extra_meta)`` for ``session/new`` / ``session/resume`` / ``session/load``
    using the negotiated protocol-native system prompt channel."""
    clean = str(text or "").strip()
    if not clean or not channel:
        return {}, {}
    if channel == "standard":
        return (
            {
                "systemPrompt": {
                    "mode": "append",
                    "content": [{"type": "text", "text": clean}],
                }
            },
            {},
        )
    if channel == "antigravity_meta":
        return {}, {"antigravity": {"systemPrompt": {"append": clean}}}
    return {}, {}


def merge_session_meta(base: dict | None, extra: dict | None) -> dict:
    """Recursive dict merge for ACP ``_meta`` dicts without mutating inputs."""
    merged: dict = dict(base) if isinstance(base, dict) else {}
    if not isinstance(extra, dict):
        return merged
    for key, val in extra.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(val, dict):
            merged[key] = merge_session_meta(existing, val)
        else:
            merged[key] = val
    return merged


def extract_context_window(options: list[dict] | None) -> int | None:
    """Seed context window size from an explicit ACP `context` config option when available."""
    ctx_opt = next((row for row in (options or ()) if isinstance(row, dict) and row.get("id") == "context"), None)
    ctx_val = str((ctx_opt or {}).get("currentValue") or "").strip().lower()
    match = _CONTEXT_SIZE_RE.fullmatch(ctx_val)
    if not match:
        return None
    scale = 1_000_000 if match.group(2) == "m" else 1_000
    return int(float(match.group(1)) * scale)


def extract_model_and_effort(options: list[dict] | None) -> tuple[str | None, str | None]:
    """Extract current `(model, thought_level)` values from standard ACP v1 `configOptions`."""
    opts = [row for row in (options or ()) if isinstance(row, dict)]
    model_opt = next((row for row in opts if row.get("category") == "model"), None)
    raw_model = (model_opt or {}).get("currentValue")
    model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None

    tl_candidates = [row for row in opts if row.get("category") == "thought_level"]
    if len(tl_candidates) > 1:
        tl_opt = next(
            (
                row
                for row in tl_candidates
                if row.get("type") != "boolean"
                and not (
                    len(flat_option_values(row)) == 2
                    and set(v.lower() for v in flat_option_values(row)) & {"false", "off", "0"}
                )
            ),
            tl_candidates[0],
        )
    else:
        tl_opt = tl_candidates[0] if tl_candidates else None
    raw_effort = (tl_opt or {}).get("currentValue")
    effort = raw_effort.strip() if isinstance(raw_effort, str) and raw_effort.strip() else None
    return model, effort


def configure_session(
    peer: Peer,
    session_id: str,
    session: dict | None,
    *,
    agent: str = "acp",
    model: str | None = None,
    effort: str | None = None,
    model_options: dict[str, str] | None = None,
    mode: str | None = None,
    asking_modes: tuple[str, ...] = (),
) -> tuple[list[dict], int | None]:
    """Apply requested model, reasoning effort, parameterized model options, and session mode
    over standard ACP v1 `session/set_config_option` / `session/set_mode`.

    Returns `(updated_config_options, context_window)`.
    """
    session = session if isinstance(session, dict) else {}
    options = list(session.get("configOptions") or [])
    modes = [row.get("id") for row in (session.get("modes") or {}).get("availableModes") or [] if isinstance(row, dict)]

    def apply_option(option: dict, value: str, what: str) -> None:
        nonlocal options
        offered = flat_option_values(option)
        if offered and value not in offered:
            raise ValueError(f"{agent} offers no {what} {value!r}: choose one of {', '.join(map(str, offered))}")
        if option.get("currentValue") != value:
            answer = peer.request(
                "session/set_config_option",
                {"sessionId": session_id, "configId": option["id"], "value": value},
            ).result(30)
            if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                options = answer["configOptions"]

    def choose(category: str, value: str, what: str) -> None:
        candidates = [row for row in options if isinstance(row, dict) and row.get("category") == category]
        if category == "thought_level" and len(candidates) > 1:
            option = next((row for row in candidates if value in flat_option_values(row)), None) or next(
                (
                    row
                    for row in candidates
                    if not (
                        len(flat_option_values(row)) == 2
                        and set(v.lower() for v in flat_option_values(row)) & {"false", "off", "0"}
                    )
                ),
                candidates[0],
            )
        else:
            option = candidates[0] if candidates else None
        if option is None:
            raise ValueError(
                f'{agent} has no {what} to set: it chooses its own. Write "default" as the {what} to take that.'
            )
        apply_option(option, value, what)

    effective_model = model
    effective_effort = effort
    effective_options = {
        str(k): str(v) for k, v in (model_options or {}).items() if k and v is not None and str(v) != ""
    }

    # Seamless fallback for legacy bracket-encoded Cursor variant IDs saved before
    # parameterizedModelPicker was negotiated (e.g. "grok-4.7[context=256k,reasoning_effort=high,fast=true]")
    # and for ACP adapters whose session/resume exposes a family alias with matching display name
    # (e.g. "claude-fable-5-2[1m]" <-> {"value": "fable", "name": "Fable 5.2"}).
    if effective_model and effective_model != "default":
        model_opt = next((row for row in options if isinstance(row, dict) and row.get("category") == "model"), None)
        offered_models = flat_option_values(model_opt)
        if offered_models and effective_model not in offered_models:
            match = _BRACKET_MODEL_RE.fullmatch(effective_model)
            if match and match.group(1) in offered_models:
                effective_model = match.group(1)
                for part in match.group(2).split(","):
                    if "=" not in part:
                        continue
                    k, v = (s.strip() for s in part.split("=", 1))
                    if k in ("reasoning_effort", "effort", "thought_level"):
                        effective_effort = effective_effort or v
                    elif k and v and k not in effective_options:
                        effective_options[k] = v
            else:
                resolved = resolve_acp_model_choice(effective_model, flat_option_rows(model_opt))
                if resolved is not None:
                    effective_model = resolved

    if effective_model and effective_model != "default":
        choose("model", effective_model, "model")
    if effective_effort and effective_effort != "default":
        choose("thought_level", effective_effort, "reasoning effort")
    for config_id, value in effective_options.items():
        if not value or value == "default":
            continue
        option = next(
            (
                row
                for row in options
                if isinstance(row, dict)
                and row.get("id") == config_id
                and row.get("category") not in ("mode", "model")
            ),
            None,
        )
        if option is None:
            raise ValueError(f"{agent} has no option {config_id!r} for the selected model")
        apply_option(option, value, config_id)

    mode_option = next((row for row in options if isinstance(row, dict) and row.get("category") == "mode"), None)
    offered_modes = flat_option_values(mode_option) or modes
    current_mode = (mode_option or {}).get("currentValue") or (session.get("modes") or {}).get("currentModeId")
    if asking_modes:
        # Restricted sessions (`shared_room=True` or `authority == "other"`) MUST strictly
        # select the tightest non-plan asking/read-only mode advertised by the adapter and
        # NEVER honor permissive or vendor-plan mode overrides (`full`, `auto`, `yolo`,
        # `bypassPermissions`, `dontAsk`, `plan`).
        chosen_mode = next((name for name in asking_modes if name in offered_modes), None)
        if chosen_mode is None:
            lowered_offered = {str(m).strip().lower(): m for m in offered_modes if isinstance(m, str)}
            chosen_mode = next(
                (lowered_offered[str(name).strip().lower()] for name in asking_modes if str(name).strip().lower() in lowered_offered),
                None,
            )
        cur_low = str(current_mode or "").strip().lower()
        if chosen_mode is None and (cur_low in _PERMISSIVE_ACP_MODES or cur_low == "plan"):
            chosen_mode = next(
                (
                    m
                    for m in offered_modes
                    if isinstance(m, str)
                    and m.strip().lower() not in _PERMISSIVE_ACP_MODES
                    and m.strip().lower() != "plan"
                ),
                None,
            )
    else:
        if mode and mode not in offered_modes:
            raise ValueError(f"{agent} offers no mode {mode!r}: choose one of {', '.join(map(str, offered_modes))}")
        chosen_mode = mode
        # If the caller did not request vendor plan mode (e.g. a resumed session that was
        # previously placed in Claude Code's plan mode, or a chat switched out of plan mode),
        # explicitly reset back to "default" so the resumed session does not stay stuck in plan mode.
        if chosen_mode is None and current_mode == "plan" and "default" in offered_modes:
            chosen_mode = "default"
    if chosen_mode and chosen_mode != current_mode:
        if mode_option is not None:
            answer = peer.request(
                "session/set_config_option",
                {"sessionId": session_id, "configId": mode_option["id"], "value": chosen_mode},
            ).result(30)
            if isinstance(answer, dict) and isinstance(answer.get("configOptions"), list):
                options = answer["configOptions"]
        else:
            peer.request("session/set_mode", {"sessionId": session_id, "modeId": chosen_mode}).result(30)

    return options, extract_context_window(options)


def _weak(method):
    reference = weakref.WeakMethod(method)

    def call(*arguments):
        target = reference()
        if target is not None:
            return target(*arguments)

    return call


class SharedAcpPeer:
    """One lazily started, multi-session ACP v1 peer shared across conversations of the same
    agent CLI. Each conversation registers its own `sessionId` handler and releases only its
    own session via `session/close` on hibernate without killing the shared process."""

    def __init__(self, argv: list[str], environment: dict[str, str] | None = None, auth_method: str | None = None):
        self.argv = list(argv)
        self.environment = dict(environment) if environment is not None else None
        self.auth_method = auth_method
        self._lock = threading.Lock()
        self._connecting = threading.Lock()
        self._peer: Peer | None = None
        self._starting: Peer | None = None
        self._handlers: dict[str, object] = {}
        self._pending_updates: dict[str, list[dict]] = {}
        self.capabilities: dict = {}
        self.available_commands: list[dict] = []
        self._base_cwd = Path(tempfile.gettempdir())

    def ensure_peer(self) -> Peer:
        with self._connecting:
            peer = self._peer
            if peer is not None and not peer.closed and peer.process.poll() is None:
                return peer
            os.makedirs(self._base_cwd, exist_ok=True)
            peer = self._starting = Peer(
                self.argv,
                str(self._base_cwd),
                _weak(self._receive),
                _weak(self._lost),
                self.environment,
            )
            peer.start()
            try:
                answer = peer.request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientCapabilities": client_capabilities(),
                        "clientInfo": {"name": "the-harness", "version": "1"},
                    },
                ).result(30)
                if answer.get("protocolVersion") != 1:
                    raise ValueError("the agent did not negotiate ACP v1")
                self.capabilities = answer.get("agentCapabilities") or {}
                if self.auth_method:
                    peer.request("authenticate", {"methodId": self.auth_method}).result(30)
            except BaseException:
                self._starting = None
                peer.close()
                raise
            self._peer = peer
            self._starting = None
            return peer

    def register(self, session_id: str, handler) -> None:
        with self._lock:
            self._handlers[session_id] = handler
            pending = self._pending_updates.pop(session_id, [])
        if pending and hasattr(handler, "on_acp_update"):
            for update in pending:
                handler.on_acp_update(update)

    def unregister(self, session_id: str, *, close_remote: bool = False) -> None:
        with self._lock:
            self._handlers.pop(session_id, None)
            peer = self._peer
        if (
            close_remote
            and peer is not None
            and not peer.closed
            and (self.capabilities.get("sessionCapabilities") or {}).get("close") is not None
        ):
            try:
                peer.request("session/close", {"sessionId": session_id})
            except (RuntimeError, ValueError, OSError):
                pass

    def reply(self, identifier, **answer) -> None:
        peer = self._peer or self._starting
        if peer is not None and not peer.closed:
            peer.reply(identifier, **answer)

    def close(self) -> None:
        with self._lock:
            peer, self._peer = self._peer, None
            self._handlers.clear()
            self._pending_updates.clear()
        if peer is not None:
            peer.close()

    def _receive(self, message: dict) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        identifier = message.get("id")
        sid = params.get("sessionId")

        if method == "session/update" and identifier is None:
            update = params.get("update") or {}
            if update.get("sessionUpdate") == "available_commands_update":
                cmds = update.get("availableCommands")
                if isinstance(cmds, list):
                    with self._lock:
                        self.available_commands = [dict(row) for row in cmds if isinstance(row, dict)]
            with self._lock:
                handler = self._handlers.get(sid)
                if handler is None and isinstance(sid, str) and sid:
                    buf = self._pending_updates.setdefault(sid, [])
                    if len(buf) < 64:
                        buf.append(update)
                    if len(self._pending_updates) > 32:
                        oldest = next(iter(self._pending_updates))
                        self._pending_updates.pop(oldest, None)
            if handler is not None and hasattr(handler, "on_acp_update"):
                handler.on_acp_update(update)
            return

        if method == "session/request_permission" and identifier is not None:
            with self._lock:
                handler = self._handlers.get(sid)
            if handler is not None and hasattr(handler, "on_acp_permission"):
                handler.on_acp_permission(identifier, params)
                return
            refusal = next(
                (row.get("optionId") for row in params.get("options") or [] if row.get("kind") == "reject_once"),
                None,
            )
            outcome = {"outcome": "selected", "optionId": refusal} if refusal else {"outcome": "cancelled"}
            self.reply(identifier, result={"outcome": outcome})
            return

        if method == "elicitation/create" and identifier is not None:
            with self._lock:
                handler = self._handlers.get(sid)
            if handler is not None and hasattr(handler, "on_acp_elicitation"):
                handler.on_acp_elicitation(identifier, params)
                return
            self.reply(identifier, result={"action": "decline"})
            return

        if method == "$/cancel_request":
            with self._lock:
                handlers = list(self._handlers.values())
            for handler in handlers:
                if hasattr(handler, "on_acp_cancel_request"):
                    handler.on_acp_cancel_request(params)
            return

        if identifier is not None:
            self.reply(identifier, error={"code": -32601, "message": "Unsupported client method"})

    def _lost(self, problem: str) -> None:
        with self._lock:
            handlers = list(self._handlers.values())
            self._handlers.clear()
            self._pending_updates.clear()
            self._peer = None
        for handler in handlers:
            if hasattr(handler, "on_acp_lost"):
                handler.on_acp_lost(problem)


class SharedPeerPool:
    """Process-wide pool of `SharedAcpPeer` instances keyed by `(agent, argv, env, auth_method, scope_key)`."""

    def __init__(self):
        self._lock = threading.Lock()
        self._peers: dict[str, SharedAcpPeer] = {}
        self._borrowed: dict[SharedAcpPeer, int] = {}

    def borrow(self, *key, **scope) -> SharedAcpPeer:
        """`get`, for one that is given back (`give_back`) by each that borrowed it."""
        with self._lock:
            peer = self._get(*key, **scope)
            self._borrowed[peer] = self._borrowed.get(peer, 0) + 1
            return peer

    def give_back(self, peer: SharedAcpPeer, *, keep: bool = True) -> None:
        """One that borrowed it needs it no more. Unless it is to `keep`, nobody gets it any more, and its process ends
        when the last one gave it back."""
        with self._lock:
            left = self._borrowed.pop(peer) - 1
            if left:
                self._borrowed[peer] = left
            if not keep:
                self._peers = {key: one for key, one in self._peers.items() if one is not peer}
            over = not left and peer not in self._peers.values()
        if over:
            peer.close()

    @staticmethod
    def _key(
        agent: str,
        argv: list[str],
        environment: dict[str, str] | None,
        auth_method: str | None,
        scope_key: str | None = None,
    ) -> str:
        env_items = sorted((environment or {}).items())
        payload = json.dumps([agent, list(argv), env_items, auth_method, scope_key], ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(
        self,
        agent: str,
        argv: list[str],
        environment: dict[str, str] | None = None,
        auth_method: str | None = None,
        *,
        scope_key: str | None = None,
    ) -> SharedAcpPeer:
        with self._lock:
            return self._get(agent, argv, environment, auth_method, scope_key=scope_key)

    def _get(self, agent, argv, environment=None, auth_method=None, *, scope_key=None) -> SharedAcpPeer:
        key = self._key(agent, argv, environment, auth_method, scope_key)
        peer = self._peers.get(key)
        if peer is None:
            peer = SharedAcpPeer(argv, environment, auth_method)
            self._peers[key] = peer
        return peer

    def release(self, peer: SharedAcpPeer | None, *, close: bool = False) -> None:
        """Detach `peer` from the pool and optionally close its underlying ACP subprocess."""
        if peer is None:
            return
        removed = None
        with self._lock:
            for key, current in list(self._peers.items()):
                if current is peer:
                    removed = self._peers.pop(key, None)
                    break
        if close:
            (removed or peer).close()

    def close_all(self) -> None:
        with self._lock:
            peers = list(self._peers.values())
            self._peers.clear()
        for peer in peers:
            peer.close()


PEERS = SharedPeerPool()
