"""The browser as an equal world object (Ghost Bot v2 Wave 2B, wave2_contracts.md Frozen v1.5 section 3).

`BrowserWorldObject` is the agent's stateful phone browser: resident tabs, bookmarks, history
and subscribed feeds. It implements the `WorldObject` protocol of `world_substrate.py` and is
mounted in a `SharedSubstrate`; the world kernel never imports it.

* Self-browsing goes through `SharedSubstrate.invoke_object` with `action="self_browse"` and the
  operation in `args["op"]` (`open_url`, `open_local`, `follow_link`, `read_page`, `bookmark`,
  `close_tab`). The event is `object.invoked` (`action_kind == "object.invoked:self_browse"`); its
  receipt data carries `browse_mode="self_browse"`, the operation, an `action_key` naming the
  agent's actual choice (operation and address, the granularity the broadcast field measures
  control at), the canonical address, the title and up to 2,000 characters of readable text. Every address opened (a web URL, or the
  `file://` URI that `SharedSubstrate.resolve_uri()` returns for a local path) becomes an event
  `uri` and `target_id`, so pages are topology nodes and a local page matches a Terminal
  `file_diff` URI character for character. A caller's references (a thought, an earlier page)
  travel in `invoke_object(..., target_ids=...)`, which `act()` fills from `args["target_ids"]`:
  they become `target_ids` (reference edges) and never pose as addresses the browser opened.
  No browser action declares a write (`data["wrote"]`): reading leaves nothing, nothing later can
  point at a bookmark, and the page snapshots are the browser's own working files. Loading a page
  declares its address as used (`data["used"]`); bookmarking and closing a tab use nothing.
* What an actor does here is its own: its tabs, bookmarks and history are kept apart from those of any
  other actor, `view()` shows them to it alone, and the record of its action is visible to it alone.
  Nothing says whose the subscribed feeds are, so they and their arrivals are visible to everyone who
  can see the browser.
* Feed arrivals are exogenous: `ingest_feed_update` emits `kind="object.exogenous"`,
  `actor_id=""`, `action=""`, `caused_by={"kind": "exogenous", "ref_id": feed_id}` and
  `payload.browse_mode="feed_push"`. They never go through `invoke_object` and never touch tabs.
* `get_shared_preview` is the owner's read-only look at an artifact the agent shared in a
  moment or message: it checks the share's visibility and the path's authorization and returns
  metadata and plain text only. It opens no tab, writes no history or state, emits no event and
  never returns HTML.

No timers: nothing here wakes on its own. Web pages are fetched by an injectable `fetcher`
(default: the pinned-public-IP article fetcher of `feeds.py`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import mimetypes
import threading
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from harness.sdk import atomic_write
from harness_agent.places.feeds import FeedWatch, extract_article_text
from harness_agent.places.open_objects import is_visible_to
from harness_agent.places.world_substrate import (
    USED,
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
)

SCHEMA = "browser-world-object-v1"
SELF_BROWSE = "self_browse"
FEED_PUSH = "feed_push"
# The one agent action (wave2_contracts section 3.3) and its operations in `args["op"]`.
ACTION = SELF_BROWSE
NAVIGATE_OPS = ("open_url", "open_local", "follow_link", "read_page")
OPS = (*NAVIGATE_OPS, "bookmark", "close_tab")
TEXT_EXCERPT_CHARS = 2000
MAX_LOCAL_BYTES = 2 * 1024 * 1024
MAX_URL_CHARS = 8192
MAX_HISTORY = 500
MAX_FEED_ITEMS = 50
HTML_MIMES = frozenset({"text/html", "application/xhtml+xml"})
TEXT_MIMES = HTML_MIMES | frozenset({"text/plain", "text/markdown", "text/csv", "application/json", "text/xml"})

# The one action `invoke` takes. Which arguments an operation reads is said in their descriptions: the part
# of JSON Schema a declaration may use cannot require one argument for some values of another.
_DECLARATION: dict[str, Any] = {
    "action": ACTION,
    "description": (
        "Does one operation in the browser: open_url and open_local open a page in a new tab, follow_link opens a "
        "link of a page in the same tab, read_page loads the page of a tab again (each of these four returns the "
        f"page's title, links and up to {TEXT_EXCERPT_CHARS} characters of text), bookmark keeps a bookmark, and "
        "close_tab closes a tab."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": list(OPS), "description": "The operation."},
            "url": {"type": "string", "description": "For open_url, the http(s) address of the page; for bookmark, the "
                                                     "address to keep, the page of the tab when absent."},
            "path": {"type": "string", "description": "For open_local, the path or file:// address of the file."},
            "href": {"type": "string", "description": "For follow_link, the link as the page gives it."},
            "tab_id": {"type": "string", "description": "For follow_link, read_page, bookmark and close_tab, the id of "
                                                        "the tab; the active tab when absent."},
            "title": {"type": "string", "description": "For bookmark with a url, the title kept with it."},
        },
        "required": ["op"],
        "additionalProperties": False,
    },
}

Fetcher = Callable[[str], Mapping[str, Any]]


def validate_web_url(url: Any) -> str:
    """The http(s) rule of `BrowserShield.check`: a host, no credentials, no whitespace or control characters."""
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL_CHARS:
        raise ValueError(f"a web address must be an http(s) URL of at most {MAX_URL_CHARS} characters")
    try:
        target = urllib.parse.urlsplit(url)
        valid = (target.scheme in ("http", "https") and bool(target.hostname) and target.username is None
                 and target.password is None and not any(ch.isspace() or ord(ch) < 32 for ch in url))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("a web address must be an http(s) URL with a host and no credentials")
    return url


def canonical_local_uri(substrate: SharedSubstrate, path_or_uri: str | Path, actor_id: str = "") -> str:
    """The one canonical `file://` URI of an authorized local path (raises `BoundaryViolationError` outside)."""
    return substrate.resolve_uri(path_or_uri, actor_id=actor_id).as_uri()


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self.title = ""
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and not self.title:
            self._in_title = True
        elif tag == "a":
            href = dict(attrs).get("href")
            if href and len(self.links) < 200:
                self.links.append(href.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def read_document(raw: bytes, mime: str, charset: str = "utf-8") -> dict[str, Any]:
    """Title, readable text and links of a page. HTML is parsed as text, never executed."""
    mime = (mime or "text/plain").split(";", 1)[0].strip().lower()
    if mime not in TEXT_MIMES:
        return {"title": "", "text": "", "links": [], "mime": mime}
    text, _ = extract_article_text(raw, content_type=mime, charset=charset or "utf-8")
    title, links = "", []
    if mime in HTML_MIMES:
        parser = _TitleParser()
        try:
            parser.feed(raw.decode(charset or "utf-8", errors="replace"))
            parser.close()
        except Exception:  # noqa: BLE001, S110 - a malformed page still yields its text
            pass
        title, links = " ".join(parser.title.split())[:300], parser.links
    return {"title": title, "text": text, "links": links, "mime": mime}


def _default_fetcher(url: str) -> Mapping[str, Any]:
    return FeedWatch._default_fetch_article(url)


def _sha(text: str, n: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def _mime_of(path: Path) -> str:
    if path.suffix.lower() in (".md", ".markdown"):
        return "text/markdown"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


class BrowserWorldObject:
    """A stateful browser mounted in a `SharedSubstrate` (kappa_ext=1, kappa_write=0)."""

    def __init__(
        self,
        substrate: SharedSubstrate,
        *,
        object_id: str = "browser",
        vis: Sequence[str] = ("*",),
        state_path: str | Path | None = None,
        content_dir: str | Path | None = None,
        fetcher: Fetcher | None = None,
        clock: Callable[[], float] | None = None,
        space_of: str = "",
    ) -> None:
        """``space_of``: the actor whose personal space local pages are opened from (``SharedSubstrate.give_space``)."""
        self._space_of = space_of
        self._substrate = substrate
        self._spec = WorldObjectSpec(id=object_id, kind="browser", declared_action_count=len(OPS),
                                     kappa_ext=1, kappa_write=0, vis=tuple(vis),
                                     cap=frozenset({"read", "reversible"}))
        self._state_path = Path(state_path) if state_path is not None else None
        self._content_dir = Path(content_dir) if content_dir is not None else None
        self._fetch = fetcher or _default_fetcher
        self._clock = clock or substrate.now
        self._lock = threading.RLock()
        # A tab, a bookmark and a history entry each carry the `actor_id` of whoever made it.
        self._tabs: list[dict[str, Any]] = []
        self._active: dict[str, str] = {}  # the active tab of each actor
        self._bookmarks: list[dict[str, Any]] = []
        self._history: list[dict[str, Any]] = []
        self._feeds: dict[str, dict[str, Any]] = {}
        self._next_tab = 1
        if self._state_path is not None and self._state_path.is_file():
            self._load()

    # -- WorldObject protocol ------------------------------------------------

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        with self._lock:
            return {
                "tabs": [{**{k: t[k] for k in ("id", "url", "title")}, "vis": [actor_id]}
                         for t in _own(self._tabs, actor_id)],
                "active_tab": self._active.get(actor_id),
                "bookmarks": [{**{k: b[k] for k in ("url", "title", "ts")}, "vis": [actor_id]}
                              for b in _own(self._bookmarks, actor_id)],
                "history_len": len(_own(self._history, actor_id)),
                "feeds": {fid: {"unread": f["unread"], "last_item_id": f["last_item_id"], "title": f["title"]}
                          for fid, f in sorted(self._feeds.items())},
            }

    def declared_actions(self, actor_id: str) -> list[dict[str, Any]]:
        del actor_id  # the same for everyone
        return [copy.deepcopy(_DECLARATION)]

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        receipt = self._perform(actor_id, action, args)
        return replace(receipt, vis=(actor_id,)) if actor_id else receipt

    def _perform(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        args = dict(args or {})
        op = args.get("op")
        if action != ACTION:
            return self._receipt(action, ok=False, outcome="err:action",
                                 error=f"unknown browser action {action!r}; use {ACTION!r} with args.op in {list(OPS)}")
        if op not in OPS:
            reason = ("feed updates arrive exogenously through ingest_feed_update" if op == "ingest_feed_update"
                      else f"unknown browser op {op!r}; expected one of {list(OPS)}")
            return self._receipt(action, ok=False, outcome="err:op", error=reason,
                                 data={"browse_mode": SELF_BROWSE, "op": str(op)})
        handler = getattr(self, f"_do_{op}")
        with self._lock:
            before = self._state_hash()
            try:
                receipt = handler(actor_id, args)
            except BoundaryViolationError as exc:
                return self._receipt(action, ok=False, outcome="err:boundary", error=f"boundary: {exc}",
                                     data={"browse_mode": SELF_BROWSE, "op": op})
            except ValueError as exc:
                return self._receipt(action, ok=False, outcome="err:invalid", error=str(exc),
                                     data={"browse_mode": SELF_BROWSE, "op": op})
            if self._state_hash() != before:
                self._save()
            return receipt

    # -- convenience: invoke through the substrate with a required cause ---------

    def act(self, actor_id: str, op: str, args: Mapping[str, Any] | None = None, *,
            caused_by: Mapping[str, Any], target_ids: Sequence[str] = ()) -> WorldReceipt:
        """`SharedSubstrate.invoke_object(..., "self_browse", {"op": op, ...})`; a self-browse must name its cause."""
        if not isinstance(caused_by, Mapping) or not caused_by:
            raise ValueError("self-browsing requires a structured caused_by pointer")
        call = {**dict(args or {}), "op": op}
        refs = tuple(dict.fromkeys((*target_ids, *self._passthrough(call))))
        call.pop("target_ids", None)
        return self._substrate.invoke_object(actor_id, self._spec.id, ACTION, call, caused_by=dict(caused_by),
                                             target_ids=refs)

    # -- actions ---------------------------------------------------------------

    def _do_open_url(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        url = validate_web_url(args.get("url"))
        return self._navigate("open_url", actor_id, url, args, new_tab=True)

    def _do_open_local(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        raw = args.get("path", args.get("uri"))
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("open_local requires a path or file:// uri")
        return self._navigate("open_local", actor_id, raw, args, new_tab=True)

    def _do_follow_link(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        tab = self._tab(actor_id, args.get("tab_id"))
        href = args.get("href")
        if not isinstance(href, str) or not href.strip():
            raise ValueError("follow_link requires an href")
        target = urllib.parse.urljoin(tab["url"], href.strip())
        return self._navigate("follow_link", actor_id, target, args, new_tab=False, tab=tab)

    def _do_read_page(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        tab = self._tab(actor_id, args.get("tab_id"))
        return self._navigate("read_page", actor_id, tab["url"], args, new_tab=False, tab=tab, record_history=False)

    def _do_bookmark(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        if args.get("url"):
            url = self._canonical(str(args["url"]), self._space_of)
            title = str(args.get("title") or "")[:300]
        else:
            tab = self._tab(actor_id, args.get("tab_id"))
            url, title = tab["url"], tab["title"]
        added = all(b["url"] != url for b in _own(self._bookmarks, actor_id))
        if added:
            self._bookmarks.append({"url": url, "title": title, "ts": self._clock(), "actor_id": actor_id})
        return self._receipt(ACTION, ok=True, outcome="bookmark:added" if added else "bookmark:kept",
                             artifacts=(url,), changed=added,
                             data={"browse_mode": SELF_BROWSE, "op": "bookmark", "action_key": f"bookmark:{url}",
                                   "url": url, "canonical_uri": url, "title": title,
                                   "bookmarks": len(_own(self._bookmarks, actor_id))})

    def _do_close_tab(self, actor_id: str, args: dict[str, Any]) -> WorldReceipt:
        tab = self._tab(actor_id, args.get("tab_id"))
        self._tabs = [t for t in self._tabs if t["id"] != tab["id"]]
        left = _own(self._tabs, actor_id)
        if self._active.get(actor_id) == tab["id"]:
            del self._active[actor_id]
            if left:
                self._active[actor_id] = left[-1]["id"]
        return self._receipt(ACTION, ok=True, outcome="tab:closed", changed=True,
                             data={"browse_mode": SELF_BROWSE, "op": "close_tab", "action_key": "close_tab",
                                   "closed_tab": tab["id"], "url": tab["url"], "tabs": len(left)})

    # -- exogenous feed arrivals ----------------------------------------------

    def ingest_feed_update(self, feed_id: str, item: Mapping[str, Any], *, ts: float | None = None) -> WorldEvent:
        """Record one subscribed-feed arrival as an exogenous world event (never an agent action)."""
        fid = str(feed_id or "").strip()
        if not fid or not isinstance(item, Mapping):
            raise ValueError("ingest_feed_update requires a feed id and an item mapping")
        link = str(item.get("link") or item.get("url") or "").strip()
        if link:
            validate_web_url(link)
        item_id = str(item.get("id") or link or _sha(json.dumps(dict(item), sort_keys=True, default=str)))
        title = str(item.get("title") or "")[:300]
        summary = str(item.get("summary") or item.get("text") or "")[:TEXT_EXCERPT_CHARS]
        when = float(ts) if ts is not None else self._clock()
        with self._lock:
            feed = self._feeds.setdefault(fid, {"title": str(item.get("feed_title") or fid)[:120], "unread": 0,
                                                "last_item_id": "", "items": []})
            feed["unread"] += 1
            feed["last_item_id"] = item_id
            feed["items"] = [{"id": item_id, "title": title, "url": link, "ts": when}, *feed["items"]][:MAX_FEED_ITEMS]
            self._save()
        receipt = {"browse_mode": FEED_PUSH, "exogenous_kind": FEED_PUSH, "feed_id": fid, "item_id": item_id,
                   "url": link, "canonical_uri": link, "title": title, "text_excerpt": summary,
                   "published": str(item.get("published") or ""), "ts": when}
        return self._substrate.emit_event(WorldEvent(
            seq=0, ts=when, kind="object.exogenous", actor_id="", action="", source_id=self._spec.id,
            target_ids=(link,) if link else (), uris=(link,) if link else (),
            prev_state_key=f"feed:{fid}", outcome_key=f"item:{_sha(item_id, 8)}",
            unprocessed_delta=1.0, vis=self._spec.vis,
            caused_by={"kind": "exogenous", "ref_id": fid},
            payload={**receipt, "data": dict(receipt)},
        ))

    def ingest_feed_updates(self, items: Sequence[Mapping[str, Any]]) -> list[WorldEvent]:
        """Fold `FeedWatch.poll()` deltas in (each carries its `feed_id`)."""
        return [self.ingest_feed_update(str(it.get("feed_id") or ""), it) for it in items]

    # -- owner's read-only preview ----------------------------------------------

    def get_shared_preview(self, *, viewer: str = "owner", moment_id: str | None = None,
                           message_id: str | None = None, uri: str | None = None) -> dict[str, Any]:
        """Read-only metadata and plain-text snapshot of an artifact shared in a moment or message.

        Never opens a tab, writes history or state, emits an event or returns executable HTML.
        """
        source_kind, source_id = ("moment", moment_id) if moment_id else ("message", message_id)
        if not source_id and not uri:
            return {"ok": False, "error": "a moment_id, message_id or uri is required"}
        want = None
        if uri:
            try:
                want = canonical_local_uri(self._substrate, uri)
            except BoundaryViolationError as exc:
                return {"ok": False, "error": f"boundary: {exc}"}
        share, linked = None, []
        for ev in reversed(self._substrate.events_since(0)):
            sid = _share_id(ev, source_kind if source_id else None)
            if not sid or (source_id and sid[1] != source_id):
                continue
            if not is_visible_to(viewer, vis=ev.vis):
                continue
            locals_ = [u for u in (*ev.uris, *ev.target_ids) if u.startswith("file:")]
            if want is not None and want not in {self._canonical_or_none(u) for u in locals_}:
                continue
            if locals_:
                share, linked = ev, locals_
                source_kind, source_id = sid
                break
        if share is None:
            return {"ok": False, "error": "no visible share links an authorized local artifact"}
        try:
            canonical = want or canonical_local_uri(self._substrate, linked[0])
            path = self._substrate.resolve_uri(canonical)
            doc = self._read_local(path)
        except (BoundaryViolationError, OSError, ValueError) as exc:
            return {"ok": False, "error": f"unreadable artifact: {exc}"}
        opened = any(
            ev.kind == "object.invoked" and ev.source_id == self._spec.id and canonical in ev.uris
            and (ev.payload.get("data") or {}).get("browse_mode") == SELF_BROWSE and ev.payload.get("ok")
            for ev in self._substrate.events_since(0)
        )
        return {
            "ok": True, "source_kind": source_kind, "source_id": source_id, "canonical_uri": canonical,
            "title": doc["title"], "text_excerpt": doc["text"][:TEXT_EXCERPT_CHARS], "screenshot_uri": None,
            "preview_event_id": share.event_id, "opened_by_agent": opened, "mime": doc["mime"],
            "snapshot_mime": "text/plain; charset=utf-8", "headers": {"X-Content-Type-Options": "nosniff"},
            "captured_at": self._clock(),
        }

    # -- internals ---------------------------------------------------------------

    def _canonical(self, address: str, actor_id: str = "") -> str:
        address = address.strip()
        if urllib.parse.urlsplit(address).scheme in ("http", "https"):
            return validate_web_url(address)
        return canonical_local_uri(self._substrate, address, actor_id)

    def _canonical_or_none(self, address: str) -> str | None:
        try:
            return self._canonical(address)
        except (BoundaryViolationError, ValueError):
            return None

    def _read_local(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            raise ValueError(f"not a file: {path.name}")
        with path.open("rb") as fh:
            raw = fh.read(MAX_LOCAL_BYTES + 1)
        doc = read_document(raw[:MAX_LOCAL_BYTES], _mime_of(path))
        doc["truncated"] = len(raw) > MAX_LOCAL_BYTES
        return doc

    def _load_page(self, canonical: str) -> dict[str, Any]:
        if canonical.startswith("file:"):
            return self._read_local(self._substrate.resolve_uri(canonical, self._space_of))
        fetched = dict(self._fetch(canonical) or {})
        if not fetched.get("ok"):
            raise ValueError(f"fetch failed: {fetched.get('error') or 'unknown'} {fetched.get('detail') or ''}".strip())
        doc = read_document(bytes(fetched.get("raw_bytes") or b""), str(fetched.get("content_type") or "text/html"),
                            str(fetched.get("charset") or "utf-8"))
        final = str(fetched.get("final_url") or canonical)
        doc["final_url"] = validate_web_url(final)
        return doc

    def _navigate(self, op: str, actor_id: str, address: str, args: dict[str, Any], *, new_tab: bool,
                  tab: dict[str, Any] | None = None, record_history: bool = True) -> WorldReceipt:
        canonical = self._canonical(address, self._space_of)
        doc = self._load_page(canonical)
        canonical = doc.get("final_url") or canonical
        now = self._clock()
        if new_tab:
            tab = {"id": f"tab-{self._next_tab}", "url": canonical, "title": doc["title"], "actor_id": actor_id}
            self._next_tab += 1
            self._tabs.append(tab)
        else:
            assert tab is not None
            tab["url"], tab["title"] = canonical, doc["title"]
        self._active[actor_id] = tab["id"]
        if record_history:
            self._history = [*self._history, {"url": canonical, "title": doc["title"], "ts": now, "op": op,
                                              "actor_id": actor_id}][-MAX_HISTORY:]
        excerpt = doc["text"][:TEXT_EXCERPT_CHARS]
        data: dict[str, Any] = {
            "browse_mode": SELF_BROWSE, "op": op, "action_key": f"{op}:{canonical}", "url": canonical,
            "canonical_uri": canonical,
            "title": doc["title"], "text_excerpt": excerpt, "text_chars": len(doc["text"]), "mime": doc["mime"],
            "tab_id": tab["id"], "links": doc.get("links", [])[:50], "ts": now, USED: [canonical],
        }
        if self._content_dir is not None and doc["text"]:
            path = self._content_dir / f"{_sha(canonical)}-{_sha(doc['text'], 8)}.txt"
            if not path.exists():
                atomic_write(path, doc["text"])
            data["content_path"] = str(path)
        # The outcome is the page as read: a page that changes between visits is less controllable.
        return self._receipt(ACTION, ok=True, outcome=f"page:{_sha(canonical + _sha(doc['text']), 8)}", changed=True,
                             artifacts=(canonical,), data=data, ts=now)

    def _tab(self, actor_id: str, tab_id: Any) -> dict[str, Any]:
        wanted = tab_id or self._active.get(actor_id)
        for tab in _own(self._tabs, actor_id):
            if tab["id"] == wanted:
                return tab
        raise ValueError("no such tab" if tab_id else "no open tab")

    @staticmethod
    def _passthrough(args: Mapping[str, Any]) -> tuple[str, ...]:
        raw = args.get("target_ids") or ()
        if isinstance(raw, str):
            raw = (raw,)
        return tuple(str(t) for t in raw if str(t).strip())

    def _receipt(self, action: str, *, ok: bool, outcome: str, error: str = "", data: Mapping[str, Any] | None = None,
                 artifacts: Sequence[str] = (), changed: bool = False, ts: float | None = None) -> WorldReceipt:
        return WorldReceipt(ok=ok, object_id=self._spec.id, action=action, outcome_key=outcome,
                            delta_hash=self._state_hash() if changed else "", ts=ts if ts is not None else self._clock(),
                            artifacts=tuple(dict.fromkeys(artifacts)), error=error, data=dict(data or {}))

    def _state(self) -> dict[str, Any]:
        return {"schema": SCHEMA, "tabs": self._tabs, "active_tabs": self._active, "bookmarks": self._bookmarks,
                "history": self._history, "feeds": self._feeds, "next_tab": self._next_tab}

    def _state_hash(self) -> str:
        return hashlib.sha256(json.dumps(self._state(), sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def _save(self) -> None:
        if self._state_path is not None:
            atomic_write(self._state_path, json.dumps(self._state(), ensure_ascii=False, sort_keys=True, indent=1))

    def _load(self) -> None:
        assert self._state_path is not None
        raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        if raw.get("schema") != SCHEMA:
            raise ValueError(f"browser state must have schema {SCHEMA!r}")
        self._tabs = [dict(t) for t in raw.get("tabs", [])]
        self._active = dict(raw.get("active_tabs", {}))
        self._bookmarks = [dict(b) for b in raw.get("bookmarks", [])]
        self._history = [dict(h) for h in raw.get("history", [])]
        self._feeds = {str(k): dict(v) for k, v in raw.get("feeds", {}).items()}
        self._next_tab = int(raw.get("next_tab", len(self._tabs) + 1))


def _own(items: Sequence[dict[str, Any]], actor_id: str) -> list[dict[str, Any]]:
    """The items this actor made. One kept without its maker is nobody's."""
    return [item for item in items if actor_id and item.get("actor_id") == actor_id]


def _share_id(ev: WorldEvent, kind: str | None) -> tuple[str, str] | None:
    """(`moment` | `message`, id) when an event records sharing something in a moment or message."""
    payload = ev.payload or {}
    data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
    for name in ("moment", "message") if kind is None else (kind,):
        sid = payload.get(f"{name}_id") or data.get(f"{name}_id")
        if isinstance(sid, str) and sid:
            return name, sid
    return None
