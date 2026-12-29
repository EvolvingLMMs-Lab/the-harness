"""How every frontend shows money, time and long text (ui/static/format.js: the same money and
time; `when` in ui/static/js/i18n.js): cost(0.0342) "$0.0342", duration(64.2) "64 s", clock(75)
"1:15", timestamp(epoch or ISO), when(epoch) "17:59" or "Dec 21 17:59", number(0.126) "0.13",
short(12430) "12.4k"; and how much room a text takes in a terminal: cells("中文") 4, shorten and fit."""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
import math
import re
import unicodedata

from ..texts import t


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def clip(text, limit: int) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def clip_lines(text, lines: int = 20, width: int = 160) -> list[str]:
    """`text`'s first `lines` lines, each at most `width` characters, and how many more."""
    rows = str(text).rstrip().splitlines()
    return [clip(row, width) for row in rows[:lines]] + ([t("lines", "more", count=len(rows) - lines)] if len(rows) > lines else [])


def cells(text) -> int:
    """How many columns of a terminal `text` takes: two for a Chinese character, none for an accent on the one before."""
    return sum(0 if unicodedata.combining(one) else 2 if unicodedata.east_asian_width(one) in "WF" else 1 for one in str(text))


def shorten(text, width: int) -> str:
    """`text` in at most `width` columns of a terminal."""
    text = str(text)
    if cells(text) <= width:
        return text
    end, room = 0, width - 1
    while (room := room - cells(text[end])) >= 0:
        end += 1
    return text[:end] + "…"


def fit(text, width: int, right: bool = False) -> str:
    """`text` in exactly `width` columns of a terminal, for a list in columns; `right`: at their end."""
    text = shorten(text, width)
    space = " " * (width - cells(text))
    return space + text if right else text + space


def wrap(text, width: int) -> list[str]:
    """`text` in lines of at most `width` columns of a terminal, broken between words and between Chinese characters."""
    rows = [""]
    for piece in re.findall(r"[\u2e80-\uffef][，。、：；！？）”]*\s*|[^\s\u2e80-\uffef]+\s*|\s+", str(text)):
        if rows[-1] and cells(rows[-1] + piece.rstrip()) > width:
            rows[-1] = rows[-1].rstrip()
            rows.append("")
        rows[-1] += piece
    return rows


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
        return t("time", "seconds", n=f"{math.floor(seconds * 10 + 0.5) / 10:.1f}")
    if seconds < whole_until:
        return t("time", "seconds", n=math.floor(seconds + 0.5))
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


def month(number: int) -> str:
    """The month as a date has it."""
    return t("time", "months").split(",")[number - 1]


def when(seconds, now: float | None = None) -> str:
    """A moment as it is named everywhere: 17:59, Yesterday 17:59, Dec 21 17:59; "" for none."""
    if not _number(seconds):
        return ""
    moment, today = datetime.fromtimestamp(seconds), datetime.now() if now is None else datetime.fromtimestamp(now)
    time, days = moment.strftime("%H:%M"), (moment.date() - today.date()).days
    if not days:
        return time
    if days in (-1, 1):
        return f"{t('time', 'yesterday' if days < 0 else 'tomorrow')} {time}"
    date = t("time", "date", month=month(moment.month), day=moment.day) if moment.year == today.year else \
        t("time", "date of another year", year=moment.year, month=month(moment.month), day=moment.day)
    return f"{date} {time}"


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
