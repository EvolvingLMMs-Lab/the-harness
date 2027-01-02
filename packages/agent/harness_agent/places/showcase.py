"""Zero-domain-prior passive Showcase for an identity's creations.

Stores any creation an identity chooses to exhibit (Markdown essay/notes, interactive
HTML widget, SVG/PNG/JPEG artwork, data visualization, plain text, or a copy of any
workspace file) under `<identity>/showcase/` without ever spamming the chat stream.
Consumed identically across Desktop GUI, Terminal TUI, CLI, and agent `life.showcase(...)`.
"""
from __future__ import annotations

import mimetypes
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from harness_agent.memory.state import read, save

MAX_ITEM_BYTES = 10 * 1024 * 1024
MAX_ITEMS = 120
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _kind_for_mime(mime: str, filename: str) -> str:
    low = str(mime or "").lower()
    ext = Path(filename).suffix.lower()
    if low == "text/html" or ext in (".html", ".htm"):
        return "html"
    if low == "text/markdown" or ext in (".md", ".markdown"):
        return "markdown"
    if low.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
        return "image"
    if low.startswith("text/") or low in ("application/json",) or ext in (".txt", ".json", ".py", ".js", ".css", ".csv"):
        return "text"
    return "file"


def _safe_filename(name: str, default: str = "piece.md") -> str:
    leaf = Path(str(name or default)).name.strip()
    clean = _SAFE_NAME_RE.sub("_", leaf).strip("._")
    if not clean:
        clean = default
    if "." not in clean:
        clean += ".md"
    return clean[:120]


