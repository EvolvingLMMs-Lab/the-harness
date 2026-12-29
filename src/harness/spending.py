"""What model calls cost, and the spending accounts they are charged to.

A call's cost is what the provider reported (OpenRouter reports it); else an estimate from
the model's prices (a model entry's `prices`: US dollars per million input and output
tokens); else it has no price. A model on this computer or this network (its URL's host is
a loopback or private address, or `localhost`) costs $0 and has no price either.

An account is a folder that whoever starts the calls keeps (the agent package keeps one per
identity):

    YYYY-MM-DD.jsonl     that day's calls, one line each: time, model, cost_usd, priced,
                         basis (reported, estimated, local, plan, unpriced), source, and
                         seconds (how long the call took) where it is known; a call under
                         a plan carries plan_usd, what it would cost at list prices

A day runs from 0:00 to 0:00 local time. An account keeps what calls cost and limits none:
whether a model may execute in an agent's world is for that world's quota to say
(the agent package's world.Model), which answers a call it does not let begin with SpendingLimit.

Standard library only."""

from datetime import date as Date, timedelta
import ipaddress
import json
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit

from .core.procs import file_lock
from .texts import t
from .words import word

# The stretches a frontend asks for by name, in days up to and including today.
RANGES = {"today": 1, "week": 7, "month": 30}

# The least and the most of the dollars that the model of an agent may use in 24 hours; None is no limit.
QUOTA_DOLLARS = (1, 1000)

# path -> ((size, mtime_ns, inode), the rows parsed): Account.calls reads a day's file again
# only when it changed.
_CALLS: dict = {}
_CALLS_LOCK = threading.Lock()


class SpendingLimit(RuntimeError):
    """A model was not let execute: the quota of the agent's world is used up."""

    def __init__(self, reason="The model's quota is used up: see Settings > Usage"):
        super().__init__(reason)


def local(url) -> bool:
    """Whether a model's URL is on this computer or this network."""
    host = urlsplit(str(url or "")).hostname or ""
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def cost(chat, usage: dict) -> dict:
    """What one call of `chat` (a ChatModel, or anything with model, base_url, prices) cost:
    {cost_usd, priced, basis}. cost_usd is None when it has no price."""
    reported = usage.get("cost_usd")
    if getattr(chat, "plan", False):
        # An agent under the user's own plan: what it reports is what the call would cost at
        # list prices, not a charge.
        return {"cost_usd": 0.0, "priced": False, "basis": "plan",
                **({"plan_usd": float(reported)} if reported is not None else {})}
    if reported is not None:
        return {"cost_usd": float(reported), "priced": True, "basis": "reported"}
    prices = getattr(chat, "prices", None) or {}
    if prices:
        estimate = (int(usage.get("input_tokens") or 0) * float(prices.get("input") or 0)
                    + int(usage.get("output_tokens") or 0) * float(prices.get("output") or 0)) / 1e6
        return {"cost_usd": estimate, "priced": True, "basis": "estimated"}
    if local(getattr(chat, "base_url", None) or getattr(chat, "url", None)):
        return {"cost_usd": 0.0, "priced": False, "basis": "local"}
    return {"cost_usd": None, "priced": False, "basis": "unpriced"}


def check_prices(value) -> dict:
    """A model entry's prices as kept: {input, output} in dollars per million tokens."""
    if not isinstance(value, dict) or set(value) - {"input", "output"} or not value:
        raise ValueError("prices is {input, output}: US dollars per million tokens")
    checked = {}
    for key, number in value.items():
        if type(number) not in (int, float) or not 0 <= number < 10000:
            raise ValueError(f"prices.{key} is dollars per million tokens, 0 or more")
        checked[key] = float(number)
    return checked


def usd(dollars) -> str:
    """Dollars as a person reads them: cents, or more digits below a cent."""
    dollars = float(dollars or 0)
    return f"${dollars:.2f}" if dollars == 0 or dollars >= 0.01 else f"${dollars:.6f}".rstrip("0")


