"""/talk: unified DM and group messaging view backed by `/api/talk/*` and `/api/me`."""

from __future__ import annotations

import asyncio
import time

from ..core import format as formats
from ..host.app_client import AppClient
from . import views

LIST_KEYS = ["n", "d", "m", "r"]
LIST_HINT = "↑↓ move · Enter open · d DM · n new group · m mark all read · r refresh · Esc back"
THREAD_KEYS = ["s", "r", "u", "x", "/", "m", "p", "g"]
THREAD_HINT = "↑↓ move · s send · r react · u recall · x delete · / search · m read · p pin · ← back"


def _clock(ts: float | None) -> str:
    if not ts:
        return ""
    return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))


def thread_label(thread: dict, my_id: str) -> str:
    ttype = str(thread.get("thread_type") or thread.get("type") or "dm")
    title = str(thread.get("title") or "").strip()
    if ttype == "group":
        return title or str(thread.get("thread_id") or "")
    if title:
        return title
    members = [str(m) for m in (thread.get("members") or []) if str(m) and str(m) != my_id]
    return members[0] if members else str(thread.get("peer_id") or thread.get("thread_id") or "")


def format_thread_row(thread: dict, my_id: str) -> str:
    ttype = str(thread.get("thread_type") or thread.get("type") or "dm")
    tag = "GRP" if ttype == "group" else "DM "
    pin = "*" if thread.get("pinned") else " "
    mute = "M" if thread.get("muted") else " "
    unread = int(thread.get("unread_count") or 0)
    badge = f"({unread})" if unread > 0 else ("(!)" if thread.get("marked_unread") else "   ")
    name = formats.clip(thread_label(thread, my_id), 24)
    last = thread.get("last_message") if isinstance(thread.get("last_message"), dict) else {}
    preview = " ".join(str(last.get("text") or thread.get("preview") or "").split())
    if last.get("recalled"):
        preview = "[recalled]"
    when = _clock(thread.get("updated_ts") or last.get("created_at"))
    return f"{pin}{mute} [{tag}] {badge:<5} {name:<24} {formats.clip(preview, 36):<36} {when}"


def format_message_row(msg: dict, my_id: str) -> str:
    sender = str(msg.get("sender_id") or "")
    who = "you" if my_id and sender == my_id else (sender or "unknown")
    when = _clock(msg.get("created_at"))
    if msg.get("recalled"):
        body = "[recalled]"
    else:
        body = " ".join(str(msg.get("text") or "").split())
        if not body and msg.get("attachments"):
            body = f"[{len(msg['attachments'])} attachment(s)]"
    reacts = msg.get("reactions") if isinstance(msg.get("reactions"), dict) else {}
    react_str = " ".join(f"{emoji}:{len(users)}" for emoji, users in reacts.items() if users)
    tail = f"  [{react_str}]" if react_str else ""
    return f"{when}  {who:<14} {formats.clip(body, 54)}{tail}"


def message_details(msg: dict, my_id: str) -> str:
    sender = str(msg.get("sender_id") or "")
    who = f"{sender} (you)" if my_id and sender == my_id else sender
    reacts = msg.get("reactions") if isinstance(msg.get("reactions"), dict) else {}
    react_line = ", ".join(f"{k} ({', '.join(v)})" for k, v in reacts.items() if v) or "—"
    lines = [
        f"id        {msg.get('msg_id') or msg.get('id') or ''}",
        f"sender    {who}",
        f"time      {_clock(msg.get('created_at'))}",
        f"kind      {msg.get('kind') or 'text'}",
        f"reactions {react_line}",
        "",
        "[recalled]" if msg.get("recalled") else str(msg.get("text") or ""),
    ]
    return "\n".join(lines)


