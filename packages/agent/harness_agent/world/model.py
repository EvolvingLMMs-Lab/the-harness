"""World model interface, ChatModel/external-agent adapters, and cancellation (rules 3.7, 3.8).

WorldModel is world-level infrastructure, not a world object: it is never stored
in World._objects, cannot be resolved by a path, has no current location, and
does not pass through App.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import math
import threading
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from harness.sdk import Preempted, RequestCancellation

from harness_agent.world.errors import (
    ModelCancelledError,
    ModelError,
    WorldError,
    WorldStoppedError,
)
from harness_agent.world.quota import QuotaController


@dataclass(frozen=True)
class ModelCall:
    """A structured object program invocation suggested by a model execution."""

    path: str
    program_name: str
    args: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "program_name": self.program_name,
            "args": copy.deepcopy(self.args),
        }


@dataclass(frozen=True)
class ModelOutput:
    """Normalized result returned from one model execution."""

    text: str = ""
    calls: tuple[ModelCall, ...] = ()
    usage: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "calls": [call.to_dict() for call in self.calls],
            "usage": dict(self.usage),
            "metadata": copy.deepcopy(self.metadata),
        }


@runtime_checkable
class ModelBackend(Protocol):
    """Uniform function interface for language models and external agent wrappers."""

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        """Run one inference step for context and return a normalized ModelOutput."""


def _normalize_usage(raw_usage: Mapping[str, Any] | None) -> dict[str, float]:
    out: dict[str, float] = {"calls": 1.0}
    if not isinstance(raw_usage, Mapping):
        return out
    for key, value in raw_usage.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        num = float(value)
        if math.isfinite(num) and num >= 0.0:
            out[str(key)] = num
    if "tokens" not in out and ("input_tokens" in out or "output_tokens" in out):
        out["tokens"] = out.get("input_tokens", 0.0) + out.get("output_tokens", 0.0)
    if "usd" not in out and "cost_usd" in out:
        out["usd"] = out["cost_usd"]
    return out


def _normalize_calls(raw_calls: Any) -> tuple[ModelCall, ...]:
    if not raw_calls:
        return ()
    calls: list[ModelCall] = []
    for item in raw_calls:
        if isinstance(item, ModelCall):
            calls.append(item)
        elif isinstance(item, Mapping):
            path = str(item.get("path") or "")
            program_name = str(item.get("program_name") or item.get("program") or "")
            raw_args = item.get("args")
            args = copy.deepcopy(dict(raw_args)) if isinstance(raw_args, Mapping) else {}
            if path and program_name:
                calls.append(ModelCall(path=path, program_name=program_name, args=args))
    return tuple(calls)


class ChatModelBackend:
    """Adapter exposing harness.sdk.ChatModel as a Layer 2 ModelBackend."""

    def __init__(self, chat_model: Any, *, default_system: str = "") -> None:
        if not hasattr(chat_model, "complete") or not callable(chat_model.complete):
            raise ModelError("chat_model must expose a callable .complete(system, messages, ...)")
        self._chat_model = chat_model
        self._default_system = str(default_system)

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()
        system = self._default_system
        messages: list[dict[str, Any]]
        if isinstance(context, Mapping):
            system = str(context.get("system", system))
            raw_messages = context.get("messages")
            if isinstance(raw_messages, list):
                messages = copy.deepcopy(raw_messages)
            else:
                prompt = str(context.get("prompt", ""))
                messages = [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}]
        elif isinstance(context, list):
            messages = copy.deepcopy(context)
        else:
            messages = [{"role": "user", "content": [{"type": "input_text", "text": str(context)}]}]

        try:
            reply = self._chat_model.complete(system, messages, cancellation=cancellation)
        except Preempted as exc:
            raise ModelCancelledError("Model execution was cancelled") from exc

        usage = _normalize_usage(getattr(reply, "usage", None))
        metadata: dict[str, Any] = {}
        response_id = getattr(reply, "response_id", None)
        if response_id is not None:
            metadata["response_id"] = response_id
        seconds = getattr(reply, "seconds", None)
        if isinstance(seconds, (int, float)):
            metadata["seconds"] = float(seconds)
        return ModelOutput(
            text=str(getattr(reply, "text", "") or ""),
            calls=(),
            usage=usage,
            metadata=metadata,
        )


class ExternalAgentBackend:
    """Adapter treating an external agent (e.g. Claude Code, Codex) as one model function.

    The external agent's internal process stays outside world rules; only its
    normalized output crosses back into the world.
    """

    def __init__(
        self,
        runner: Callable[..., Any],
        *,
        agent_name: str = "external_agent",
    ) -> None:
        if not callable(runner):
            raise ModelError("ExternalAgentBackend runner must be callable")
        self._runner = runner
        self._agent_name = str(agent_name)

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()
        try:
            raw = self._runner(context, cancellation=cancellation)
        except Preempted as exc:
            raise ModelCancelledError("External agent model execution was cancelled") from exc

        if isinstance(raw, ModelOutput):
            return ModelOutput(
                text=raw.text,
                calls=raw.calls,
                usage=_normalize_usage(raw.usage),
                metadata={"backend": self._agent_name, **copy.deepcopy(raw.metadata)},
            )
        if isinstance(raw, Mapping):
            meta = copy.deepcopy(dict(raw.get("metadata", {}))) if isinstance(raw.get("metadata"), Mapping) else {}
            meta.setdefault("backend", self._agent_name)
            return ModelOutput(
                text=str(raw.get("text", "") or ""),
                calls=_normalize_calls(raw.get("calls")),
                usage=_normalize_usage(raw.get("usage")),
                metadata=meta,
            )
        return ModelOutput(
            text=str(raw or ""),
            calls=(),
            usage={"calls": 1.0},
            metadata={"backend": self._agent_name},
        )


class WorldModel:
    """Quota-governed, cancellable model execution surface attached to a world runtime."""

    def __init__(
        self,
        backend: ModelBackend,
        quota: QuotaController,
        *,
        is_stopped: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(backend, ModelBackend):
            raise ModelError("backend must implement ModelBackend.invoke(context, *, cancellation=None)")
        self._backend = backend
        self._quota = quota
        self._is_stopped = is_stopped
        self._lock = threading.Lock()
        self._active_executions: dict[str, RequestCancellation] = {}
        self._next_exec_seq: int = 1

    def active_execution_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._active_executions.keys()))

    def cancel(self, exec_id: str | None = None) -> int:
        """Cancel one active execution (or all active executions when exec_id is None)."""
        with self._lock:
            if exec_id is not None:
                token = self._active_executions.get(exec_id)
                targets = [token] if token is not None else []
            else:
                targets = list(self._active_executions.values())
        for token in targets:
            token.cancel()
        return len(targets)

    def execute(
        self,
        context: Any,
        *,
        estimated_cost: float = 0.0,
    ) -> ModelOutput:
        """Execute the model with context if world is running and quota allows."""
        if self._is_stopped is not None and self._is_stopped():
            raise WorldStoppedError("Cannot execute model after world has stopped")

        self._quota.require_available(estimated_cost)

        cancellation = RequestCancellation()
        with self._lock:
            if self._is_stopped is not None and self._is_stopped():
                raise WorldStoppedError("Cannot execute model after world has stopped")
            exec_id = f"mexec_{self._next_exec_seq}"
            self._next_exec_seq += 1
            self._active_executions[exec_id] = cancellation

        try:
            output = self._backend.invoke(context, cancellation=cancellation)
        except Preempted as exc:
            raise ModelCancelledError("Model execution was cancelled by operator") from exc
        except ModelCancelledError:
            raise
        except WorldError:
            raise
        except Exception as exc:
            raise ModelError(f"Model backend failed: {type(exc).__name__}: {exc}") from exc
        finally:
            with self._lock:
                self._active_executions.pop(exec_id, None)

        if cancellation.event.is_set():
            raise ModelCancelledError("Model execution was cancelled by operator")

        if not isinstance(output, ModelOutput):
            raise ModelError(f"Model backend must return ModelOutput, got {type(output).__name__}")

        usage = _normalize_usage(output.usage)
        unit = self._quota.policy.unit
        spent = usage.get(unit, 1.0)
        self._quota.consume(spent)
        return ModelOutput(
            text=output.text,
            calls=output.calls,
            usage=usage,
            metadata=copy.deepcopy(output.metadata),
        )
