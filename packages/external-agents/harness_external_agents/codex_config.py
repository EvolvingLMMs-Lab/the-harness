"""Shared Codex ACP configuration bridging helpers.

Maps Harness's `instructions.max_bytes` setting onto Codex's `project_doc_max_bytes`
without downgrading higher user-configured values in `~/.codex/config.toml` or an
existing `CODEX_CONFIG` JSON override.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from harness.sdk import user_env

_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?")
_LOCAL_CODEX_VERSION_CACHE: dict[tuple[str, int, int], tuple[str | None, tuple | None]] = {}


def is_codex_agent(agent: str | None) -> bool:
    """True when the ACP adapter identifier targets Codex."""
    return "codex" in str(agent or "").lower()


def _parse_semver(text: str | None) -> tuple[int, int, int, int, str] | None:
    """Parse a semantic version string into a comparable tuple where releases sort above
    prereleases of the same major.minor.patch (e.g. `0.177.1 > 0.177.1-alpha.1 > 0.177.0`)."""
    match = _SEMVER_RE.search(str(text or ""))
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    pre = match.group(4) or ""
    return (major, minor, patch, 0 if pre else 1, pre)


def _read_codex_pkg_version(pkg_json: Path) -> tuple[str | None, tuple | None]:
    try:
        if not pkg_json.is_file():
            return None, None
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("name") != "@openai/codex":
            return None, None
        ver = str(data.get("version") or "").strip()
        parsed = _parse_semver(ver)
        return (ver, parsed) if parsed is not None else (None, None)
    except (OSError, ValueError):
        return None, None


def _is_codex_acp_launch(argv: list[str] | tuple[str, ...] | None) -> bool:
    return any("codex-acp" in str(part or "").lower() for part in (argv or ()))


def _bundled_codex_version(argv: list[str] | tuple[str, ...] | None) -> tuple[str | None, tuple | None]:
    """Read the version of `@openai/codex` bundled beside a `codex-acp` Node entrypoint."""
    return _bundled_codex(argv)[1:]


def _bundled_codex(argv: list[str] | tuple[str, ...] | None) -> tuple[Path | None, str | None, tuple | None]:
    """The folder of that package, and its version."""
    for part in argv or ():
        text = str(part or "")
        if "codex-acp" not in text.lower():
            continue
        cur = Path(text).parent
        for _ in range(6):
            inside = cur if cur.name == "node_modules" else cur / "node_modules"
            ver, parsed = _read_codex_pkg_version(inside / "@openai" / "codex" / "package.json")
            if parsed is not None:
                return inside / "@openai" / "codex", ver, parsed
            parent = cur.parent
            if inside is cur or parent == cur:
                break
            cur = parent
    return None, None, None


def codex_command(argv: list[str] | tuple[str, ...], env: dict[str, str]) -> list[str]:
    """The command of the `codex` that a `codex-acp` started with these starts itself. ValueError if it is not found."""
    if env.get("CODEX_PATH"):
        return [env["CODEX_PATH"]]
    folder, node = _bundled_codex(argv)[0], user_env.which("node")
    if folder is None or node is None:
        raise ValueError("the codex that codex-acp starts was not found: set CODEX_PATH to it")
    return [node, str(folder / "bin" / "codex.js")]


def _local_codex_version(codex_exe: str) -> tuple[str | None, tuple | None]:
    """Read the version of a locally installed `codex` CLI, preferring O(1) npm metadata
    before falling back to a cached `codex --version` call."""
    exe_path = Path(codex_exe)
    # Fast path 1: npm shim beside node_modules/@openai/codex (Windows .cmd/.ps1 or POSIX)
    for cand in (
        exe_path.parent / "node_modules" / "@openai" / "codex" / "package.json",
        exe_path.parent.parent / "lib" / "node_modules" / "@openai" / "codex" / "package.json",
    ):
        ver, parsed = _read_codex_pkg_version(cand)
        if parsed is not None:
            return ver, parsed
    # Fast path 2: POSIX symlink pointing into @openai/codex/bin/codex.js
    try:
        resolved = exe_path.resolve()
        ver, parsed = _read_codex_pkg_version(resolved.parent.parent / "package.json")
        if parsed is not None:
            return ver, parsed
    except OSError:
        pass
    # Fallback: native binary (`codex --version`), stat-cached by (path, mtime_ns, size)
    try:
        st = exe_path.stat()
        cache_key = (str(exe_path), st.st_mtime_ns, st.st_size)
    except OSError:
        cache_key = (str(exe_path), 0, 0)
    cached = _LOCAL_CODEX_VERSION_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        from harness.sdk import hidden_window_kwargs

        ran = subprocess.run(
            [str(exe_path), "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
            **hidden_window_kwargs(),
        )
        out = (ran.stdout or "") + "\n" + (ran.stderr or "")
        match = _SEMVER_RE.search(out)
        if ran.returncode == 0 and match:
            ver = match.group(0)
            result = (ver, _parse_semver(ver))
            _LOCAL_CODEX_VERSION_CACHE[cache_key] = result
            return result
    except (OSError, subprocess.SubprocessError):
        pass
    return None, None


def resolve_codex_binary_path(
    agent: str | None,
    argv: list[str] | tuple[str, ...] | None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Resolve `CODEX_PATH` for `codex-acp` launches so a newer locally installed `codex`
    CLI is used instead of an outdated `@openai/codex` bundled inside `codex-acp`.

    Precedence:
    1. Explicit `env["CODEX_PATH"]` (kept untouched).
    2. Explicit user `os.environ["CODEX_PATH"]`.
    3. Local `codex` CLI on PATH when strictly newer than `codex-acp`'s bundled `@openai/codex`
       (or when no bundled version metadata is present).
    """
    if not is_codex_agent(agent):
        return None
    explicit_env = str((env or {}).get("CODEX_PATH") or "").strip()
    if explicit_env:
        return explicit_env
    explicit_os = str(os.environ.get("CODEX_PATH") or "").strip()
    if explicit_os:
        return explicit_os
    if not _is_codex_acp_launch(argv):
        return None
    from harness.sdk import providers

    local_exe = providers.which_agent("codex")
    if not local_exe:
        return None
    _, local_parsed = _local_codex_version(local_exe)
    if local_parsed is None:
        return None
    _, bundled_parsed = _bundled_codex_version(argv)
    if bundled_parsed is None or local_parsed > bundled_parsed:
        return local_exe
    return None


def apply_codex_binary_path(
    agent: str | None,
    argv: list[str] | tuple[str, ...] | None,
    env: dict[str, str] | None,
) -> dict[str, str] | None:
    """Inject resolved `CODEX_PATH` into `env` for `codex-acp` launches when applicable."""
    out_env = dict(env) if env is not None else None
    resolved = resolve_codex_binary_path(agent, argv, out_env)
    if not resolved:
        return out_env
    if out_env is None:
        out_env = dict(os.environ)
    out_env["CODEX_PATH"] = resolved
    return out_env


def codex_binary_fingerprint(
    agent: str | None,
    argv: list[str] | tuple[str, ...] | None,
    env: dict[str, str] | None = None,
) -> tuple | None:
    """Lightweight fingerprint of the active Codex CLI binary/version for cache invalidation."""
    if not is_codex_agent(agent):
        return None
    resolved = resolve_codex_binary_path(agent, argv, env)
    bundled_ver, _ = _bundled_codex_version(argv)
    local_ver = _local_codex_version(resolved)[0] if resolved else None
    return (resolved or "", local_ver or "", bundled_ver or "")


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
    from harness.sdk import Settings, data, settings_schema

    default_max = int(settings_schema["instructions"]["max_bytes"][0])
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
