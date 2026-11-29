"""Durable state and sandboxed workspace manager for Agent Home Space."""

from __future__ import annotations

import copy
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from .vocabulary import MAX_DRAFT_BYTES, VOCABULARY

PROTECTED_IDS = frozenset({
    "room:studio",
    "container:board",
    "container:desk",
    "container:shelf",
    "actor:owner",
    "actor:agent",
})
CONTAINER_TYPES = frozenset({"home.room", "home.container"})
_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def normalize_draft_path(raw: str) -> str:
    """Validate and normalize a relative workspace path strictly inside workspace/."""
    value = str(raw or "").strip().replace("\\", "/")
    if not value or "\x00" in value:
        raise ValueError("draft path must be a non-empty relative path")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ValueError("draft path must be relative to workspace/")
    parts = [p for p in value.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError("draft path must not escape workspace/")
    return "/".join(parts)


def draft_id_for(rel_path: str) -> str:
    slug = _SLUG_RE.sub("-", rel_path.replace("/", "__")).strip("-") or "draft"
    return f"draft:{slug[:96]}"


def slugify_id(prefix: str, text: str, existing: set[str]) -> str:
    base = _SLUG_RE.sub("-", text.lower()).strip("-")[:48] or "item"
    candidate = f"{prefix}:{base}"
    if candidate not in existing:
        return candidate
    idx = 2
    while f"{candidate}-{idx}" in existing:
        idx += 1
    return f"{candidate}-{idx}"


def initial_state() -> dict[str, Any]:
    ts = _iso_now()
    things: dict[str, dict[str, Any]] = {
        "room:studio": {
            "id": "room:studio",
            "type": "home.room",
            "title": "Studio",
            "summary": "Default home room",
            "tags": ["home"],
            "updated_at": ts,
            "meta": {},
        },
        "container:board": {
            "id": "container:board",
            "type": "home.container",
            "title": "Board",
            "role": "board",
            "summary": "Notes and open threads",
            "tags": [],
            "updated_at": ts,
            "meta": {},
        },
        "container:desk": {
            "id": "container:desk",
            "type": "home.container",
            "title": "Workbench",
            "role": "desk",
            "summary": "Sandboxed drafts",
            "tags": [],
            "updated_at": ts,
            "meta": {},
        },
        "container:shelf": {
            "id": "container:shelf",
            "type": "home.container",
            "title": "Shelf",
            "role": "shelf",
            "summary": "Curated artifacts",
            "tags": [],
            "updated_at": ts,
            "meta": {},
        },
        "actor:owner": {
            "id": "actor:owner",
            "type": "home.actor",
            "title": "Owner",
            "role": "owner",
            "state": "awake",
            "where": "home",
            "note": "",
            "tags": [],
            "updated_at": ts,
            "meta": {},
        },
        "actor:agent": {
            "id": "actor:agent",
            "type": "home.actor",
            "title": "Agent",
            "role": "agent",
            "state": "awake",
            "where": "home",
            "note": "",
            "tags": [],
            "updated_at": ts,
            "meta": {},
        },
    }
    relations = [
        {"rel": "home.in", "from": "container:board", "to": "room:studio"},
        {"rel": "home.in", "from": "container:desk", "to": "room:studio"},
        {"rel": "home.in", "from": "container:shelf", "to": "room:studio"},
        {"rel": "home.in", "from": "actor:owner", "to": "room:studio"},
        {"rel": "home.in", "from": "actor:agent", "to": "room:studio"},
    ]
    return {"version": 1, "things": things, "relations": relations}


class HomeState:
    """Manages Home Space things, relations, and sandboxed workspace/ drafts."""

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir).resolve() if data_dir is not None else None
        self.state_file = (self.data_dir / "state.json") if self.data_dir is not None else None
        self.workspace_dir = (self.data_dir / "workspace") if self.data_dir is not None else None
        self._mem_files: dict[str, str] = {}
        if self.workspace_dir is not None:
            self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.state_file is not None and self.state_file.is_file():
            try:
                loaded = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("things"), dict):
                    loaded.setdefault("relations", [])
                    loaded.setdefault("version", 1)
                    self._ensure_core_entities(loaded)
                    return loaded
            except (OSError, ValueError):
                pass
        seeded = initial_state()
        self._save_data(seeded)
        return seeded

    def _ensure_core_entities(self, data: dict[str, Any]) -> None:
        seed = initial_state()
        for tid, obj in seed["things"].items():
            data["things"].setdefault(tid, obj)
        existing_rels = {(r.get("rel"), r.get("from"), r.get("to")) for r in data["relations"]}
        for rel in seed["relations"]:
            key = (rel["rel"], rel["from"], rel["to"])
            if key not in existing_rels:
                data["relations"].append(rel)

    def _save_data(self, data: dict[str, Any]) -> None:
        if self.state_file is not None:
            _atomic_write_text(self.state_file, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def save(self) -> None:
        self._save_data(self.data)

    @property
    def things(self) -> dict[str, dict[str, Any]]:
        return self.data["things"]

    @property
    def relations(self) -> list[dict[str, str]]:
        return self.data["relations"]

    def validate_container(self, target_id: str) -> dict[str, Any] | None:
        t = self.things.get(target_id)
        if t is None or t.get("type") not in CONTAINER_TYPES:
            return None
        return t

    def set_relation_in(self, thing_id: str, container_id: str) -> None:
        self.data["relations"] = [
            r for r in self.data["relations"]
            if not (r.get("rel") == "home.in" and r.get("from") == thing_id)
        ]
        self.data["relations"].append({"rel": "home.in", "from": thing_id, "to": container_id})

    def set_relation_by(self, thing_id: str, actor_id: str) -> None:
        if actor_id not in self.things:
            return
        self.data["relations"] = [
            r for r in self.data["relations"]
            if not (r.get("rel") == "home.by" and r.get("from") == thing_id)
        ]
        self.data["relations"].append({"rel": "home.by", "from": thing_id, "to": actor_id})

    def remove_thing(self, thing_id: str) -> None:
        self.things.pop(thing_id, None)
        self.data["relations"] = [
            r for r in self.data["relations"]
            if thing_id not in (r.get("from"), r.get("to"))
        ]

    # -- Sandboxed draft workspace ----------------------------------------------------------

    def _resolve_workspace_path(self, rel_path: str) -> Path:
        assert self.workspace_dir is not None
        norm = normalize_draft_path(rel_path)
        root = self.workspace_dir.resolve()
        candidate = (root / norm).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("draft path escapes workspace/") from exc
        return candidate

    def write_draft_file(self, rel_path: str, content: str) -> tuple[str, int]:
        norm = normalize_draft_path(rel_path)
        raw = content.encode("utf-8")
        if len(raw) > MAX_DRAFT_BYTES:
            raise ValueError(f"draft exceeds {MAX_DRAFT_BYTES} bytes")
        if self.workspace_dir is None:
            self._mem_files[norm] = content
            return norm, len(raw)
        target = self._resolve_workspace_path(norm)
        _atomic_write_text(target, content)
        return norm, len(raw)

    def read_draft_file(self, rel_path: str) -> str:
        norm = normalize_draft_path(rel_path)
        if self.workspace_dir is None:
            if norm not in self._mem_files:
                raise FileNotFoundError(norm)
            return self._mem_files[norm]
        target = self._resolve_workspace_path(norm)
        if not target.is_file():
            raise FileNotFoundError(norm)
        return target.read_text(encoding="utf-8")

    def delete_draft_file(self, rel_path: str) -> str:
        norm = normalize_draft_path(rel_path)
        if self.workspace_dir is None:
            self._mem_files.pop(norm, None)
            return norm
        target = self._resolve_workspace_path(norm)
        if target.is_file():
            target.unlink()
        return norm

    def list_draft_files(self) -> dict[str, str]:
        if self.workspace_dir is None:
            return dict(self._mem_files)
        out: dict[str, str] = {}
        root = self.workspace_dir.resolve()
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.name.startswith("."):
                rel = path.relative_to(root).as_posix()
                try:
                    out[rel] = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
        return out

    # -- Snapshot / Restore -----------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": copy.deepcopy(self.data),
            "files": self.list_draft_files(),
        }

    def restore(self, snap: dict[str, Any]) -> None:
        if not isinstance(snap, dict) or not isinstance(snap.get("state"), dict):
            raise ValueError("malformed snapshot payload")
        restored = copy.deepcopy(snap["state"])
        self._ensure_core_entities(restored)
        files = snap.get("files") if isinstance(snap.get("files"), dict) else {}
        if self.workspace_dir is None:
            self._mem_files = {normalize_draft_path(k): str(v) for k, v in files.items()}
        else:
            root = self.workspace_dir.resolve()
            # Remove existing files not in snapshot
            wanted = {normalize_draft_path(k): str(v) for k, v in files.items()}
            for existing in list(root.rglob("*")):
                if existing.is_file():
                    rel = existing.relative_to(root).as_posix()
                    if rel not in wanted:
                        existing.unlink(missing_ok=True)
            for rel, text in wanted.items():
                target = self._resolve_workspace_path(rel)
                _atomic_write_text(target, text)
        self.data = restored
        self.save()

    # -- Validation & Text Summary ----------------------------------------------------------

    def validate_graph(self, candidate: dict[str, Any]) -> tuple[str, str] | None:
        things = candidate.get("things") or {}
        for tid in PROTECTED_IDS:
            if tid not in things:
                return ("home.protected", f"{tid} cannot be removed")
        for tid, obj in things.items():
            if obj.get("id") != tid:
                return ("home.unique_id", f"thing id mismatch for {tid}")
            if obj.get("type") not in VOCABULARY["types"]:
                return ("malformed", f"unknown type {obj.get('type')!r}")
        for rel in candidate.get("relations") or []:
            if rel.get("from") not in things or rel.get("to") not in things:
                return ("home.no_such_thing", "relation endpoints must exist")
            if rel.get("rel") == "home.in":
                if things[rel["to"]].get("type") not in CONTAINER_TYPES:
                    return ("home.valid_container", f"{rel['to']} is not a room or container")
        return None

    def render_text_summary(self) -> str:
        agent = self.things.get("actor:agent", {})
        owner = self.things.get("actor:owner", {})
        notes = [t for t in self.things.values() if t.get("type") == "home.note" and t.get("status", "open") != "archived"]
        drafts = [t for t in self.things.values() if t.get("type") == "home.draft"]
        artifacts = [t for t in self.things.values() if t.get("type") == "home.artifact"]
        lines = [
            f"Room: {self.things.get('room:studio', {}).get('title', 'Studio')}",
            f"Agent: {agent.get('state', 'awake')} ({agent.get('where', 'home')})"
            + (f" - {agent['note']}" if agent.get("note") else ""),
            f"Owner: {owner.get('state', 'awake')}",
        ]
        if notes:
            lines.append(f"Board ({len(notes)}):")
            for n in notes[:12]:
                status = n.get("status", "open")
                lines.append(f"  - [{status}] {n['id']}: {n.get('title', '')}")
        else:
            lines.append("Board: empty")
        if drafts:
            lines.append(f"Workbench ({len(drafts)}): " + ", ".join(d.get("path", d["id"]) for d in drafts[:10]))
        else:
            lines.append("Workbench: empty")
        if artifacts:
            lines.append(f"Shelf ({len(artifacts)}):")
            for a in artifacts[:10]:
                lines.append(f"  - {a['id']}: {a.get('title', '')}")
        else:
            lines.append("Shelf: empty")
        return "\n".join(lines)
