"""Self-healing for the resident agent background service, without a model.

  - Quarantines corrupt JSON runtime state files to `<file>.corrupt.<ts>` (preserving
    data for inspection).
  - Re-attempts starting the agent background service in-process via
    `server.restart_background("agent")`.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import time

from harness.sdk import atomic_read_text, data
from harness_agent.memory import state

# Runtime state files that can be set aside and made anew. Nothing else is touched.
RECOVERABLE_JSON_FILES = ("life-state.json", "life.json", "places.json")


def _quarantine(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    target = path.with_name(f"{path.name}.corrupt.{stamp}")
    n = 1
    while target.exists():
        n += 1
        target = path.with_name(f"{path.name}.corrupt.{stamp}.{n}")
    shutil.move(str(path), str(target))
    return target


def heal_identity(directory: Path) -> list[str]:
    """Deterministically quarantine corrupt runtime state files in one identity folder. Returns human-readable descriptions of actions taken."""
    actions: list[str] = []
    if not directory.is_dir():
        return actions

    for name in RECOVERABLE_JSON_FILES:
        path = directory / name
        if not path.is_file():
            continue
        try:
            json.loads(atomic_read_text(path))
        except (OSError, ValueError):
            try:
                moved = _quarantine(path)
                actions.append(f"quarantined corrupt {name} -> {moved.name}")
            except OSError:
                continue

    return actions


def log_tail(max_lines: int = 80, log_dir: Path | None = None) -> str:
    """Return the last `max_lines` of `DATA/logs/host.log` (empty string if absent)."""
    folder = log_dir if log_dir is not None else data() / "logs"
    path = folder / "host.log"
    if not path.is_file():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max(1, int(max_lines)):])


def _target_identity_id(requested: str | None) -> str | None:
    if requested:
        return str(requested)
    found = state.current()
    if found:
        return found
    all_ids = state.identities()
    return all_ids[0] if all_ids else None


def _is_recovered(server, target_id: str | None) -> tuple[bool, dict[str, str]]:
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        return False, {}
    errors = dict(getattr(service, "errors", None) or {})
    if target_id is None:
        return True, errors
    try:
        life = service.life(target_id)
        return bool(life and life.alive), dict(getattr(service, "errors", None) or {})
    except Exception as error:
        errors[target_id] = f"{type(error).__name__}: {error}"
        return False, errors


def recover_host(server, *, identity: str | None = None) -> dict:
    """Quarantine what is corrupt, and start the agent background service anew."""
    healed: list[str] = []
    base = state.agents_root()
    if base.is_dir():
        for name in state.identities():
            healed += [f"{name}: {action}" for action in heal_identity(base / name)]
    if hasattr(server, "restart_background"):
        server.restart_background("agent")
    recovered, identity_errors = _is_recovered(server, _target_identity_id(identity))
    return {
        "ok": recovered,
        "recovered": recovered,
        "mode": "deterministic",
        "healed": healed,
        "problems": server.problems() if hasattr(server, "problems") else {},
        "identity_errors": identity_errors,
        "diagnosis": "",
        "log_tail": "" if recovered else log_tail(80),
    }
