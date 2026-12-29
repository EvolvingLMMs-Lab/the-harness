"""The browser: the pages it opened and its subscriptions, both contained in it.

A page is `/App/browser/<number>`, numbered from 1 in the order they were opened. What is on the web is outside the world and no
object; a page is what was got of it at one time, and is kept. A subscription is `/App/browser/<url>` (`subscription_name`), which is
never a number, and holds the last items its source has had, and who created it.

The programs `open`, `search`, `read`, `subscribe` and `unsubscribe` of the browser are for every object. To open or to
search creates a page and sends out what is asked for; what was got comes in later, and the page itself writes it down.

The browser sends out `OPEN`, with the content `{"url": text}`, and `SEARCH`, with `{"query": text}`; `object` is the page.
External events for it: `OPENED`, the page that `object` names was got, with the content `{"title": text or None, "text": text}`,
or for a search `{"results": [{"title": text, "url": text, "text": text}, ...]}`; `NOT_OPENED`, it was not, with
`{"reason": text}`; `SOURCE`, the source of the subscription that `object` names was looked at for the first time, or is of
another type than before, with the content `{"title": text or None, "type": text or None, "items": [item, ...]}`: the items are those it had
already, the earliest first, and none of them is new; `NEW_ITEM`, it has another item, which is the content; and `SUBSCRIBE` and
`UNSUBSCRIBE`, a participant did that, with the content that the program of that name is given. `KEPT`, which no participant can bring about,
has a subscription of an earlier world: the content is that of `SUBSCRIBE`, with its `creator`.

An item is `{"title": text, "url": text}`, with `"id"` if the source has a name for it, and `"summary"` and `"published"` if there are
any. Two items are the same if they have the same `id`, or the same `url` when they have none: a page that is subscribed to
is at the same URL each time it is another. With `SOURCE` an item can have the `"time"` it came, and the content `"seen"`, the ids of
items that came before these.
"""

from __future__ import annotations

import re
from typing import Any

from harness_agent.app.component import ANYONE, Component, having, mine, native, only, takes
from harness_agent.app.exchange import created_for, event_key, exchanged, participant_name, remembering
from harness_agent.world.parameters import A_PATH, A_TEXT, COUNTED, WHOLE, or_null, up_to

NAME = "browser"
OPEN = "open"
SEARCH = "search"
OPENED = "opened"
NOT_OPENED = "not opened"
SOURCE = "source"
NEW_ITEM = "new item"
SUBSCRIBE = "subscribe"
UNSUBSCRIBE = "unsubscribe"
KEPT = "kept"

# The states of a page, besides `OPENED` and `NOT_OPENED`.
OPENING = "opening"
SEARCHING = "searching"  # and then, as a page that is opened, `OPENED` or `NOT_OPENED`, which has the reason

READ = 10_000  # characters at once, if the reader does not say
READ_AT_MOST = 50_000
LISTED = 20  # pages or items at once, if the reader does not say
LISTED_AT_MOST = 100
ITEMS = 300  # that a subscription keeps, and as many that came are known

# What the programs take that several have.
URL = {"url": ("text", A_TEXT | {"format": "uri"})}
PART = {"start": ("the first character of the text, or the first result, counted from 0", or_null(COUNTED)),
        "limit": (f"how many at most, up to {READ_AT_MOST}; {READ} if not given", or_null(up_to(READ_AT_MOST)))}
LAST = {"before": ("only pages or items with a lower number than this", or_null(WHOLE)),
        "limit": (f"how many at most, up to {LISTED_AT_MOST}; {LISTED} if not given", or_null(up_to(LISTED_AT_MOST)))}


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


def _page(fields: dict[str, Any], browser: str) -> dict[str, Any]:
    return fields | having(
        read=(native("browser.page.read"), ANYONE), describe=(native("browser.page.describe"), ANYONE),
        settle=(native("browser.page.settle"), only(browser)))


