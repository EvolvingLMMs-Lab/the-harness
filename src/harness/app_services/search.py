"""Unified Global Search Service (`GET /api/search?q=...&scopes=...`).

Strictly enforces `search.self` and per-object visibility by `principal.participant_id`
across threads, messages (including legacy `sessions/chats.db`), calendar events,
moments, partners, showcase items, and tasks.
"""

from __future__ import annotations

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
})


class SearchService:
    """Permission-scoped global search across all App capabilities."""

    def __init__(self, db: PlatformDB, *, talk, moments, calendar, showcase, tasks, partners) -> None:
        self.db = db
        self.talk = talk
        self.moments = moments
        self.calendar = calendar
        self.showcase = showcase
        self.tasks = tasks
        self.partners = partners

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
        }
        if not needle:
            return out
        low = needle.casefold()

        # Threads & Messages (only active member threads)
        if ("threads" in active_scopes or "messages" in active_scopes) and principal.has_permission("talk.use"):
            listed = self.talk.list_threads(principal, include_hidden=True, limit=200)
            threads = listed.get("items") or []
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

        # Moments
        if "moments" in active_scopes and principal.has_permission("moments.use"):
            feed = self.moments.feed(principal, limit=200)
            matched = [
                m for m in (feed.get("items") or [])
                if low in str(m.get("text") or "").casefold()
                or low in str(m.get("location") or "").casefold()
                or low in str(m.get("author_id") or "").casefold()
            ]
            out["moments"] = matched[:lim]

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

        # Showcase
        if "showcase" in active_scopes and principal.has_permission("showcase.use"):
            slist = self.showcase.list_items(principal, limit=200)
            matched = [
                it for it in (slist.get("items") or [])
                if low in str(it.get("title") or "").casefold()
                or low in str(it.get("summary") or "").casefold()
                or low in str(it.get("body") or "").casefold()
            ]
            out["showcase"] = matched[:lim]

        # Tasks
        if "tasks" in active_scopes and principal.has_permission("tasks.use"):
            tlist = self.tasks.list_tasks(principal, limit=200)
            matched = [
                t for t in (tlist.get("items") or [])
                if low in str(t.get("title") or "").casefold()
                or low in str(t.get("description") or "").casefold()
            ]
            out["tasks"] = matched[:lim]

        return out
