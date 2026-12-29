"""/calendar: the identity's calendar in the terminal: what is planned and by whom, what was
done and how it ended, when it was paused. The way it is used follows Google Calendar's
keyboard where a terminal can: d, w and m for the day, the week and the month, t for today,
n or j for the next stretch and p or k for the one before, c to create, Enter to open an
entry (and e to edit it), Delete or x to remove it, z to undo, / to search. An entry put at a time already past is "missed": it was
never due, so it is told apart from what was done, refused or failed.

Everything goes through the host's calendar route (add, update, remove, restore), the same
entries the app's page and `harness calendar` show."""

import asyncio
import time

from ..agent_text import calendar_who
from ..core import format as formats
from ..texts import t
from ..words import word
from . import views

DAY = 86400
KINDS = ("task", "goal", "reminder", "plan")
REPEATS = ("", "daily", "weekly")
MODES = {"d": "day", "w": "week", "m": "month"}
# What each key does (texts.py "act"), the ones the foot shows first; and what else does the same.
KEYS = {"c": "create", "e": "edit", "x": "remove", "z": "undo", "n": "later", "p": "earlier", "t": "today", "d": "day", "w": "week", "m": "month", "/": "search"}
ALSO = {"a": "c", "delete": "x", "right": "n", "j": "n", "left": "p", "k": "p"}
MISSED = "◌"
# The mark of how something ended.
MARKS = {"done": "✓", "refused": "⊘", "failed": "✗", "unknown": "?", "cancelled": "–", "waiting": "●", "pending": "●"}


def midnight(seconds: float) -> float:
    now = time.localtime(seconds)
    return time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))


