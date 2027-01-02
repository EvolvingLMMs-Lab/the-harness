"""/approvals: unified approval inbox view backed by `/api/approvals*` and `/api/me`."""

from __future__ import annotations

import asyncio
import secrets
import time

from ..core import format as formats
from ..host.app_client import AppClient
from ..host.client import RemoteError
from . import views

STATUSES = ("pending", "all", "approved", "denied", "expired")
KEYS = ["a", "d", "f", "r"]


def _clock(ts: float | None) -> str:
    if not ts:
        return ""
    return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))


def format_approval_row(row: dict) -> str:
    aid = str(row.get("approval_id") or row.get("id") or "")
    status = str(row.get("status") or "pending")
    requester = str(row.get("requester_id") or "")
    action = str(row.get("action") or "")
    target = f"{row.get('object_kind') or ''}:{row.get('object_id') or ''}".strip(":")
    summary = " ".join(str(row.get("scope_summary") or "").split())
    return (
        f"{aid[:16]:<16}  {status:<8}  {requester[:12]:<12}  "
        f"{action[:12]:<12}  {formats.clip(target, 18):<18}  {formats.clip(summary, 28)}"
    )


def approval_details(row: dict) -> str:
    lines = [
        f"id          {row.get('approval_id') or row.get('id') or ''}",
        f"status      {row.get('status') or ''}",
        f"requester   {row.get('requester_id') or ''}",
        f"action      {row.get('action') or ''}",
        f"target      {row.get('object_kind') or ''}:{row.get('object_id') or ''}",
        f"scope       {row.get('scope_summary') or '—'}",
        f"created     {_clock(row.get('created_at'))}",
        f"expires     {_clock(row.get('expires_at'))}",
    ]
    if row.get("decision_by"):
        lines.append(f"decided by  {row.get('decision_by')} ({row.get('decision_reason') or '—'})")
    if row.get("remember_scope"):
        lines.append(f"remember    {row.get('remember_scope')}")
    return "\n".join(lines)


async def approvals_view(host, note=None, *, status: str = "pending") -> None:
    """Interactive `/approvals` view over `/api/approvals*`."""
    client = AppClient(host)
    try:
        me = await asyncio.to_thread(client.me)
    except Exception as error:  # noqa: BLE001
        await views.failed("Could not load profile", error)
        return
    perms = set((me or {}).get("permissions") or ())
    can_decide = "approval.decide" in perms
    cur_status = str(status or "pending").strip().lower()
    if cur_status not in STATUSES:
        cur_status = "pending"
    at = 0
    idem_keys: dict[tuple[str, str], str] = {}

    while True:
        try:
            res = await asyncio.to_thread(client.approvals_list, status=cur_status, limit=100)
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not load approvals", error)
            return
        items = list(res.get("approvals") or [])
        rows = [format_approval_row(item) for item in items]
        mode_note = "can decide" if can_decide else "read-only (missing approval.decide)"
        top = f"status: {cur_status} · {len(items)} item(s) · {mode_note}"
        hint = (
            "↑↓ move · Enter details · a approve · d deny · f filter status · r refresh · Esc back"
            if can_decide
            else "↑↓ move · Enter details · f filter status · r refresh · Esc back (read-only)"
        )
        picked = await views.browse(
            "Approvals",
            rows,
            top=top,
            keys=KEYS,
            current=min(at, max(len(rows) - 1, 0)),
            hint=hint,
            empty=f"No {cur_status} approvals.",
        )
        if picked is None:
            return
        key, index = picked
        at = index or 0
        selected = items[index] if index is not None and 0 <= index < len(items) else None

        if key == "r":
            continue
        if key == "f":
            chosen = await views.choose(
                "Filter approvals by status",
                list(STATUSES),
                current=STATUSES.index(cur_status),
            )
            if chosen is not None:
                cur_status = STATUSES[chosen]
                at = 0
            continue
        if selected is None:
            continue
        if key == "enter":
            await views.read(f"Approval · {selected.get('approval_id', '')}", approval_details(selected))
            continue
        if key in ("a", "d"):
            if not can_decide:
                await views.read("Read-only", "Missing permission: approval.decide")
                continue
            aid = str(selected.get("approval_id") or selected.get("id") or "")
            decision = "approve" if key == "a" else "deny"
            reason = await views.ask(
                f"{'Approve' if decision == 'approve' else 'Deny'} {aid} (optional reason)",
                "",
                hint="Enter confirm · Esc cancel",
            )
            if reason is None:
                continue
            idem = idem_keys.setdefault((aid, decision), f"tui-{aid}-{decision}-{secrets.token_hex(6)}")
            try:
                await asyncio.to_thread(
                    client.approval_decide,
                    aid,
                    decision,
                    reason=reason.strip(),
                    idempotency_key=idem,
                )
                if note:
                    note(f"{decision}d approval {aid}")
            except RemoteError as error:
                if getattr(error, "status", None) in (409, 410):
                    await views.read("Already handled or expired", str(error))
                else:
                    await views.failed("Approval decision failed", error)
            except Exception as error:  # noqa: BLE001
                await views.failed("Approval decision failed", error)
