"""Ghost Bot v2 seed objects: the five ambient things a personal world starts with.

Every seed is an ordinary `OpenObjectSpec`. It reaches the world through
`OpenObjectRegistry.create -> test -> mount` like an object an agent builds for itself,
and everything that happens to it afterwards (expiry, staleness from a moved reference,
exposure to whoever may see it, refusal across `vis`) is the work of the five kernel
rules. This module adds no rule and no engine kind; what it contributes is data: payload
shapes, sandboxed 0-LLM actions and declarative views.

Conventions shared by the seeds
-------------------------------
* Object id: `"<seed name>@<owner>"`. `SEED_OBJECT_IDS` are the seed names; two agents in
  one world each get their own five objects.
* `vis` strings map onto the kernel lattice in `resolve_vis`: `"private"` is the owner
  alone, `"public"` is `"*"`, `"members:a,b"` is the named actors plus the owner.
* Reading follows `vis`. Changing a seed takes the owner or an actor `vis` names; being
  able to see a public object does not let a stranger rewrite it. The exceptions are the
  social gestures of the moments stream (react, bookmark), open to whoever sees it.
* A sandboxed action has no clock. Time reaches it as the optional `now` argument and as
  the kernel's `expired_at` receipt; the object keeps the latest it has seen in `clock`.
* Lists kept in a payload are bounded (`MAX_ITEMS`), so the world state stays bounded.
* Each payload carries a cursor named after the argument its actions take (`item_id`,
  `name`, `seq`, `post_id`, `cid`): the one thing the object is about right now. A
  declarative rule that reacts to the object reads its argument there.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

from harness_agent.places.open_objects import ActionSpec, OpenObjectRegistry, OpenObjectSpec
from harness_agent.places.world_kernel import PUBLIC_VIS, Entity, WorldKernel

SEED_OBJECT_IDS: tuple[str, ...] = (
    "seed.web_feed",
    "seed.workbench",
    "seed.direct_chat",
    "seed.moments_stream",
    "seed.calendar",
)
SEED_CAP = frozenset({"read", "reversible"})
MAX_ITEMS = 200
MAX_TEXT = 4000
MAX_REFS = 16


class SeedBootstrapError(RuntimeError):
    """A seed could not be brought into the world; `detail` is what the kernel or registry answered."""

    def __init__(self, message: str, detail: Any = None) -> None:
        super().__init__(message)
        self.detail = detail


def seed_object_id(name: str, owner: str) -> str:
    """The world id of `owner`'s instance of the seed called `name`."""
    return f"{name}@{owner}"


def resolve_vis(vis: str, owner: str) -> tuple[str, ...]:
    """Map a seed `vis` string onto the kernel's visibility lattice."""
    if not isinstance(vis, str):
        raise ValueError("vis must be 'private', 'public' or 'members:<ids>'")
    label = vis.strip()
    if label == "private":
        return (owner,)
    if label == "public":
        return (PUBLIC_VIS,)
    if label.startswith("members:"):
        members = {part.strip() for part in label[len("members:"):].split(",")}
        members.discard("")
        if PUBLIC_VIS in members:
            raise ValueError("members cannot name the public token; use vis='public'")
        if not members:
            raise ValueError("members:<ids> names at least one actor")
        return tuple(sorted(members | {owner}))
    raise ValueError(f"unknown vis {vis!r}: use 'private', 'public' or 'members:<ids>'")


def _owner(owner: str) -> str:
    if not isinstance(owner, str) or not owner.strip() or owner.strip() == PUBLIC_VIS:
        raise ValueError("owner must be a non-empty actor id")
    return owner.strip()


def _code(body: str) -> str:
    source = _COMMON + body
    for token, value in (("@MAX_ITEMS@", MAX_ITEMS), ("@MAX_TEXT@", MAX_TEXT), ("@MAX_REFS@", MAX_REFS)):
        source = source.replace(token, str(value))
    return source


def _actions(*specs: tuple[str, str, float, str]) -> dict[str, ActionSpec]:
    return {
        name: ActionSpec(name=name, effect=effect, cost=cost, code=_code(body))
        for name, effect, cost, body in specs
    }


# ---------------------------------------------------------------------------------------
# Sandboxed action source. Each action is one self-contained program: the helpers below
# are prepended to every `run`, because an action sees nothing but its own source.
# ---------------------------------------------------------------------------------------

