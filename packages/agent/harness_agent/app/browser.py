"""The browser: the pages it opened and its subscriptions, both contained in it.

A page is `/App/browser/<number>`, numbered from 1 in the order they were opened. What is on the web is outside the world and no
object; a page is what was fetched of it at one time, and is kept. A subscription is `/App/browser/<url>` (`subscription_name`), which is
never a number, and holds the items its source has had so far.

The programs `open`, `search`, `read`, `subscribe` and `unsubscribe` of the browser are for every object. The functions
that fetch and search are given by the code that opens the world (`natives_with`); this file has none.

External event for the browser: `NEW_ITEM`, the source of the subscription at the path `object` has an item, whose
`title` and `url` are the content. The browser sends out nothing.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from typing import Any

from harness_agent.app.component import ANYONE, Component, having, native, only
from harness_agent.world.backends import Native

NAME = "browser"
NEW_ITEM = "new item"

# The states of a page.
FETCHED = "fetched"
FAILED = "failed"  # nothing was got; the page has the reason

BEGINNING = 2_000  # characters of a page that opening it gives
READ = 10_000  # characters at once, if the reader does not say
READ_AT_MOST = 50_000
LISTED = 20  # pages or items at once, if the reader does not say
LISTED_AT_MOST = 100

Fetch = Callable[[str], tuple[str, str]]
Search = Callable[[str], list[dict[str, Any]]]


def natives_with(fetch: Fetch | None = None, search: Search | None = None) -> dict[str, Native]:
    """The native programs that reach outside the world, for `ObjectStore(file, natives() | natives_with(...))`.

    `fetch(url)` gives the title and the text of what is there. `search(query)` gives the results, each named fields
    with `title`, `url` and `text`. Either raises what went wrong. Without one, the program that needs it fails. The
    world is held while they are at work, so they should take a limited time.
    """
    return {"browser.open": partial(_open, fetch), "browser.search": partial(_search, search)}


def subscription_name(url: Any) -> str:
    """The name of the subscription to a URL: the URL with `%` and `/` written as `%25` and `%2F`. Two URLs never
    have the same one."""
    if not isinstance(url, str) or not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:.", url):
        raise ValueError(f"a subscription is to a URL, not {url!r}")
    return url.replace("%", "%25").replace("/", "%2F")


def _browser(app: str) -> dict[str, Any]:
    return {"pages": 0, "subscriptions": []} | having(
        open=(native("browser.open"), ANYONE), search=(native("browser.search"), ANYONE), read=(native("browser.read"), ANYONE),
        subscribe=(native("browser.subscribe"), ANYONE), unsubscribe=(native("browser.unsubscribe"), ANYONE),
        receive=(native("browser.receive"), only(app)))


def _page(fields: dict[str, Any]) -> dict[str, Any]:
    return fields | having(read=(native("browser.page.read"), ANYONE), describe=(native("browser.page.describe"), ANYONE))


def _subscription(url: str, browser: str) -> dict[str, Any]:
    return {"url": url, "items": []} | having(
        read=(native("browser.subscription.read"), ANYONE), receive=(native("browser.subscription.receive"), only(browser)))


# Programs of the browser.


def _open(fetch: Fetch | None, me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Open a `url`. Gives the path of the page and its beginning, as `_read_page` does."""
    url = _text(arguments, "url")
    if fetch is None:
        raise ValueError("this browser was given nothing to fetch pages with")

    def got() -> dict[str, Any]:
        title, text = fetch(url)
        return {"title": title, "text": text}

    return _open_page(me, {"url": url}, {"title": None, "text": ""}, got)