def today() -> str:
    return Date.today().isoformat()


class Account:
    """A spending account (the module's docstring)."""

    def __init__(self, directory):
        self.directory = Path(directory)

    def calls(self, day: str | None = None) -> list:
        path = self.directory / f"{day or today()}.jsonl"
        try:
            stat = path.stat()
        except OSError:
            return []
        # The file is parsed again only when it changed.
        key = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        with _CALLS_LOCK:
            kept = _CALLS.get(path)
        if kept is not None and kept[0] == key:
            return [dict(row) for row in kept[1]]
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue  # a line cut off by a crash
        with _CALLS_LOCK:
            if path not in _CALLS and len(_CALLS) >= 32:
                _CALLS.pop(next(iter(_CALLS)))
            _CALLS[path] = (key, rows)
        return [dict(row) for row in rows]

    def day(self, day: str | None = None) -> dict:
        """One day's spending: {date, cost_usd, calls, priced_calls, unpriced_calls, own_usd,
        by_source}."""
        day = day or today()
        rows = self.calls(day)
        spent = sum(float(row.get("cost_usd") or 0) for row in rows)
        unpriced = sum(1 for row in rows if not row.get("priced"))
        by_source = {}
        for row in rows:
            source = row.get("source") or {}
            key = f"{source.get('kind', 'other')}:{source.get('id', '')}"
            entry = by_source.setdefault(key, {**source, "cost_usd": 0.0, "calls": 0})
            entry["cost_usd"] += float(row.get("cost_usd") or 0)
            entry["calls"] += 1
        own = sum(float(row.get("cost_usd") or 0) for row in rows if (row.get("source") or {}).get("whose") == "own")
        return {"date": day, "cost_usd": round(spent, 6), "calls": len(rows), "priced_calls": len(rows) - unpriced,
                "unpriced_calls": unpriced, "own_usd": round(own, 6),
                "by_source": sorted(by_source.values(), key=lambda entry: -entry["cost_usd"])}

    def week(self) -> list:
        """The last seven days, today first."""
        start = Date.today()
        return [self.day((start - timedelta(days=offset)).isoformat()) for offset in range(7)]

    def span(self, name: str = "today", *, start: str | None = None, end: str | None = None) -> dict:
        """What was spent over a stretch of days: `name` today, week (the last 7 days) or
        month (the last 30), ending today; or the days `start` to `end` (YYYY-MM-DD, both
        included). {range, start, end, cost_usd, plan_usd, seconds, calls: {total, priced,
        plan, unpriced, unknown}, days, by_source, by_model}:

            calls      priced: with a price (reported or estimated); plan: under a plan the
                       user has (no charge; plan_usd is what they would cost at list
                       prices); unpriced: a model on this computer, or no price known;
                       unknown: those of the unpriced ones of which no price is known. A
                       day has them as `<kind>_calls`, and what is in by_source as
                       `unknown_calls` too
            days       one row for every day of the stretch, oldest first; empty when no
                       call was made in it
            by_source  what the calls were for, largest first: {kind, id, title, whose,
                       cost_usd, plan_usd, calls, seconds, last}
            by_model   {model, basis, cost_usd, plan_usd, calls}"""
        if start is None and end is None:
            if name not in RANGES:
                raise ValueError(f"a range is one of {', '.join(RANGES)}")
            last = Date.today()
            first = last - timedelta(days=RANGES[name] - 1)
        else:
            try:
                last = Date.fromisoformat(end) if end else Date.today()
                first = Date.fromisoformat(start) if start else last
            except ValueError:
                raise ValueError("a day is written YYYY-MM-DD") from None
            if first > last or (last - first).days > 3660:
                raise ValueError("the first day is not after the last, and a stretch is at most ten years")
            name = "days"
        total = {"cost_usd": 0.0, "plan_usd": 0.0, "seconds": 0.0}
        calls = {"total": 0, "priced": 0, "plan": 0, "unpriced": 0, "unknown": 0}
        days, sources, models = [], {}, {}
        for offset in range((last - first).days + 1):
            day = (first + timedelta(days=offset)).isoformat()
            row = {"date": day, "cost_usd": 0.0, "plan_usd": 0.0, "calls": 0, "priced_calls": 0, "plan_calls": 0,
                   "unpriced_calls": 0, "unknown_calls": 0}
            for call in self.calls(day):
                kind = "priced" if call.get("priced") else "plan" if call.get("basis") == "plan" else "unpriced"
                spent, listed = float(call.get("cost_usd") or 0), float(call.get("plan_usd") or 0)
                seconds = float(call.get("seconds") or 0)
                row["cost_usd"] += spent
                row["plan_usd"] += listed
                row["calls"] += 1
                row[f"{kind}_calls"] += 1
                calls["total"] += 1
                calls[kind] += 1
                unknown = kind == "unpriced" and call.get("basis") != "local"
                row["unknown_calls"] += unknown
                calls["unknown"] += unknown
                total["cost_usd"] += spent
                total["plan_usd"] += listed
                total["seconds"] += seconds
                source = call.get("source") or {}
                entry = sources.setdefault(f"{source.get('kind', 'other')}:{source.get('id', '')}",
                                           {"kind": source.get("kind", "other"), "id": source.get("id", ""),
                                            "title": source.get("title"), "whose": source.get("whose"),
                                            "cost_usd": 0.0, "plan_usd": 0.0, "calls": 0, "unknown_calls": 0, "seconds": 0.0, "last": 0})
                entry["cost_usd"] += spent
                entry["plan_usd"] += listed
                entry["calls"] += 1
                entry["unknown_calls"] += unknown
                entry["seconds"] += seconds
                entry["last"] = max(entry["last"], float(call.get("time") or 0))
                if source.get("title"):
                    entry["title"] = source["title"]
                model = models.setdefault((call.get("model"), call.get("basis")),
                                          {"model": call.get("model"), "basis": call.get("basis"), "cost_usd": 0.0,
                                           "plan_usd": 0.0, "calls": 0})
                model["cost_usd"] += spent
                model["plan_usd"] += listed
                model["calls"] += 1
            days.append(row)

        def rounded(rows):
            for row in rows:
                for key in ("cost_usd", "plan_usd"):
                    row[key] = round(row[key], 6)
                if "seconds" in row:
                    row["seconds"] = round(row["seconds"], 1)
            return rows

        return {"range": name, "start": first.isoformat(), "end": last.isoformat(),
                "cost_usd": round(total["cost_usd"], 6), "plan_usd": round(total["plan_usd"], 6),
                "seconds": round(total["seconds"], 1), "calls": calls,
                "days": rounded(days) if calls["total"] else [],
                "by_source": rounded(sorted(sources.values(), key=lambda row: (-row["cost_usd"], -row["calls"]))),
                "by_model": rounded(sorted(models.values(), key=lambda row: (-row["cost_usd"], -row["calls"])))}

    def charge(self, chat, usage: dict, source: dict | None = None) -> dict:
        """Keep one call that was made (its usage, as ChatReply.usage) in today's ledger."""
        priced = cost(chat, usage or {})
        row = {"time": time.time(), "model": getattr(chat, "model", None), **priced, "source": source or {},
               **({"seconds": round(float(usage["seconds"]), 2)} if (usage or {}).get("seconds") is not None else {})}
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{today()}.jsonl"
        with file_lock(self.directory / ".ledger.lock"):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row


