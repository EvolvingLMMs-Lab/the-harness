"""Single-Agent isolated world runtime container and operator control surface (rules 1.6, 1.7, 3.4, 3.5, 3.7, 3.8, 6.3, 7.1-7.3, 8.1-8.4).

Each AgentWorldRuntime owns a completely isolated World, WorldClock, QuotaController,
OracleSlotManager, optional WorldModel, optional external AppClient, and a v2 Git-backed
Behavior Tree engine (`harness_agent.tree.reactions.Tree`), with zero shared state across
worlds. Operator controls sit outside the world, do not pass through App, do not mutate
any world object's content, and do not distinguish who caused an execution.
"""

from __future__ import annotations

import copy
from pathlib import Path
import threading
from typing import Any, Callable, Mapping, Sequence

from harness_agent.tree.reactions import Tree
from harness_agent.world.adaptation_policy import default_adaptation_strategy
from harness_agent.world.adaptation_types import (
    AdaptationStrategy,
    validate_adaptation_strategy,
    validate_dynamics_snapshot,
)
from harness_agent.world.agent_objects import (
    BEHAVIOR_TREE_OBJECT_NAME,
    BLACKBOARD_OBJECT_NAME,
    MEMORY_OBJECT_NAME,
    build_agent_handlers,
    build_agent_specs,
)
from harness_agent.world.app_client import AppClient
from harness_agent.world.app_objects import build_app_handlers, build_app_specs
from harness_agent.world.blackboard import build_blackboard_handlers
from harness_agent.world.clock import WorldClock
from harness_agent.world.errors import (
    AppDisconnectedError,
    BehaviorTreeError,
    BlackboardError,
    ModelError,
    WorldError,
    WorldStoppedError,
)
from harness_agent.world.execution import ExecutionRecord, ProgramHandler
from harness_agent.world.memory_objects import build_memory_handlers
from harness_agent.world.model import ModelBackend, ModelOutput, WorldModel
from harness_agent.world.object import ObjectView, ProgramSpec
from harness_agent.world.oracle_context import OracleSlotManager
from harness_agent.world.permissions import PermissionPolicy
from harness_agent.world.quota import QuotaController, QuotaPolicy, QuotaSnapshot
from harness_agent.world.signal_types import SignalFieldStrategy
from harness_agent.world.tree_maintenance import (
    MechanicalTreeMaintenancePolicy,
    TreeMaintenancePolicy,
    validate_maintenance_policy,
)
from harness_agent.world.tree_object import (
    build_tree_object_handlers,
    extract_tree_initial_meta,
)
from harness_agent.world.world import BootCall, DispatchResult, World