class Showcase:
    """Passive exhibition shelf under `<identity>/showcase/` (or unified `platform.showcase` when mounted)."""

    def __init__(self, identity, *, clock=time.time, platform=None):
        self.identity = identity
        self.root = identity.directory / "showcase"
        self.items_dir = self.root / "items"
        self.index_path = self.root / "index.json"
        self.clock = clock
        self._platform = platform
        self._lock = threading.RLock()

    def attach_platform(self, platform) -> None:
        with self._lock:
            self._platform = platform

    def _platform_showcase(self):
        plat = self._platform
        if plat is None:
            return None
        return getattr(plat, "showcase", None)

    def _platform_principal(self):
        from harness.sdk import DEFAULT_PARTICIPANT_PERMISSIONS, Principal

        pid = str(getattr(self.identity, "id", "") or "agent").strip() or "agent"
        display_name = str(getattr(self.identity, "name", "") or pid).strip() or pid
        auth = getattr(self._platform, "auth", None)
        if auth is not None:
            try:
                row = auth.get_participant(pid)
                if row is not None and isinstance(row.get("permissions"), (list, tuple, set, frozenset)):
                    return Principal(
                        participant_id=pid,
                        display_name=str(row.get("display_name") or display_name),
                        permissions=frozenset(row["permissions"]),
                        token_id="agent-runtime",
                    )
            except Exception:
                pass
        return Principal(
            participant_id=pid,
            display_name=display_name,
            permissions=frozenset(DEFAULT_PARTICIPANT_PERMISSIONS),
            token_id="agent-runtime",
        )

    @staticmethod
    def _from_platform_item(item: dict[str, Any], *, include_content: bool = False, platform=None, principal=None) -> dict[str, Any]:
        meta = item.get("preview_meta") if isinstance(item.get("preview_meta"), dict) else {}
        iid = str(item.get("item_id") or item.get("id") or "")
        mime = str(item.get("content_type") or meta.get("mime") or "text/markdown")
        name = str(meta.get("name") or f"{iid}.md")
        showcase_kind = str(item.get("kind") or "artifact")
        if showcase_kind == "catalog":
            file_kind = "catalog"
        else:
            file_kind = str(meta.get("file_kind") or meta.get("legacy_kind") or _kind_for_mime(mime, name))
        body = str(item.get("body") or "")
        preview = str(meta.get("preview") or "")
        if not preview and body and file_kind in ("markdown", "text"):
            preview = " ".join(body.split())[:220]
        size = int(meta.get("size") or len(body.encode("utf-8")))
        created = float(item.get("created_at") or 0.0)
        updated = float(item.get("updated_at") or created)
        out: dict[str, Any] = {
            "id": iid,
            "item_id": iid,
            "author_id": str(item.get("author_id") or ""),
            "title": str(item.get("title") or ""),
            "summary": str(item.get("summary") or ""),
            "name": name,
            "mime": mime,
            "content_type": mime,
            "kind": file_kind,
            "showcase_kind": showcase_kind,
            "size": size,
            "preview": preview,
            "tags": list(item.get("tags") or []),
            "attachment_ids": list(item.get("attachment_ids") or []),
            "preview_meta": dict(meta),
            "created": created,
            "updated": updated,
            "created_at": created,
            "updated_at": updated,
        }
        if item.get("source_catalog_entry"):
            out["source_catalog_entry"] = item["source_catalog_entry"]
        if "comment_count" in item:
            out["comment_count"] = int(item["comment_count"] or 0)
        if "comments" in item and isinstance(item["comments"], list):
            out["comments"] = [dict(c) for c in item["comments"]]
            out["comment_count"] = len(out["comments"])
        if include_content:
            if body or file_kind in ("markdown", "html", "text", "catalog") or mime == "image/svg+xml":
                out["content"] = body
            elif platform is not None and principal is not None and out["attachment_ids"]:
                import base64

                try:
                    found = platform.read_attachment(principal, str(out["attachment_ids"][0]))
                except Exception:
                    found = None
                if found is not None:
                    out["content_b64"] = base64.b64encode(found[0]).decode("ascii")
        return out

    def _load(self) -> list[dict[str, Any]]:
        rows = read(self.index_path, [])
        return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []

    def _save(self, rows: list[dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        save(self.index_path, rows[-MAX_ITEMS:])

    def list(
        self,
        *,
        author_id: str | None = None,
        kind: str = "all",
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        psvc = self._platform_showcase()
        if psvc is not None:
            principal = self._platform_principal()
            res = psvc.list_items(
                principal,
                kind=kind or "all",
                author_id=author_id,
                tag=tag,
                limit=200,
            )
            return [self._from_platform_item(it) for it in (res.get("items") or [])]
        with self._lock:
            rows = self._load()
        if tag:
            needle = str(tag).strip().casefold()
            rows = [r for r in rows if any(str(t).strip().casefold() == needle for t in (r.get("tags") or []))]
        rows.sort(key=lambda r: -float(r.get("updated") or r.get("created") or 0.0))
        return [dict(r) for r in rows]

    def publish(
        self,
        *,
        title: str,
        summary: str = "",
        content: str | bytes | None = None,
        path: str | Path | None = None,
        name: str | None = None,
        item_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_title = " ".join(str(title or "").split()).strip()[:160]
        if not clean_title:
            raise ValueError("showcase item needs a title")
        clean_summary = " ".join(str(summary or "").split()).strip()[:400]

        blob: bytes | None = None
        filename = ""
        if path is not None and str(path).strip():
            src = Path(str(path)).expanduser()
            if not src.is_absolute():
                src = self.identity.workspace_dir() / src
            src = src.resolve()
            if not src.is_file():
                raise ValueError(f"showcase source file not found: {src}")
            if src.stat().st_size > MAX_ITEM_BYTES:
                raise ValueError("showcase file exceeds 10 MB limit")
            blob = src.read_bytes()
            filename = _safe_filename(name or src.name)
        elif content is not None:
            blob = content if isinstance(content, bytes) else str(content).encode("utf-8")
            if len(blob) > MAX_ITEM_BYTES:
                raise ValueError("showcase content exceeds 10 MB limit")
            filename = _safe_filename(name or f"{clean_title[:40]}.md")
        else:
            raise ValueError("showcase publish needs either content or a workspace file path")

        guessed, _ = mimetypes.guess_type(filename)
        if filename.lower().endswith(".md"):
            mime = "text/markdown"
        elif filename.lower().endswith(".svg"):
            mime = "image/svg+xml"
        else:
            mime = guessed or "text/plain"
        kind = _kind_for_mime(mime, filename)
        preview = ""
        if kind in ("markdown", "text"):
            preview = " ".join(blob.decode("utf-8", errors="replace").split())[:220]
        clean_tags = [str(t).strip()[:32] for t in (tags or ()) if str(t).strip()][:8]

        psvc = self._platform_showcase()
        if psvc is not None:
            from harness.sdk import PermissionDeniedError

            principal = self._platform_principal()
            attachment_ids: list[str] = []
            if kind in ("markdown", "html", "text") or mime == "image/svg+xml":
                text_body = blob.decode("utf-8", errors="replace")
            else:
                text_body = ""
                save_att = getattr(self._platform, "save_attachment", None)
                if callable(save_att):
                    saved = save_att(
                        principal,
                        blob,
                        filename=filename,
                        mime=mime,
                        scope_kind="showcase",
                        scope_id=str(item_id or ""),
                    )
                    if isinstance(saved, dict) and saved.get("attachment_id"):
                        attachment_ids.append(str(saved["attachment_id"]))
            payload: dict[str, Any] = {
                "kind": "artifact",
                "title": clean_title,
                "summary": clean_summary,
                "content_type": mime,
                "body": text_body,
                "attachment_ids": attachment_ids,
                "tags": clean_tags,
                "preview_meta": {
                    "name": filename,
                    "mime": mime,
                    "file_kind": kind,
                    "size": len(blob),
                    "preview": preview,
                },
            }
            if item_id and str(item_id).strip():
                payload["item_id"] = str(item_id).strip()
            try:
                res = psvc.publish_item(principal, payload)
            except PermissionDeniedError as exc:
                raise ValueError(str(exc)) from None
            return self._from_platform_item(res["item"])

        now_ts = self.clock()
        with self._lock:
            self.items_dir.mkdir(parents=True, exist_ok=True)
            rows = self._load()
            existing = next((r for r in rows if item_id and r.get("id") == item_id), None)
            sid = existing["id"] if existing else ("s" + uuid.uuid4().hex[:10])
            stored_file = f"{sid}-{filename}"
            dest = self.items_dir / stored_file
            if existing and existing.get("file") and existing["file"] != stored_file:
                old = self.items_dir / str(existing["file"])
                if old.is_file():
                    try:
                        old.unlink()
                    except OSError:
                        pass
            dest.write_bytes(blob)
            row = {
                "id": sid,
                "title": clean_title,
                "summary": clean_summary,
                "name": filename,
                "file": stored_file,
                "mime": mime,
                "kind": kind,
                "size": len(blob),
                "preview": preview,
                "tags": clean_tags,
                "created": float(existing["created"]) if existing else now_ts,
                "updated": now_ts,
            }
            rows = [r for r in rows if r.get("id") != sid]
            rows.append(row)
            self._save(rows)
            return dict(row)

    def _resolve_platform_item_id(self, psvc, principal, target: str) -> str:
        from harness.sdk import NotFoundError

        try:
            psvc.get_item(principal, target)
            return target
        except NotFoundError:
            legacy_alias = f"leg_{principal.participant_id}_{target}"
            try:
                psvc.get_item(principal, legacy_alias)
                return legacy_alias
            except NotFoundError:
                raise ValueError(f"no showcase item {target!r}") from None

    def read_item(self, item_id: str) -> dict[str, Any]:
        target = str(item_id or "").strip()
        psvc = self._platform_showcase()
        if psvc is not None:
            from harness.sdk import NotFoundError, PermissionDeniedError

            principal = self._platform_principal()
            try:
                resolved_id = self._resolve_platform_item_id(psvc, principal, target)
                res = psvc.get_item(principal, resolved_id)
            except (NotFoundError, PermissionDeniedError) as exc:
                raise ValueError(str(exc)) from None
            return self._from_platform_item(
                res["item"],
                include_content=True,
                platform=self._platform,
                principal=principal,
            )

        with self._lock:
            rows = self._load()
            row = next((r for r in rows if r.get("id") == target), None)
        if row is None:
            raise ValueError(f"no showcase item {target!r}")
        file_path = self.items_dir / str(row["file"])
        if not file_path.is_file():
            raise ValueError(f"showcase file missing for {target!r}")
        out = dict(row)
        if row.get("kind") in ("markdown", "html", "text") or row.get("mime") == "image/svg+xml":
            out["content"] = file_path.read_text(encoding="utf-8", errors="replace")
        else:
            import base64

            out["content_b64"] = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return out

    def add_comment(self, item_id: str, text: str, *, reply_to: str | None = None) -> dict[str, Any]:
        target = str(item_id or "").strip()
        psvc = self._platform_showcase()
        if psvc is None:
            raise ValueError("showcase comments require mounted platform showcase service")
        from harness.sdk import NotFoundError, PermissionDeniedError

        principal = self._platform_principal()
        try:
            resolved_id = self._resolve_platform_item_id(psvc, principal, target)
            return psvc.add_comment(principal, resolved_id, text, reply_to=reply_to)
        except (NotFoundError, PermissionDeniedError) as exc:
            raise ValueError(str(exc)) from None

    def file_path(self, item_id: str) -> tuple[dict[str, Any], Path]:
        target = str(item_id or "").strip()
        with self._lock:
            row = next((r for r in self._load() if r.get("id") == target), None)
        if row is None:
            raise ValueError(f"no showcase item {target!r}")
        path = self.items_dir / str(row["file"])
        if not path.is_file():
            raise ValueError(f"showcase file missing for {target!r}")
        return dict(row), path

    def remove(self, item_id: str) -> dict[str, Any]:
        target = str(item_id or "").strip()
        psvc = self._platform_showcase()
        if psvc is not None:
            from harness.sdk import NotFoundError, PermissionDeniedError

            principal = self._platform_principal()
            try:
                resolved_id = self._resolve_platform_item_id(psvc, principal, target)
                psvc.delete_item(principal, resolved_id)
            except (NotFoundError, PermissionDeniedError) as exc:
                raise ValueError(str(exc)) from None
            return {"removed": resolved_id, "deleted": True}

        with self._lock:
            rows = self._load()
            found = next((r for r in rows if r.get("id") == target), None)
            if found is None:
                raise ValueError(f"no showcase item {target!r}")
            kept = [r for r in rows if r.get("id") != target]
            self._save(kept)
            file_path = self.items_dir / str(found.get("file") or "")
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass
            return {"removed": target}
