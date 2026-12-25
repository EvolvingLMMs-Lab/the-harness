"""How the process of an agent that speaks ACP is started when it may do less than its user lets it.

Two ways: for a session in a shared room or for somebody else than the owner (`restricted_launch`), and for an execution whose only tool
is one of the product (`one_tool_launch`). For the second, `OWN_TOOLS` says of which agents the own tools can be turned off at all.

Standard library only."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tomllib
from typing import Any

from harness.sdk import atomic_write

from .agents import Codex
from .codex_config import (
    effective_codex_project_doc_max_bytes,
    read_codex_config_toml,
    resolve_codex_home,
    resolve_harness_instructions_max_bytes,
)

_DANGEROUS_SKIP_FLAGS = frozenset({
    "--dangerously-skip-permissions",
    "--dangerously-bypass-approvals-and-sandbox",
    "--yolo",
})
_CODEX_RESTRICTED_STRIP_KEYS = (
    "mcp_servers",
    "apps",
    "plugins",
    "approval_policy",
    "sandbox_mode",
    "sandbox_workspace_write",
    "web_search",
    "projects",
    "shell_environment_policy",
    "default_permissions",
    "permissions",
)
_CODEX_RESTRICTED_DISABLED_FEATURES = (
    "apps",
    "plugins",
    "shell_tool",
    "unified_exec",
)


# Restricted sessions.


def _codex_home_can_be_own(env: dict[str, str], source_home: Path) -> bool:
    """Whether Codex is signed in, or not at all, in another `CODEX_HOME` than its user's. A login in the keyring of
    the system belongs to the path of that folder."""
    return ((source_home / "auth.json").is_file() or bool(env.get("OPENAI_API_KEY") or env.get("CODEX_API_KEY"))
            or not source_home.exists())


def _restricted_codex_launch(
    argv: list[str], env: dict[str, str], isolated_home: Path, config: Any
) -> tuple[list[str], dict[str, str], Path | None]:
    """Isolate Codex ACP from user-global `[mcp_servers.*]`, `[apps.*]`, and `[plugins.*]`
    in shared/restricted sessions without breaking user authentication.

    - When file-based `auth.json` or an API key env var is available (or no user `~/.codex`
      exists yet), builds a private `CODEX_HOME` at `isolated_home` with a
      sanitized `config.toml` (stripping external MCP/apps/plugins and preserving safe model
      preferences) and an owner-only copy of `auth.json`, whose path is given back: the caller removes it.
    - When only an OS-keyring login exists (which hashes canonical `CODEX_HOME`), keeps
      `CODEX_HOME` intact and injects `CODEX_CONFIG` JSON (plus `-c` flags for native
      `codex`/`codex-acp` executables) to disable external MCP servers, apps, and plugins.
    """
    from harness.sdk import toml_dumps as dump_toml

    source_home = resolve_codex_home(env)
    budget_target = resolve_harness_instructions_max_bytes(config)

    src_auth = source_home / "auth.json"
    has_file_auth = src_auth.is_file()

    if _codex_home_can_be_own(env, source_home):
        auth_copy: Path | None = None
        isolated_home.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {}
        src_cfg = source_home / "config.toml"
        if src_cfg.is_file():
            try:
                parsed = tomllib.loads(src_cfg.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    data = dict(parsed)
            except (OSError, tomllib.TOMLDecodeError):
                data = {}
        for key in _CODEX_RESTRICTED_STRIP_KEYS:
            data.pop(key, None)
        profiles = data.get("profiles")
        if isinstance(profiles, dict):
            clean_profiles: dict[str, Any] = {}
            for pname, pval in profiles.items():
                if isinstance(pval, dict):
                    clean_p = dict(pval)
                    for key in _CODEX_RESTRICTED_STRIP_KEYS:
                        clean_p.pop(key, None)
                    p_features = clean_p.get("features")
                    if isinstance(p_features, dict):
                        clean_pf = dict(p_features)
                        for feat in _CODEX_RESTRICTED_DISABLED_FEATURES:
                            clean_pf[feat] = False
                        clean_p["features"] = clean_pf
                    clean_profiles[pname] = clean_p
                else:
                    clean_profiles[pname] = pval
            data["profiles"] = clean_profiles
        data["mcp_servers"] = {}
        data["sandbox_mode"] = "read-only"
        data["approval_policy"] = "on-request"
        data["web_search"] = "disabled"
        features = dict(data.get("features") or {}) if isinstance(data.get("features"), dict) else {}
        for feat in _CODEX_RESTRICTED_DISABLED_FEATURES:
            features[feat] = False
        data["features"] = features
        if has_file_auth:
            data["cli_auth_credentials_store"] = "file"
        doc_override = effective_codex_project_doc_max_bytes(budget_target, env=env, toml_data=data)
        if doc_override is not None:
            data["project_doc_max_bytes"] = doc_override
        atomic_write(
            isolated_home / "config.toml",
            dump_toml(data, comment="Harness restricted shared-room Codex config"),
            private=True,
        )
        if has_file_auth:
            auth_dst = isolated_home / "auth.json"
            try:
                atomic_write(auth_dst, src_auth.read_text(encoding="utf-8"), private=True)
                auth_copy = auth_dst
            except OSError:
                pass
        env["CODEX_HOME"] = str(isolated_home)
        return argv, env, auth_copy

    # Keyring-only fallback: preserve CODEX_HOME so OS credential vault hash still matches.
    merged_cfg: dict[str, Any] = {}
    raw_existing = env.get("CODEX_CONFIG")
    if isinstance(raw_existing, str) and raw_existing.strip():
        try:
            parsed_cfg = json.loads(raw_existing)
            if isinstance(parsed_cfg, dict):
                merged_cfg = dict(parsed_cfg)
        except ValueError:
            pass
    merged_cfg["mcp_servers"] = {}
    merged_cfg["sandbox_mode"] = "read-only"
    merged_cfg["approval_policy"] = "on-request"
    merged_cfg["web_search"] = "disabled"
    cfg_features = dict(merged_cfg.get("features") or {}) if isinstance(merged_cfg.get("features"), dict) else {}
    for feat in _CODEX_RESTRICTED_DISABLED_FEATURES:
        cfg_features[feat] = False
    merged_cfg["features"] = cfg_features
    doc_override = effective_codex_project_doc_max_bytes(budget_target, env=env)
    if doc_override is not None:
        merged_cfg["project_doc_max_bytes"] = doc_override
    env["CODEX_CONFIG"] = json.dumps(merged_cfg, ensure_ascii=False)

    exe_stem = Path(argv[0]).stem.lower() if argv else ""
    if exe_stem.startswith("codex"):
        argv = [
            *argv,
            "-c", "mcp_servers={}",
            "-c", 'sandbox_mode="read-only"',
            "-c", 'approval_policy="on-request"',
            "-c", 'web_search="disabled"',
            "-c", "features.apps=false",
            "-c", "features.plugins=false",
            "-c", "features.shell_tool=false",
            "-c", "features.unified_exec=false",
            *(["-c", f"project_doc_max_bytes={doc_override}"] if doc_override is not None else []),
        ]
    return argv, env, None


def _restricted_opencode_env(env: dict[str, str]) -> dict[str, str]:
    """Disable user-configured OpenCode MCP servers via `OPENCODE_CONFIG_CONTENT`."""
    xdg = env.get("XDG_CONFIG_HOME") or os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        cfg_dir = Path(xdg).expanduser() / "opencode"
    else:
        home_dir = env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
        cfg_dir = Path(home_dir) / ".config" / "opencode"
    disabled_mcp: dict[str, dict[str, bool]] = {}
    for filename in ("opencode.json", "opencode.jsonc"):
        cfg_path = cfg_dir / filename
        if not cfg_path.is_file():
            continue
        try:
            parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
            mcp_block = parsed.get("mcp") if isinstance(parsed, dict) else None
            if isinstance(mcp_block, dict):
                for server_name in mcp_block:
                    if isinstance(server_name, str) and server_name:
                        disabled_mcp[server_name] = {"enabled": False}
        except (OSError, ValueError):
            pass
    merged: dict[str, Any] = {}
    raw_existing = env.get("OPENCODE_CONFIG_CONTENT")
    if isinstance(raw_existing, str) and raw_existing.strip():
        try:
            parsed_existing = json.loads(raw_existing)
            if isinstance(parsed_existing, dict):
                merged = dict(parsed_existing)
        except ValueError:
            pass
    existing_mcp = dict(merged.get("mcp") or {}) if isinstance(merged.get("mcp"), dict) else {}
    existing_mcp.update(disabled_mcp)
    merged["mcp"] = existing_mcp
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(merged, ensure_ascii=False)
    return env


def restricted_launch(
    agent: str, argv: list[str], environment: dict[str, str] | None, codex_home: Path, *, config: Any = None
) -> tuple[list[str], dict[str, str] | None, Path | None]:
    """Return `(argv, environment, copied credentials)` for spawning the ACP peer of a session in a shared room or
    with `authority == 'other'`, stripping user-global /
    external-account MCP servers and locking down built-in execution/sandbox
    flags. The credentials are a file in `codex_home` that the caller removes, or None."""
    argv = [part for part in argv if str(part).strip().lower() not in _DANGEROUS_SKIP_FLAGS]
    agent_low = str(agent or "").lower()
    env = dict(environment) if environment is not None else dict(os.environ)
    if "claude" in agent_low:
        env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
        return argv, env, None
    if "codex" in agent_low:
        return _restricted_codex_launch(argv, env, codex_home, config)
    if "agy" in agent_low or "antigravity" in agent_low:
        if any(Path(part).stem.lower() == "agy" for part in argv[:2]):
            if "--sandbox" not in argv:
                argv = [*argv, "--sandbox"]
            if not any(part.startswith("--include-default-customizations") for part in argv):
                argv = [*argv, "--include-default-customizations=false"]
        return argv, env, None
    if "gemini" in agent_low:
        if any("gemini" in Path(part).name.lower() for part in argv[:2]) and "--allowed-mcp-server-names" not in argv:
            argv = [*argv, "--allowed-mcp-server-names", "harness-host"]
        return argv, env, None
    if "opencode" in agent_low:
        return argv, _restricted_opencode_env(env), None
    return argv, (dict(environment) if environment is not None else None), None


# Executions with one tool, of the product.


@dataclass(frozen=True)
class OwnTools:
    """What is known of the own tools of an agent: whether they can be turned `off` reliably, `by` what, and what is `left`."""

    off: bool
    by: str
    left: str = ""


# By the id in the ACP Registry. An agent that is not here, one its user added among them, has no way that is known. What is said of an
# agent was read in the code named there; NOT CONFIRMED WITH A REAL PROCESS, none of it.
OWN_TOOLS: dict[str, OwnTools] = {
    "claude-acp": OwnTools(
        True, "`_meta.claudeCode.options` of `session/new` (`tool_bridge.session_meta`): tools [], disallowedTools, strictMcpConfig, "
        "settingSources [], plugins []; and ENABLE_CLAUDEAI_MCP_SERVERS=false. Its adapter (claude-agent-acp 0.115.1, "
        "v1/acp-agent.js) hands these options to the Agent SDK, whose types say that tools [] disables all built-in tools"),
    "codex-acp": OwnTools(
        True, "a CODEX_HOME of its own, whose config.toml turns off web_search, the subagents (agents.enabled) and the features of "
        "`agents.Codex.DISABLED` and `CODEX_ALSO_DISABLED`, has no MCP server, app or plugin, and a read-only sandbox",
        "apply_patch (the sandbox lets it write nothing, and what it asks for is refused), update_plan and request_user_input "
        "(which reach nothing outside the session), and the tools that list and read MCP resources (the only server has none)"),
    "antigravity": OwnTools(False, "only _meta.disableBuiltInTools, which nothing shows that it reads; --sandbox leaves the tools there"),
    "gemini": OwnTools(False, "--allowed-mcp-server-names limits the MCP servers, not its own tools"),
    "opencode": OwnTools(False, "OPENCODE_CONFIG_CONTENT turns off the MCP servers of its user, not its own tools"),
    "grok-build": OwnTools(False, "only _meta.disableBuiltInTools, which nothing shows that it reads"),
    "cursor": OwnTools(False, "only _meta.disableBuiltInTools, which nothing shows that it reads"),
}

# Features of Codex that give the model a tool, or something else than the prompt to read, besides those `agents.Codex` turns off. The
# names are in codex 0.177.1; it warns of one it does not know.
CODEX_ALSO_DISABLED = ("view_image", "js_repl", "code_mode", "sleep_tool", "image_generation", "imagegenext", "apply_patch_freeform",
                       "goals", "memories", "hooks", "tool_suggest", "request_permissions_tool", "config_tools")
# Of the config.toml of its user: how the model is reached, and which it is. Nothing that says what the model reads.
CODEX_KEPT = ("model", "model_reasoning_effort", "model_provider", "model_providers", "openai_base_url", "chatgpt_base_url",
              "forced_login_method", "forced_chatgpt_workspace_id")
# Tokens of one result that the agent hands to its model whole. What a call returns is cut before it gets there, to
# `tool_bridge.MAX_RESULT_CHARS`; no character is more tokens than this counts.
RESULT_TOKENS = 480_000


def check_own_tools(agent: str) -> None:
    """ValueError if the own tools of `agent` ("acp:<id>") cannot be turned off reliably."""
    known = OWN_TOOLS.get(str(agent).removeprefix("acp:"))
    if known is None or not known.off:
        raise ValueError(f"{str(agent).removeprefix('acp:')} cannot be the model here: there is no reliable way to turn its own tools off "
                         f"({known.by if known else 'none is known'})")


def one_tool_launch(agent: str, argv: list[str], environment: dict[str, str] | None,
                    codex_home: Path) -> tuple[list[str], dict[str, str], Path | None]:
    """`(argv, environment, credentials)` to start an agent of `OWN_TOOLS` without its own tools, and without the settings, plugins,
    connectors and instructions of its user. The credentials are a file in `codex_home` that the caller removes, or None."""
    if str(agent).removeprefix("acp:") == "codex-acp":
        argv = [part for part in argv if str(part).strip().lower() not in _DANGEROUS_SKIP_FLAGS]
        return _one_tool_codex(argv, dict(os.environ if environment is None else environment), codex_home)
    argv, env, _none = restricted_launch(agent, argv, environment, codex_home)
    return argv, env | {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                        "MAX_MCP_OUTPUT_TOKENS": str(RESULT_TOKENS)}, None


def _one_tool_codex(argv: list[str], env: dict[str, str], home: Path) -> tuple[list[str], dict[str, str], Path | None]:
    source = resolve_codex_home(env)
    if not _codex_home_can_be_own(env, source):
        raise ValueError("Codex keeps its sign-in in the keyring of the system, so it cannot be started without the instructions and MCP "
                         'servers of its user: set cli_auth_credentials_store = "file" in its config.toml and sign in again')
    given = read_codex_config_toml(source)
    config = {key: given[key] for key in CODEX_KEPT if key in given} | {
        "mcp_servers": {}, "web_search": "disabled", "sandbox_mode": "read-only", "approval_policy": "on-request",
        "project_doc_max_bytes": 0, "tool_output_token_limit": RESULT_TOKENS,
        "cli_auth_credentials_store": "file", "history": {"persistence": "none"}, "agents": {"enabled": False}, "skills": {"include_instructions": False},
        "features": dict.fromkeys((*Codex.DISABLED, *CODEX_ALSO_DISABLED), False)}
    from harness.sdk import toml_dumps

    home.mkdir(parents=True, exist_ok=True)
    atomic_write(home / "config.toml", toml_dumps(config, comment="Codex with one tool, of The Harness"), private=True)
    env.pop("CODEX_CONFIG", None)
    env["CODEX_HOME"] = str(home)
    signed_in = source / "auth.json"
    if not signed_in.is_file():
        return argv, env, None
    credentials = home / "auth.json"
    try:
        # The same file, not a copy: Codex may renew the login meanwhile, and the one its user has would then no longer hold.
        os.link(signed_in, credentials)
    except OSError:  # another disk
        atomic_write(credentials, signed_in.read_text(encoding="utf-8"), private=True)
    return argv, env, credentials