def _search(search: Search | None, me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Search for a `query`. Gives the path of a page with the `results` and its beginning."""
    query = _text(arguments, "query")
    if search is None:
        raise ValueError("this browser was given nothing to search with")
    return _open_page(me, {"query": query}, {"results": []}, lambda: {"results": search(query)})


def _open_page(me: Any, asked: dict[str, str], nothing: dict[str, Any], get: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        got = get() | {"state": FETCHED}
    except Exception as err:
        got = nothing | {"state": FAILED, "reason": str(err) or type(err).__name__}
    own = me.content()
    number = own["pages"] + 1
    me.change(own | {"pages": number})
    me.create(str(number), _page(asked | got | {"time": me.time()}))
    return {"page": me.path(str(number))} | me.call(str(number), "read", {"limit": BEGINNING})


def _read(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """Read the `page` at a path; the rest is as for `_read_page`, or for `_read_subscription` if a subscription is
    there. Without a page this gives the pages opened last, the
    earliest of them first, without what is on them, and the subscriptions: at most `limit` pages, and only those with a
    lower number than `before`. `before` in the result is what to give for those that precede, None if there are no
    more."""
    if "page" in arguments:
        asked = dict(arguments)
        return me.call(_contained(me, asked.pop("page")), "read", asked)
    own = me.content()
    numbers, before = _last(own["pages"], arguments)
    return {"pages": [{"page": me.path(str(number))} | me.call(str(number), "describe") for number in numbers], "before": before,
            "subscriptions": [{"subscription": me.path(subscription_name(url)), "url": url} for url in own["subscriptions"]]}


def _subscribe(me: Any, arguments: dict[str, Any]) -> str:
    """Subscribe to a `url`. Gives the path of the subscription, of the one there is if there is one."""
    url = arguments["url"]
    name = subscription_name(url)
    if me.path(name) is None:
        own = me.content()
        me.change(own | {"subscriptions": [*own["subscriptions"], url]})
        me.create(name, _subscription(url, me.id()))
    return me.path(name)


def _unsubscribe(me: Any, arguments: dict[str, Any]) -> None:
    """Remove the subscription to a `url`, with its items."""
    url = arguments["url"]
    me.remove(subscription_name(url))
    own = me.content()
    me.change(own | {"subscriptions": [other for other in own["subscriptions"] if other != url]})


def _receive(me: Any, value: dict[str, Any]) -> None:
    """Take what an external event brought."""
    if value["kind"] != NEW_ITEM:
        raise ValueError(f"nothing of the kind {value['kind']!r} happens to the browser")
    me.call(_contained(me, value["object"]), "receive", value["content"])


def _contained(me: Any, given: Any) -> str:
    path = me.path(given)
    if path is None or not path.startswith(me.path() + "/"):
        raise ValueError(f"the browser contains no {given!r}")
    return path


# Programs of a page.


def _describe_page(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """What page it is, without what is on it: `url` and `title`, or the `query` that was searched for; the `time` it was
    fetched, the `state`, and for one that failed the `reason`."""
    return {name: value for name, value in me.content().items()
            if name in ("url", "title", "query", "time", "state", "reason")}


def _read_page(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """What `_describe_page` gives and a part of the `text`, or of the `results` of a search: at most `limit` characters
    or results from the one with the number `start` on, the first being 0. `length` is how many there are, and `next`
    the `start` of what follows, None if nothing does."""
    start, limit = _numbers(arguments, start=0, limit=READ)
    if start < 0 or not 1 <= limit <= READ_AT_MOST:
        raise ValueError(f"the start is 0 or more, and the limit a number from 1 to {READ_AT_MOST}")
    own = me.content()
    what = "results" if "results" in own else "text"
    end = start + limit
    return _describe_page(me, {}) | {what: own[what][start:end], "length": len(own[what]),
                                     "next": end if end < len(own[what]) else None}


# Programs of a subscription.


def _read_subscription(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """The last items, the earliest of them first, each with its `number`, `title`, `url` and the `time` it came;
    `limit` and `before` are as for the pages in `_read`."""
    own = me.content()
    numbers, before = _last(len(own["items"]), arguments)
    return {"url": own["url"], "items": [{"number": number} | own["items"][number - 1] for number in numbers], "before": before}


def _receive_item(me: Any, arguments: dict[str, Any]) -> None:
    """Note an item, unless one with its `url` has come before."""
    item = {"title": _text(arguments, "title"), "url": _text(arguments, "url"), "time": me.time()}
    own = me.content()
    if all(seen["url"] != item["url"] for seen in own["items"]):
        me.change(own | {"items": [*own["items"], item]})


# What was asked.


def _text(arguments: dict[str, Any], name: str) -> str:
    if not isinstance(arguments[name], str) or not arguments[name]:
        raise ValueError(f"the {name} is text and not empty")
    return arguments[name]


def _numbers(arguments: dict[str, Any], **otherwise: int | None) -> list[Any]:
    """What is given under these names, or else these values."""
    if unknown := set(arguments) - set(otherwise):
        raise ValueError(f"nothing is read by {', '.join(sorted(unknown))}")
    given = otherwise | {name: value for name, value in arguments.items() if value is not None}
    for name, value in given.items():
        if value is not None and type(value) is not int:
            raise ValueError(f"the {name} is a number")
    return [given[name] for name in otherwise]


def _last(count: int, arguments: dict[str, Any]) -> tuple[range, int | None]:
    """The numbers of the last of so many things, counted from 1, and what to give as `before` for those that precede."""
    before, limit = _numbers(arguments, before=None, limit=LISTED)
    if not 1 <= limit <= LISTED_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {LISTED_AT_MOST}")
    end = count + 1 if before is None else max(1, min(before, count + 1))
    first = max(1, end - limit)
    return range(first, end), first if first > 1 else None


BROWSER = Component(NAME, _browser, "receive", natives_with() | {
    "browser.read": _read,
    "browser.subscribe": _subscribe,
    "browser.unsubscribe": _unsubscribe,
    "browser.receive": _receive,
    "browser.page.describe": _describe_page,
    "browser.page.read": _read_page,
    "browser.subscription.read": _read_subscription,
    "browser.subscription.receive": _receive_item,
})
