"""The showcase of an agent as what is outside its world has it: the frontends and the shared showcase.

The works and the comments are objects of the world, `/App/showcase/<number>` and `/App/showcase/<number>/<number>`
(`harness_agent.app.showcase`). They are read here without a program being executed. A work is shown as a row: `id` is its path, and
`by` who published it: "owner", "agent" or the name of another participant.

Beside the world, whose paths it holds, is kept which of them the works and comments of the shared showcase are, and up to where
this agent knows what happened there (`world_showcase`).
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from harness_agent.app import APP, NOT_SENT
from harness_agent.app.showcase import COMMENT, KEPT, MORE, NAME, NOT_PUBLISHED, PUBLISHED, PUBLISHING, READ_AT_MOST, REMOVING, WORK, body_of
from harness_agent.memory.state import read, save
from harness_agent.places.showcase import LARGEST, body_from, mime_of, work_of
from harness_agent.runtime.life_component import LifeComponent
from harness_agent.runtime.unopened_world import UnopenedWorld
from harness_agent.runtime.who import AGENT_ITSELF, called
from harness_agent.runtime.world_outside import NotDone
from harness_agent.world import NoSuchObject, WorldError
from harness_agent.world.programs import outgoing_text

if TYPE_CHECKING:
    from harness_agent.runtime.life import Life

SHOWCASE = f"/{APP}/{NAME}"
FROM_BEFORE = "it is from an earlier version and was not published yet"  # why a work that was brought over is not published
_MIME = {"markdown": "text/markdown", "html": "text/html"}  # of a work without the name of a file


class LifeShowcase(LifeComponent):
    KEEPS = "works of the agent"

    def __init__(self, life: Life) -> None:
        super().__init__(life)
        self._file: Path | None = None
        self._known: dict[str, Any] = _nothing_known()
        self._rows: tuple[int, list[dict[str, Any]]] | None = None  # as they were read last, and after which execution

    def world_opened(self, folder: Path) -> None:
        self._file = folder / "showcase.json"
        self._known, self._rows = _nothing_known() | read(self._file, {}, recover=True), None

    # Reading. Nothing is executed for it.

    def _works(self) -> list[tuple[str, Any]]:
        """The works that somebody made here or shared. What can be installed is a work too, and the frontends have that where things are connected."""
        with self._life.seeing_world() as world:
            if world is None:
                return []
            offers = set(world.content(world.resolve(SHOWCASE)).get("offers", {}).values())
            return [(name, held) for name, held in world.components(world.resolve(SHOWCASE)) if name not in offers]

    def count(self) -> int:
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
        comments = [{"id": f"{path}/{name}", "by": called(one["by"]), "text": one["text"], "time": one["time"], "state": one["state"],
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
                "tags": own.get("tags", []), "created": own["time"], "updated": own.get("changed", own["time"]), "by": called(own["by"]),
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
            file = world.beside_file(found)
            if file is None and found.backend == "workspace" and (self._life._world_workspace / world.path(found)[1:]).is_dir():
                raise NotDone(f"{path!r} is a directory")
            if file is None:
                return {"name": f"{step}.json"} | rest | {"body": json.dumps(json.loads(outgoing_text(world.content(found))), ensure_ascii=False, indent=2)}
            if file[0] > LARGEST:
                raise NotDone(f"{path!r} has {file[0]} bytes, and a work has at most {LARGEST}")
            data = world.content(found)["data"]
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

    def has_seen(self, number: int) -> None:
        """All up to this number is here."""
        with self._life._world_lock:
            self._known["seen"] = number
            self._save()

    def id_of(self, path: str) -> str | None:
        with self._life._world_lock:
            return next((id for id, there in self._known["paths"].items() if there == path), None)

    def path(self, id: str) -> str | None:
        return self._known["paths"].get(id)

    def forget(self, id: str) -> None:
        with self._life._world_lock:
            if (path := self._known["paths"].pop(id, None)) is not None:
                self._known["paths"] = {one: there for one, there in self._known["paths"].items() if not there.startswith(path + "/")}
                self._save()

    def arrives(self, id: str, kind: str, **value: Any) -> None:
        """Have what somebody published be in the world, and note which one it is: nobody finds it there before that."""
        with self._life._world_lock:
            if (path := self._must_occur(NAME, kind, id=id, **value)["object"]) is not None:
                self._known["paths"][id] = path
                self._save()

    def is_so(self, path: str, content: dict[str, Any]) -> bool:
        """Whether the work at this path is this one already. What was changed twice before anybody here looked is taken as it is then, once."""
        own = self._life._content_there(path)
        return own is not None and own["state"] == PUBLISHED and _what_is_said(own) == content

    def changes(self, path: str, kind: str, **value: Any) -> None:
        """Have what was done with a work that is here be so in the world too."""
        self._must_occur(NAME, kind, object=path, **value)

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

    def keep(self, id: str | None, kind: str, content: dict[str, Any], state: str, work: str | None = None, reason: str | None = None) -> str:
        """Have a work of the Agent, or a comment of it on a `work`, be in this world as it was in an earlier one. With an `id` it is that one
        of the shared showcase."""
        with self._life._world_lock:  # so that it is noted before anybody else asks for it
            path = self._must_occur(NAME, KEPT, content=content | {"by": AGENT_ITSELF, "state": state} | ({} if reason is None else {"reason": reason}), object=work)["object"]
            if id is not None:
                self._known["paths"][id] = path
                self._save()
            return path

    def bring_from(self, before: UnopenedWorld) -> None:
        """The works that the Agent published there. Those of others, and all comments that were sent, come from the shared showcase. A comment that was not sent is nowhere else
        and is noted until its work is here."""
        if (showcase := before.component(NAME)) is None:
            return
        known = _nothing_known() | before.beside("showcase.json", {})
        ids = {path: id for id, path in known["paths"].items()}
        for number, work in showcase.numbered():
            path, own = f"{SHOWCASE}/{number}", work.content()
            id = ids.get(path)
            if own["state"] == PUBLISHING and (was := known.get("brought", {}).get(path)) and was["reason"]:
                own |= {"state": NOT_PUBLISHED, "reason": was["reason"]}  # an earlier version noted that it was not to go out
            if own["by"] == AGENT_ITSELF and own["state"] != REMOVING and (new := self._bring_work(own, id)) is not None:
                before.moved[path] = new
            left = [comment.content() for _, comment in work.numbered()]
            self._known["comments"] += [{"work": id, "text": one["text"], "reason": one.get("reason") or NOT_SENT} for one in left
                                        if id and one["by"] == AGENT_ITSELF and one["state"] == NOT_SENT]
        self._save()

    def _bring_work(self, own: dict[str, Any], id: str | None) -> str | None:
        content = _what_is_said(own)
        try:
            if own["state"] in (PUBLISHING, NOT_PUBLISHED):  # of the first it is not known what became of it: it is sent out
                return self.keep(id, WORK, content, own["state"], reason=own.get("reason"))
            if id is not None:
                return self.keep(id, WORK, content, PUBLISHED)
        except WorldError as error:  # the object it was is gone; if it was published, the shared showcase has it
            self._life._world_warning(f"a work is not in the showcase: {own['title']!r}: {error}")
        return None

    def bring_comments(self) -> None:
        """Create the comments that were noted, now that the works of the shared showcase are here."""
        left, self._known["comments"] = self._known["comments"], []
        for one in left:
            if (work := self.path(one["work"])) is not None:
                self.keep(None, COMMENT, {"text": one["text"]}, NOT_SENT, work, one["reason"])
        if left:
            self._save()

    def bring_over(self) -> None:
        """What earlier versions kept in the folder `showcase` of the identity comes in as works of the Agent that are not published: nobody else could see them, and whether anybody
        shall is for the Agent to say, by `publish`."""
        folder = self._life.identity.directory / "showcase"
        self._bring_files(folder / "index.json", marker="showcase-moved.json", called="works", rows=_earlier_works, bring=self._bring_earlier, with_it=[folder / "items"])

    def _bring_earlier(self, row: dict[str, Any]) -> str:
        folder = self._life.identity.directory
        work = work_of(row | {"content": (folder / "showcase" / "items" / str(row["file"])).read_bytes(), "path": None}, folder)
        work["body"] = body_from(work["body"], work["name"])
        return self.keep(None, WORK, work, NOT_PUBLISHED, reason=FROM_BEFORE)


def _earlier_works(kept: Any) -> Iterable[dict[str, Any]]:
    return sorted((row for row in kept if isinstance(row, dict) and row.get("id")), key=lambda row: float(row.get("created") or 0))


def _what_is_said(own: dict[str, Any]) -> dict[str, Any]:
    """What was published, of a work with this content."""
    return {name: own[name] for name in ("title", "kind", "object", *MORE) if name in own} | ({} if "object" in own else {"body": body_of(own)})


def _nothing_known() -> dict[str, Any]:
    """`shared` names the shared showcase, `seen` is up to where it is here, and `paths` has by its id where each work and comment is.
    `comments` is for a world that was begun anew: those that are still to be created."""
    return {"shared": None, "seen": 0, "paths": {}, "comments": []}


def _is_work(path: str) -> bool:
    container, _, number = path.rpartition("/")
    return container == SHOWCASE and number.isdigit()
