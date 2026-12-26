"""Moments between the worlds and the platform they are on, which is `MomentsStore`: one timeline for all participants of this host,
outside every world. The App of each agent keeps in its world what it received of it and what it sent.

Out: `post`, `comment` and `like` are the performers of what the App sends out. What is written is from the agent whose world sent
it, and the platform calls it by the `id` of the request, so what is sent again is not there twice.

In: the platform tells of each new post, comment and like where it writes it, whoever did it, and `_came` has it occur as an external
event in the worlds of the others. A like has no id of its own on the platform: a participant likes a post once.

A world that goes on, whether it was opened just now, there before or not, or was stopped, is given what it lacks of the last `CAUGHT_UP` (`_catch_up`).
So nothing of moments has to be brought from a world that cannot be read into the one that takes its place: the platform still has it,
what the agent itself did included, which then comes in like what another client of the same account did.

What was removed or is no longer liked on the platform stays in the worlds.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from harness_agent.world import blocks
from harness_agent.app import APP, SENT, exchanged, participant_name
from harness_agent.app.attachments import STORED
from harness_agent.app.exchange import created_for, event_key
from harness_agent.app.moments import COMMENT, LIKE, NAME, POST, post_name
from harness_agent.places.moments import MAX_COMMENT_TEXT_CHARS, MAX_MOMENT_TEXT_CHARS, MomentsStore
from harness_agent.runtime import contents
from harness_agent.runtime.world_outside import NotDone, Request
from harness_agent.world import NoSuchObject

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

MOMENTS = f"/{APP}/{NAME}"
CAUGHT_UP = 100  # of the last posts, comments and likes together, how many a world that was opened is given at most

One = tuple[str, dict[str, Any], Any]  # a kind, the post, and of it the comment, or who likes it; None for the post itself


class Moments:
    """`platform` and `user` are what the participants of this host have as `platform`, and the person at the frontends as `account`."""

    def __init__(self, platform: str, user: str) -> None:
        self._platform = platform
        # What the platform calls who is called otherwise in the worlds. An agent can have the id "owner", so the two are exchanged.
        self._otherwise = {user: "owner", "owner": user}
        self._store: MomentsStore | None = None
        self._lives: list[Life] = []
        self._lock = threading.Lock()

    def store(self) -> MomentsStore:
        """The one timeline of this host. Every write in it is told to the worlds."""
        with self._lock:
            if self._store is None:
                self._store = MomentsStore(on_new=self._came)
            return self._store

    def connect(self, life: Life) -> None:
        """From now on this life is told what is new, and what it lacks whenever its world is opened."""
        with self._lock:
            self._lives = [one for one in self._lives if not one.closing.is_set()] + [life]
        life.when_world_goes_on(lambda: life.in_turn(partial(self._catch_up, life)))

    # The names of the participants on both sides.

    def _author(self, account: str) -> str:
        return self._otherwise.get(account, account)

    def _participant(self, author: str) -> dict[str, str]:
        return {"platform": self._platform, "account": self._otherwise.get(author, author)}

    # Out.

    def post(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        given = _fields(sender, request.content, MAX_MOMENT_TEXT_CHARS, "media", "source_ref")
        return self._written(sender, request, lambda author, name: self.store().publish(
            author, author_name=name, moment_id=request.id, **given))

    def comment(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        given = _fields(sender, request.content, MAX_COMMENT_TEXT_CHARS, "reply_to_id")
        post = self._post_of(sender, request)
        return self._written(sender, request, lambda author, name: self.store().comment(
            author, post, author_name=name, comment_id=request.id, **given))

    def like(self, sender: Life, request: Request) -> tuple[str, dict[str, Any]]:
        post = self._post_of(sender, request)
        self._written(sender, request, lambda author, _name: self.store().like(author, post))
        return SENT, {}

    def _written(self, sender: Life, request: Request, write: Callable[[str, str], Any]) -> tuple[str, dict[str, Any]]:
        try:
            write(self._author(sender.identity.id), sender.identity.name)
        except (KeyError, TypeError, ValueError) as error:
            raise NotDone(str(error.args[0] if error.args else error)) from None
        except OSError as error:
            raise NotDone(f"moments could not be written: {error}") from error
        return SENT, {"id": request.id}

    def _post_of(self, sender: Life, request: Request) -> str:
        """What the platform calls the post that a comment or a like is in."""
        path = request.value["object"].rpartition("/")[0]
        platform, came_in, id = path.rpartition("/")[2].partition(":")
        if came_in:
            if unquote(platform) != self._platform:
                raise NotDone(f"nothing here sends to the platform {unquote(platform)!r}")
            return unquote(id)
        with sender._world_lock:
            sent = _Held(sender).sent(MOMENTS)
        id = next((id for id, object in sent.items() if object == path), None)
        if id is None:
            raise NotDone("the post itself was not sent")
        return id

    # In.

    def _came(self, kind: str, post: dict[str, Any], one: Any) -> None:
        """Something new is on the platform. Called where it is written, so in the order of what is written, and waits for nothing."""
        by = _by(kind, post, one)
        with self._lock:
            lives = [life for life in self._lives if self._author(life.identity.id) != by]
        for life in lives:
            life.in_turn(partial(self._take, life, (kind, post, one)))

    def _take(self, life: Life, new: One) -> None:
        with life._world_lock:
            there = life.world is not None and self._path(_Held(life), new[1]) is not None
        # A post this world does not have comes with all there is in it.
        for one in [new] if there else self._lacking(life, _all_of(new[1])):
            self._enter(life, one)

    def _catch_up(self, life: Life) -> None:
        if life.world is None or life._world_stopped:  # it catches up when it goes on
            return
        try:
            contents.bring_into_blocks(life, NAME, partial(self._earlier_media, life))
        except Exception as error:
            life._world_warning(f"moments are as an earlier version kept them: {type(error).__name__}: {error}")
        self._one_by_one(life, self._lacking(life, [one for post in self.store().posts() for one in _all_of(post)]))

    def _one_by_one(self, life: Life, ones: list[One]) -> None:
        """Each in a turn of its own: what comes to this life meanwhile does not wait for all of them."""
        if ones:
            self._enter(life, ones[0])
            life.in_turn(partial(self._one_by_one, life, ones[1:]))

    def _enter(self, life: Life, one: One) -> None:
        """Have the external event for this occur, if the world does not have it by now."""
        with life._world_lock:
            if life.world is None or life._world_stopped:  # it catches up when it goes on
                return
            held, (kind, post, _) = _Held(life), one
            path = self._path(held, post)
            if kind == POST if path is None else not self._has(held, path, one):
                life._world_event(self._event(path, one, life))

    def _lacking(self, life: Life, ones: list[One]) -> list[One]:
        """Those of the last of these that a world does not have, the earliest first. A comment or a like brings its post along if that
        is not there either."""
        lacking: set[int] = set()  # the places in `ones`
        posts = {post["id"]: number for number, (kind, post, _) in enumerate(ones) if kind == POST}
        order = sorted(range(len(ones)), key=lambda number: _time(ones[number]))
        with life._world_lock:
            if life.world is None or life._world_stopped:
                return []
            held = _Held(life)
            for number in reversed(order[-CAUGHT_UP:]):
                post = ones[number][1]
                path = self._path(held, post)
                if path is not None and self._has(held, path, ones[number]):
                    continue
                needed = {number} if path is not None else {posts[post["id"]], number}
                if len(lacking | needed) > CAUGHT_UP:
                    break
                lacking |= needed
        return [ones[number] for number in order if number in lacking]

    def _earlier_media(self, life: Life, path: str, own: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The pictures of a post that a world of an earlier version only knew to be there, as files of its store."""
        name = path.removeprefix(f"{MOMENTS}/")
        platform, _, id = name.partition(":")
        if not own["content"].get("media") or "/" in name or unquote(platform) != self._platform or (post := self.store().get_moment(unquote(id))) is None:
            return None
        rows = [row for row in post.get("media") or () if row.get("media_file")]
        return [{"id": one["uri"].removeprefix(STORED), "name": one["name"], "type": one["mimeType"], "size": one["size"]}
                for one in contents.of_media(life, rows, self.store().read_media)]

    def _event(self, path: str | None, new: One, life: Life | None = None) -> dict[str, Any]:
        """The event for something new. Only with a `life` does it have what the content has besides words: a picture is put into the store of its App."""
        kind, post, one = new

        def content_of(one: dict[str, Any]) -> dict[str, Any]:
            others = [] if life is None else contents.of_media(life, one.get("media") or (), self.store().read_media)
            content = blocks.content_of([*([blocks.text(one["text"])] if one["text"] else []), *others]) | {"created_at": one["created_at"]}
            return content | {name: one[name] for name in ("source_ref", "reply_to_id") if one.get(name)}

        participant = self._participant(_by(*new))
        if kind == POST:
            return exchanged(NAME, POST, participant=participant, content={"id": post["id"], "post": content_of(post)}, id=post["id"])
        if kind == LIKE:
            return exchanged(NAME, LIKE, participant=participant, object=path)
        return exchanged(NAME, COMMENT, participant=participant, content=content_of(one) | {"id": one["id"]}, object=path, id=one["id"])

    def _path(self, held: _Held, post: dict[str, Any]) -> str | None:
        """Where a post of the platform is in a world; None if it is not there."""
        if held.contains(path := f"{MOMENTS}/{post_name(self._platform, post['id'])}"):
            return path
        return held.sent(MOMENTS).get(post["id"]) if post["author_id"] == self._author(held.account) else None

    def _has(self, held: _Held, path: str, new: One) -> bool:
        """Whether a world whose post is at `path` has this. What the agent did itself is there as what it sent."""
        kind, _post, one = new
        own = _by(*new) == self._author(held.account)
        if kind == POST:
            return True
        if kind == LIKE:
            return held.contains(f"{path}/{participant_name(self._participant(one))}") or own and held.contains(f"{path}/{LIKE}")
        return created_for(held.content(path), event_key(self._event(path, new))) is not None or own and one["id"] in held.sent(path)