def line(spent: dict) -> str:
    """A day's spending in a few words (a status line): "today $0.46", with the calls that
    have no price when there are any."""
    return t("status", "today", cost=usd(spent["cost_usd"])) + (t("status", "without a price", count=spent["unpriced_calls"]) if spent.get("unpriced_calls") else "")


def with_rest(rows: list, span: dict) -> list:
    """The rows of one way to split a stretch (/api/agent/usage: by_chat, by_task), with what is in none of them in a last
    one of the kind "other": every way adds up to the same. Where nothing is told apart it is no way to split it: no rows.
    The app has the same (settings_logic.js, withRest)."""
    named, calls = [row for row in rows or () if row.get("kind") != "other"], span.get("calls") or {}
    totals = {"calls": calls.get("total"), "unknown_calls": calls.get("unknown"), **{key: span.get(key) for key in ("cost_usd", "plan_usd", "seconds")}}
    rest = {key: max(0, round((total or 0) - sum(row.get(key) or 0 for row in named), 6)) for key, total in totals.items()}
    return [*named, {"kind": "other", **rest}] if named and rest["calls"] else named


def splits(span: dict) -> dict[str, list]:
    """The ways to split a stretch in which something is told apart, each with its rows."""
    ways = {"by_chat": with_rest(span.get("by_chat"), span), "by_model": list(span.get("by_model") or ()), "by_task": with_rest(span.get("by_task"), span)}
    return {name: rows for name, rows in ways.items() if rows}


