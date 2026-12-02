"""/api/app/github_star: check or star the Harness repository via local `gh` CLI.

    GET                       check whether `gh` is authenticated and has starred the repo:
                              {repo, url, available, starred}
    POST {action: "star"}     star the repo via `gh api -X PUT user/starred/<repo>`:
                              {repo, url, available, starred}

All failures degrade cleanly to `{available: False, starred: False}` so the frontend can
fall back to opening the repository in the system browser without error popups.
"""
from __future__ import annotations

import os
import shutil
import subprocess

REPO = "EvolvingLMMs-Lab/the-harness"
REPO_URL = f"https://github.com/{REPO}"
_ENDPOINT = f"user/starred/{REPO}"


def _one(body, key, default=None):
    value = body.get(key, default) if isinstance(body, dict) else default
    return value[0] if isinstance(value, list) else value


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


def star_repository(*, runner=None, which=None) -> dict:
    """Star the repository using the local `gh` account."""
    proc = _run_gh(["api", "-X", "PUT", _ENDPOINT], timeout=8.0, runner=runner, which=which)
    if proc is not None and proc.returncode == 0:
        return {"repo": REPO, "url": REPO_URL, "available": True, "starred": True}
    return {"repo": REPO, "url": REPO_URL, "available": False, "starred": False}


def github_star(server, body):
    """GET: check star status. POST {action: 'star'}: star the repo via local `gh` CLI."""
    action = str(_one(body, "action") or "").strip().lower()
    if action == "star":
        return star_repository()
    return check_starred()
