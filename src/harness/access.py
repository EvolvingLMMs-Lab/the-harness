"""Per-identity capability access policy SSOT (stdlib-only).

Shared by core runtime (`TaskHost.config`, `TaskHost.build_conversation`, `AttachPlace`),
agent runtime (`Identity`, `Life`, `Session`, `/api/agent/access`), and TUI/GUI Settings.

Policy shape stored under `[access]` of `<identity>/settings.toml`:

    {
        "mode": "all" | "selected",
        "mcp": {"allow": [...], "deny": [...]},
        "skills": {"allow": [...], "deny": [...]},
        "capabilities": {
            "web_search": bool,
            "browser": bool,
            "desktop": bool,
            "subagents": bool,
        },
    }

Semantics:
- `mode == "all"` (Inherit global): every globally enabled item is allowed unless in `deny`.
- `mode == "selected"` (Allowlist): only items explicitly listed in `allow` are allowed.
- Global settings and L4 safety rules always remain the outer ceiling; an identity policy
  can restrict what global capabilities it receives, never escalate past a global block.
"""

from __future__ import annotations

MODES = ("all", "selected")
DOMAINS = ("mcp", "skills")
CAPABILITIES = ("web_search", "browser", "desktop", "subagents")


def _clean_names(raw) -> list[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        name = str(item or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    out.sort()
    return out


def normalize_access(raw: dict | None) -> dict:
    """Return a canonical normalized access policy dictionary."""
    data = raw if isinstance(raw, dict) else {}
    mode = "selected" if str(data.get("mode") or "").strip().lower() == "selected" else "all"
    result: dict = {"mode": mode}
    for domain in DOMAINS:
        bucket = data.get(domain) if isinstance(data.get(domain), dict) else {}
        result[domain] = {
            "allow": _clean_names(bucket.get("allow")),
            "deny": _clean_names(bucket.get("deny")),
        }
    raw_caps = data.get("capabilities") if isinstance(data.get("capabilities"), dict) else {}
    result["capabilities"] = {
        cap: bool(raw_caps.get(cap, True))
        for cap in CAPABILITIES
    }
    return result


def allows_item(policy: dict | None, domain: str, name: str) -> bool:
    """Whether `policy` grants access to item `name` in `domain` ('mcp' or 'skills')."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown access domain {domain!r}; expected one of {DOMAINS}")
    clean = str(name or "").strip()
    if not clean:
        return False
    norm = normalize_access(policy)
    bucket = norm[domain]
    if norm["mode"] == "selected":
        return clean in bucket["allow"]
    return clean not in bucket["deny"]


def allows_capability(policy: dict | None, capability: str) -> bool:
    """Whether `policy` enables host capability `capability`."""
    if capability not in CAPABILITIES:
        raise ValueError(f"unknown capability {capability!r}; expected one of {CAPABILITIES}")
    return bool(normalize_access(policy)["capabilities"].get(capability, True))


def set_item_access(policy: dict | None, domain: str, name: str, allowed: bool) -> dict:
    """Return an updated policy with `domain`/`name` toggled to `allowed`."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown access domain {domain!r}; expected one of {DOMAINS}")
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("item name is required")
    norm = normalize_access(policy)
    allow = set(norm[domain]["allow"])
    deny = set(norm[domain]["deny"])
    if norm["mode"] == "selected":
        deny.discard(clean)
        if allowed:
            allow.add(clean)
        else:
            allow.discard(clean)
    else:
        allow.discard(clean)
        if allowed:
            deny.discard(clean)
        else:
            deny.add(clean)
    norm[domain] = {"allow": sorted(allow), "deny": sorted(deny)}
    return norm


def set_mode(
    policy: dict | None,
    next_mode: str,
    *,
    known_mcp=(),
    known_skills=(),
) -> dict:
    """Switch access mode ('all' <-> 'selected'), preserving effective grants for known items."""
    target = str(next_mode or "").strip().lower()
    if target not in MODES:
        raise ValueError(f"access mode must be one of {', '.join(MODES)}; got {next_mode!r}")
    cur = normalize_access(policy)
    if target == cur["mode"]:
        return cur
    updated = {**cur, "mode": target}
    for domain, known in (("mcp", known_mcp), ("skills", known_skills)):
        names = _clean_names(known)
        if not names:
            updated[domain] = {"allow": [], "deny": []}
            continue
        effective = {n for n in names if allows_item(cur, domain, n)}
        if target == "selected":
            updated[domain] = {"allow": sorted(effective), "deny": []}
        else:
            updated[domain] = {"allow": [], "deny": sorted(n for n in names if n not in effective)}
    return normalize_access(updated)


def set_capability(policy: dict | None, capability: str, allowed: bool) -> dict:
    """Return an updated policy with `capability` set to `allowed`."""
    if capability not in CAPABILITIES:
        raise ValueError(f"unknown capability {capability!r}; expected one of {CAPABILITIES}")
    norm = normalize_access(policy)
    norm["capabilities"][capability] = bool(allowed)
    return norm
