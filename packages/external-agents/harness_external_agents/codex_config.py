"""Shared Codex ACP configuration bridging helpers.

Maps Harness's `instructions.max_bytes` setting onto Codex's `project_doc_max_bytes`
without downgrading higher user-configured values in `~/.codex/config.toml` or an
existing `CODEX_CONFIG` JSON override.
"""
from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Any


def is_codex_agent(agent: str | None) -> bool:
    """True when the ACP adapter identifier targets Codex."""
    return "codex" in str(agent or "").lower()


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def resolve_codex_home(env: dict[str, str] | None = None) -> Path:
    """Resolve Codex's home directory from `CODEX_HOME`, `HOME`/`USERPROFILE`, or `Path.home()`."""
    source = env or {}
    raw_home = source.get("CODEX_HOME") or os.environ.get("CODEX_HOME")
    if raw_home:
        return Path(raw_home).expanduser()
    home_dir = source.get("HOME") or source.get("USERPROFILE") or str(Path.home())
    return Path(home_dir) / ".codex"


def read_codex_config_toml(codex_home: Path) -> dict[str, Any]:
    """Read `<codex_home>/config.toml` as a dict, returning `{}` if absent or invalid."""
    cfg_path = codex_home / "config.toml"
    if not cfg_path.is_file():
        return {}
    try:
        parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        return dict(parsed) if isinstance(parsed, dict) else {}
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def parse_codex_config_env(env: dict[str, str] | None) -> dict[str, Any]:
    """Parse an existing `CODEX_CONFIG` JSON object from `env`, returning `{}` if absent/invalid."""
    raw = (env or {}).get("CODEX_CONFIG")
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return dict(parsed) if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def resolve_harness_instructions_max_bytes(config: Any = None) -> int | None:
    """Resolve Harness's effective `instructions.max_bytes` target.

    Prefers explicit `config.runtime["instructions"]` when provided, falling back to
    `Settings(data()).get()["instructions"]` (default `65536`). Returns `None` when
    instructions loading is disabled (`load == "off"`) or `max_bytes <= 0`.
    """
    from harness.sdk import data
    from harness.settings import SCHEMA, Settings

    default_max = int(SCHEMA["instructions"]["max_bytes"][0])
    merged: dict[str, Any] = {"load": "all", "max_bytes": default_max}
    try:
        inst_settings = Settings(data()).get().get("instructions")
        if isinstance(inst_settings, dict):
            merged.update({k: v for k, v in inst_settings.items() if v is not None})
    except (OSError, ValueError, KeyError, TypeError):
        pass

    runtime_cfg = getattr(config, "runtime", None) if not isinstance(config, dict) else config
    if isinstance(runtime_cfg, dict):
        override = runtime_cfg.get("instructions")
        if isinstance(override, dict):
            merged.update({k: v for k, v in override.items() if v is not None})

    if str(merged.get("load") or "all").strip().lower() == "off":
        return None
    val = _parse_int(merged.get("max_bytes"))
    if val is None or val <= 0:
        return None
    return val


def effective_codex_project_doc_max_bytes(
    target_max_bytes: int | None,
    *,
    env: dict[str, str] | None = None,
    toml_data: dict[str, Any] | None = None,
) -> int | None:
    """Return `target_max_bytes` when Codex should be raised to it, or `None` to leave untouched.

    Never downgrades a user-configured `project_doc_max_bytes >= target_max_bytes` from
    either `<CODEX_HOME>/config.toml` or `env["CODEX_CONFIG"]`.
    """
    if target_max_bytes is None or target_max_bytes <= 0:
        return None

    env_cfg = parse_codex_config_env(env)
    env_val = _parse_int(env_cfg.get("project_doc_max_bytes"))
    if env_val is not None and env_val >= target_max_bytes:
        return None

    if toml_data is None:
        toml_data = read_codex_config_toml(resolve_codex_home(env))
    toml_val = _parse_int(toml_data.get("project_doc_max_bytes"))
    if toml_val is not None and toml_val >= target_max_bytes:
        return None

    return int(target_max_bytes)


def _has_cli_project_doc_override(argv: list[str]) -> bool:
    for idx, part in enumerate(argv):
        text = str(part)
        if text in ("-c", "--config") and idx + 1 < len(argv):
            if str(argv[idx + 1]).strip().startswith("project_doc_max_bytes="):
                return True
        elif text.startswith(("-cproject_doc_max_bytes=", "--config=project_doc_max_bytes=")):
            return True
    return False


def apply_codex_instructions_budget(
    agent: str | None,
    argv: list[str],
    env: dict[str, str] | None,
    *,
    config: Any = None,
    target_max_bytes: int | None = None,
) -> tuple[list[str], dict[str, str] | None]:
    """Bridge Harness `instructions.max_bytes` into Codex ACP launch `(argv, env)`.

    Non-Codex agents or launches where the user already configured an equal/larger budget
    are returned unchanged.
    """
    out_argv = list(argv)
    out_env = dict(env) if env is not None else None
    if not is_codex_agent(agent):
        return out_argv, out_env

    target = resolve_harness_instructions_max_bytes(config) if target_max_bytes is None else target_max_bytes
    override = effective_codex_project_doc_max_bytes(target, env=out_env)
    if override is None:
        return out_argv, out_env

    if out_env is None:
        out_env = dict(os.environ)
    merged_cfg = parse_codex_config_env(out_env)
    merged_cfg["project_doc_max_bytes"] = override
    out_env["CODEX_CONFIG"] = json.dumps(merged_cfg, ensure_ascii=False)

    exe_stem = Path(out_argv[0]).stem.lower() if out_argv else ""
    if exe_stem.startswith("codex") and not _has_cli_project_doc_override(out_argv):
        out_argv = [*out_argv, "-c", f"project_doc_max_bytes={override}"]
    return out_argv, out_env
