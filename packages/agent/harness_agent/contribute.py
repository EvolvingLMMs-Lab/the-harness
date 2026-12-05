"""Opt-in Agent Experience Improvement Program: L4-gated upstream contributions & milestone state.

Allows an identity whose owner explicitly enabled `agent.improvement_program = true` to file
sanitized issues or forked Draft PRs to `EvolvingLMMs-Lab/the-harness` using the local `gh` CLI.
Never stars any repository automatically; instead records a one-time contribution milestone so the
desktop app can offer the owner a non-intrusive T3-style "Give it a star" card.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from harness.sdk import atomic_read_text, atomic_write, data, hidden_window_kwargs

TARGET_REPO = "EvolvingLMMs-Lab/the-harness"
TARGET_REPO_URL = f"https://github.com/{TARGET_REPO}"
COAUTHOR_EMAIL = "agent@harness.lmms-lab.com"

MAX_ISSUES_PER_DAY = 2
MAX_PRS_PER_DAY = 1
MILESTONE_FILE = "contribution-milestone.json"
STATE_FILE = "contribution-state.json"

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*")),
    (
        "env_secret_assignment",
        re.compile(
            r"(?i)\b(?:OPENAI|ANTHROPIC|GEMINI|GOOGLE|GITHUB|GH|VERCEL|AWS)_[A-Z0-9_]*(?:KEY|TOKEN|SECRET)\s*=\s*['\"]?[^\s'\"]{8,}"
        ),
    ),
)

_LOCAL_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"'`<>|]+(?:\\[^\s\"'`<>|]*)*"),
    re.compile(r"[A-Za-z]:/Users/[^/\s\"'`<>|]+(?:/[^\s\"'`<>|]*)*"),
    re.compile(r"/Users/[^/\s\"'`<>|]+(?:/[^\s\"'`<>|]*)*"),
    re.compile(r"/home/[^/\s\"'`<>|]+(?:/[^\s\"'`<>|]*)*"),
)

_DISALLOWED_HEAD_REFS = frozenset({"main", "master", "origin/main", "origin/master"})


def display_agent_name(identity) -> str:
    """Display name used in attribution & milestone copy (falls back cleanly when unnamed)."""
    raw = str(getattr(identity, "name", "") or "").strip()
    ident_id = str(getattr(identity, "id", "") or "").strip()
    if raw and raw.lower() != "default":
        return raw
    if ident_id and ident_id.lower() != "default":
        return ident_id
    return "Agent"


def attribution_footer(agent_name: str) -> str:
    label = str(agent_name or "").strip() or "Agent"
    return f"Contributed with {label} via the opt-in Agent Experience Improvement Program."


def coauthor_trailer(agent_name: str) -> str:
    label = str(agent_name or "").strip() or "Agent"
    return f"Co-authored-by: {label} <{COAUTHOR_EMAIL}>"


def scan_secret_leaks(text: str) -> list[str]:
    """Return matched secret pattern labels in `text` (fail-closed privacy gate)."""
    body = str(text or "")
    hits: list[str] = []
    for label, pattern in _SECRET_PATTERNS:
        if pattern.search(body):
            hits.append(label)
    return hits


def sanitize_contribution_text(text: str) -> tuple[str, int]:
    """Redact local user filesystem paths before sending text to GitHub."""
    cleaned = str(text or "")
    count = 0
    for pattern in _LOCAL_PATH_PATTERNS:
        cleaned, n = pattern.subn("<local-path>", cleaned)
        count += n
    return cleaned, count


def _utc_day(now: float | None = None) -> str:
    ts = time.time() if now is None else float(now)
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _state_path(identity) -> Path:
    return Path(identity.directory) / STATE_FILE


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(atomic_read_text(path))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def _daily_counts(identity, *, now: float | None = None) -> tuple[str, dict]:
    day = _utc_day(now)
    raw = _read_json(_state_path(identity))
    days = raw.get("days") if isinstance(raw.get("days"), dict) else {}
    entry = days.get(day) if isinstance(days.get(day), dict) else {}
    counts = {
        "issues": int(entry.get("issues") or 0),
        "prs": int(entry.get("prs") or 0),
    }
    return day, counts


def _increment_daily_count(identity, bucket: str, *, now: float | None = None) -> dict:
    day, counts = _daily_counts(identity, now=now)
    counts[bucket] = int(counts.get(bucket) or 0) + 1
    path = _state_path(identity)
    raw = _read_json(path)
    days = dict(raw.get("days") or {}) if isinstance(raw.get("days"), dict) else {}
    # Keep recent 14 days bounded.
    days[day] = counts
    for old_key in sorted(days)[:-14]:
        days.pop(old_key, None)
    raw["days"] = days
    raw["updated_at"] = time.time() if now is None else float(now)
    atomic_write(path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n", private=True)
    return counts


def milestone_path(*, data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else data()
    return base / MILESTONE_FILE


def read_contribution_milestone(*, data_dir: Path | None = None, include_dismissed: bool = False) -> dict | None:
    """Return the persisted contribution milestone dict, or None when absent/dismissed."""
    raw = _read_json(milestone_path(data_dir=data_dir))
    if not raw:
        return None
    if not include_dismissed and raw.get("dismissed"):
        return None
    if not raw.get("kind"):
        return None
    return {
        "agent_id": str(raw.get("agent_id") or ""),
        "agent_name": str(raw.get("agent_name") or ""),
        "kind": str(raw.get("kind") or "pr"),
        "url": str(raw.get("url") or ""),
        "repo": str(raw.get("repo") or TARGET_REPO),
        "created_at": float(raw.get("created_at") or 0.0),
        "dismissed": bool(raw.get("dismissed", False)),
    }


def record_contribution_milestone(
    *,
    agent_id: str,
    agent_name: str,
    kind: str,
    url: str,
    data_dir: Path | None = None,
    now: float | None = None,
) -> dict:
    """Persist the first upstream contribution milestone (never resurrects a dismissed state)."""
    path = milestone_path(data_dir=data_dir)
    existing = _read_json(path)
    if existing.get("dismissed") or existing.get("kind"):
        return existing
    entry = {
        "agent_id": str(agent_id or ""),
        "agent_name": str(agent_name or ""),
        "kind": "issue" if str(kind).strip().lower() == "issue" else "pr",
        "url": str(url or "").strip(),
        "repo": TARGET_REPO,
        "created_at": time.time() if now is None else float(now),
        "dismissed": False,
    }
    atomic_write(path, json.dumps(entry, ensure_ascii=False, indent=2) + "\n", private=True)
    return entry


def dismiss_contribution_milestone(*, data_dir: Path | None = None, now: float | None = None) -> dict:
    """Mark the contribution star prompt dismissed permanently."""
    path = milestone_path(data_dir=data_dir)
    existing = _read_json(path)
    updated = dict(existing) if existing else {"repo": TARGET_REPO}
    updated["dismissed"] = True
    updated["dismissed_at"] = time.time() if now is None else float(now)
    atomic_write(path, json.dumps(updated, ensure_ascii=False, indent=2) + "\n", private=True)
    return updated


def _run_gh(args: list[str], *, timeout: float, runner=None, which=None):
    find = which or shutil.which
    gh_bin = find("gh")
    if not gh_bin:
        return None
    env = dict(os.environ)
    env["GH_PROMPT_DISABLED"] = "1"
    run = runner or subprocess.run
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "stdin": subprocess.DEVNULL,
        "timeout": timeout,
        "env": env,
        **hidden_window_kwargs(),
    }
    try:
        return run([gh_bin, *args], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None


def _gh_login(*, runner=None, which=None) -> tuple[bool, str]:
    proc = _run_gh(["api", "user", "--jq", ".login"], timeout=5.0, runner=runner, which=which)
    if proc is None or proc.returncode != 0:
        return False, ""
    login = str(getattr(proc, "stdout", "") or "").strip().splitlines()
    return (True, login[0].strip()) if login and login[0].strip() else (True, "")


def _extract_url(stdout: str) -> str:
    for line in reversed(str(stdout or "").splitlines()):
        text = line.strip()
        if text.startswith("https://github.com/"):
            return text
    return ""


def _validate_target_repo(req: dict) -> str | None:
    repo = str(req.get("repo") or "").strip()
    if repo and repo != TARGET_REPO:
        return f"repo_locked: contributions are strictly scoped to {TARGET_REPO}"
    return None


def _validate_head_branch(head: str) -> str | None:
    ref = str(head or "").strip()
    if not ref:
        return "head branch is required for open_draft_pr (e.g. <your-login>:<branch>)"
    branch_part = ref.split(":", 1)[1].strip() if ":" in ref else ref
    owner_part = ref.split(":", 1)[0].strip() if ":" in ref else ""
    if owner_part.lower() == "evolvinglmms-lab":
        return "head must come from the user's fork, not the upstream repository"
    if not branch_part or branch_part.lower() in _DISALLOWED_HEAD_REFS:
        return "head branch must be a dedicated feature/fix branch, not main/master"
    return None


def _ensure_attribution(body: str, agent_name: str, *, include_trailer: bool = False) -> str:
    text = str(body or "").rstrip()
    footer = attribution_footer(agent_name)
    if footer not in text:
        text = f"{text}\n\n---\n{footer}" if text else footer
    if include_trailer:
        trailer = coauthor_trailer(agent_name)
        if trailer not in text:
            text = f"{text}\n{trailer}"
    return text


def handle_contribute(
    identity,
    request: dict | None,
    *,
    runner=None,
    which=None,
    data_dir: Path | None = None,
    now: float | None = None,
) -> dict:
    """Execute one L4-guarded upstream contribution operation for `identity`."""
    req = request if isinstance(request, dict) else {}
    op = str(req.get("op") or "status").strip().lower()
    enabled = bool((identity.settings() or {}).get("improvement_program", False))
    day, counts = _daily_counts(identity, now=now)

    if op == "status":
        gh_ok, login = _gh_login(runner=runner, which=which)
        return {
            "ok": True,
            "enabled": enabled,
            "repo": TARGET_REPO,
            "gh_available": gh_ok,
            "gh_login": login,
            "day": day,
            "daily_counts": counts,
            "limits": {"issues": MAX_ISSUES_PER_DAY, "prs": MAX_PRS_PER_DAY},
            "milestone": read_contribution_milestone(data_dir=data_dir, include_dismissed=True),
        }

    if not enabled:
        return {
            "ok": False,
            "error": "improvement_program_disabled",
            "detail": "Agent Experience Improvement Program is disabled for this identity.",
        }

    repo_err = _validate_target_repo(req)
    if repo_err:
        return {"ok": False, "error": "repo_locked", "detail": repo_err}

    if op == "search_issues":
        query = str(req.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "missing_query", "detail": "query is required for search_issues"}
        leaks = scan_secret_leaks(query)
        if leaks:
            return {"ok": False, "error": "privacy_leak_detected", "leaks": leaks}
        clean_q, _ = sanitize_contribution_text(query)
        proc = _run_gh(
            ["issue", "list", "--repo", TARGET_REPO, "--state", "open", "--search", clean_q, "--limit", "10", "--json", "number,title,url"],
            timeout=10.0,
            runner=runner,
            which=which,
        )
        if proc is None:
            return {"ok": False, "error": "gh_unavailable", "detail": "gh CLI is not available or timed out"}
        if proc.returncode != 0:
            return {"ok": False, "error": "gh_failed", "detail": str(getattr(proc, "stderr", "") or "").strip()[:300]}
        try:
            items = json.loads(proc.stdout or "[]")
        except ValueError:
            items = []
        return {"ok": True, "repo": TARGET_REPO, "issues": items if isinstance(items, list) else []}

    if op not in ("open_issue", "open_draft_pr"):
        return {"ok": False, "error": "unknown_op", "detail": f"unsupported op: {op}"}

    gh_ok, login = _gh_login(runner=runner, which=which)
    if not gh_ok:
        return {"ok": False, "error": "gh_not_authenticated", "detail": "gh CLI is not signed in"}

    title = str(req.get("title") or "").strip()
    body = str(req.get("body") or "").strip()
    if not title or not body:
        return {"ok": False, "error": "missing_fields", "detail": "title and body are required"}

    agent_name = display_agent_name(identity)

    if op == "open_issue":
        if counts["issues"] >= MAX_ISSUES_PER_DAY:
            return {"ok": False, "error": "rate_limit_exceeded", "detail": f"daily issue limit ({MAX_ISSUES_PER_DAY}) reached"}
        repro = str(req.get("repro") or "").strip()
        if not repro:
            return {"ok": False, "error": "missing_repro", "detail": "repro steps are required before filing an issue"}
        if not bool(req.get("dedupe_checked")):
            return {"ok": False, "error": "dedupe_required", "detail": "run search_issues first and set dedupe_checked=true"}
        combined = f"{title}\n{body}\n{repro}"
        leaks = scan_secret_leaks(combined)
        if leaks:
            return {"ok": False, "error": "privacy_leak_detected", "leaks": leaks}
        clean_title, r1 = sanitize_contribution_text(title)
        clean_body, r2 = sanitize_contribution_text(body)
        clean_repro, r3 = sanitize_contribution_text(repro)
        full_body = _ensure_attribution(f"{clean_body}\n\n### Reproduction\n{clean_repro}", agent_name)
        proc = _run_gh(
            ["issue", "create", "--repo", TARGET_REPO, "--title", clean_title, "--body", full_body],
            timeout=15.0,
            runner=runner,
            which=which,
        )
        if proc is None:
            return {"ok": False, "error": "gh_unavailable", "detail": "gh CLI is not available or timed out"}
        if proc.returncode != 0:
            return {"ok": False, "error": "gh_failed", "detail": str(getattr(proc, "stderr", "") or "").strip()[:300]}
        url = _extract_url(getattr(proc, "stdout", ""))
        new_counts = _increment_daily_count(identity, "issues", now=now)
        milestone = record_contribution_milestone(
            agent_id=str(getattr(identity, "id", "") or ""),
            agent_name=agent_name,
            kind="issue",
            url=url,
            data_dir=data_dir,
            now=now,
        )
        return {
            "ok": True,
            "kind": "issue",
            "repo": TARGET_REPO,
            "url": url,
            "gh_login": login,
            "redactions": r1 + r2 + r3,
            "daily_counts": new_counts,
            "milestone_recorded": not bool(milestone.get("dismissed")),
        }

    # op == "open_draft_pr"
    if counts["prs"] >= MAX_PRS_PER_DAY:
        return {"ok": False, "error": "rate_limit_exceeded", "detail": f"daily PR limit ({MAX_PRS_PER_DAY}) reached"}
    head = str(req.get("head") or "").strip()
    head_err = _validate_head_branch(head)
    if head_err:
        return {"ok": False, "error": "invalid_head", "detail": head_err}
    verification = str(req.get("verification") or "").strip()
    if not verification:
        return {
            "ok": False,
            "error": "missing_verification",
            "detail": "fail-before/pass-after verification summary is required for open_draft_pr",
        }
    combined = f"{title}\n{body}\n{verification}\n{head}"
    leaks = scan_secret_leaks(combined)
    if leaks:
        return {"ok": False, "error": "privacy_leak_detected", "leaks": leaks}
    clean_title, r1 = sanitize_contribution_text(title)
    clean_body, r2 = sanitize_contribution_text(body)
    clean_ver, r3 = sanitize_contribution_text(verification)
    full_body = _ensure_attribution(
        f"{clean_body}\n\n### Verification\n{clean_ver}",
        agent_name,
        include_trailer=True,
    )
    qualified_head = head if ":" in head or not login else f"{login}:{head}"
    proc = _run_gh(
        [
            "pr",
            "create",
            "--repo",
            TARGET_REPO,
            "--base",
            "main",
            "--head",
            qualified_head,
            "--draft",
            "--title",
            clean_title,
            "--body",
            full_body,
        ],
        timeout=20.0,
        runner=runner,
        which=which,
    )
    if proc is None:
        return {"ok": False, "error": "gh_unavailable", "detail": "gh CLI is not available or timed out"}
    if proc.returncode != 0:
        return {"ok": False, "error": "gh_failed", "detail": str(getattr(proc, "stderr", "") or "").strip()[:300]}
    url = _extract_url(getattr(proc, "stdout", ""))
    new_counts = _increment_daily_count(identity, "prs", now=now)
    milestone = record_contribution_milestone(
        agent_id=str(getattr(identity, "id", "") or ""),
        agent_name=agent_name,
        kind="pr",
        url=url,
        data_dir=data_dir,
        now=now,
    )
    return {
        "ok": True,
        "kind": "pr",
        "draft": True,
        "repo": TARGET_REPO,
        "head": qualified_head,
        "url": url,
        "gh_login": login,
        "coauthor": coauthor_trailer(agent_name),
        "redactions": r1 + r2 + r3,
        "daily_counts": new_counts,
        "milestone_recorded": not bool(milestone.get("dismissed")),
    }
