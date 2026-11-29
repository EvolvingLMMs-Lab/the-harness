"""Agent Home Space: ASP v0 server implementation.

Run directly via:
    python -m harness.space.serve home --dir <identity_dir>/home --listen ws://127.0.0.1:0 --owner <ed25519:...>
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
from pathlib import Path
from typing import Any

from agent_space.identity import KeyPair, load_or_create_key
from agent_space.space import ActionContext, EditContext, MemoryStore, ObserveContext, Refused, Space, SqliteStore

from .state import (
    PROTECTED_IDS,
    HomeState,
    _iso_now,
    draft_id_for,
    normalize_draft_path,
    slugify_id,
)
from .vocabulary import ACTOR_STATES, NOTE_STATUSES, VOCABULARY, build_capabilities

VIEW_HTML_PATH = Path(__file__).resolve().parent / "view" / "index.html"


def _actor_id_for(ctx: Any) -> str:
    role = getattr(getattr(ctx, "presence", None), "role", None)
    return "actor:owner" if role == "owner" else "actor:agent"


class HomeSpace:
    """An agent identity's persistent ASP v0 Home Space."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        owner_identity: str | None = None,
        agent_identity: str | None = None,
        key: KeyPair | None = None,
        doors: list[dict[str, Any]] | None = None,
        grace_seconds: float = 30.0,
    ):
        self.data_dir = Path(data_dir).resolve() if data_dir is not None else None
        self.owner_identity = owner_identity
        self.agent_identity = agent_identity
        self.home_state = HomeState(self.data_dir)
        if self.data_dir is not None:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            if key is None:
                key = load_or_create_key(self.data_dir / "space.key")
            store: Any = SqliteStore(str(self.data_dir / "space.db"))
            keep_seconds: float | None = 365 * 86400
        else:
            store = MemoryStore()
            keep_seconds = None

        profile = {
            "role": "agent",
            "owner": "owner",
            "done": {"verb": "home.set_status", "object": "actor:agent", "args": {"state": "awake"}},
        }
        self.space = Space(
            capabilities=build_capabilities(doors=doors, grace_seconds=grace_seconds),
            vocabulary=VOCABULARY,
            key=key,
            store=store,
            keep_seconds=keep_seconds,
            server={"name": "harness-home-space", "version": "0.1.0"},
            hello={
                "inspector.profile": profile,
                "harness.presence_verb": "home.set_status",
                "harness.presence_object": "actor:agent",
            },
            stop_grace=1.5,
        )

        view_html = VIEW_HTML_PATH.read_text(encoding="utf-8") if VIEW_HTML_PATH.is_file() else (
            "<!doctype html><title>Home Space</title><p>Home Space</p>"
        )
        self.view_hash = self.space.put_blob(view_html, "text/html")

        h = self.space.handlers
        h.observe = self._observe
        h.admit = self._admit
        h.edit = self._edit
        h.touches = self._touches
        h.snapshot = self.home_state.snapshot
        h.restore = self.home_state.restore
        h.views = lambda: [
            {
                "name": "home",
                "line": "Home Space workbench view.",
                "media": "text/html",
                "bundle": self.view_hash,
            }
        ]
        h.take = self._take
        h.verbs.update({
            "home.pin": self._pin,
            "home.archive": self._archive,
            "home.write_draft": self._write_draft,
            "home.read_draft": self._read_draft,
            "home.delete_draft": self._delete_draft,
            "home.publish_artifact": self._publish_artifact,
            "home.move": self._move,
            "home.set_status": self._set_status,
        })

    # -- Admission & Observation ------------------------------------------------------------

    def _admit(self, request: dict[str, Any]) -> str:
        role = request["role"]
        participant = request.get("participant")
        if role == "owner" and self.owner_identity and participant != self.owner_identity:
            raise Refused("forbidden", "only the owner key may take the owner role in this Home Space")
        if role == "agent" and self.agent_identity and participant not in (self.agent_identity, self.owner_identity):
            raise Refused("forbidden", "only this identity may take the agent role in this Home Space")
        return role

    def _observe(self, ctx: ObserveContext) -> dict[str, Any]:
        out: dict[str, Any] = {
            "structure": {
                "things": list(self.home_state.things.values()),
                "relations": list(self.home_state.relations),
            }
        }
        if "text" in ctx.forms:
            out["forms"] = {
                "text": {
                    "media": "text/plain",
                    "data": self.home_state.render_text_summary(),
                }
            }
        return out

    def _touches(self, action: dict[str, Any]) -> list[str]:
        out: list[str] = []
        if action.get("object"):
            out.append(str(action["object"]))
        args = action.get("args") or {}
        if action.get("verb") == "home.move" and args.get("to"):
            out.append(str(args["to"]))
        return out

    # -- Verbs ------------------------------------------------------------------------------

    def _pin(self, ctx: ActionContext) -> dict[str, Any]:
        args = ctx.args or {}
        title = str(args["title"]).strip()
        if not title:
            raise Refused("malformed", "note title must not be empty")
        container_id = str(args.get("container") or ctx.object or "container:board")
        # If object is an existing note, update it in place.
        existing_note = self.home_state.things.get(container_id)
        if existing_note is not None and existing_note.get("type") == "home.note":
            note_id = existing_note["id"]
            container_id = next(
                (r["to"] for r in self.home_state.relations if r.get("rel") == "home.in" and r.get("from") == note_id),
                "container:board",
            )
        else:
            if self.home_state.validate_container(container_id) is None:
                raise Refused("home.invalid_container", f"{container_id} is not a room or container")
            raw_id = args.get("id")
            if raw_id:
                note_id = str(raw_id)
                if not note_id.startswith("note:"):
                    note_id = f"note:{note_id}"
            else:
                note_id = slugify_id("note", title, set(self.home_state.things))

        prev = self.home_state.things.get(note_id)
        if prev is not None and prev.get("type") != "home.note":
            raise Refused("malformed", f"{note_id} already exists as {prev.get('type')}")

        status = str(args.get("status") or (prev.get("status") if prev else "open"))
        if status not in NOTE_STATUSES:
            raise Refused("malformed", f"invalid note status {status!r}")
        tags = list(args.get("tags")) if "tags" in args else list(prev.get("tags", [])) if prev else []
        body = str(args.get("body")) if "body" in args else (prev.get("body", "") if prev else "")
        note = {
            "id": note_id,
            "type": "home.note",
            "title": title,
            "body": body,
            "status": status,
            "tags": tags,
            "updated_at": _iso_now(),
            "meta": dict(prev.get("meta") or {}) if prev else {},
        }
        self.home_state.things[note_id] = note
        self.home_state.set_relation_in(note_id, container_id)
        self.home_state.set_relation_by(note_id, _actor_id_for(ctx))
        self.home_state.save()
        ctx.emit("home.pinned", {"id": note_id, "title": title, "status": status, "container": container_id},
                 things=[note_id, container_id])
        return {"result": {"id": note_id, "note": note}}

    def _archive(self, ctx: ActionContext) -> dict[str, Any]:
        target_id = ctx.object
        if not target_id or target_id not in self.home_state.things:
            raise Refused("home.no_such_thing", f"there is no {target_id}")
        if target_id in PROTECTED_IDS:
            raise Refused("home.protected", f"{target_id} cannot be archived or removed")
        obj = self.home_state.things[target_id]
        if obj.get("type") not in ("home.note", "home.artifact"):
            raise Refused("malformed", f"{target_id} is neither a note nor an artifact")
        remove = bool((ctx.args or {}).get("remove", False))
        if remove:
            self.home_state.remove_thing(target_id)
        else:
            obj["status"] = "archived"
            obj["updated_at"] = _iso_now()
        self.home_state.save()
        ctx.emit("home.archived", {"id": target_id, "removed": remove}, things=[target_id])
        return {"result": {"id": target_id, "removed": remove, "status": "removed" if remove else "archived"}}

    def _write_draft(self, ctx: ActionContext) -> dict[str, Any]:
        args = ctx.args or {}
        try:
            rel_path, size = self.home_state.write_draft_file(args["path"], args["content"])
        except ValueError as err:
            raise Refused("home.sandbox_path", str(err)) from None
        did = draft_id_for(rel_path)
        prev = self.home_state.things.get(did)
        title = str(args.get("title") or (prev.get("title") if prev else Path(rel_path).name))
        summary = str(args.get("summary")) if "summary" in args else (prev.get("summary", "") if prev else "")
        tags = list(args.get("tags")) if "tags" in args else list(prev.get("tags", [])) if prev else []
        draft = {
            "id": did,
            "type": "home.draft",
            "title": title,
            "path": rel_path,
            "summary": summary,
            "bytes": size,
            "tags": tags,
            "updated_at": _iso_now(),
            "meta": dict(prev.get("meta") or {}) if prev else {},
        }
        self.home_state.things[did] = draft
        self.home_state.set_relation_in(did, "container:desk")
        self.home_state.set_relation_by(did, _actor_id_for(ctx))
        self.home_state.save()
        ctx.emit("home.draft_written", {"id": did, "path": rel_path, "bytes": size}, things=[did, "container:desk"])
        return {"result": {"id": did, "path": rel_path, "bytes": size}}

    def _resolve_draft(self, obj_id: str | None, path_arg: str | None) -> tuple[str, str]:
        if obj_id and obj_id in self.home_state.things:
            obj = self.home_state.things[obj_id]
            if obj.get("type") != "home.draft":
                raise Refused("malformed", f"{obj_id} is not a draft")
            return obj_id, str(obj["path"])
        if path_arg:
            try:
                norm = normalize_draft_path(path_arg)
            except ValueError as err:
                raise Refused("home.sandbox_path", str(err)) from None
            did = draft_id_for(norm)
            if did in self.home_state.things:
                return did, norm
            return did, norm
        raise Refused("home.no_such_thing", "draft object or path is required")

    def _read_draft(self, ctx: ActionContext) -> dict[str, Any]:
        args = ctx.args or {}
        did, rel_path = self._resolve_draft(ctx.object, args.get("path"))
        try:
            content = self.home_state.read_draft_file(rel_path)
        except ValueError as err:
            raise Refused("home.sandbox_path", str(err)) from None
        except FileNotFoundError:
            raise Refused("home.no_such_thing", f"no draft at {rel_path}") from None
        return {"result": {"id": did, "path": rel_path, "content": content, "bytes": len(content.encode("utf-8"))}}

    def _delete_draft(self, ctx: ActionContext) -> dict[str, Any]:
        args = ctx.args or {}
        did, rel_path = self._resolve_draft(ctx.object, args.get("path"))
        if did not in self.home_state.things:
            raise Refused("home.no_such_thing", f"there is no draft {did}")
        try:
            self.home_state.delete_draft_file(rel_path)
        except ValueError as err:
            raise Refused("home.sandbox_path", str(err)) from None
        self.home_state.remove_thing(did)
        self.home_state.save()
        ctx.emit("home.draft_deleted", {"id": did, "path": rel_path}, things=[did, "container:desk"])
        return {"result": {"id": did, "path": rel_path, "deleted": True}}

    def _publish_artifact(self, ctx: ActionContext) -> dict[str, Any]:
        args = ctx.args or {}
        title = str(args["title"]).strip()
        if not title:
            raise Refused("malformed", "artifact title must not be empty")
        container_id = str(args.get("container") or ctx.object or "container:shelf")
        if self.home_state.validate_container(container_id) is None:
            raise Refused("home.invalid_container", f"{container_id} is not a room or container")

        body = str(args.get("body") or "")
        draft_ref = args.get("draft")
        draft_path = None
        if draft_ref:
            _, draft_path = self._resolve_draft(
                str(draft_ref) if str(draft_ref) in self.home_state.things else None,
                str(draft_ref),
            )
            try:
                body = self.home_state.read_draft_file(draft_path)
            except ValueError as err:
                raise Refused("home.sandbox_path", str(err)) from None
            except FileNotFoundError:
                raise Refused("home.no_such_thing", f"no draft {draft_ref}") from None

        raw_id = args.get("id")
        if raw_id:
            aid = str(raw_id)
            if not aid.startswith("artifact:"):
                aid = f"artifact:{aid}"
        else:
            aid = slugify_id("artifact", title, set(self.home_state.things))

        artifact = {
            "id": aid,
            "type": "home.artifact",
            "title": title,
            "summary": str(args.get("summary") or ""),
            "body": body,
            "status": "published",
            "source_chat": str(args.get("source_chat") or ""),
            "tags": list(args.get("tags") or []),
            "updated_at": _iso_now(),
            "meta": {"from_draft": draft_path} if draft_path else {},
        }
        self.home_state.things[aid] = artifact
        self.home_state.set_relation_in(aid, container_id)
        self.home_state.set_relation_by(aid, _actor_id_for(ctx))
        self.home_state.save()
        ctx.emit("home.artifact_published", {"id": aid, "title": title, "container": container_id},
                 things=[aid, container_id])
        return {"result": {"id": aid, "artifact": artifact}}

    def _move(self, ctx: ActionContext) -> dict[str, Any]:
        target_id = ctx.object
        dest_id = str((ctx.args or {}).get("to") or "")
        if not target_id or target_id not in self.home_state.things:
            raise Refused("home.no_such_thing", f"there is no {target_id}")
        if target_id == "room:studio":
            raise Refused("home.protected", "the root room cannot be moved")
        if target_id == dest_id:
            raise Refused("home.invalid_container", "a thing cannot be placed inside itself")
        if self.home_state.validate_container(dest_id) is None:
            raise Refused("home.invalid_container", f"{dest_id} is not a room or container")
        self.home_state.set_relation_in(target_id, dest_id)
        self.home_state.things[target_id]["updated_at"] = _iso_now()
        self.home_state.save()
        ctx.emit("home.moved", {"thing": target_id, "to": dest_id}, things=[target_id, dest_id])
        return {"result": {"thing": target_id, "to": dest_id}}

    def _set_status(self, ctx: ActionContext) -> dict[str, Any]:
        actor_id = ctx.object or _actor_id_for(ctx)
        actor = self.home_state.things.get(actor_id)
        if actor is None or actor.get("type") != "home.actor":
            raise Refused("home.no_such_thing", f"there is no actor {actor_id}")
        args = ctx.args or {}
        state = str(args["state"])
        if state not in ACTOR_STATES:
            raise Refused("malformed", f"invalid actor state {state!r}")
        actor["state"] = state
        if "where" in args:
            actor["where"] = str(args["where"])
        if "note" in args:
            actor["note"] = str(args["note"])
        actor["updated_at"] = _iso_now()
        self.home_state.save()
        ctx.emit(
            "home.status_changed",
            {"actor": actor_id, "state": state, "where": actor.get("where", "home"), "note": actor.get("note", "")},
            things=[actor_id],
        )
        return {"result": {"actor": actor_id, "state": state, "where": actor.get("where", "home")}}

    # -- Edit & Door Take -------------------------------------------------------------------

    def _edit(self, ctx: EditContext) -> dict[str, Any]:
        nxt = copy.deepcopy(self.home_state.data)
        changed: list[str] = []
        for change in ctx.changes or []:
            op = change.get("op")
            if op == "add":
                item = copy.deepcopy(change["thing"])
                tid = item["id"]
                if tid in nxt["things"]:
                    raise Refused("constraint", f"{tid} already exists", {"constraint": "home.unique_id"})
                if item.get("type") not in VOCABULARY["types"]:
                    raise Refused("malformed", f"unknown type {item.get('type')!r}")
                item.setdefault("updated_at", _iso_now())
                nxt["things"][tid] = item
                changed.append(tid)
            elif op == "set":
                tid = change["thing"]
                obj = nxt["things"].get(tid)
                if obj is None:
                    raise Refused("home.no_such_thing", f"there is no {tid}")
                prop = change["property"]
                if prop in ("id", "type"):
                    raise Refused("malformed", f"{prop} cannot be modified")
                obj[prop] = change["value"]
                obj["updated_at"] = _iso_now()
                changed.append(tid)
            elif op == "remove":
                tid = change["thing"]
                if tid not in nxt["things"]:
                    raise Refused("home.no_such_thing", f"there is no {tid}")
                if tid in PROTECTED_IDS:
                    raise Refused("home.protected", f"{tid} cannot be removed")
                del nxt["things"][tid]
                nxt["relations"] = [r for r in nxt["relations"] if tid not in (r.get("from"), r.get("to"))]
                changed.append(tid)
            elif op == "relate":
                rel = dict(change["relation"])
                if rel.get("from") not in nxt["things"] or rel.get("to") not in nxt["things"]:
                    raise Refused("home.no_such_thing", "both endpoints must exist")
                nxt["relations"].append(rel)
                changed.extend([rel["from"], rel["to"]])
            elif op == "unrelate":
                rel = change["relation"]
                nxt["relations"] = [
                    r for r in nxt["relations"]
                    if not (r.get("rel") == rel.get("rel") and r.get("from") == rel.get("from") and r.get("to") == rel.get("to"))
                ]
                changed.extend([rel.get("from", ""), rel.get("to", "")])
            else:
                raise Refused("malformed", f"unsupported edit op {op!r}")

        bad = self.home_state.validate_graph(nxt)
        if bad:
            raise Refused("constraint" if bad[0] != "home.protected" else "home.protected", bad[1], {"constraint": bad[0]})

        self.home_state.data = nxt
        self.home_state.save()
        unique = [x for x in dict.fromkeys(changed) if x]
        ctx.emit("home.edited", {"changes": ctx.changes}, things=unique)
        return {"things": unique, "result": {"changed": unique}}

    def _take(self, req: dict[str, Any]) -> dict[str, Any]:
        """Receive a thing handed over through a Door, using ASP nearest-parent type fallback."""
        incoming = dict(req["thing"])
        as_type = str(req["as"])
        base = str(incoming.get("id") or "item").split("@", 1)[0]
        tid = f"{base}@home"
        idx = 2
        while tid in self.home_state.things:
            tid = f"{base}@home-{idx}"
            idx += 1
        stored = {k: v for k, v in incoming.items() if k != "parents"}
        stored["id"] = tid
        stored["type"] = as_type
        stored.setdefault("title", base)
        stored["updated_at"] = _iso_now()
        self.home_state.things[tid] = stored
        dest = "container:shelf" if as_type == "home.artifact" else (
            "container:board" if as_type == "home.note" else "room:studio"
        )
        self.home_state.set_relation_in(tid, dest)
        self.home_state.save()
        self.space.emit("home.arrived", {"thing": tid, "as": as_type, "container": dest}, things=[tid, dest])
        return {"thing": tid}

    # -- Serving ----------------------------------------------------------------------------

    async def serve(self, listen: str = "ws://127.0.0.1:0", ready=None) -> None:
        listener = await self.space.listen(listen)
        if ready:
            ready(listener.address)
        await self.space.wait_closed()


