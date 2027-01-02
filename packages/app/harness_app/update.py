"""/api/app/update: the desktop app's own update, between the page and the desktop shell.

The shell (packages/app/shell) checks, downloads and verifies the update with the Tauri updater
and installs it only when the owner clicks Restart to update (the page's button, the identity
menu, the tray), or when an autonomous agent requests an L4-guarded idle restart with
`app.agent_self_update = true`. It holds no page of its own, so it reports here every second
and takes what the page asked for in the answer:

    GET                       what the page shows: this version, app.update, the shell's state
                              (checking, downloading with its progress, ready with the version,
                              error), a restart that waits and for what, a pip install's newest
                              release on PyPI
    POST {action: check}      check now (a pip install: PyPI, answered at once)
    POST {action: restart, chat, view, interrupt}
                              install and restart once nothing is at work (no identity busy in a
                              chat, no session running); interrupt: now, ending what runs. The
                              chat and view reopen after the restart
    POST {action: cancel}     the restart no longer waits
    POST {action: dismiss, version}
                              the button leaves the left column for that version (it stays in the
                              identity menu and the tray)
    POST {action: shell, state}
                              the shell's report; answered with {mode, requests, restart,
                              language}: language is general.language (system, zh or en),
                              which the tray's words follow as the page's do

A pip install has no shell: `harness update` updates it (harness/update.py)."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import threading
import time

# Seconds after the shell's last report while it counts as present.
SHELL_SECONDS = 15.0
MODES = ("default", "start", "manual", "none")
GUARD_FILE = "self-update-guard.json"
MAX_FAILED_ATTEMPTS = 2

_lock = threading.Lock()
_shell = {"state": None, "seen": 0.0}
_requests: list = []
_pending: dict | None = None
_last_chat: dict = {}
_reconciled_for: set[str] = set()


def reset() -> None:
    """Forget everything (a new host starts with nothing; tests)."""
    global _pending
    with _lock:
        _shell.update(state=None, seen=0.0)
        _requests.clear()
        _pending = None
        _last_chat.clear()
        _reconciled_for.clear()


def _one(body, key, default=None):
    value = body.get(key, default)
    return value[0] if isinstance(value, list) else value


def mode(server) -> str:
    """app.update as config.toml has it (read raw: the shell asks every second)."""
    from harness.sdk import read

    app = getattr(server, "app", None)
    try:
        value = (read(app.directory).get("app") or {}).get("update") if app is not None else None
    except Exception:
        value = None
    return value if value in MODES else "default"


def agent_self_update_enabled(server) -> bool:
    """L4 owner switch: app.agent_self_update as config.toml has it (defaults to False)."""
    from harness.sdk import read

    app = getattr(server, "app", None)
    try:
        value = (read(app.directory).get("app") or {}).get("agent_self_update") if app is not None else None
    except Exception:
        value = None
    return bool(value)


def _set_agent_self_update(server, enabled: bool) -> None:
    """Persist app.agent_self_update in config.toml atomically (used by the L4 circuit breaker)."""
    from harness.sdk import change

    app = getattr(server, "app", None)
    directory = getattr(app, "directory", None) if app is not None else None
    if directory is None:
        return

    def _mutate(data: dict) -> None:
        section = data.get("app")
        if not isinstance(section, dict):
            section = {}
            data["app"] = section
        section["agent_self_update"] = bool(enabled)

    change(directory, _mutate)


def language(server) -> str:
    """general.language as config.toml has it: the page's language, which the shell's own
    words (the tray, its notifications) follow; system is the system's."""
    from harness.sdk import read

    app = getattr(server, "app", None)
    try:
        value = (read(app.directory).get("general") or {}).get("language") if app is not None else None
    except Exception:
        value = None
    return value if value in ("zh", "en") else "system"


def _telemetry(server, op: str, **kwargs):
    providers = getattr(server, "telemetry_providers", None)
    fn = providers.get("agent") if isinstance(providers, dict) else None
    if callable(fn):
        try:
            return fn(op, **kwargs)
        except Exception:
            return None
    return None


def _emit_system_event(server, event_type: str, payload: dict) -> None:
    plat = getattr(server, "platform", None)
    events = getattr(plat, "events", None) if plat is not None else None
    if events is not None and callable(getattr(events, "emit", None)):
        try:
            events.emit("system", event_type, "system", "host", "update", payload, audience=None)
        except Exception:
            pass


def busy(server) -> list:
    """What is at work: optional registered runtime busy items, and sessions running in the host."""
    rows = []
    tele_busy = _telemetry(server, "busy")
    if isinstance(tele_busy, list):
        for item in tele_busy:
            if isinstance(item, dict):
                rows.append(dict(item))
    running = getattr(server, "running", None)
    if callable(running) and running():
        rows.append({"session": True})
    return rows


