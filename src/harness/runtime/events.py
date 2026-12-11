"""Events: the signals of a run, in one catalog.

An execution's event (Event) ends every bounded execution and goes to the rules that answer
it (on()); one nobody answers ends the unit that ran it and reaches the model (Escalation).
A trace record (EVENTS) is what the run writes to its trace (core/trace.py), which the
timeline, the overlay, replay and the exported video all draw. A family of records is one
kind with an `action` (library), which record_kind() reads.
"""

from dataclasses import asdict, dataclass, field
from typing import Any


# The kinds of an execution's event (Event.kind; a guard may raise one of its own name):
# nominal ends (NOMINAL), a time bound, the execution's scope, a guard, the shield, reactive
# code that broke its rules, a skill's error, the body held back short of its target (contact
# or a load), the episode's end, the user's pause (it stops every unit of the model), a unit
# that failed, a channel another unit has, and a unit of higher priority that took the
# embodiment from an execution that is not to be started again.
BUILTIN = ("COMPLETED", "PREDICATE_SATISFIED", "TIMEOUT", "REGION_EXIT", "GUARD_TRIGGERED", "SHIELD_REJECTED",
           "REACTIVE_FAULT", "SKILL_ERROR", "BLOCKED", "EPISODE_ENDED", "USER_PAUSED",
           "ENTRY_FAILED", "CHANNEL_CONFLICT", "PREEMPTED", "REFLEX_FAILED", "REFLEX_ACTED")
(COMPLETED, PREDICATE_SATISFIED, TIMEOUT, REGION_EXIT, GUARD_TRIGGERED, SHIELD_REJECTED, REACTIVE_FAULT, SKILL_ERROR,
 BLOCKED, EPISODE_ENDED, USER_PAUSED, ENTRY_FAILED, CHANNEL_CONFLICT, PREEMPTED, REFLEX_FAILED,
 REFLEX_ACTED) = BUILTIN
# A program may continue after these without consulting a handler.
NOMINAL = frozenset({COMPLETED, PREDICATE_SATISFIED})


@dataclass
class Event:
    """Why an execution ended: its kind (a built-in kind above or a guard's own action),
    the source that raised it (a skill, a guard, "shield", "environment"), details, and
    the step it happened at."""

    kind: str
    source: str
    detail: dict[str, Any] = field(default_factory=dict)
    tick: int | None = None

    def to_dict(self) -> dict:
        """The event as a plain dict."""
        return asdict(self)


def input_refusal(receipt, step):
    if conflict := receipt.get("conflict"):
        return Event(CHANNEL_CONFLICT, "channels", conflict, step)
    if not receipt["executed"]:
        return Event(SHIELD_REJECTED, "shield", {"reasons": receipt["shield"]["reasons"]}, step)


@dataclass
class ExecutionTrace:
    """What one bounded execution did, and why it ended."""

    skill: str
    parameters: dict[str, Any]
    start_tick: int
    end_tick: int
    event: Event
    samples: list[dict] = field(default_factory=list)
    # A value for the calling program, never part of an event or serialized trace.
    result: Any = field(default=None, repr=False)
    # How often a unit of higher priority took the embodiment and the harness started
    # this execution again.
    restarts: int = 0
    # Wall-clock duration in seconds of this bounded execution.
    seconds: float | None = None

    @property
    def ok(self) -> bool:
        """Whether the execution ended nominally (COMPLETED or PREDICATE_SATISFIED)."""
        return self.event.kind in NOMINAL

    @property
    def ticks(self) -> int:
        """Steps the execution took."""
        return self.end_tick - self.start_tick

    def to_dict(self) -> dict:
        """The trace as a plain dict, with `ok`."""
        data = {"skill": self.skill, "parameters": self.parameters, "start_tick": self.start_tick,
                "end_tick": self.end_tick, "event": self.event.to_dict(), "samples": self.samples}
        data["ok"] = self.ok
        if self.restarts:
            data["restarts"] = self.restarts
        if self.seconds is not None:
            data["seconds"] = self.seconds
        return data

    def __repr__(self) -> str:
        return (f"Trace({self.skill}, {self.event.kind} from {self.event.source}, "
                f"ticks={self.ticks})")


