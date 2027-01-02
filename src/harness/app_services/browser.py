"""Capability 5: Browser & Subscriptions Service (`/api/browser/*`).

Pure Python 3.11 standard library implementation:
- SSRF-hardened default HTTP(S) fetcher (blocks non-http(s), localhost, loopback,
  private, link-local, CGNAT, and reserved IP ranges across redirects).
- Injectable `fetcher` and `search_provider` for deterministic offline testing.
- HTML title, readable text, and link extraction (never executes HTML/JS).
- RSS 2.0, Atom 1.0, JSON Feed 1.0/1.1, and webpage SHA-256 delta subscription parser.
- Persists open pages (`browser_pages`) and subscriptions (`browser_subscriptions`)
  in `platform.sqlite3` with strict per-owner isolation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

from ..host.acl import AclStore, ApprovalStore
from ..host.auth import NotFoundError, PermissionDeniedError, Principal
from .db import PlatformDB, clamp_limit, decode_cursor, encode_cursor
from .events import EventBus

MAX_URL_CHARS = 8192
MAX_FETCH_BYTES = 512 * 1024
MAX_REDIRECTS = 3
FETCH_TIMEOUT_SEC = 10.0
MAX_STORED_TEXT = 100_000
MAX_SUB_ITEMS = 50

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_THIS_NET = ipaddress.ip_network("0.0.0.0/8")
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
_BLOCK_TAGS = frozenset({"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "article", "section", "blockquote", "pre"})
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")

Fetcher = Callable[[str], Mapping[str, Any]]
SearchProvider = Callable[[str, int], list[dict[str, Any]]]
WorkspaceResolver = Callable[[str], Path | None]

WORKSPACE_PREVIEW_MIME: dict[str, str] = {
    ".html": "text/html",
    ".htm": "text/html",
    ".svg": "image/svg+xml",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".csv": "text/csv",
    ".css": "text/css",
    ".js": "application/javascript",
    ".xml": "application/xml",
}
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _require_cap(principal: Principal, perm: str, target: str) -> None:
    if not principal.has_permission(perm):
        raise PermissionDeniedError(
            f"missing required permission: {perm}",
            permission=perm,
            target=target,
        )


def _is_forbidden_ip(ip_text: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_text)
    except ValueError:
        return True
    if getattr(addr, "ipv4_mapped", None) is not None:
        addr = addr.ipv4_mapped
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return True
    if isinstance(addr, ipaddress.IPv4Address):
        if addr in _CGNAT_NET or addr in _THIS_NET:
            return True
    return False


def validate_web_url(url: Any) -> urllib.parse.SplitResult:
    """Validate syntactic http(s) URL (no file://, no credentials, no control chars)."""
    if not isinstance(url, str) or not (0 < len(url.strip()) <= MAX_URL_CHARS):
        raise ValueError("url must be a non-empty http(s) URL")
    clean = url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in clean):
        raise ValueError("url must not contain whitespace or control characters")
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme {parsed.scheme!r}; only http and https are allowed")
    if not parsed.hostname:
        raise ValueError("url must include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("url must not contain embedded credentials")
    return parsed


def _resolve_public_ip(hostname: str, port: int) -> str:
    host_low = hostname.strip().lower().rstrip(".")
    if not host_low or host_low == "localhost" or host_low.endswith(".localhost"):
        raise ValueError(f"access to local host {hostname!r} is blocked (SSRF protection)")
    try:
        literal = ipaddress.ip_address(host_low.strip("[]"))
        if _is_forbidden_ip(str(literal)):
            raise ValueError(f"access to private/loopback IP {literal} is blocked (SSRF protection)")
        return str(literal)
    except ValueError as exc:
        if "blocked (SSRF protection)" in str(exc):
            raise
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"could not resolve host {hostname!r}: {exc}") from exc
    if not infos:
        raise ValueError(f"no DNS addresses for host {hostname!r}")
    chosen: str | None = None
    for family, _stype, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0])
        if _is_forbidden_ip(ip_str):
            raise ValueError(f"host {hostname!r} resolved to blocked address {ip_str} (SSRF protection)")
        if chosen is None:
            chosen = ip_str
    if chosen is None:
        raise ValueError(f"no usable public IP for host {hostname!r}")
    return chosen


def default_ssrf_safe_fetch(url: str) -> dict[str, Any]:
    """Fetch an http(s) URL after pinning a validated public IP (with redirect SSRF checks)."""
    current_url = url.strip()
    for _hop in range(MAX_REDIRECTS + 1):
        parsed = validate_web_url(current_url)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else 80)
        pinned_ip = _resolve_public_ip(hostname, port)

        path_query = parsed.path or "/"
        if parsed.query:
            path_query = f"{path_query}?{parsed.query}"
        host_header = hostname if parsed.port is None else f"{hostname}:{port}"

        conn: http.client.HTTPConnection
        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            raw_sock = socket.create_connection((pinned_ip, port), timeout=FETCH_TIMEOUT_SEC)
            try:
                tls_sock = ctx.wrap_socket(raw_sock, server_hostname=hostname)
            except BaseException:
                raw_sock.close()
                raise
            conn = http.client.HTTPSConnection(hostname, port=port, timeout=FETCH_TIMEOUT_SEC)
            conn.sock = tls_sock
        else:
            conn = http.client.HTTPConnection(pinned_ip, port=port, timeout=FETCH_TIMEOUT_SEC)

        try:
            conn.request(
                "GET",
                path_query,
                headers={
                    "Host": host_header,
                    "User-Agent": "GhostBot-AppBrowser/2.0",
                    "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,application/atom+xml,application/json,text/plain;q=0.9",
                    "Connection": "close",
                },
            )
            resp = conn.getresponse()
            status = int(resp.status)
            if status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                resp.read(1024)
                if not loc:
                    raise ValueError(f"redirect {status} missing Location header")
                current_url = urllib.parse.urljoin(current_url, loc.strip())
                continue
            raw_body = resp.read(MAX_FETCH_BYTES + 1)
            if len(raw_body) > MAX_FETCH_BYTES:
                raw_body = raw_body[:MAX_FETCH_BYTES]
            ct = resp.getheader("Content-Type") or "text/plain"
            mime = ct.split(";", 1)[0].strip().lower() or "text/plain"
            charset = "utf-8"
            m = re.search(r"charset=([A-Za-z0-9._-]+)", ct, re.IGNORECASE)
            if m:
                charset = m.group(1)
            return {
                "url": url,
                "final_url": current_url,
                "status": status,
                "mime": mime,
                "charset": charset,
                "body": raw_body,
            }
        finally:
            try:
                conn.close()
            except Exception:
                pass
    raise ValueError("too many redirects")