class _Held:
    """What of moments is in a world, read while its lock is held and no longer than that."""

    def __init__(self, life: Life) -> None:
        self.account = life.identity.id
        self._world, self._outside = life.world, life._world_outside
        self._sent: dict[str, dict[str, str]] = {}

    def contains(self, path: str) -> bool:
        try:
            return self._world.resolve(path) is not None
        except NoSuchObject:
            return False

    def content(self, path: str) -> dict[str, Any]:
        return self._world.content(self._world.resolve(path))

    def sent(self, container: str) -> dict[str, str]:
        """What was sent out from an object, by what the platform calls it: the path of each. What is on its way is there under the
        same `id`, whether or not it has arrived."""
        if container not in self._sent:
            found = {id: path for id, path in self._outside.under_way().items() if path and path.rpartition("/")[0] == container}
            for name, _ in self._world.components(self._world.resolve(container)):
                # What came in as a comment has a number as its name too, and no `id`.
                if name.isdigit() and (id := self.content(path := f"{container}/{name}").get("id")) is not None:
                    found[id] = path
            self._sent[container] = found
        return self._sent[container]


def _by(kind: str, post: dict[str, Any], one: Any) -> str:
    return one if kind == LIKE else (post if kind == POST else one)["author_id"]


def _time(new: One) -> tuple[float, int]:
    """When something was done, and a post before what is in it. The platform does not know when a post was liked: with the post."""
    kind, post, one = new
    return (one if kind == COMMENT else post)["created_at"], kind != POST


def _all_of(post: dict[str, Any]) -> list[One]:
    return [(POST, post, None), *((COMMENT, post, one) for one in post["comments"]), *((LIKE, post, one) for one in post["likes"])]


def _fields(sender: Life, content: dict[str, Any], longest: int, *others: str) -> dict[str, Any]:
    """The content of a post or a comment as the platform takes it, if it takes all of it."""
    media = contents.media_of(sender, content)
    content = {name: value for name, value in content.items() if name != blocks.BLOCKS} | {"text": blocks.text_of(content)}
    if media:
        content["media"] = [*(content.get("media") or ()), *media]
    if unknown := set(content) - {"text", *others}:
        raise NotDone(f"moments does not take {', '.join(sorted(unknown))}, only text, {', '.join(others)}")
    if len(content["text"].strip()) > longest:
        raise NotDone(f"the text is longer than {longest} characters")
    return content