_COMMON = '''
def text(value, name, limit, empty_ok):
    if not isinstance(value, str):
        raise ValueError(name + " must be a string")
    if not empty_ok and not value.strip():
        raise ValueError(name + " must not be empty")
    if len(value) > limit:
        raise ValueError(name + " is longer than " + str(limit) + " characters")
    return value


def number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(name + " must be a number")
    value = float(value)
    if value != value or abs(value) == float("inf"):
        raise ValueError(name + " must be finite")
    return value


def id_list(value, name):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > @MAX_REFS@:
        raise ValueError(name + " must be a list of at most @MAX_REFS@ entity ids")
    return sorted({text(item, name, 200, False) for item in value})


def may_change(ctx):
    actor = ctx["actor_id"]
    return actor == ctx["owner"] or actor in ctx["vis"]


def require_change(ctx):
    if not may_change(ctx):
        raise ValueError("only the owner or a named member changes this object")


def known_clock(payload, args):
    clock = payload.get("clock")
    seen = [payload.get("expired_at")]
    if args.get("now") is not None:
        seen.append(number(args["now"], "now"))
    for moment in seen:
        if isinstance(moment, (int, float)) and not isinstance(moment, bool):
            if clock is None or moment > clock:
                clock = float(moment)
    return clock


def settled(state, ctx, out, idle):
    payload = state["payload"]
    patch = out["payload_patch"]
    for key in patch:
        if key not in idle and (key not in payload or payload[key] != patch[key]):
            return out
    if out.get("state", ctx["entity_state"]) != ctx["entity_state"]:
        return out
    if "refs" in out and sorted(out["refs"]) != sorted(ctx["refs"]):
        return out
    out["result"]["unchanged"] = True
    return {"result": out["result"]}
'''

# -- web feed ---------------------------------------------------------------------------

_FEED_COMMON = '''
def settle(items, clock):
    live = []
    for item in items:
        due = item.get("expires_at")
        if not item["read"] and due is not None and clock is not None and due <= clock:
            item["expired"] = True
        if not item["read"] and not item.get("expired"):
            live.append(item)
    dues = [item["expires_at"] for item in live if item.get("expires_at") is not None]
    return live, (min(dues) if dues else None)


def trim(items):
    extra = len(items) - @MAX_ITEMS@
    kept = []
    for item in items:
        if extra > 0 and (item["read"] or item.get("expired")):
            extra -= 1
        else:
            kept.append(item)
    return kept[extra:] if extra > 0 else kept


def outcome(payload, items, clock, result):
    settle(items, clock)
    items = trim(items)
    live, due = settle(items, clock)
    dated = [item for item in live if item.get("expires_at") is not None]
    focus = min(dated, key=lambda item: item["expires_at"]) if dated else (live[0] if live else None)
    result["unread"] = len(live)
    return {
        "payload_patch": {"items": items, "clock": clock, "unread": len(live),
                          "item_id": None if focus is None else focus["id"],
                          "next_seq": payload.get("next_seq", 1) + 1},
        "state": "unread" if live else "ok",
        "expires_at": due,
        "result": result,
    }
'''

_FEED_INGEST = _FEED_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    payload = state["payload"]
    clock = known_clock(payload, args)
    item_id = text(args.get("item_id"), "item_id", 200, False)
    title = text(args.get("title"), "title", 500, False)
    body = text(args.get("body", ""), "body", @MAX_TEXT@, True)
    due = None
    if args.get("ttl_s") is not None:
        ttl = number(args["ttl_s"], "ttl_s")
        if ttl <= 0:
            raise ValueError("ttl_s must be positive")
        if clock is None:
            raise ValueError("ttl_s needs a clock: pass now")
        due = clock + ttl
    fresh = {"id": item_id, "title": title, "body": body, "at": clock, "expires_at": due,
             "read": False, "seq": payload.get("next_seq", 1)}
    items = [dict(item) for item in payload.get("items", [])]
    same = [item for item in items if item["id"] == item_id
            and all(item.get(key) == fresh[key] for key in ("title", "body", "at", "expires_at", "read"))]
    if not same:
        items = [item for item in items if item["id"] != item_id]
        items.append(fresh)
    return settled(state, ctx, outcome(payload, items, clock, {"item_id": item_id, "expires_at": due}),
                   ("next_seq", "clock"))
'''

_FEED_MARK_READ = _FEED_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    payload = state["payload"]
    clock = known_clock(payload, args)
    item_id = text(args.get("item_id"), "item_id", 200, False)
    items = [dict(item) for item in payload.get("items", [])]
    found = [item for item in items if item["id"] == item_id]
    if not found:
        raise KeyError("unknown item " + item_id)
    found[0]["read"] = True
    return settled(state, ctx, outcome(payload, items, clock, {"item_id": item_id}), ("next_seq", "clock"))
'''

_FEED_LIST_UNREAD = '''
def run(state, args, ctx):
    payload = state["payload"]
    clock = known_clock(payload, args)
    live = []
    expired = []
    for item in payload.get("items", []):
        if item["read"]:
            continue
        due = item.get("expires_at")
        if item.get("expired") or (due is not None and clock is not None and due <= clock):
            expired.append(item["id"])
        else:
            live.append({"id": item["id"], "title": item["title"], "body": item["body"],
                         "at": item["at"], "expires_at": due})
    return {"result": {"items": live, "count": len(live), "expired": expired}}
'''

# -- workbench --------------------------------------------------------------------------

