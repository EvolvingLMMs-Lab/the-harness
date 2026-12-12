"""Multi-turn text completion for the high level.

Chat Completions covers OpenRouter and self-hosted OpenAI-compatible servers
(vLLM, SGLang) through `openai_chat` with a `base_url`. Messages use the
harness content parts (`input_text`, `input_image`).
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPException
import json
import os
import random
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit

from harness.core.http import open_url, post_json, read_sse, redact


# The usage of model calls, one call's (ChatReply.usage, with its finish_reason) or a
# total of several (an episode's summary, a vision model's, which add a count of calls):
# tokens in and out, and the cost in US dollars when the provider reports it.
USAGE = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def add_usage(total: dict, usage: dict) -> None:
    """Add `usage` (one call's or a total) to `total`, key by key of USAGE."""
    for key, zero in USAGE.items():
        total[key] = total.get(key, zero) + type(zero)(usage.get(key) or zero)


@dataclass
class ChatReply:
    """One completion: its text, usage (USAGE and finish_reason; cost_usd None when the
    provider does not report it), the provider's response id, and the seconds the request
    took with its retries."""

    text: str
    usage: dict = field(default_factory=dict)
    response_id: str | None = None
    seconds: float = 0.0
    # Reasoning text or summary, when the provider returns one (e.g. DeepSeek, GPT-6
    # Luna on OpenRouter); for the trace and intra-turn reasoning passback when tools are used.
    reasoning: str = ""
    # Structured provider reasoning blocks (e.g. OpenRouter `reasoning_details`) preserved
    # unmodified for intra-turn multi-step tool call replay.
    reasoning_details: list | None = None
    # Structured tool calls returned when the request offered native `tools=[...]`.
    tool_calls: list[dict] = field(default_factory=list)
    # What the provider attached to the reply (the pages a web search cited: url_citation).
    annotations: list = field(default_factory=list)


# The keys of a model role (configs/models/<name>.toml: [main], [vlm], [pointer],
# [verifier]). Documentation; ChatModel reads them.
MODEL_KEYS = {
    "service": "a service of the deploy instead of a hosted model: its client config, with this role's keys on top",
    "backend": "openrouter (default), openai_chat (any OpenAI-compatible server), or acp: an agent that runs its "
               "own turns (AgentChoice), which only a conversation's agent can be",
    "agent": "acp: the agent, acp:<id> as the-harness agents list names it",
    "mode": "acp: the agent's session mode (default: the first it offers that asks before it acts)",
    "model_options": "acp: extra session/set_config_option values ({config_id: value}, e.g. context, fast, thinking)",
    "model": "the model id",
    "base_url": "openai_chat: the server's URL, e.g. http://127.0.0.1:8800/v1",
    "base_url_env": "openai_chat: environment variable holding the server URL; overrides base_url when set",
    "api_key_env": "the environment variable that holds the key (default OPENROUTER_API_KEY for openrouter)",
    "reasoning_effort": "the model provider’s reasoning option ID (effort_fields); omit to use its default",
    "max_output_tokens": "tokens per reply, reasoning included on OpenRouter (default: 16384, or 32768 for medium "
                         "and 65536 for high/xhigh/max reasoning_effort)",
    "max_tokens_key": "the request field of that limit (default max_tokens; OpenAI's newer models take "
                      "max_completion_tokens)",
    "temperature": "sampling temperature (default: the provider's)",
    "stream": "stream the reply: a dead connection shows within the read timeout while a model thinks",
    "timeout_seconds": "read timeout of one request (default 300)",
    "retries": "retries of a failed request (default 4)",
    "retry_seconds": "keep retrying transient failures until this long after the request started",
    "extra_body": "extra request fields for OpenAI-compatible servers (e.g. max_image_side)",
    "images": "false for a model that reads no images: none is sent to it (default: it reads them)",
    "prices": "{input, output}: US dollars per million tokens, for a provider that reports no cost; a spending "
              "account estimates a call's cost from them (spending.py)",
    "context_window": "maximum context window in tokens (from the provider catalog or model config), used for "
                      "proportional compaction (runtime.compact_at_share) and context-meter reporting",
    "on_demand": "written by the resolution for an on-demand service: the broker starts it first",
    "tool_calling": 'tool calling wire format: "auto" (default: native JSON tools on OpenRouter/OpenAI-compatible APIs), '
                    '"native", or "text" (legacy <python>/<done> XML blocks)',
    "supports_prefill": "true when this model/endpoint supports a trailing role='assistant' prefix message "
                        "for continuous inner-thought prefill (default: false)",
}


# Thinking tokens for providers that take a budget instead of a level.
BUDGETS = {"low": 2000, "medium": 8000, "high": 24000}

# Default max_output_tokens scaled by reasoning_effort so budget-based thinking
# providers never clamp BUDGETS[effort] and OpenRouter reasoning+output has headroom.
DEFAULT_MAX_OUTPUT_TOKENS = 16384
_EFFORT_MAX_OUTPUT_TOKENS = {
    "none": 16384,
    "minimal": 16384,
    "low": 16384,
    "medium": 32768,
    "high": 65536,
    "xhigh": 65536,
    "max": 65536,
}


def default_max_output_tokens(reasoning_effort: str | None = None) -> int:
    """Default max_output_tokens for a given reasoning_effort level."""
    key = str(reasoning_effort or "").strip().lower()
    return _EFFORT_MAX_OUTPUT_TOKENS.get(key, DEFAULT_MAX_OUTPUT_TOKENS)


def valid_effort(value):
    return isinstance(value, str) and (not value or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None)


def effort_fields(backend: str, base_url, model: str, effort, max_tokens: int) -> dict:
    """The request fields that set `effort` (none, low, medium, high) for this provider,
    each in the field its API reads; {} when unset. OpenAI, Gemini, Ollama and other
    OpenAI-compatible servers take OpenAI's reasoning_effort."""
    if not effort:
        return {}
    if backend == "openrouter":
        return {"reasoning": {"enabled": False} if effort == "none" else {"effort": effort}}
    host = str(base_url or "")
    budget = max(1024, min(BUDGETS.get(effort, 0), max_tokens - 1024))
    if "anthropic.com" in host:
        # Its OpenAI-compatible endpoint ignores reasoning_effort; thinking takes a budget.
        return {"thinking": {"type": "disabled"} if effort == "none" else {"type": "enabled", "budget_tokens": budget}}
    if "dashscope" in host:
        return {"enable_thinking": False} if effort == "none" else {"enable_thinking": True, "thinking_budget": budget}
    if "bigmodel.cn" in host or "z.ai" in host:
        return {"thinking": {"type": "disabled" if effort == "none" else "enabled"}}
    if "deepseek.com" in host:
        # Levels low, high and max; thinking is a switch of its own.
        return {"thinking": {"type": "disabled"}} if effort == "none" else {
            "thinking": {"type": "enabled"}, "reasoning_effort": "high" if effort == "medium" else effort}
    if "moonshot" in host:
        if "k3" in model:
            return {} if effort == "none" else {"reasoning_effort": "low" if effort == "low" else "high"}
        return {"thinking": {"type": "disabled" if effort == "none" else "enabled"}}
    if "x.ai" in host:
        # Grok takes low or high, on the models that accept it.
        return {} if effort == "none" else {"reasoning_effort": "low" if effort == "low" else "high"}
    return {"reasoning_effort": effort}


def effort_levels(backend: str, base_url, model: str) -> list:
    """The effort levels a provider's API tells apart for `model`, where its catalog does not
    say (a gateway's catalog names each model's own): the levels effort_fields sends as
    different requests there. [] where nothing is known of the endpoint (a server on this
    computer, an endpoint of the user's own): its models say in the model list what they take."""
    host = str(base_url or "")
    if backend == "openrouter" or not host or "localhost" in host or "127.0.0.1" in host:
        return []
    if "anthropic.com" in host or "dashscope" in host:
        return ["none", "low", "medium", "high"]       # thinking off, or a budget of each size
    if "bigmodel.cn" in host or "z.ai" in host:
        return ["none", "high"]                          # thinking is a switch
    if "deepseek.com" in host:
        return ["none", "low", "high", "max"]
    if "moonshot" in host:
        return ["low", "high"] if "k3" in model else ["none", "high"]
    if "x.ai" in host:
        return ["low", "high"]
    if "openai.com" in host or "googleapis.com" in host:
        return ["low", "medium", "high"]                 # OpenAI's reasoning_effort
    return []


CHAT_COMPLETIONS = "/chat/completions"


def chat_url(provider, base_url):
    """The Chat Completions URL of a model config (backend, base_url)."""
    if provider == "openrouter" and not base_url:
        return "https://openrouter.ai/api/v1/chat/completions"
    if not base_url:
        raise ValueError("openai_chat requires base_url")
    root = base_url.rstrip("/")
    if root.endswith(CHAT_COMPLETIONS):
        return root
    return root + CHAT_COMPLETIONS


def chat_part(part):
    if part["type"] == "input_text":
        return {"type": "text", "text": part["text"]}
    if part["type"] == "input_image":
        return {"type": "image_url", "image_url": {"url": part["image_url"]}}
    raise ValueError(f"Unsupported content part: {part['type']}")


BUILT_IN = ("openrouter", "openai_chat")


def uses_native_tools_config(main: dict | None, runtime: dict | None = None) -> bool:
    """SSOT decision for whether a model/runtime config uses native OpenAI `tools=[...]`
    instead of XML `<python>`/`<done>` text blocks."""
    if isinstance(runtime, dict) and runtime.get("mode", "program") == "direct":
        return False
    if not isinstance(main, dict):
        return False
    provider = str(main.get("backend", "openrouter") or "openrouter")
    if provider not in BUILT_IN:
        return False
    mode = str(main.get("tool_calling") or "auto").strip().lower()
    if mode == "text":
        return False
    if mode == "native":
        return True
    return bool(main.get("model"))
# Prompt caching. Most providers cache the prefix of a request by themselves; those here
# cache up to a mark (OpenRouter: Anthropic's models and Alibaba's Qwen). The request
# marks the system prompt and the last part of its last message, so that what a call read
# the next one reads from the cache as long as the conversation only grows.
CACHE_MARK = {"type": "ephemeral"}


def marks_cache(model: str) -> bool:
    return model.startswith("anthropic/") or "qwen" in model.lower()


def supports_mid_conversation_system(provider: str, base_url: str | None, model: str) -> bool:
    """Whether this provider/model wire protocol accepts chronological ``role: "system"``
    messages after message #0 (preserving message #0 immutability for KV cache).

    Anthropic Messages, Google Gemini, Gemma, and Mistral strict templates reject
    mid-conversation ``role: "system"`` and require folding into the adjacent user turn.
    OpenAI, DeepSeek, xAI/Grok, Qwen, Moonshot/Kimi, Zhipu/GLM, and standard OpenAI-compatible
    chat servers accept mid-conversation ``role: "system"`` natively.
    """
    low_model = str(model or "").strip().lower()
    low_url = str(base_url or "").strip().lower()
    if "anthropic.com" in low_url or "googleapis.com" in low_url:
        return False
    if low_model.startswith(("anthropic/", "claude", "google/", "gemini", "gemma", "mistral", "mistralai/")):
        return False
    if "/claude" in low_model or "/gemini" in low_model or "/gemma" in low_model or "/mistral" in low_model:
        return False
    return True


def _fold_mid_system_into_user(converted: list[dict], *, has_initial_system: bool) -> list[dict]:
    """Fold any mid-conversation ``role: "system"`` messages (index > 0 when initial system
    exists) into the immediately following ``role: "user"`` message, merging consecutive user
    messages cleanly while keeping message #0 untouched."""
    start = 1 if (has_initial_system and converted and converted[0].get("role") == "system") else 0
    out: list[dict] = list(converted[:start])
    pending_sys: list[str] = []

    def _as_parts(content) -> list[dict]:
        if isinstance(content, list):
            return list(content)
        if isinstance(content, str) and content:
            return [{"type": "text", "text": content}]
        return []

    def _prepend_sys_to_user(user_entry: dict, sys_texts: list[str]) -> dict:
        prefix = "[Current context]\n" + "\n\n".join(sys_texts)
        content = user_entry.get("content")
        if isinstance(content, str):
            text = f"{prefix}\n\n---\n\n{content}" if content else prefix
            return {**user_entry, "content": text}
        if isinstance(content, list):
            return {
                **user_entry,
                "content": [{"type": "text", "text": prefix + "\n\n---"}, *content],
            }
        return {**user_entry, "content": prefix}

    def _append_user(entry: dict) -> None:
        if len(out) > start and out[-1].get("role") == "user":
            prev = out[-1]
            prev_c, cur_c = prev.get("content"), entry.get("content")
            if isinstance(prev_c, str) and isinstance(cur_c, str):
                joined = f"{prev_c}\n\n{cur_c}" if (prev_c and cur_c) else (prev_c or cur_c)
                out[-1] = {**prev, "content": joined}
            else:
                out[-1] = {**prev, "content": [*_as_parts(prev_c), *_as_parts(cur_c)]}
            return
        out.append(entry)

    for entry in converted[start:]:
        role = entry.get("role")
        if role == "system":
            content = entry.get("content")
            if isinstance(content, str):
                txt = content.strip()
            elif isinstance(content, list):
                txt = "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict)).strip()
            else:
                txt = ""
            if txt:
                pending_sys.append(txt)
            continue
        if role == "user":
            if pending_sys:
                entry = _prepend_sys_to_user(entry, pending_sys)
                pending_sys = []
            _append_user(entry)
            continue
        if pending_sys:
            _append_user({"role": "user", "content": "[Current context]\n" + "\n\n".join(pending_sys)})
            pending_sys = []
        out.append(entry)
    if pending_sys:
        _append_user({"role": "user", "content": "[Current context]\n" + "\n\n".join(pending_sys)})
    return out


class AgentChoice:
    """An agent chosen where a model is chosen (Claude Code, Codex, any other that speaks ACP).
    It runs its own turns with its own prompt and tools (extensions.py conversation_runner), so
    it is never called as a model; this says which one it is and that it runs under its user's
    own plan (spending.py)."""

    provider = backend = "acp"
    plan = True
    base_url = None
    streams_text = uses_native_tools = False

    def __init__(self, config: dict):
        self.model = config["model"]
        self.agent = config.get("agent")
        self.reasoning_effort = config.get("reasoning_effort")
        self.context_window = config.get("context_window")
        self.prices: dict = {}

    def complete(self, *_args, **_options):
        raise ValueError(f"{str(self.agent or 'this agent').removeprefix('acp:')} works on its own and cannot be "
                         "called as a model: choose a model with an API key or a local one")

    def close(self) -> None:
        pass


def chat_model(config: dict):
    """What the role `config` (MODEL_KEYS) names: a ChatModel, or the AgentChoice of an agent."""
    return AgentChoice(config) if config.get("backend") == "acp" else ChatModel(config)


class ChatModel:
    """A Chat Completions client for one model role (MODEL_KEYS): OpenRouter or an
    OpenAI-compatible server. The openrouter backend needs its key in the environment;
    `transport` replaces the HTTP call (tests)."""

    def __init__(self, config: dict, transport=None):
        self.provider = config.get("backend", "openrouter")
        if self.provider not in BUILT_IN:
            raise ValueError(f"{str(config.get('agent') or self.provider).removeprefix('acp:')} works on its own and "
                             "cannot be called as a model: choose a model with an API key or a local one")
        self.model = config["model"]
        # A URL in base_url_env is resolved with the agent (config/agent.py _role).
        self.base_url = config.get("base_url")
        if self.provider == "openai_chat" and not self.base_url:
            named = config.get("base_url_env")
            raise ValueError(f"openai_chat requires base_url.{f' Set {named}.' if named else ''}")
        # A self-hosted model placed on demand is started by the deploy's broker first.
        self.on_demand = config.get("on_demand")
        # What a call is estimated to cost where the provider reports none (spending.py).
        self.prices = dict(config.get("prices") or {})
        raw_win = config.get("context_window")
        self.context_window = (
            int(raw_win)
            if isinstance(raw_win, (int, float)) and not isinstance(raw_win, bool) and int(raw_win) > 0
            else None
        )
        self.url = chat_url(self.provider, self.base_url)
        self.timeout = float(config.get("timeout_seconds", 300.0))
        self.reasoning_effort = config.get("reasoning_effort")
        raw_max = config.get("max_output_tokens")
        if raw_max is None or raw_max == "" or isinstance(raw_max, bool):
            self.max_output_tokens = default_max_output_tokens(self.reasoning_effort)
        else:
            parsed_max = int(raw_max)
            self.max_output_tokens = (
                parsed_max if parsed_max > 0 else default_max_output_tokens(self.reasoning_effort)
            )
        self.max_tokens_key = str(config.get("max_tokens_key") or "max_tokens")
        self.temperature = config.get("temperature")
        self.retries = int(config.get("retries", 4))
        # Keep retrying transient failures until this many seconds have passed since the
        # request started (at least `retries` times). The environment does not advance while
        # the model is being called, so waiting out an outage costs wall time only.
        self.retry_seconds = config.get("retry_seconds")
        self.retry_seconds = None if self.retry_seconds is None else float(self.retry_seconds)
        # Extra request fields for OpenAI-compatible servers (e.g. max_image_side for serve_vlm.py).
        self.extra_body = dict(config.get("extra_body") or {})
        # Streaming keeps bytes flowing while a reasoning model thinks; some networks reset
        # a connection that stays silent for minutes waiting for a non-streamed reply.
        self.stream = bool(config.get("stream", False))
        # Set to True after a strict openai_chat gateway rejects stream_options so subsequent
        # calls on this instance omit it without incurring an extra failed round trip.
        self._omit_stream_options = False
        self.supports_prefill = bool(config.get("supports_prefill", False))
        raw_tc = str(config.get("tool_calling") or "auto").strip().lower()
        if raw_tc not in ("auto", "native", "text"):
            raise ValueError(f"tool_calling must be 'auto', 'native', or 'text', got {raw_tc!r}")
        self.tool_calling = raw_tc
        self.transport = transport or (sse_transport if self.stream else urllib_transport)
        key_env = config.get("api_key_env") or ("OPENROUTER_API_KEY" if self.provider == "openrouter" else None)
        self._api_key = os.environ.get(key_env) if key_env else None
        if self.provider == "openrouter" and not self._api_key:
            raise ValueError(f"Set {key_env} before selecting the openrouter backend")

    @property
    def uses_native_tools(self) -> bool:
        """Whether this model should receive OpenAI-format `tools=[...]` instead of XML tags."""
        return uses_native_tools_config({
            "backend": self.provider,
            "model": self.model,
            "tool_calling": self.tool_calling,
        })

    def payload(self, system: str, messages: list[dict], *, tools: list[dict] | None = None) -> dict:
        """The request body: `system` and the harness messages as chat messages, optional
        OpenAI-format `tools`, intra-turn `tool_calls`/`reasoning_details` passback, the output
        limit and extra_body fields, and on OpenRouter usage accounting and reasoning."""
        # Some models take no system message; an empty one is left out.
        use_cache_marks = (
            self.provider == "openrouter" or urlsplit(self.url).hostname == "openrouter.ai"
        ) and marks_cache(self.model)
        converted = [{"role": "system", "content": system}] if system else []
        for message in messages:
            role = message["role"]
            content = message.get("content")
            if content is None:
                entry = {"role": role, "content": None}
            elif isinstance(content, str):
                entry = {"role": role, "content": content}
            else:
                parts = [chat_part(part) for part in content]
                # Drop empty text blocks (e.g. an empty ambient footer) when other parts exist,
                # so strict OpenAI-compatible gateways and Anthropic cache marks never see "".
                non_empty = [p for p in parts if not (p.get("type") == "text" and p.get("text") == "")]
                if non_empty:
                    parts = non_empty
                # Flatten text-only part lists to a plain string when part-level cache_control
                # marks are not needed, maximizing compatibility with strict OpenAI gateways.
                if not use_cache_marks and parts and all(p.get("type") == "text" for p in parts):
                    entry = {"role": role, "content": "\n\n".join(p["text"] for p in parts)}
                elif not use_cache_marks and not parts:
                    entry = {"role": role, "content": ""}
                else:
                    entry = {"role": role, "content": parts}
            if role == "assistant":
                if message.get("tool_calls"):
                    entry["tool_calls"] = message["tool_calls"]
                if message.get("reasoning_details"):
                    entry["reasoning_details"] = message["reasoning_details"]
                elif message.get("reasoning_content"):
                    entry["reasoning_content"] = message["reasoning_content"]
            elif role == "tool":
                if message.get("tool_call_id"):
                    entry["tool_call_id"] = message["tool_call_id"]
                if message.get("name"):
                    entry["name"] = message["name"]
            converted.append(entry)
        if not supports_mid_conversation_system(self.provider, self.base_url, self.model):
            converted = _fold_mid_system_into_user(converted, has_initial_system=bool(system))
        if use_cache_marks:
            targets = [converted[0]] if system else []
            # Never convert a `role: "tool"` message's string content into list-of-parts
            # (some upstream providers require string content on tool results).
            last_markable = next(
                (m for m in reversed(converted) if m.get("role") in ("user", "assistant") and m.get("content")),
                None,
            )
            if last_markable is not None and last_markable not in targets:
                targets.append(last_markable)
            for message in targets:
                if isinstance(message["content"], str):
                    message["content"] = [{"type": "text", "text": message["content"]}]
                if isinstance(message["content"], list) and message["content"]:
                    message["content"][-1] = {**message["content"][-1], "cache_control": CACHE_MARK}
        payload = {"model": self.model, "messages": converted, self.max_tokens_key: self.max_output_tokens,
                   **self.extra_body}
        if tools:
            payload["tools"] = list(tools)
        if self.stream:
            payload["stream"] = True
            if self.provider == "openai_chat" and not self._omit_stream_options:
                payload.setdefault("stream_options", {"include_usage": True})
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.provider == "openrouter":
            payload["usage"] = {"include": True}
        payload.update(effort_fields(self.provider, self.base_url, self.model, self.reasoning_effort,
                                     self.max_output_tokens))
        return payload

    def close(self) -> None:
        """Let go of what the transport holds (nothing for HTTP)."""
        close = getattr(self.transport, "close", None)
        if callable(close):
            close()

    @property
    def streams_text(self) -> bool:
        """Whether complete() can hand over the reply's text as it streams (on_text)."""
        return self.stream and self.transport is sse_transport or bool(getattr(self.transport, "streams_text", False))

    def complete(self, system: str, messages: list[dict], on_text=None, *,
                 cancellation=None, tools: list[dict] | None = None) -> ChatReply:
        """One completion of `messages` under `system`, starting an on-demand service through
        the broker first. Failed requests are retried (`retries` times, or until
        `retry_seconds` have passed), except client errors other than HTTP 429; the last
        failure is raised as a RuntimeError. When it streams (streams_text), `on_text(kind,
        text)` gets each piece of the reply ("text") and of its reasoning ("reasoning") as
        it comes. A cancellation closes built-in transports and stops retries."""
        if cancellation is not None:
            cancellation.check()
        if self.on_demand:
            from harness.services.broker import ensure

            ensure({"on_demand": self.on_demand})
        payload = self.payload(system, messages, tools=tools)
        auto_stream_options = (
            self.stream
            and self.provider == "openai_chat"
            and not self._omit_stream_options
            and "stream_options" not in self.extra_body
            and "stream_options" in payload
        )
        headers = {"authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        # Explicit OpenRouter backends include relays; compatible clients can also
        # target OpenRouter directly. Match the hostname, never URL substrings.
        if self.provider == "openrouter" or urlsplit(self.url).hostname == "openrouter.ai":
            headers.update({"http-referer": "https://harness.lmms-lab.com/",
                            "x-openrouter-title": "the-harness"})
        started = time.perf_counter()
        last_error = None
        # A completion has no side effects, so transient provider failures may be retried.
        attempt = 0
        immediate_retry = False
        while True:
            if immediate_retry:
                immediate_retry = False
            elif attempt:
                waited = time.perf_counter() - started
                if attempt > self.retries and (self.retry_seconds is None or waited >= self.retry_seconds):
                    raise last_error
                delay = min(2 ** (attempt - 1) * 5, 30 if self.retry_seconds is None else 60) * random.uniform(0.8, 1.2)
                if cancellation is None:
                    time.sleep(delay)
                else:
                    cancellation.event.wait(delay)
            if cancellation is not None:
                cancellation.check()
            attempt += 1
            try:
                body = self.transport(self.url, headers, payload, self.timeout,
                                      **({"cancellation": cancellation} if cancellation is not None
                                         and (self.transport in (sse_transport, urllib_transport)
                                              or getattr(self.transport, "cancellable", False)) else {}),
                                      **({"on_text": on_text} if on_text is not None and self.streams_text else {}))
            except Exception as error:
                if cancellation is not None:
                    cancellation.check()
                error_text = str(error)
                if (
                    auto_stream_options
                    and ("Provider HTTP 400" in error_text or "Provider HTTP 422" in error_text)
                    and _is_stream_options_rejected(error_text)
                ):
                    self._omit_stream_options = True
                    auto_stream_options = False
                    payload = {k: v for k, v in payload.items() if k != "stream_options"}
                    attempt -= 1
                    immediate_retry = True
                    continue
                last_error = RuntimeError(redact(error_text, self._api_key))
                if getattr(error, "retryable", True) is False:
                    raise last_error from None
                if "Provider HTTP 4" in error_text and "HTTP 429" not in error_text:
                    raise last_error from None  # a client error will not pass on retry
                continue
            if isinstance(body, dict) and body.get("error"):
                detail = body["error"]
                text = detail.get("message", str(detail)) if isinstance(detail, dict) else str(detail)
                if auto_stream_options and _is_stream_options_rejected(str(detail)):
                    self._omit_stream_options = True
                    auto_stream_options = False
                    payload = {k: v for k, v in payload.items() if k != "stream_options"}
                    attempt -= 1
                    immediate_retry = True
                    continue
                last_error = RuntimeError(f"{self.provider} error: {redact(text, self._api_key)}")
                continue
            choices = body.get("choices") or []
            if len(choices) != 1:
                last_error = ValueError(f"Expected one completion choice, got {len(choices)}")
                continue
            message = choices[0].get("message") or {}
            usage = body.get("usage") or {}
            raw_tool_calls = message.get("tool_calls") or []
            structured_calls = _normalize_tool_calls(raw_tool_calls) if tools else []
            raw_text = message.get("content") or ""
            text_out = raw_text if tools else (raw_text + _tool_blocks(raw_tool_calls))
            reasoning_text = message.get("reasoning") or message.get("reasoning_content") or ""
            raw_details = message.get("reasoning_details")
            reasoning_details = list(raw_details) if isinstance(raw_details, list) and raw_details else None
            resolved_window = usage.get("context_window") or self.context_window
            return ChatReply(
                text=text_out,
                reasoning=reasoning_text,
                reasoning_details=reasoning_details,
                tool_calls=structured_calls,
                annotations=list(message.get("annotations") or ()),
                usage={"input_tokens": usage.get("prompt_tokens", 0),
                       "output_tokens": usage.get("completion_tokens", 0),
                       "cost_usd": usage.get("cost"),
                       "finish_reason": choices[0].get("finish_reason"),
                       # What of the input came from the provider's cache, where it says.
                       **({"cached_tokens": usage["prompt_tokens_details"]["cached_tokens"]}
                          if (usage.get("prompt_tokens_details") or {}).get("cached_tokens") is not None else {}),
                       **({"context_tokens": int(usage["context_tokens"])}
                          if usage.get("context_tokens") is not None else {}),
                       **({"context_window": int(resolved_window)} if resolved_window else {})},
                response_id=body.get("id"),
                seconds=time.perf_counter() - started,
            )


_STREAM_OPTIONS_REJECTED = re.compile(r"stream_options|include_usage", re.IGNORECASE)


def _is_stream_options_rejected(detail: str) -> bool:
    """Whether an error message indicates the endpoint rejected `stream_options`."""
    return bool(_STREAM_OPTIONS_REJECTED.search(detail or ""))


# Context-window overflow error detection (SSOT across TaskRun, Session, and onboarding).
_CONTEXT_OVERFLOW_PATTERNS = (
    re.compile(r"maximum context length is\s+(\d[\d,]*)\s+tokens", re.IGNORECASE),
    re.compile(r"context(?:_length_exceeded| length exceeded| window exceeded| limit exceeded)", re.IGNORECASE),
    re.compile(r"prompt is too long(?::\s*[\d,]+\s+tokens\s*>\s*(\d[\d,]*)\s+maximum)?", re.IGNORECASE),
    re.compile(r"exceeds the (?:model'?s )?(?:maximum )?(?:context|token|input) (?:length|window|limit)(?:[^0-9]{0,20}(\d[\d,]*))?", re.IGNORECASE),
    re.compile(r"input token count(?:\s*\(\d[\d,]*\))?\s+exceeds the maximum number of tokens(?: allowed)?\s*\(?(\d[\d,]*)\)?", re.IGNORECASE),
    re.compile(r"request too large.*?(?:limit|max(?:imum)?)\s*(?:is|of|:)?\s*(\d[\d,]*)\s*tokens", re.IGNORECASE),
    re.compile(r"too many (?:input )?tokens", re.IGNORECASE),
)
_CONTEXT_LIMIT_FALLBACK_PATTERNS = (
    re.compile(r"(?:maximum context length|context window|context limit|token limit)\s*(?:is|of|:)?\s*(\d[\d,]*)", re.IGNORECASE),
    re.compile(r">\s*(\d[\d,]*)\s+maximum", re.IGNORECASE),
)


def parse_context_overflow_limit(error) -> int | None:
    """If `error` (exception or string) reports a provider context-length limit, return
    that maximum token count; otherwise None."""
    text = " ".join(str(error or "").split())
    if not text:
        return None
    for pat in (*_CONTEXT_OVERFLOW_PATTERNS, *_CONTEXT_LIMIT_FALLBACK_PATTERNS):
        match = pat.search(text)
        if match and match.lastindex:
            raw = (match.group(1) or "").replace(",", "").strip()
            if raw.isdigit():
                val = int(raw)
                if val >= 1024:
                    return val
    return None


def is_context_overflow(error) -> bool:
    """Whether `error` (exception or message) indicates the request exceeded the model's
    context window (HTTP 400 / 413 prompt-too-long or context_length_exceeded)."""
    text = " ".join(str(error or "").split())
    if not text:
        return False
    return any(pat.search(text) for pat in _CONTEXT_OVERFLOW_PATTERNS)


# DeepSeek models sometimes answer with a tool call of the provider's own where the text
# should hold the block (finish_reason "tool_calls", no tools offered): in one run two calls ran nothing so, one
# reply prose only and one empty. A call named for a block (python, or a name with python, code or exec in it)
# is read as that block, its program the one text argument.
_TOOL_KINDS = ("python", "verify", "finish", "action", "wait", "answer")
_TOOL_ARGUMENTS = ("code", "program", "source", "script", "python", "input", "content", "text", "claim", "result")


def _normalize_tool_calls(calls) -> list[dict]:
    """Normalize provider tool_calls into standard OpenAI replay shape (`id`, `type`, `function`)."""
    out: list[dict] = []
    for idx, call in enumerate(calls or ()):
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments")
        if isinstance(raw_args, str):
            args_str = raw_args
        elif raw_args is None:
            args_str = "{}"
        else:
            args_str = json.dumps(raw_args, ensure_ascii=False)
        call_id = str(call.get("id") or f"call_{idx}")
        out.append({
            "id": call_id,
            "type": str(call.get("type") or "function"),
            "function": {"name": name, "arguments": args_str},
        })
    return out


def _tool_blocks(calls) -> str:
    """Native tool calls of a reply as the blocks they name, after its text."""
    blocks = []
    for call in calls or []:
        function = (call or {}).get("function") or {}
        name = str(function.get("name") or "").strip()
        body = function.get("arguments")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except ValueError:
                pass
        if isinstance(body, dict):
            texts = [body[key] for key in _TOOL_ARGUMENTS if isinstance(body.get(key), str)]
            others = [value for value in body.values() if isinstance(value, str)]
            body = texts[0] if texts else others[0] if len(others) == 1 else json.dumps(body)
        kind = (name if name in _TOOL_KINDS else
                "python" if re.search(r"python|code|exec", name, re.IGNORECASE) else name or "python")
        program = str(body if body is not None else "").strip("\n")
        blocks.append(f"\n<{kind}>\n{program}\n</{kind}>")
    return "".join(blocks)


def urllib_transport(url, headers, payload, timeout, *, cancellation=None):
    """POST a chat completion and return the provider's response."""
    with _provider_errors():
        return post_json(url, payload, headers, timeout, **({"cancellation": cancellation} if cancellation else {}))


def sse_transport(url, headers, payload, timeout, on_text=None, *, cancellation=None):
    """POST a streamed chat completion and assemble the chunks into the non-streamed
    response shape. `timeout` bounds each read, so keep-alive comments reset it.
    `on_text(kind, text)` gets each piece as it comes (ChatModel.complete)."""
    options = {"cancellation": cancellation} if cancellation is not None else {}
    with _provider_errors(), open_url(url, payload, headers, timeout, **options) as response:
        return _read_sse(response, on_text)


@contextmanager
def _provider_errors():
    """A failed request as a RuntimeError that says what the provider answered."""
    try:
        yield
    except HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:2000]
        hint = {
            401: "Check the selected provider's API key and endpoint, then retry.",
            403: "Check that your account has access to the selected model and endpoint.",
            429: "Wait before retrying, or check the provider's rate limit and remaining quota.",
        }.get(error.code, "The provider is temporarily unavailable; retry later." if error.code >= 500 else "")
        raise RuntimeError(f"Provider HTTP {error.code}: {detail}" + (f"\n{hint}" if hint else "")) from error
    except (OSError, HTTPException) as error:
        raise RuntimeError(f"Provider request failed: {getattr(error, 'reason', error)}\n"
                           "Check the model endpoint and network connection, then retry.") from error


def _merge_reasoning_details(acc: list[dict], incoming) -> None:
    """Assemble streamed OpenRouter `delta.reasoning_details` items into full blocks."""
    if not isinstance(incoming, list):
        return
    for item in incoming:
        if not isinstance(item, dict):
            continue
        idx = item.get("index")
        if (acc and idx is not None and acc[-1].get("index") == idx
                and acc[-1].get("type") == item.get("type")):
            prev = acc[-1]
            for key in ("text", "summary", "data"):
                if key in item and isinstance(item[key], str):
                    prev[key] = (prev.get(key) or "") + item[key]
            for key, value in item.items():
                if key not in ("text", "summary", "data") and value is not None:
                    prev[key] = value
        else:
            acc.append(dict(item))


def _read_sse(lines, on_text=None):
    response_id, usage = None, None
    content, reasoning = [], []
    reasoning_details: list[dict] = []
    annotations: list = []
    finish = None
    # Native tool calls, by index: id, type, name and streamed argument fragments.
    tools = {}
    for event, data in read_sse(lines):
        if event is None:
            # ": keep-alive" comments, which a provider sends while the model has not
            # begun: on_text hears of them as an empty piece, so a caller can cut off a
            # reply that has not started (runtime/conversation.py).
            if on_text is not None:
                on_text("", "")
            continue
        data = data.strip()
        if not data:
            if on_text is not None:
                on_text("", "")
            continue
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError as err:
            raise OSError(f"stream returned truncated JSON chunk: {err}") from err
        if chunk.get("error"):
            return {"error": chunk["error"]}
        response_id = response_id or chunk.get("id")
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            text_piece = delta.get("content") or ""
            reason_piece = delta.get("reasoning") or delta.get("reasoning_content") or ""
            content.append(text_piece)
            reasoning.append(reason_piece)
            _merge_reasoning_details(reasoning_details, delta.get("reasoning_details"))
            for ann_source in (delta.get("annotations"), choice.get("annotations")):
                if isinstance(ann_source, list):
                    annotations.extend(ann_source)
            for piece in delta.get("tool_calls") or []:
                tool = tools.setdefault(
                    piece.get("index", 0),
                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                )
                if piece.get("id"):
                    tool["id"] = str(piece["id"])
                if piece.get("type"):
                    tool["type"] = str(piece["type"])
                function = piece.get("function") or {}
                tool["function"]["name"] += function.get("name") or ""
                arguments = function.get("arguments")
                if arguments is not None:
                    tool["function"]["arguments"] += (
                        arguments if isinstance(arguments, str) else json.dumps(arguments)
                    )
            if on_text is not None:
                for kind, piece in (("reasoning", reason_piece), ("text", text_piece)):
                    if piece:
                        on_text(kind, piece)
            finish = choice.get("finish_reason") or finish
    if finish is None:
        # The connection closed before the completion finished (the provider dropped the
        # stream): a transport failure to retry, not an empty reply.
        raise OSError(f"stream ended before the reply finished ({len(''.join(content))} characters received)")
    return {"id": response_id, "usage": usage or {},
            "choices": [{"message": {"content": "".join(content),
                                     **({"reasoning": "".join(reasoning)} if any(reasoning) else {}),
                                     **({"reasoning_details": reasoning_details} if reasoning_details else {}),
                                     **({"annotations": annotations} if annotations else {}),
                                     **({"tool_calls": [tools[index] for index in sorted(tools)]}
                                        if tools else {})},
                         "finish_reason": finish}]}


def scripted_models(script) -> dict:
    """The models of a scripted episode: `script` is a list of replies, or
    {"replies": [...], "verifier": [...]} as scripts/replay_script.py writes it; without
    recorded verifier answers the verifier says YES."""
    if isinstance(script, list):
        script = {"replies": script}
    return {"chat": ScriptedChat(script["replies"]),
            "verifier": ScriptedChat(script.get("verifier") or ["YES (scripted verifier)"] * 100)}


# A request that says the model's program still runs and nothing else happened.
_STILL_RUNNING = re.compile(r"Program \d+ is still running")
_WAIT_OVER = re.compile(r"^Wait ended after [\d.]+ s: its time is over")


def still_running(messages: list[dict]) -> bool:
    """Whether the last thing the request tells, before how things stand now (its `ambient`
    part), is that a program still runs and nothing reached the model: it was just started,
    or a wait's time is over while units run (a wait whose time is over with nothing
    running is the script's own to answer)."""
    content = messages[-1].get("content") if messages else None
    if isinstance(content, str) or not content:
        return bool(_STILL_RUNNING.match(content or ""))
    told = [part for part in content if not part.get("ambient")]
    ambient = "\n".join(part.get("text", "") for part in content if part.get("ambient"))
    # (What the wait's check printed comes after the end of the wait.)
    if len(told) > 1 and (told[-1].get("text") or "").startswith("Your check, run when the wait ended"):
        told = told[:-1]
    last = (told[-1].get("text") or "") if told else ""
    return bool(_STILL_RUNNING.match(last)
                or (_WAIT_OVER.match(last) and re.search(r"^Units running:", ambient, re.M)))


class ScriptedChat:
    """Replays fixed replies in order. For pipeline checks without model calls. A turn that
    comes back while a program still runs is answered <wait> without taking a reply (`waits`
    counts them), so the script is the replies after each program's result; with
    `waits=False` every call takes the next reply."""

    def __init__(self, replies: list[str], waits: bool = True):
        self.replies = list(replies)
        self.calls = 0
        self.waits = 0
        self._waits = waits

    def complete(self, system: str, messages: list[dict], **_options) -> ChatReply:
        """The next scripted reply (a `<finish>` block once they run out), with zero usage."""
        if self._waits and still_running(messages):
            self.waits += 1
            return ChatReply(text="<wait><check>pass</check></wait>", usage=dict(USAGE))
        if self.calls >= len(self.replies):
            text = "<finish>scripted replies exhausted</finish>"
        else:
            text = self.replies[self.calls]
        self.calls += 1
        return ChatReply(text=text, usage=dict(USAGE))
