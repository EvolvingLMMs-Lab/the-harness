"""Zero-domain-prior World Watch / Feed subscriptions with L3 0-LLM delta detection.

Supports any public or local HTTP/HTTPS feed or webpage using standard-library Python only:
  - RSS 2.0 (`<rss><channel><item>`)
  - Atom 1.0 (`<feed><entry>`)
  - JSON Feed 1.0/1.1 (`{"items": [...]}`)
  - Arbitrary webpage / plain text (SHA-256 content delta)

Persists subscriptions and seen item fingerprints under `<identity>/feeds.json`.
Polling runs at zero LLM cost and emits `feed.new_item` deltas ONLY when genuinely new
entries or webpage updates appear.
"""
from __future__ import annotations

import hashlib
import html
from html.parser import HTMLParser
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from agent_space.space import Refused, Space

from harness_agent.memory.state import read, save

DEFAULT_INTERVAL_SECONDS = 900.0
MIN_INTERVAL_SECONDS = 5.0
MAX_ITEMS_PER_FEED = 40
MAX_SEEN_IDS = 300
MAX_FETCH_BYTES = 512 * 1024
FETCH_TIMEOUT_SECONDS = 12.0
MAX_DISCOVERY_CANDIDATES = 3

_WS_RE = re.compile(r"\s+")
_ALNUM_TOKEN_RE = re.compile(r"[a-z0-9]+")
_VOLATILE_RELATIVE_AGE_RE = re.compile(
    r"\bjust\s+now\b"
    r"|\b\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|wk|wks|week|weeks)\s+ago\b",
    re.IGNORECASE,
)
_VOLATILE_LIVE_COUNTER_RE = re.compile(
    r"\b\d[\d,.]*[kKmM]?\s+(?:online|viewing|watching|active\s+users?|views|visitors)\b",
    re.IGNORECASE,
)
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_SKIP_TAGS = frozenset({"style", "script", "noscript", "svg", "template"})
_HEAD_ALLOWED_TAGS = frozenset({
    "head", "title", "base", "link", "meta", "style", "script", "noscript", "template",
})
_CHROME_TAGS = frozenset({"nav", "header", "footer", "aside", "dialog", "form"})
_CHROME_ROLES = frozenset({
    "navigation", "banner", "contentinfo", "complementary", "dialog",
    "alertdialog", "search", "menubar", "menu", "toolbar", "status",
    "timer", "marquee",
})
_CHROME_ATTRS = (
    "id", "class", "aria-label", "data-testid",
    "data-component", "data-section", "data-nosnippet",
)
_CHROME_TOKENS = frozenset({
    "sponsor", "sponsored", "sponsors", "sponsorship",
    "ad", "ads", "advert", "advertisement", "advertising", "adslot", "bannerad",
    "promo", "promoted",
    "cookie", "cookies", "consent", "gdpr",
    "newsletter",
    "hiring", "jobboard",
})
_CHROME_TOKEN_PAIRS = frozenset({
    ("job", "board"),
    ("job", "slot"),
    ("hiring", "banner"),
    ("hiring", "slot"),
    ("cookie", "banner"),
    ("ad", "slot"),
    ("ad", "banner"),
    ("sponsor", "slot"),
    ("sponsor", "card"),
    ("sponsor", "banner"),
})
_MAIN_TAGS = frozenset({"main", "article"})
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "details",
    "dialog", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
    "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr",
    "li", "main", "nav", "ol", "p", "pre", "section", "summary", "table",
    "tbody", "td", "tfoot", "th", "thead", "title", "tr", "ul",
})
_FEED_LINK_TYPES = frozenset({
    "application/rss+xml",
    "application/atom+xml",
    "application/feed+json",
})
_HTML_FALLBACK_WARNING = (
    "No RSS, Atom, or JSON Feed was discovered at this URL; "
    "fell back to HTML webpage snapshots."
)


def _pop_tag(stack: list[str], tag: str) -> None:
    for idx in range(len(stack) - 1, -1, -1):
        if stack[idx] == tag:
            del stack[idx:]
            return


def _collapse_ws(text: str, limit: int | None = None) -> str:
    cleaned = _WS_RE.sub(" ", text).strip()
    if limit is not None and len(cleaned) > limit:
        return cleaned[: max(1, limit - 1)].rstrip() + "…"
    return cleaned


