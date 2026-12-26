"""What a session of an agent that speaks ACP is set to: its model, effort and options.

Standard library only.
"""

from __future__ import annotations

import os
import re

from harness.sdk import resolve_acp_model_choice

from .acp import Peer

_BRACKET_MODEL_RE = re.compile(r"([^\[\]]+)\[([^\[\]]*=[^\[\]]*)\]")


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


def configure_session(
    peer: Peer,
    session_id: str,
    session: dict | None,
    *,
    agent: str = "acp",
    model: str | None = None,
    effort: str | None = None,
    model_options: dict[str, str] | None = None,
) -> list[dict]:
    """Apply the requested model, reasoning effort and parameterized model options over standard ACP v1 `session/set_config_option`.
    The mode of the session is the one the agent begins with by the settings of its user.

    Returns the config options as they are then."""
    session = session if isinstance(session, dict) else {}
    options = list(session.get("configOptions") or [])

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

    return options