_BENCH_COMMON = '''
def version_now(ref, sources):
    source = sources.get(ref)
    return None if source is None else source["version"]


def moved(against, sources, marked):
    out = []
    for ref in sorted(against):
        seen = against[ref]
        now = version_now(ref, sources)
        if seen is None:
            if ref in marked:
                out.append(ref)
            elif now is not None:
                against[ref] = now
        elif now is not None and now != seen:
            out.append(ref)
    return out


def outcome(state, ctx, artifacts, deps, checks, result):
    payload = state["payload"]
    sources = ctx["sources"]
    marked = set(payload.get("stale_refs", []))
    stale = {}
    for name in sorted(artifacts):
        behind = moved(artifacts[name]["against"], sources, marked)
        if behind:
            stale[name] = behind
    moved_deps = moved(deps, sources, marked)
    refs = set(deps)
    for name in artifacts:
        refs |= set(artifacts[name]["refs"])
    if state["id"] in refs:
        raise ValueError("a workbench cannot depend on itself")
    result["stale"] = stale
    result["moved_deps"] = moved_deps
    focus = None
    if stale:
        focus = sorted(stale)[0]
    elif artifacts:
        focus = max(artifacts, key=lambda name: artifacts[name]["seq"])
    return {
        "payload_patch": {"artifacts": artifacts, "deps": deps, "checks": checks, "stale": stale,
                          "moved_deps": moved_deps, "name": focus,
                          "next_seq": payload.get("next_seq", 1) + 1},
        "refs": sorted(refs),
        "state": "stale" if stale or moved_deps else "ok",
        "result": result,
    }


def load(state):
    payload = state["payload"]
    artifacts = {}
    for name, item in payload.get("artifacts", {}).items():
        artifacts[name] = {"digest": item["digest"], "refs": list(item["refs"]),
                           "against": dict(item["against"]), "seq": item["seq"]}
    checks = {name: dict(item) for name, item in payload.get("checks", {}).items()}
    return artifacts, dict(payload.get("deps", {})), checks
'''

_BENCH_RECORD = _BENCH_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    artifacts, deps, checks = load(state)
    name = text(args.get("name"), "name", 200, False)
    digest = text(args.get("digest"), "digest", 200, False)
    refs = id_list(args.get("refs"), "refs")
    if name not in artifacts and len(artifacts) >= @MAX_ITEMS@:
        oldest = min(artifacts, key=lambda key: artifacts[key]["seq"])
        artifacts.pop(oldest)
        checks.pop(oldest, None)
    against = {ref: version_now(ref, ctx["sources"]) for ref in refs}
    held = artifacts.get(name)
    if held is None or (held["digest"], held["refs"], held["against"]) != (digest, refs, against):
        artifacts[name] = {"digest": digest, "refs": refs, "seq": state["payload"].get("next_seq", 1),
                           "against": against}
        checks.pop(name, None)
    return settled(state, ctx, outcome(state, ctx, artifacts, deps, checks, {"name": name, "digest": digest}),
                   ("next_seq",))
'''

_BENCH_CHECK = _BENCH_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    artifacts, deps, checks = load(state)
    name = text(args.get("name"), "name", 200, False)
    if name not in artifacts:
        raise KeyError("unknown artifact " + name)
    if not isinstance(args.get("passed"), bool):
        raise ValueError("passed must be true or false")
    summary = text(args.get("summary", ""), "summary", @MAX_TEXT@, True)
    seq = state["payload"].get("next_seq", 1)
    held = checks.get(name)
    if held is not None and (held["passed"], held["summary"], held["digest"]) == (
            args["passed"], summary, artifacts[name]["digest"]):
        seq = held["seq"]
    checks[name] = {"passed": args["passed"], "summary": summary, "digest": artifacts[name]["digest"],
                    "seq": seq}
    out = outcome(state, ctx, artifacts, deps, checks, {"name": name, "passed": args["passed"]})
    checks[name]["stale"] = name in out["result"]["stale"]
    return settled(state, ctx, out, ("next_seq",))
'''

_BENCH_LINK = _BENCH_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    artifacts, deps, checks = load(state)
    dep = text(args.get("dep_entity_id"), "dep_entity_id", 200, False)
    if dep not in deps and len(deps) >= @MAX_REFS@:
        raise ValueError("a workbench links at most @MAX_REFS@ dependencies")
    deps[dep] = version_now(dep, ctx["sources"])
    return settled(state, ctx, outcome(state, ctx, artifacts, deps, checks, {"dep_entity_id": dep}),
                   ("next_seq",))
'''

# -- direct chat ------------------------------------------------------------------------

_CHAT_COMMON = '''
def outcome(ctx, payload, messages, read, topic, dropped, next_seq, result):
    members = sorted((set(ctx["vis"]) | {ctx["owner"]}) - {"*"})
    waiting = []
    for member in members:
        others = [message["seq"] for message in messages if message["from"] != member]
        if others and read.get(member, 0) < max(others):
            waiting.append(member)
    result["unread_by"] = waiting
    return {
        "payload_patch": {"messages": messages, "read": read, "topic": topic, "dropped": dropped,
                          "seq": next_seq - 1, "next_seq": next_seq},
        "state": "unread" if waiting else "ok",
        "result": result,
    }


