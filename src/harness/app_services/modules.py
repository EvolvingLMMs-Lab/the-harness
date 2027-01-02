"""Modules Workbench persistence & metadata service (`<data>/app/platform.sqlite3`).

Pure Python 3.11 standard library. Zero imports of `packages/agent`.
Provides server-side persistence for:
- Module scope mode (`global` | `workspace`), `workspace_id`, and runtime `params`
- User-defined free tags (`module_tags`)
- Switch combination presets / profiles (`module_profiles`)
- Read-only `param_specs` derivation from installed package `settings.toml` / `config_keys.toml`
- Changed/default diff calculation and topological dependency enable planning
"""

from __future__ import annotations

import json
from pathlib import Path
import tomllib
from typing import Any

from ..host.auth import NotFoundError
from ..packages.versions import Version, latest
from .db import PlatformDB
from .events import EventBus

_VALID_SCOPES = frozenset({"global", "workspace"})
_SUPPORTED_PARAM_KINDS = frozenset({"bool", "choice", "int", "float", "text"})
_MAX_TAG_LEN = 48
_MAX_PROFILE_NAME_LEN = 80
_MAX_PACKAGE_NAME_LEN = 128


def _is_registry_source(source: str | None) -> bool:
    raw = str(source or "").strip()
    return not raw or raw == "registry" or raw.startswith("registry:")


def _clean_package_name(name: Any) -> str:
    clean = str(name or "").strip()
    if not clean or len(clean) > _MAX_PACKAGE_NAME_LEN or any(ord(ch) < 32 for ch in clean):
        raise ValueError("invalid package name")
    return clean


def _clean_scope_mode(mode: Any) -> str:
    clean = str(mode or "").strip().lower()
    if clean not in _VALID_SCOPES:
        raise ValueError("scope_mode must be 'global' or 'workspace'")
    return clean


def _clean_profile_name(name: Any) -> str:
    clean = str(name or "").strip()
    if not clean or len(clean) > _MAX_PROFILE_NAME_LEN or any(ord(ch) < 32 for ch in clean):
        raise ValueError("profile name must be 1..80 printable characters")
    return clean


def _clean_tags(tags: Any) -> list[str]:
    if not isinstance(tags, (list, tuple, set)):
        raise ValueError("tags must be a list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for item in tags:
        if not isinstance(item, str):
            raise ValueError("each tag must be a string")
        clean = item.strip()
        if not clean:
            continue
        if len(clean) > _MAX_TAG_LEN or any(ord(ch) < 32 for ch in clean):
            raise ValueError(f"tag {clean!r} is invalid (max {_MAX_TAG_LEN} chars)")
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def _values_equal(a: Any, b: Any) -> bool:
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) == float(b)
    return a == b


def _infer_param_kind(spec: dict[str, Any], default: Any) -> str:
    raw = str(spec.get("kind") or spec.get("type") or "").strip().lower()
    if raw in _SUPPORTED_PARAM_KINDS:
        return raw
    if raw == "string":
        return "text"
    if raw == "number":
        return "float"
    if spec.get("choices"):
        return "choice"
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, int):
        return "int"
    if isinstance(default, float):
        return "float"
    return "text"


