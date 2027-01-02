"""Capability 7: Showcase Hub Service (`/api/showcase/*`).

Implements v2 Contract §3.2(7) and `03` Rule 9:
- Supports `kind="artifact"` (published creations) and `kind="catalog"` (installable/openable
  manifest objects).
- Comments on showcase items.
- `POST /api/showcase/catalog/{entry_id}/materialize` (`{action: "open"|"install"}`):
  enforces object ACL (`require_approval` / `deny`) and `modules.manage` for `install`,
  and instantiates an independent `kind="artifact"` item with `source_catalog_entry`.
- One-time lossless import of legacy `agents/*/showcase/index.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
import secrets
from typing import Any

from ..host.acl import AclStore, ApprovalStore
from ..host.auth import ApprovalRequiredError, NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _safe_json(raw: str | None, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except ValueError:
        return default


class ShowcaseService:
    """Unified Showcase hub service."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        approvals: ApprovalStore,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.db = db
        self.events = events
        self.acl = acl
        self.approvals = approvals
        self._import_legacy_once()

    def _import_legacy_once(self) -> None:
        if self.db.meta_get("migrated_showcase") == "1":
            return
        agents_dir = self._agents_root
        if not agents_dir.is_dir():
            self.db.meta_set("migrated_showcase", "1")
            return
        now = self.db.now()
        with self.db.transaction() as conn:
            for entry in sorted(agents_dir.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                idx_file = entry / "showcase" / "index.json"
                if not idx_file.is_file():
                    continue
                try:
                    rows = json.loads(idx_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(rows, list):
                    continue
                author_id = entry.name
                items_dir = entry / "showcase" / "items"
                for r in rows:
                    if not isinstance(r, dict) or not r.get("id"):
                        continue
                    item_id = f"leg_{author_id}_{r['id']}"
                    body = ""
                    fpath = items_dir / str(r.get("file") or "")
                    legacy_kind = str(r.get("kind") or "")
                    legacy_mime = str(r.get("mime") or "text/markdown")
                    if fpath.is_file() and (
                        legacy_kind in ("markdown", "html", "text")
                        or legacy_mime == "image/svg+xml"
                    ):
                        try:
                            body = fpath.read_text(encoding="utf-8", errors="replace")[:200_000]
                        except OSError:
                            body = ""
                    created = float(r.get("created") or now)
                    updated = float(r.get("updated") or created)
                    preview_meta = {
                        "legacy_file": r.get("file"),
                        "legacy_kind": legacy_kind or None,
                        "name": r.get("name"),
                        "size": r.get("size"),
                        "preview": r.get("preview"),
                    }
                    conn.execute(
                        "INSERT OR IGNORE INTO showcase_items "
                        "(item_id, kind, author_id, title, summary, content_type, body, "
                        "attachment_ids_json, tags_json, preview_meta_json, created_at, updated_at) "
                        "VALUES (?, 'artifact', ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)",
                        (
                            item_id,
                            author_id,
                            str(r.get("title") or r["id"])[:160],
                            str(r.get("summary") or "")[:400],
                            legacy_mime,
                            body,
                            json.dumps(r.get("tags") or [], ensure_ascii=False),
                            json.dumps(preview_meta, ensure_ascii=False),
                            created,
                            updated,
                        ),
                    )
        self.db.meta_set("migrated_showcase", "1")

    @staticmethod
    def _format_item(
        row,
        comments: list[dict[str, Any]] | None = None,
        *,
        comment_count: int | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": str(row["item_id"]),
            "item_id": str(row["item_id"]),
            "kind": str(row["kind"]),
            "author_id": str(row["author_id"]),
            "title": str(row["title"]),
            "summary": str(row["summary"] or ""),
            "content_type": str(row["content_type"] or "text/markdown"),
            "body": str(row["body"] or ""),
            "attachment_ids": _safe_json(row["attachment_ids_json"], []),
            "tags": _safe_json(row["tags_json"], []),
            "preview_meta": _safe_json(row["preview_meta_json"], {}),
            "source_catalog_entry": str(row["source_catalog_entry"]) if row["source_catalog_entry"] else None,
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }
        if comments is not None:
            out["comments"] = comments
            out["comment_count"] = len(comments)
        elif comment_count is not None:
            out["comment_count"] = int(comment_count)
        return out

    def list_items(
        self,
        principal: Principal,
        *,
        kind: str = "all",
        author_id: str | None = None,
        tag: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        _require_cap(principal, "showcase.use", "showcase:items")
        k = str(kind or "all").strip().lower()
        if k not in ("all", "artifact", "catalog"):
            raise ValueError("kind must be all, artifact, or catalog")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        offset = max(0, int((decode_cursor(cursor) or {}).get("offset") or 0))
        author_filter = str(author_id or "").strip() or None
        tag_filter = str(tag or "").strip().casefold() or None

        with self.db.lock() as conn:
            sql = "SELECT * FROM showcase_items WHERE deleted_at IS NULL "
            params: list[Any] = []
            if k != "all":
                sql += "AND kind = ? "
                params.append(k)
            if author_filter:
                sql += "AND author_id = ? "
                params.append(author_filter)
            sql += "ORDER BY updated_at DESC, item_id DESC"
            rows = conn.execute(sql, params).fetchall()
            count_rows = conn.execute(
                "SELECT item_id, COUNT(*) AS cnt FROM showcase_comments GROUP BY item_id"
            ).fetchall()
            comment_counts = {str(c["item_id"]): int(c["cnt"]) for c in count_rows}

        formatted = [
            self._format_item(r, comment_count=comment_counts.get(str(r["item_id"]), 0))
            for r in rows
        ]
        if tag_filter:
            formatted = [
                it for it in formatted
                if any(str(t).strip().casefold() == tag_filter for t in (it.get("tags") or []))
            ]
        page = formatted[offset:offset + page_limit]
        has_more = offset + page_limit < len(formatted)
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"ok": True, "items": page, "next_cursor": next_cursor, "has_more": has_more}

    def get_item(self, principal: Principal, item_id: str) -> dict[str, Any]:
        _require_cap(principal, "showcase.use", f"showcase:{item_id}")
        iid = str(item_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute(
                "SELECT * FROM showcase_items WHERE item_id = ? AND deleted_at IS NULL",
                (iid,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"showcase item {iid!r} not found", target=f"showcase:{iid}")
            crows = conn.execute(
                "SELECT * FROM showcase_comments WHERE item_id = ? ORDER BY created_at ASC",
                (iid,),
            ).fetchall()
            comments = [
                {
                    "id": str(c["comment_id"]),
                    "comment_id": str(c["comment_id"]),
                    "item_id": iid,
                    "author_id": str(c["author_id"]),
                    "text": str(c["text"]),
                    "reply_to": str(c["reply_to_id"]) if c["reply_to_id"] else None,
                    "created_at": float(c["created_at"]),
                }
                for c in crows
            ]
            item = self._format_item(row, comments=comments)
        return {"ok": True, "item": item}

    def publish_item(self, principal: Principal, body: dict[str, Any]) -> dict[str, Any]:
        _require_cap(principal, "showcase.use", "showcase:publish")
        kind = str(body.get("kind") or "artifact").strip().lower()
        if kind not in ("artifact", "catalog"):
            raise ValueError("kind must be artifact or catalog")
        title = " ".join(str(body.get("title") or "").split()).strip()[:160]
        if not title:
            raise ValueError("showcase item title is required")
        summary = " ".join(str(body.get("summary") or "").split()).strip()[:400]
        content_type = str(body.get("content_type") or "text/markdown").strip()[:80] or "text/markdown"
        text_body = str(body.get("body") if "body" in body else (body.get("content") or ""))
        attachment_ids = [str(a).strip() for a in (body.get("attachment_ids") or []) if str(a or "").strip()]
        tags = [str(t).strip()[:32] for t in (body.get("tags") or []) if str(t or "").strip()][:16]
        preview_meta = body.get("preview_meta") if isinstance(body.get("preview_meta"), dict) else {}
        if isinstance(body.get("entries"), list) and "entries" not in preview_meta:
            preview_meta = {**preview_meta, "entries": body["entries"]}

        now = self.db.now()
        requested_id = str(body.get("item_id") or body.get("id") or "").strip()
        with self.db.transaction() as conn:
            existing = None
            if requested_id:
                existing = conn.execute(
                    "SELECT * FROM showcase_items WHERE item_id = ? AND deleted_at IS NULL",
                    (requested_id,),
                ).fetchone()
                if existing is not None and str(existing["author_id"]) != principal.participant_id:
                    decision = self.acl.evaluate(
                        "showcase", requested_id, principal.participant_id, "write", default="deny"
                    )
                    if decision.effect != "allow":
                        raise PermissionDeniedError(
                            "only the author can update this showcase item",
                            permission="showcase.use",
                            target=f"showcase:{requested_id}",
                        )
            if existing is not None:
                item_id = str(existing["item_id"])
                conn.execute(
                    "UPDATE showcase_items SET kind = ?, title = ?, summary = ?, content_type = ?, "
                    "body = ?, attachment_ids_json = ?, tags_json = ?, preview_meta_json = ?, "
                    "updated_at = ? WHERE item_id = ?",
                    (
                        kind,
                        title,
                        summary,
                        content_type,
                        text_body,
                        json.dumps(attachment_ids, ensure_ascii=False),
                        json.dumps(tags, ensure_ascii=False),
                        json.dumps(preview_meta, ensure_ascii=False),
                        now,
                        item_id,
                    ),
                )
            else:
                item_id = f"sh_{secrets.token_hex(10)}"
                conn.execute(
                    "INSERT INTO showcase_items "
                    "(item_id, kind, author_id, title, summary, content_type, body, "
                    "attachment_ids_json, tags_json, preview_meta_json, source_catalog_entry, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                    (
                        item_id,
                        kind,
                        principal.participant_id,
                        title,
                        summary,
                        content_type,
                        text_body,
                        json.dumps(attachment_ids, ensure_ascii=False),
                        json.dumps(tags, ensure_ascii=False),
                        json.dumps(preview_meta, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM showcase_items WHERE item_id = ?", (item_id,)).fetchone()
            crows = conn.execute(
                "SELECT * FROM showcase_comments WHERE item_id = ? ORDER BY created_at ASC",
                (item_id,),
            ).fetchall()
            comments = [
                {
                    "id": str(c["comment_id"]),
                    "comment_id": str(c["comment_id"]),
                    "item_id": item_id,
                    "author_id": str(c["author_id"]),
                    "text": str(c["text"]),
                    "reply_to": str(c["reply_to_id"]) if c["reply_to_id"] else None,
                    "created_at": float(c["created_at"]),
                }
                for c in crows
            ]
            item = self._format_item(row, comments=comments)

        self.events.emit(
            "showcase",
            "showcase.item.published",
            principal.participant_id,
            "showcase",
            item_id,
            {"item_id": item_id, "kind": kind, "title": title, "author_id": principal.participant_id},
            audience=None,
        )
        return {"ok": True, "item": item}

    def delete_item(self, principal: Principal, item_id: str) -> dict[str, Any]:
        _require_cap(principal, "showcase.use", f"showcase:{item_id}")
        iid = str(item_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM showcase_items WHERE item_id = ? AND deleted_at IS NULL",
                (iid,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"showcase item {iid!r} not found", target=f"showcase:{iid}")
            if str(row["author_id"]) != principal.participant_id:
                decision = self.acl.evaluate("showcase", iid, principal.participant_id, "delete", default="deny")
                if decision.effect != "allow":
                    raise PermissionDeniedError(
                        "only the author can delete this showcase item",
                        permission="showcase.use",
                        target=f"showcase:{iid}",
                    )
            conn.execute("UPDATE showcase_items SET deleted_at = ?, updated_at = ? WHERE item_id = ?", (now, now, iid))
        return {"ok": True, "item_id": iid, "deleted": True}

    def add_comment(self, principal: Principal, item_id: str, text: str, *, reply_to: str | None = None) -> dict[str, Any]:
        _require_cap(principal, "showcase.use", f"showcase:{item_id}")
        iid = str(item_id or "").strip()
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("comment text is required")
        reply_id = str(reply_to).strip() if reply_to is not None and str(reply_to).strip() else None
        now = self.db.now()
        cid = f"sc_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM showcase_items WHERE item_id = ? AND deleted_at IS NULL",
                (iid,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"showcase item {iid!r} not found", target=f"showcase:{iid}")
            conn.execute(
                "INSERT INTO showcase_comments (comment_id, item_id, author_id, text, reply_to_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cid, iid, principal.participant_id, clean_text[:2000], reply_id, now),
            )
        comment = {
            "id": cid,
            "comment_id": cid,
            "item_id": iid,
            "author_id": principal.participant_id,
            "text": clean_text[:2000],
            "reply_to": reply_id,
            "created_at": now,
        }
        self.events.emit(
            "showcase",
            "showcase.comment.created",
            principal.participant_id,
            "showcase",
            iid,
            {
                "id": cid,
                "comment_id": cid,
                "item_id": iid,
                "author_id": principal.participant_id,
                "text": clean_text[:200],
            },
            audience=None,
        )
        return {"ok": True, "comment": comment}

    def _find_catalog_entry(self, conn, entry_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        # 1. Direct match on a catalog item's own item_id.
        row = conn.execute(
            "SELECT * FROM showcase_items WHERE item_id = ? AND kind = 'catalog' AND deleted_at IS NULL",
            (entry_id,),
        ).fetchone()
        if row is not None:
            item = self._format_item(row)
            return item, None

        # 2. Match an entry inside any catalog item's preview_meta.entries.
        rows = conn.execute(
            "SELECT * FROM showcase_items WHERE kind = 'catalog' AND deleted_at IS NULL ORDER BY updated_at DESC"
        ).fetchall()
        for r in rows:
            item = self._format_item(r)
            entries = (item.get("preview_meta") or {}).get("entries")
            if isinstance(entries, list):
                for ent in entries:
                    if isinstance(ent, dict) and str(ent.get("id") or "").strip() == entry_id:
                        return item, ent
        raise NotFoundError(f"catalog entry {entry_id!r} not found", target=f"showcase:{entry_id}")

    def materialize_catalog(self, principal: Principal, entry_id: str, action: str = "open") -> dict[str, Any]:
        _require_cap(principal, "showcase.use", f"showcase:{entry_id}")
        eid = str(entry_id or "").strip()
        act = str(action or "open").strip().lower()
        if act not in ("open", "install"):
            raise ValueError("action must be open or install")

        with self.db.lock() as conn:
            catalog_item, sub_entry = self._find_catalog_entry(conn, eid)

        # Enforce object-level ACL (may raise 403 or 202 ApprovalRequiredError).
        try:
            self.acl.enforce(
                "showcase",
                eid,
                principal,
                act,
                default="allow",
                approval_store=self.approvals,
                scope_summary=f"showcase catalog {act}: {eid}",
                request_payload={"entry_id": eid, "action": act, "catalog_id": catalog_item["item_id"]},
            )
        except ApprovalRequiredError as exc:
            self.events.emit(
                "approval",
                "approval.requested",
                principal.participant_id,
                "approval",
                str(exc.approval_id or ""),
                {"approval_id": exc.approval_id, "object_kind": "showcase", "object_id": eid, "action": act},
                audience={"participants": [principal.participant_id], "perm": "approval.decide"},
            )
            raise

        # Installing from a catalog additionally requires `modules.manage`.
        if act == "install":
            _require_cap(principal, "modules.manage", f"showcase:{eid}")

        src = sub_entry if sub_entry is not None else catalog_item
        title = str(src.get("title") or catalog_item["title"])[:160]
        summary = str(src.get("summary") or catalog_item["summary"])[:400]
        content_type = str(src.get("content_type") or catalog_item["content_type"] or "text/markdown")
        text_body = str(src.get("body") or catalog_item["body"] or "")
        tags = list(src.get("tags") or catalog_item.get("tags") or [])
        preview_meta = {
            "materialized_action": act,
            "source_catalog_id": catalog_item["item_id"],
            "source_catalog_entry": eid,
        }

        now = self.db.now()
        new_id = f"sh_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO showcase_items "
                "(item_id, kind, author_id, title, summary, content_type, body, "
                "attachment_ids_json, tags_json, preview_meta_json, source_catalog_entry, created_at, updated_at) "
                "VALUES (?, 'artifact', ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)",
                (
                    new_id,
                    principal.participant_id,
                    title,
                    summary,
                    content_type,
                    text_body,
                    json.dumps(tags, ensure_ascii=False),
                    json.dumps(preview_meta, ensure_ascii=False),
                    eid,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM showcase_items WHERE item_id = ?", (new_id,)).fetchone()
            artifact = self._format_item(row, comments=[])

        self.events.emit(
            "showcase",
            "showcase.catalog.materialized",
            principal.participant_id,
            "showcase",
            new_id,
            {"item_id": new_id, "source_catalog_entry": eid, "action": act},
            audience=None,
        )
        return {"ok": True, "action": act, "item": artifact}
