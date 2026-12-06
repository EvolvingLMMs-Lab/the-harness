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

from .state import read, save

DEFAULT_INTERVAL_SECONDS = 900.0
MIN_INTERVAL_SECONDS = 5.0
MAX_ITEMS_PER_FEED = 40
MAX_SEEN_IDS = 300
MAX_FETCH_BYTES = 512 * 1024
FETCH_TIMEOUT_SECONDS = 12.0

_TAG_RE = re.compile(r"<[^>]+>")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")


def _strip_html(raw: str, limit: int = 400) -> str:
    text = _WS_RE.sub(" ", _TAG_RE.sub(" ", str(raw or ""))).strip()
    if len(text) > limit:
        return text[: max(1, limit - 1)].rstrip() + "…"
    return text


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
    m = _TITLE_RE.search(text)
    page_title = _strip_html(m.group(1), 120) if m else urllib.parse.urlparse(url).netloc or url
    plain = _strip_html(text, 400)
    digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()[:16]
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
                out.append({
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
                })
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
        with self._lock:
            feeds = self._data.setdefault("feeds", [])
            for existing in feeds:
                if existing.get("url") == clean_url:
                    if title:
                        existing["title"] = str(title).strip()[:120]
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
                "title": str(title or urllib.parse.urlparse(clean_url).netloc or clean_url).strip()[:120],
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
        if seed_existing:
            try:
                self._poll_one(fid, seed_only=True)
            except Exception:
                pass
        with self._lock:
            found = next((f for f in self._data["feeds"] if f["id"] == fid), row)
            return {"subscribed": self._public_feed(found)}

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
        return {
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

        deltas: list[dict[str, Any]] = []
        with self._lock:
            row = next((f for f in (self._data.get("feeds") or []) if f.get("id") == feed_id), None)
            if row is None:
                return []
            if raw_bytes.strip() or row.get("source_type") is None:
                row["source_type"] = source_type
            resolved_stype = _infer_source_type(row)
            if detected_title and (not row.get("title") or row["title"] == urllib.parse.urlparse(url).netloc or row["title"] == url):
                row["title"] = detected_title[:120]
            seen = list(row.get("seen_ids") or [])
            seen_set = set(seen)
            existing_items = list(row.get("items") or [])
            new_entries: list[dict[str, Any]] = []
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