def owner_active(server, now: float | None = None) -> bool:
    """True when an optional registered telemetry provider reports active physical user input."""
    got = _telemetry(server, "owner_active", now=now)
    return bool(got)


def _build_number(pre: str) -> int | None:
    if not pre or "." not in pre:
        return None
    tail = pre.rsplit(".", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _version_newer(current: str, candidate: str) -> bool:
    """Mirror the desktop shell's version ordering (handles both semver and `-dev.N` builds)."""
    cur = str(current or "").strip().lstrip("v")
    cand = str(candidate or "").strip().lstrip("v")
    if not cur or not cand or cur == cand:
        return False
    c_base, _, c_pre = cur.partition("-")
    n_base, _, n_pre = cand.partition("-")
    c_build = _build_number(c_pre)
    n_build = _build_number(n_pre)
    if c_build is not None and n_build is not None:
        return n_build > c_build
    c_nums = tuple(int(p) if p.isdigit() else 0 for p in c_base.split("."))
    n_nums = tuple(int(p) if p.isdigit() else 0 for p in n_base.split("."))
    if n_nums != c_nums:
        return n_nums > c_nums
    if c_pre and not n_pre:
        return True
    if not c_pre and n_pre:
        return False
    return n_pre > c_pre


def _version_reached(current: str, target: str) -> bool:
    """True iff `current` equals `target` or is strictly newer than `target`."""
    cur = str(current or "").strip().lstrip("v")
    tgt = str(target or "").strip().lstrip("v")
    if not cur or not tgt:
        return False
    return cur == tgt or _version_newer(tgt, cur)


def _guard_path(server) -> Path | None:
    app = getattr(server, "app", None)
    directory = getattr(app, "directory", None) if app is not None else None
    return Path(directory) / GUARD_FILE if directory is not None else None


def _read_guard(server) -> dict | None:
    path = _guard_path(server)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_guard(server, data: dict) -> None:
    path = _guard_path(server)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _clear_guard(server) -> None:
    path = _guard_path(server)
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _trip_circuit_breaker(server, guard: dict, running_version: str) -> dict:
    """Auto-disable `app.agent_self_update`, clear guard, and emit a host update event."""
    target = str(guard.get("target_version") or "")
    attempts = int(guard.get("attempts") or 0)
    identity = guard.get("identity")
    chat = guard.get("chat") or "main"
    _set_agent_self_update(server, False)
    _clear_guard(server)
    info = {
        "status": "circuit_breaker_tripped",
        "attempts": attempts,
        "target_version": target,
        "running_version": running_version,
        "identity": identity,
        "chat": chat,
        "reason": str(guard.get("reason") or ""),
    }
    _emit_system_event(server, "host.update.available", info)
    return info


def reconcile_self_update_guard(server, *, current_version: str | None = None, force: bool = False) -> dict | None:
    """Inspect `self-update-guard.json` after a restart.

    - If the running version reached `target_version`, clears the guard and emits a standard
      `host.update.available` system event.
    - If `target_version` was NOT reached after `MAX_FAILED_ATTEMPTS` restarts, trips the L4
      circuit breaker: sets `app.agent_self_update = false`, clears the guard, and emits an event.
    """
    path = _guard_path(server)
    if path is None:
        return None
    key = str(path.resolve())
    succeeded_info: dict | None = None
    trip_guard: dict | None = None
    trip_running = ""

    with _lock:
        if not force and key in _reconciled_for:
            return None
        shell_state = dict(_shell["state"]) if _present() else None

        guard = _read_guard(server)
        if not guard:
            _reconciled_for.add(key)
            return None

        # Do not reconcile inside the same process that just handed off the restart to the shell
        # (unless a caller explicitly forces reconciliation in tests).
        if not force and guard.get("pid") == os.getpid():
            return None

        running = str(current_version or (shell_state or {}).get("current") or "").strip()
        if not running:
            # Wait until the desktop shell reports its current version on boot.
            return None

        identity = guard.get("identity")
        target = str(guard.get("target_version") or "")
        if _version_reached(running, target):
            _clear_guard(server)
            _reconciled_for.add(key)
            succeeded_info = {
                "status": "succeeded",
                "version": running,
                "target_version": target,
                "from_version": str(guard.get("from_version") or ""),
                "identity": identity,
                "chat": str(guard.get("chat") or "main"),
                "reason": str(guard.get("reason") or ""),
            }
        else:
            attempts = int(guard.get("attempts") or 0)
            if attempts >= MAX_FAILED_ATTEMPTS:
                _clear_guard(server)
                _reconciled_for.add(key)
                trip_guard = dict(guard)
                trip_running = running
            else:
                # First failed attempt: preserve the guard with updated diagnostics so a second failed
                # attempt trips the circuit breaker.
                guard["last_failed_at"] = time.time()
                guard["last_running_version"] = running
                _write_guard(server, guard)
                _reconciled_for.add(key)
                return {
                    "status": "failed_attempt",
                    "attempts": attempts,
                    "target_version": target,
                    "running_version": running,
                }

    # Emit event strictly after releasing `_lock`.
    if succeeded_info is not None:
        _emit_system_event(server, "host.update.available", succeeded_info)
        return succeeded_info

    if trip_guard is not None:
        return _trip_circuit_breaker(server, trip_guard, trip_running)
    return None


def _present(now=None) -> bool:
    return _shell["state"] is not None and (now or time.time()) - _shell["seen"] < SHELL_SECONDS


def _installer() -> str:
    from harness.sdk import bundled

    return "desktop" if _present() or bundled() else "pip"


def _dismissed(server):
    app = getattr(server, "app", None)
    try:
        return app.settings.remembered("app", "update_dismissed") if app is not None else None
    except Exception:
        return None


def view(server, pip=None) -> dict:
    from harness.sdk import version as __version__
    from harness.sdk import cached, newer
    from .github_star import read_contribution_milestone

    installer = _installer()
    with _lock:
        shell = dict(_shell["state"]) if _present() else None
        pending = dict(_pending) if _pending else None
    answer = {"version": __version__, "mode": mode(server), "installer": installer, "shell": shell,
              "restart": pending, "busy": busy(server) if pending else [], "dismissed": _dismissed(server),
              "agent_self_update": agent_self_update_enabled(server),
              "contribution_milestone": read_contribution_milestone()}
    if installer == "pip":
        found = pip if pip is not None else cached()
        answer["pip"] = {**found, "newer": bool(found.get("version")) and newer(found["version"], __version__),
                         "command": "the-harness update"}
    return answer


def shell_report(server, state) -> dict:
    """The shell's report; its answer: the mode, the checks asked for, and the restart when it
    may happen now (nothing at work, or the owner chose to interrupt; agent-initiated restarts
    additionally require `app.agent_self_update=true`, `interrupt=False`, and `not owner_active`)."""
    global _pending
    state = state if isinstance(state, dict) else {}
    now = time.time()
    prev_phase = None
    with _lock:
        if isinstance(_shell.get("state"), dict):
            prev_phase = _shell["state"].get("phase")
        _shell.update(state=state, seen=now)
    if state.get("phase") == "ready" and prev_phase != "ready":
        _emit_system_event(
            server,
            "host.update.available",
            {"phase": "ready", "version": state.get("version"), "current": state.get("current")},
        )
    # Reconcile any prior self-update guard on boot before deciding on a new restart.
    reconcile_self_update_guard(server, current_version=state.get("current"))
    at_work = busy(server)
    active_owner = owner_active(server, now=now)
    self_update_ok = agent_self_update_enabled(server)
    with _lock:
        requests = list(_requests)
        _requests.clear()
        restart = None
        if _pending and _pending.get("agent_initiated"):
            if not self_update_ok:
                # Owner turned off app.agent_self_update while queued: cancel immediately.
                _pending = None
            elif state.get("phase") == "ready" and not at_work and not active_owner:
                restart = {"chat": _pending.get("chat"), "view": _pending.get("view"), "interrupt": False}
                prev_guard = _read_guard(server) or {}
                attempts = int(prev_guard.get("attempts") or 0) + 1
                guard_to_write = {
                    "target_version": str(_pending.get("version") or state.get("version") or ""),
                    "from_version": str(_pending.get("from_version") or state.get("current") or ""),
                    "attempts": attempts,
                    "identity": _pending.get("identity"),
                    "chat": _pending.get("chat") or "main",
                    "reason": str(_pending.get("reason") or ""),
                    "requested_at": _pending.get("asked") or now,
                    "dispatched_at": now,
                    "pid": os.getpid(),
                }
                _write_guard(server, guard_to_write)
                _pending = None
        elif _pending and state.get("phase") == "ready" and (_pending.get("interrupt") or not at_work):
            restart = {key: _pending.get(key) for key in ("chat", "view", "interrupt")}
            _pending = None
    return {"mode": mode(server), "requests": requests, "restart": restart, "language": language(server)}


def agent_update(server, *, op: str = "status", identity: str | None = None,
                 chat: str | None = None, reason: str = "") -> dict:
    """L4-guarded desktop self-update entrypoint for autonomous resident agents (`life__app_update`)."""
    global _pending
    op_clean = str(op or "status").strip().lower()
    if op_clean not in ("status", "check", "restart"):
        return {"ok": False, "error": f"unknown op {op!r}; expected status, check, or restart"}

    if op_clean == "status":
        snap = view(server)
        return {
            "ok": True,
            "op": "status",
            "version": snap.get("version"),
            "installer": snap.get("installer"),
            "mode": snap.get("mode"),
            "agent_self_update": agent_self_update_enabled(server),
            "shell": snap.get("shell"),
            "restart": snap.get("restart"),
            "busy": busy(server),
            "owner_active": owner_active(server),
            "guard": _read_guard(server),
        }

    if op_clean == "check":
        snap = update(server, {"action": "check"})
        return {
            "ok": True,
            "op": "check",
            "version": snap.get("version"),
            "installer": snap.get("installer"),
            "mode": snap.get("mode"),
            "agent_self_update": agent_self_update_enabled(server),
            "shell": snap.get("shell"),
            "restart": snap.get("restart"),
            "owner_active": owner_active(server),
        }

    # op == "restart": enforce all four L4 guardrails unconditionally.
    # 1. Explicit owner switch must be enabled.
    if not agent_self_update_enabled(server):
        return {
            "ok": False,
            "op": "restart",
            "error": (
                "app.agent_self_update is disabled; ask the owner to enable "
                "'Agent self-update' in Settings > Data & About before autonomous restart."
            ),
        }

    # 2. Only verified desktop shell updates in `phase == "ready"` may be installed.
    # 3. Force interrupt=False unconditionally; wait for all sessions idle and owner inactive.
    # 4. Crash-loop circuit breaker check before queuing another restart.
    clean_reason = str(reason or "").strip()[:300]
    trip_guard: dict | None = None
    running_version = ""
    target_version = ""
    with _lock:
        state = dict(_shell["state"]) if _present() else None
        if not state or state.get("phase") != "ready":
            phase = (state or {}).get("phase") or "unavailable"
            return {
                "ok": False,
                "op": "restart",
                "phase": phase,
                "error": f"no verified desktop update is ready to install (shell phase: {phase})",
            }

        running_version = str(state.get("current") or "").strip()
        existing_guard = _read_guard(server)
        if existing_guard and int(existing_guard.get("attempts") or 0) >= MAX_FAILED_ATTEMPTS:
            _clear_guard(server)
            path = _guard_path(server)
            if path is not None:
                _reconciled_for.add(str(path.resolve()))
            trip_guard = dict(existing_guard)
        else:
            target_version = str(state.get("version") or "").strip()
            target_chat = str(chat or _last_chat.get("chat") or "main")
            _pending = {
                "chat": target_chat,
                "view": None,
                "interrupt": False,
                "asked": time.time(),
                "version": target_version,
                "from_version": running_version,
                "agent_initiated": True,
                "identity": identity,
                "reason": clean_reason,
            }

    if trip_guard is not None:
        tripped = _trip_circuit_breaker(server, trip_guard, running_version)
        return {
            "ok": False,
            "op": "restart",
            "circuit_breaker": tripped,
            "error": (
                "self-update circuit breaker tripped after repeated failed restart attempts; "
                "app.agent_self_update has been turned off."
            ),
        }
    return {
        "ok": True,
        "op": "restart",
        "queued": True,
        "interrupt": False,
        "target_version": target_version,
        "from_version": running_version,
        "waiting_for": {
            "busy": busy(server),
            "owner_active": owner_active(server),
        },
        "message": (
            f"Idle restart queued for {target_version or 'ready update'} (interrupt=False); "
            "installs once all sessions are idle and owner input is inactive."
        ),
    }


def update(server, body):
    from harness import sdk

    global _pending
    action = _one(body, "action")
    if action:
        sdk.require_write_method(f"update({action})")
        sdk.require_permission("host.control", target="app:update", server=server)
    else:
        sdk.require_any_permission(("host.control", "settings.global.read"), target="app:update", server=server)
    chat = _one(body, "chat")
    if chat:
        _last_chat["chat"] = str(chat)
    if action == "shell":
        return shell_report(server, body.get("state"))
    if action == "check":
        if _installer() == "pip":
            from harness.sdk import latest

            return view(server, pip=latest(refresh=True))
        with _lock:
            if "check" not in _requests:
                _requests.append("check")
        return view(server)
    if action == "restart":
        with _lock:
            state = _shell["state"] if _present() else None
            if not state or state.get("phase") != "ready":
                raise ValueError("no update is ready to install")
            _pending = {"chat": str(chat or _last_chat.get("chat") or "main"), "view": _one(body, "view") or None,
                        "interrupt": bool(_one(body, "interrupt")), "asked": time.time(),
                        "version": state.get("version")}
        return view(server)
    if action == "cancel":
        with _lock:
            _pending = None
        return view(server)
    if action == "dismiss":
        app = getattr(server, "app", None)
        if app is not None:
            app.settings.remember("app", "update_dismissed", str(_one(body, "version") or "") or None)
        return view(server)
    if action:
        raise ValueError("action is check, restart, cancel, dismiss or shell")
    return view(server)
