"""Live runtime adapter for the unified v2 world (Ghost Bot v2 M4C).

`WorldV2Runtime` mounts one persistent `WorldKernel` + `OpenObjectRegistry` under
`<root>/world_v2/`, boots the personal seed world, drives the Tree-First world loop, and
exposes the DIY object primitives as one tool surface (`handle_tool_action`).

* State on disk: `kernel.json` (with the kernel's own `kernel.trajectory.jsonl` beside it),
  `objects.json` (registry), `loop_state.json` (`{"agents": {agent_id: loop snapshot}}`).
  The kernel and the registry persist every committed change themselves; `persist()` also
  writes the loop state. Restarting on the same root restores entities, mounted objects and
  each agent's loop rules.
* Co-located agents that use the same root share one kernel and one registry instance in
  this process, so a change one agent makes ripples to the others through the kernel rules.
* Every tool call is checked by `WorldKernel.check_boundary` against the runtime's capability
  ceiling first (a refusal is recorded in the world like any refused action), then passed to
  the registry or kernel with that same ceiling. A caller may narrow the ceiling with
  `args["allowed_cap"]`; asking for more is refused.
* The seed bootstrapper (`places.seed_objects.bootstrap_personal_world`) and the loop
  (`runtime.world_loop.TreeFirstWorldLoop`) are imported lazily when present; both can be
  injected, and the runtime works without them (no seed objects, clock-only ticks).
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import inspect
import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock
from harness_agent.places.open_objects import OpenObjectRegistry, OpenObjectSpec
from harness_agent.places.world_kernel import CAP_TOKENS, Entity, WorldKernel

__all__ = [
    "KERNEL_STATE_FILENAME",
    "LOOP_STATE_FILENAME",
    "OBJECTS_STATE_FILENAME",
    "TOOL_OPS",
    "WORLD_V2_STATE_DIR",
    "WorldV2Runtime",
]

WORLD_V2_STATE_DIR = "world_v2"
KERNEL_STATE_FILENAME = "kernel.json"
OBJECTS_STATE_FILENAME = "objects.json"
LOOP_STATE_FILENAME = "loop_state.json"
LOOP_STATE_SCHEMA = "world-v2-loop-state"
TOOL_OPS = ("observe", "list_objects", "create", "test", "mount", "compose", "unmount", "invoke", "advance_clock", "snapshot")
_OP_EFFECT = {
    "observe": "read",
    "list_objects": "read",
    "snapshot": "read",
    "test": "read",
    "create": "reversible",
    "compose": "reversible",
    "mount": "reversible",
    "unmount": "reversible",
    "advance_clock": "reversible",
}
_TARGETED_OPS = ("test", "mount", "unmount", "invoke")
_READS_NOW = re.compile(r"""\bargs\s*(?:\[\s*|\.get\(\s*)['"]now['"]""")


class _SharedWorld:
    """One kernel and one registry per state directory, shared by every runtime in the process."""

    def __init__(self, state_dir: Path, clock: Callable[[], float]) -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir = state_dir
        self.lock = threading.RLock()
        self.kernel = WorldKernel(state_dir / KERNEL_STATE_FILENAME, clock=clock)
        self.registry = OpenObjectRegistry(self.kernel, state_dir / OBJECTS_STATE_FILENAME)
        self.agents: list[str] = []


_SHARED: dict[str, _SharedWorld] = {}
_SHARED_LOCK = threading.Lock()


def _shared_world(state_dir: Path, clock: Callable[[], float]) -> _SharedWorld:
    key = str(state_dir.expanduser().resolve())
    with _SHARED_LOCK:
        world = _SHARED.get(key)
        if world is None:
            world = _SharedWorld(Path(key), clock)
            _SHARED[key] = world
        return world


def _optional(module: str, name: str) -> Any:
    """`module.name` when the module exists; errors raised while importing it propagate."""
    if importlib.util.find_spec(module) is None:
        return None
    return getattr(importlib.import_module(module), name, None)


def _plain(value: Any) -> Any:
    """JSON-ready copy of receipts and snapshots (dataclasses, tuples, frozensets)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _plain(dataclasses.asdict(value))
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_plain(v) for v in value)
    return value


def _accepts(fn: Callable, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _ceiling(value: Any) -> frozenset[str]:
    caps = frozenset(str(c) for c in (value if isinstance(value, (list, tuple, set, frozenset)) else (value,)))
    unknown = caps - CAP_TOKENS
    if unknown:
        raise ValueError(f"unknown capability tokens {sorted(unknown)}")
    return caps


class WorldV2Runtime:
    """Persistent unified world for one agent, shared with co-located agents on the same root."""

    def __init__(
        self,
        *,
        root_dir: Path,
        agent_id: str,
        clock: Callable[[], float] | None = None,
        cap_ceiling: tuple[str, ...] = ("read", "reversible"),
        seed_bootstrapper: Callable | None = None,
        loop_factory: Callable | None = None,
    ) -> None:
        agent = str(agent_id or "").strip()
        if not agent:
            raise ValueError("agent_id is required")
        self.agent_id = agent
        self.clock: Callable[[], float] = clock or time.time
        self.cap_ceiling = _ceiling(cap_ceiling)
        self.root_dir = Path(root_dir)
        self.state_dir = self.root_dir / WORLD_V2_STATE_DIR
        self.loop_state_path = self.state_dir / LOOP_STATE_FILENAME
        self._shared = _shared_world(self.state_dir, self.clock)
        self.kernel: WorldKernel = self._shared.kernel
        self.registry: OpenObjectRegistry = self._shared.registry
        with self._shared.lock:
            peers = tuple(a for a in self._shared.agents if a != agent)
            if agent not in self._shared.agents:
                self._shared.agents.append(agent)
            bootstrap = seed_bootstrapper or _optional("harness_agent.places.seed_objects", "bootstrap_personal_world")
            self.bootstrap_receipt: dict[str, Any] | None = None
            if bootstrap is not None:
                try:
                    self.bootstrap_receipt = _plain(bootstrap(
                        self.kernel, self.registry, agent_id=agent, cap_ceiling=tuple(sorted(self.cap_ceiling)),
                        now=float(self.clock()), peers=peers,
                    ))
                except Exception as exc:  # seeds are optional furniture: the world and Life still start
                    self.bootstrap_receipt = {"ok": False, "error": type(exc).__name__, "reason": str(exc)}
            self._ensure_self_entity()
            factory = loop_factory or _optional("harness_agent.runtime.world_loop", "TreeFirstWorldLoop")
            self.loop: Any = None
            if factory is not None:
                kwargs: dict[str, Any] = {"kernel": self.kernel, "registry": self.registry, "agent_id": agent, "clock": self.clock}
                if _accepts(factory, "allowed_cap"):
                    kwargs["allowed_cap"] = self.cap_ceiling
                if _accepts(factory, "invoke_action"):
                    kwargs["invoke_action"] = self._loop_invoke_action
                self.loop = factory(**kwargs)
                saved = self._read_loop_states().get(agent)
                if isinstance(saved, dict):
                    self.loop.restore(saved)
            self.persist()

    # -- state -------------------------------------------------------------------------

    @property
    def self_entity_id(self) -> str:
        """The agent as an individual (`id == owner`): the kernel meters, exposes to and observes it as `self`."""
        return self.agent_id

    def _ensure_self_entity(self) -> None:
        if self.kernel.get_entity(self.agent_id) is not None:
            return
        if "reversible" not in self.cap_ceiling:
            return
        self.kernel.create_entity(
            Entity(id=self.agent_id, kind="agent", owner=self.agent_id, vis=("*",)),
            actor_id=self.agent_id,
            allowed_cap=self.cap_ceiling,
        )

    def _read_loop_states(self) -> dict[str, Any]:
        if not self.loop_state_path.is_file():
            return {}
        raw = json.loads(atomic_read_text(self.loop_state_path))
        if not isinstance(raw, dict) or raw.get("schema") != LOOP_STATE_SCHEMA or not isinstance(raw.get("agents"), dict):
            raise ValueError(f"unreadable loop state at {self.loop_state_path}")
        return raw["agents"]

    def persist(self) -> None:
        """Write the kernel snapshot and this agent's loop state (the registry persists each change itself)."""
        with self._shared.lock:
            self.kernel.save()
            if self.loop is None:
                return
            state = _plain(self.loop.snapshot())
            with file_lock(self.loop_state_path.with_name(self.loop_state_path.name + ".lock")):
                agents = self._read_loop_states()
                agents[self.agent_id] = state
                body = {"agents": dict(sorted(agents.items())), "schema": LOOP_STATE_SCHEMA}
                atomic_write(self.loop_state_path, json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")

    # -- reads ---------------------------------------------------------------------------

    def observe(self, actor_id: str | None = None) -> dict[str, Any]:
        actor = str(actor_id or self.agent_id)
        with self._shared.lock:
            return {
                "agent_id": actor,
                "bootstrap": self.bootstrap_receipt if actor == self.agent_id else None,
                "objects": self.registry.list_objects(actor_id=actor),
                "self_entity_id": actor,
                "world": self.kernel.observe(actor),
                "world_version": self.kernel.version,
            }

    # -- tool surface ----------------------------------------------------------------------

    def _spec(self, raw: Any) -> OpenObjectSpec:
        if isinstance(raw, OpenObjectSpec):
            return raw
        if not isinstance(raw, Mapping):
            raise ValueError("spec must be an object spec mapping")
        return OpenObjectSpec.from_dict(raw)

    def _action_of(self, args: Mapping[str, Any]) -> Mapping[str, Any] | None:
        record = self.registry.get_object(str(args.get("object_id") or ""))
        actions = ((record or {}).get("spec") or {}).get("actions") or {}
        action = actions.get(str(args.get("action") or "")) if isinstance(actions, Mapping) else None
        return action if isinstance(action, Mapping) else None

    def _effect_of(self, op: str, args: Mapping[str, Any]) -> str:
        if op != "invoke":
            return _OP_EFFECT[op]
        effect = (self._action_of(args) or {}).get("effect")
        return effect if effect in CAP_TOKENS else "reversible"

    def _invoke_args(self, params: Mapping[str, Any], *, now: float | None = None) -> dict[str, Any]:
        """Sandboxed actions have no clock: hand `now` to the actions whose code reads it, unless the caller did."""
        raw = params.get("args")
        if raw is not None and not isinstance(raw, Mapping):
            raise ValueError("invoke args must be an object")
        args = dict(raw or {})
        code = str((self._action_of(params) or {}).get("code") or "")
        if "now" not in args and _READS_NOW.search(code):
            args["now"] = float(self.clock() if now is None else now)
        return args

    def _loop_invoke_action(
        self,
        actor: str,
        object_id: str,
        action: str,
        args: Mapping[str, Any],
        *,
        expected_version: int | None = None,
        allowed_cap: frozenset[str] | None = None,
        branch_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Shared invoke entrypoint for the world loop so time-sensitive actions get fresh tick `now`."""
        invoke_args = self._invoke_args(
            {"object_id": object_id, "action": action, "args": args},
            now=now,
        )
        return self.registry.invoke(
            actor,
            object_id,
            action,
            invoke_args,
            expected_version=expected_version,
            allowed_cap=allowed_cap,
            branch_id=branch_id,
        )

    def handle_tool_action(self, *, op: str, args: Mapping[str, Any] | None = None, actor_id: str | None = None) -> dict[str, Any]:
        """Run one DIY world primitive for `actor_id` (default: this agent) inside the capability ceiling."""
        name = str(op or "").strip()
        if name not in TOOL_OPS:
            return {"ok": False, "error": "unknown_op", "reason": f"op must be one of {', '.join(TOOL_OPS)}", "op": name}
        if args is not None and not isinstance(args, Mapping):
            return {"ok": False, "error": "invalid_args", "reason": "args must be an object", "op": name}
        params = dict(args or {})
        actor = str(actor_id or self.agent_id).strip()
        with self._shared.lock:
            try:
                requested = _ceiling(params.pop("allowed_cap", tuple(self.cap_ceiling)))
            except ValueError as exc:
                return {"ok": False, "error": "invalid_args", "reason": str(exc), "op": name}
            target = str(params.get("object_id") or "") if name in _TARGETED_OPS else ""
            if name == "mount" and self.kernel.get_entity(target) is None:
                target = ""  # a draft is not in the world yet: there is nothing to cross
            gate = self.kernel.check_boundary(
                actor, target_id=target, effect=self._effect_of(name, params),
                required_cap=requested, allowed_cap=self.cap_ceiling,
            )
            if not gate.get("ok"):
                return {"ok": False, "error": "refused", "refused": True, "reason": gate.get("reason"), "op": name,
                        "world_version": self.kernel.version}
            allowed = requested
            try:
                result = self._dispatch(name, params, actor, allowed)
            except (TypeError, ValueError, KeyError) as exc:
                return {"ok": False, "error": "invalid_args", "reason": str(exc), "op": name}
            if name not in ("observe", "list_objects", "snapshot"):
                self.persist()
            out = _plain(result) if isinstance(result, Mapping) else {"result": _plain(result)}
            out.setdefault("ok", True)
            out["op"] = name
            out["world_version"] = self.kernel.version
            return out

    def _dispatch(self, op: str, params: dict[str, Any], actor: str, allowed: frozenset[str]) -> Any:
        reg = self.registry
        vis = params.get("allowed_vis")
        allowed_vis = None if vis is None else tuple(str(v) for v in vis)
        if op == "observe":
            return self.observe(actor)
        if op == "list_objects":
            return {"objects": reg.list_objects(mounted_only=bool(params.get("mounted_only", True)), actor_id=actor)}
        if op == "snapshot":
            return {"kernel": self.kernel.snapshot(actor), "objects": reg.list_objects(mounted_only=False, actor_id=actor),
                    "loop": None if self.loop is None else self.loop.snapshot()}
        if op == "create":
            return reg.create(actor, self._spec(params["spec"]), allowed_cap=allowed, allowed_vis=allowed_vis)
        if op == "compose":
            sources = params.get("source_ids")
            if not isinstance(sources, (list, tuple)):
                raise ValueError("source_ids must be a list of object ids")
            return reg.compose(actor, self._spec(params["spec"]), tuple(str(s) for s in sources), allowed_cap=allowed, allowed_vis=allowed_vis)
        if op == "test":
            cases = params.get("test_cases", [])
            return reg.test(actor, str(params["object_id"]), list(cases) if isinstance(cases, (list, tuple)) else cases)
        if op == "mount":
            return reg.mount(actor, str(params["object_id"]), allowed_cap=allowed, allowed_vis=allowed_vis)
        if op == "unmount":
            return reg.unmount(actor, str(params["object_id"]), allowed_cap=allowed)
        if op == "invoke":
            expected = params.get("expected_version")
            return reg.invoke(
                actor, str(params["object_id"]), str(params["action"]), self._invoke_args(params),
                expected_version=None if expected is None else int(expected), allowed_cap=allowed,
                branch_id=str(params.get("branch_id") or ""),
            )
        now = params.get("now")
        if isinstance(now, bool):
            raise ValueError("now must be a finite number")
        moment = float(self.clock()) if now is None else float(now)
        return {"events": self.kernel.advance_clock(moment), "now": moment}

    # -- world loop ----------------------------------------------------------------------

    def tick(self, *, model_step: Callable[[dict[str, Any]], dict[str, Any]] | None = None, now: float | None = None) -> dict[str, Any]:
        """One world cycle: advance the clock, run one Tree-First loop step, persist."""
        moment = float(self.clock()) if now is None else float(now)
        with self._shared.lock:
            before = self.kernel.version
            events = self.kernel.advance_clock(moment)
            receipts = [] if self.loop is None else list(self.loop.step(model_step=model_step, now=moment))
            self.persist()
            return {
                "agent_id": self.agent_id,
                "clock_events": len(events),
                "llm_calls": sum(int(getattr(r, "llm_calls", 0) or 0) for r in receipts),
                "now": moment,
                "ok": True,
                "receipts": _plain(receipts),
                "world_version": self.kernel.version,
                "world_version_before": before,
            }
