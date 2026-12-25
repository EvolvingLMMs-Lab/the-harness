"""The showcase of an agent as what is outside its world has it: the tool of the model, the frontends and the shared showcase.

The works and the comments are objects of the world, `/App/showcase/<number>` and `/App/showcase/<number>/<number>`
(`harness_agent.app.showcase`). They are read here without a program being executed. A work is shown as a row: `id` is its path, and
`by` who published it: "owner", "agent" or the name of another participant.

Beside the world, whose paths it holds, is kept which of them the works and comments of the shared showcase are, and up to where
this agent knows what happened there (`world_showcase`).
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import AGENT, APP, NOT_SENT, ObjectStore, natives, participant_name
from harness_agent.app.showcase import (COMMENT, MORE, NAME, NOT_PUBLISHED, PUBLISHING, READ_AT_MOST, REMOVE, REMOVING,
                                        WORK, body_of)
from harness_agent.memory.state import read, save
from harness_agent.places.showcase import LARGEST, body_from, mime_of, work_of
from harness_agent.runtime.life_calendar import PERSON
from harness_agent.runtime.world_outside import NotDone
from harness_agent.world import Execution, NoSuchObject, Occurred, WorldError
from harness_agent.world.programs import outgoing_text

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SHOWCASE = f"/{APP}/{NAME}"
PUBLISH = "publish"
FROM_BEFORE = "it is from an earlier version and was not published yet"  # why a work that was brought over is not published
SETTLES = 5.0  # seconds the model waits to know what became of what it sends out
_MIME = {"markdown": "text/markdown", "html": "text/html"}  # of a work without the name of a file

# How the frontends call who published or commented; everybody else by the name of the participant.
_BY = {participant_name(PERSON): "owner", f"/{AGENT}": "agent"}


def _by(participant: dict[str, str]) -> str:
    name = participant["object"] if "object" in participant else participant_name(participant)
    return _BY.get(name, name)


class LifeShowcase:
    def __init__(self, life: Life) -> None:
        self._life = life
        self._file: Path | None = None
        self._known: dict[str, Any] = _nothing_known()
        self._rows: tuple[int, list[dict[str, Any]]] | None = None  # as they were read last, and after which execution
        self.delivering = threading.Lock()
        self.catch_up: Callable[[], None] = lambda: None  # have the world get what it does not have of the shared showcase

    def open(self, folder: Path) -> None:
        """A world was opened, in this folder."""
        self._file = folder / "showcase.json"
        self._known, self._rows = _nothing_known() | read(self._file, {}, recover=True), None

    # Reading. Nothing is executed for it.

    def _works(self) -> list[tuple[str, Any]]:
        world = self._life.world
        return [] if world is None else list(world.components(world.resolve(SHOWCASE)))

    def count(self) -> int:
        with self._life._world_lock:
            return len(self._works())

    def rows(self) -> list[dict[str, Any]]:
        """The last works, the latest of them first, without what they consist of."""
        with self._life._world_lock:
            world = self._life.world
            if world is None:
                return []
            # Whatever happens to a work, the showcase executes a program for it.
            last = next((one.number for one in world.executions(object=world.resolve(SHOWCASE), limit=1, latest_first=True)), 0)
            if self._rows is None or self._rows[0] != last:
                self._rows = last, [self._row(f"{SHOWCASE}/{name}", world.content(work)) for name, work in self._works()[:-READ_AT_MOST - 1:-1]]
            return [dict(row) for row in self._rows[1]]

    @staticmethod
    def path_of(work: Any) -> str:
        """The path of a work from what a frontend or the model gives; the last step of it will do."""
        return str(work) if "/" in str(work) else f"{SHOWCASE}/{work}"

    def item(self, work: Any) -> dict[str, Any]:
        """A work with what it consists of, `content` if that is text and else `content_b64`, and the last `comments` on it."""
        path = self.path_of(work)
        with self._life._world_lock:
            world = self._life.world
            if world is None or not _is_work(path):
                raise ValueError(f"no showcase item {work!r}")
            try:
                found = world.resolve(path)
            except NoSuchObject:
                raise ValueError(f"no showcase item {work!r}") from None
            own = world.content(found)
            commented = [(name, world.content(comment)) for name, comment in list(world.components(found))[-READ_AT_MOST:] if name.isdigit()]
        try:
            body = self.with_body({name: own[name] for name in ("object", "name") if name in own} if "object" in own else {"body": body_of(own)})["body"]
        except NotDone:  # the object is another by now, or gone
            body = None
        comments = [{"id": f"{path}/{name}", "by": _by(one["commenter"]), "text": one["text"], "time": one["time"], "state": one["state"],
                     **({"reason": one["reason"]} if "reason" in one else {})} for name, one in commented]
        return self._row(path, own) | ({"content": body} if isinstance(body, str) else {} if body is None else
                                       {"content_b64": base64.b64encode(body).decode("ascii")}) | {"comments": comments}

    @staticmethod
    def _row(path: str, own: dict[str, Any]) -> dict[str, Any]:
        body, name = body_of(own), own.get("name") or (own["object"].rpartition("/")[2] if "object" in own else "")
        size = None if body is None else len(body if isinstance(body, bytes) else body.encode("utf-8", errors="replace"))
        preview = " ".join(body[:2000].split())[:220] if isinstance(body, str) and own["kind"] not in ("html", "image") else ""
        return {"id": path, "title": own["title"], "summary": own.get("summary", ""), "name": name,
                "mime": mime_of(name) if name else _MIME.get(own["kind"], "text/plain"), "kind": own["kind"], "size": size, "preview": preview,
                "tags": own.get("tags", []), "created": own["time"], "updated": own.get("changed", own["time"]), "by": _by(own["publisher"]),
                "state": own["state"], "comment_count": own["comments"], **({"reason": own["reason"]} if "reason" in own else {})}

    def with_body(self, content: dict[str, Any]) -> dict[str, Any]:
        """The content of a work with a body: of one that is an object, what a file holds, and of another object its content."""
        if "object" not in content:
            return content
        path, rest = content["object"], {name: value for name, value in content.items() if name != "object"}
        with self._life._world_lock:
            world = self._life.world
            if world is None:
                raise NotDone("this agent has no open world")
            try:
                found = world.resolve(path)
            except NoSuchObject:
                raise NotDone(f"there is no object {path!r}") from None
            step = path.rpartition("/")[2]
            if found.backend != "workspace":
                return {"name": f"{step}.json"} | rest | {"body": json.dumps(json.loads(outgoing_text(world.content(found))), ensure_ascii=False, indent=2)}
            size = os.path.getsize(self._life._world_workspace / found.key)
            data = None if size > LARGEST else world.content(found).get("data")
        if size > LARGEST:
            raise NotDone(f"{path!r} has {size} bytes, and a work has at most {LARGEST}")
        if data is None:
            raise NotDone(f"{path!r} is a directory")
        return {"name": step} | rest | {"body": body_from(data, rest.get("name") or step)}

    # Which works and comments of the shared showcase are here.

    def _save(self) -> None:
        save(self._file, self._known)

    def known_of(self, shared: str) -> dict[str, Any]:
        """What this agent knows of the shared showcase with this name. It is of the world that is open now."""
        with self._life._world_lock:
            if self._known["shared"] != shared:
                self._known |= {"shared": shared, "seen": 0}
            return self._known

    def has_seen(self, known: dict[str, Any], number: int) -> bool:
        """All up to this number is here. False if the world is another by now."""
        with self._life._world_lock:
            if known is not self._known or self._life.world is None:
                return False
            known["seen"] = number
            self._save()
            return True

    def id_of(self, path: str) -> str | None:
        with self._life._world_lock:
            return next((id for id, there in self._known["paths"].items() if there == path), None)

    def shared_id(self, path: str) -> str | None:
        """The same for a work that may have come just now, and is noted in a moment."""
        if (id := self.id_of(path)) is None:
            with self.delivering:
                id = self.id_of(path)
        return id

    def path(self, id: str) -> str | None:
        return self._known["paths"].get(id)

    def forget(self, id: str) -> None:
        with self._life._world_lock:
            if (path := self._known["paths"].pop(id, None)) is not None:
                self._known["paths"] = {one: there for one, there in self._known["paths"].items() if not there.startswith(path + "/")}
                self._save()

    def arrived(self, known: dict[str, Any], id: str, occurred: Occurred) -> None:
        """The event with which a work or a comment came entered."""
        with self._life._world_lock:
            if known is self._known and self._life.world is not None and (path := self._life.world_happened(occurred)["object"]) is not None:
                known["paths"][id] = path
                self._save()

    @contextmanager
    def sending(self, path: str, id: str) -> Iterator[str]:
        """What is at this path is given to the shared showcase, under the id it has there or this one. That is noted before, so that it is
        not taken for one that is missing here."""
        with self._life._world_lock:
            known = self.id_of(path)
            if known is None:
                self._known["paths"][id] = path
                self._save()
        try:
            yield known or id
        except BaseException:
            if known is None:
                self.forget(id)
            raise

    # What the Agent did in a world that was put aside.

    def create_as_agent(self, known: dict[str, Any], id: str | None, kind: str, content: dict[str, Any], work: str | None = None,
                        reason: str | None = None) -> str | None:
        """Have the Agent create again a work or a comment that is its own, and say of it what is known: that it is in the shared showcase
        with this id, or the reason why it is not. The reason is noted before, so that nothing goes out that was not to."""
        life = self._life
        with life._world_lock:
            if known is not self._known or life.world is None:
                return None
            container = life.world.content(life.world.resolve(work or SHOWCASE))
            path = f"{work or SHOWCASE}/{container['works' if kind == WORK else 'comments'] + 1}"  # it will have this one
            known["brought"][path] = {"reason": reason, "request": None}
            if reason is not None:
                self._save()
            try:
                life._agent_in_world().call(SHOWCASE, PUBLISH if kind == WORK else COMMENT, content if work is None else content | {"work": work})
            except BaseException:
                del known["brought"][path]
                self._save()
                raise
            if id is not None:
                known["paths"][id] = path
            self._save()
            life._world_changed()
            return path

    def brought(self, path: str, request: str) -> dict[str, Any] | None:
        """What is known of something that `create_as_agent` created, for the first request to send it out, also when that is made again.
        Another request means it."""
        with self._life._world_lock:
            was = self._known["brought"].get(path)
            if was is None or was["request"] == request:
                return was
            if was["request"] is None:
                was["request"] = request
            else:
                del self._known["brought"][path]
            self._save()
            return was if was["request"] == request else None

    def bring_from(self, aside: Path) -> dict[str, str]:
        """Create the works that the Agent published in a world that was put aside, as far as they can be read. The works of others, and
        all comments that were sent, come from the shared showcase. A comment that was not sent is nowhere else and is noted
        until its work is here. Gives the new path of each work by the one it had."""
        moved: dict[str, str] = {}
        if not (aside / "app.db").is_file():
            return moved
        before = _nothing_known() | read(aside / "showcase.json", {}, recover=True)
        ids = {path: id for id, path in before["paths"].items()}
        store = ObjectStore(aside / "app.db", natives())
        try:
            showcase = store.component(store.top, NAME)
            works = [] if showcase is None else sorted((int(name), key) for name, key in store.components(showcase))
            for number, key in works:
                own, id = store.content(key), ids.get(f"{SHOWCASE}/{number}")
                if own["state"] == PUBLISHING and (was := before["brought"].get(f"{SHOWCASE}/{number}")) and was["reason"]:
                    own |= {"state": NOT_PUBLISHED, "reason": was["reason"]}  # it was not to go out
                if own["publisher"] == {"object": f"/{AGENT}"} and own["state"] != REMOVING:
                    if (path := self._bring_work(own, id)) is not None:
                        moved[f"{SHOWCASE}/{number}"] = path
                left = [store.content(comment) for name, comment in store.components(key) if name.isdigit()]
                self._known["comments"] += [{"work": id, "text": one["text"], "reason": one.get("reason") or NOT_SENT} for one in left
                                            if id and one["commenter"] == {"object": f"/{AGENT}"} and one["state"] == NOT_SENT]
        finally:
            store.close()
        self._save()
        return moved

    def _bring_work(self, own: dict[str, Any], id: str | None) -> str | None:
        content = {name: own[name] for name in ("title", "kind", "object", *MORE) if name in own}
        if "object" not in own:
            content["body"] = body_of(own)
        try:
            if own["state"] == PUBLISHING:  # it is not known what became of it: it is sent out
                path = self._life._agent_in_world().call(SHOWCASE, PUBLISH, content)
                if id is not None:
                    self._known["paths"][id] = path
                return path
            elif own["state"] == NOT_PUBLISHED or id is not None:
                return self.create_as_agent(self._known, id, WORK, content, reason=own.get("reason") or NOT_PUBLISHED if own["state"] == NOT_PUBLISHED else None)
        except WorldError as error:  # the object it was is gone; if it was published, the shared showcase has it
            self._life._world_warning(f"a work is not in the showcase: {own['title']!r}: {error}")
        return None

    def bring_comments(self) -> None:
        """Create the comments that were noted, now that the works of the shared showcase are here."""
        with self._life._world_lock:
            known = self._known
            left, known["comments"] = known["comments"], []
            for one in left:
                if (work := known["paths"].get(one["work"])) is not None:
                    self.create_as_agent(known, None, COMMENT, {"text": one["text"]}, work, one["reason"])
            if left:
                self._save()

    def bring_over(self) -> None:
        """Create the works that earlier versions kept in the folder `showcase` of the identity, once, as works of the Agent that are not
        published: nobody else could see them, and whether anybody shall is for the Agent to say, by `publish`. The files
        stay, under other names, and `showcase-moved.json` says that it was done and which work each of them is now."""
        folder = self._life.identity.directory
        old, marker = folder / "showcase", folder / "showcase-moved.json"
        state = read(marker, {"done": False, "works": {}}, recover=True)
        if state["done"] or not (old / "index.json").is_file() or self._life.world is None:
            return
        try:
            rows = [row for row in read(old / "index.json", []) if isinstance(row, dict) and row.get("id")]
        except (ValueError, TypeError) as error:
            self._life._world_warning(f"showcase/index.json cannot be read, and its works are not in the showcase: {error}")
            return
        for row in sorted(rows, key=lambda row: float(row.get("created") or 0)):
            if row["id"] in state["works"]:
                continue
            try:
                work = work_of(row | {"content": (old / "items" / str(row["file"])).read_bytes(), "path": None}, folder)
                work["body"] = body_from(work["body"], work["name"])
                path = self.create_as_agent(self._known, None, WORK, work, reason=FROM_BEFORE)
            except (WorldError, OSError, KeyError, ValueError) as error:
                self._life._world_warning(f"a work of showcase/index.json is not in the showcase: {row.get('title')!r}: {error}")
                path = None
            state["works"][row["id"]] = path
            save(marker, state)
        save(marker, state | {"done": True})
        for name in ("index.json", "items"):
            if (old / name).exists():
                os.replace(old / name, old / f"{name}.moved")

    # The tool of the model. All of it is done by programs of the showcase, which the Agent calls.

    def action(self, chat: str, request: dict[str, Any], op: str) -> dict[str, Any]:
        try:
            if op == "list":
                self._call(chat, "read", limit=READ_AT_MOST)
                return {"items": self.rows()}
            if op == "read":
                path = self.item(request.get("id"))["id"]
                self._call(chat, "read", work=path)
                return {"item": self.item(path)}
            if op == PUBLISH:
                as_it_is = request.get("id") and all(request.get(name) in (None, "", []) for name in ("title", "content", "path", "summary", "name", "tags"))
                work = {} if as_it_is else work_of(request, self._life.identity.workspace_dir(), objects=True)
                path = self._call(chat, PUBLISH, **work, **({"work": self.item(request["id"])["id"]} if request.get("id") else {}))
                item = self._settled(path, PUBLISHING)
                failed = item is not None and item["state"] == NOT_PUBLISHED
                return ({"error": f"it is not published: {item.get('reason')}"} if failed else {"ok": True}) | {"item": item}
            if op == REMOVE:
                item = self.item(request.get("id"))
                self._call(chat, REMOVE, work=item["id"])
                left = self._settled(item["id"], REMOVING)
                if left is not None and left["state"] != REMOVING:
                    return {"error": f"it is not removed: {left.get('reason')}"}
                return {"ok": True, "removed": item["id"]}
        except (ValueError, OSError, sqlite3.Error) as error:
            return {"error": str(error)}
        return {"error": f"unknown showcase op {op!r} (expected list, publish, read, remove)"}

    def _call(self, chat: str, program: str, **arguments: Any) -> Any:
        return self._life._world_call(chat, path=SHOWCASE, program=program, arguments=arguments)["result"]

    def _settled(self, path: str, state: str) -> dict[str, Any] | None:
        """The row of a work once it is not in this state any more, or after a while; None if it is gone."""
        until = time.monotonic() + (0 if threading.get_ident() == self._life._loop_thread_ident else SETTLES)
        while True:
            with self._life._world_received:
                receipts = self._life._world_receipts
            row = next((row for row in self.rows() if row["id"] == path), None)
            left = until - time.monotonic()
            if row is None or row["state"] != state or left <= 0 or self._life.closing.is_set():
                return row
            with self._life._world_received:
                self._life._world_received.wait_for(lambda: self._life._world_receipts != receipts, min(left, 0.5))


def _nothing_known() -> dict[str, Any]:
    """`shared` names the shared showcase, `seen` is up to where it is here, and `paths` has by its id where each work and comment is.
    `brought` and `comments` are for a world that was begun anew: what became of what is at a path, and what is still to be created."""
    return {"shared": None, "seen": 0, "paths": {}, "brought": {}, "comments": []}


def _is_work(path: str) -> bool:
    container, _, number = path.rpartition("/")
    return container == SHOWCASE and number.isdigit()


# The lines of the showcase in the tables of `world_onward`.


def turn_published(life: Life, chat: str, execution: Execution) -> None:
    work = next((row for row in life.showcase.rows() if row["id"] == execution.result), {})
    life.chats.record(chat, "showcase", quiet=True, op=PUBLISH, id=execution.result, title=work.get("title"), kind=work.get("kind"))


def turn_commented(life: Life, chat: str, execution: Execution) -> None:
    life.chats.record(chat, "showcase", quiet=True, op=COMMENT, id=execution.result)


def turn_removed(life: Life, chat: str, execution: Execution) -> None:
    life.chats.record(chat, "showcase", quiet=True, op=REMOVE, id=execution.arguments["work"])