class _HtmlExtractor(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_a = False
        self._cur_href: str | None = None
        self._cur_a_text: list[str] = []
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        if t in _BLOCK_TAGS:
            self.text_parts.append("\n")
        if t == "a":
            href = dict(attrs).get("href")
            if href and len(self.links) < 200:
                resolved = urllib.parse.urljoin(self.base_url, href.strip())
                if resolved.startswith(("http://", "https://")):
                    self._in_a = True
                    self._cur_href = resolved
                    self._cur_a_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if t == "title":
            self._in_title = False
        if t == "a" and self._in_a:
            label = " ".join("".join(self._cur_a_text).split())[:200]
            if self._cur_href:
                self.links.append({"href": self._cur_href, "text": label})
            self._in_a = False
            self._cur_href = None
            self._cur_a_text = []
        if t in _BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._in_a:
            self._cur_a_text.append(data)
        self.text_parts.append(data)


def extract_page_document(raw: bytes | str, mime: str, base_url: str, charset: str = "utf-8") -> dict[str, Any]:
    clean_mime = (mime or "text/plain").split(";", 1)[0].strip().lower()
    if isinstance(raw, bytes):
        text_raw = raw.decode(charset or "utf-8", errors="replace")
    else:
        text_raw = str(raw)

    if clean_mime in ("text/html", "application/xhtml+xml"):
        parser = _HtmlExtractor(base_url)
        try:
            parser.feed(text_raw)
            parser.close()
        except Exception:
            pass
        title = " ".join("".join(parser.title_parts).split())[:300]
        raw_text = "".join(parser.text_parts)
        lines = [_WS_RE.sub(" ", ln).strip() for ln in raw_text.splitlines()]
        body = _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()[:MAX_STORED_TEXT]
        return {"title": title, "text": body, "links": parser.links, "mime": clean_mime}

    body = text_raw.strip()[:MAX_STORED_TEXT]
    first_line = body.splitlines()[0][:200] if body else ""
    return {"title": first_line, "text": body, "links": [], "mime": clean_mime}


def _xml_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return " ".join("".join(elem.itertext()).split()).strip()


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_subscription_document(raw: bytes | str, mime: str, url: str, charset: str = "utf-8") -> dict[str, Any]:
    """Parse RSS 2.0, Atom 1.0, JSON Feed 1.0/1.1, or fallback to webpage SHA-256 delta."""
    blob = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
    text = blob.decode(charset or "utf-8", errors="replace")
    clean_mime = (mime or "text/plain").split(";", 1)[0].strip().lower()
    content_hash = hashlib.sha256(blob).hexdigest()

    # 1. JSON Feed 1.0/1.1
    stripped = text.lstrip()
    if clean_mime in ("application/json", "application/feed+json") or stripped.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                title = str(data.get("title") or url)[:200]
                items: list[dict[str, Any]] = []
                for it in data["items"][:MAX_SUB_ITEMS]:
                    if not isinstance(it, dict):
                        continue
                    item_url = str(it.get("url") or it.get("external_url") or url).strip()
                    item_title = str(it.get("title") or item_url)[:300]
                    item_id = str(it.get("id") or item_url or hashlib.sha256(item_title.encode("utf-8")).hexdigest()[:16])
                    summary = str(it.get("summary") or it.get("content_text") or "")[:500]
                    items.append({"id": item_id, "title": item_title, "url": item_url, "summary": summary})
                return {"kind": "json_feed", "title": title, "hash": content_hash, "items": items}
        except ValueError:
            pass

    # 2. RSS 2.0 or Atom 1.0 XML
    if clean_mime in ("application/xml", "text/xml", "application/rss+xml", "application/atom+xml") or stripped.startswith("<"):
        try:
            root = ET.fromstring(text)
            root_tag = _strip_ns(root.tag)
            if root_tag == "rss":
                channel = next((c for c in root if _strip_ns(c.tag) == "channel"), None)
                if channel is not None:
                    title = ""
                    items = []
                    for child in channel:
                        ctag = _strip_ns(child.tag)
                        if ctag == "title" and not title:
                            title = _xml_text(child)[:200]
                        elif ctag == "item" and len(items) < MAX_SUB_ITEMS:
                            it_title = ""
                            it_link = ""
                            it_guid = ""
                            it_desc = ""
                            for sub in child:
                                stag = _strip_ns(sub.tag)
                                if stag == "title":
                                    it_title = _xml_text(sub)[:300]
                                elif stag == "link":
                                    it_link = _xml_text(sub)
                                elif stag == "guid":
                                    it_guid = _xml_text(sub)
                                elif stag == "description":
                                    it_desc = _xml_text(sub)[:500]
                            item_id = it_guid or it_link or hashlib.sha256(f"{it_title}\0{it_desc}".encode("utf-8")).hexdigest()[:16]
                            items.append({"id": item_id, "title": it_title or it_link, "url": it_link or url, "summary": it_desc})
                    return {"kind": "rss", "title": title or url, "hash": content_hash, "items": items}
            if root_tag == "feed":
                title = ""
                items = []
                for child in root:
                    ctag = _strip_ns(child.tag)
                    if ctag == "title" and not title:
                        title = _xml_text(child)[:200]
                    elif ctag == "entry" and len(items) < MAX_SUB_ITEMS:
                        it_title = ""
                        it_link = ""
                        it_id = ""
                        it_summary = ""
                        for sub in child:
                            stag = _strip_ns(sub.tag)
                            if stag == "title":
                                it_title = _xml_text(sub)[:300]
                            elif stag == "id":
                                it_id = _xml_text(sub)
                            elif stag == "link":
                                href = sub.attrib.get("href")
                                if href and (not it_link or sub.attrib.get("rel", "alternate") == "alternate"):
                                    it_link = href.strip()
                            elif stag in ("summary", "content") and not it_summary:
                                it_summary = _xml_text(sub)[:500]
                        item_id = it_id or it_link or hashlib.sha256(f"{it_title}\0{it_summary}".encode("utf-8")).hexdigest()[:16]
                        items.append({"id": item_id, "title": it_title or it_link, "url": it_link or url, "summary": it_summary})
                return {"kind": "atom", "title": title or url, "hash": content_hash, "items": items}
        except ET.ParseError:
            pass

    # 3. Webpage content hash delta fallback
    doc = extract_page_document(blob, clean_mime, url, charset=charset)
    page_hash = hashlib.sha256(doc["text"].encode("utf-8")).hexdigest()
    item = {
        "id": f"hash:{page_hash[:16]}",
        "title": doc["title"] or url,
        "url": url,
        "summary": doc["text"][:300],
    }
    return {"kind": "webpage", "title": doc["title"] or url, "hash": page_hash, "items": [item]}


def _unwrap_ddg_href(raw_href: str) -> str:
    href = str(raw_href or "").strip()
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlsplit(href)
    host = (parsed.hostname or "").lower()
    if host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
        qs = urllib.parse.parse_qs(parsed.query)
        uddg = qs.get("uddg")
        if uddg and uddg[0]:
            href = urllib.parse.unquote(uddg[0]).strip()
    try:
        validate_web_url(href)
    except ValueError:
        return ""
    return href


class _DdgHtmlParser(HTMLParser):
    """Minimal stdlib parser for DuckDuckGo HTML public search results."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title_a = False
        self._in_snippet = False
        self._cur_href = ""
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []
        self.results: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        cls_tokens = set((attr_map.get("class") or "").split())
        if t == "a" and "result__a" in cls_tokens:
            href = _unwrap_ddg_href(attr_map.get("href") or "")
            if href:
                self._in_title_a = True
                self._cur_href = href
                self._cur_title = []
        elif t in ("a", "div", "span") and "result__snippet" in cls_tokens and self.results:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "a" and self._in_title_a:
            title = " ".join("".join(self._cur_title).split())[:300]
            if self._cur_href:
                self.results.append(
                    {
                        "title": title or self._cur_href,
                        "url": self._cur_href,
                        "snippet": "",
                        "source": "web",
                    }
                )
            self._in_title_a = False
            self._cur_href = ""
            self._cur_title = []
        elif self._in_snippet and t in ("a", "div", "span"):
            snippet = " ".join("".join(self._cur_snippet).split())[:300]
            if self.results and snippet and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet
            self._in_snippet = False
            self._cur_snippet = []

    def handle_data(self, data: str) -> None:
        if self._in_title_a:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


def parse_ddg_html_search_results(html_text: str, limit: int = 10) -> list[dict[str, Any]]:
    parser = _DdgHtmlParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        pass
    return parser.results[: max(0, int(limit))]


def default_public_web_search(
    query: str,
    limit: int = 10,
    *,
    fetcher: Fetcher = default_ssrf_safe_fetch,
) -> list[dict[str, Any]]:
    """Best-effort stdlib public web search strictly routed through SSRF-safe fetcher.

    Never bypasses anti-bot/CAPTCHA gates; on HTTP error, timeout, or offline state,
    gracefully returns whatever public results were retrieved (or an empty list).
    """
    q = str(query or "").strip()
    lim = max(1, min(int(limit or 10), 20))
    if not q:
        return []

    hits: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(item: dict[str, Any]) -> None:
        u = str(item.get("url") or "").strip()
        if not u or u in seen_urls or len(hits) >= lim:
            return
        try:
            validate_web_url(u)
        except ValueError:
            return
        seen_urls.add(u)
        hits.append(
            {
                "title": str(item.get("title") or u)[:300],
                "url": u,
                "snippet": str(item.get("snippet") or "")[:300],
                "source": "web",
            }
        )

    # 1. DuckDuckGo public HTML search endpoint (only used on clean HTTP 200).
    try:
        ddg_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(q)}"
        resp = fetcher(ddg_url)
        if int(resp.get("status", 200)) == 200:
            raw_body = resp.get("body", b"")
            html_text = raw_body.decode(str(resp.get("charset") or "utf-8"), errors="replace") if isinstance(raw_body, bytes) else str(raw_body)
            for item in parse_ddg_html_search_results(html_text, lim):
                _add(item)
    except Exception:
        pass

    # 2. Wikipedia MediaWiki public search API (language-matched to query).
    if len(hits) < lim:
        wiki_hosts = ["zh.wikipedia.org", "en.wikipedia.org"] if _CJK_RE.search(q) else ["en.wikipedia.org"]
        for host in wiki_hosts:
            if len(hits) >= lim:
                break
            try:
                api_url = (
                    f"https://{host}/w/api.php?action=query&list=search&utf8=1&format=json"
                    f"&srlimit={min(lim, 10)}&srsearch={urllib.parse.quote_plus(q)}"
                )
                resp = fetcher(api_url)
                if int(resp.get("status", 200)) != 200:
                    continue
                raw_body = resp.get("body", b"")
                data = json.loads(raw_body.decode("utf-8", errors="replace") if isinstance(raw_body, bytes) else str(raw_body))
                entries = ((data.get("query") or {}).get("search") or []) if isinstance(data, dict) else []
                for entry in entries:
                    if not isinstance(entry, Mapping):
                        continue
                    title = str(entry.get("title") or "").strip()
                    if not title:
                        continue
                    page_url = f"https://{host}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
                    snippet = " ".join(_HTML_TAG_STRIP_RE.sub(" ", str(entry.get("snippet") or "")).split())
                    _add({"title": title, "url": page_url, "snippet": snippet, "source": "web"})
            except Exception:
                continue

    # 3. Hacker News Algolia public search API for tech articles, repos, and discussions.
    if len(hits) < lim:
        try:
            hn_url = f"https://hn.algolia.com/api/v1/search?query={urllib.parse.quote_plus(q)}&hitsPerPage={min(lim, 10)}"
            resp = fetcher(hn_url)
            if int(resp.get("status", 200)) == 200:
                raw_body = resp.get("body", b"")
                data = json.loads(raw_body.decode("utf-8", errors="replace") if isinstance(raw_body, bytes) else str(raw_body))
                for entry in (data.get("hits") or []) if isinstance(data, dict) else []:
                    if not isinstance(entry, Mapping):
                        continue
                    title = str(entry.get("title") or entry.get("story_title") or "").strip()
                    obj_id = str(entry.get("objectID") or "").strip()
                    url = str(entry.get("url") or "").strip()
                    if not url and obj_id:
                        url = f"https://news.ycombinator.com/item?id={obj_id}"
                    if title and url:
                        points = entry.get("points")
                        author = entry.get("author")
                        snippet = f"HN discussion (points={points}, by={author})" if points is not None else "Hacker News"
                        _add({"title": title, "url": url, "snippet": snippet, "source": "web"})
        except Exception:
            pass

    return hits[:lim]


class BrowserService:
    """App Browser & Subscriptions service."""

    def __init__(
        self,
        db: PlatformDB,
        events: EventBus,
        *,
        acl: AclStore,
        approvals: ApprovalStore,
        moments=None,
        talk=None,
        fetcher: Fetcher | None = None,
        search_provider: SearchProvider | None = None,
        workspace_resolver: WorkspaceResolver | None = None,
        root: Path | None = None,
        agents_root: Path | None = None,
    ) -> None:
        self.db = db
        self.events = events
        self.acl = acl
        self.approvals = approvals
        self.moments = moments
        self.talk = talk
        self._fetcher: Fetcher | None = fetcher
        self._search_provider: SearchProvider | None = search_provider
        self._workspace_resolver: WorkspaceResolver | None = workspace_resolver
        self.root = Path(root).resolve() if root is not None else None
        self._agents_root = (
            Path(agents_root).resolve()
            if agents_root is not None
            else (self.root / "agents" if self.root is not None else None)
        )
        if self._agents_root is not None or self.root is not None:
            self._import_legacy_once()

    @staticmethod
    def _normalize_sub_items(raw_items: Any, default_url: str) -> list[dict[str, Any]]:
        if not isinstance(raw_items, list):
            return []
        out: list[dict[str, Any]] = []
        for it in raw_items[:MAX_SUB_ITEMS]:
            if not isinstance(it, dict):
                continue
            item_url = str(it.get("url") or it.get("link") or default_url).strip()
            item_title = str(it.get("title") or item_url)[:300]
            item_id = str(it.get("id") or "").strip() or hashlib.sha256(
                f"{item_title}|{item_url}".encode("utf-8")
            ).hexdigest()[:16]
            entry: dict[str, Any] = {
                "id": item_id,
                "title": item_title,
                "url": item_url,
                "link": item_url,
                "summary": str(it.get("summary") or "")[:500],
            }
            if it.get("published"):
                entry["published"] = str(it["published"])
            if it.get("seen_at") is not None:
                try:
                    entry["seen_at"] = float(it["seen_at"])
                except (TypeError, ValueError):
                    pass
            out.append(entry)
        return out

    def _import_legacy_feeds_file(self, conn, feeds_file: Path, *, owner_id: str, now: float) -> None:
        if not feeds_file.is_file():
            return
        try:
            raw = json.loads(feeds_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        rows = raw.get("feeds") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            try:
                validate_web_url(url)
            except ValueError:
                continue
            existing = conn.execute(
                "SELECT sub_id FROM browser_subscriptions WHERE owner_id = ? AND url = ?",
                (owner_id, url),
            ).fetchone()
            if existing is not None:
                continue
            raw_fid = str(row.get("id") or "").strip()
            sub_id = f"leg_{owner_id}_{raw_fid}" if raw_fid else f"sub_{secrets.token_hex(10)}"
            title = str(row.get("title") or url).strip()[:200] or url
            items = self._normalize_sub_items(row.get("items"), url)
            raw_seen = row.get("seen_ids") if isinstance(row.get("seen_ids"), list) else []
            seen_ids = [str(s) for s in raw_seen if str(s or "").strip()]
            if not seen_ids:
                seen_ids = [str(it["id"]) for it in items if it.get("id")]
            seen_ids = seen_ids[-300:]
            created_at = float(row.get("created") or now)
            updated_at = float(row.get("last_checked") or created_at)
            conn.execute(
                "INSERT OR IGNORE INTO browser_subscriptions "
                "(sub_id, owner_id, url, title, last_hash, seen_ids_json, items_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)",
                (
                    sub_id,
                    owner_id,
                    url,
                    title,
                    json.dumps(seen_ids, ensure_ascii=False),
                    json.dumps(items, ensure_ascii=False),
                    created_at,
                    updated_at,
                ),
            )

    def _import_legacy_once(self) -> None:
        if self.db.meta_get("migrated_browser_feeds") == "1":
            return
        now = self.db.now()
        with self.db.transaction() as conn:
            if self._agents_root is not None and self._agents_root.is_dir():
                for entry in sorted(self._agents_root.iterdir()):
                    if not entry.is_dir() or entry.name.startswith("."):
                        continue
                    self._import_legacy_feeds_file(
                        conn,
                        entry / "feeds.json",
                        owner_id=entry.name,
                        now=now,
                    )
            commons_candidates: list[Path] = []
            if self._agents_root is not None:
                commons_candidates.append((self._agents_root.parent / "commons" / "feeds.json").resolve())
            if self.root is not None:
                cand = (self.root / "commons" / "feeds.json").resolve()
                if cand not in commons_candidates:
                    commons_candidates.append(cand)
            for cfile in commons_candidates:
                self._import_legacy_feeds_file(conn, cfile, owner_id="commons", now=now)
        self.db.meta_set("migrated_browser_feeds", "1")

    def set_fetcher(self, fetcher: Fetcher | None) -> None:
        self._fetcher = fetcher

    def set_search_provider(self, provider: SearchProvider | None) -> None:
        self._search_provider = provider

    def set_workspace_resolver(self, resolver: WorkspaceResolver | None) -> None:
        self._workspace_resolver = resolver

    def _fetch_workspace_file(self, principal: Principal, clean_url: str) -> dict[str, Any]:
        """Safely read a static/text file strictly inside the calling participant's own workspace."""
        if len(clean_url) > MAX_URL_CHARS:
            raise ValueError("workspace:// URL exceeds maximum length")
        if any(ord(ch) < 32 for ch in clean_url):
            raise ValueError("workspace:// URL must not contain control characters")
        raw_rel = clean_url[len("workspace://") :]
        raw_rel = raw_rel.split("#", 1)[0].split("?", 1)[0]
        if not raw_rel:
            raise ValueError("workspace:// URL must specify a relative file path")
        if raw_rel.startswith(("/", "\\")) or "\\" in raw_rel or ":" in raw_rel:
            raise ValueError("workspace:// path must be a relative POSIX path without drive prefix or backslashes")
        segments = raw_rel.split("/")
        for seg in segments:
            if not seg or seg in (".", ".."):
                raise ValueError("workspace:// path must not contain empty, '.' or '..' segments")

        ws_root = self._workspace_resolver(principal.participant_id) if self._workspace_resolver is not None else None
        if ws_root is None:
            raise PermissionDeniedError(
                "no workspace is configured for this participant",
                permission="browser.use",
                target=clean_url,
            )
        ws_root_path = Path(ws_root)
        if ws_root_path.is_symlink() or not ws_root_path.is_dir():
            raise PermissionDeniedError(
                "participant workspace directory is unavailable",
                permission="browser.use",
                target=clean_url,
            )
        ws_root_resolved = ws_root_path.resolve()

        # Walk segment by segment to reject any symbolic link before resolving.
        cur = ws_root_path
        for seg in segments:
            cur = cur / seg
            if cur.is_symlink():
                raise ValueError("symbolic links are not allowed in workspace:// paths")

        if not cur.exists():
            raise NotFoundError(f"workspace file not found: {raw_rel}", target=clean_url)
        if not cur.is_file():
            raise ValueError("workspace:// target must be a regular file")

        resolved = cur.resolve()
        if not resolved.is_relative_to(ws_root_resolved):
            raise ValueError("workspace:// path escapes participant workspace")

        ext = resolved.suffix.lower()
        mime = WORKSPACE_PREVIEW_MIME.get(ext)
        if mime is None:
            raise ValueError(
                f"unsupported workspace:// file extension {ext!r}; allowed: {', '.join(sorted(WORKSPACE_PREVIEW_MIME))}"
            )

        file_size = resolved.stat().st_size
        if file_size > MAX_FETCH_BYTES:
            raise ValueError(f"workspace:// file exceeds {MAX_FETCH_BYTES} bytes limit")

        raw_bytes = resolved.read_bytes()
        return {
            "url": clean_url,
            "final_url": f"workspace://{'/'.join(segments)}",
            "status": 200,
            "mime": mime,
            "charset": "utf-8",
            "body": raw_bytes,
        }

    def _fetch(self, url: str) -> dict[str, Any]:
        validate_web_url(url)
        if self._fetcher is not None:
            got = dict(self._fetcher(url))
            got.setdefault("url", url)
            got.setdefault("final_url", url)
            got.setdefault("mime", "text/html")
            got.setdefault("charset", "utf-8")
            got.setdefault("body", b"")
            return got
        return default_ssrf_safe_fetch(url)

    def _enforce_browser_acl(self, principal: Principal, action: str, summary: str) -> None:
        self.acl.enforce(
            "browser",
            "default",
            principal,
            action,
            default="allow",
            approval_store=self.approvals,
            scope_summary=summary,
        )

    @staticmethod
    def _format_page(row, *, include_body: bool = False) -> dict[str, Any]:
        try:
            links = json.loads(row["links_json"]) if row["links_json"] else []
        except ValueError:
            links = []
        body = str(row["text_body"] or "")
        out = {
            "id": str(row["page_id"]),
            "page_id": str(row["page_id"]),
            "owner_id": str(row["owner_id"]),
            "url": str(row["url"]),
            "final_url": str(row["final_url"]),
            "title": str(row["title"] or ""),
            "mime": str(row["mime"] or "text/plain"),
            "excerpt": body[:500],
            "text_length": len(body),
            "link_count": len(links),
            "fetched_at": float(row["fetched_at"]),
            "closed_at": float(row["closed_at"]) if row["closed_at"] is not None else None,
        }
        if include_body:
            out["text"] = body
            out["links"] = links
        return out

    @staticmethod
    def _format_sub(row) -> dict[str, Any]:
        try:
            items = json.loads(row["items_json"]) if row["items_json"] else []
        except ValueError:
            items = []
        return {
            "id": str(row["sub_id"]),
            "sub_id": str(row["sub_id"]),
            "owner_id": str(row["owner_id"]),
            "url": str(row["url"]),
            "title": str(row["title"] or ""),
            "last_hash": str(row["last_hash"] or ""),
            "items": items if isinstance(items, list) else [],
            "item_count": len(items) if isinstance(items, list) else 0,
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def list_pages(self, principal: Principal, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        _require_cap(principal, "browser.use", "browser:pages")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        offset = max(0, int((decode_cursor(cursor) or {}).get("offset") or 0))
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM browser_pages WHERE owner_id = ? AND closed_at IS NULL "
                "ORDER BY fetched_at DESC, page_id DESC LIMIT ? OFFSET ?",
                (principal.participant_id, page_limit + 1, offset),
            ).fetchall()
        has_more = len(rows) > page_limit
        items = [self._format_page(r) for r in rows[:page_limit]]
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"ok": True, "items": items, "pages": items, "next_cursor": next_cursor, "has_more": has_more}

    def open_url(self, principal: Principal, url: str) -> dict[str, Any]:
        _require_cap(principal, "browser.use", "browser:open")
        clean_url = str(url or "").strip()
        self._enforce_browser_acl(principal, "read", f"open url: {clean_url[:120]}")
        if clean_url.lower().startswith("workspace://"):
            fetched = self._fetch_workspace_file(principal, clean_url)
        else:
            fetched = self._fetch(clean_url)
        final_url = str(fetched.get("final_url") or clean_url)
        doc = extract_page_document(
            fetched.get("body", b""),
            str(fetched.get("mime") or "text/html"),
            final_url,
            charset=str(fetched.get("charset") or "utf-8"),
        )
        now = self.db.now()
        page_id = f"pg_{secrets.token_hex(10)}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO browser_pages "
                "(page_id, owner_id, url, final_url, title, text_body, links_json, mime, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    page_id,
                    principal.participant_id,
                    clean_url,
                    final_url,
                    doc["title"],
                    doc["text"],
                    json.dumps(doc["links"], ensure_ascii=False),
                    doc["mime"],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM browser_pages WHERE page_id = ?", (page_id,)).fetchone()
            page = self._format_page(row)

        self.events.emit(
            "browser",
            "browser.page.opened",
            principal.participant_id,
            "browser_page",
            page_id,
            {"url": clean_url, "final_url": final_url, "title": doc["title"]},
            audience=[principal.participant_id],
        )
        return {"ok": True, "page": page}

    def get_page(
        self,
        principal: Principal,
        page_id: str,
        *,
        offset: int = 0,
        limit: int = 4000,
        fmt: str = "text",
    ) -> dict[str, Any]:
        _require_cap(principal, "browser.use", f"browser_page:{page_id}")
        pid = str(page_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM browser_pages WHERE page_id = ? AND closed_at IS NULL", (pid,)).fetchone()
        if row is None:
            raise NotFoundError(f"browser page {pid!r} not found", target=f"browser_page:{pid}")
        if str(row["owner_id"]) != principal.participant_id:
            raise PermissionDeniedError(
                "not authorized to read another participant's browser page",
                permission="browser.use",
                target=f"browser_page:{pid}",
            )
        mode = str(fmt or "text").strip().lower()
        if mode not in ("text", "links", "meta"):
            raise ValueError("format must be text, links, or meta")
        base = self._format_page(row, include_body=False)
        if mode == "meta":
            return {"ok": True, "page": base}
        if mode == "links":
            try:
                links = json.loads(row["links_json"]) if row["links_json"] else []
            except ValueError:
                links = []
            start = max(0, int(offset))
            lim = clamp_limit(limit, default=100, maximum=200)
            return {"ok": True, "page": base, "links": links[start:start + lim], "total_links": len(links)}
        body = str(row["text_body"] or "")
        start = max(0, int(offset))
        lim = max(1, min(int(limit or 4000), 50000))
        chunk = body[start:start + lim]
        return {
            "ok": True,
            "page": base,
            "text": chunk,
            "offset": start,
            "has_more": start + lim < len(body),
            "total_length": len(body),
        }

    def close_page(self, principal: Principal, page_id: str) -> dict[str, Any]:
        _require_cap(principal, "browser.use", f"browser_page:{page_id}")
        pid = str(page_id or "").strip()
        now = self.db.now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM browser_pages WHERE page_id = ? AND closed_at IS NULL", (pid,)).fetchone()
            if row is None:
                raise NotFoundError(f"browser page {pid!r} not found", target=f"browser_page:{pid}")
            if str(row["owner_id"]) != principal.participant_id:
                raise PermissionDeniedError(
                    "not authorized to close another participant's browser page",
                    permission="browser.use",
                    target=f"browser_page:{pid}",
                )
            conn.execute("UPDATE browser_pages SET closed_at = ? WHERE page_id = ?", (now, pid))
        return {"ok": True, "page_id": pid, "closed": True}

    def search(self, principal: Principal, query: str, *, limit: int = 10) -> dict[str, Any]:
        _require_cap(principal, "browser.use", "browser:search")
        q = str(query or "").strip()
        if not q:
            raise ValueError("search query is required")
        lim = clamp_limit(limit, default=10, maximum=50)
        self._enforce_browser_acl(principal, "read", f"web search: {q[:120]}")

        if self._search_provider is not None:
            results = list(self._search_provider(q, lim))[:lim]
            return {"ok": True, "query": q, "results": results}

        # Search participant's opened pages and subscription items first (always works offline).
        needle = q.casefold()
        results: list[dict[str, Any]] = []
        with self.db.lock() as conn:
            pages = conn.execute(
                "SELECT * FROM browser_pages WHERE owner_id = ? AND closed_at IS NULL ORDER BY fetched_at DESC LIMIT 100",
                (principal.participant_id,),
            ).fetchall()
            for r in pages:
                title = str(r["title"] or "")
                body = str(r["text_body"] or "")
                if needle in title.casefold() or needle in body.casefold() or needle in str(r["url"]).casefold():
                    results.append({
                        "title": title or str(r["url"]),
                        "url": str(r["final_url"] or r["url"]),
                        "snippet": body[:240],
                        "source": "open_page",
                    })
                    if len(results) >= lim:
                        break
            if len(results) < lim:
                subs = conn.execute(
                    "SELECT * FROM browser_subscriptions WHERE owner_id = ? ORDER BY updated_at DESC LIMIT 100",
                    (principal.participant_id,),
                ).fetchall()
                for s in subs:
                    try:
                        items = json.loads(s["items_json"]) if s["items_json"] else []
                    except ValueError:
                        items = []
                    for it in items:
                        if not isinstance(it, dict):
                            continue
                        it_t = str(it.get("title") or "")
                        it_s = str(it.get("summary") or "")
                        if needle in it_t.casefold() or needle in it_s.casefold():
                            results.append({
                                "title": it_t,
                                "url": str(it.get("url") or s["url"]),
                                "snippet": it_s[:240],
                                "source": "subscription",
                            })
                            if len(results) >= lim:
                                break
                    if len(results) >= lim:
                        break
        if (
            len(results) < lim
            and self._fetcher is None
            and os.environ.get("HARNESS_BROWSER_OFFLINE", "").strip() != "1"
        ):
            seen_urls = {str(item.get("url") or "") for item in results}
            try:
                web_hits = default_public_web_search(q, lim - len(results))
            except Exception:
                web_hits = []
            for hit in web_hits:
                u = str(hit.get("url") or "").strip()
                if not u or u in seen_urls:
                    continue
                seen_urls.add(u)
                results.append(hit)
                if len(results) >= lim:
                    break
        return {"ok": True, "query": q, "results": results[:lim]}

    def list_subscriptions(self, principal: Principal, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        _require_cap(principal, "browser.use", "browser:subscriptions")
        page_limit = clamp_limit(limit, default=50, maximum=200)
        offset = max(0, int((decode_cursor(cursor) or {}).get("offset") or 0))
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM browser_subscriptions WHERE owner_id = ? "
                "ORDER BY updated_at DESC, sub_id DESC LIMIT ? OFFSET ?",
                (principal.participant_id, page_limit + 1, offset),
            ).fetchall()
        has_more = len(rows) > page_limit
        items = [self._format_sub(r) for r in rows[:page_limit]]
        next_cursor = encode_cursor({"offset": offset + page_limit}) if has_more else None
        return {"ok": True, "items": items, "subscriptions": items, "next_cursor": next_cursor, "has_more": has_more}

    def add_subscription(self, principal: Principal, url: str, *, title: str | None = None) -> dict[str, Any]:
        _require_cap(principal, "browser.use", "browser:subscriptions")
        clean_url = str(url or "").strip()
        self._enforce_browser_acl(principal, "write", f"add subscription: {clean_url[:120]}")
        fetched = self._fetch(clean_url)
        parsed = parse_subscription_document(
            fetched.get("body", b""),
            str(fetched.get("mime") or "application/xml"),
            str(fetched.get("final_url") or clean_url),
            charset=str(fetched.get("charset") or "utf-8"),
        )
        sub_title = str(title or "").strip()[:200] or parsed["title"]
        items = parsed["items"][:MAX_SUB_ITEMS]
        seen_ids = [str(it["id"]) for it in items if it.get("id")]
        now = self.db.now()
        sub_id = f"sub_{secrets.token_hex(10)}"

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO browser_subscriptions "
                "(sub_id, owner_id, url, title, last_hash, seen_ids_json, items_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sub_id,
                    principal.participant_id,
                    clean_url,
                    sub_title,
                    parsed["hash"],
                    json.dumps(seen_ids, ensure_ascii=False),
                    json.dumps(items, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM browser_subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
            sub = self._format_sub(row)

        if items:
            self.events.emit(
                "browser",
                "browser.subscription.updated",
                principal.participant_id,
                "browser_subscription",
                sub_id,
                {"sub_id": sub_id, "url": clean_url, "title": sub_title, "new_items": items[:10]},
                audience=[principal.participant_id],
            )
        return {"ok": True, "subscription": sub, "new_items": items}

    def poll_subscription(self, principal: Principal, sub_id: str) -> dict[str, Any]:
        _require_cap(principal, "browser.use", f"browser_subscription:{sub_id}")
        sid = str(sub_id or "").strip()
        with self.db.lock() as conn:
            row = conn.execute("SELECT * FROM browser_subscriptions WHERE sub_id = ?", (sid,)).fetchone()
        if row is None:
            raise NotFoundError(f"subscription {sid!r} not found", target=f"browser_subscription:{sid}")
        if str(row["owner_id"]) != principal.participant_id:
            raise PermissionDeniedError(
                "not authorized to poll another participant's subscription",
                permission="browser.use",
                target=f"browser_subscription:{sid}",
            )
        self._enforce_browser_acl(principal, "read", f"poll subscription: {row['url'][:120]}")
        fetched = self._fetch(str(row["url"]))
        parsed = parse_subscription_document(
            fetched.get("body", b""),
            str(fetched.get("mime") or "application/xml"),
            str(fetched.get("final_url") or row["url"]),
            charset=str(fetched.get("charset") or "utf-8"),
        )
        try:
            seen_prev = set(json.loads(row["seen_ids_json"]) if row["seen_ids_json"] else [])
        except ValueError:
            seen_prev = set()

        new_items = [it for it in parsed["items"] if str(it.get("id") or "") not in seen_prev]
        merged_seen = list(seen_prev | {str(it["id"]) for it in parsed["items"] if it.get("id")})[-300:]
        now = self.db.now()

        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE browser_subscriptions SET last_hash = ?, seen_ids_json = ?, items_json = ?, updated_at = ? "
                "WHERE sub_id = ?",
                (
                    parsed["hash"],
                    json.dumps(merged_seen, ensure_ascii=False),
                    json.dumps(parsed["items"][:MAX_SUB_ITEMS], ensure_ascii=False),
                    now,
                    sid,
                ),
            )
            updated = self._format_sub(conn.execute("SELECT * FROM browser_subscriptions WHERE sub_id = ?", (sid,)).fetchone())

        if new_items:
            self.events.emit(
                "browser",
                "browser.subscription.updated",
                principal.participant_id,
                "browser_subscription",
                sid,
                {"sub_id": sid, "url": updated["url"], "title": updated["title"], "new_items": new_items[:10]},
                audience=[principal.participant_id],
            )
        return {"ok": True, "subscription": updated, "new_items": new_items}

    def delete_subscription(self, principal: Principal, sub_id: str) -> dict[str, Any]:
        _require_cap(principal, "browser.use", f"browser_subscription:{sub_id}")
        sid = str(sub_id or "").strip()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM browser_subscriptions WHERE sub_id = ?", (sid,)).fetchone()
            if row is None:
                raise NotFoundError(f"subscription {sid!r} not found", target=f"browser_subscription:{sid}")
            if str(row["owner_id"]) != principal.participant_id:
                raise PermissionDeniedError(
                    "not authorized to delete another participant's subscription",
                    permission="browser.use",
                    target=f"browser_subscription:{sid}",
                )
            conn.execute("DELETE FROM browser_subscriptions WHERE sub_id = ?", (sid,))
        return {"ok": True, "sub_id": sid, "deleted": True}

    def list_subscriptions_raw(self, owner_id: str) -> list[dict[str, Any]]:
        """Internal helper for runtime subscription bridges (includes seen_ids)."""
        oid = str(owner_id or "").strip()
        if not oid:
            return []
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT * FROM browser_subscriptions WHERE owner_id = ? "
                "ORDER BY updated_at DESC, sub_id DESC",
                (oid,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            formatted = self._format_sub(r)
            try:
                seen_ids = json.loads(r["seen_ids_json"]) if r["seen_ids_json"] else []
            except ValueError:
                seen_ids = []
            formatted["seen_ids"] = [str(s) for s in seen_ids if str(s or "").strip()] if isinstance(seen_ids, list) else []
            out.append(formatted)
        return out

    def sync_subscription(
        self,
        owner_id: str,
        *,
        url: str,
        sub_id: str | None = None,
        title: str = "",
        last_hash: str = "",
        seen_ids: list[str] | None = None,
        items: list[dict[str, Any]] | None = None,
        created_at: float | None = None,
        updated_at: float | None = None,
        emit_new_items: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Upsert a subscription row for `owner_id` so runtime feeds and `browser_subscriptions` stay unified."""
        oid = str(owner_id or "").strip()
        clean_url = str(url or "").strip()
        if not oid:
            raise ValueError("owner_id is required")
        validate_web_url(clean_url)
        now = self.db.now()
        eff_updated = float(updated_at) if updated_at is not None else now
        eff_created = float(created_at) if created_at is not None else eff_updated
        norm_items = self._normalize_sub_items(items or [], clean_url)
        norm_seen = [str(s) for s in (seen_ids or []) if str(s or "").strip()][-300:]
        if not norm_seen and norm_items:
            norm_seen = [str(it["id"]) for it in norm_items if it.get("id")][-300:]
        sub_title = str(title or "").strip()[:200] or clean_url
        req_sid = str(sub_id or "").strip() or None

        with self.db.transaction() as conn:
            existing = None
            if req_sid:
                existing = conn.execute(
                    "SELECT * FROM browser_subscriptions WHERE sub_id = ? AND owner_id = ?",
                    (req_sid, oid),
                ).fetchone()
            if existing is None:
                existing = conn.execute(
                    "SELECT * FROM browser_subscriptions WHERE owner_id = ? AND url = ?",
                    (oid, clean_url),
                ).fetchone()
            if existing is not None:
                eff_sid = str(existing["sub_id"])
                conn.execute(
                    "UPDATE browser_subscriptions SET url = ?, title = ?, last_hash = ?, "
                    "seen_ids_json = ?, items_json = ?, updated_at = ? WHERE sub_id = ?",
                    (
                        clean_url,
                        sub_title,
                        str(last_hash or existing["last_hash"] or ""),
                        json.dumps(norm_seen, ensure_ascii=False),
                        json.dumps(norm_items, ensure_ascii=False),
                        eff_updated,
                        eff_sid,
                    ),
                )
            else:
                eff_sid = req_sid or f"sub_{secrets.token_hex(10)}"
                # Guard against primary key collision across owners.
                collision = conn.execute(
                    "SELECT 1 FROM browser_subscriptions WHERE sub_id = ?",
                    (eff_sid,),
                ).fetchone()
                if collision is not None:
                    eff_sid = f"sub_{secrets.token_hex(10)}"
                conn.execute(
                    "INSERT INTO browser_subscriptions "
                    "(sub_id, owner_id, url, title, last_hash, seen_ids_json, items_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        eff_sid,
                        oid,
                        clean_url,
                        sub_title,
                        str(last_hash or ""),
                        json.dumps(norm_seen, ensure_ascii=False),
                        json.dumps(norm_items, ensure_ascii=False),
                        eff_created,
                        eff_updated,
                    ),
                )
            row = conn.execute("SELECT * FROM browser_subscriptions WHERE sub_id = ?", (eff_sid,)).fetchone()
            sub = self._format_sub(row)
            sub["seen_ids"] = norm_seen

        if emit_new_items:
            aud = None if oid == "commons" else [oid]
            self.events.emit(
                "browser",
                "browser.subscription.updated",
                oid,
                "browser_subscription",
                sub["sub_id"],
                {
                    "sub_id": sub["sub_id"],
                    "url": sub["url"],
                    "title": sub["title"],
                    "new_items": self._normalize_sub_items(emit_new_items[:10], clean_url),
                },
                audience=aud,
            )
        return sub

    def delete_subscription_raw(self, owner_id: str, target: str) -> bool:
        """Delete a subscription by `sub_id` or `url` for `owner_id`."""
        oid = str(owner_id or "").strip()
        key = str(target or "").strip()
        if not oid or not key:
            return False
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM browser_subscriptions WHERE owner_id = ? AND (sub_id = ? OR url = ?)",
                (oid, key, key),
            )
            return cur.rowcount > 0

    def get_shared_preview(
        self,
        principal: Principal,
        *,
        moment_id: str | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any]:
        """Safe read-only text preview for a shared moment or message (no local URIs, no raw HTML)."""
        if moment_id:
            mom = self.moments.get_moment(principal, moment_id) if self.moments is not None else None
            if mom is None:
                return {"ok": False}
            return {
                "ok": True,
                "source_kind": "moment",
                "source_id": moment_id,
                "title": (mom.get("text") or "")[:120],
                "text_excerpt": str(mom.get("text") or "")[:2000],
                "opened_by_agent": False,
                "mime": "text/plain",
                "captured_at": mom.get("created_at"),
            }
        if message_id:
            msg = self.talk.can_view_message(principal, message_id) if self.talk is not None else None
            if msg is None:
                return {"ok": False}
            return {
                "ok": True,
                "source_kind": "message",
                "source_id": message_id,
                "title": (msg.get("text") or "")[:120],
                "text_excerpt": str(msg.get("text") or "")[:2000],
                "opened_by_agent": False,
                "mime": "text/plain",
                "captured_at": msg.get("created_at"),
            }
        return {"ok": False}