def _normalize_html_fingerprint_text(text: str) -> str:
    """Normalize volatile relative-age phrases and live counters for HTML snapshot digests."""
    if not text:
        return ""
    cleaned = _VOLATILE_RELATIVE_AGE_RE.sub(" ", text)
    cleaned = _VOLATILE_LIVE_COUNTER_RE.sub(" ", cleaned)
    return _collapse_ws(cleaned)


def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for key, val in attrs:
        if key:
            lowered = key.lower()
            if lowered not in out:
                out[lowered] = val
    return out


def _is_hidden_attrs(amap: dict[str, str | None]) -> bool:
    if not amap:
        return False
    if "hidden" in amap:
        val = amap["hidden"]
        if val is None or val.strip().lower() != "false":
            return True
    aria_hidden = amap.get("aria-hidden")
    if aria_hidden is not None and aria_hidden.strip().lower() == "true":
        return True
    if "inert" in amap:
        val = amap["inert"]
        if val is None or val.strip().lower() != "false":
            return True
    if "data-nosnippet" in amap:
        val = amap["data-nosnippet"]
        if val is None or val.strip().lower() != "false":
            return True
    return False


def _has_chrome_tokens(value: str) -> bool:
    tokens = _ALNUM_TOKEN_RE.findall(value.lower())
    if not tokens:
        return False
    if any(tok in _CHROME_TOKENS for tok in tokens):
        return True
    return len(tokens) >= 2 and any(
        (tokens[idx], tokens[idx + 1]) in _CHROME_TOKEN_PAIRS
        for idx in range(len(tokens) - 1)
    )


def _is_chrome_element(tag: str, amap: dict[str, str | None]) -> bool:
    if tag in _CHROME_TAGS:
        return True
    if not amap or tag in ("html", "body", "main"):
        return False
    role_val = amap.get("role")
    if role_val and any(tok in _CHROME_ROLES for tok in role_val.lower().split()):
        return True
    for attr in _CHROME_ATTRS:
        val = amap.get(attr)
        if val and _has_chrome_tokens(val):
            return True
    return False


class _HtmlTextStripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_stack.append(t)
            self.chunks.append(" ")
            return
        if not self._skip_stack and t in _BLOCK_TAGS:
            self.chunks.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            _pop_tag(self._skip_stack, t)
            self.chunks.append(" ")
            return
        if not self._skip_stack and t in _BLOCK_TAGS:
            self.chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip_stack:
            self.chunks.append(data)

    def handle_comment(self, data: str) -> None:
        return


class _WebpageTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self._chrome_stack: list[str] = []
        self._main_stack: list[str] = []
        self._head_depth = 0
        self._in_title = False
        self._title_done = False
        self.title_chunks: list[str] = []
        self.main_chunks: list[str] = []
        self.clean_chunks: list[str] = []
        self.fallback_chunks: list[str] = []

    def _emit_space(self) -> None:
        if self._in_title:
            self.title_chunks.append(" ")
        if self._head_depth > 0:
            return
        self.fallback_chunks.append(" ")
        if not self._chrome_stack:
            self.clean_chunks.append(" ")
            if self._main_stack:
                self.main_chunks.append(" ")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        is_void = t in _VOID_TAGS
        if self._skip_stack:
            if not is_void:
                self._skip_stack.append(t)
            return
        amap = _attr_map(attrs) if attrs else {}
        if t in _SKIP_TAGS or (t not in ("html", "head", "body", "title") and _is_hidden_attrs(amap)):
            if not is_void:
                self._skip_stack.append(t)
                self._emit_space()
            return
        if t == "head":
            self._head_depth += 1
            return
        if t == "body":
            self._head_depth = 0
            self._in_title = False
            return
        if t == "title":
            if not self._title_done:
                self._in_title = True
            return
        if self._head_depth > 0:
            if t in _HEAD_ALLOWED_TAGS:
                return
            self._head_depth = 0
            self._in_title = False
        if is_void:
            if t in _BLOCK_TAGS:
                self._emit_space()
            return
        if self._chrome_stack or _is_chrome_element(t, amap):
            self._chrome_stack.append(t)
        if self._main_stack or t in _MAIN_TAGS:
            self._main_stack.append(t)
        if t in _BLOCK_TAGS:
            self._emit_space()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        if self._skip_stack:
            _pop_tag(self._skip_stack, t)
            if not self._skip_stack:
                self._emit_space()
            return
        if t == "head":
            self._head_depth = max(0, self._head_depth - 1)
            return
        if t == "title":
            if self._in_title:
                self._in_title = False
                if "".join(self.title_chunks).strip():
                    self._title_done = True
            return
        if self._head_depth > 0:
            return
        if t in _BLOCK_TAGS:
            self._emit_space()
        if self._chrome_stack:
            _pop_tag(self._chrome_stack, t)
        if self._main_stack:
            _pop_tag(self._main_stack, t)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in _VOID_TAGS:
            self.handle_starttag(tag, attrs)
            return
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if self._skip_stack:
            return
        if self._in_title:
            self.title_chunks.append(data)
            return
        if self._head_depth > 0:
            return
        self.fallback_chunks.append(data)
        if not self._chrome_stack:
            self.clean_chunks.append(data)
            if self._main_stack:
                self.main_chunks.append(data)

    def handle_comment(self, data: str) -> None:
        return