class Escalation(Exception):
    """An event no handler resolved. It ends the current program."""

    def __init__(self, trace: ExecutionTrace):
        super().__init__(f"{trace.event.kind} in {trace.skill}")
        self.trace = trace


class ProgramFinished(Exception):
    """A program called finish(): its own checks say the task is done. The episode
    ends without another model call."""

    def __init__(self, summary: str = ""):
        super().__init__(summary)
        self.summary = str(summary)


class EpisodeEnded(Exception):
    """The environment terminated or truncated the episode during a program."""

    def __init__(self, trace: ExecutionTrace):
        super().__init__("episode ended")
        self.trace = trace


# Every kind of trace record: its source (the user; the agent, i.e. the main model; the program
# running in the kernel; the environment; the harness itself) and whether what it holds is part
# of what the model is shown. What each record holds is in the traces reference.
EVENTS = {
    "execution_event": {"source": "program", "shown": False},
    "program_output": {"source": "program", "shown": False},
    "state": {"source": "harness", "shown": False},
    "reset": {"source": "environment", "shown": True},
    "screen_recording": {"source": "harness", "shown": False},
    "library": {"source": "harness", "shown": True},
    "user_message": {"source": "user", "shown": True},
    "model_request": {"source": "harness", "shown": True},
    "model_changed": {"source": "user", "shown": False},
    "compaction": {"source": "harness", "shown": False},
    "results_cleared": {"source": "harness", "shown": False},
    "model_preempted": {"source": "harness", "shown": False},
    "model_reply": {"source": "agent", "shown": True},
    "agent_message": {"source": "agent", "shown": True},
    "empty_reply": {"source": "harness", "shown": False},
    "protocol_error": {"source": "harness", "shown": True},
    "malformed_dropped": {"source": "harness", "shown": False},
    "verify": {"source": "environment", "shown": True},
    "confirmation_request": {"source": "harness", "shown": False},
    "confirmation": {"source": "user", "shown": True},
    "physical_request": {"source": "harness", "shown": False},
    "physical_answer": {"source": "user", "shown": False},
    "worker_approval_result": {"source": "harness", "shown": False},
    "input": {"source": "environment", "shown": False},
    "cell": {"source": "program", "shown": True},
    "unit_end": {"source": "program", "shown": True},
    "wait": {"source": "agent", "shown": False},
    "wait_end": {"source": "harness", "shown": True},
    "wait_refused": {"source": "harness", "shown": False},
    "wait_check": {"source": "harness", "shown": True},
    "decide": {"source": "program", "shown": True},
    "decide_answer": {"source": "agent", "shown": True},
    "private_paths": {"source": "harness", "shown": False},
    "program_permission": {"source": "harness", "shown": False},
    "web_search": {"source": "harness", "shown": False},
    "file_access": {"source": "program", "shown": False},
    "modules": {"source": "harness", "shown": False},
    "experience": {"source": "program", "shown": False},
    "experience_folded": {"source": "harness", "shown": False},
    "tick_periods": {"source": "program", "shown": False},
    "guard": {"source": "program", "shown": False},
    "rule": {"source": "program", "shown": False},
    "preempted": {"source": "program", "shown": False},
    "call_paused": {"source": "program", "shown": False},
    "call_resumed": {"source": "program", "shown": False},
    "held_back": {"source": "program", "shown": False},
    "fact": {"source": "program", "shown": False},
    "program_held": {"source": "harness", "shown": False},
    "program_dropped": {"source": "harness", "shown": False},
    "program_refused": {"source": "harness", "shown": False},
    "user_took_over": {"source": "harness", "shown": False},
    "stuck": {"source": "harness", "shown": False},
    "policy_to_end": {"source": "program", "shown": False},
    "finish": {"source": "agent", "shown": False},
    "done": {"source": "agent", "shown": False},
    "host_tool": {"source": "program", "shown": False},
    "turn_result": {"source": "harness", "shown": False},
    "spending_limit": {"source": "harness", "shown": False},
    "resumed": {"source": "harness", "shown": True},
    "finish_refused": {"source": "harness", "shown": True},
    "wrap_up": {"source": "program", "shown": False},
    "kernel_died": {"source": "harness", "shown": False},
    "kernel_recovered": {"source": "harness", "shown": False},
    "interrupted": {"source": "harness", "shown": False},
    "error": {"source": "harness", "shown": False},
    "cleanup_error": {"source": "harness", "shown": False},
    "outcome": {"source": "environment", "shown": False},
    "space_entered": {"source": "harness", "shown": False},
    "space_event": {"source": "environment", "shown": False},
    "space_outcome": {"source": "environment", "shown": False},
    "owner_reminded": {"source": "harness", "shown": True},
    "episode_video": {"source": "environment", "shown": False},
    "late_receipt": {"source": "environment", "shown": False},
    "plan": {"source": "program", "shown": False},
    "stay_on_screen": {"source": "program", "shown": False},
    "decision": {"source": "program", "shown": False},
    "page_read": {"source": "environment", "shown": False},
    "workspace_reclaimed": {"source": "harness", "shown": False},
    "instructions": {"source": "harness", "shown": True},
    "environment_attached": {"source": "harness", "shown": True},
    "environment_refused": {"source": "harness", "shown": True},
    "environment_released": {"source": "harness", "shown": True},
    "agents_enabled": {"source": "harness", "shown": True},
    "views": {"source": "program", "shown": False},
    "agent_delegated": {"source": "program", "shown": False},
    "agent_waited": {"source": "program", "shown": False},
    "agent_sent": {"source": "program", "shown": False},
    "agent_cancelled": {"source": "program", "shown": False},
    "agent_report": {"source": "harness", "shown": False},
    "span_start": {"source": "harness", "shown": False},
    "span_update": {"source": "harness", "shown": False},
    "span_end": {"source": "harness", "shown": False},
    "thought_segment": {"source": "agent", "shown": False},
    "commentary": {"source": "agent", "shown": True},
    "model_text": {"source": "agent", "shown": False},
    "mcp_submitted": {"source": "agent", "shown": False},
    "mcp_dispatched": {"source": "agent", "shown": False},
    "mcp_receipt": {"source": "agent", "shown": False},
    "thought_queued": {"source": "agent", "shown": False},
    "thought_started": {"source": "agent", "shown": False},
    "thought_failed": {"source": "agent", "shown": False},
    "thought_exited": {"source": "agent", "shown": False},
    "thought_cancelled": {"source": "agent", "shown": False},
    "escalation": {"source": "program", "shown": False},
    "entry_start": {"source": "program", "shown": False},
    "entry_claims": {"source": "program", "shown": False},
    "entry_end": {"source": "program", "shown": False},
    "skill_step": {"source": "program", "shown": False},
    "world": {"source": "program", "shown": False},
}


