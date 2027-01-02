"""/api/app/github_star: check or star the Harness repository via local `gh` CLI.

    GET                                 check whether `gh` is authenticated and has starred the repo,
                                        plus any pending contribution milestone:
                                        {repo, url, available, starred, milestone}
    POST {action: "star"}               star the repo via `gh api -X PUT user/starred/<repo>`:
                                        {repo, url, available, starred}
    POST {action: "dismiss_milestone"}  permanently dismiss the one-time contribution star card:
                                        {ok: True, dismissed: True}

All failures degrade cleanly to `{available: False, starred: False}` so the frontend can
fall back to opening the repository in the system browser without error popups.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from harness.sdk import atomic_read_text, atomic_write, data, hidden_window_kwargs

REPO = "EvolvingLMMs-Lab/the-harness"
REPO_URL = f"https://github.com/{REPO}"
_ENDPOINT = f"user/starred/{REPO}"
MILESTONE_FILE = "contribution-milestone.json"


def _one(body, key, default=None):
    value = body.get(key, default) if isinstance(body, dict) else default
    return value[0] if isinstance(value, list) else value


def _milestone_path(data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else data()
    return base / MILESTONE_FILE


def read_contribution_milestone(*, data_dir: Path | None = None) -> dict | None:
    """Return the pending (non-dismissed) upstream contribution milestone, or None."""
    path = _milestone_path(data_dir)
    if not path.is_file():
        return None
    try:
        raw = json.loads(atomic_read_text(path))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("dismissed") or not raw.get("kind"):
        return None
    return {
        "agent_id": str(raw.get("agent_id") or ""),
        "agent_name": str(raw.get("agent_name") or ""),
        "kind": str(raw.get("kind") or "pr"),
        "url": str(raw.get("url") or ""),
        "repo": str(raw.get("repo") or REPO),
        "created_at": float(raw.get("created_at") or 0.0),
    }


def dismiss_contribution_milestone(*, data_dir: Path | None = None) -> dict:
    """Permanently mark the contribution star milestone as dismissed."""
    path = _milestone_path(data_dir)
    existing: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(atomic_read_text(path))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}
    updated = dict(existing) if existing else {"repo": REPO}
    updated["dismissed"] = True
    updated["dismissed_at"] = time.time()
    atomic_write(path, json.dumps(updated, ensure_ascii=False, indent=2) + "\n", private=True)
    return {"ok": True, "dismissed": True}


def _run_gh(args: list[str], *, timeout: float, runner=None, which=None):
    find = which or shutil.which
    gh_bin = find("gh")
    if not gh_bin:
        return None
    env = dict(os.environ)
    env["GH_PROMPT_DISABLED"] = "1"
    run = runner or subprocess.run
    try:
        return run(
            [gh_bin, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            env=env,
            **hidden_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _is_not_found(proc) -> bool:
    combined = f"{getattr(proc, 'stdout', '') or ''}\n{getattr(proc, 'stderr', '') or ''}".lower()
    return "404" in combined or "http 404" in combined or "not found" in combined


def _is_auth_error(proc) -> bool:
    combined = f"{getattr(proc, 'stdout', '') or ''}\n{getattr(proc, 'stderr', '') or ''}".lower()
    return any(
        needle in combined
        for needle in (
            "not logged into any github hosts",
            "gh auth login",
            "http 401",
            "http 403",
            "bad credentials",
            "authentication",
        )
    )


def check_starred(*, runner=None, which=None) -> dict:
    """Check whether the local `gh` account has already starred the repository."""
    proc = _run_gh(["api", _ENDPOINT], timeout=5.0, runner=runner, which=which)
    if proc is None:
        return {"repo": REPO, "url": REPO_URL, "available": False, "starred": False}
    if proc.returncode == 0:
        return {"repo": REPO, "url": REPO_URL, "available": True, "starred": True}
    if not _is_auth_error(proc) and _is_not_found(proc):
        return {"repo": REPO, "url": REPO_URL, "available": True, "starred": False}
    return {"repo": REPO, "url": REPO_URL, "available": False, "starred": False}


def star_repository(*, runner=None, which=None, data_dir: Path | None = None) -> dict:
    """Star the repository using the local `gh` account."""
    proc = _run_gh(["api", "-X", "PUT", _ENDPOINT], timeout=8.0, runner=runner, which=which)
    if proc is not None and proc.returncode == 0:
        try:
            dismiss_contribution_milestone(data_dir=data_dir)
        except OSError:
            pass
        return {"repo": REPO, "url": REPO_URL, "available": True, "starred": True}
    return {"repo": REPO, "url": REPO_URL, "available": False, "starred": False}


def github_star(server, body):
    """GET: check star status + milestone. POST: star repo or dismiss milestone."""
    from harness import sdk

    action = str(_one(body, "action") or "").strip().lower()
    if action == "star":
        sdk.require_write_method("github_star(star)")
        sdk.require_permission("host.control", target="app:github_star", server=server)
        return star_repository()
    if action == "dismiss_milestone":
        sdk.require_write_method("github_star(dismiss_milestone)")
        sdk.require_permission("host.control", target="app:github_star", server=server)
        return dismiss_contribution_milestone()
    sdk.require_any_permission(("host.control", "settings.global.read"), target="app:github_star", server=server)
    result = check_starred()
    result["milestone"] = read_contribution_milestone()
    return result
