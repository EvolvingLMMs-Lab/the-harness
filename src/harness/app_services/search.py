"""Unified Global Search Service (`GET /api/search?q=...&scopes=...`).

Strictly enforces `search.self` and per-object visibility by `principal.participant_id`
across threads, messages (including legacy `sessions/chats.db`), calendar events,
moments, partners, showcase items, tasks, and browser pages/subscriptions.
"""

from __future__ import annotations

import json
from typing import Any

from ..host.auth import PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit

ALL_SCOPES: frozenset[str] = frozenset({
    "threads",
    "messages",
    "calendar",
    "moments",
    "partners",
    "showcase",
    "tasks",
    "browser",
})


class SearchService:
    """Permission-scoped global search across all App capabilities."""

    def __init__(
        self,
        db: PlatformDB,
        *,
        talk,
        moments,
        calendar,
        showcase,
        tasks,
        partners,
        browser=None,
    ) -> None:
        self.db = db
        self.talk = talk
        self.moments = moments
        self.calendar = calendar
        self.showcase = showcase
        self.tasks = tasks
        self.partners = partners
        self.browser = browser

    def _list_all_threads(self, principal: Principal) -> list[dict[str, Any]]:
        threads: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(50):
            listed = self.talk.list_threads(principal, include_hidden=True, cursor=cursor, limit=200)
            batch = listed.get("items") or []
            threads.extend(batch)
            if not listed.get("has_more") or not listed.get("next_cursor"):
                break
            cursor = str(listed["next_cursor"])
        return threads

    def _search_moments(self, principal: Principal, low: str, lim: int) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM moments WHERE deleted_at IS NULL ORDER BY created_at DESC, moment_id DESC"
            ).fetchall()
            comment_rows = conn.execute(
                "SELECT moment_id, text FROM moment_comments WHERE deleted_at IS NULL"
            ).fetchall()
            comments_by_moment: dict[str, list[str]] = {}
            for crow in comment_rows:
                comments_by_moment.setdefault(str(crow["moment_id"]), []).append(str(crow["text"] or ""))
            for row in rows:
                mid = str(row["moment_id"])
                text = str(row["text"] or "")
                author_id = str(row["author_id"] or "")
                hit = (
                    low in text.casefold()
                    or low in author_id.casefold()
                    or any(low in ct.casefold() for ct in comments_by_moment.get(mid, ()))
                )
                if hit:
                    matched.append(self.moments._format_moment(conn, row, principal.participant_id))
                    if len(matched) >= lim:
                        break
        return matched

    def _search_showcase(self, low: str, lim: int) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM showcase_items WHERE deleted_at IS NULL ORDER BY updated_at DESC, item_id DESC"
            ).fetchall()
            comment_rows = conn.execute(
                "SELECT item_id, text FROM showcase_comments"
            ).fetchall()
            comments_by_item: dict[str, list[str]] = {}
            for crow in comment_rows:
                comments_by_item.setdefault(str(crow["item_id"]), []).append(str(crow["text"] or ""))
            for row in rows:
                iid = str(row["item_id"])
                item_comments = comments_by_item.get(iid, ())
                hit = (
                    low in str(row["title"] or "").casefold()
                    or low in str(row["summary"] or "").casefold()
                    or low in str(row["body"] or "").casefold()
                    or low in str(row["tags_json"] or "").casefold()
                    or low in str(row["author_id"] or "").casefold()
                    or any(low in ct.casefold() for ct in item_comments)
                )
                if hit:
                    matched.append(self.showcase._format_item(row, comment_count=len(item_comments)))
                    if len(matched) >= lim:
                        break
        return matched

    def _search_tasks(self, principal: Principal, low: str, lim: int) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM app_tasks ORDER BY updated_at DESC, task_id DESC"
            ).fetchall()
        for row in rows:
            if not self.tasks._is_visible_to(principal, row):
                continue
            hit = (
                low in str(row["title"] or "").casefold()
                or low in str(row["description"] or "").casefold()
                or low in str(row["assignee_id"] or "").casefold()
                or low in str(row["creator_id"] or "").casefold()
                or low in str(row["result_json"] or "").casefold()
            )
            if hit:
                matched.append(self.tasks._format_row(row))
                if len(matched) >= lim:
                    break
        return matched

    def _search_browser(self, principal: Principal, low: str, lim: int) -> list[dict[str, Any]]:
        hits: list[dict[str, Any]] = []
        pid = principal.participant_id
        with self.db.lock() as conn:
            pages = conn.execute(
                "SELECT * FROM browser_pages WHERE owner_id = ? AND closed_at IS NULL "
                "ORDER BY fetched_at DESC, page_id DESC",
                (pid,),
            ).fetchall()
            for r in pages:
                title = str(r["title"] or "")
                body = str(r["text_body"] or "")
                url = str(r["final_url"] or r["url"] or "")
                if low in title.casefold() or low in body.casefold() or low in url.casefold():
                    hits.append({
                        "kind": "page",
                        "id": str(r["page_id"]),
                        "page_id": str(r["page_id"]),
                        "owner_id": str(r["owner_id"]),
                        "title": title or url,
                        "url": url,
                        "snippet": body[:240],
                        "updated_at": float(r["fetched_at"]),
                    })
                    if len(hits) >= lim:
                        return hits

            subs = conn.execute(
                "SELECT * FROM browser_subscriptions WHERE owner_id = ? OR owner_id = 'commons' "
                "ORDER BY updated_at DESC, sub_id DESC",
                (pid,),
            ).fetchall()
            for s in subs:
                stitle = str(s["title"] or "")
                surl = str(s["url"] or "")
                raw_items = s["items_json"] or "[]"
                try:
                    items = json.loads(raw_items)
                except ValueError:
                    items = []
                matched_item = None
                if isinstance(items, list):
                    for it in items:
                        if not isinstance(it, dict):
                            continue
                        it_t = str(it.get("title") or "")
                        it_s = str(it.get("summary") or "")
                        it_u = str(it.get("url") or it.get("link") or "")
                        if low in it_t.casefold() or low in it_s.casefold() or low in it_u.casefold():
                            matched_item = it
                            break
                if matched_item is not None or low in stitle.casefold() or low in surl.casefold():
                    hits.append({
                        "kind": "subscription",
                        "id": str(s["sub_id"]),
                        "sub_id": str(s["sub_id"]),
                        "owner_id": str(s["owner_id"]),
                        "title": stitle or surl,
                        "url": surl,
                        "snippet": str((matched_item or {}).get("title") or (matched_item or {}).get("summary") or "")[:240],
                        "updated_at": float(s["updated_at"]),
                    })
                    if len(hits) >= lim:
                        break
        return hits[:lim]

    def search(
        self,
        principal: Principal,
        q: str,
        *,
        scopes: str | list[str] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        if not principal.has_permission("search.self"):
            raise PermissionDeniedError(
                "missing required permission: search.self",
                permission="search.self",
                target="search",
            )
        needle = " ".join(str(q or "").split()).strip()
        lim = clamp_limit(limit, default=20, maximum=100)
        if not scopes:
            active_scopes = set(ALL_SCOPES)
        elif isinstance(scopes, str):
            active_scopes = {s.strip().lower() for s in scopes.split(",") if s.strip()} & ALL_SCOPES
        else:
            active_scopes = {str(s).strip().lower() for s in scopes if str(s).strip()} & ALL_SCOPES

        out: dict[str, Any] = {
            "ok": True,
            "query": needle,
            "threads": [],
            "messages": [],
            "calendar": [],
            "moments": [],
            "partners": [],
            "showcase": [],
            "tasks": [],
            "browser": [],
        }
        if not needle:
            return out
        low = needle.casefold()

        # Threads & Messages (only active member threads, paginated so migrated threads are never dropped)
        if ("threads" in active_scopes or "messages" in active_scopes) and principal.has_permission("talk.use"):
            threads = self._list_all_threads(principal)
            if "threads" in active_scopes:
                for th in threads:
                    title = str(th.get("title") or "")
                    peer = str(th.get("peer_id") or "")
                    if low in title.casefold() or low in peer.casefold():
                        out["threads"].append(th)
                        if len(out["threads"]) >= lim:
                            break
            if "messages" in active_scopes:
                hits: list[dict[str, Any]] = []
                for th in threads:
                    res = self.talk.search_messages(principal, th["thread_id"], q=needle, limit=lim)
                    hits.extend(res.get("items") or [])
                hits.sort(key=lambda m: -float(m.get("created_at") or 0.0))
                out["messages"] = hits[:lim]

        # Calendar (respects calendar.self / calendar.all.read)
        if "calendar" in active_scopes and (principal.has_permission("calendar.self") or principal.has_permission("calendar.all.read")):
            cal_scope = "all" if principal.has_permission("calendar.all.read") else "self"
            cal = self.calendar.list_events(principal, scope=cal_scope, q=needle)
            out["calendar"] = (cal.get("items") or [])[:lim]

        # Moments (full table scan without 200-row pre-truncation so older migrated moments are searchable)
        if "moments" in active_scopes and principal.has_permission("moments.use"):
            out["moments"] = self._search_moments(principal, low, lim)

        # Partners (requires partner.read)
        if "partners" in active_scopes and principal.has_permission("partner.read"):
            plist = self.partners.list_partners(principal)
            matched = [
                p for p in (plist.get("items") or [])
                if low in str(p.get("display_name") or "").casefold()
                or low in str(p.get("partner_id") or "").casefold()
                or low in str(p.get("persona_summary") or "").casefold()
            ]
            out["partners"] = matched[:lim]

        # Showcase (full table scan including migrated items, tags, and comments)
        if "showcase" in active_scopes and principal.has_permission("showcase.use"):
            out["showcase"] = self._search_showcase(low, lim)

        # Tasks (full table scan with per-task visibility enforcement)
        if "tasks" in active_scopes and principal.has_permission("tasks.use"):
            out["tasks"] = self._search_tasks(principal, low, lim)

        # Browser pages & subscriptions (including migrated feeds.json)
        if "browser" in active_scopes and self.browser is not None and principal.has_permission("browser.use"):
            out["browser"] = self._search_browser(principal, low, lim)

        return out
