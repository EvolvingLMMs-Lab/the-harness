"""/spaces (/space, /home): interactive terminal browser for any connected ASP v0 Space.

Aligned with calendar.py, connectors.py, library.py, and agent-space tui:
- Full-screen keyboard overlay that exits cleanly back to the active conversation without
  dropping drafts or interrupting running tasks.
- Works uniformly for the built-in Home Space and any connected external ws:// or packaged
  ASP Space (zero space-specific hardcoding):
    - Spaces list: Enter inspect · c open space chat · a connect · o proactive · x disconnect
    - Inside a Space: s structure · t text · r record · Enter read thing · e edit field ·
      v/a run verb (auto-filtered by thing type ancestry) · c open space chat · g refresh
- Preserves all five ASP outcomes (✓ done, ⊘ refused, ✗ failed, – cancelled, ? unknown with
  explicit known/unconfirmed details) through the host's /api/agent/space Owner presence.
"""

from __future__ import annotations

import asyncio
import json

from . import views
from .agent import MARKS

PROACTIVE_ORDER = ("off", "learn", "do")
LIST_KEYS = ["a", "c", "o", "x", "delete", "r"]
LIST_HINT = "↑ ↓ move · Enter inspect · c chat · a connect · o proactive · x disconnect · r refresh · esc back"
SPACE_KEYS = ["s", "t", "r", "e", "v", "a", "c", "g"]
SPACE_HINT = "s structure · t text · r record · Enter read · e edit · v/a act · c chat · g refresh · esc back"


# ── Pure testable contract helpers ──

def verbs_for_thing(vocabulary: dict | None, thing: dict | None = None) -> list[tuple[str, dict]]:
    """Return sorted (verb_name, decl) pairs applicable to `thing` via single-inheritance type ancestry."""
    vocab = vocabulary or {}
    verbs = vocab.get("verbs") or {}
    types = vocab.get("types") or {}
    entries = sorted(((str(k), dict(v or {})) for k, v in verbs.items()), key=lambda item: item[0])
    if not thing or not thing.get("type"):
        return entries
    ancestry = {str(thing["type"])}
    cur = types.get(str(thing["type"]))
    while isinstance(cur, dict) and cur.get("parent") and str(cur["parent"]) not in ancestry:
        parent = str(cur["parent"])
        ancestry.add(parent)
        cur = types.get(parent)
    return [(name, decl) for name, decl in entries if not decl.get("object") or str(decl["object"]) in ancestry]


def editable_fields(thing: dict | None) -> list[tuple[str, object]]:
    if not isinstance(thing, dict):
        return []
    skip = {"id", "type", "updated_at", "meta"}
    return [
        (k, v) for k, v in thing.items()
        if k not in skip and isinstance(v, (str, int, float, bool))
    ]


def format_outcome(outcome: dict | None) -> tuple[str, str]:
    """Return (text, style) formatting all five ASP outcomes including unknown's known/unconfirmed."""
    if not isinstance(outcome, dict):
        return "✓ done", "green"
    end = str(outcome.get("end") or "done")
    sym, color = MARKS.get(end, ("·", "dim"))
    seq = f" #{outcome['seq']}" if outcome.get("seq") is not None else ""
    reason = outcome.get("reason")
    if isinstance(reason, dict):
        why = ": ".join(str(p) for p in (reason.get("code"), reason.get("text")) if p)
    elif reason:
        why = str(reason)
    else:
        why = ""
    parts = [f"{sym} {end}{seq}"]
    if why:
        parts.append(why)
    if end == "unknown":
        known = outcome.get("known")
        unconf = outcome.get("unconfirmed")
        if isinstance(known, dict) and known:
            parts.append(f"known={json.dumps(known, ensure_ascii=False)}")
        if isinstance(unconf, list) and unconf:
            parts.append(f"unconfirmed={', '.join(str(x) for x in unconf)}")
    effects = outcome.get("effects")
    if end in ("failed", "cancelled", "unknown") and isinstance(effects, list) and effects:
        parts.append(f"effects={len(effects)}")
    if end == "done" and isinstance(outcome.get("result"), dict):
        rid = outcome["result"].get("id") or outcome["result"].get("changed")
        if rid is not None:
            parts.append(str(rid))
    return " · ".join(parts), color


