"""/moments: unified Moments timeline view backed by `/api/moments/*` and `/api/me`.

Per A4.2 decision, Moments contains no location input or field.
"""

from __future__ import annotations

import asyncio
import time

from ..core import format as formats
from ..host.app_client import AppClient
from . import views

KEYS = ["n", "l", "c", "x", "f", "m", "r"]
HINT = "↑↓ move · Enter open · n publish · l like · c comment · x delete · f filter author · m mark read · r refresh · Esc back"


def _clock(ts: float | None) -> str:
    if not ts:
        return ""
    return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))


def format_moment_row(moment: dict, my_id: str, *, unread: bool = False) -> str:
    author = str(moment.get("author_id") or "")
    who = "you" if my_id and author == my_id else author
    mark = "•" if unread else " "
    liked = "♥" if moment.get("liked_by_me") else "♡"
    likes = int(moment.get("like_count") or len(moment.get("likes") or ()))
    comments = len(moment.get("comments") or ())
    text = " ".join(str(moment.get("text") or "").split())
    if moment.get("image_url"):
        text = f"[img] {text}".strip()
    return f"{mark} {_clock(moment.get('created_at'))}  {who:<14} {formats.clip(text, 44):<44} {liked}{likes} · {comments}c"


def moment_details(moment: dict, my_id: str) -> str:
    author = str(moment.get("author_id") or "")
    who = f"{author} (you)" if my_id and author == my_id else author
    likes = ", ".join(str(x) for x in (moment.get("likes") or ())) or "—"
    lines = [
        f"id      {moment.get('moment_id') or moment.get('id') or ''}",
        f"author  {who}",
        f"time    {_clock(moment.get('created_at'))}",
        f"likes   {likes}",
    ]
    if moment.get("image_url"):
        lines.append(f"image   {moment['image_url']}")
    lines.extend(["", str(moment.get("text") or ""), "", "Comments:"])
    comments = list(moment.get("comments") or ())
    if not comments:
        lines.append("  (none)")
    else:
        for c in comments:
            cid = str(c.get("comment_id") or c.get("id") or "")
            cwho = str(c.get("author_id") or "")
            reply = f" ↳ {c['reply_to']}" if c.get("reply_to") else ""
            lines.append(f"  {cid}  {cwho}{reply}: {c.get('text') or ''}")
    return "\n".join(lines)


async def moments_view(host, note=None, *, author_id: str | None = None) -> None:
    """Interactive `/moments` view over `/api/moments/*`."""
    client = AppClient(host)
    try:
        me = await asyncio.to_thread(client.me)
    except Exception as error:  # noqa: BLE001
        await views.failed("Could not load profile", error)
        return
    my_id = str((me or {}).get("participant_id") or "")
    current_author = str(author_id or "").strip() or None
    at = 0

    while True:
        try:
            res = await asyncio.to_thread(client.moments_feed, author_id=current_author, limit=50)
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not load Moments", error)
            return
        items = list(res.get("moments") or res.get("items") or [])
        watermarks = res.get("read_watermark_by_author") if isinstance(res.get("read_watermark_by_author"), dict) else {}
        unread_interactions = int(res.get("unread_interaction_count") or 0)

        newest_by_author: dict[str, str] = {}
        for item in items:
            a = str(item.get("author_id") or "")
            if a and a not in newest_by_author:
                newest_by_author[a] = str(item.get("moment_id") or item.get("id") or "")

        rows = []
        for item in items:
            a = str(item.get("author_id") or "")
            mid = str(item.get("moment_id") or item.get("id") or "")
            is_unread = bool(a and a != my_id and watermarks.get(a) != newest_by_author.get(a) and mid == newest_by_author.get(a))
            rows.append(format_moment_row(item, my_id, unread=is_unread))

        scope_label = f"author: {current_author}" if current_author else "all authors"
        top = f"{scope_label} · {len(items)} post(s) · {unread_interactions} unread interaction(s)"
        picked = await views.browse(
            "Moments",
            rows,
            top=top,
            keys=KEYS,
            current=min(at, max(len(rows) - 1, 0)),
            hint=HINT,
            empty="No moments yet. Press n to publish.",
        )
        if picked is None:
            return
        key, index = picked
        at = index or 0
        selected = items[index] if index is not None and 0 <= index < len(items) else None

        try:
            if key == "r":
                continue
            if key == "n":
                text = await views.ask("New moment", hint="Enter publish · Esc cancel")
                if text and text.strip():
                    await asyncio.to_thread(client.moments_publish, text.strip())
                    at = 0
                    if note:
                        note("published moment")
            elif key == "f":
                authors = sorted({str(it.get("author_id") or "") for it in items if it.get("author_id")})
                options = ["(all authors)", *authors]
                chosen = await views.choose("Filter Moments by author", options, hint="↑↓ move · Enter select · Esc cancel")
                if chosen is not None:
                    current_author = None if chosen == 0 else options[chosen]
                    at = 0
            elif key == "m":
                if selected is not None:
                    a = str(selected.get("author_id") or "")
                    mid = str(selected.get("moment_id") or selected.get("id") or "")
                    await asyncio.to_thread(client.moments_read, author_id=a, last_moment_id=mid, interactions=True)
                else:
                    await asyncio.to_thread(client.moments_read, interactions=True)
                if note:
                    note("updated moments read watermark")
            elif selected is None:
                continue
            elif key == "l":
                mid = str(selected.get("moment_id") or selected.get("id") or "")
                await asyncio.to_thread(client.moments_like, mid)
            elif key == "c":
                mid = str(selected.get("moment_id") or selected.get("id") or "")
                text = await views.ask("Comment", hint="Enter post · Esc cancel")
                if text and text.strip():
                    await asyncio.to_thread(client.moments_comment, mid, text.strip())
            elif key == "x":
                mid = str(selected.get("moment_id") or selected.get("id") or "")
                comments = list(selected.get("comments") or ())
                if selected.get("author_id") == my_id or not comments:
                    if await views.confirm(f"Delete moment {mid}?", yes="Delete", no="Cancel"):
                        await asyncio.to_thread(client.moments_delete, mid)
                        if note:
                            note(f"deleted moment {mid}")
                else:
                    c_opts = [f"{c.get('comment_id')}  {c.get('author_id')}: {c.get('text')}" for c in comments]
                    cidx = await views.choose("Delete a comment", c_opts)
                    if cidx is not None:
                        cid = str(comments[cidx].get("comment_id") or comments[cidx].get("id") or "")
                        await asyncio.to_thread(client.moments_delete_comment, mid, cid)
                        if note:
                            note(f"deleted comment {cid}")
            elif key == "enter":
                await views.read(f"Moment · {selected.get('author_id', '')}", moment_details(selected, my_id))
        except Exception as error:  # noqa: BLE001
            await views.failed("Moments action failed", error)
