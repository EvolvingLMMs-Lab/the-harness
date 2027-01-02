"""Pluggable App task policy package (spec 6.2, 2.3).

All policies and declarative JSON packs in this package are replaceable
App-side strategies completely decoupled from the world kernel, Agent core,
and the other seven App capability services.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .null_policy import NullTaskPolicy
from .pack_policy import BountyOnlyTaskPolicy, DeclarativePackTaskPolicy
from .protocol import TaskPolicy, TaskPolicyContext
from .spec_eval import evaluate_condition, validate_condition

DEFAULT_ONBOARDING_PACK_PATH: Path = Path(__file__).resolve().parent / "packs" / "default_onboarding_v1.json"


def build_task_policy(
    spec: TaskPolicy | str | None = None,
    *,
    task_pack_path: Path | str | None = None,
) -> TaskPolicy:
    """Resolve a policy instance or configuration string into a `TaskPolicy`."""
    if spec is None:
        return NullTaskPolicy()
    if isinstance(spec, str):
        clean = spec.strip()
        if not clean or clean.lower() == "null":
            return NullTaskPolicy()
        if clean.lower() in ("bounty", "bounty_only"):
            return BountyOnlyTaskPolicy()
        if clean.lower() in ("onboarding", "default_onboarding", "default_onboarding_v1"):
            pack_path = Path(task_pack_path) if task_pack_path is not None else DEFAULT_ONBOARDING_PACK_PATH
            return DeclarativePackTaskPolicy.from_file(pack_path)
        if clean.startswith("pack:"):
            target = clean[len("pack:") :].strip()
            if not target:
                raise ValueError("task policy 'pack:' requires a JSON pack path")
            candidate = Path(target)
            if not candidate.is_file() and target == "default_onboarding_v1":
                candidate = DEFAULT_ONBOARDING_PACK_PATH
            return DeclarativePackTaskPolicy.from_file(candidate)
        raise ValueError(f"unknown task policy spec: {spec!r}")
    if isinstance(spec, TaskPolicy):
        return spec
    raise TypeError(f"task_policy must implement TaskPolicy or be a spec string, got {type(spec).__name__}")


__all__ = [
    "BountyOnlyTaskPolicy",
    "DEFAULT_ONBOARDING_PACK_PATH",
    "DeclarativePackTaskPolicy",
    "NullTaskPolicy",
    "TaskPolicy",
    "TaskPolicyContext",
    "build_task_policy",
    "evaluate_condition",
    "validate_condition",
]