def space_rows(places: list[dict]) -> tuple[list[str], list[dict]]:
    rows: list[str] = []
    items: list[dict] = []
    for p in places:
        if p.get("channel"):
            continue
        title = str(p.get("title") or p.get("id") or "")
        pid = str(p.get("id") or "")
        status = "online" if p.get("online") else "offline"
        seq = f"seq {p.get('seq', 0)}"
        pro = f"proactive:{p.get('proactive') or 'off'}"
        flags = " · ".join(part for part in (
            "system" if p.get("system") else "",
            "views" if p.get("has_views") else "",
        ) if part)
        rows.append(f"{title[:22]:<22} {pid[:14]:<14} {status:<8} {seq:<9} {pro:<15} {flags}".rstrip())
        items.append(p)
    return rows, items


def structure_rows(observation: dict | None) -> tuple[list[str], list[int], list[object]]:
    struct = (observation or {}).get("structure") or {}
    things = list(struct.get("things") or [])
    relations = list(struct.get("relations") or [])
    by_type: dict[str, list[dict]] = {}
    for t in things:
        by_type.setdefault(str(t.get("type") or "unknown"), []).append(t)
    rows: list[str] = []
    headers: list[int] = []
    items: list[object] = []
    for ttype in sorted(by_type):
        group = by_type[ttype]
        headers.append(len(rows))
        rows.append(f"{ttype} ({len(group)})")
        items.append(None)
        for thing in group:
            label = str(thing.get("title") or thing.get("name") or thing.get("path") or thing.get("id") or "")
            tid = str(thing.get("id") or "")
            preview = " · ".join(f"{k}={str(v)[:36]}" for k, v in editable_fields(thing)[:3])
            rows.append(f"  {label[:28]:<28} {tid[:22]:<22} {preview}".rstrip())
            items.append(("thing", thing))
    if relations:
        headers.append(len(rows))
        rows.append(f"relations ({len(relations)})")
        items.append(None)
        for rel in relations:
            rows.append(f"  {rel.get('from', '')} --{rel.get('rel', '')}--> {rel.get('to', '')}")
            items.append(("relation", rel))
    return rows, headers, items


def record_rows(entries: list[dict], owner_presence: str | None = None, agent_presence: str | None = None) -> tuple[list[str], list[dict]]:
    rows: list[str] = []
    ordered = list(reversed(entries or []))
    for e in ordered:
        src = str(e.get("source") or "space")
        if owner_presence and src == f"presence/{owner_presence}":
            who = "owner"
        elif agent_presence and src == f"presence/{agent_presence}":
            who = "agent"
        else:
            who = src
        kind = str(e.get("type") or "")
        data = e.get("data") if isinstance(e.get("data"), dict) else {}
        end = data.get("end") or e.get("end") or ""
        mark = MARKS.get(str(end), ("",))[0] if end else ""
        tail = " ".join(str(p) for p in (
            f"{mark} {end}".strip() if end else "",
            e.get("verb") or data.get("verb") or "",
            data.get("title") or data.get("path") or data.get("thing") or data.get("item") or "",
        ) if p)
        rows.append(f"#{str(e.get('seq', '?')):<5} {who[:14]:<14} {kind[:22]:<22} {tail}".rstrip())
    return rows, ordered


# ── Interactive TUI flows ──