def load(state, ctx):
    require_change(ctx)
    payload = state["payload"]
    messages = [dict(message) for message in payload.get("messages", [])]
    return (payload, messages, dict(payload.get("read", {})), payload.get("topic", ""),
            payload.get("dropped", 0), payload.get("next_seq", 1))
'''

_CHAT_POST = _CHAT_COMMON + '''
def run(state, args, ctx):
    payload, messages, read, topic, dropped, next_seq = load(state, ctx)
    body = text(args.get("text"), "text", @MAX_TEXT@, False)
    reply_to = args.get("reply_to")
    if reply_to is not None:
        if isinstance(reply_to, bool) or not isinstance(reply_to, int):
            raise ValueError("reply_to must be a message seq")
        if not any(message["seq"] == reply_to for message in messages):
            raise KeyError("unknown message " + str(reply_to))
    actor = ctx["actor_id"]
    messages.append({"seq": next_seq, "from": actor, "text": body, "reply_to": reply_to})
    read[actor] = next_seq
    extra = len(messages) - @MAX_ITEMS@
    if extra > 0:
        messages = messages[extra:]
        dropped += extra
    return outcome(ctx, payload, messages, read, topic, dropped, next_seq + 1, {"seq": next_seq})
'''

_CHAT_ACK = _CHAT_COMMON + '''
def run(state, args, ctx):
    payload, messages, read, topic, dropped, next_seq = load(state, ctx)
    seq = args.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ValueError("seq must be a non-negative message seq")
    actor = ctx["actor_id"]
    read[actor] = max(read.get(actor, 0), min(seq, next_seq - 1))
    return settled(state, ctx, outcome(ctx, payload, messages, read, topic, dropped, next_seq,
                                       {"read": read[actor]}), ())
'''

_CHAT_TOPIC = _CHAT_COMMON + '''
def run(state, args, ctx):
    payload, messages, read, topic, dropped, next_seq = load(state, ctx)
    topic = text(args.get("topic"), "topic", 200, True)
    return settled(state, ctx, outcome(ctx, payload, messages, read, topic, dropped, next_seq,
                                       {"topic": topic}), ())
'''

# -- moments stream ---------------------------------------------------------------------

_MOMENTS_COMMON = '''
def load(state):
    payload = state["payload"]
    posts = []
    for post in payload.get("posts", []):
        posts.append({"id": post["id"], "by": post["by"], "text": post["text"], "seq": post["seq"],
                      "refs": list(post["refs"]),
                      "reactions": {tag: list(who) for tag, who in post["reactions"].items()}})
    bookmarks = {actor: list(ids) for actor, ids in payload.get("bookmarks", {}).items()}
    return payload, posts, bookmarks


def find(posts, post_id):
    for post in posts:
        if post["id"] == post_id:
            return post
    raise KeyError("unknown post " + post_id)
'''

_MOMENTS_PUBLISH = _MOMENTS_COMMON + '''
def run(state, args, ctx):
    require_change(ctx)
    payload, posts, bookmarks = load(state)
    post_id = text(args.get("post_id"), "post_id", 200, False)
    body = text(args.get("text"), "text", @MAX_TEXT@, False)
    refs = id_list(args.get("refs"), "refs")
    if state["id"] in refs:
        raise ValueError("a post cannot reference its own stream")
    if any(post["id"] == post_id for post in posts):
        raise ValueError("post " + post_id + " already exists")
    seq = payload.get("next_seq", 1)
    posts.append({"id": post_id, "by": ctx["actor_id"], "text": body, "seq": seq, "refs": refs,
                  "reactions": {}})
    posts = posts[-@MAX_ITEMS@:]
    kept = {post["id"] for post in posts}
    bookmarks = {actor: [pid for pid in ids if pid in kept] for actor, ids in bookmarks.items()}
    all_refs = set()
    for post in posts:
        all_refs |= set(post["refs"])
    return {
        "payload_patch": {"posts": posts, "bookmarks": bookmarks, "post_id": post_id, "next_seq": seq + 1},
        "refs": sorted(all_refs)[:@MAX_REFS@ * 4],
        "state": "fresh",
        "result": {"post_id": post_id, "seq": seq},
    }
'''

_MOMENTS_REACT = _MOMENTS_COMMON + '''
def run(state, args, ctx):
    payload, posts, bookmarks = load(state)
    post = find(posts, text(args.get("post_id"), "post_id", 200, False))
    tag = text(args.get("tag"), "tag", 32, False)
    if tag not in post["reactions"] and len(post["reactions"]) >= 32:
        raise ValueError("a post carries at most 32 different reactions")
    who = set(post["reactions"].get(tag, []))
    who.add(ctx["actor_id"])
    post["reactions"][tag] = sorted(who)
    return settled(state, ctx, {"payload_patch": {"posts": posts},
                                "result": {"post_id": post["id"], "tag": tag, "count": len(who)}}, ())