class AgentWorldRuntime:
    """Isolated single-Agent world runtime wiring Layers 1-4."""

    def __init__(
        self,
        world_id: str,
        root_dir: str | Path,
        participant_id: str,
        *,
        app_client: AppClient | None = None,
        model_backend: ModelBackend | None = None,
        quota_policy: QuotaPolicy | None = None,
        initial_time: float | None = None,
        agent_appearance: Mapping[str, dict[str, Any]] | Sequence[str] | None = None,
        agent_permissions: PermissionPolicy | dict[str, Any] | None = None,
        agent_clock_action: dict[str, Any] | list[dict[str, Any]] | None = None,
        terminal_permissions: PermissionPolicy | dict[str, Any] | None = None,
        initial_catalog_entries: Sequence[dict[str, Any]] | None = None,
        approval_decider: Callable[[str | None, ObjectView, str, dict[str, Any]], bool] | None = None,
        extra_handlers: Mapping[str, ProgramHandler] | None = None,
        extra_agent_programs: Mapping[str, ProgramSpec | dict[str, Any]] | None = None,
        signal_strategy: SignalFieldStrategy | None = None,
        initial_tree_nodes: Sequence[Mapping[str, Any]] | None = None,
        adaptation_strategy: AdaptationStrategy | None = None,
        adaptation_seed: int | None = None,
        maintenance_policy: TreeMaintenancePolicy | None = None,
        max_oracle_steps: int = 1,
        agent_profile: Mapping[str, Any] | None = None,
    ) -> None:
        if not isinstance(participant_id, str) or not participant_id.strip():
            raise WorldError("participant_id must be a non-empty string", code="invalid_participant_id")
        if isinstance(max_oracle_steps, bool) or not isinstance(max_oracle_steps, int) or max_oracle_steps < 1:
            raise WorldError("max_oracle_steps must be an integer >= 1", code="invalid_config")

        self.world_id: str = world_id
        self.root_dir: Path = Path(root_dir).resolve()
        self.participant_id: str = participant_id.strip()
        self.app_client: AppClient | None = app_client

        self._agent_appearance = agent_appearance
        self._agent_permissions = agent_permissions
        self._agent_clock_action = agent_clock_action
        self._terminal_permissions = terminal_permissions
        self._initial_catalog_entries = initial_catalog_entries
        self._extra_agent_programs = extra_agent_programs
        self._max_oracle_steps: int = max_oracle_steps
        self._agent_profile: dict[str, Any] | None = (
            copy.deepcopy(dict(agent_profile)) if agent_profile is not None else None
        )

        self._state_lock = threading.RLock()
        self._started: bool = False
        self._stopped: bool = False

        # Host-level isolated Behavior Tree repo (telemetry outside Git repo keeps worktree clean).
        tree_base = self.root_dir / ".world" / "agent_tree"
        try:
            self.behavior_tree: Tree = Tree(
                identity=None,
                profile="v2",
                repo_dir=tree_base / "repo",
                stats_path=tree_base / "tree-stats.json",
                seed_nodes=initial_tree_nodes,
                use_dynamics=False,
            )
        except (ValueError, RuntimeError) as exc:
            raise BehaviorTreeError(str(exc), code="invalid_behavior_tree") from exc

        # Host-level pluggable adaptation strategy (tree-dynamics.json lives outside Git repo).
        if adaptation_strategy is not None:
            validate_adaptation_strategy(adaptation_strategy)
            self.adaptation_strategy: AdaptationStrategy = adaptation_strategy
        else:
            self.adaptation_strategy = default_adaptation_strategy(
                path=tree_base / "tree-dynamics.json",
                seed=adaptation_seed,
            )

        # Host-level pluggable mechanical Behavior Tree self-maintenance policy (clause 9.5).
        if maintenance_policy is not None:
            self.maintenance_policy: TreeMaintenancePolicy = validate_maintenance_policy(maintenance_policy)
        else:
            self.maintenance_policy = MechanicalTreeMaintenancePolicy()

        # Host-level Oracle pure-function context slot manager (not a world object).
        self.oracle_slots: OracleSlotManager = OracleSlotManager(
            get_model=lambda: self.model,
            is_stopped=lambda: self.stopped,
        )

        handlers: dict[str, ProgramHandler] = {}
        handlers.update(build_app_handlers(lambda: self.app_client))
        handlers.update(
            build_agent_handlers(
                get_oracle_slots=lambda: self.oracle_slots,
                get_host_metrics=self._host_metrics_snapshot,
                get_tree_handle=lambda: self.behavior_tree,
                get_adaptation=lambda: self.adaptation_strategy,
                get_maintenance_policy=lambda: self.maintenance_policy,
                run_blank_model=self._run_blank_model,
                schedule_flip_timer=self._schedule_flip_timer,
                cancel_flip_timer=self._cancel_flip_timer,
                get_world_state_version=lambda: self.world.state_version,
                max_oracle_steps=self._max_oracle_steps,
            )
        )
        handlers.update(build_tree_object_handlers(lambda: self.behavior_tree))
        handlers.update(
            build_blackboard_handlers(
                verify_local_field=self._verify_blackboard_local_field,
                get_host_metrics=self._host_metrics_snapshot,
            )
        )
        handlers.update(build_memory_handlers())
        if extra_handlers:
            handlers.update(extra_handlers)

        self.world: World = World(
            world_id=world_id,
            root_dir=self.root_dir,
            handlers=handlers,
            approval_decider=approval_decider,
            signal_strategy=signal_strategy,
        )
        self.clock: WorldClock = WorldClock(
            self.world,
            initial_time=initial_time,
            on_tick_guard=self._ensure_not_stopped,
        )
        self.quota: QuotaController = QuotaController(
            policy=quota_policy,
            time_fn=self.clock.now,
        )
        self.model: WorldModel | None = (
            WorldModel(
                backend=model_backend,
                quota=self.quota,
                is_stopped=lambda: self.stopped,
            )
            if model_backend is not None
            else None
        )

    def _schedule_flip_timer(self, fire_at: float, payload: Mapping[str, Any] | None = None) -> str:
        return self.clock.schedule_timer(fire_at, timer_id="dynamics_flip", payload=payload)

    def _cancel_flip_timer(self) -> bool:
        return self.clock.cancel_timer("dynamics_flip")

    def _read_agent_external_field(self) -> tuple[dict[str, Any], float]:
        agent_id = self.world.resolve_path("/Agent")
        if agent_id is None:
            return {"location": None, "entries": {}}, 0.0
        raw_field = self.world.observe_local_field(agent_id).to_dict()
        excluded: set[str] = {agent_id}
        for comp_name in (BLACKBOARD_OBJECT_NAME, BEHAVIOR_TREE_OBJECT_NAME, MEMORY_OBJECT_NAME):
            cid = self.world.resolve_path(f"/Agent/{comp_name}")
            if cid is not None:
                excluded.add(cid)
        raw_entries = raw_field.get("entries")
        filtered: dict[str, Any] = {}
        peak = 0.0
        if isinstance(raw_entries, Mapping):
            for sid, item in raw_entries.items():
                if str(sid) in excluded:
                    continue
                filtered[str(sid)] = copy.deepcopy(item)
                if isinstance(item, Mapping):
                    sval = item.get("received_strength", 0.0)
                    if not isinstance(sval, bool) and isinstance(sval, (int, float)) and float(sval) > peak:
                        peak = float(sval)
        return {"location": raw_field.get("location"), "entries": filtered}, peak

    def _schedule_initial_flip_timer(self) -> None:
        if self.model is None:
            return
        metrics = self._host_metrics_snapshot()
        now = float((metrics.get("clock") or {}).get("now", 0.0))
        ext_field, peak = self._read_agent_external_field()
        snap = self.adaptation_strategy.dynamics.evaluate(
            now=now,
            nodes=list(self.behavior_tree.data.get("nodes", ())),
            local_field=ext_field,
            quota_snapshot=metrics["quota"],
            oracle_configured=True,
        )
        validate_dynamics_snapshot(snap, max_local_field_strength=peak)
        if snap.next_flip_at is not None and snap.next_flip_at > now:
            self._schedule_flip_timer(
                snap.next_flip_at,
                {"kind": "dynamics_flip", "target_at": snap.next_flip_at},
            )
        else:
            self._cancel_flip_timer()

    def _host_metrics_snapshot(self) -> dict[str, Any]:
        snap = self.quota.snapshot()
        return {
            "clock": {"now": float(self.clock.now())},
            "quota": {
                "unit": snap.unit,
                "limit": snap.limit,
                "used": snap.used,
                "remaining": snap.remaining,
                "window_seconds": snap.window_seconds,
                "available": bool(self.quota.can_execute(0.0)),
            },
            "oracle": {"configured": self.model is not None},
        }

    def _verify_blackboard_local_field(
        self,
        caller_id: str | None,
        reported_location: str | None,
        reported_source_ids: Sequence[str],
    ) -> None:
        """Truthfulness-only validator ensuring /Agent/黑板 never accepts non-local signals."""
        observer_id = caller_id if caller_id is not None else self.world.resolve_path("/Agent")
        if observer_id is None:
            raise BlackboardError("Observer object does not exist for local field verification", code="non_local_signal")
        actual = self.world.observe_local_field(observer_id)
        if reported_location != actual.location:
            raise BlackboardError(
                f"Reported location {reported_location!r} does not match observer's current location {actual.location!r}",
                code="non_local_signal",
            )
        for sid in reported_source_ids:
            if sid not in actual.entries:
                raise BlackboardError(
                    f"Signal source {sid!r} is not observable at observer's current location",
                    code="non_local_signal",
                )

    @property
    def started(self) -> bool:
        with self._state_lock:
            return self._started

    @property
    def stopped(self) -> bool:
        with self._state_lock:
            return self._stopped

    def _ensure_not_stopped(self) -> None:
        if self.stopped:
            raise WorldStoppedError(f"World runtime {self.world_id!r} has stopped")

    def start(self, *, connect_app: bool = True) -> tuple[ExecutionRecord, ...]:
        """Boot the world (once on initial creation) and optionally connect to external App."""
        with self._state_lock:
            self._ensure_not_stopped()

        records: tuple[ExecutionRecord, ...] = ()
        if not self.world.booted:
            initial_objects = [
                *build_app_specs(
                    terminal_permissions=self._terminal_permissions,
                    initial_catalog_entries=self._initial_catalog_entries,
                ),
                *build_agent_specs(
                    self.participant_id,
                    appearance=self._agent_appearance,
                    permissions=self._agent_permissions,
                    extra_programs=self._extra_agent_programs,
                    clock_action=self._agent_clock_action,
                    tree_initial_meta=extract_tree_initial_meta(self.behavior_tree),
                    profile=self._agent_profile,
                ),
            ]
            records = self.world.boot(
                initial_objects,
                boot_calls=(
                    BootCall("/App", "boot"),
                    BootCall("/Agent", "boot"),
                ),
            )

        with self._state_lock:
            self._started = True

        if self.model is not None:
            self._schedule_initial_flip_timer()

        if connect_app and self.app_client is not None:
            self.connect_app()

        return records

    def _on_external_app_event(self, envelope: dict[str, Any]) -> None:
        if self.stopped:
            return
        self.world.dispatch_event("app_external", envelope)

    # ------------------------------------------------------------------
    # Clock, Agent Tick & Model operations
    # ------------------------------------------------------------------

    def tick_agent(
        self,
        *,
        trigger: Mapping[str, Any] | None = None,
        app_event: Mapping[str, Any] | None = None,
        tensions: Sequence[Mapping[str, Any]] | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Drive one /Agent:决策 tick strictly through world execution & object permissions."""
        self._ensure_not_stopped()
        agent_id = self.world.resolve_path("/Agent")
        if agent_id is None:
            raise WorldError("/Agent does not exist in this world", code="agent_missing")
        call_args: dict[str, Any] = {}
        if trigger is not None:
            call_args["trigger"] = copy.deepcopy(dict(trigger))
        if app_event is not None:
            call_args["app_event"] = copy.deepcopy(dict(app_event))
        if tensions is not None:
            call_args["tensions"] = copy.deepcopy([dict(t) for t in tensions])
        rec, exc = self.world._execute_action(
            target_id=agent_id,
            program_name="决策",
            args=call_args,
            reason="call",
            cause_id="runtime_tick",
            event_category=None,
            caller_id=agent_id,
            depth=0,
        )
        if exc is not None and raise_on_error:
            raise exc
        payload = copy.deepcopy(dict(rec.result)) if isinstance(rec.result, Mapping) else {}
        payload["action_id"] = rec.action_id
        payload["record_status"] = rec.status
        if rec.error is not None:
            payload["error"] = copy.deepcopy(rec.error)
        return payload

    def advance_clock(self, delta_seconds: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the world clock by delta_seconds and dispatch the resulting 'clock' event."""
        self._ensure_not_stopped()
        return self.clock.advance(delta_seconds, raise_on_error=raise_on_error)

    def advance_clock_to(self, target_ts: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the world clock monotonically to target_ts and dispatch a 'clock' event."""
        self._ensure_not_stopped()
        return self.clock.advance_to(target_ts, raise_on_error=raise_on_error)

    def advance_to_next_flip(
        self,
        *,
        max_advance: float | None = None,
        raise_on_error: bool = False,
    ) -> DispatchResult | None:
        """Advance the world clock directly to the next scheduled exact flip timer (zero polling)."""
        self._ensure_not_stopped()
        return self.clock.advance_to_next_timer(
            max_advance=max_advance,
            raise_on_error=raise_on_error,
        )

    def _run_blank_model(self, blank_context: Mapping[str, Any]) -> ModelOutput:
        """Execute a stateless persona-free blank-model fallback strictly via WorldModel (3.7, 3.8)."""
        self._ensure_not_stopped()
        if self.model is None:
            raise ModelError("No model backend is configured on this world runtime")
        return self.model.execute(dict(blank_context))

    def run_tree_maintenance(
        self,
        *,
        now: float | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Run mechanical Behavior Tree maintenance (e.g. dead-leaf pruning) via /Agent permissions."""
        self._ensure_not_stopped()
        agent_id = self.world.resolve_path("/Agent")
        if agent_id is None:
            raise WorldError("/Agent does not exist in this world", code="agent_missing")
        call_args: dict[str, Any] = {"mode": "prune"}
        if now is not None:
            call_args["now"] = float(now)
        rec, exc = self.world._execute_action(
            target_id=agent_id,
            program_name="维护行为树",
            args=call_args,
            reason="call",
            cause_id="runtime_tree_maintenance",
            event_category=None,
            caller_id=agent_id,
            depth=0,
        )
        if exc is not None and raise_on_error:
            raise exc
        payload = copy.deepcopy(dict(rec.result)) if isinstance(rec.result, Mapping) else {}
        payload["action_id"] = rec.action_id
        payload["record_status"] = rec.status
        if rec.error is not None:
            payload["error"] = copy.deepcopy(rec.error)
        return payload

    def handle_counterexample_split(
        self,
        *,
        leaf_name: str,
        counterexample_view: Mapping[str, Any],
        positive_view: Mapping[str, Any] | None = None,
        now: float | None = None,
        use_blank_model_fallback: bool = True,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Run 0-model-first counterexample splitting (with optional blank-model fallback) via /Agent/行为树."""
        self._ensure_not_stopped()
        agent_id = self.world.resolve_path("/Agent")
        if agent_id is None:
            raise WorldError("/Agent does not exist in this world", code="agent_missing")
        call_args: dict[str, Any] = {
            "mode": "counterexample_split",
            "leaf_name": str(leaf_name),
            "counterexample_view": copy.deepcopy(dict(counterexample_view)),
            "use_blank_model_fallback": bool(use_blank_model_fallback),
        }
        if positive_view is not None:
            call_args["positive_view"] = copy.deepcopy(dict(positive_view))
        if now is not None:
            call_args["now"] = float(now)
        rec, exc = self.world._execute_action(
            target_id=agent_id,
            program_name="维护行为树",
            args=call_args,
            reason="call",
            cause_id="runtime_counterexample_split",
            event_category=None,
            caller_id=agent_id,
            depth=0,
        )
        if exc is not None and raise_on_error:
            raise exc
        payload = copy.deepcopy(dict(rec.result)) if isinstance(rec.result, Mapping) else {}
        payload["action_id"] = rec.action_id
        payload["record_status"] = rec.status
        if rec.error is not None:
            payload["error"] = copy.deepcopy(rec.error)
        return payload

    def execute_model(self, context: Any, *, estimated_cost: float = 0.0) -> ModelOutput:
        """Execute the world's model with context under the world's quota and stop controls."""
        self._ensure_not_stopped()
        if self.model is None:
            raise ModelError("No model backend is configured on this world runtime")
        return self.model.execute(context, estimated_cost=estimated_cost)

    # ------------------------------------------------------------------
    # Operator control surface (outside the world, does not touch objects or App)
    # ------------------------------------------------------------------

    def set_quota(self, new_limit: float) -> QuotaSnapshot:
        """Adjust the world's quota limit from outside the world."""
        return self.quota.set_limit(new_limit)

    def set_quota_policy(self, policy: QuotaPolicy) -> QuotaSnapshot:
        """Replace the world's quota policy (unit, limit, window) from outside the world."""
        return self.quota.set_policy(policy)

    def replenish_quota(self, amount: float | None = None) -> QuotaSnapshot:
        """Replenish or reset used quota from outside the world."""
        return self.quota.replenish(amount)

    def cancel_model_execution(self, exec_id: str | None = None) -> int:
        """Cancel an active model execution (or all active executions) without mutating world objects."""
        if self.model is None:
            return 0
        return self.model.cancel(exec_id)

    def connect_app(self) -> None:
        """Connect the external App client and begin delivering external events into /App."""
        self._ensure_not_stopped()
        if self.app_client is None:
            raise AppDisconnectedError("No AppClient is configured on this world runtime")
        self.app_client.connect(self._on_external_app_event)

    def disconnect_app(self) -> None:
        """Disconnect the external App client so zero external events can enter this world."""
        if self.app_client is not None:
            self.app_client.disconnect()

    def stop(self) -> None:
        """Stop realtime clock, disconnect App, cancel active model executions, and halt this world.

        Stopping the world does not mutate any object's content; world.state_bytes() remains
        byte-for-byte identical before and after stop().
        """
        with self._state_lock:
            self._stopped = True
        self.clock.stop_realtime()
        self.disconnect_app()
        if self.model is not None:
            self.model.cancel()

    def __enter__(self) -> AgentWorldRuntime:
        if not self.started:
            self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