async def _connect_space(client, available: list[dict], note) -> str | None:
    choices = ["Remote address (ws://...)"]
    pkg_choices = [s for s in (available or []) if not s.get("system")]
    for s in pkg_choices:
        choices.append(f"Package: {s['name']} — {s.get('line') or s.get('package') or ''}")
    pick = await views.choose("Connect Space", choices, hint="↑ ↓ move · Enter select · Esc cancel")
    if pick is None:
        return None
    body: dict = {"action": "connect", "kind": "space"}
    if pick == 0:
        addr = await views.ask("Space WebSocket address (e.g. ws://127.0.0.1:7777)")
        if not addr or not addr.strip():
            return None
        body["address"] = addr.strip()
        title = await views.ask("Title (optional)")
        if title and title.strip():
            body["title"] = title.strip()
        token = await views.ask("Token (optional)", secret=True)
        if token and token.strip():
            body["token"] = token.strip()
        role = await views.ask("Role (optional, e.g. member)")
        if role and role.strip():
            body["role"] = role.strip()
    else:
        spec = pkg_choices[pick - 1]
        body["serve"] = [spec["name"]]
        title = await views.ask(f"Title (default: {spec['name']})")
        if title and title.strip():
            body["title"] = title.strip()
    try:
        res = await asyncio.to_thread(client.post, "places", body)
    except Exception as error:  # noqa: BLE001
        await views.failed("Could not connect Space", error)
        return None
    pid = (res or {}).get("place")
    if note and pid:
        note(f"Space connected: {pid}")
    return pid


async def _run_verb(client, place_id: str, state_data: dict, selected_thing: dict | None, note) -> str:
    vocab = state_data.get("vocabulary") or {}
    candidates = verbs_for_thing(vocab, selected_thing)
    if not candidates:
        return "No verbs declared for this selection."
    labels = [
        f"{name:<26} [{decl.get('effect', 'change'):<8}] {str(decl.get('line') or '')[:48]}"
        for name, decl in candidates
    ]
    idx = await views.choose(
        f"Act in {place_id}" + (f" · on {selected_thing['id']}" if selected_thing else ""),
        labels,
        hint="↑ ↓ move · type to filter · Enter select · Esc cancel",
    )
    if idx is None:
        return ""
    verb_name, decl = candidates[idx]
    obj_id = selected_thing["id"] if selected_thing else None
    if obj_id is None and decl.get("object"):
        things = ((state_data.get("observation") or {}).get("structure") or {}).get("things") or []
        matching = [t for t in things if t.get("type") == decl.get("object")] or things
        if matching:
            obj_idx = await views.choose(
                f"Target object for {verb_name} ({decl.get('object')})",
                ["(none)"] + [f"{t['id']} — {t.get('title') or t.get('name') or t.get('type') or ''}" for t in matching],
            )
            if obj_idx is None:
                return ""
            if obj_idx > 0:
                obj_id = matching[obj_idx - 1]["id"]
    params_schema = decl.get("params") or {}
    props = params_schema.get("properties") or {}
    required = list(params_schema.get("required") or [])
    args: dict = {}
    if required:
        for field in required:
            fspec = props.get(field) or {}
            hint_type = fspec.get("enum") or fspec.get("type") or "value"
            raw = await views.ask(f"{verb_name} · {field} ({hint_type})")
            if raw is None:
                return ""
            val = raw.strip()
            if fspec.get("type") == "integer":
                args[field] = int(val)
            elif fspec.get("type") == "number":
                args[field] = float(val)
            elif fspec.get("type") == "boolean":
                args[field] = val.lower() in ("1", "true", "yes", "y")
            else:
                args[field] = val
    elif props:
        raw_json = await views.ask(f"{verb_name} · JSON args (optional)", default="{}")
        if raw_json is None:
            return ""
        text = raw_json.strip()
        if text:
            try:
                parsed = json.loads(text)
                if not isinstance(parsed, dict):
                    raise ValueError("JSON args must be an object")
                args = parsed
            except Exception as err:  # noqa: BLE001
                return f"✗ invalid JSON args: {err}"
    seq = (state_data.get("observation") or {}).get("seq")
    payload: dict = {"op": "act", "place": place_id, "verb": verb_name, "args": args}
    if obj_id:
        payload["object"] = obj_id
    if seq is not None:
        payload["basis"] = seq
    try:
        res = await asyncio.to_thread(client.post, "space", payload)
    except Exception as error:  # noqa: BLE001
        await views.failed(f"{verb_name} failed", error)
        return ""
    msg, color = format_outcome((res or {}).get("outcome"))
    if note:
        note(f"Space {place_id} · {verb_name}: {msg}", color)
    return msg