def _subscription(fields: dict[str, Any], browser: str) -> dict[str, Any]:
    # `type` is None until the source was looked at. `gone` is how many items came before the first of `items`; `seen` is what
    # the items that came are known by.
    return fields | {"type": None, "items": [], "gone": 0, "seen": []} | having(
        read=(native("browser.subscription.read"), ANYONE), receive=(native("browser.subscription.receive"), only(browser)))


# Programs of the browser.


@takes(URL)
def _open(me: Any, arguments: dict[str, Any]) -> str:
    """Open a `url`. Gives the path of the page, which has nothing on it yet."""
    return _open_page(me, OPEN, {"url": _text(arguments, "url")}, {"title": None, "text": "", "state": OPENING})


@takes({"query": ("text", A_TEXT)})
def _search(me: Any, arguments: dict[str, Any]) -> str:
    """Search for a `query`. Gives the path of the page the results will be on."""
    return _open_page(me, SEARCH, {"query": _text(arguments, "query")}, {"results": [], "state": SEARCHING})


def _open_page(me: Any, kind: str, asked: dict[str, str], nothing: dict[str, Any]) -> str:
    own = me.content()
    number = own["pages"] + 1
    me.change(own | {"pages": number})
    me.create(str(number), _page(asked | nothing | {"time": me.time()}, me.id()))
    path = mine(me, str(number))
    me.send(exchanged(NAME, kind, content=asked, object=path))
    return path


@takes(optional={
    "page": ("the path of a page or a subscription, to read what is there; without it the last pages are listed", A_PATH),
    "start": (f"of a page: {PART['start'][0]}", PART["start"][1]),
    "before": (f"of a list: {LAST['before'][0]}", LAST["before"][1]),
    "limit": (f"how many at most: {READ} characters or results of a page if not given, or {LISTED} of a list", PART["limit"][1])})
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
    return {"pages": [{"page": mine(me, str(number))} | me.call(mine(me, str(number)), "describe") for number in numbers], "before": before,
            "subscriptions": [{"subscription": mine(me, subscription_name(url)), "url": url} for url in own["subscriptions"]]}


@takes(URL, {"title": ("what to call it; if not given, what the source calls itself", or_null(A_TEXT))})
def _subscribe(me: Any, arguments: dict[str, Any]) -> str:
    """Subscribe to a `url`. Gives the path of the subscription, of the one there is if there is one."""
    given, creator = _asked(me, arguments)
    _known(given, "url", "title")
    url, title = given["url"], given.get("title")
    if title is not None:
        _text(given, "title")
    name = subscription_name(url)
    if me.path(mine(me, name)) is None:
        own = me.content()
        me.change(own | {"subscriptions": [*own["subscriptions"], url]})
        me.create(name, _subscription({"url": url, "title": title, "creator": creator, "created": me.time()}, me.id()))
    elif title is not None:
        me.call(mine(me, name), "receive", {"kind": SUBSCRIBE, "content": {"title": title}})
    return mine(me, name)


@takes(URL)
def _unsubscribe(me: Any, arguments: dict[str, Any]) -> None:
    """Remove the subscription to a `url`, with its items."""
    given, _ = _asked(me, arguments)
    _known(given, "url")
    url = given["url"]
    me.remove(subscription_name(url))
    own = me.content()
    me.change(own | {"subscriptions": [other for other in own["subscriptions"] if other != url]})


def _receive(me: Any, value: dict[str, Any]) -> dict[str, Any] | None:
    """Take what an external event brought. Gives its kind and the page or the subscription, for a new item with its number as
    `item` and what `read` of the subscription takes to give it. For an item that came before it gives None."""
    kind = value["kind"]
    if kind == KEPT and value["participant"] is None:
        kept = dict(value["content"])
        return {"kind": kind, "object": me.call(me.path(), SUBSCRIBE, kept | {"participant": kept.pop("creator")})}
    if kind in (SUBSCRIBE, UNSUBSCRIBE):
        return {"kind": kind, "object": _participant_did(me, value)}
    if kind not in (OPENED, NOT_OPENED, SOURCE, NEW_ITEM):
        raise ValueError(f"nothing of the kind {kind!r} happens to the browser")
    path = _contained(me, value["object"])
    if kind in (OPENED, NOT_OPENED):
        me.call(path, "settle", {"state": kind, "content": value["content"]})
        return {"kind": kind, "object": path}
    number = me.call(path, "receive", {"kind": kind, "content": value["content"]})
    if kind == SOURCE:
        return {"kind": kind, "object": path}
    return None if number is None else {"kind": kind, "object": path, "item": number, "read": {"before": number + 1, "limit": 1}}