def _coerce_param_value(key: str, value: Any, spec: dict[str, Any] | None) -> Any:
    if spec is None:
        if isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, (list, dict)):
            return value
        raise ValueError(f"unsupported parameter value for {key!r}")
    kind = str(spec.get("kind") or "text")
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError(f"parameter {key!r} must be a boolean")
    if kind == "int":
        if isinstance(value, bool):
            raise ValueError(f"parameter {key!r} must be an integer")
        try:
            num = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"parameter {key!r} must be an integer") from exc
        bounds = spec.get("bounds")
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = int(bounds[0]), int(bounds[1])
            if num < lo or num > hi:
                raise ValueError(f"parameter {key!r} must be between {lo} and {hi}")
        return num
    if kind == "float":
        if isinstance(value, bool):
            raise ValueError(f"parameter {key!r} must be a number")
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"parameter {key!r} must be a number") from exc
        bounds = spec.get("bounds")
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = float(bounds[0]), float(bounds[1])
            if num < lo or num > hi:
                raise ValueError(f"parameter {key!r} must be between {lo} and {hi}")
        return num
    if kind == "choice":
        val = str(value)
        choices = [str(c) for c in (spec.get("choices") or [])]
        if choices and val not in choices:
            raise ValueError(f"parameter {key!r} must be one of {', '.join(choices)}")
        return val
    # text
    text = str(value)
    bounds = spec.get("bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        lo, hi = int(bounds[0]), int(bounds[1])
        if len(text) < lo or len(text) > hi:
            raise ValueError(f"parameter {key!r} length must be between {lo} and {hi}")
    return text


def derive_param_specs(package_path: str | Path | None) -> list[dict[str, Any]]:
    """Read-only derivation of module runtime parameter specs from a package folder's
    `settings.toml` and `config_keys.toml` without mutating core settings SSOT."""
    if not package_path:
        return []
    folder = Path(package_path)
    if not folder.is_dir():
        return []

    specs: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    settings_file = folder / "settings.toml"
    if settings_file.is_file():
        try:
            with settings_file.open("rb") as handle:
                raw_settings = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError):
            raw_settings = {}
        if isinstance(raw_settings, dict):
            for section, table in raw_settings.items():
                if not isinstance(table, dict):
                    continue
                for name, entry in table.items():
                    if not isinstance(entry, dict):
                        continue
                    if entry.get("shown") is False:
                        continue
                    raw_kind = str(entry.get("kind") or "").strip().lower()
                    if raw_kind and raw_kind not in _SUPPORTED_PARAM_KINDS and raw_kind not in ("string", "number"):
                        # Skip specialized complex editors such as `rules`.
                        continue
                    default = entry.get("default", "")
                    if isinstance(default, (list, dict)):
                        continue
                    kind = _infer_param_kind(entry, default)
                    full_key = f"{section}.{name}"
                    if full_key in seen_keys:
                        continue
                    seen_keys.add(full_key)
                    title = entry.get("title")
                    if not isinstance(title, dict):
                        title = {"en": str(title or name), "zh": str(title or name)}
                    bounds = entry.get("bounds")
                    choices = entry.get("choices")
                    labels = entry.get("labels")
                    placeholder = entry.get("placeholder")
                    specs.append({
                        "key": full_key,
                        "section": str(section),
                        "name": str(name),
                        "kind": kind,
                        "default": default,
                        "choices": list(choices) if isinstance(choices, list) else [],
                        "labels": dict(labels) if isinstance(labels, dict) else {},
                        "bounds": list(bounds) if isinstance(bounds, list) and len(bounds) == 2 else None,
                        "title": title,
                        "placeholder": placeholder if isinstance(placeholder, (dict, str)) else None,
                        "advanced": bool(entry.get("advanced", False)),
                    })

    config_keys_file = folder / "config_keys.toml"
    if config_keys_file.is_file():
        try:
            with config_keys_file.open("rb") as handle:
                raw_keys = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError):
            raw_keys = {}
        if isinstance(raw_keys, dict):
            for key, entry in raw_keys.items():
                full_key = str(key).strip()
                if not full_key or full_key in seen_keys:
                    continue
                if isinstance(entry, str):
                    seen_keys.add(full_key)
                    specs.append({
                        "key": full_key,
                        "section": full_key.split(".", 1)[0] if "." in full_key else "",
                        "name": full_key.split(".", 1)[-1],
                        "kind": "text",
                        "default": "",
                        "choices": [],
                        "labels": {},
                        "bounds": None,
                        "title": {"en": full_key, "zh": full_key},
                        "placeholder": None,
                        "advanced": False,
                    })
                elif isinstance(entry, dict):
                    default = entry.get("default", "")
                    if isinstance(default, (list, dict)):
                        continue
                    kind = _infer_param_kind(entry, default)
                    seen_keys.add(full_key)
                    title = entry.get("title")
                    if not isinstance(title, dict):
                        title = {"en": str(title or full_key), "zh": str(title or full_key)}
                    bounds = entry.get("bounds")
                    choices = entry.get("choices")
                    labels = entry.get("labels")
                    specs.append({
                        "key": full_key,
                        "section": full_key.split(".", 1)[0] if "." in full_key else "",
                        "name": full_key.split(".", 1)[-1],
                        "kind": kind,
                        "default": default,
                        "choices": list(choices) if isinstance(choices, list) else [],
                        "labels": dict(labels) if isinstance(labels, dict) else {},
                        "bounds": list(bounds) if isinstance(bounds, list) and len(bounds) == 2 else None,
                        "title": title,
                        "placeholder": entry.get("placeholder") if isinstance(entry.get("placeholder"), (dict, str)) else None,
                        "advanced": bool(entry.get("advanced", False)),
                    })

    return specs


