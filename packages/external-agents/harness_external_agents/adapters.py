"""What is particular to one external agent that speaks ACP. `Adapter` is one of which nothing is known but the protocol; each other class here is an agent that has a way
of its own for something that the protocol does not say. Whoever starts an agent or speaks with it asks its `adapter_of`, and nothing else in the package asks which agent it is.

Standard library only."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import json
from typing import Any

from .codex_config import binary_fingerprint, binary_path, config_of, parse_version, with_project_doc_budget


class Adapter:
    """An agent that speaks ACP, and does all as the protocol says.

    `NAME` is what the id of such an agent has in it, and `PACKAGE` what it says when it starts that it is (`agentInfo.name`). `BLOBS` has the types of a `resource` with a
    `blob` that it gives to its model as what they are, each with the version since which it does. `ENDS_THE_TURN` has the ids of the options of the kind `reject_once`
    with which it does not go on."""

    NAME = PACKAGE = ""
    BLOBS: Mapping[str, str] = {}
    ENDS_THE_TURN: frozenset[str] = frozenset()

    def environment(self, argv: Sequence[str], environment: dict[str, str], model: str | None = None) -> dict[str, str]:
        """The environment in which the command is started, for a session with this model if one is chosen."""
        return environment

    def with_instructions(self, argv: list[str], environment: dict[str, str]) -> tuple[list[str], dict[str, str]]:
        """The command and the environment with which it reads as much of the instructions of a project as is set here (`instructions.max_bytes`)."""
        return argv, environment

    def with_whole_results(self, environment: dict[str, str], tokens: int) -> dict[str, str]:
        """The environment with which it hands to its model all that a call returns, up to so many tokens."""
        return environment

    def session_meta(self, tools: Iterable[str], *, kept: bool = True) -> dict[str, Any]:
        """The `_meta` of a session that is given `tools` of this host, or "*" for all: they need no permission of the agent, as the host authorizes their calls itself.
        A session that is not to be `kept` stays out of the history that the user has in the agent."""
        return {}

    def fingerprint(self, argv: Sequence[str], environment: dict[str, str]) -> tuple | None:
        """What changes when another program than its own that it uses is updated; None if it uses none."""
        return None

    def blobs(self, info: Mapping[str, Any]) -> frozenset[str]:
        """The types of a `resource` with a `blob` that it gives to its model as what they are, by what it says that it is (`agentInfo`). None of another program or
        a version that is not known."""
        version = parse_version(info.get("version")) if info.get("name") == self.PACKAGE else None
        return frozenset(kind for kind, since in self.BLOBS.items() if version is not None and version >= parse_version(since))

    def refusal(self, options: Iterable[Mapping[str, Any]]) -> str | None:
        """The option by which this one thing is not done and the agent goes on, or if it gives none, that by which it is not done this time. None if there is neither."""
        refusing = [one["optionId"] for one in options if one["kind"] == "reject_once"]
        return next((one for one in refusing if one not in self.ENDS_THE_TURN), refusing[0] if refusing else None)


class ClaudeAdapter(Adapter):
    """Claude Code by `@agentclientprotocol/claude-agent-acp`."""

    NAME, PACKAGE = "claude", "@agentclientprotocol/claude-agent-acp"
    # src/blob-resources.ts: a PDF becomes a document of the model, a type such as zip is left out. Read in the source of 0.99.0 and 0.120.1, not seen with a real model yet.
    BLOBS = {"application/pdf": "0.99.0"}

    def environment(self, argv, environment, model=None):
        """A session that is resumed gets the model of `ANTHROPIC_MODEL` before the one in the user's settings. Without it, each time it is resumed the model
        would be changed to that one and back."""
        chosen = (model or "").strip()
        return environment if chosen.lower() in ("", "default") else environment | {"ANTHROPIC_MODEL": chosen}

    def with_whole_results(self, environment, tokens):
        return environment | {"MAX_MCP_OUTPUT_TOKENS": str(tokens)}

    def session_meta(self, tools, *, kept=True):
        """`persistSession` is the option of its Agent SDK that is `--no-session-persistence`."""
        return {"claudeCode": {"options": {"allowedTools": [f"mcp__harness-host__{name}" for name in tools]} | ({} if kept else {"persistSession": False})}}


class CodexAdapter(Adapter):
    """Codex by `@agentclientprotocol/codex-acp`. It has no `BLOBS`: the base64 of any type but pictures is put into the prompt as text (src/CodexAcpClient.ts, 2.18.0)."""

    NAME, PACKAGE = "codex", "@agentclientprotocol/codex-acp"
    # Of its options two have the kind `reject_once`. With `decline`, "continue without running it", it goes on. With this one, "tell Codex what to do differently", the turn
    # ends. Which of them it gives is for Codex to say, and it can be this one alone (src/permissions/options.ts).
    ENDS_THE_TURN = frozenset({"cancel"})

    def environment(self, argv, environment, model=None):
        path = binary_path(argv, environment)
        return environment | {"CODEX_PATH": path} if path else environment

    def with_instructions(self, argv, environment):
        return with_project_doc_budget(argv, environment)

    def with_whole_results(self, environment, tokens):
        return environment | {"CODEX_CONFIG": json.dumps(config_of(environment) | {"tool_output_token_limit": tokens}, ensure_ascii=False)}

    def session_meta(self, tools, *, kept=True):
        """As the documentation of the adapter says (docs/ephemeral-sessions.md)."""
        return {} if kept else {"codex": {"ephemeral": True}}

    def fingerprint(self, argv, environment):
        return binary_fingerprint(argv, environment)


ADAPTERS = (ClaudeAdapter(), CodexAdapter())
ANY = Adapter()


def adapter_of(agent: str | None) -> Adapter:
    """By the id of an agent, `acp:<id>`, also one that the user has named (`acp:custom/<name>`)."""
    return next((one for one in ADAPTERS if one.NAME in str(agent or "").lower()), ANY)
