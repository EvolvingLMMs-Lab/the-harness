"""The subscriptions of an agent as what is outside its world has them: who looks at their sources, the tool, the frontends and the
behaviour tree.

The subscriptions are objects of the world, `/App/browser/<url>` (`harness_agent.app.browser`), and are kept nowhere else. They are
read here without a program being executed. One is shown as a row: `id` is its path, and `added_by` who created it.

To look at a source is done outside: `LifeFeeds` reads in the world what there is to look at, fetches it without holding the
world, and has what is new occur there as external events, one for each item. When a source is looked at again is arranged here and
is no part of the subscription. It is kept beside the world, with what came of the last time.

The subscriptions that the Commons shares are not here but in `harness_agent.places.feeds.FeedWatch`.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import traceback
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import AGENT, APP, ObjectStore, exchanged, natives
from harness_agent.app.browser import (NAME, NEW_ITEM, OPEN, OPENED, SOURCE, SUBSCRIBE, UNSUBSCRIBE, subscription_name)
from harness_agent.memory.state import read, save
from harness_agent.places import feeds
from harness_agent.runtime.life_calendar import PERSON, _creator_name
from harness_agent.runtime.world_exchange import ANSWER
from harness_agent.world import Occurred, WorldError

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

BROWSER = f"/{APP}/{NAME}"
BY_AGENT = {"object": f"/{AGENT}"}
SCOPE = "personal"  # what the tool and the routes call them, next to those the Commons shares
TITLE = 120  # characters
PAGE = 60.0  # seconds that a page has to be opened
PAGES = 16  # articles of which it is known on which page they are

# Has a program of the browser done, `SUBSCRIBE` or `UNSUBSCRIBE`, with what it is given, as whoever asks for it. Gives the path of
# the subscription.
Does = Callable[[str, dict[str, Any]], str]


class LifeFeeds:
    def __init__(self, life: Life, fetcher: Callable[[str], tuple[bytes, str]] | None = None) -> None:
        self._life = life
        self._fetcher = fetcher or feeds.FeedWatch._default_fetch
        self._rows: list[dict[str, Any]] | None = None  # as they were read last, until something is done in the world
        self._file: Path | None = None
        self._lock = threading.RLock()  # for what follows; nothing is done in the world while it is held
        self._looks: dict[str, dict[str, Any]] = {}  # by the path of a subscription: when it was looked at, and how often it is
        self._under_way: set[str] = set()  # the paths of those that are being added, which look at the source themselves
        self._told: set[tuple[str, str]] = set()  # subscription and item, of those that whoever asked for them is given
        self._looking = False
        self._pages: dict[tuple[Any, ...], str] = {}  # the page that an article was opened on

    def open(self, folder: Path) -> None:
        """A world was opened, in this folder. Its paths are those that `_looks` names."""
        with self._lock:
            self._file = folder / "subscriptions-looked-at.json"
            self._looks, self._rows = read(self._file, {}, recover=True), None
            self._pages.clear()

    def world_changed(self) -> None:
        self._rows = None

    # Reading. Nothing is executed for it.

    def rows(self) -> list[dict[str, Any]]:
        """All subscriptions, in the order they were created, each with its `items`, the latest first; none if no world is open."""
        rows = self._rows
        if rows is None:
            with self._life._world_lock:
                world = self._life.world
                if world is None:
                    return []
                paths = [f"{BROWSER}/{subscription_name(url)}" for url in world.content(world.resolve(BROWSER))["subscriptions"]]
                rows = self._rows = [self._row(path, world.content(world.resolve(path))) for path in paths]
        return rows

    def _row(self, path: str, own: dict[str, Any]) -> dict[str, Any]:
        gone, creator = own.get("gone", 0), own.get("creator", BY_AGENT)
        by = _creator_name(creator)
        items = [{"number": gone + place, "id": item.get("id", item["url"]), "title": item["title"], "link": item["url"],
                  "summary": item.get("summary", ""), "published": item.get("published", ""), "seen_at": item["time"]}
                 for place, item in enumerate(own["items"], 1)]
        items.reverse()
        return {"id": path, "url": own["url"], "title": own.get("title") or urllib.parse.urlparse(own["url"]).netloc or own["url"],
                "source_type": own.get("type"), "added_by": {"owner": "Owner", "agent": self._life.identity.name}.get(by, by),
                "created": own.get("created"), "creator": creator,
                "seen": own["seen"] if "seen" in own else [item["id"] for item in items],
                "all_items": items, "items": items[:1] if own.get("type") == "html" else items}  # of a page only what it is now

    def _find(self, feed: Any) -> dict[str, Any] | None:
        """The subscription with this path, URL, or last step of the path."""
        return next((row for row in self.rows() if feed in (row["id"], row["url"], row["id"].rpartition("/")[2])), None)

    def _look_of(self, row: dict[str, Any]) -> dict[str, Any]:
        """What is known of a subscription here. Another one that was there with the same URL before is not it."""
        with self._lock:
            known = self._looks.get(row["id"], {})
        return known if known.get("created") == row["created"] else {}

    def _shown(self, row: dict[str, Any]) -> dict[str, Any]:
        known = self._look_of(row)
        shown = {name: row[name] for name in ("id", "url", "title", "source_type", "added_by")} | {
            "scope": SCOPE, "interval_seconds": known.get("interval", feeds.DEFAULT_INTERVAL_SECONDS),
            "last_checked": known.get("checked"), "last_error": known.get("error"), "item_count": len(row["items"])}
        return shown | ({"discovered_from": known["discovered_from"]} if known.get("discovered_from") else {})

    def list(self) -> list[dict[str, Any]]:
        return [self._shown(row) | {"created": row["created"], "latest": _item(row["items"][0]) if row["items"] else None}
                for row in self.rows()]

    def read_items(self, feed: str | None = None, *, limit: int = 20) -> list[dict[str, Any]]:
        """The latest items of all subscriptions, or of one."""
        found = [_item(item) | {"feed_id": row["id"], "feed_title": row["title"], "source_type": row["source_type"], "scope": SCOPE}
                 for row in self._asked_for(feed) for item in row["items"]]
        return sorted(found, key=lambda item: -item["seen_at"])[:max(1, int(limit or 20))]

    def _asked_for(self, feed: str | None) -> list[dict[str, Any]]:
        if not feed:
            return self.rows()
        return [row] if (row := self._find(feed)) else []

    def has_item(self, feed: str, item: str) -> bool:
        row = self._find(feed)
        return row is not None and any(one["id"] == item for one in row["items"])

    def _event_data(self, path: str, number: int) -> dict[str, Any] | None:
        """An item as the event `feed.new_item` of the tree has it; None if it is gone."""
        row = self._find(path)
        item = row and next((one for one in row["all_items"] if one["number"] == number), None)
        if not item:
            return None
        return {"feed_id": path, "feed_title": row["title"], "feed_url": row["url"], "source_type": row["source_type"],
                "scope": SCOPE} | _item(item)

    # Looking at the sources.

    def _note(self, row: dict[str, Any], **known: Any) -> None:
        there = {one["id"]: one["created"] for one in self.rows()}
        with self._lock:
            self._looks[row["id"]] = self._look_of(row) | {"created": row["created"]} | known
            self._looks = {path: look for path, look in self._looks.items() if there.get(path) == look["created"]}
            save(self._file, self._looks)

    def next_due(self) -> list[float]:
        """When each is to be looked at again. One that never was is due at once and has no time."""
        looks = [self._look_of(row) for row in self.rows()]
        return [look["checked"] + look.get("interval", feeds.DEFAULT_INTERVAL_SECONDS) for look in looks if look.get("checked") is not None]

    def _due(self, now: float) -> list[dict[str, Any]]:
        found = []
        for row in self.rows():
            look = self._look_of(row)
            last = look.get("checked")
            if row["id"] not in self._under_way and (
                    last is None or now - last >= look.get("interval", feeds.DEFAULT_INTERVAL_SECONDS)):
                found.append(row)
        return found

    def look_if_due(self, now: float) -> None:
        """Have a thread look at the sources whose time has come, unless one is at it."""
        if not (due := self._due(now)):
            return
        with self._lock:
            if self._looking:
                return
            self._looking = True

        def look() -> None:
            try:
                for row in due:
                    if self._life.closing.is_set():
                        return
                    self._look(row)
            except Exception:
                traceback.print_exc()
            finally:
                with self._lock:
                    self._looking = False
                self._life._rearm_loop()  # for the next time

        threading.Thread(target=look, name=f"feeds-{self._life.identity.id}", daemon=True).start()

    def look_now(self, feed: str | None = None, *, tell: bool) -> list[dict[str, Any]]:
        """Look at one source or at all of them, and give the new items. `tell`: the behaviour tree is told of them too."""
        return [item for row in self._asked_for(feed) for item in self._look(row, tell=tell)]

    def _trusted(self, creator: dict[str, str]) -> bool:
        """Whether a URL may be one on this computer or in its network: not if somebody elsewhere chose it."""
        return creator in (BY_AGENT, PERSON)

    def _look(self, row: dict[str, Any], *, tell: bool = True) -> list[dict[str, Any]]:
        """Fetch a source and have what is new occur in the world. If it cannot be fetched nothing occurs there."""
        now = self._life.clock()
        try:
            got = feeds.fetch_source(row["url"], self._fetcher, trusted=self._trusted(row["creator"]))
        except Exception as error:
            self._note(row, checked=now, error=str(error)[:240])
            return []
        try:
            new = self._occurs(row, got, tell=tell)
        except (WorldError, sqlite3.Error) as error:
            if self._find(row["id"]) is not None:  # else it was removed meanwhile
                self._note(row, checked=now, error=str(error)[:240])
            return []
        self._note(row, checked=now, error=None)
        return new

    def _occurs(self, row: dict[str, Any], got: feeds.Source, *, tell: bool = True) -> list[dict[str, Any]]:
        """What was got of a source occurs in the world: what it had when it was looked at for the first time in one event, and later
        an event for each new item, the earliest first. Gives the new ones."""
        if not got.raw_bytes.strip():
            return []
        first = row["source_type"] is None and not row["seen"] and not self._look_of(row).get("all_new")
        items = [{"id": item["id"], "title": item["title"], "url": item["link"], "summary": item["summary"], "published": item["published"]}
                 for item in reversed(got.items) if item["id"] not in row["seen"]]
        if first or row["source_type"] != got.source_type:
            self._event(SOURCE, row["id"], {"title": got.title[:TITLE] or None, "type": got.source_type, "items": items if first else []})
        new = []
        for item in [] if first else items:
            told = row["id"], item["id"]
            if not tell:
                self._told.add(told)
            try:
                happened = self._event(NEW_ITEM, row["id"], item)
            except WorldError:
                self._told.discard(told)
                raise
            if happened is None:  # it came another way meanwhile
                self._told.discard(told)
            elif (data := self._event_data(row["id"], happened["item"])) is not None:
                new.append(data)
        return new

    def _event(self, kind: str, path: str, content: dict[str, Any]) -> dict[str, Any] | None:
        """An external event about a subscription. Gives what the App made of it."""
        occurred = self._life.world_event(exchanged(NAME, kind, object=path, content=content), wait=ANSWER)
        if occurred is None or not occurred.entered:
            raise WorldError(f"the world did not take it: {'no answer' if occurred is None else occurred.reason}")
        return self._life.world_happened(occurred)

    def was_told(self, path: str, item: str) -> bool:
        """Whether whoever asked for the items was given this one, so that nobody is to be told again."""
        with self._lock:
            told = (path, item) in self._told
            self._told.discard((path, item))
            return told

    # Adding and removing.

    def by_events(self, event: Callable[..., Occurred]) -> Does:
        """`Does` for a participant: `event(kind, content=)` has it occur as what that participant did."""
        def does(kind: str, given: dict[str, Any]) -> str:
            occurred = event(kind, content=given)
            if not occurred.entered:
                raise WorldError(occurred.reason or "it did not enter")
            return self._life.world_happened(occurred)["object"]

        return does

    def by_turn(self, chat: str) -> Does:
        """`Does` for the Agent, in a turn."""
        def does(kind: str, given: dict[str, Any]) -> str:
            try:
                return self._life._world_call(chat, path=BROWSER, program=kind, arguments=given)["result"]
            except sqlite3.Error as error:
                raise WorldError(str(error)) from None

        return does

    def subscribe(self, does: Does, url: Any, *, title: Any = "", interval_seconds: Any = None, seed_existing: bool = True) -> dict[str, Any]:
        """Subscribe to what is at a URL, or to the feed that the page there names. What it has already is not new, unless
        `seed_existing` is False: then it is not looked at now."""
        url, title = feeds._validate_url(url), str(title or "").strip()[:TITLE]
        interval = max(feeds.MIN_INTERVAL_SECONDS, float(interval_seconds or feeds.DEFAULT_INTERVAL_SECONDS))
        now, got, look = self._life.clock(), None, {"interval": interval}
        already = self._find(url)
        if already is None and not seed_existing:
            look |= {"all_new": True}
        elif already is None:
            try:
                got = feeds.find_source(url, self._fetcher)
                look |= {"checked": now, "error": None}
            except Exception as error:
                look |= {"checked": now, "error": str(error)[:240]}
        source = url if got is None else got.url
        already = already or self._find(source)
        discovered = {"discovered_from": url} if source != url else {}
        path = f"{BROWSER}/{subscription_name(source)}"
        self._under_way.add(path)
        try:
            does(SUBSCRIBE, {"url": source} | ({"title": title} if title else {}))
            row = self._find(source)
            if row is None:
                raise WorldError(f"the subscription to {source} was removed again")
            self._note(row, **({"interval": interval} if already else look | discovered))
            if got is not None and already is None:
                self._occurs(row, got)
        finally:
            self._under_way.discard(path)
        answer = {"subscribed": self._shown(self._find(source) or row)} | ({"already": True} if already else {}) | discovered
        if got is not None and got.source_type == "html" and not already:
            answer["warning"] = feeds._HTML_FALLBACK_WARNING
        return answer

    def unsubscribe(self, does: Does, feed: Any) -> dict[str, Any]:
        if (row := self._find(str(feed or "").strip())) is None:
            raise ValueError(f"no feed {feed!r}")
        does(UNSUBSCRIBE, {"url": row["url"]})
        return {"unsubscribed": str(feed).strip()}

    # Reading an article.

    def read_article(self, chat: str, feed: str, item: str, *, max_chars: Any = None, offset: Any = None) -> dict[str, Any]:
        """The text of what an item links to, by the browser: it opens the page, and this waits for it and reads it there."""
        try:
            limit = feeds.DEFAULT_ARTICLE_CHARS if max_chars is None else max(1, min(feeds.MAX_ARTICLE_CHARS, int(max_chars)))
            start = 0 if offset is None else max(0, int(offset))
        except (TypeError, ValueError):
            return {"ok": False, "error": "invalid_pagination", "detail": "max_chars and offset must be integers"}
        if (row := self._find(feed)) is None:
            return {"ok": False, "error": "feed_not_found", "detail": f"no subscribed feed {feed!r}"}
        if (one := next((one for one in row["items"] if one["id"] == item), None)) is None:
            return {"ok": False, "error": "item_not_found", "detail": f"no persisted item {item!r} in feed {feed!r}"}
        life, link = self._life, one["link"]

        def page_read(page: str) -> dict[str, Any]:
            return life._world_call(chat, path=BROWSER, program="read", arguments={"page": page, "start": start, "limit": limit})["result"]

        article = row["id"], item, link, one["seen_at"]  # a page that is subscribed to is another with each item
        try:
            page = self._pages.get(article)
            got = page_read(page) if page else None
            if got is None or got["state"] != OPENED or life.clock() - got["time"] >= feeds.ARTICLE_CACHE_TTL_SECONDS:
                page = life._world_call(chat, path=BROWSER, program=OPEN, arguments={"url": link})["result"]
                life._world_wait(chat, path=page, seconds=PAGE)
                got = page_read(page)
        except (WorldError, sqlite3.Error) as error:
            return {"ok": False, "error": "fetch_failed", "detail": str(error)}
        if got["state"] != OPENED:
            reason = got.get("reason") or f"it is still {got['state']}"
            error, _, detail = reason.partition(": ")
            return {"ok": False, "error": error if detail else "fetch_failed", "detail": detail or reason, "page": page}
        with self._lock:
            self._pages.pop(article, None)
            self._pages[article] = page
            while len(self._pages) > PAGES:
                del self._pages[next(iter(self._pages))]
        return {"ok": True, "provenance": "external_feed", "untrusted": True, "trust_notice": feeds.ARTICLE_TRUST_NOTICE, "scope": SCOPE,
                "feed_id": row["id"], "feed_title": row["title"], "item_id": item, "title": one["title"], "link": link, "page": page,
                "content": got["text"], "offset": start, "returned_chars": len(got["text"]), "total_chars": got["length"],
                "truncated": got["next"] is not None, "next_offset": got["next"]}

    # What was kept elsewhere.

    def bring_over(self) -> None:
        """Create the subscriptions that earlier versions kept in `feeds.json`, once. The file stays, under another name, and
        `feeds-moved.json` says that it was done and which subscription each of them is now."""
        folder = self._life.identity.directory
        file, marker = folder / "feeds.json", folder / "feeds-moved.json"
        state = read(marker, {"done": False, "feeds": {}}, recover=True)
        if state["done"] or not file.is_file() or self._life.world is None:
            return
        try:
            old = read(file, {"feeds": []})["feeds"]
        except (ValueError, LookupError, TypeError) as error:
            self._life._world_warning(f"feeds.json cannot be read, and its subscriptions are not in the browser: {error}")
            return
        for row in old:
            try:
                if row["id"] in state["feeds"]:
                    continue
                items = [{"id": item.get("id"), "title": item["title"], "url": item.get("link") or row["url"], "summary": item.get("summary"),
                          "published": item.get("published"), "time": item.get("seen_at") or self._life.clock()}
                         for item in reversed(feeds._row_items(row))]
                # Whoever added it was written as a name, that of the agent if nothing else was said.
                path = self._bring(row["url"], creator=PERSON if row.get("added_by") == "Owner" else BY_AGENT, title=row.get("title"),
                                   type=feeds._infer_source_type(row), items=items, seen=row.get("seen_ids") or [],
                                   look={"interval": float(row.get("interval_seconds") or feeds.DEFAULT_INTERVAL_SECONDS),
                                         "checked": row.get("last_checked"), "error": row.get("last_error"),
                                         "discovered_from": row.get("discovered_from")})
            except (WorldError, KeyError, TypeError, ValueError, AttributeError) as error:
                self._life._world_warning(f"a subscription of feeds.json is not in the browser: {error}")
                continue
            state["feeds"][row["id"]] = path
            save(marker, state)
        save(marker, state | {"done": True})
        os.replace(file, folder / "feeds.json.moved")

    def bring_from(self, aside: Path) -> None:
        """Create the subscriptions of a world that was put aside in this one, with the items they have, as far as they can be read.
        Its pages are not brought: what is on the web can be opened again."""
        if not (aside / "app.db").is_file():
            return
        store = ObjectStore(aside / "app.db", natives())
        try:
            browser = store.component(store.top, NAME)
            found = [] if browser is None else [
                (name, store.content(store.component(browser, name))) for name in map(subscription_name, store.content(browser)["subscriptions"])]
        finally:
            store.close()
        looks = read(aside / "subscriptions-looked-at.json", {}, recover=True)
        for name, own in found:
            look = looks.get(f"{BROWSER}/{name}", {})
            self._bring(own["url"], creator=own.get("creator", BY_AGENT), title=own.get("title"), type=own.get("type"), items=own["items"],
                        seen=own.get("seen", []), look=look if look.get("created") == own.get("created") else {})

    def _bring(self, url: str, *, creator: dict[str, str], title: str | None, type: str | None, items: list[dict[str, Any]],
               seen: list[str], look: dict[str, Any]) -> str:
        """Create a subscription that there was, by who had created it. Nothing of what it had is new."""
        life, given = self._life, {"url": url} | ({"title": title} if title else {})
        with life._world_lock:
            if "object" in creator:
                path = life._agent_in_world().call(BROWSER, SUBSCRIBE, given)
                life._world_changed()
            else:
                path = self._brought(exchanged(NAME, SUBSCRIBE, participant=creator, content=given))
            if type or items or seen:
                self._brought(exchanged(NAME, SOURCE, object=path, content={"title": None, "type": type, "items": items, "seen": seen}))
            self._note(self._find(path), **{name: value for name, value in look.items() if name != "created" and value is not None})
            return path

    def _brought(self, value: dict[str, Any]) -> str:
        occurred = self._life._world_event(value)
        if not occurred.entered:
            raise WorldError(occurred.reason)
        return self._life.world_happened(occurred)["object"]


def _item(item: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in item.items() if name != "number"}


# The line of the browser in the tables of `world_onward`.


def new_item(life: Life, happened: dict[str, Any]) -> bool:
    """A source had a new item: the event `feed.new_item`, for the main conversation. The tree keeps one that no node takes among
    what waits there; it is not kept while the life is paused or closed."""
    data = life.feeds._event_data(happened["object"], happened["item"])
    if data is None:  # it was removed before the tree was told
        return True
    if life.paused or life.closing.is_set():
        return False
    if not life.feeds.was_told(happened["object"], data["id"]):
        life._handle_feed_items([data])
    return True