class _AlternateFeedLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_stack: list[str] = []
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_stack.append(t)
            return
        if self._skip_stack or t != "link":
            return
        attr_map = {str(k).lower(): (v or "") for k, v in attrs if k}
        rel_tokens = {tok.lower() for tok in attr_map.get("rel", "").split() if tok}
        if "alternate" not in rel_tokens:
            return
        mime = attr_map.get("type", "").split(";", 1)[0].strip().lower()
        if mime not in _FEED_LINK_TYPES:
            return
        href = attr_map.get("href", "").strip()
        if href:
            self.hrefs.append(href)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            _pop_tag(self._skip_stack, t)

    def handle_comment(self, data: str) -> None:
        return


def _strip_html(raw: str, limit: int = 400) -> str:
    text = str(raw or "")
    if not text:
        return ""
    if "<" not in text:
        return _collapse_ws(html.unescape(text), limit)
    parser = _HtmlTextStripper()
    parser.feed(text)
    parser.close()
    return _collapse_ws("".join(parser.chunks), limit)


def discover_alternate_feeds(raw_bytes: bytes, base_url: str) -> list[str]:
    """Discover `<link rel="alternate">` RSS, Atom, or JSON Feed URLs from raw HTML."""
    if not raw_bytes:
        return []
    text = raw_bytes.decode("utf-8", errors="replace")
    parser = _AlternateFeedLinkParser()
    parser.feed(text)
    parser.close()
    clean_base = str(base_url or "").strip()
    seen: set[str] = set()
    discovered: list[str] = []
    for href in parser.hrefs:
        resolved = urllib.parse.urljoin(clean_base, href).strip()
        try:
            valid = _validate_url(resolved)
        except ValueError:
            continue
        if valid == clean_base or valid in seen:
            continue
        seen.add(valid)
        discovered.append(valid)
    return discovered


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


SOURCE_TYPES = ("rss", "atom", "json", "html")


def _infer_source_type(row: dict[str, Any]) -> str | None:
    """Resolve persisted source_type, or gracefully infer for legacy feeds.json rows."""
    raw = str(row.get("source_type") or "").strip().lower()
    if raw in SOURCE_TYPES:
        return raw
    items = row.get("items") or []
    if items and isinstance(items[0], dict):
        first_id = str(items[0].get("id") or "")
        if first_id.startswith("page-"):
            return "html"
    return None


def _normalize_row_items(row: dict[str, Any]) -> bool:
    """Ensure webpage-fallback (`html`) rows keep at most their single latest snapshot."""
    if _infer_source_type(row) != "html":
        return False
    raw_items = row.get("items")
    if not isinstance(raw_items, list) or len(raw_items) <= 1:
        return False
    dict_items = [it for it in raw_items if isinstance(it, dict)]
    if not dict_items:
        row["items"] = []
        return True
    ordered = sorted(dict_items, key=lambda it: -float(it.get("seen_at") or 0.0))
    row["items"] = [ordered[0]]
    return True


def _row_items(row: dict[str, Any]) -> list[dict[str, Any]]:
    items = row.get("items")
    if not isinstance(items, list):
        return []
    if _infer_source_type(row) == "html" and len(items) > 1:
        _normalize_row_items(row)
        items = row.get("items") or []
    return items