def span(mode: str, anchor: float) -> tuple[float, float]:
    """The stretch shown: the day of `anchor`, its week from Monday, or its month."""
    day = midnight(anchor)
    if mode == "day":
        return day, midnight(day + DAY + 7200)
    if mode == "week":
        start = midnight(day - time.localtime(day).tm_wday * DAY + 7200)
        return start, midnight(start + 7 * DAY + 7200)
    now = time.localtime(day)
    start = time.mktime((now.tm_year, now.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    return start, time.mktime((now.tm_year + (now.tm_mon == 12), now.tm_mon % 12 + 1, 1, 0, 0, 0, 0, 0, -1))


def moved(mode: str, anchor: float, step: int) -> float:
    """The anchor of the stretch `step` after (or before) the one of `anchor`."""
    start, end = span(mode, anchor)
    return end + 7200 if step > 0 else start - 7200


def iso(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(seconds))


def clock(seconds: float) -> str:
    return time.strftime("%H:%M", time.localtime(seconds))


def day_name(seconds: float, now=None) -> str:
    day = time.localtime(seconds)
    name = f"{t('calendar', 'weekdays').split()[day.tm_wday]} {day.tm_mon:02}-{day.tm_mday:02}"
    return name + (t("calendar", "today") if midnight(seconds) == midnight(time.time() if now is None else now) else "")


def stretch_name(mode: str, start: float, end: float) -> str:
    """The stretch as the title says it."""
    if mode == "month":
        day = time.localtime(start)
        return t("calendar", "month", year=day.tm_year, month=formats.month(day.tm_mon))
    return day_name(start) if mode == "day" else f"{day_name(start, end)} – {day_name(end - DAY, start)}"


def outcome_text(entry: dict) -> str:
    """How an entry ended, "" while it is only planned."""
    if entry.get("missed"):
        return word("outcome", "missed")
    ended = "pending" if entry.get("live") else entry.get("outcome")
    return word("outcome", ended) if ended else ""


def entry_row(entry: dict) -> str:
    """One entry: when, how it ended, who put or did it, what, and what else to know."""
    kind = entry.get("kind")
    if kind in ("asleep", "paused"):
        mark = "⏸" if kind == "paused" else "☾"
        tail = t("calendar", "now") if entry.get("live") else t("calendar", "until", time=clock(entry["end"]))
    elif entry.get("planned"):
        missed = entry.get("missed") or entry.get("outcome") == "missed"
        mark = MISSED if missed else "✓" if entry.get("outcome") == "done" else "·"
        tail = " · ".join(part for part in (calendar_who(entry), word("outcome", "missed") if missed else "",
                                           word("calendar", kind) if kind != "task" else "", word("calendar", entry["repeat"]) if entry.get("repeat") else "") if part)
    else:
        mark = MARKS["refused"] if entry.get("refused") else MARKS.get(entry.get("outcome") or "", "·")
        plain = not entry.get("live") and entry.get("outcome") in ("done", "refused")  # its mark says it
        tail = " · ".join(part for part in (t("calendar", "learning") if entry.get("learning") else calendar_who(entry), "" if plain else outcome_text(entry),
                                           t("calendar", "by safety") if entry.get("refused") else "", entry.get("note") or "") if part)
    when = clock(entry["start"]) + ("–" + t("calendar", "now") if entry.get("live") and kind not in ("asleep", "paused") else f"–{clock(entry['end'])}" if entry.get("has_end") or kind in ("asleep", "paused") else "")
    # One line, whatever it was given as; what is no work of its own is called by its kind.
    title = word("calendar", kind) if kind in ("asleep", "paused") else " ".join(str(entry.get("title") or "").split())
    return f"{formats.fit(when, 12)} {mark:<2} {formats.fit(title, 40)} {tail}"


def _visible_entry(entry: dict) -> bool:
    kind, who = entry.get("kind"), entry.get("who")
    return kind != "reaction" and not (who == "tree" and kind not in ("asleep", "paused"))


def rows(entries, mode: str, start: float, end: float, now=None):
    """(rows, headers, items) of a stretch: for a day or a week each day's name over its
    entries in the order of their time; for a month a row for every day with what is on it
    (items: the entry of a row, or ("day", its midnight))."""
    out, headers, items = [], [], []
    by_day = {}
    for entry in sorted((e for e in (entries or ()) if _visible_entry(e)), key=lambda entry: entry["start"]):
        by_day.setdefault(midnight(max(entry["start"], start)), []).append(entry)
    if mode == "month":
        day = start
        while day < end:
            found = by_day.get(day, [])
            running = sum(1 for e in found if e.get("live") and e.get("kind") not in ("asleep", "paused"))
            done = sum(1 for e in found if not e.get("planned") and not e.get("live") and e.get("kind") not in ("asleep", "paused") and not e.get("refused"))
            missed = sum(1 for e in found if e.get("missed") or e.get("outcome") == "missed")
            planned = sum(1 for e in found if e.get("planned")) - missed
            refused = sum(1 for e in found if e.get("refused"))
            parts = [*(t("calendar", "count", count=count, outcome=word("outcome", name)) for name, count in (("pending", running), ("done", done), ("refused", refused), ("missed", missed)) if count),
                     t("calendar", "planned", count=planned) if planned > 0 else "",
                     *(word("calendar", name) for name in ("paused", "asleep") if any(e.get("kind") == name for e in found))]
            first = next((str(e.get("title")) for e in found if e.get("planned")), "")
            out.append(f"{formats.fit(day_name(day, now), 17)} {formats.fit(' · '.join(part for part in parts if part), 36)} {formats.shorten(first, 22)}")
            items.append(("day", day))
            day = midnight(day + DAY + 7200)
        return out, headers, items
    for day in sorted(by_day):
        headers.append(len(out))
        out.append(day_name(day, now))
        items.append(None)
        for entry in by_day[day]:
            out.append(entry_row(entry))
            items.append(entry)
    return out, headers, items


def details(entry: dict) -> str:
    end = t("calendar", "now") if entry.get("live") else clock(entry["end"])
    refused = entry.get("refused") and t("calendar", "by safety")
    return "\n".join(f"{formats.fit(t('calendar field', name), 9)} {value}" for name, value in (
        ("when", f"{formats.timestamp(entry['start'])} – {end}"), ("kind", entry.get("kind") and word("calendar", entry["kind"])),
        ("who", calendar_who(entry)), ("outcome", refused or outcome_text(entry)), ("repeat", entry.get("repeat") and word("calendar", entry["repeat"])),
        ("chat", entry.get("chat")), ("place", entry.get("place")), ("note", entry.get("note")), ("id", entry.get("id"))) if value)


async def _search(client):
    """/ in the calendar: entries whose title or note has the text (the host looks a year
    each way); the entry picked, to show its day, or None."""
    text = await views.ask(t("calendar", "search"), hint=views.hint_of("search", move=False, back="cancel"))
    if not text or not text.strip():
        return None
    try:
        found = await asyncio.to_thread(client.get, "calendar", q=text.strip())
    except Exception as error:  # noqa: BLE001
        await views.failed(t("calendar", "not searched"), error)
        return None
    entries = sorted(found.get("entries") or (), key=lambda entry: entry["start"])
    listed = [f"{time.strftime('%Y-%m-%d', time.localtime(entry['start']))}  {entry_row(entry)}" for entry in entries]
    picked = await views.browse(t("calendar", "search title", text=text.strip()), listed, hint=views.hint_of("show day"), empty=t("list", "no match"))
    return entries[picked[1]] if picked and picked[1] is not None else None


async def calendar_view(client, note) -> None:
    mode, anchor, at, undo = "week", time.time(), None, []

    async def post(body):
        """A change of the calendar; what went wrong is shown, and False returned."""
        try:
            return await asyncio.to_thread(client.post, "calendar", body)
        except Exception as error:  # noqa: BLE001 - said in the view; the calendar is as it was
            await views.failed(t("calendar", "not changed"), error)
            return None

    while True:
        start, end = span(mode, anchor)
        try:
            found = await asyncio.to_thread(client.get, "calendar", **{"from": iso(start), "to": iso(end)})
            usage_resp = (await asyncio.to_thread(client.get, "usage")) or {}
            today = usage_resp.get("today") or {}
        except Exception as error:  # noqa: BLE001
            await views.failed(t("calendar", "not read"), error)
            return
        listed, headers, items = rows(found.get("entries"), mode, start, end)
        if at is None:  # today's row, where the stretch has one
            today_ = ("day", midnight(time.time()))
            at = next((index for index, item in enumerate(items) if item == today_ or isinstance(item, dict)
                       and midnight(item["start"]) == today_[1]), 0)
        budget_ok = usage_resp.get("budget_available") is not False and today.get("budget_available") is not False
        top = t("calendar", "own", usd=f"{float(today.get('own_usd') or 0):.2f}") if budget_ok else ""
        title = t("calendar", "title", mode=t("calendar", f"modes {mode}"), when=stretch_name(mode, start, end))
        picked = await views.browse(title, listed, top=top, headers=headers, current=at, hint=views.hint_of("open"),
                                    keys={key: t("act", does) for key, does in KEYS.items()}, also=ALSO)
        if picked is None:
            return
        key, index = picked
        item = items[index] if index is not None else None
        entry = item if isinstance(item, dict) else None
        at = index or 0
        if key in MODES:
            mode, at = MODES[key], None
            if isinstance(item, tuple):
                anchor = item[1] + 7200
            elif entry is not None:
                anchor = entry["start"]
        elif key == "t":
            anchor, at = time.time(), None
        elif key == "n":
            anchor, at = moved(mode, anchor, 1), 0
        elif key == "p":
            anchor, at = moved(mode, anchor, -1), 0
        elif key == "/":
            hit = await _search(client)
            if hit is not None:
                mode, anchor, at = "day", hit["start"], None
        elif key == "c":
            day = item[1] if isinstance(item, tuple) else entry["start"] if entry else max(start, time.time())
            title_ = await views.ask(t("calendar field", "title"), hint=views.hint_of("next", move=False, back="cancel"))
            if not title_:
                continue
            when = await views.ask(t("calendar", "when new"),
                                   time.strftime("%Y-%m-%dT%H:00", time.localtime(max(day, time.time()) + 3600)),
                                   hint=views.hint_of("next", move=False, back="cancel"))
            if not when:
                continue
            kind = await views.choose(t("calendar field", "kind"), [word("calendar", kind) for kind in KINDS], hint=views.hint_of("add", back="cancel"))
            if kind is None:
                continue
            answer = await post({"action": "add", "title": title_, "at": when.strip(), "kind": KINDS[kind]})
            if answer and answer.get("result"):
                undo.append(("remove", answer["result"]["id"], None))
        elif key == "enter" and isinstance(item, tuple):
            mode, anchor, at = "day", item[1] + 7200, 0
        elif entry is None:
            continue
        elif key == "enter" and not entry.get("planned"):
            await views.read(str(entry.get("title")), details(entry))
        elif key in ("enter", "e"):
            if not entry.get("planned") or str(entry.get("id", "")).startswith("log-"):
                await views.read(str(entry.get("title")), t("calendar", "no edit"))
                continue
            def said(name, value):
                return word("calendar", value or "no repeat") if name in ("kind", "repeat") else value or "—"

            fields = [("title", str(entry.get("title") or "")), ("at", iso(entry["start"])[:16]), ("until", iso(entry["end"])[:16] if entry.get("has_end") else ""),
                      ("kind", str(entry.get("kind") or "task")), ("repeat", str(entry.get("repeat") or "")), ("note", str(entry.get("note") or ""))]
            which = await views.choose(str(entry.get("title")), [f"{formats.fit(t('calendar field', name), 10)} {said(name, value)}" for name, value in fields],
                                       text=details(entry), hint=views.hint_of("change"))
            if which is None:
                continue
            name, value = fields[which]
            label = t("calendar field", name)
            if name in ("kind", "repeat"):
                options = KINDS if name == "kind" else REPEATS
                chosen = await views.choose(label, [said(name, option) for option in options])
                new = None if chosen is None else options[chosen]
            else:
                new = await views.ask(label, value)
            if new is None or new == value:
                continue
            answer = await post({"action": "update", "id": entry["id"], name: (new.strip() or None) if name in ("until", "repeat")
                                 else new.strip() if isinstance(new, str) else new})
            if answer:
                undo.append(("update", entry["id"], {name: value or None}))
        elif key == "x":
            if not entry.get("planned") or str(entry.get("id", "")).startswith("log-"):
                await views.read(str(entry.get("title")), t("calendar", "no edit"))
            elif entry.get("repeat") and not await views.confirm(word("calendar", "delete repeated", name=" ".join(str(entry.get("title") or "").split())),
                                                                 word("calendar", "not one deleted"), yes=word("calendar", "delete all"), no=t("people", "cancel")):
                continue
            elif await post({"action": "remove", "id": entry["id"]}):
                undo.append(("restore", entry["id"], None))
                note(t("calendar", "removed", title=entry.get("title")))
        elif key == "z":
            if not undo:
                await views.read(t("act", "undo"), t("calendar", "nothing undone"))
                continue
            action, identifier, fields_ = undo.pop()
            await post({"action": action, "id": identifier, **(fields_ or {})})
