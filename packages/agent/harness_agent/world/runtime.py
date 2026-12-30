"""Single-Agent isolated world runtime container and operator control surface (rules 1.6, 1.7, 3.4, 3.5, 3.7, 3.8).

Each AgentWorldRuntime owns a completely isolated World, WorldClock, QuotaController,
optional WorldModel, and optional external AppClient, with zero shared state across worlds.
Operator controls sit outside the world, do not pass through App, do not mutate any world
object's content, and do not distinguish who caused an execution.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Callable, Mapping, Sequence

from harness_agent.world.agent_objects import build_agent_handlers, build_agent_specs
from harness_agent.world.app_client import AppClient
from harness_agent.world.app_objects import build_app_handlers, build_app_specs
from harness_agent.world.clock import WorldClock
from harness_agent.world.errors import (
    AppDisconnectedError,
    ModelError,
    WorldError,
    WorldStoppedError,
)
from harness_agent.world.execution import ExecutionRecord, ProgramHandler
from harness_agent.world.model import ModelBackend, ModelOutput, WorldModel
from harness_agent.world.object import ObjectView, ProgramSpec
from harness_agent.world.permissions import PermissionPolicy
from harness_agent.world.quota import QuotaController, QuotaPolicy, QuotaSnapshot
from harness_agent.world.signal_types import SignalFieldStrategy
from harness_agent.world.world import BootCall, DispatchResult, World


class AgentWorldRuntime:
    """Isolated single-Agent world runtime wiring Layer 2 initial world state."""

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
    ) -> None:
        if not isinstance(participant_id, str) or not participant_id.strip():
            raise WorldError("participant_id must be a non-empty string", code="invalid_participant_id")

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

        self._state_lock = threading.RLock()
        self._started: bool = False
        self._stopped: bool = False

        handlers: dict[str, ProgramHandler] = {}
        handlers.update(build_app_handlers(lambda: self.app_client))
        handlers.update(build_agent_handlers())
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

        if connect_app and self.app_client is not None:
            self.connect_app()

        return records

    def _on_external_app_event(self, envelope: dict[str, Any]) -> None:
        if self.stopped:
            return
        self.world.dispatch_event("app_external", envelope)

    # ------------------------------------------------------------------
    # Clock & Model operations
    # ------------------------------------------------------------------

    def advance_clock(self, delta_seconds: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the world clock by delta_seconds and dispatch the resulting 'clock' event."""
        self._ensure_not_stopped()
        return self.clock.advance(delta_seconds, raise_on_error=raise_on_error)

    def advance_clock_to(self, target_ts: float, *, raise_on_error: bool = False) -> DispatchResult:
        """Advance the world clock monotonically to target_ts and dispatch a 'clock' event."""
        self._ensure_not_stopped()
        return self.clock.advance_to(target_ts, raise_on_error=raise_on_error)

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