async def _thread_view(client: AppClient, thread: dict, my_id: str, note) -> None:
    tid = str(thread.get("thread_id") or thread.get("id") or "")
    at = None
    while True:
        try:
            res = await asyncio.to_thread(client.talk_messages, tid, limit=80)
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not load messages", error)
            return
        msgs = list(res.get("messages") or res.get("items") or [])
        rows = [format_message_row(m, my_id) for m in msgs]
        if at is None:
            at = max(len(rows) - 1, 0)
        title = f"Talk · {thread_label(thread, my_id)} ({tid})"
        members = ", ".join(str(m) for m in (thread.get("members") or []))
        top = f"members: {members}" if members else f"thread: {tid}"
        picked = await views.browse(
            title,
            rows,
            top=top,
            keys=THREAD_KEYS,
            current=min(at, max(len(rows) - 1, 0)),
            back=True,
            hint=THREAD_HINT,
            empty="No messages yet. Press s to send.",
        )
        if picked is None:
            return
        key, index = picked
        if key == "left":
            return
        at = index if index is not None else max(len(rows) - 1, 0)
        selected = msgs[index] if index is not None and 0 <= index < len(msgs) else None

        try:
            if key == "s":
                text = await views.ask("Send message", hint="Enter send · Esc cancel")
                if text and text.strip():
                    await asyncio.to_thread(client.talk_send, tid, text.strip())
                    at = None
            elif key == "r" and selected is not None:
                emoji = await views.ask("React with emoji", "👍", hint="Enter toggle · Esc cancel")
                if emoji and emoji.strip():
                    mid = str(selected.get("msg_id") or selected.get("id") or "")
                    await asyncio.to_thread(client.talk_msg_act, tid, "react", msg_id=mid, emoji=emoji.strip())
            elif key == "u" and selected is not None:
                mid = str(selected.get("msg_id") or selected.get("id") or "")
                await asyncio.to_thread(client.talk_msg_act, tid, "recall", msg_id=mid)
                if note:
                    note(f"recalled {mid}")
            elif key == "x" and selected is not None:
                mid = str(selected.get("msg_id") or selected.get("id") or "")
                await asyncio.to_thread(client.talk_msg_act, tid, "delete", msg_id=mid)
                if note:
                    note(f"deleted {mid}")
            elif key == "/":
                q = await views.ask("Search thread", hint="Enter search · Esc cancel")
                if q and q.strip():
                    found = await asyncio.to_thread(client.talk_search, tid, q.strip())
                    hits = list(found.get("items") or [])
                    hit_rows = [format_message_row(m, my_id) for m in hits]
                    await views.browse(
                        f"Talk · search · {q.strip()}",
                        hit_rows,
                        hint="↑↓ move · Esc back",
                        empty=f"No matches for {q.strip()!r}.",
                    )
            elif key == "m":
                await asyncio.to_thread(client.talk_read, thread_id=tid)
                if note:
                    note(f"marked {tid} read")
            elif key == "p":
                res_act = await asyncio.to_thread(client.talk_thread_act, tid, "pin")
                if isinstance(res_act.get("thread"), dict):
                    thread = res_act["thread"]
            elif key == "enter" and selected is not None:
                await views.read(f"Message · {selected.get('sender_id', '')}", message_details(selected, my_id))
        except Exception as error:  # noqa: BLE001
            await views.failed("Talk action failed", error)


async def talk_view(host, note=None, *, target: str | None = None) -> None:
    """Interactive `/talk` view over `/api/talk/*`."""
    client = AppClient(host)
    try:
        me = await asyncio.to_thread(client.me)
    except Exception as error:  # noqa: BLE001
        await views.failed("Could not load profile", error)
        return
    my_id = str((me or {}).get("participant_id") or "")

    if target and target.strip():
        want = target.strip()
        try:
            listed = await asyncio.to_thread(client.talk_threads, limit=100)
            threads = list(listed.get("threads") or listed.get("items") or [])
            hit = next(
                (
                    th
                    for th in threads
                    if th.get("thread_id") == want
                    or th.get("title") == want
                    or want in (th.get("members") or [])
                ),
                None,
            )
            if hit is None:
                dm = await asyncio.to_thread(client.talk_dm, want)
                hit = dm.get("thread") if isinstance(dm, dict) else None
            if isinstance(hit, dict):
                await _thread_view(client, hit, my_id, note)
                return
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not open thread", error)
            return

    at = 0
    while True:
        try:
            listed = await asyncio.to_thread(client.talk_threads, limit=100)
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not load Talk threads", error)
            return
        threads = list(listed.get("threads") or listed.get("items") or [])
        rows = [format_thread_row(th, my_id) for th in threads]
        top = f"participant: {my_id} · {len(threads)} thread(s)"
        picked = await views.browse(
            "Talk",
            rows,
            top=top,
            keys=LIST_KEYS,
            current=min(at, max(len(rows) - 1, 0)),
            hint=LIST_HINT,
            empty="No threads yet. Press d to open a DM or n to create a group.",
        )
        if picked is None:
            return
        key, index = picked
        at = index or 0
        try:
            if key == "r":
                continue
            if key == "m":
                await asyncio.to_thread(client.talk_read, mark_all=True)
                if note:
                    note("marked all Talk threads read")
            elif key == "d":
                peer = await views.ask("DM participant ID", hint="Enter open · Esc cancel")
                if peer and peer.strip():
                    dm = await asyncio.to_thread(client.talk_dm, peer.strip())
                    if isinstance(dm.get("thread"), dict):
                        await _thread_view(client, dm["thread"], my_id, note)
            elif key == "n":
                title = await views.ask("New group title", hint="Enter next · Esc cancel")
                if not title or not title.strip():
                    continue
                members_raw = await views.ask("Members (comma-separated participant IDs)", "", hint="Enter create · Esc cancel")
                if members_raw is None:
                    continue
                members = [m.strip() for m in members_raw.split(",") if m.strip()]
                created = await asyncio.to_thread(client.talk_create_group, title.strip(), members)
                if isinstance(created.get("thread"), dict):
                    await _thread_view(client, created["thread"], my_id, note)
            elif key == "enter" and index is not None and 0 <= index < len(threads):
                await _thread_view(client, threads[index], my_id, note)
        except Exception as error:  # noqa: BLE001
            await views.failed("Talk action failed", error)