async def _edit_thing(client, place_id: str, state_data: dict, thing: dict, note) -> str:
    caps = (state_data.get("capabilities") or {}).get("edit") or {}
    if "set" not in (caps.get("changes") or []):
        return "⊘ Space does not allow edit(set)."
    fields = editable_fields(thing)
    if not fields:
        return "No editable scalar fields on this thing."
    idx = await views.choose(
        f"Edit {thing['id']}",
        [f"{k:<18} {str(v)[:60]}" for k, v in fields],
    )
    if idx is None:
        return ""
    prop, cur_val = fields[idx]
    new_val = await views.ask(f"Set {thing['id']}.{prop}", default=str(cur_val))
    if new_val is None:
        return ""
    seq = (state_data.get("observation") or {}).get("seq")
    payload: dict = {
        "op": "edit",
        "place": place_id,
        "changes": [{"op": "set", "thing": thing["id"], "property": prop, "value": new_val}],
    }
    if seq is not None:
        payload["basis"] = seq
    try:
        res = await asyncio.to_thread(client.post, "space", payload)
    except Exception as error:  # noqa: BLE001
        await views.failed("Edit failed", error)
        return ""
    msg, color = format_outcome((res or {}).get("outcome"))
    if note:
        note(f"Space {place_id} · edit {thing['id']}.{prop}: {msg}", color)
    return msg


async def inspect_space(client, place_id: str, note=None, *, open_chat=None) -> bool:
    """Inspect and interact with a single Space. Returns True if caller should exit to chat."""
    mode = "structure"  # structure | text | record
    status_line = ""
    cursor = 0
    while True:
        try:
            data = await asyncio.to_thread(client.get, "space", place=place_id, op="state")
        except Exception as error:  # noqa: BLE001
            await views.failed(f"Could not read Space {place_id!r}", error)
            return False
        if not data or not data.get("online"):
            await views.read(
                f"Space · {place_id} (offline)",
                str((data or {}).get("error") or f"Space {place_id!r} is offline."),
            )
            return False

        obs = data.get("observation") or {}
        seq = obs.get("seq", 0)
        title = data.get("title") or place_id
        owner_tag = data.get("owner_mode") or "owner"
        pro = data.get("proactive") or "off"
        top = f"{title} ({place_id}) · seq {seq} · proactive:{pro} · mode:{owner_tag} · view:{mode}"
        if status_line:
            top += f"\n{status_line}"

        if mode == "text":
            summary = (((obs.get("forms") or {}).get("text") or {}).get("data") or "").strip()
            lines = summary.splitlines() if summary else ["(no text form declared)"]
            headers = []
            items: list[object] = [None] * len(lines)
        elif mode == "record":
            lines, rec_items = record_rows(
                data.get("record") or [],
                owner_presence=data.get("owner_presence"),
                agent_presence=data.get("agent_presence"),
            )
            headers = []
            items = [("record", r) for r in rec_items]
        else:
            lines, headers, items = structure_rows(obs)

        picked = await views.browse(
            f"Space · {title}",
            lines,
            top=top,
            hint=SPACE_HINT,
            current=cursor,
            headers=headers,
            keys=SPACE_KEYS,
            empty="Empty space.",
        )
        if picked is None:
            return False
        key, at = picked
        if at is not None:
            cursor = at
        selected = items[at] if (at is not None and 0 <= at < len(items)) else None

        if key == "s":
            mode, cursor = "structure", 0
        elif key == "t":
            mode, cursor = "text", 0
        elif key == "r":
            mode, cursor = "record", 0
        elif key == "g":
            status_line = ""
        elif key == "c" and callable(open_chat):
            try:
                res = await asyncio.to_thread(client.post, "space", {"op": "chat", "place": place_id})
                chat_id = (res or {}).get("chat")
                if chat_id:
                    open_chat(chat_id, title)
                    return True
            except Exception as error:  # noqa: BLE001
                await views.failed("Could not open Space conversation", error)
        elif key == "enter" and isinstance(selected, tuple):
            kind, payload = selected
            await views.read(f"{title} · {kind}", json.dumps(payload, ensure_ascii=False, indent=2))
        elif key == "e" and isinstance(selected, tuple) and selected[0] == "thing":
            status_line = await _edit_thing(client, place_id, data, selected[1], note)
        elif key in ("v", "a"):
            thing = selected[1] if (key == "a" and isinstance(selected, tuple) and selected[0] == "thing") else None
            status_line = await _run_verb(client, place_id, data, thing, note)