'''

_MOMENTS_BOOKMARK = _MOMENTS_COMMON + '''
def run(state, args, ctx):
    payload, posts, bookmarks = load(state)
    post = find(posts, text(args.get("post_id"), "post_id", 200, False))
    actor = ctx["actor_id"]
    mine = list(bookmarks.get(actor, []))
    if post["id"] not in mine:
        mine.append(post["id"])
    bookmarks[actor] = mine[-@MAX_ITEMS@:]
    return settled(state, ctx, {"payload_patch": {"bookmarks": bookmarks},
                                "result": {"post_id": post["id"], "bookmarks": len(bookmarks[actor])}}, ())
'''

# -- calendar ---------------------------------------------------------------------------

_CALENDAR_COMMON = '''
def load(state, args, ctx):
    require_change(ctx)
    payload = state["payload"]
    commitments = {cid: dict(item) for cid, item in payload.get("commitments", {}).items()}
    return payload, commitments, known_clock(payload, args)


def open_one(commitments, cid):
    if cid not in commitments:
        raise KeyError("unknown commitment " + cid)
    if commitments[cid]["done"]:
        raise ValueError("commitment " + cid + " is already complete")
    return commitments[cid]


def outcome(payload, commitments, clock, result):
    done = sorted((cid for cid in commitments if commitments[cid]["done"]),
                  key=lambda cid: commitments[cid]["seq"])
    for cid in done[:max(0, len(done) - @MAX_ITEMS@)]:
        commitments.pop(cid)
    overdue = []
    ahead = []
    for cid in sorted(commitments):
        item = commitments[cid]
        if item["done"]:
            continue
        if clock is not None and item["due_at"] <= clock:
            overdue.append((item["due_at"], cid))
        else:
            ahead.append((item["due_at"], cid))
    due = min(ahead)[0] if ahead else None
    focus = min(overdue)[1] if overdue else (min(ahead)[1] if ahead else None)
    overdue = sorted(cid for when, cid in overdue)
    result["overdue"] = overdue
    result["next_due_at"] = due
    return {
        "payload_patch": {"commitments": commitments, "overdue": overdue, "clock": clock, "cid": focus,
                          "next_seq": payload.get("next_seq", 1) + 1},
        "state": "stale" if overdue else "ok",
        "expires_at": due,
        "result": result,
    }
'''

_CALENDAR_SCHEDULE = _CALENDAR_COMMON + '''
def run(state, args, ctx):
    payload, commitments, clock = load(state, args, ctx)
    cid = text(args.get("cid"), "cid", 200, False)
    title = text(args.get("title"), "title", 500, False)
    due_at = number(args.get("due_at"), "due_at")
    if cid in commitments:
        raise ValueError("commitment " + cid + " already exists")
    if sum(1 for item in commitments.values() if not item["done"]) >= @MAX_ITEMS@:
        raise ValueError("the calendar holds at most @MAX_ITEMS@ open commitments")
    commitments[cid] = {"title": title, "due_at": due_at, "done": False,
                        "seq": payload.get("next_seq", 1)}
    return outcome(payload, commitments, clock, {"cid": cid, "due_at": due_at})
'''

_CALENDAR_COMPLETE = _CALENDAR_COMMON + '''
def run(state, args, ctx):
    payload, commitments, clock = load(state, args, ctx)
    cid = text(args.get("cid"), "cid", 200, False)
    open_one(commitments, cid)["done"] = True
    return outcome(payload, commitments, clock, {"cid": cid})
'''

_CALENDAR_SNOOZE = _CALENDAR_COMMON + '''
def run(state, args, ctx):
    payload, commitments, clock = load(state, args, ctx)
    cid = text(args.get("cid"), "cid", 200, False)
    due_at = number(args.get("new_due_at"), "new_due_at")
    open_one(commitments, cid)["due_at"] = due_at
    return settled(state, ctx, outcome(payload, commitments, clock, {"cid": cid, "due_at": due_at}),
                   ("next_seq", "clock"))
'''

# -- wearable ---------------------------------------------------------------------------

_WEAR_EQUIP = '''
def run(state, args, ctx):
    require_change(ctx)
    target = text(args.get("target_entity_id"), "target_entity_id", 200, False)
    if target == state["id"]:
        raise ValueError("a wearable cannot be worn by itself")
    return settled(state, ctx, {"payload_patch": {"equipped_on": target}, "refs": [target], "state": "ok",
                                "result": {"equipped_on": target}}, ())
'''

_WEAR_REMOVE = '''
def run(state, args, ctx):
    require_change(ctx)
    return settled(state, ctx, {"payload_patch": {"equipped_on": None}, "refs": [], "state": "ok",
                                "result": {"equipped_on": None}}, ())
