"""/usage in the terminal, aligned with the desktop app's redesigned Usage dashboard:
today / 7d / 30d range (t, w, m), tabbed breakdown (c chats / o models / k tasks / a all),
Top-N folding (e expand), hide-deleted toggle (d), identity switching (i), the quota's 24-hour
limit (l) and filling it up (f), and bilingual zh/en display."""

import asyncio

from .. import spending
from ..core import format as formats
from ..words import word
from . import settings as tui_settings, views

RANGES = {
    "t": ("today", "今天", "Today"),
    "w": ("week", "近 7 天", "Last 7 days"),
    "m": ("month", "近 30 天", "Last 30 days"),
}
TABS = ("by_chat", "by_model", "by_task", "all")
BAR = 24
DEFAULT_TOP = 10


def _money(value) -> str:
    value = float(value or 0)
    return f"${value:.2f}" if value >= 0.01 or value == 0 else f"${value:.4f}"


def _calls(count, lang: str = "en") -> str:
    n = int(count or 0)
    return f"{n} 次" if lang == "zh" else f"{n} call{'' if n == 1 else 's'}"


def _took(seconds, calls: int = 0, lang: str = "en") -> str:
    s = float(seconds or 0)
    if s <= 0:
        return "—" if calls > 0 else ("0 秒" if lang == "zh" else "0s")
    return formats.duration(s)


def _bar(value, top) -> str:
    filled = max(1, round(BAR * float(value) / top)) if value and top else 0
    return "█" * filled + " " * (BAR - filled)


def rows(answer: dict, label: str, *, lang: str = "en", tab: str = "all",
         hide_deleted: bool = False, limit: int = DEFAULT_TOP) -> list[str]:
    """Formatted usage lines for one answer of the usage route."""
    zh = lang == "zh"
    today = answer.get("today") or {}
    budget_ok = answer.get("budget_available") is not False and today.get("budget_available") is not False
    out = [f"{name:<{14 if zh else 16}}{value}" for name, value in spending.quota_rows(answer.get("quota") or {}, zh)]
    if budget_ok:
        out.append((f"今日花费 {_money(today.get('cost_usd'))} · 自主运行 {_money(today.get('own_usd'))}" if zh else
                    f"Today {_money(today.get('cost_usd'))} · on its own {_money(today.get('own_usd'))}"))
    out.append("")
    calls = answer.get("calls") or {}
    out.append(f"{label} · {answer.get('start')} – {answer.get('end')}" if answer.get("start") else label)
    if not answer.get("days"):
        return out + ["  " + ("这段时间暂无模型调用。" if zh else "No model calls in this stretch yet.")]
    parts = [
        (f"{int(calls.get('priced') or 0)} 计费" if zh else f"{int(calls.get('priced') or 0)} priced") if calls.get("priced") else "",
        (f"{int(calls.get('plan') or 0)} 订阅" if zh else f"{int(calls.get('plan') or 0)} plan") if calls.get("plan") else "",
        (f"{int(calls.get('unpriced') or 0)} 免费/本地" if zh else f"{int(calls.get('unpriced') or 0)} unpriced") if calls.get("unpriced") else "",
    ]
    split = " · ".join(part for part in parts if part)
    total_cost = float(answer.get("cost_usd") or 0)
    cost_head = _money(total_cost) if (budget_ok or total_cost > 0) else ("费用不可用" if zh else "Cost unavailable")
    out.append(f"  {cost_head} · {_calls(calls.get('total'), lang)}"
               + (f" ({split})" if split else "")
               + f" · {_took(answer.get('seconds'), int(calls.get('total') or 0), lang)}")
    if calls.get("plan") and float(answer.get("plan_usd") or 0) > 0:
        out.append(f"  {'订阅折算' if zh else 'plan list price'}: {_money(answer.get('plan_usd'))}")

    days = answer["days"]
    if len(days) > 1:
        top = max(float(day.get("cost_usd") or 0) for day in days) or 0
        most = max(int(day.get("calls") or 0) for day in days) or 0
        out += ["", "按天" if zh else "By day"]
        for day in days:
            day_cost = float(day.get("cost_usd") or 0)
            bar = _bar(day_cost, top) if top else _bar(day.get("calls"), most)
            day_cost_str = f"{_money(day_cost):>8}" if (budget_ok or day_cost > 0) else f"{'—':>8}"
            out.append(f"  {day['date']}  {bar} {day_cost_str}  {_calls(day.get('calls'), lang)}")

    sections = [
        ("by_chat", "按对话" if zh else "By chat", "title"),
        ("by_model", "按模型" if zh else "By model", "model"),
        ("by_task", "按任务" if zh else "By task", "title"),
    ]
    for name, title, key in sections:
        if tab != "all" and tab != name:
            continue
        found = list(answer.get(name) or ()) if name == "by_model" else spending.with_rest(answer.get(name), answer)
        if name == "by_chat" and hide_deleted:
            found = [r for r in found if r.get("there") is not False]
        if not found:
            if tab == name:
                out += ["", title, "  " + ("暂无记录" if zh else "No entries.")]
            continue
        top = max(float(row.get("cost_usd") or 0) for row in found) or 0
        most = max(int(row.get("calls") or 0) for row in found) or 0
        shown_rows = found[:limit] if limit and limit > 0 else found
        more = len(found) - len(shown_rows)
        header = f"{title} ({len(found)})"
        if name == "by_chat" and hide_deleted:
            header += " · " + ("已隐藏已删" if zh else "deleted hidden")
        out += ["", header]
        for row in shown_rows:
            label_ = str(row.get(key) or row.get("id") or row.get("chat") or "") or (word("spent on", "other", lang) if row.get("kind") == "other" else "")
            if name == "by_chat" and row.get("there") is False:
                label_ += "（已删）" if zh else " (deleted)"
            if name == "by_task" and row.get("kind") not in (None, "task", "other"):
                label_ = f"{row['kind']}: {label_}" if label_ else str(row["kind"])
            cost_val = float(row.get("cost_usd") or 0)
            basis = row.get("basis")
            if cost_val > 0:
                cost_str = f"{_money(cost_val):>8}"
            elif basis == "plan" or float(row.get("plan_usd") or 0) > 0:
                cost_str = f"{('订阅' if zh else 'plan'):>8}"
            elif basis == "local":
                cost_str = f"{('本地' if zh else 'local'):>8}"
            else:
                cost_str = f"{'—':>8}"
            bar = _bar(row.get("cost_usd"), top) if top else _bar(row.get("calls"), most)
            time_str = f"  {_took(row.get('seconds'), int(row.get('calls') or 0), lang):>8}" if name != "by_model" else ""
            out.append(f"  {formats.clip(label_, 30):<30} {bar} {cost_str}  {_calls(row.get('calls'), lang):<10}{time_str}")
        if more > 0:
            out.append("  " + (f"… 还有 {more} 项（按 e 展开全部）" if zh else f"… {more} more (press e to expand all)"))
    return out


