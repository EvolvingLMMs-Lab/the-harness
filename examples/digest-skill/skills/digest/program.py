"""Stdlib-only daily digest builder for Markdown logs, JSON/JSONL logs, and RSS/Atom feeds."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET


SUPPORTED_SUFFIXES = (".md", ".markdown", ".json", ".jsonl", ".xml", ".rss", ".atom")


@dataclass(frozen=True)
class DigestItem:
    """Normalized entry extracted from a log file or feed."""

    source: str
    title: str
    timestamp: str = ""
    summary: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "title": self.title,
            "timestamp": self.timestamp,
            "summary": self.summary,
            "tags": list(self.tags),
        }


def _clean_text(value: Any, limit: int = 180) -> str:
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def parse_markdown_log(text: str, *, source: str = "log.md") -> list[DigestItem]:
    """Extract section headings and bullet/timestamped entries from a Markdown log."""
    items: list[DigestItem] = []
    current_section = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading = re.match(r"^#{1,6}\s+(.+)$", line)
        if heading:
            current_section = _clean_text(heading.group(1), limit=100)
            continue
        bullet = re.match(r"^[-*+]\s+(?:\[(?P<ts>[^\]]+)\]\s+)?(?P<body>.+)$", line)
        if bullet:
            ts = _clean_text(bullet.group("ts") or "", limit=40)
            body = _clean_text(bullet.group("body"), limit=180)
            tags = (current_section,) if current_section else ()
            items.append(DigestItem(source=source, title=body, timestamp=ts, tags=tags))
            continue
        dated = re.match(r"^(?P<ts>\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?)[:\s-]+(?P<body>.+)$", line)
        if dated:
            items.append(
                DigestItem(
                    source=source,
                    title=_clean_text(dated.group("body"), limit=180),
                    timestamp=dated.group("ts"),
                    tags=(current_section,) if current_section else (),
                )
            )
    return items


def _record_to_item(record: dict[str, Any], *, source: str) -> DigestItem | None:
    title = _clean_text(
        record.get("title")
        or record.get("message")
        or record.get("event")
        or record.get("name")
        or record.get("summary")
        or "",
        limit=140,
    )
    if not title:
        return None
    timestamp = _clean_text(
        record.get("timestamp") or record.get("ts") or record.get("date") or record.get("created_at") or "",
        limit=40,
    )
    summary_raw = record.get("summary") or record.get("detail") or record.get("body") or ""
    summary = _clean_text(summary_raw, limit=180)
    if summary == title:
        summary = ""
    raw_tags = record.get("tags")
    tags: list[str] = []
    if isinstance(raw_tags, list):
        tags.extend(_clean_text(t, limit=40) for t in raw_tags if str(t).strip())
    elif isinstance(raw_tags, str) and raw_tags.strip():
        tags.append(_clean_text(raw_tags, limit=40))
    level = record.get("level")
    if isinstance(level, str) and level.strip():
        tags.append(level.strip().lower())
    return DigestItem(source=source, title=title, timestamp=timestamp, summary=summary, tags=tuple(dict.fromkeys(tags)))


def parse_json_log(text: str, *, source: str = "events.json") -> list[DigestItem]:
    """Parse a JSON array, {items|entries|events} object, or JSONL stream into DigestItems."""
    stripped = text.strip()
    if not stripped:
        return []
    records: list[dict[str, Any]] = []
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                records.append(obj)
    else:
        if isinstance(parsed, list):
            records = [item for item in parsed if isinstance(item, dict)]
        elif isinstance(parsed, dict):
            for key in ("items", "entries", "events", "records"):
                nested = parsed.get(key)
                if isinstance(nested, list):
                    records = [item for item in nested if isinstance(item, dict)]
                    break
            else:
                records = [parsed]
    items: list[DigestItem] = []
    for record in records:
        item = _record_to_item(record, source=source)
        if item is not None:
            items.append(item)
    return items


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(element: ET.Element, *names: str) -> str:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_tag(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
            href = child.attrib.get("href")
            if href:
                return href.strip()
    return ""


def parse_rss_items(text: str, *, source: str = "feed.xml") -> list[DigestItem]:
    """Parse RSS 2.0 (<item>) or Atom (<entry>) XML text into DigestItems."""
    stripped = text.strip()
    if not stripped:
        return []
    try:
        root = ET.fromstring(stripped)
    except ET.ParseError:
        return []
    items: list[DigestItem] = []
    for elem in root.iter():
        tag = _local_tag(elem.tag)
        if tag not in ("item", "entry"):
            continue
        title = _clean_text(_child_text(elem, "title"), limit=140)
        if not title:
            continue
        timestamp = _clean_text(_child_text(elem, "pubDate", "published", "updated", "date"), limit=40)
        link = _clean_text(_child_text(elem, "link"), limit=160)
        desc = _clean_text(_child_text(elem, "description", "summary", "content"), limit=160)
        summary = f"{desc} ({link})".strip() if desc and link else (desc or link)
        items.append(DigestItem(source=source, title=title, timestamp=timestamp, summary=summary))
    return items


def _expand_sources(sources: str | Path | list[str | Path] | tuple[str | Path, ...]) -> list[Path]:
    raw_list = [sources] if isinstance(sources, (str, Path)) else list(sources)
    files: list[Path] = []
    seen: set[Path] = set()
    for entry in raw_list:
        path = Path(entry)
        if path.is_file():
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                files.append(path)
        elif path.is_dir():
            for child in sorted(path.iterdir()):
                if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES:
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        files.append(child)
    return files


def collect_digest_items(
    sources: str | Path | list[str | Path] | tuple[str | Path, ...],
    *,
    max_items_per_source: int = 20,
) -> list[dict[str, Any]]:
    """Read supported Markdown, JSON/JSONL, and RSS/Atom files into normalized item dicts."""
    collected: list[dict[str, Any]] = []
    for path in _expand_sources(sources):
        text = path.read_text(encoding="utf-8", errors="replace")
        suffix = path.suffix.lower()
        name = path.name
        if suffix in (".md", ".markdown"):
            parsed = parse_markdown_log(text, source=name)
        elif suffix in (".json", ".jsonl"):
            parsed = parse_json_log(text, source=name)
        elif suffix in (".xml", ".rss", ".atom"):
            parsed = parse_rss_items(text, source=name)
        else:
            parsed = []
        for item in parsed[: max(0, max_items_per_source)]:
            collected.append(item.to_dict())
    return collected


def format_digest(
    items: list[dict[str, Any]],
    *,
    title: str = "Daily Digest",
    date_label: str | None = None,
    max_items: int = 30,
) -> str:
    """Render normalized digest items as a deterministic Markdown summary."""
    label = date_label or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    header = f"# {title} ({label})"
    selected = items[: max(0, max_items)]
    if not selected:
        return f"{header}\n\nNo items found."

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in selected:
        src = str(item.get("source") or "other")
        grouped.setdefault(src, []).append(item)

    lines = [header, "", f"Total items: {len(selected)} across {len(grouped)} source(s)."]
    for src, group in grouped.items():
        lines.extend(["", f"## {src} ({len(group)})"])
        for entry in group:
            ts = f"[{entry['timestamp']}] " if entry.get("timestamp") else ""
            tags = entry.get("tags") or []
            tag_str = f" `{'` `'.join(str(t) for t in tags)}`" if tags else ""
            lines.append(f"- {ts}{entry.get('title', '')}{tag_str}")
            if entry.get("summary"):
                lines.append(f"  - {entry['summary']}")
    return "\n".join(lines) + "\n"


def build_digest(
    sources: str | Path | list[str | Path] | tuple[str | Path, ...],
    *,
    title: str = "Daily Digest",
    date_label: str | None = None,
    max_items: int = 30,
    max_items_per_source: int = 20,
) -> str:
    """Collect items from local files/directories and format a daily Markdown digest."""
    items = collect_digest_items(sources, max_items_per_source=max_items_per_source)
    return format_digest(items, title=title, date_label=date_label, max_items=max_items)