def record_kind(record: dict) -> tuple[str, str | None]:
    """A trace record's kind and, for a family (library), its action."""
    kind = record.get("event") or ""
    return kind, record.get("action") if kind == "library" else None


def step_of(start: dict, end: dict, call: str | None = None) -> dict:
    """An execution's span_start and span_end (lane "skill") as a step of its skill, in the
    shape of a skill_step record (core/spans.py step), so a reader takes both alike."""
    event = end.get("event_kind") or ("error" if end.get("error") else COMPLETED)
    return {"skill": start.get("name"), "call": call, "ok": event in NOMINAL, "event": event,
            "seconds": float(end.get("time") or 0.0) - float(start.get("time") or 0.0),
            "reason": end.get("reason") or end.get("error")}


_SENSITIVE_ARG_KEYS = frozenset({
    "env", "password", "passwd", "token", "secret", "api_key", "apikey",
    "authorization", "credentials", "cookie", "cookies", "private_key",
})
_READ_SKILLS = frozenset({"read", "read_file"})
_WRITE_SKILLS = frozenset({"write", "write_file", "edit", "edit_file"})
_RUN_SKILLS = frozenset({"run", "start", "run_command", "start_process"})


def _clip_json(value, limit: int = 500, depth: int = 0):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "…"
    if depth >= 3:
        text = repr(value)
        return text if len(text) <= limit else text[:limit] + "…"
    if isinstance(value, (list, tuple)):
        return [_clip_json(item, limit, depth + 1) for item in list(value)[:32]]
    if isinstance(value, dict):
        out = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= 24:
                break
            ks = str(k)
            if ks.lower() in _SENSITIVE_ARG_KEYS:
                continue
            out[ks] = _clip_json(v, limit, depth + 1)
        return out
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


