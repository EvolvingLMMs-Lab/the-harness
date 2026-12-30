"""NullTaskPolicy: pure no-op strategy for zero-task independence (spec 6.2)."""

from __future__ import annotations

from typing import Any, Mapping

from .protocol import TaskPolicyContext


class NullTaskPolicy:
    """No-op task policy: injects zero automatic tasks and performs zero auto-verification."""

    @property
    def policy_id(self) -> str:
        return "null"

    def on_startup(self, ctx: TaskPolicyContext) -> None:
        return None

    def on_participant_ready(self, ctx: TaskPolicyContext, participant_id: str) -> None:
        return None

    def on_app_event(self, ctx: TaskPolicyContext, event: Mapping[str, Any]) -> None:
        return None

    def on_periodic_tick(self, ctx: TaskPolicyContext, now_ts: float) -> None:
        return None