def extract_dep_names(row: dict[str, Any]) -> list[str]:
    """Extract ordered, deduplicated dependency names from a package row (`depends` dict/list or `requires`)."""
    out: list[str] = []
    seen: set[str] = set()
    depends = row.get("depends")
    if isinstance(depends, dict):
        for key in depends.keys():
            name = str(key).strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    elif isinstance(depends, (list, tuple)):
        for item in depends:
            name = str(item).strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    requires = row.get("requires")
    if isinstance(requires, (list, tuple)):
        for item in requires:
            name = str(item).strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    return out


class ModulesWorkbenchService:
    """Server-side persistence & orchestration for the Modules Workbench (A2.3)."""

    def __init__(self, db: PlatformDB, events: EventBus) -> None:
        self.db = db
        self.events = events

    # ── Configs (scope_mode, workspace_id, params) ──

    @staticmethod
    def _default_config(package_name: str) -> dict[str, Any]:
        return {
            "package_name": package_name,
            "scope_mode": "global",
            "workspace_id": "",
            "params": {},
            "default_enabled": True,
            "updated_by": None,
            "updated_at": 0.0,
        }

    @staticmethod
    def _row_to_config(row) -> dict[str, Any]:
        try:
            params = json.loads(row["params_json"]) if row["params_json"] else {}
        except ValueError:
            params = {}
        if not isinstance(params, dict):
            params = {}
        return {
            "package_name": str(row["package_name"]),
            "scope_mode": str(row["scope_mode"] or "global"),
            "workspace_id": str(row["workspace_id"] or ""),
            "params": params,
            "default_enabled": bool(int(row["default_enabled"])),
            "updated_by": str(row["updated_by"]) if row["updated_by"] is not None else None,
            "updated_at": float(row["updated_at"]),
        }

    def get_config(self, package_name: str) -> dict[str, Any]:
        name = _clean_package_name(package_name)
        with self.db.lock() as conn:
            row = conn.execute(
                "SELECT * FROM module_configs WHERE package_name = ?",
                (name,),
            ).fetchone()
        return self._row_to_config(row) if row is not None else self._default_config(name)

    def list_configs(self) -> dict[str, dict[str, Any]]:
        with self.db.lock() as conn:
            rows = conn.execute("SELECT * FROM module_configs ORDER BY package_name ASC").fetchall()
        return {str(row["package_name"]): self._row_to_config(row) for row in rows}

    def update_config(
        self,
        package_name: str,
        *,
        actor_id: str,
        scope_mode: str | None = None,
        workspace_id: str | None = None,
        params: dict[str, Any] | None = None,
        reset: bool = False,
        default_enabled: bool | None = None,
        param_specs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        name = _clean_package_name(package_name)
        now = self.db.now()

        if reset:
            with self.db.transaction() as conn:
                conn.execute("DELETE FROM module_configs WHERE package_name = ?", (name,))
            self.events.emit(
                "system",
                "modules.updated",
                str(actor_id),
                "module",
                name,
                {"action": "reset", "package_name": name},
                audience=None,
            )
            return self._default_config(name)

        current = self.get_config(name)
        next_scope = _clean_scope_mode(scope_mode) if scope_mode is not None else current["scope_mode"]
        if workspace_id is not None:
            next_ws = str(workspace_id).strip()
        elif scope_mode is not None and next_scope == "global":
            next_ws = ""
        else:
            next_ws = current["workspace_id"]

        next_params = dict(current["params"])
        spec_by_key = {str(s["key"]): s for s in (param_specs or []) if isinstance(s, dict) and s.get("key")}
        if params is not None:
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
            for raw_k, raw_v in params.items():
                key = str(raw_k).strip()
                if not key:
                    continue
                if raw_v is None:
                    next_params.pop(key, None)
                    continue
                spec = spec_by_key.get(key)
                coerced = _coerce_param_value(key, raw_v, spec)
                if spec is not None and _values_equal(coerced, spec.get("default")):
                    next_params.pop(key, None)
                else:
                    next_params[key] = coerced

        next_default_enabled = (
            bool(default_enabled) if default_enabled is not None else bool(current["default_enabled"])
        )

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO module_configs "
                "(package_name, scope_mode, workspace_id, params_json, default_enabled, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(package_name) DO UPDATE SET "
                "scope_mode = excluded.scope_mode, "
                "workspace_id = excluded.workspace_id, "
                "params_json = excluded.params_json, "
                "default_enabled = excluded.default_enabled, "
                "updated_by = excluded.updated_by, "
                "updated_at = excluded.updated_at",
                (
                    name,
                    next_scope,
                    next_ws,
                    json.dumps(next_params, ensure_ascii=False, sort_keys=True),
                    1 if next_default_enabled else 0,
                    str(actor_id),
                    now,
                ),
            )

        self.events.emit(
            "system",
            "modules.updated",
            str(actor_id),
            "module",
            name,
            {"action": "config", "package_name": name, "scope_mode": next_scope},
            audience=None,
        )
        return self.get_config(name)

    def reset_all(self, *, actor_id: str, package_names: list[str] | None = None) -> dict[str, Any]:
        with self.db.transaction() as conn:
            if package_names:
                cleaned = [_clean_package_name(n) for n in package_names]
                placeholders = ",".join("?" for _ in cleaned)
                cur = conn.execute(
                    f"DELETE FROM module_configs WHERE package_name IN ({placeholders})",
                    cleaned,
                )
            else:
                cur = conn.execute("DELETE FROM module_configs")
            cleared = int(cur.rowcount or 0)
        self.events.emit(
            "system",
            "modules.updated",
            str(actor_id),
            "module",
            "*",
            {"action": "reset_all", "cleared": cleared},
            audience=None,
        )
        return {"ok": True, "cleared": cleared}

    # ── Free Tags ──

    def list_tags(self) -> dict[str, list[str]]:
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT package_name, tag FROM module_tags ORDER BY package_name ASC, created_at ASC, tag ASC"
            ).fetchall()
        out: dict[str, list[str]] = {}
        for row in rows:
            out.setdefault(str(row["package_name"]), []).append(str(row["tag"]))
        return out

    def set_tags(self, package_name: str, tags: list[str], *, actor_id: str) -> dict[str, Any]:
        name = _clean_package_name(package_name)
        clean_tags = _clean_tags(tags)
        now = self.db.now()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM module_tags WHERE package_name = ?", (name,))
            for idx, tag in enumerate(clean_tags):
                conn.execute(
                    "INSERT INTO module_tags (package_name, tag, created_by, created_at) VALUES (?, ?, ?, ?)",
                    (name, tag, str(actor_id), now + idx * 1e-6),
                )
        self.events.emit(
            "system",
            "modules.updated",
            str(actor_id),
            "module",
            name,
            {"action": "tags", "package_name": name, "tags": clean_tags},
            audience=None,
        )
        return {
            "ok": True,
            "package_name": name,
            "tags": clean_tags,
            "user_tags": self.list_tags(),
        }

    # ── Switch Combination Profiles (Presets) ──

    def list_profiles(self) -> list[dict[str, Any]]:
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT profile_name, states_json, created_by, updated_at "
                "FROM module_profiles ORDER BY profile_name ASC"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                states = json.loads(row["states_json"]) if row["states_json"] else {}
            except ValueError:
                states = {}
            if not isinstance(states, dict):
                states = {}
            out.append({
                "name": str(row["profile_name"]),
                "states": {str(k): bool(v) for k, v in states.items()},
                "created_by": str(row["created_by"]) if row["created_by"] is not None else None,
                "updated_at": float(row["updated_at"]),
            })
        return out

    def save_profile(self, name: str, states: dict[str, Any] | list[Any], *, actor_id: str) -> dict[str, Any]:
        clean_name = _clean_profile_name(name)
        normalized: dict[str, bool] = {}
        if isinstance(states, dict):
            for k, v in states.items():
                pkg = _clean_package_name(k)
                normalized[pkg] = bool(v)
        elif isinstance(states, list):
            for item in states:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    pkg = _clean_package_name(item[0])
                    normalized[pkg] = bool(item[1])
                else:
                    raise ValueError("states list entries must be [package_name, enabled] pairs")
        else:
            raise ValueError("states must be an object mapping package names to booleans")

        now = self.db.now()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO module_profiles (profile_name, states_json, created_by, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(profile_name) DO UPDATE SET "
                "states_json = excluded.states_json, "
                "created_by = excluded.created_by, "
                "updated_at = excluded.updated_at",
                (clean_name, json.dumps(normalized, ensure_ascii=False, sort_keys=True), str(actor_id), now),
            )
        self.events.emit(
            "system",
            "modules.updated",
            str(actor_id),
            "module_profile",
            clean_name,
            {"action": "profile_saved", "profile_name": clean_name},
            audience=None,
        )
        return {
            "ok": True,
            "profile": {
                "name": clean_name,
                "states": normalized,
                "created_by": str(actor_id),
                "updated_at": now,
            },
            "profiles": self.list_profiles(),
        }

    def delete_profile(self, name: str, *, actor_id: str) -> dict[str, Any]:
        clean_name = _clean_profile_name(name)
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM module_profiles WHERE profile_name = ?", (clean_name,))
            if not cur.rowcount:
                raise NotFoundError(f"module profile {clean_name!r} not found", target=f"module_profile:{clean_name}")
        self.events.emit(
            "system",
            "modules.updated",
            str(actor_id),
            "module_profile",
            clean_name,
            {"action": "profile_deleted", "profile_name": clean_name},
            audience=None,
        )
        return {
            "ok": True,
            "deleted": clean_name,
            "profiles": self.list_profiles(),
        }

    # ── Diffing, Enrichment & Dependency Plan ──

    @staticmethod
    def compute_changed_params(param_specs: list[dict[str, Any]], params: dict[str, Any]) -> list[str]:
        if not isinstance(params, dict) or not params:
            return []
        spec_by_key = {str(s["key"]): s for s in (param_specs or []) if isinstance(s, dict) and s.get("key")}
        changed: list[str] = []
        for spec in param_specs or []:
            key = str(spec.get("key") or "")
            if key and key in params and not _values_equal(params[key], spec.get("default")):
                changed.append(key)
        for key in sorted(params.keys()):
            if key not in spec_by_key:
                changed.append(key)
        return changed

    @staticmethod
    def _cached_registry_latest(packages_mgr) -> dict[str, str]:
        """Best-effort non-blocking lookup of latest registry versions (local or already-cached index only)."""
        if packages_mgr is None:
            return {}
        try:
            reg = packages_mgr.registry
            data = None
            if getattr(reg, "_index", None) is not None:
                data = reg._index
            elif getattr(reg, "local", False):
                data = reg.index(refresh=False)
            else:
                cached = getattr(reg, "cache", None)
                if cached is not None and (Path(cached) / "index.json").is_file():
                    data = json.loads((Path(cached) / "index.json").read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {}
            pkgs = data.get("packages") or {}
            out: dict[str, str] = {}
            for pkg_name, entry in pkgs.items():
                versions = [
                    v for v, row in (entry.get("versions") or {}).items()
                    if isinstance(row, dict) and not row.get("yanked")
                ]
                top = latest(versions)
                if top:
                    out[str(pkg_name)] = str(top)
            return out
        except Exception:
            return {}

    def enrich_packages(self, state_dict: dict[str, Any], *, packages_mgr=None) -> dict[str, Any]:
        configs = self.list_configs()
        user_tags = self.list_tags()
        profiles = self.list_profiles()
        latest_versions = self._cached_registry_latest(packages_mgr)

        raw_packages = state_dict.get("packages") or []
        enriched: list[dict[str, Any]] = []
        for raw_row in raw_packages:
            row = dict(raw_row)
            name = str(row.get("name") or "")
            cfg = configs.get(name) or self._default_config(name)

            raw_depends = row.get("depends")
            if isinstance(raw_depends, dict):
                depends_dict = {str(k): str(v) for k, v in raw_depends.items()}
            elif isinstance(raw_depends, (list, tuple)):
                depends_dict = {str(k): "" for k in raw_depends if str(k).strip()}
            else:
                depends_dict = {}
            requires_list = extract_dep_names({"depends": depends_dict, "requires": row.get("requires")})

            existing_specs = row.get("param_specs")
            param_specs = list(existing_specs) if isinstance(existing_specs, list) else derive_param_specs(row.get("path"))
            params = dict(cfg["params"])
            changed_params = self.compute_changed_params(param_specs, params)

            scope_mode = cfg["scope_mode"]
            workspace_id = cfg["workspace_id"]
            default_enabled = bool(cfg.get("default_enabled", row.get("default_enabled", True)))
            enabled = row.get("enabled", True) is not False

            has_update = bool(row.get("has_update", False))
            latest_ver = str(row.get("latest_version") or "")
            if not has_update and not row.get("link") and _is_registry_source(row.get("source")):
                cand = latest_versions.get(name)
                if cand and row.get("version"):
                    try:
                        if Version.parse(cand) > Version.parse(row["version"]):
                            has_update = True
                            latest_ver = cand
                    except ValueError:
                        pass

            is_custom_source = bool(row.get("link")) or not _is_registry_source(row.get("source"))
            changed = bool(
                row.get("changed")
                or is_custom_source
                or (enabled != default_enabled)
                or (scope_mode != "global")
                or bool(changed_params)
            )

            pkg_tags = list(user_tags.get(name, []))
            row.update({
                "depends": depends_dict,
                "requires": requires_list,
                "scope_mode": scope_mode,
                "workspace_id": workspace_id,
                "params": params,
                "param_specs": param_specs,
                "changed_params": changed_params,
                "default_enabled": default_enabled,
                "user_tags": pkg_tags,
                "has_update": has_update,
                "latest_version": latest_ver,
                "changed": changed,
            })
            enriched.append(row)

        problems = state_dict.get("problems")
        if not isinstance(problems, dict):
            problems = dict(getattr(packages_mgr, "problems", {}) or {}) if packages_mgr is not None else {}

        return {
            **state_dict,
            "packages": enriched,
            "profiles": profiles,
            "user_tags": user_tags,
            "problems": problems,
        }

    @staticmethod
    def resolve_enable_plan(name: str, installed_rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Compute topological dependency enable plan for `name`, handling cycles and missing deps."""
        target = _clean_package_name(name)
        by_name = {str(row.get("name") or ""): row for row in installed_rows if row.get("name")}
        if target not in by_name:
            raise NotFoundError(f"package {target!r} is not installed", target=f"module:{target}")

        visited: set[str] = set()
        order: list[str] = []
        missing: list[str] = []
        missing_seen: set[str] = set()

        def dfs(pkg_name: str) -> None:
            if pkg_name in visited:
                return
            visited.add(pkg_name)
            row = by_name[pkg_name]
            for dep in extract_dep_names(row):
                if dep not in by_name:
                    if dep not in missing_seen:
                        missing_seen.add(dep)
                        missing.append(dep)
                elif dep not in visited:
                    dfs(dep)
            order.append(pkg_name)

        dfs(target)
        to_enable = [pkg_name for pkg_name in order if by_name[pkg_name].get("enabled", True) is False]
        return {
            "target": target,
            "order": order,
            "to_enable": to_enable,
            "missing_dependencies": missing,
        }
