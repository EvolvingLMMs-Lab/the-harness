"""/usage in the terminal, aligned with the desktop app's redesigned Usage dashboard:
today / 7d / 30d range (t, w, m), tabbed breakdown (c chats / o models / k tasks / a all),
Top-N folding (e expand), hide-deleted toggle (d), identity switching (i), the quota's 24-hour
limit (l) and filling it up (f)."""

import asyncio

from .. import spending
from ..agent_text import conversation_name
from ..core import format as formats
from ..texts import t
from ..words import word
from . import settings as tui_settings, views

RANGES = {"t": "today", "w": "week", "m": "month"}
SPLITS = {"c": "by_chat", "o": "by_model", "k": "by_task"}
OF_A_SPLIT = SPLITS | {"d": "by_chat"}  # the keys that there are only with something in it
BAR = 24
DEFAULT_TOP = 10


def _money(value) -> str:
    value = float(value or 0)
    return f"${value:.2f}" if value >= 0.01 or value == 0 else f"${value:.4f}"


def _calls(count) -> str:
    return t("usage", "call" if count == 1 else "calls", n=int(count or 0))


def _took(seconds, calls: int = 0) -> str:
    s = float(seconds or 0)
    if s <= 0:
        return "—" if calls > 0 else t("usage", "no time")
    return formats.duration(s)


def _bar(value, top) -> str:
    filled = max(1, round(BAR * float(value) / top)) if value and top else 0
    return "█" * filled + " " * (BAR - filled)


def rows(answer: dict, label: str, *, tab: str = "all",
         hide_deleted: bool = False, limit: int = DEFAULT_TOP) -> list[str]:
    """Formatted usage lines for one answer of the usage route."""
    today = answer.get("today") or {}
    budget_ok = answer.get("budget_available") is not False and today.get("budget_available") is not False
    out = [f"{formats.fit(name, 16)}{value}" for name, value in spending.quota_rows(answer.get("quota") or {})]
    if budget_ok:
        out.append(t("usage", "today", cost=_money(today.get("cost_usd")), own=_money(today.get("own_usd"))))
    out.append("")
    calls = answer.get("calls") or {}
    out.append(f"{label} · {answer.get('start')} – {answer.get('end')}" if answer.get("start") else label)
    if not answer.get("days"):
        return out + ["  " + t("answer", "empty")]
    split = " · ".join(t("usage", kind, n=int(calls[kind])) for kind in ("priced", "plan", "unpriced") if calls.get(kind))
    total_cost = float(answer.get("cost_usd") or 0)
    cost_head = _money(total_cost) if (budget_ok or total_cost > 0) else t("usage", "no cost")
    called = _calls(calls.get("total"))
    out.append(f"  {cost_head} · {t('line', 'aside', what=called, said=split) if split else called}"
               + f" · {_took(answer.get('seconds'), int(calls.get('total') or 0))}")
    if calls.get("plan") and float(answer.get("plan_usd") or 0) > 0:
        out.append(f"  {t('usage', 'list price')}: {_money(answer.get('plan_usd'))}")

    days = answer["days"]
    if len(days) > 1:
        top = max(float(day.get("cost_usd") or 0) for day in days) or 0
        most = max(int(day.get("calls") or 0) for day in days) or 0
        out += ["", t("usage", "by day")]
        for day in days:
            day_cost = float(day.get("cost_usd") or 0)
            bar = _bar(day_cost, top) if top else _bar(day.get("calls"), most)
            day_cost_str = f"{_money(day_cost):>8}" if (budget_ok or day_cost > 0) else f"{'—':>8}"
            out.append(f"  {day['date']}  {bar} {day_cost_str}  {_calls(day.get('calls'))}")

    ways = spending.splits(answer)
    if tab != "all" and tab not in ways:  # nothing is told apart in it
        tab = next(iter(ways), tab)
    sections = [
        ("by_chat", t("usage", "by chat"), "title"),
        ("by_model", t("usage", "by model"), "model"),
        ("by_task", t("usage", "by task"), "title"),
    ]
    for name, title, key in sections:
        if tab != "all" and tab != name:
            continue
        found = ways.get(name, [])
        if name == "by_chat" and hide_deleted:
            found = [r for r in found if r.get("there") is not False]
        if not found:
            if tab == name:
                out += ["", title, "  " + t("answer", "empty")]
            continue
        top = max(float(row.get("cost_usd") or 0) for row in found) or 0
        most = max(int(row.get("calls") or 0) for row in found) or 0
        shown_rows = found[:limit] if limit and limit > 0 else found
        more = len(found) - len(shown_rows)
        header = t("line", "aside", what=title, said=len(found))
        if name == "by_chat" and hide_deleted:
            header += " · " + t("usage", "hidden")
        out += ["", header]
        for row in shown_rows:
            label_ = conversation_name(row) if name == "by_chat" and row.get("kind") != "other" else str(row.get(key) or row.get("id") or "")
            if name == "by_chat" and row.get("there") is False:
                label_ += t("usage", "deleted")
            if name == "by_task" or row.get("kind") == "other":
                label_ = " · ".join(filter(None, (word("spent on", row.get("kind")), label_)))
            cost_val = float(row.get("cost_usd") or 0)
            basis = row.get("basis")
            if cost_val > 0:
                cost_str = f"{_money(cost_val):>8}"
            elif basis == "plan" or float(row.get("plan_usd") or 0) > 0:
                cost_str = formats.fit(t("usage", "on plan"), 8, right=True)
            elif basis == "local":
                cost_str = formats.fit(t("usage", "local"), 8, right=True)
            else:
                cost_str = f"{'—':>8}"
            bar = _bar(row.get("cost_usd"), top) if top else _bar(row.get("calls"), most)
            time_str = "  " + formats.fit(_took(row.get("seconds"), int(row.get("calls") or 0)), 8, right=True) if name != "by_model" else ""
            out.append(f"  {formats.fit(label_, 30)} {bar} {cost_str}  {formats.fit(_calls(row.get('calls')), 10)}{time_str}")
        if more > 0:
            out.append("  " + t("usage", "more", more=more))
    return out