def create_home_space(
    *,
    data_dir: Path | None = None,
    owner_identity: str | None = None,
    agent_identity: str | None = None,
    key: KeyPair | None = None,
    doors: list[dict[str, Any]] | None = None,
    grace_seconds: float = 30.0,
) -> HomeSpace:
    return HomeSpace(
        data_dir=data_dir,
        owner_identity=owner_identity,
        agent_identity=agent_identity,
        key=key,
        doors=doors,
        grace_seconds=grace_seconds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="harness space home", description="Agent persistent Home Space (ASP v0)")
    parser.add_argument("--dir", "--data", dest="data_dir", help="persistent folder for Home Space state, db, and workspace/")
    parser.add_argument("--listen", default="ws://127.0.0.1:0", help="WebSocket address to listen on")
    parser.add_argument("--owner", help="identity (ed25519:...) allowed to take the owner role")
    parser.add_argument("--agent", help="identity (ed25519:...) allowed to take the agent role")
    parser.add_argument("--door-to", help="optional remote ASP space address to expose as door:out")
    parser.add_argument("--door-space", help="optional remote ASP space identity for door:out")
    args = parser.parse_args(argv)

    doors = []
    if args.door_to:
        door: dict[str, Any] = {"thing": "door:out", "to": args.door_to}
        if args.door_space:
            door["space"] = args.door_space
        doors.append(door)

    data_dir = Path(args.data_dir) if args.data_dir else None
    home = HomeSpace(data_dir=data_dir, owner_identity=args.owner, agent_identity=args.agent, doors=doors)

    def ready(address: str) -> None:
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    asyncio.run(home.serve(args.listen, ready=ready))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