'''


# ---------------------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------------------


def build_web_feed_spec(*, owner: str, vis: str = "private", now: float = 0.0) -> OpenObjectSpec:
    """Items from outside. An unread item with a `ttl_s` arms the entity's `expires_at`."""
    owner = _owner(owner)
    return OpenObjectSpec(
        id=seed_object_id("seed.web_feed", owner),
        kind="seed.web_feed",
        owner=owner,
        vis=resolve_vis(vis, owner),
        cap=SEED_CAP,
        payload={"items": [], "unread": 0, "item_id": None, "clock": _finite(now, "now"), "next_seq": 1},
        actions=_actions(
            ("ingest_item", "reversible", 0.25, _FEED_INGEST),
            ("mark_read", "reversible", 0.1, _FEED_MARK_READ),
            ("list_unread", "read", 0.05, _FEED_LIST_UNREAD),
        ),
        view={
            "template": "list",
            "fields": [{"key": "unread", "label": "Unread"}, {"key": "items", "label": "Items"}],
            "actions": ["ingest_item", "mark_read", "list_unread"],
        },
    )


def build_workbench_spec(*, owner: str, vis: str = "private") -> OpenObjectSpec:
    """Artifacts, their checks and what they were built against; `refs` carry the dependencies."""
    owner = _owner(owner)
    return OpenObjectSpec(
        id=seed_object_id("seed.workbench", owner),
        kind="seed.workbench",
        owner=owner,
        vis=resolve_vis(vis, owner),
        cap=SEED_CAP,
        payload={"artifacts": {}, "checks": {}, "deps": {}, "stale": {}, "moved_deps": [], "name": None,
                 "next_seq": 1},
        actions=_actions(
            ("record_artifact", "reversible", 0.5, _BENCH_RECORD),
            ("run_check", "reversible", 0.5, _BENCH_CHECK),
            ("link_dep", "reversible", 0.1, _BENCH_LINK),
        ),
        view={
            "template": "table",
            "fields": [
                {"key": "artifacts", "label": "Artifacts"},
                {"key": "checks", "label": "Checks"},
                {"key": "stale", "label": "Stale"},
            ],
            "actions": ["record_artifact", "run_check", "link_dep"],
        },
    )


def build_direct_chat_spec(*, owner: str, participants: tuple[str, ...] = ()) -> OpenObjectSpec:
    """A conversation closed to its participants: `private`, or `members:<sorted>` when there are any."""
    owner = _owner(owner)
    others = sorted({_owner(member) for member in participants} - {owner})
    vis = resolve_vis("members:" + ",".join(others), owner) if others else resolve_vis("private", owner)
    return OpenObjectSpec(
        id=seed_object_id("seed.direct_chat", owner),
        kind="seed.direct_chat",
        owner=owner,
        vis=vis,
        cap=SEED_CAP,
        payload={"topic": "", "messages": [], "read": {}, "dropped": 0, "seq": 0, "next_seq": 1},
        actions=_actions(
            ("post_message", "reversible", 0.25, _CHAT_POST),
            ("ack_read", "reversible", 0.05, _CHAT_ACK),
            ("set_topic", "reversible", 0.05, _CHAT_TOPIC),
        ),
        view={
            "template": "thread",
            "fields": [{"key": "topic", "label": "Topic"}, {"key": "messages", "label": "Messages"}],
            "actions": ["post_message", "ack_read", "set_topic"],
        },
    )


def build_moments_stream_spec(*, owner: str, vis: str = "public") -> OpenObjectSpec:
    """Posts addressed to nobody in particular; whoever may see the stream is exposed to them."""
    owner = _owner(owner)
    return OpenObjectSpec(
        id=seed_object_id("seed.moments_stream", owner),
        kind="seed.moments_stream",
        owner=owner,
        vis=resolve_vis(vis, owner),
        cap=SEED_CAP,
        payload={"posts": [], "bookmarks": {}, "post_id": None, "next_seq": 1},
        actions=_actions(
            ("publish_post", "reversible", 0.5, _MOMENTS_PUBLISH),
            ("react_post", "reversible", 0.05, _MOMENTS_REACT),
            ("bookmark_post", "reversible", 0.05, _MOMENTS_BOOKMARK),
        ),
        view={
            "template": "stream",
            "fields": [{"key": "posts", "label": "Posts"}],
            "actions": ["publish_post", "react_post", "bookmark_post"],
        },
    )


def build_calendar_spec(*, owner: str, vis: str = "private") -> OpenObjectSpec:
    """Commitments with a due time; the earliest one still ahead is the entity's `expires_at`."""
    owner = _owner(owner)
    return OpenObjectSpec(
        id=seed_object_id("seed.calendar", owner),
        kind="seed.calendar",
        owner=owner,
        vis=resolve_vis(vis, owner),
        cap=SEED_CAP,
        payload={"commitments": {}, "overdue": [], "cid": None, "clock": None, "next_seq": 1},
        actions=_actions(
            ("schedule_commitment", "reversible", 0.25, _CALENDAR_SCHEDULE),
            ("complete_commitment", "reversible", 0.25, _CALENDAR_COMPLETE),
            ("snooze_commitment", "reversible", 0.1, _CALENDAR_SNOOZE),
        ),
        view={
            "template": "agenda",
            "fields": [
                {"key": "commitments", "label": "Commitments"},
                {"key": "overdue", "label": "Overdue"},
            ],
            "actions": ["schedule_commitment", "complete_commitment", "snooze_commitment"],
        },
    )


def build_wearable_seed_spec(
    *, object_id: str, owner: str, anchor: str, geometry: dict,
) -> OpenObjectSpec:
    """Something worn: mounted like any object, put on and taken off by pointing `refs` at the wearer."""
    owner = _owner(owner)
    if not isinstance(object_id, str) or not object_id.strip():
        raise ValueError("object_id must be a non-empty string")
    if not isinstance(anchor, str) or not anchor.strip():
        raise ValueError("anchor must be a non-empty string")
    if not isinstance(geometry, Mapping):
        raise ValueError("geometry must be a mapping")
    try:
        shape = json.loads(json.dumps(dict(geometry), allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"geometry must be plain JSON: {exc}") from exc
    return OpenObjectSpec(
        id=object_id.strip(),
        kind="seed.wearable",
        owner=owner,
        vis=resolve_vis("public", owner),
        cap=SEED_CAP,
        payload={"anchor": anchor.strip(), "geometry": shape, "equipped_on": None},
        actions=_actions(
            ("equip", "reversible", 0.1, _WEAR_EQUIP),
            ("remove", "reversible", 0.1, _WEAR_REMOVE),
        ),
        view={
            "template": "wearable",
            "fields": [
                {"key": "anchor", "label": "Anchor"},
                {"key": "equipped_on", "label": "Worn by"},
            ],
            "actions": ["equip", "remove"],
        },
    )


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


# ---------------------------------------------------------------------------------------
# Sandbox self-tests run by `registry.test` before a seed is mounted
# ---------------------------------------------------------------------------------------


def seed_test_cases(name: str) -> list[dict[str, Any]]:
    """The dry-run cases a seed passes before it is mounted (each action, one refusal)."""
    cases: dict[str, list[dict[str, Any]]] = {
        "seed.web_feed": [
            {"action": "ingest_item", "args": {"item_id": "t1", "title": "probe", "body": "", "ttl_s": 5},
             "expect_ok": True, "expect_payload_subset": {"unread": 1}, "expect_state": "unread"},
            {"action": "list_unread", "args": {}, "expect_ok": True},
            {"action": "mark_read", "args": {"item_id": "t1"}, "expect_ok": True,
             "expect_payload_subset": {"unread": 0}, "expect_state": "ok"},
            {"action": "mark_read", "args": {"item_id": "missing"}, "expect_ok": False},
        ],
        "seed.workbench": [
            {"action": "record_artifact", "args": {"name": "probe", "digest": "d0"}, "expect_ok": True,
             "expect_state": "ok"},
            {"action": "run_check", "args": {"name": "probe", "passed": True, "summary": "ok"},
             "expect_ok": True},
            {"action": "run_check", "args": {"name": "missing", "passed": True}, "expect_ok": False},
        ],
        "seed.direct_chat": [
            {"action": "post_message", "args": {"text": "probe"}, "expect_ok": True,
             "expect_payload_subset": {"next_seq": 2}},
            {"action": "ack_read", "args": {"seq": 1}, "expect_ok": True},
            {"action": "set_topic", "args": {"topic": "probe"}, "expect_ok": True,
             "expect_payload_subset": {"topic": "probe"}},
            {"action": "post_message", "args": {"text": ""}, "expect_ok": False},
        ],
        "seed.moments_stream": [
            {"action": "publish_post", "args": {"post_id": "p1", "text": "probe"}, "expect_ok": True},
            {"action": "react_post", "args": {"post_id": "p1", "tag": "seen"}, "expect_ok": True},
            {"action": "bookmark_post", "args": {"post_id": "p1"}, "expect_ok": True},
            {"action": "react_post", "args": {"post_id": "missing", "tag": "seen"}, "expect_ok": False},
        ],
        "seed.calendar": [
            {"action": "schedule_commitment", "args": {"cid": "c1", "title": "probe", "due_at": 10.0},
             "expect_ok": True, "expect_state": "ok"},
            {"action": "snooze_commitment", "args": {"cid": "c1", "new_due_at": 20.0}, "expect_ok": True},
            {"action": "complete_commitment", "args": {"cid": "c1"}, "expect_ok": True},
            {"action": "complete_commitment", "args": {"cid": "c1"}, "expect_ok": False},
        ],
        "seed.wearable": [
            {"action": "equip", "args": {"target_entity_id": "wearer"}, "expect_ok": True,
             "expect_payload_subset": {"equipped_on": "wearer"}},
            {"action": "remove", "args": {}, "expect_ok": True, "expect_payload_subset": {"equipped_on": None}},
            {"action": "equip", "args": {}, "expect_ok": False},
        ],
    }
    if name not in cases:
        raise KeyError(f"unknown seed {name!r}")
    return [dict(case) for case in cases[name]]


# ---------------------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------------------


def bootstrap_personal_world(
    kernel: WorldKernel,
    registry: OpenObjectRegistry,
    *,
    agent_id: str,
    cap_ceiling: tuple[str, ...] = ("read", "reversible"),
    now: float = 0.0,
    peers: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Give `agent_id` its place in the world: its own entity and its five seed objects.

    The agent's entity has the agent's id and owns itself: that is what the kernel calls an
    individual, the thing changes are exposed to and actions are metered on. Each seed goes
    through `registry.create -> test -> mount`. A second call, in the same process or after a
    restart, changes nothing that is there: a mounted seed keeps its version and payload, and
    a seed the agent unmounted stays unmounted.

    A ceiling that cannot both read and write creates nothing and asks the world for
    nothing: the agent is an onlooker, and what it would have been given is listed under
    `withheld`. Anything else that cannot be done raises `SeedBootstrapError`; the call
    never half-succeeds silently.
    """
    agent = _owner(agent_id)
    ceiling = frozenset(str(token) for token in cap_ceiling)
    others = tuple(sorted({_owner(peer) for peer in peers} - {agent}))
    may_create = SEED_CAP <= ceiling
    withheld: list[str] = []

    me = kernel.get_entity(agent)
    if me is None and not may_create:
        withheld.append(agent)
    elif me is None:
        made = kernel.create_entity(
            Entity(id=agent, kind="agent", owner=agent, vis=(PUBLIC_VIS,), cap=ceiling & SEED_CAP),
            actor_id=agent,
            allowed_cap=ceiling,
        )
        if not made.get("ok"):
            raise SeedBootstrapError(f"the world refused the entity of {agent!r}", made)
    elif me.owner != agent:
        raise SeedBootstrapError(
            f"entity {agent!r} exists and belongs to {me.owner!r}", {"owner": me.owner},
        )

    specs = {
        "seed.web_feed": build_web_feed_spec(owner=agent, now=now),
        "seed.workbench": build_workbench_spec(owner=agent),
        "seed.direct_chat": build_direct_chat_spec(owner=agent, participants=others),
        "seed.moments_stream": build_moments_stream_spec(owner=agent),
        "seed.calendar": build_calendar_spec(owner=agent),
    }
    mounted: list[str] = []
    already: list[str] = []
    left: list[str] = []
    for name in SEED_OBJECT_IDS:
        spec = specs[name]
        record = registry.get_object(spec.id)
        if record is not None and record["mounted"]:
            if record["owner"] != agent:
                raise SeedBootstrapError(
                    f"object {spec.id!r} is mounted and belongs to {record['owner']!r}", record["owner"],
                )
            already.append(spec.id)
            continue
        if record is not None and _last_lifecycle_event(record) == "unmount":
            left.append(spec.id)
            continue
        if not may_create:
            withheld.append(spec.id)
            continue
        if kernel.get_entity(spec.id) is not None:
            raise SeedBootstrapError(
                f"entity {spec.id!r} exists in the world without an object record", None,
            )
        steps = (
            ("create", lambda: registry.create(agent, spec, allowed_cap=ceiling)),
            ("test", lambda: registry.test(agent, spec.id, seed_test_cases(name))),
            ("mount", lambda: registry.mount(agent, spec.id, allowed_cap=ceiling)),
        )
        for step, call in steps:
            answer = call()
            if not answer.get("ok"):
                raise SeedBootstrapError(f"{step} of {spec.id!r} failed: {answer.get('error')}", answer)
        mounted.append(spec.id)
    return {
        "self_entity_id": agent,
        "mounted": mounted,
        "already_mounted": already,
        "left_unmounted": left,
        "withheld": withheld,
        "objects": {name: specs[name].id for name in SEED_OBJECT_IDS},
        "world_version": kernel.version,
    }


def _last_lifecycle_event(record: Mapping[str, Any]) -> str:
    for receipt in reversed(record.get("audit_receipts") or []):
        if receipt.get("event") in ("mount", "unmount"):
            return str(receipt["event"])
    return ""


__all__ = [
    "MAX_ITEMS",
    "SEED_CAP",
    "SEED_OBJECT_IDS",
    "SeedBootstrapError",
    "bootstrap_personal_world",
    "build_calendar_spec",
    "build_direct_chat_spec",
    "build_moments_stream_spec",
    "build_wearable_seed_spec",
    "build_web_feed_spec",
    "build_workbench_spec",
    "resolve_vis",
    "seed_object_id",
    "seed_test_cases",
]