def parse_feed_payload_with_type(
    raw_bytes: bytes,
    url: str,
    *,
    content_type: str = "",
) -> tuple[str, list[dict[str, Any]], str]:
    """Parse RSS 2.0, Atom 1.0, JSON Feed, or arbitrary webpage text into
    `(detected_title, items, source_type)` where `source_type` is one of
    `'rss' | 'atom' | 'json' | 'html'` and each item has
    `{id, title, link, summary, published}`."""
    text = raw_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return ("", [], "html")

    # 1. JSON Feed (https://jsonfeed.org/)
    if text.startswith("{") or "json" in content_type.lower():
        try:
            doc = json.loads(text)
            if isinstance(doc, dict) and isinstance(doc.get("items"), list):
                title = str(doc.get("title") or "").strip()
                items: list[dict[str, Any]] = []
                for entry in doc["items"][:MAX_ITEMS_PER_FEED]:
                    if not isinstance(entry, dict):
                        continue
                    et = str(entry.get("title") or "").strip()
                    el = str(entry.get("url") or entry.get("external_url") or url).strip()
                    es = _strip_html(
                        entry.get("summary") or entry.get("content_text") or entry.get("content_html") or ""
                    )
                    ep = str(entry.get("date_published") or entry.get("date_modified") or "").strip()
                    eid = str(entry.get("id") or "").strip() or hashlib.sha256(
                        f"{et}|{el}|{es[:120]}".encode("utf-8")
                    ).hexdigest()[:16]
                    if et or es:
                        items.append({
                            "id": eid,
                            "title": et or es[:80],
                            "link": el,
                            "summary": es,
                            "published": ep,
                        })
                return (title, items, "json")
        except ValueError:
            pass

    # 2. RSS 2.0 / Atom 1.0 XML
    if text.startswith("<") and ("<rss" in text[:400].lower() or "<feed" in text[:400].lower() or "<?xml" in text[:120].lower()):
        try:
            root = ET.fromstring(text)
            rtag = _local_tag(root.tag)
            if rtag == "rss" or rtag == "rdf":
                channel = next((c for c in root if _local_tag(c.tag) == "channel"), root)
                feed_title = ""
                items = []
                for child in channel:
                    ctag = _local_tag(child.tag)
                    if ctag == "title" and not feed_title:
                        feed_title = _strip_html(child.text or "", 120)
                    elif ctag == "item":
                        fields: dict[str, str] = {}
                        for sub in child:
                            stag = _local_tag(sub.tag)
                            if stag not in fields and (sub.text or "").strip():
                                fields[stag] = sub.text.strip()
                        et = _strip_html(fields.get("title") or "", 200)
                        el = fields.get("link") or url
                        es = _strip_html(fields.get("description") or fields.get("encoded") or "", 400)
                        ep = fields.get("pubdate") or fields.get("date") or ""
                        eid = fields.get("guid") or hashlib.sha256(
                            f"{et}|{el}|{es[:120]}".encode("utf-8")
                        ).hexdigest()[:16]
                        if et or es:
                            items.append({
                                "id": eid,
                                "title": et or es[:80],
                                "link": el,
                                "summary": es,
                                "published": ep,
                            })
                return (feed_title, items[:MAX_ITEMS_PER_FEED], "rss")
            if rtag == "feed":
                feed_title = ""
                items = []
                for child in root:
                    ctag = _local_tag(child.tag)
                    if ctag == "title" and not feed_title:
                        feed_title = _strip_html(child.text or "", 120)
                    elif ctag == "entry":
                        et, el, es, ep, eid = "", url, "", "", ""
                        for sub in child:
                            stag = _local_tag(sub.tag)
                            if stag == "title" and not et:
                                et = _strip_html(sub.text or "", 200)
                            elif stag == "link":
                                href = sub.attrib.get("href") or (sub.text or "").strip()
                                if href:
                                    el = href
                            elif stag in ("summary", "content") and not es:
                                es = _strip_html(sub.text or "", 400)
                            elif stag in ("updated", "published") and not ep:
                                ep = (sub.text or "").strip()
                            elif stag == "id" and not eid:
                                eid = (sub.text or "").strip()
                        if not eid:
                            eid = hashlib.sha256(f"{et}|{el}|{es[:120]}".encode("utf-8")).hexdigest()[:16]
                        if et or es:
                            items.append({
                                "id": eid,
                                "title": et or es[:80],
                                "link": el,
                                "summary": es,
                                "published": ep,
                            })
                return (feed_title, items[:MAX_ITEMS_PER_FEED], "atom")
        except ET.ParseError:
            pass

    # 3. Generic webpage / plain text content-hash delta
    extractor = _WebpageTextExtractor()
    extractor.feed(text)
    extractor.close()
    raw_title = _collapse_ws("".join(extractor.title_chunks), 120)
    page_title = raw_title or urllib.parse.urlparse(url).netloc or url
    chosen_text = (
        _collapse_ws("".join(extractor.main_chunks))
        or _collapse_ws("".join(extractor.clean_chunks))
        or _collapse_ws("".join(extractor.fallback_chunks))
    )
    plain = _collapse_ws(chosen_text, 400)
    fingerprint_plain = plain
    if plain.endswith("…") and (
        _VOLATILE_RELATIVE_AGE_RE.search(plain) or _VOLATILE_LIVE_COUNTER_RE.search(plain)
    ):
        fingerprint_plain = _collapse_ws(_normalize_html_fingerprint_text(plain[:-1]), 340)
    fingerprint_text = _normalize_html_fingerprint_text(f"{page_title}\n{fingerprint_plain}") or plain
    digest = hashlib.sha256(fingerprint_text.encode("utf-8")).hexdigest()[:16]
    return (
        page_title,
        [{
            "id": f"page-{digest}",
            "title": page_title or url,
            "link": url,
            "summary": plain,
            "published": "",
        }],
        "html",
    )