def _participant_did(me: Any, value: dict[str, Any]) -> str | None:
    """Do what a participant did by the program that every object calls. Gives the path of the subscription, of one that was
    removed the path it had, and None if this event created one that is gone."""
    kind, event = value["kind"], event_key(value)
    participant_name(value["participant"])  # it is one
    given = (value["content"] or {}) | {"participant": value["participant"]}
    if kind == UNSUBSCRIBE:
        path = me.path(mine(me, subscription_name(given.get("url"))))
        me.call(me.path(), kind, given)
        return path
    if name := created_for(me.content(), event):
        return me.path(mine(me, name))
    path = me.call(me.path(), kind, given)
    if event is not None:
        me.change(remembering(me.content(), event, path.rpartition("/")[2]))
    return path


def _asked(me: Any, arguments: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """What a program is given, and who asked for it: the object that calls, or the participant when it is the browser
    that calls, with an external event. From no other caller a participant is taken."""
    given, caller = dict(arguments), me.caller()
    if caller["id"] == me.id():
        return given, given.pop("participant")
    return given, {"object": caller["path"]}


def _contained(me: Any, given: Any) -> str:
    path = me.given_path(given)
    if path is None or not path.startswith(me.path() + "/"):
        raise ValueError(f"the browser contains no {given!r}")
    return path


# Programs of a page.


@takes()
def _describe_page(me: Any, _arguments: dict[str, Any]) -> dict[str, Any]:
    """What page it is, without what is on it: `url` and `title`, or the `query` that was searched for; the `state` and the `time`
    since when it is so, and for one that was not opened the `reason`."""
    return {name: value for name, value in me.content().items()
            if name in ("url", "title", "query", "time", "state", "reason")}


@takes(optional=PART)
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


def _settle(me: Any, arguments: dict[str, Any]) -> None:
    """Write down what was got, or why nothing was."""
    own, content = me.content(), arguments["content"]
    if own["state"] not in (OPENING, SEARCHING):
        raise ValueError(f"the page is not being opened: it is {own['state']}")
    if arguments["state"] == NOT_OPENED:
        got = {"reason": _text(content, "reason")}
    elif own["state"] == SEARCHING:
        got = {"results": [_result(one) for one in content["results"]]}
    else:
        got = {"title": content["title"], "text": content["text"]}
        if not isinstance(got["title"], (str, type(None))) or not isinstance(got["text"], str):
            raise ValueError("a page has a text, and a title or None")
    me.change(own | got | {"state": arguments["state"], "time": me.time()})


def _result(given: Any) -> dict[str, str]:
    found = {name: given[name] for name in ("title", "url", "text")}
    if not all(isinstance(value, str) for value in found.values()):
        raise ValueError("the title, the url and the text of a result are text")
    return found


# Programs of a subscription.


@takes(optional=LAST)
def _read_subscription(me: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    """What it is a subscription to, its `title` and `type` if they are known, who created it, and the last items, the earliest of
    them first, each with its `number` and the `time` it came; `limit` and `before` are as for the pages in `_read`."""
    own = me.content()
    gone = own.get("gone", 0)
    numbers, before = _last(gone + len(own["items"]), arguments, gone)
    return {name: own.get(name) for name in ("url", "title", "type", "creator")} | {
        "items": [{"number": number} | own["items"][number - gone - 1] for number in numbers], "before": before}


def _receive_from_source(me: Any, arguments: dict[str, Any]) -> int | None:
    """Write down what the browser hands on: the title it is given, what its source is and had, or a new item. Gives the number of
    the new item, None if it came before."""
    own, kind, content, number = me.content(), arguments["kind"], arguments["content"], None
    if kind == SUBSCRIBE:
        own |= {"title": content["title"]}
    elif kind == NEW_ITEM:
        own, number = _noted(own, _item(content), me.time())
        if number is None:
            return None
    else:
        own |= {"type": content["type"] and _text(content, "type"), "title": own.get("title") or content["title"] and _text(content, "title")}
        for given in content["items"]:
            time = given.get("time", me.time())
            if type(time) not in (int, float):
                raise ValueError("the time of an item is a number")
            own, _ = _noted(own, _item(given), min(time, me.time()))
        before = [known for known in content.get("seen", ()) if known not in _seen(own)]
        if not all(isinstance(known, str) for known in before):
            raise ValueError("what is seen are ids")
        own |= {"seen": [*before, *_seen(own)][-ITEMS:]}
    me.change(own)
    return number


def _seen(own: dict[str, Any]) -> list[str]:
    return own["seen"] if "seen" in own else [_known_by(item) for item in own["items"]]


def _known_by(item: dict[str, Any]) -> str:
    return item.get("id", item["url"])


def _item(given: dict[str, Any]) -> dict[str, str]:
    more = {name: given[name] for name in ("id", "summary", "published") if given.get(name)}
    if not all(isinstance(value, str) for value in more.values()):
        raise ValueError("the id, the summary and the published of an item are text")
    return {"title": _text(given, "title"), "url": _text(given, "url")} | more


def _noted(own: dict[str, Any], item: dict[str, str], time: float) -> tuple[dict[str, Any], int | None]:
    """The content of a subscription with an item that came at a time, and the number of it; None if it came before."""
    seen, gone = _seen(own), own.get("gone", 0)
    if _known_by(item) in seen:
        return own, None
    items = [*own["items"], item | {"time": time}]
    left_out = max(0, len(items) - ITEMS)
    return own | {"items": items[left_out:], "gone": gone + left_out, "seen": [*seen, _known_by(item)][-ITEMS:]}, gone + len(items)


# What was asked.


def _text(arguments: dict[str, Any], name: str) -> str:
    if not isinstance(arguments[name], str) or not arguments[name]:
        raise ValueError(f"the {name} is text and not empty")
    return arguments[name]


def _known(given: dict[str, Any], *known: str) -> None:
    if unknown := set(given) - set(known):
        raise ValueError(f"not among {', '.join(known)}: {', '.join(sorted(unknown))}")


def _numbers(arguments: dict[str, Any], **otherwise: int | None) -> list[Any]:
    """What is given under these names, or else these values."""
    _known(arguments, *otherwise)
    given = otherwise | {name: value for name, value in arguments.items() if value is not None}
    for name, value in given.items():
        if value is not None and type(value) is not int:
            raise ValueError(f"the {name} is a number")
    return [given[name] for name in otherwise]


def _last(count: int, arguments: dict[str, Any], gone: int = 0) -> tuple[range, int | None]:
    """The numbers of the last of so many things, counted from 1, of which the first `gone` are not there any more, and what to
    give as `before` for those that precede."""
    before, limit = _numbers(arguments, before=None, limit=LISTED)
    if not 1 <= limit <= LISTED_AT_MOST:
        raise ValueError(f"the limit is a number from 1 to {LISTED_AT_MOST}")
    end = count + 1 if before is None else max(gone + 1, min(before, count + 1))
    first = max(gone + 1, end - limit)
    return range(first, end), first if first > gone + 1 else None


BROWSER = Component(NAME, _browser, "receive", {
    "browser.open": _open,
    "browser.search": _search,
    "browser.read": _read,
    "browser.subscribe": _subscribe,
    "browser.unsubscribe": _unsubscribe,
    "browser.receive": _receive,
    "browser.page.describe": _describe_page,
    "browser.page.read": _read_page,
    "browser.page.settle": _settle,
    "browser.subscription.read": _read_subscription,
    "browser.subscription.receive": _receive_from_source,
}, open=("open", "search", "read", "subscribe", "unsubscribe"))