async def spaces_view(client, note=None, *, open_chat=None, initial_place: str | None = None) -> None:
    """/spaces (/space, /home): list connected ASP Spaces, connect/disconnect, or inspect one directly."""
    if initial_place:
        await inspect_space(client, initial_place, note, open_chat=open_chat)
        return
    cursor = 0
    while True:
        try:
            listed = await asyncio.to_thread(client.get, "space", op="list")
        except Exception as error:  # noqa: BLE001
            await views.failed("Could not list Spaces", error)
            return
        places = (listed or {}).get("places") or []
        available = (listed or {}).get("available_spaces") or []
        rows, items = space_rows(places)
        picked = await views.browse(
            "Spaces",
            rows,
            hint=LIST_HINT,
            current=cursor,
            keys=LIST_KEYS,
            empty="No Spaces connected. Press 'a' to connect an ASP Space.",
        )
        if picked is None:
            return
        key, at = picked
        if at is not None:
            cursor = at
        chosen = items[at] if (at is not None and 0 <= at < len(items)) else None

        if key == "r":
            continue
        if key == "a":
            pid = await _connect_space(client, available, note)
            if pid:
                if await inspect_space(client, pid, note, open_chat=open_chat):
                    return
            continue
        if chosen is None:
            continue
        pid = chosen["id"]
        if key == "enter":
            if await inspect_space(client, pid, note, open_chat=open_chat):
                return
        elif key == "c" and callable(open_chat):
            try:
                res = await asyncio.to_thread(client.post, "space", {"op": "chat", "place": pid})
                chat_id = (res or {}).get("chat")
                if chat_id:
                    open_chat(chat_id, chosen.get("title") or pid)
                    return
            except Exception as error:  # noqa: BLE001
                await views.failed("Could not open Space conversation", error)
        elif key == "o":
            cur = chosen.get("proactive") or "off"
            nxt = PROACTIVE_ORDER[(PROACTIVE_ORDER.index(cur) + 1) % len(PROACTIVE_ORDER)] if cur in PROACTIVE_ORDER else "do"
            try:
                await asyncio.to_thread(client.post, "settings", {"key": f"spaces.{pid}.proactive", "value": nxt})
                if note:
                    note(f"Space {pid}: proactive = {nxt}")
            except Exception as error:  # noqa: BLE001
                await views.failed("Could not update proactive setting", error)
        elif key in ("x", "delete"):
            if chosen.get("system"):
                if note:
                    note(f"Space {pid} is built-in and cannot be disconnected.", "yellow")
                continue
            ok = await views.confirm(f"Disconnect Space '{chosen.get('title') or pid}'?", yes="Disconnect")
            if not ok:
                continue
            try:
                await asyncio.to_thread(client.post, "places", {"action": "disconnect", "place": pid})
                if note:
                    note(f"Disconnected Space {pid}")
            except Exception as error:  # noqa: BLE001
                await views.failed("Could not disconnect Space", error)


def parse_quick_act(text: str) -> dict | None:
    """Parse `/space act <place> <verb> [object] [json_args]` into a /api/agent/space payload."""
    head = text.strip().split(None, 3)
    if len(head) < 3 or head[0].lower() != "act":
        return None
    place, verb = head[1], head[2]
    obj = None
    args: dict = {}
    tail = head[3].strip() if len(head) == 4 else ""
    if tail:
        if tail.startswith(("{", "[", "'{", "'[", '"{', '"[')):
            json_part = tail
        else:
            split_tail = tail.split(None, 1)
            obj = split_tail[0]
            json_part = split_tail[1].strip() if len(split_tail) == 2 else ""
        if json_part:
            if len(json_part) >= 2 and json_part[0] == json_part[-1] and json_part[0] in ("'", '"'):
                json_part = json_part[1:-1]
            args = json.loads(json_part)
            if not isinstance(args, dict):
                raise ValueError("JSON args must be an object")
    payload: dict = {"op": "act", "place": place, "verb": verb, "args": args}
    if obj:
        payload["object"] = obj
    return payload
