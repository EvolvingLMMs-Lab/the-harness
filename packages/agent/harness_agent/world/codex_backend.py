"""Stateless pure-function ModelBackend adapters for Codex CLI subscription and ChatModel.

Strictly obeys clauses 3.7 (cancellation via ProcessTree + RequestCancellation),
3.8 (usage normalization for QuotaController), and 7.3 (ephemeral, zero hidden
cross-invocation session cache, neutral protocol with zero scripted behavior prompts).
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Mapping

from harness.sdk import (
    Preempted,
    ProcessTree,
    RequestCancellation,
    hidden_window_kwargs,
    noninteractive_environment,
)

from harness_agent.world.errors import ModelCancelledError, ModelError
from harness_agent.world.model import ModelCall, ModelOutput, _normalize_usage

WORLD_CALL_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "thought": {"type": "string"},
        "calls": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string"},
                    "program_name": {"type": "string"},
                    "args_json": {"type": "string"},
                },
                "required": ["path", "program_name", "args_json"],
            },
        },
        "continue": {"type": "boolean"},
    },
    "required": ["thought", "calls", "continue"],
}

# Purely objective interface documentation for world object programs.
# Contains zero behavioral goals, scenarios, checklists, or nudges.
NEUTRAL_PROTOCOL_PROMPT: str = """You are waking up inside your world. You can perceive your current context and act through the world object programs below.
Return a single JSON object matching the required output schema:
{
  "thought": "brief internal note (never sent externally)",
  "calls": [
    {"path": "/App/...", "program_name": "...", "args_json": "{...}"}
  ],
  "continue": false
}

Rules:
- Every external effect happens only through `calls`, executed in order via world object paths and object permissions.
- `args_json` must be a valid JSON-encoded object string (e.g. "{}" or "{\\"text\\": \\"hello\\"}").
- To take no action, return `"calls": []` and `"continue": false`.
- Set `"continue": true` only when `calls` is non-empty and you want to see their return values or errors in the next step of this same wake. Otherwise set `"continue": false`.
- Use only facts present in the provided context slot entries (no hidden session memory persists across wakes; persist anything you want to remember via `/Agent/记忆`).

Standard world object programs:
- `/App/聊天`:
  - `发一条消息`: {"participant_id" or "thread_id", "text"}
  - `读消息`: {"participant_id" or "thread_id" (optional), "limit" (optional)}; empty {} lists DM threads
- `/App/群聊`:
  - `发一条消息`: {"group_id", "text"}
  - `读消息`: {"group_id" (optional), "limit" (optional)}; empty {} lists groups
  - `加入`: {"group_id"}
  - `退出`: {"group_id"}
- `/App/朋友圈`:
  - `发一条`: {"text"}
  - `评论`: {"moment_id", "text"}
  - `点赞`: {"moment_id"}
  - `读`: {"limit" (optional)}
- `/App/日历`:
  - `创建日程`: {"title", "start", "end", "notes" (optional)}
  - `读`: {"scope" (optional)}
