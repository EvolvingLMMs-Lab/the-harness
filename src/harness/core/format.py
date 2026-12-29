"""How every frontend shows money, time and long text (ui/static/format.js: the same money and
time; `when` in ui/static/js/i18n.js): cost(0.0342) "$0.0342", duration(64.2) "64 s", clock(75)
"1:15", timestamp(epoch or ISO), when(epoch) "17:59" or "Dec 21 17:59", number(0.126) "0.13",
short(12430) "12.4k"."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
import math


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def clip(text, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def clip_lines(text, lines: int = 20, width: int = 160) -> list[str]:
    """`text`'s first `lines` lines, each at most `width` characters, and how many more."""
    rows = str(text).rstrip().splitlines()
    return [clip(row, width) for row in rows[:lines]] + ([f"… {len(rows) - lines} more lines"] if len(rows) > lines else [])


def cost(usd) -> str:
    usd = _number(usd)
    return "" if usd is None else f"${usd:.4f}" if abs(usd) < 1 else f"${usd:.2f}"


def duration(seconds, whole_until: int = 600) -> str:
    """One decimal under 10 s, whole seconds under `whole_until`, then [h:]m:ss; "" for no number."""
    seconds = _number(seconds)
    if seconds is None:
        return ""
    seconds = max(seconds, 0.0)
    if seconds < 10:  # halves up, as JavaScript's Math.round
        return f"{math.floor(seconds * 10 + 0.5) / 10:.1f} s"
    if seconds < whole_until:
        return f"{math.floor(seconds + 0.5)} s"
    hours, rest = divmod(math.floor(seconds), 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def clock(seconds) -> str:
    return duration(seconds, 60)


def timestamp(when) -> str:
    try:
        moment = datetime.fromisoformat(when) if isinstance(when, str) else datetime.fromtimestamp(_number(when))
        return (moment.astimezone() if moment.tzinfo else moment).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def when(seconds, now: float | None = None) -> str:
    """A moment as it is named everywhere: 17:59, Yesterday 17:59, Dec 21 17:59; "" for none."""
    if not _number(seconds):
        return ""
    moment, today = datetime.fromtimestamp(seconds), datetime.now() if now is None else datetime.fromtimestamp(now)
    time, days = moment.strftime("%H:%M"), (moment.date() - today.date()).days
    if not days:
        return time
    year = "" if moment.year == today.year else f", {moment.year}"
    return f"{({-1: 'Yesterday', 1: 'Tomorrow'}).get(days) or f'{MONTHS[moment.month - 1]} {moment.day}{year}'} {time}"


def number(value) -> str:
    """A number with at most two decimals, and what is none as it is."""
    if _number(value) is None:
        return "" if value is None else str(value)
    shortened = f"{Decimal(value).quantize(Decimal('0.01'), ROUND_HALF_UP):f}".rstrip("0").rstrip(".")
    return "0" if shortened == "-0" else shortened


def short(count) -> str:
    """How many of something there are, in at most four characters up to a billion: 940, 12.4k, 124k, 1.2M."""
    if count < 1000:
        return str(int(count))
    size, unit = (count / 1000, "k") if count < 999_500 else (count / 1_000_000, "M")
    return f"{number(math.floor(size * 10 + 0.5) / 10 if size < 99.95 else math.floor(size + 0.5))}{unit}"