async def usage_view(client, note, stretch: str = "today") -> None:
    key = next((k for k, name in RANGES.items() if name == stretch), "w")
    tab = "by_chat"
    hide_deleted = False
    limit = DEFAULT_TOP
    active_identity = getattr(client, "identity", None)
    host = getattr(client, "host", None)

    while True:
        name = RANGES[key]
        label = t("usage", f"range {name}")
        try:
            if host is not None and active_identity:
                answer = await asyncio.to_thread(host.get, f"/api/agent/usage?identity={active_identity}&range={name}")
            else:
                answer = await asyncio.to_thread(client.get, "usage", range=name)
        except Exception as error:  # noqa: BLE001
            await views.failed(t("usage", "not read"), error)
            return
        listed = rows(answer, label, tab=tab, hide_deleted=hide_deleted, limit=limit)
        picked = await views.browse(
            f"{t('usage', 'title')} · {active_identity or client.identity} · {label}",
            listed, headers=range(len(listed)),
            keys={key: t("usage key", key) for key in "twmcokilfeda" if key not in OF_A_SPLIT or OF_A_SPLIT[key] in spending.splits(answer)},
            hint=views.hint_of(move=False),
        )
        if picked is None:
            return
        cmd = picked[0]
        if cmd in RANGES:
            key = cmd
            limit = DEFAULT_TOP
        elif cmd in SPLITS:
            tab, limit = SPLITS[cmd], DEFAULT_TOP
        elif cmd == "a":
            tab, limit = "all", DEFAULT_TOP
        elif cmd == "d":
            hide_deleted = not hide_deleted
        elif cmd == "e":
            limit = 0 if limit else DEFAULT_TOP
        elif cmd == "i" and host is not None:
            try:
                raw = await asyncio.to_thread(host.get, "/api/agent/identities")
                ids = tui_settings.sort_identities(raw if isinstance(raw, list) else (raw or {}).get("identities") or [], active_identity)
                idx = await views.choose(
                    t("setting", "agents"),
                    [f"{'●' if i['id'] == active_identity else ' '} {i['id']:<18} {formats.fit(i.get('name') or i['id'], 22)} {tui_settings.identity_summary(i)}".rstrip() for i in ids],
                )
                if idx is not None:
                    active_identity = ids[idx]["id"]
                    limit = DEFAULT_TOP
            except Exception:
                pass
        elif cmd in ("l", "f"):
            await change_quota(host, active_identity, answer.get("quota") or {}, note, fill=cmd == "f", client=client)


async def change_quota(host, identity, quota: dict, note, *, fill: bool = False, client=None) -> None:
    """Fill the quota of the identity's model up, or ask for its 24-hour limit and set it."""
    if fill:
        change = {"fill": True}
    else:
        limit = quota.get("limit")
        said = await views.ask(word("quota", "limit") + t("usage", "dollars"), "" if limit is None else f"{limit:g}",
                               hint=t("usage", "limit hint"))
        if said is None:
            return
        try:
            change = {"limit": spending.quota_limit(said)}
        except ValueError as error:
            await views.failed(t("usage", "limit not changed"), error)
            return
    try:
        if host is not None and identity:
            answer = await asyncio.to_thread(host.post, "/api/agent/usage", {"identity": identity, **change})
        else:
            answer = await asyncio.to_thread(client.post, "usage", change)
    except Exception as error:  # noqa: BLE001
        await views.failed(t("usage", "quota not changed"), error)
        return
    note(" · ".join(f"{name} {value}" for name, value in spending.quota_rows(answer["quota"])))