- `/App/浏览器`:
  - `搜索`: {"query", "limit" (optional)}
  - `打开网址`: {"url"} (supports public http(s):// URLs and local workspace://<relative_path> files inside your own workspace)
  - `读页面`: {"page_id", "offset" (optional), "limit" (optional), "format" ("text"|"links"|"meta")}
  - `添加订阅`: {"url", "title" (optional)}
  - `取消订阅`: {"sub_id"}
- `/App/Terminal`:
  - `执行一条命令`: {"command", "cwd" (optional; pass your profile workspace_dir to work inside your own workspace), "timeout_sec" (optional)}
- `/App/展示`:
  - `发布`: {"title", "summary" (optional), "body" (optional), "content_type" (optional), "tags" (optional)}
  - `读`: {"item_id" (optional)}
  - `评论`: {"item_id", "text"}
- `/App/任务`:
  - `读`: {"scope" (optional)}
  - `创建任务`: {"title", "description" (optional)}
  - `领取`: {"task_id"}
- `/Agent/记忆`:
  - `写记录`: {"key", "value", "tags" (optional)}
  - `读记录`: {"key"}
  - `列记录`: {"prefix" (optional)}
  - `删记录`: {"key"}
- `/Agent/行为树`:
  - `读树`: {}
  - `查节点`: {"name"}
  - `添加节点`: {"name", "parent", "when", "do" (optional for composites), "kind" (optional: "leaf"|"selector"|"sequence"|"parallel"), "selection" (optional: "ordered"|"modulated"), "before" (optional), "after" (optional), "order" (optional), "tags" (optional), "decorator" (optional), "about" (optional)}
  - `修改节点`: {"name", "when" (optional), "do" (optional), "about" (optional), "kind" (optional), "selection" (optional), "tags" (optional), "decorator" (optional)}
  - `包裹节点`: {"target", "wrapper_name", "kind" (optional), "selection" (optional), "when" (optional), "about" (optional)}
  - `移动节点`: {"name", "parent", "before" (optional), "after" (optional), "order" (optional)}
  - `启停节点`: {"name", "enabled"}
  - `移除节点`: {"name"}
  - `版本日志`: {"limit" (optional)}
  - `版本状态`: {}
  - `回滚提交`: {"commit_ref"}
  - `重置版本`: {"ref"}

Behavior tree specification reference:
- `when` predicate syntax:
  - {"always": true}
  - {"all": [<cond>, ...]}, {"any": [<cond>, ...]}, {"not": <cond>}
  - {"fact": "<dotted.path>", "<op>": <value>} where `<op>` is one of: `is`, `not_is`, `in`, `not_in`, `has`, `contains`, `matches`, `below`, `lte`, `above`, `gte`, `exists`
- Blackboard fact paths:
  - `trigger.kind` ("local_field_changed" or "dynamics_flip"), `trigger.changed_paths`
  - `local_field.changed_paths`, `local_field.unread_paths`, `local_field.active_paths`, `local_field.alert_paths`, `local_field.paths`, `local_field.by_path.<path>.state`, `local_field.by_path.<path>.summary.<key>`
  - `agent_state.skill_results.<node_name>.result` (populated in the current tick when a `skill` leaf runs; an `inject` leaf can include it via `"bb_keys": ["agent_state.skill_results.<node_name>"]`)
  - `dynamics.nodes.<node_name>.gate_open`, `dynamics.nodes.<node_name>.refractory_ok`, `dynamics.nodes.<node_name>.gate_drive`
  - `oracle.configured`, `quota.available`
- `dynamics_flip`: a scheduled host clock wake fired when a proactive branch's continuous dynamics gate opens and its refractory period completes.
- v2 leaf `do` formats (exactly one per leaf; `stop` may optionally pair with `remind`):
  - {"wake": true} or {"wake": {"estimated_cost": <number>}}
  - {"inject": {"key": "<slice_key>", "bb_keys": [...], "memory_keys": [...], "object_paths": [...], "text": "..."}}
  - {"skill": "/Path:program", "args": {...}} or {"skill": {"path": "/Path", "program": "...", "args": {...}}}
  - {"remind": {"path": "/App/...", "program": "...", "args": {...}}}
  - {"stop": true} or {"stop": {"target": "<node>"}} or {"stop": {"path": "/Path", "program": "...", "args": {...}}}
  - {"nothing": true}
"""

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model text, stripping optional markdown fences."""
    cleaned = str(raw_text or "").strip()
    if not cleaned:
        return {"thought": "", "calls": [], "continue": False}
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    match = _FENCE_RE.search(cleaned)
    if match:
        try:
            parsed = json.loads(match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {"thought": cleaned, "calls": [], "continue": False, "_parse_fallback": True}


def _parse_args_tolerant(raw_item: Mapping[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Parse `args_json` (or dict `args`) defensively; never fail the entire wake on malformed args."""
    if "args_json" in raw_item:
        raw_val = raw_item.get("args_json")
        if raw_val is None:
            return {}, None
        if isinstance(raw_val, Mapping):
            return copy.deepcopy(dict(raw_val)), None
        text = str(raw_val).strip()
        if not text:
            return {}, None
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            return {}, f"invalid_args_json: {exc}"
        if not isinstance(parsed, dict):
            return {}, f"non_object_args_json: {type(parsed).__name__}"
        return parsed, None
    raw_args = raw_item.get("args")
    if isinstance(raw_args, Mapping):
        return copy.deepcopy(dict(raw_args)), None
    return {}, None


def parse_structured_model_response(
    raw_text: str,
    *,
    backend_name: str,
    usage: Mapping[str, Any] | None = None,
    extra_metadata: Mapping[str, Any] | None = None,
) -> ModelOutput:
    """Convert structured JSON text into a normalized ModelOutput."""
    parsed = _extract_json_object(raw_text)
    thought = str(parsed.get("thought") or "")
    wants_continue = bool(parsed.get("continue", False))
    raw_calls = parsed.get("calls")
    calls: list[ModelCall] = []
    warnings: list[str] = []
    if isinstance(raw_calls, list):
        for idx, item in enumerate(raw_calls):
            if not isinstance(item, Mapping):
                warnings.append(f"call[{idx}]: ignored non-object item")
                continue
            path = str(item.get("path") or "").strip()
            prog = str(item.get("program_name") or item.get("program") or "").strip()
            if not path or not prog:
                warnings.append(f"call[{idx}]: missing path or program_name")
                continue
            args_dict, warn = _parse_args_tolerant(item)
            if warn:
                warnings.append(f"call[{idx}]: {warn}")
            calls.append(ModelCall(path=path, program_name=prog, args=args_dict))

    meta: dict[str, Any] = {
        "backend": backend_name,
        "continue": wants_continue,
    }
    if parsed.get("_parse_fallback"):
        meta["parse_fallback"] = True
    if warnings:
        meta["args_parse_warnings"] = warnings
    if extra_metadata:
        for k, v in extra_metadata.items():
            meta[str(k)] = copy.deepcopy(v)

    return ModelOutput(
        text=thought,
        calls=tuple(calls),
        usage=_normalize_usage(usage),
        metadata=meta,
    )


def format_neutral_prompt(context: Any) -> str:
    """Build the stateless input prompt from the neutral protocol and current slot entries."""
    try:
        serialized = json.dumps(context, ensure_ascii=False, indent=2, default=str)
    except Exception:
        serialized = str(context)
    return f"{NEUTRAL_PROTOCOL_PROMPT}\nCurrent wake context slot (JSON):\n{serialized}\n"


def _resolve_codex_binary(explicit: str | None = None) -> str:
    if explicit:
        return str(explicit)
    found = shutil.which("codex")
    if found:
        return found
    raise ModelError("codex CLI binary was not found on PATH")


class CodexSubscriptionBackend:
    """Stateless ModelBackend invoking local Codex CLI subscription via `codex exec`.

    Forces `--ephemeral` (no persisted session state across wakes), `--sandbox read-only`,
    `--skip-git-repo-check`, and `--output-schema`, runs inside an isolated empty working
    directory, and binds cancellation strictly via ProcessTree.
    """

    def __init__(
        self,
        *,
        codex_bin: str | None = None,
        model: str | None = None,
        reasoning_effort: str | None = None,
        timeout_seconds: float = 180.0,
        command_runner: Callable[[list[str], str, Path, RequestCancellation | None, float], tuple[int, str, str, str]] | None = None,
    ) -> None:
        self._codex_bin = codex_bin
        self._model = str(model).strip() if model else None
        self._reasoning_effort = str(reasoning_effort).strip() if reasoning_effort else None
        self._timeout_seconds = max(5.0, float(timeout_seconds))
        self._command_runner = command_runner

    def build_command(
        self,
        *,
        schema_path: Path | None,
        output_path: Path,
        workdir: Path,
    ) -> list[str]:
        binary = _resolve_codex_binary(self._codex_bin)
        cmd: list[str] = [
            binary,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
        ]
        if schema_path is not None:
            cmd.extend(["--output-schema", str(schema_path)])
        cmd.extend(
            [
                "-o",
                str(output_path),
                "-C",
                str(workdir),
            ]
        )
        if self._model:
            cmd.extend(["-m", self._model])
        if self._reasoning_effort:
            cmd.extend(["-c", f"model_reasoning_effort={self._reasoning_effort}"])
        cmd.append("-")
        return cmd

    def _run_subprocess(
        self,
        cmd: list[str],
        prompt_text: str,
        output_path: Path,
        cancellation: RequestCancellation | None,
        timeout_seconds: float,
    ) -> tuple[int, str, str, str]:
        if cancellation is not None:
            cancellation.check()

        spawn_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            spawn_kwargs.update(hidden_window_kwargs(new_process_group=True))
        else:
            spawn_kwargs["start_new_session"] = True

        env = noninteractive_environment()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(output_path.parent),
            env=env,
            **spawn_kwargs,
        )
        tree = ProcessTree(proc, own_process_group=True)

        prompt_bytes = prompt_text.encode("utf-8")
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []

        def _feed_stdin(pipe: Any, data: bytes) -> None:
            if pipe is None:
                return
            try:
                view = memoryview(data)
                chunk_size = 4096
                for offset in range(0, len(view), chunk_size):
                    pipe.write(view[offset : offset + chunk_size])
                pipe.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    pipe.close()
                except OSError:
                    pass

        def _drain(pipe: Any, sink: list[bytes]) -> None:
            try:
                if pipe is not None:
                    sink.append(pipe.read())
            except Exception:
                pass

        t_in = threading.Thread(target=_feed_stdin, args=(proc.stdin, prompt_bytes), daemon=True)
        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_in.start()
        t_out.start()
        t_err.start()

        try:
            deadline = time.monotonic() + timeout_seconds
            while proc.poll() is None:
                if cancellation is not None and cancellation.event.is_set():
                    tree.terminate(force=True)
                    raise ModelCancelledError("Codex model execution was cancelled")
                if time.monotonic() >= deadline:
                    tree.terminate(force=True)
                    raise ModelError(f"Codex model execution timed out after {timeout_seconds:g}s")
                time.sleep(0.05)

            t_in.join(timeout=2.0)
            t_out.join(timeout=5.0)
            t_err.join(timeout=5.0)
            if cancellation is not None and cancellation.event.is_set():
                raise ModelCancelledError("Codex model execution was cancelled")

            stdout_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
            stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
            file_text = ""
            if output_path.is_file():
                file_text = output_path.read_text(encoding="utf-8", errors="replace")
            return int(proc.returncode or 0), file_text, stdout_text, stderr_text
        finally:
            try:
                if proc.poll() is None:
                    tree.terminate(force=True)
            finally:
                tree.close()
                t_in.join(timeout=1.0)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()

        blank_mode = isinstance(context, Mapping) and context.get("mode") == "blank_json"
        if blank_mode:
            sys_text = str(context.get("system") or "").strip()
            usr_text = str(context.get("prompt") or "").strip()
            prompt_text = f"{sys_text}\n\n{usr_text}\n" if sys_text else f"{usr_text}\n"
            custom_schema = context.get("output_schema")
            schema_obj: Mapping[str, Any] | None = custom_schema if isinstance(custom_schema, Mapping) else None
        else:
            prompt_text = format_neutral_prompt(context)
            schema_obj = WORLD_CALL_OUTPUT_SCHEMA

        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="harness_codex_exec_") as td:
            tmp = Path(td)
            workdir = tmp / "empty_cwd"
            workdir.mkdir(parents=True, exist_ok=True)
            output_path = tmp / "last_message.json"
            schema_path: Path | None = None
            if schema_obj is not None:
                schema_path = tmp / "output_schema.json"
                schema_path.write_text(
                    json.dumps(dict(schema_obj), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            cmd = self.build_command(
                schema_path=schema_path,
                output_path=output_path,
                workdir=workdir,
            )
            runner = self._command_runner or self._run_subprocess
            try:
                rc, file_text, stdout_text, stderr_text = runner(
                    cmd,
                    prompt_text,
                    output_path,
                    cancellation,
                    self._timeout_seconds,
                )
            except Preempted as exc:
                raise ModelCancelledError("Codex model execution was cancelled") from exc

        elapsed = round(time.monotonic() - t0, 3)
        if rc != 0:
            err_excerpt = (stderr_text or stdout_text).strip()[-800:]
            raise ModelError(f"codex exec failed with exit code {rc}: {err_excerpt}")

        payload_text = file_text.strip() or stdout_text.strip()
        if blank_mode:
            return ModelOutput(
                text=payload_text,
                calls=(),
                usage=_normalize_usage({"calls": 1.0}),
                metadata={
                    "backend": "codex_subscription",
                    "mode": "blank_json",
                    "seconds": elapsed,
                    "model": self._model,
                },
            )
        return parse_structured_model_response(
            payload_text,
            backend_name="codex_subscription",
            usage={"calls": 1.0},
            extra_metadata={
                "seconds": elapsed,
                "model": self._model,
            },
        )


class StructuredChatModelBackend:
    """Fallback stateless ModelBackend wrapping any harness.sdk ChatModel."""

    def __init__(self, chat_model: Any, *, model_label: str = "chat_model") -> None:
        if not hasattr(chat_model, "complete") or not callable(chat_model.complete):
            raise ModelError("chat_model must expose a callable .complete(system, messages, ...)")
        self._chat_model = chat_model
        self._model_label = str(model_label)

    def invoke(
        self,
        context: Any,
        *,
        cancellation: RequestCancellation | None = None,
    ) -> ModelOutput:
        if cancellation is not None:
            cancellation.check()

        blank_mode = isinstance(context, Mapping) and context.get("mode") == "blank_json"
        if blank_mode:
            system_prompt = str(context.get("system") or "")
            user_text = str(context.get("prompt") or "")
        else:
            system_prompt = NEUTRAL_PROTOCOL_PROMPT
            try:
                serialized = json.dumps(context, ensure_ascii=False, indent=2, default=str)
            except Exception:
                serialized = str(context)
            user_text = f"Current wake context slot (JSON):\n{serialized}"

        messages = [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": user_text}],
            }
        ]
        try:
            reply = self._chat_model.complete(
                system_prompt,
                messages,
                cancellation=cancellation,
            )
        except Preempted as exc:
            raise ModelCancelledError("ChatModel execution was cancelled") from exc

        extra_meta: dict[str, Any] = {}
        response_id = getattr(reply, "response_id", None)
        if response_id is not None:
            extra_meta["response_id"] = response_id
        seconds = getattr(reply, "seconds", None)
        if isinstance(seconds, (int, float)):
            extra_meta["seconds"] = float(seconds)
        if blank_mode:
            extra_meta["backend"] = self._model_label
            extra_meta["mode"] = "blank_json"
            return ModelOutput(
                text=str(getattr(reply, "text", "") or ""),
                calls=(),
                usage=_normalize_usage(getattr(reply, "usage", None)),
                metadata=extra_meta,
            )
        return parse_structured_model_response(
            str(getattr(reply, "text", "") or ""),
            backend_name=self._model_label,
            usage=getattr(reply, "usage", None),
            extra_metadata=extra_meta,
        )