def parse_feed_payload(raw_bytes: bytes, url: str, *, content_type: str = "") -> tuple[str, list[dict[str, Any]]]:
    """Parse RSS 2.0, Atom 1.0, JSON Feed, or arbitrary webpage text into
    `(detected_title, items)` where each item has `{id, title, link, summary, published}`."""
    title, items, _source_type = parse_feed_payload_with_type(raw_bytes, url, content_type=content_type)
    return (title, items)


def _validate_url(url: str) -> str:
    clean = str(url or "").strip()
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("feed URL must be an http:// or https:// address")
    return clean


class FeedWatch:
    """Persistent world watch / feed subscription store + zero-LLM delta detector."""

    def __init__(self, directory: Path, *, clock=time.time, fetcher=None, scope: str = "personal"):
        self.directory = Path(directory)
        self.path = self.directory / "feeds.json"
        self.clock = clock
        self.scope = str(scope or "personal").strip() or "personal"
        self._fetcher = fetcher or self._default_fetch
        self._lock = threading.RLock()
        self._polling = False
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        raw = read(self.path, {"feeds": []})
        if not isinstance(raw, dict) or not isinstance(raw.get("feeds"), list):
            return {"feeds": []}
        for row in raw["feeds"]:
            if isinstance(row, dict):
                _normalize_row_items(row)
        return raw

    def _save(self) -> None:
        save(self.path, self._data)

    @staticmethod
    def _default_fetch(url: str) -> tuple[bytes, str]:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "TheHarness-FeedWatch/0.1 (+https://harness.lmms-lab.com)"},
        )
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            blob = resp.read(MAX_FETCH_BYTES)
            return blob, ctype

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for f in self._data.get("feeds") or []:
                items = _row_items(f)
                entry = {
                    "id": f["id"],
                    "url": f["url"],
                    "title": f.get("title") or f["url"],
                    "source_type": _infer_source_type(f),
                    "added_by": str(f.get("added_by") or ""),
                    "scope": self.scope,
                    "interval_seconds": float(f.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS),
                    "created": f.get("created"),
                    "last_checked": f.get("last_checked"),
                    "last_error": f.get("last_error"),
                    "item_count": len(items),
                    "latest": items[0] if items else None,
                }
                discovered_from = str(f.get("discovered_from") or "").strip()
                if discovered_from:
                    entry["discovered_from"] = discovered_from
                out.append(entry)
            return out

    def subscribe(
        self,
        url: str,
        *,
        title: str = "",
        interval_seconds: float | None = None,
        seed_existing: bool = True,
        added_by: str = "",
    ) -> dict[str, Any]:
        clean_url = _validate_url(url)
        iv = max(MIN_INTERVAL_SECONDS, float(interval_seconds or DEFAULT_INTERVAL_SECONDS))
        clean_added_by = str(added_by or "").strip()[:80]
        custom_title = str(title or "").strip()[:120]
        with self._lock:
            feeds = self._data.setdefault("feeds", [])
            for existing in feeds:
                if existing.get("url") == clean_url:
                    if custom_title:
                        existing["title"] = custom_title
                    if clean_added_by and not existing.get("added_by"):
                        existing["added_by"] = clean_added_by
                    existing["interval_seconds"] = iv
                    self._save()
                    return {"subscribed": self._public_feed(existing), "already": True}
            fid = "f" + hashlib.sha256(f"{clean_url}|{time.time_ns()}".encode("utf-8")).hexdigest()[:10]
            now_ts = self.clock()
            row: dict[str, Any] = {
                "id": fid,
                "url": clean_url,
                "title": custom_title or str(urllib.parse.urlparse(clean_url).netloc or clean_url).strip()[:120],
                "source_type": None,
                "added_by": clean_added_by,
                "interval_seconds": iv,
                "created": now_ts,
                "last_checked": None,
                "last_error": None,
                "seen_ids": [],
                "items": [],
            }
            feeds.append(row)
            self._save()
        if not seed_existing:
            with self._lock:
                found = next((f for f in self._data["feeds"] if f["id"] == fid), row)
                return {"subscribed": self._public_feed(found)}

        seed_ts = self.clock()
        try:
            raw_bytes, ctype = self._fetcher(clean_url)
            detected_title, parsed_items, source_type = parse_feed_payload_with_type(
                raw_bytes,
                clean_url,
                content_type=ctype,
            )
        except Exception as exc:
            with self._lock:
                found = next((f for f in self._data.get("feeds") or [] if f.get("id") == fid), None)
                if found is not None:
                    found["last_checked"] = seed_ts
                    found["last_error"] = str(exc)[:240]
                    self._save()
                    return {"subscribed": self._public_feed(found)}
            return {"subscribed": self._public_feed(row)}

        discovered_url: str | None = None
        if source_type == "html":
            candidates = discover_alternate_feeds(raw_bytes, clean_url)[:MAX_DISCOVERY_CANDIDATES]
            for cand_url in candidates:
                try:
                    cand_bytes, cand_ctype = self._fetcher(cand_url)
                    cand_title, cand_items, cand_type = parse_feed_payload_with_type(
                        cand_bytes,
                        cand_url,
                        content_type=cand_ctype,
                    )
                except Exception:
                    continue
                if cand_type in ("rss", "atom", "json"):
                    discovered_url = cand_url
                    raw_bytes = cand_bytes
                    detected_title = cand_title
                    parsed_items = cand_items
                    source_type = cand_type
                    break

        with self._lock:
            feeds = self._data.setdefault("feeds", [])
            if discovered_url:
                existing = next(
                    (f for f in feeds if f.get("url") == discovered_url and f.get("id") != fid),
                    None,
                )
                if existing is not None:
                    self._data["feeds"] = [f for f in feeds if f.get("id") != fid]
                    if custom_title:
                        existing["title"] = custom_title
                    if clean_added_by and not existing.get("added_by"):
                        existing["added_by"] = clean_added_by
                    existing["interval_seconds"] = iv
                    self._save()
                    return {
                        "subscribed": self._public_feed(existing),
                        "already": True,
                        "discovered_from": clean_url,
                    }

            found = next((f for f in feeds if f.get("id") == fid), None)
            if found is None:
                return {"subscribed": self._public_feed(row)}
            if discovered_url:
                found["url"] = discovered_url
                found["discovered_from"] = clean_url
                if not custom_title:
                    found["title"] = (
                        detected_title
                        or urllib.parse.urlparse(discovered_url).netloc
                        or discovered_url
                    )[:120]
            self._apply_parsed_payload(
                found,
                now_ts=seed_ts,
                raw_bytes=raw_bytes,
                detected_title=detected_title,
                parsed_items=parsed_items,
                source_type=source_type,
                seed_only=True,
                preserve_title=bool(custom_title),
            )
            self._save()
            result: dict[str, Any] = {"subscribed": self._public_feed(found)}
            if discovered_url:
                result["discovered_from"] = clean_url
            elif _infer_source_type(found) == "html" and found.get("last_error") is None:
                result["warning"] = _HTML_FALLBACK_WARNING
            return result

    def unsubscribe(self, feed_id: str) -> dict[str, Any]:
        target = str(feed_id or "").strip()
        with self._lock:
            feeds = self._data.get("feeds") or []
            kept = [f for f in feeds if f.get("id") != target and f.get("url") != target]
            if len(kept) == len(feeds):
                raise ValueError(f"no feed {target!r}")
            self._data["feeds"] = kept
            self._save()
            return {"unsubscribed": target}

    def read_items(self, feed_id: str | None = None, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows: list[dict[str, Any]] = []
            for f in self._data.get("feeds") or []:
                if feed_id and f.get("id") != feed_id:
                    continue
                stype = _infer_source_type(f)
                for item in _row_items(f):
                    rows.append({
                        **item,
                        "feed_id": f["id"],
                        "feed_title": f.get("title") or f["url"],
                        "source_type": stype,
                        "scope": self.scope,
                    })
            rows.sort(key=lambda r: -float(r.get("seen_at") or 0.0))
            return rows[: max(1, int(limit or 20))]

    def _public_feed(self, f: dict[str, Any]) -> dict[str, Any]:
        items = _row_items(f)
        out: dict[str, Any] = {
            "id": f["id"],
            "url": f["url"],
            "title": f.get("title") or f["url"],
            "source_type": _infer_source_type(f),
            "added_by": str(f.get("added_by") or ""),
            "scope": self.scope,
            "interval_seconds": float(f.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS),
            "last_checked": f.get("last_checked"),
            "last_error": f.get("last_error"),
            "item_count": len(items),
        }
        discovered_from = str(f.get("discovered_from") or "").strip()
        if discovered_from:
            out["discovered_from"] = discovered_from
        return out

    def _apply_parsed_payload(
        self,
        row: dict[str, Any],
        *,
        now_ts: float,
        raw_bytes: bytes,
        detected_title: str,
        parsed_items: list[dict[str, Any]],
        source_type: str,
        seed_only: bool,
        preserve_title: bool = False,
    ) -> list[dict[str, Any]]:
        url = row["url"]
        if raw_bytes.strip() or row.get("source_type") is None:
            row["source_type"] = source_type
        resolved_stype = _infer_source_type(row)
        if not preserve_title and detected_title and (
            not row.get("title")
            or row["title"] == urllib.parse.urlparse(url).netloc
            or row["title"] == url
        ):
            row["title"] = detected_title[:120]
        seen = list(row.get("seen_ids") or [])
        seen_set = set(seen)
        existing_items = list(row.get("items") or [])
        new_entries: list[dict[str, Any]] = []
        deltas: list[dict[str, Any]] = []
        for item in parsed_items:
            iid = str(item.get("id") or "")
            if not iid or iid in seen_set:
                continue
            seen.append(iid)
            seen_set.add(iid)
            stamped = {**item, "seen_at": now_ts}
            new_entries.append(stamped)
            if not seed_only:
                deltas.append({
                    "feed_id": row["id"],
                    "feed_title": row.get("title") or url,
                    "feed_url": url,
                    "source_type": resolved_stype,
                    "scope": self.scope,
                    **stamped,
                })
        if new_entries:
            if resolved_stype == "html":
                row["items"] = new_entries[:1]
            else:
                row["items"] = (new_entries + existing_items)[:MAX_ITEMS_PER_FEED]
        elif resolved_stype == "html":
            _normalize_row_items(row)
        row["seen_ids"] = seen[-MAX_SEEN_IDS:]
        row["last_checked"] = now_ts
        row["last_error"] = None
        return deltas

    def _poll_one(self, feed_id: str, *, seed_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            row = next((f for f in (self._data.get("feeds") or []) if f.get("id") == feed_id), None)
            if row is None:
                return []
            url = row["url"]
        now_ts = self.clock()
        try:
            raw_bytes, ctype = self._fetcher(url)
            detected_title, parsed_items, source_type = parse_feed_payload_with_type(
                raw_bytes,
                url,
                content_type=ctype,
            )
        except Exception as exc:
            with self._lock:
                row = next((f for f in (self._data.get("feeds") or []) if f.get("id") == feed_id), None)
                if row is not None:
                    row["last_checked"] = now_ts
                    row["last_error"] = str(exc)[:240]
                    self._save()
            return []

        with self._lock:
            row = next((f for f in (self._data.get("feeds") or []) if f.get("id") == feed_id), None)
            if row is None:
                return []
            deltas = self._apply_parsed_payload(
                row,
                now_ts=now_ts,
                raw_bytes=raw_bytes,
                detected_title=detected_title,
                parsed_items=parsed_items,
                source_type=source_type,
                seed_only=seed_only,
            )
            self._save()
        return deltas

    def poll(self, feed_id: str | None = None, *, now: float | None = None, force: bool = True) -> list[dict[str, Any]]:
        """Check one or all due feeds and return ONLY newly discovered items (0-LLM delta)."""
        t = self.clock() if now is None else float(now)
        with self._lock:
            targets = []
            for f in self._data.get("feeds") or []:
                if feed_id and f.get("id") != feed_id:
                    continue
                last = f.get("last_checked")
                iv = float(f.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS)
                if force or last is None or (t - float(last)) >= iv:
                    targets.append(f["id"])
        deltas: list[dict[str, Any]] = []
        for fid in targets:
            deltas.extend(self._poll_one(fid, seed_only=False))
        return deltas

    def has_due(self, now: float) -> bool:
        with self._lock:
            for f in self._data.get("feeds") or []:
                last = f.get("last_checked")
                iv = float(f.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS)
                if last is None or (now - float(last)) >= iv:
                    return True
        return False


FEED_VOCABULARY: dict[str, Any] = {
    "namespaces": {
        "feed": {
            "version": "0.1.0",
            "line": "Zero-domain-prior world subscriptions (RSS/Atom/JSON Feed/web delta).",
        }
    },
    "types": {
        "feed.source": {"line": "A subscribed world feed URL."},
        "feed.item": {"line": "A newly discovered item from a subscribed feed."},
    },
    "verbs": {
        "feed.subscribe": {"line": "Subscribe to an HTTP/HTTPS feed or webpage URL.", "effect": "change", "default": {"end": "done"}, "stale": "allow"},
        "feed.unsubscribe": {"line": "Remove a feed subscription.", "effect": "change", "default": {"end": "refused"}, "stale": "allow"},
        "feed.list": {"line": "List subscribed feeds.", "effect": "read", "default": {"end": "done"}, "stale": "allow"},
        "feed.read": {"line": "Read recent items from subscribed feeds.", "effect": "read", "default": {"end": "done"}, "stale": "allow"},
        "feed.poll": {"line": "Check feeds now for new items.", "effect": "read", "default": {"end": "done"}, "stale": "allow"},
    },
    "events": {
        "feed.new_item": {"line": "A new item appeared in a subscribed feed.", "perceived": "all"},
    },
}


class FeedSpace:
    """Optional standalone ASP v0 Space wrapper around `FeedWatch`."""

    def __init__(self, watch: FeedWatch):
        self.watch = watch
        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "member": {
                            "line": "Read and manage world feed subscriptions.",
                            "verbs": list(FEED_VOCABULARY["verbs"].keys()),
                        },
                    },
                    "default_role": "member",
                    "outside": True,
                    "grace_seconds": 300,
                },
                "forms": ["text"],
            },
            vocabulary=FEED_VOCABULARY,
        )
        h = self.space.handlers
        h.observe = self._observe
        h.verbs.update({
            "feed.subscribe": self._subscribe,
            "feed.unsubscribe": self._unsubscribe,
            "feed.list": self._list,
            "feed.read": self._read,
            "feed.poll": self._poll,
        })

    def _observe(self, ctx):
        things = [{"id": f"feed:{f['id']}", "type": "feed.source", **f} for f in self.watch.list()]
        return {"structure": {"things": things}, "confirmed": time.time()}

    async def _subscribe(self, ctx):
        args = getattr(ctx, "args", None) or {}
        try:
            return self.watch.subscribe(
                str(args.get("url") or ""),
                title=str(args.get("title") or ""),
                interval_seconds=args.get("interval_seconds"),
                seed_existing=bool(args.get("seed_existing", True)),
            )
        except ValueError as exc:
            raise Refused("feed.invalid_url", str(exc)) from None

    async def _unsubscribe(self, ctx):
        args = getattr(ctx, "args", None) or {}
        obj = getattr(ctx, "object", None)
        try:
            return self.watch.unsubscribe(str(args.get("id") or obj or ""))
        except ValueError as exc:
            raise Refused("feed.unknown", str(exc)) from None

    async def _list(self, ctx):
        return {"feeds": self.watch.list()}

    async def _read(self, ctx):
        args = getattr(ctx, "args", None) or {}
        return {"items": self.watch.read_items(args.get("id"), limit=int(args.get("limit") or 20))}

    async def _poll(self, ctx):
        args = getattr(ctx, "args", None) or {}
        deltas = self.watch.poll(args.get("id"), force=True)
        return {"new_items": deltas, "count": len(deltas)}