_SEARCH_SKILLS = frozenset({"search", "web_search"})


def _first_present(mapping: dict, *keys: str):
    for key in keys:
        val = mapping.get(key)
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        if isinstance(val, (list, tuple)) and not val:
            continue
        return val
    return None


def _normalize_path_value(val) -> str:
    text = str(val or "").strip()
    if text.lower().startswith("file://"):
        from urllib.parse import unquote
        cleaned = unquote(text[7:])
        if len(cleaned) >= 3 and cleaned[0] == "/" and cleaned[2] == ":":
            cleaned = cleaned[1:]
        return cleaned
    return text


def _skill_kind(skill: str) -> str:
    sk = str(skill or "").strip().lower()
    if sk in _READ_SKILLS or sk.endswith(".read"):
        return "read"
    if sk in _WRITE_SKILLS or sk.endswith((".write", ".edit")):
        return "write"
    if sk in _RUN_SKILLS or sk.endswith((".run", ".start")):
        return "run"
    if sk in _SEARCH_SKILLS or sk.endswith((".search", ".web_search")):
        return "search"
    return sk


def sanitize_skill_args(skill: str, parameters: Any) -> dict:
    """Sanitize skill parameters for traces/spans/task_step: never leak raw file text/content or env values."""
    if not isinstance(parameters, dict):
        return {}
    kind = _skill_kind(skill)
    if kind == "read":
        out = {}
        path_val = _first_present(
            parameters, "path", "file", "file_path", "filepath", "Path", "AbsolutePath", "TargetFile", "uri",
        )
        if path_val is not None:
            out["path"] = _clip_json(_normalize_path_value(path_val), 500)
        for canonical, aliases in (
            ("offset", ("offset",)),
            ("limit", ("limit",)),
            ("start_line", ("start_line", "StartLine")),
            ("end_line", ("end_line", "EndLine")),
            ("title", ("title",)),
        ):
            val = _first_present(parameters, *aliases)
            if val is not None:
                out[canonical] = _clip_json(val, 300 if canonical == "title" else 500)
        return out
    if kind == "write":
        out = {}
        path_val = _first_present(
            parameters, "path", "file", "file_path", "filepath", "Path", "TargetFile", "AbsolutePath", "uri",
        )
        if path_val is not None:
            out["path"] = _clip_json(_normalize_path_value(path_val), 500)
        title_val = _first_present(parameters, "title")
        if title_val is not None:
            out["title"] = _clip_json(title_val, 300)
        return out
    if kind == "run":
        out = {}
        cmd = _first_present(
            parameters,
            "command", "cmd", "CommandLine", "command_line", "cmd_line",
            "script", "shell_command", "bash", "input",
        )
        if cmd is not None:
            if isinstance(cmd, (list, tuple)):
                out["command"] = [str(part)[:500] for part in list(cmd)[:64]]
            else:
                out["command"] = str(cmd)[:2000]
        cwd_val = _first_present(parameters, "cwd", "Cwd", "workdir", "working_directory")
        if cwd_val is not None:
            out["cwd"] = str(cwd_val)[:500]
        if parameters.get("timeout") is not None:
            out["timeout"] = parameters["timeout"]
        title_val = _first_present(parameters, "title")
        if title_val is not None:
            out["title"] = _clip_json(title_val, 300)
        env = parameters.get("env")
        if isinstance(env, dict) and env:
            out["env_keys"] = sorted(str(k) for k in env.keys())[:64]
        elif isinstance(parameters.get("env_keys"), (list, tuple)) and parameters["env_keys"]:
            out["env_keys"] = [str(k) for k in list(parameters["env_keys"])[:64]]
        return out
    if kind == "search":
        out = {}
        q_val = _first_present(parameters, "query", "Query", "q", "pattern", "Pattern", "search_term", "regex")
        if q_val is not None:
            out["query"] = _clip_json(q_val, 500)
        path_val = _first_present(parameters, "path", "SearchPath", "DirectoryPath", "dir", "file")
        if path_val is not None:
            out["path"] = _clip_json(_normalize_path_value(path_val), 500)
        url_val = _first_present(parameters, "url", "Url")
        if url_val is not None:
            out["url"] = _clip_json(url_val, 500)
        title_val = _first_present(parameters, "title")
        if title_val is not None:
            out["title"] = _clip_json(title_val, 300)
        return out
    out = {}
    for idx, (k, v) in enumerate(parameters.items()):
        if idx >= 24:
            break
        ks = str(k)
        low = ks.lower()
        if low == "type" or v is None:
            continue
        if low == "env":
            if isinstance(v, dict) and v:
                out["env_keys"] = sorted(str(ek) for ek in v.keys())[:64]
            continue
        if low in _SENSITIVE_ARG_KEYS:
            continue
        out[ks] = _clip_json(v, 500)
    return out