async def usage_view(client, note, stretch: str = "today") -> None:
    key = next((k for k, (name, _, _) in RANGES.items() if name == stretch), "w")
    tab = "by_chat"
    hide_deleted = False
    limit = DEFAULT_TOP
    active_identity = getattr(client, "identity", None)
    host = getattr(client, "host", None)

    try:
        remote = await asyncio.to_thread(host.get, "/api/app/settings") if host is not None else None
        lang = tui_settings.lang_of((remote or {}).get("values") if isinstance(remote, dict) else None)
    except Exception:
        lang = tui_settings.lang_of(None)
    zh = lang == "zh"

    while True:
        name, label_zh, label_en = RANGES[key]
        label = label_zh if zh else label_en
        try:
            if host is not None and active_identity:
                answer = await asyncio.to_thread(host.get, f"/api/agent/usage?identity={active_identity}&range={name}")
            else:
                answer = await asyncio.to_thread(client.get, "usage", range=name)
        except Exception as error:  # noqa: BLE001
            await views.failed("无法读取用量" if zh else "The usage could not be read", error)
            return
        listed = rows(answer, label, lang=lang, tab=tab, hide_deleted=hide_deleted, limit=limit)
        picked = await views.browse(
            f"{'用量' if zh else 'Usage'} · {active_identity or client.identity} · {label}",
            listed, headers=range(len(listed)),
            keys=["t", "w", "m", "c", "o", "k", "a", "d", "e", "i", "l", "f"],
            hint=("t 今天 · w 7天 · m 30天 · c 对话 · o 模型 · k 任务 · d 隐藏已删 · e 展开 · i 切身份 · l 上限 · f 补满 · Esc 返回"
                  if zh else
                  "t today · w 7d · m 30d · c chats · o models · k tasks · d hide del · e expand · i identity · l limit · f fill · esc back"),
        )
        if picked is None:
            return
        cmd = picked[0]
        if cmd in RANGES:
            key = cmd
            limit = DEFAULT_TOP
        elif cmd == "c":
            tab, limit = "by_chat", DEFAULT_TOP
        elif cmd == "o":
            tab, limit = "by_model", DEFAULT_TOP
        elif cmd == "k":
            tab, limit = "by_task", DEFAULT_TOP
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
                    "选择身份" if zh else "Select identity",
                    [f"{'●' if i['id'] == active_identity else ' '} {i['id']:<18} {str(i.get('name') or i['id'])[:22]:<22} {tui_settings.identity_summary(i, 'zh' if zh else 'en')}".rstrip() for i in ids],
                )
                if idx is not None:
                    active_identity = ids[idx]["id"]
                    limit = DEFAULT_TOP
            except Exception:
                pass
        elif cmd in ("l", "f"):
            await change_quota(host, active_identity, answer.get("quota") or {}, note, fill=cmd == "f", zh=zh, client=client)


async def change_quota(host, identity, quota: dict, note, *, fill: bool = False, zh: bool = False, client=None) -> None:
    """Fill the quota of the identity's model up, or ask for its 24-hour limit and set it."""
    if fill:
        change = {"fill": True}
    else:
        limit = quota.get("limit")
        said = await views.ask(word("quota", "limit", "zh" if zh else "en") + ("（美元）" if zh else " (US$)"), "" if limit is None else f"{limit:g}",
                               hint="留空为不限 · Enter 确定 · Esc 取消" if zh else "empty: no limit · Enter set · Esc cancel")
        if said is None:
            return
        try:
            change = {"limit": spending.quota_limit(said, zh)}
        except ValueError as error:
            await views.failed("上限未修改" if zh else "The limit was not changed", error)
            return
    try:
        if host is not None and identity:
            answer = await asyncio.to_thread(host.post, "/api/agent/usage", {"identity": identity, **change})
        else:
            answer = await asyncio.to_thread(client.post, "usage", change)
    except Exception as error:  # noqa: BLE001
        await views.failed("额度未修改" if zh else "The quota was not changed", error)
        return
    note(" · ".join(f"{name} {value}" for name, value in spending.quota_rows(answer["quota"], zh)))