def quota_rows(quota: dict) -> list[tuple[str, str]]:
    """The quota of an agent's model (the agent package's world.Model.change) as every frontend shows it: the
    name and value of its 24 hour limit, and what is left with the time when the model can execute again."""
    limit, when = quota.get("limit"), quota.get("next")
    at = "" if when is None else time.strftime(" · %H:%M", time.localtime(when))
    return [(word("quota", "limit"), word("quota", "none") if limit is None else f"${limit:g}"),
            (word("quota", "left"), f"{quota.get('left', 0)}%{at}")]


def quota_limit(text) -> float | None:
    """The 24-hour limit as it is typed: None for none (nothing, "none" or "off"), or a number of dollars. A ValueError when it is neither."""
    typed = str(text if text is not None else "").strip()
    if typed.lower() in ("", "none", "off"):
        return None
    try:
        dollars = float(typed)
    except ValueError:
        dollars = float("nan")
    least, most = QUOTA_DOLLARS
    if not least <= dollars <= most:
        raise ValueError(word("quota", "range", least=least, most=most))
    return dollars


def span_lines(span: dict) -> list[str]:
    """A stretch of spending (Account.span) as lines for the-harness usage: the total,
    the calls by kind, the days, and what it was for."""
    calls = span["calls"]
    if not calls["total"]:
        return [f"No model calls from {span['start']} to {span['end']}."]
    lines = [f"{span['start']} to {span['end']}: {usd(span['cost_usd'])} in {calls['total']} calls"
             + f" ({calls['priced']} priced" + (f", {calls['plan']} under your plan" if calls["plan"] else "")
             + (f", {calls['unpriced']} without a price" if calls["unpriced"] else "") + ")"]
    if span["plan_usd"]:
        lines.append(f"  under your plan: {calls['plan']} calls, {usd(span['plan_usd'])} at list prices (not charged)")
    if len(span["days"]) > 1:
        top = max(day["cost_usd"] for day in span["days"]) or 1.0
        for day in span["days"]:
            bar = "█" * round(20 * day["cost_usd"] / top)
            lines.append(f"  {day['date']}  {usd(day['cost_usd']):>10}  {day['calls']:>4} calls  {bar}")
    for source in span["by_source"]:
        name = source.get("title") or source.get("id") or source["kind"]
        lines.append(f"  {source['kind']:<8} {str(name)[:44]:<44} {usd(source['cost_usd']):>10}  {source['calls']} calls")
    return lines


def report(spent: dict) -> list[str]:
    """A day (Account.day) as lines for the-harness usage: what was spent, by conversation and task."""
    lines = [f"Today ({spent['date']}): {usd(spent['cost_usd'])}; {spent['priced_calls']} priced calls, "
             f"{spent['unpriced_calls']} calls without a price"]
    for source in spent["by_source"]:
        name = source.get("title") or source.get("id") or source.get("kind")
        lines.append(f"  {source.get('kind', 'other'):<6} {str(name)[:48]:<48} {usd(source['cost_usd']):>10}  "
                     f"{source['calls']} calls")
    return lines