def summarize_skill_result(skill: str, result: Any) -> dict:
    """Produce a bounded, safe summary of a skill result for traces/task_step (no raw read text, bounded diff/output)."""
    if result is None:
        return {}
    if not isinstance(result, dict):
        return {"value": _clip_json(result, 1000)}
    kind = _skill_kind(skill)
    if kind == "read":
        out = {}
        for key in ("start_line", "end_line", "total_lines", "offset", "next_offset", "bytes", "truncated",
                    "status", "error", "message", "path"):
            if key in result and result[key] is not None:
                val = result[key]
                out[key] = val[:500] if isinstance(val, str) else val
        return out
    if kind == "write":
        out = {}
        for key in ("created", "lines", "bytes", "added", "removed", "diff_truncated", "conflict",
                    "status", "error", "message", "path"):
            if key in result and result[key] is not None:
                val = result[key]
                out[key] = val[:500] if isinstance(val, str) else val
        if isinstance(result.get("diff"), str):
            diff_text = result["diff"]
            if len(diff_text) > 8000:
                diff_text = diff_text[:8000]
                out["diff_truncated"] = True
            out["diff"] = diff_text
            out.setdefault("diff_truncated", bool(result.get("diff_truncated", False)))
        return out
    if kind == "run":
        out = {}
        for key in ("exit_code", "cwd", "status", "process_id", "output_file", "seconds", "error", "message"):
            if key in result and result[key] is not None:
                val = result[key]
                out[key] = val[:500] if isinstance(val, str) else val
        if "exit_code" not in out and result.get("exitCode") is not None:
            out["exit_code"] = result["exitCode"]
        if "command" in result and result["command"] is not None:
            cmd = result["command"]
            out["command"] = [str(p)[:500] for p in list(cmd)[:64]] if isinstance(cmd, (list, tuple)) else str(cmd)[:2000]
        raw_out = None
        if "output" in result:
            raw_out = result["output"]
        else:
            parts = [str(result[k]) for k in ("stdout", "stderr", "text") if isinstance(result.get(k), str) and result.get(k)]
            if parts:
                raw_out = "\n".join(parts)
        if raw_out is not None:
            if isinstance(raw_out, dict):
                out_text = str(raw_out.get("text") or "")
                truncated = bool(raw_out.get("truncated")) or int(raw_out.get("offset") or 0) > 0
            else:
                out_text = str(raw_out or "")
                truncated = bool(result.get("output_truncated"))
            if len(out_text) > 4000:
                out_text = out_text[-4000:]
                truncated = True
            out["output"] = out_text
            out["output_truncated"] = truncated
        elif "output_truncated" in result:
            out["output_truncated"] = bool(result["output_truncated"])
        return out
    out = {}
    for idx, (k, v) in enumerate(result.items()):
        if idx >= 24:
            break
        ks = str(k)
        if ks.lower() in _SENSITIVE_ARG_KEYS or v is None:
            continue
        out[ks] = _clip_json(v, 1000)
    return out
