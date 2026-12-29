"""What the agent package gives the session host and the core's frontends (the core calls
these by name, harness/extensions.py, and imports nothing of this package):

    api        /api/agent/...: `api` has them all, each with what it takes and gives
    background the resident life of every identity (life.Service): keeps the host up
    identity   the identity a terminal chat runs as (harness --identity)
    Ghost / Agent  harness.sdk.Ghost (alias harness.sdk.Agent)"""
import hashlib
import json
import time
from contextlib import contextmanager
from functools import partial

from harness.sdk import Problem
from harness_agent.memory import state
from harness_agent.sdk import Agent, Ghost  # noqa: F401  (harness.sdk.Ghost / harness.sdk.Agent)
from harness_agent.app.attachments import STORED
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.world.model import open_model

# Transparent HTTP/SSE API prefix alias: /api/ghost/* routes to the exact same handlers as /api/agent/*.
api_aliases = ("ghost",)


def _identity(body, *, allow_retired: bool = False):
    # Nobody to ask over HTTP: with several identities a frontend names one.
    name = body.get("identity")
    return Identity(
        state.resolve(name[0] if isinstance(name, list) else name, allow_retired=allow_retired),
        create=False,
    )


def elsewhere() -> list:
    """The agents of other products on this computer that can be brought over (take.py)."""
    from harness_agent.identity.take import found_elsewhere

    return found_elsewhere()


def background(server):
    from harness_agent.runtime.life import Service

    return Service(server)


def _service(server):
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        problems = server.problems() if hasattr(server, "problems") else {}
        reason = problems.get("agent") if isinstance(problems, dict) else None
        what = (f"the agent's life does not run in this session host ({reason})"
                if reason else "the agent's life does not run in this session host")
        raise Problem(what, "the-harness host restart starts it; "
                      "the-harness doctor says what is missing", code="no_life")
    return service


def _life(server, body):
    return _service(server).life(_identity(body).id)


def recover(server, body):
    """POST {identity?}: deterministically self-heal corrupt runtime state and restart the agent background service in-process."""
    from harness_agent.runtime.recover import recover_host

    return recover_host(server, identity=_one(body.get("identity")))


def _event(server, found, *component):
    """Has something occur in the App of the agent as what the person at the frontend did."""
    from harness_agent.runtime.who import USER

    return partial(_service(server).exchange.event, USER, found.identity.id, *component)


def dialogue(server, body):
    """POST {text, chat?, about?, timeout?}: a message to the identity, and what it sent in the conversation until all was over that the message led to:
    {identity, session, answer, messages}."""
    from harness_agent.runtime.world_outside import Held

    found = _life(server, body)
    object = found.world_chat.sent_in(_one(body.get("session") or body.get("chat")) or MAIN)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("say something to the agent")
    about = found.world_chat.object(_one(body.get("about")))
    occurred, id = found.world_chat.said(_event(server, found), text, object=object, **({} if about is None else {"about": about}))
    if isinstance(occurred, Held):
        raise Problem(occurred.reason, "the-harness agent about says why it is stopped", code="stopped")
    return {"identity": found.identity.id, "session": found.world_chat.chat_in(id, object), **found.world_chat.answer_to(occurred, float(body.get("timeout") or 900))}


def identities(server, body):
    return Agent.list()


def _close_life(server, ident_id: str) -> None:
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        return
    if hasattr(service, "close_life"):
        service.close_life(ident_id)
        return
    live = service.lives.pop(ident_id, None)
    if live is not None and live.alive:
        live.close()


def _detach_commons(server, ident_id: str) -> None:
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        return
    space = getattr(service, "_commons", None)
    if space is None:
        return
    if hasattr(space, "unregister_feed_listener"):
        space.unregister_feed_listener(ident_id)
    if hasattr(space, "unregister_member"):
        space.unregister_member(ident_id)


def _decode_avatar_png(raw_b64) -> bytes | None:
    import base64

    if not raw_b64:
        return None
    text = str(raw_b64).strip()
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        blob = base64.b64decode(text, validate=True)
    except Exception:
        raise Problem("invalid avatar image encoding", "upload a PNG, JPEG or WebP image", code="invalid_avatar") from None
    if len(blob) > 2 * 1024 * 1024 or not blob.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Problem("avatar must be a PNG image under 2 MB", "choose a smaller image", code="invalid_avatar")
    return blob


def _dress(server, target: Identity, change: dict) -> dict:
    """The person at the frontend gives the agent something, has it take something off, or puts something on it (`harness_agent.app.installing`). Whether that `waits` until its world goes on,
    and what the agent `refused`, each `{program, name, reason}`."""
    from harness_agent.agent.accessories import PROGRAMS
    from harness_agent.app.installing import ACCESSORIES, APP
    from harness_agent.runtime.world_outside import Held

    if not any(change.values()):
        return {"waits": False, "refused": []}
    life = _service(server).life(target.id)
    occurred = _event(server, life, APP)(ACCESSORIES, content=change)
    if isinstance(occurred, Held):
        return {"waits": True, "refused": []}
    if not occurred.entered:
        raise Problem(occurred.reason, "the-harness agent about says what the agent does now", code="not_entered")
    with life._world_lock:
        first, last = min(occurred.executions), max(occurred.executions)
        refused = [] if life.world is None else [one for one in life.world.executions(first - 1, before=last + 1, failed=True) if one.path == "/Agent" and one.program in PROGRAMS]
    return {"waits": False, "refused": [{"program": one.program, "name": one.arguments.get("name"), "reason": one.failure} for one in refused]}


def _change_of(given) -> dict:
    """What a frontend gives as `accessories`, as the App takes it."""
    from harness_agent.agent.accessories import fields

    try:
        found = {"take_off": [str(name) for name in given.get("take_off", [])]}
        for what in ("give", "wear"):
            found[what] = [{"name": str(one["name"]), "content": fields(one)} for one in given.get(what, [])]
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise Problem(f"no such accessories: {error}", "give {take_off: [name], give: [...], wear: [{name, decor, colors}]}", code="invalid_avatar") from None
    return found


def avatar(server, body):
    """GET {identity}: serve the picture that the agent wears as image/png (404 when none).
    POST {identity, avatar_preset?, avatar_png_b64?, avatar_source?, clear?, accessories?, wear?}: what an agent looks like is what it wears in its world, so
    each of these gives it something there and puts that on it, as an event; if the world is stopped it `waits` until that goes on, and what the agent does not let is `refused`: then what was given is
    there, and not worn. With `wear` false all is only given.
    - `accessories`, {take_off: [name], give: [...], wear: [{name, decor | hair | wear | face | eyes, colors?, ...}]};
    - `avatar_png_b64` of an uploaded picture, or `avatar_preset`, takes the place of the one that it wears; one that was drawn from what it wears (`avatar_source` "generated") is kept for the card of the agent, and changes nothing;
    - `clear`: the look that its id gives it.
    Of an agent whose world has not begun, a picture and a preset are what it begins with."""
    from http import HTTPStatus

    write_keys = ("avatar_preset", "avatar_png_b64", "clear", "avatar_source", "accessories")
    is_write = any(k in body for k in write_keys)
    target = _identity(body, allow_retired=not is_write)
    if is_write:
        raw_src = body.get("avatar_source")
        look = {"clear": bool(body.get("clear")), "avatar_preset": str(body.get("avatar_preset") or "").strip() or None, "avatar_bytes": _decode_avatar_png(body.get("avatar_png_b64")),
                "avatar_source": str(raw_src).strip() if raw_src is not None and str(raw_src).strip() else None}
        change = _change_of(body.get("accessories") or {})
        try:
            if target.has_begun() or (getattr(server, "background", None) or {}).get("agent") is not None or any(change.values()):
                done = _give_look(server, target, change, wear=body.get("wear") is not False, **look)
            else:
                _look(target, **look)
                done = {"waits": False, "refused": []}
        except Problem:
            raise
        except (state.IdentityError, ValueError, TypeError, KeyError, OSError) as err:
            raise Problem(str(err), "provide a PNG, a valid avatar_preset, and avatar_source 'generated', 'uploaded' or 'preset'", code="invalid_avatar") from None
        return {"identity": target.id, **done, **target.avatar_info()}

    data = target.worn_picture()
    if data is None:
        payload = json.dumps({"error": "avatar not found"}).encode("utf-8")

        def _missing(handler):
            handler._send(HTTPStatus.NOT_FOUND, payload, "application/json; charset=utf-8",
                          [("X-Content-Type-Options", "nosniff")])

        return _missing
    headers = [
        ("X-Content-Type-Options", "nosniff"),
        ("Cache-Control", "private, max-age=3600"),
    ]

    def _serve(handler):
        handler._send(HTTPStatus.OK, data, "image/png", headers)

    return _serve


def owner(server, body):
    """What the person at the frontends is called: GET: {name}, "" if nobody said. POST {name}: that from now on; the agents that there are keep what they were told."""
    from harness_agent.identity import presets as presets_mod

    said = body.get("name")
    found = presets_mod.read_owner_profile() if said is None else presets_mod.save_owner_profile(str(said))
    return {"name": found.get("owner_name") or ""}


def presets(server, body):
    """GET: what there is to choose for a new agent: `title`, `fields` and `persona`, the choices that a persona is drafted from (`harness_agent.identity.creation`).
    POST {action: "check", <what is chosen of the fields>}: {wrong}, the problem of each field that cannot be as it is, by its id; nothing is made.
    POST {action: "synthesize", persona: {choice: value}, name?, lang?, text?}: {text}, a draft of who it is, from these choices."""
    from harness_agent.identity import creation, presets as presets_mod

    action = _one(body.get("action"))
    if action == "synthesize":
        try:
            chosen = presets_mod.checked(body.get("persona") or {})
        except ValueError as error:
            raise Problem(str(error), code="no_choice") from None
        if owner := chosen.get("owner_name"):
            presets_mod.save_owner_profile(owner)
        return {"text": presets_mod.synthesize(chosen, name=str(body.get("name") or ""), lang=body.get("lang"), extra_text=str(body.get("text") or ""))}
    if action == "check":
        return {"wrong": {field: problem.as_dict() for field, problem in creation.wrong(body).items()}}
    if action:
        raise Problem(f"no action {action!r} for presets", "the actions are check and synthesize", code="no_action")
    return creation.offered()


def _chosen(body: dict) -> dict:
    """What a frontend gives for a new agent, as `creation.create` takes it."""
    settings = dict(body["settings"]) if isinstance(body.get("settings"), dict) else {}
    for key in ("model", "reasoning_effort", "model_options"):
        if body.get(key) not in (None, "", {}):
            settings[f"agent.{key}"] = body[key]
    return {name: body.get(name) for name in ("name", "id", "text", "persona", "lang", "limit", "work_directory", "accessories")} | {
        "avatar": _decode_avatar_png(body.get("avatar_png_b64")), "avatar_preset": str(body.get("avatar_preset") or "").strip() or None,
        "avatar_source": str(body.get("avatar_source") or "").strip() or None, "settings": settings}


@contextmanager
def _workspace_refusals():
    """Why a folder cannot be the work directory, in a frontend's words."""
    try:
        yield
    except state.WorkspaceError as error:
        raise Problem(str(error), error.fix, code="workspace_refused") from None


def _begin_life(server, ident_id: str):
    """Has a new agent live from now on. Its life, or None if none runs in this host."""
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is None:
        return None
    try:
        return service.life(ident_id)
    except Exception:  # why it does not start is said when it is opened
        return None


def _new(server, body) -> dict:
    """A new agent, which lives from now on: {identity, name, folder}. With a `workspace`, a folder or a machine as `workspaces` takes it or as it is typed, that is connected; if it cannot be, the
    agent is there all the same, and `problem` says why."""
    from harness.sdk import workspaces as places
    from harness_agent.identity import creation

    with _workspace_refusals():
        try:
            target = creation.create(_chosen(body))
        except (state.IdentityError, state.WorkspaceError):
            raise
        except (ValueError, TypeError, KeyError, OSError) as error:
            raise Problem(str(error), code="not_created") from None
    life, made, place = _begin_life(server, target.id), {"identity": target.id, "name": target.name, "folder": str(target.directory)}, body.get("workspace")
    if place:
        try:
            if life is None:
                raise Problem("the agent does not live in this session host", "the-harness agent workspaces connect connects it", code="no_life")
            life.world_terminal.connect(_event(server, life, "terminal"), places.place_of(place) if isinstance(place, str) else place)
        except Problem as problem:
            made["problem"] = problem.as_dict()
    return made


def identity_change(server, body):
    """POST {action: new, <what is chosen of `presets`' fields>}: a new agent, see `_new`. POST {action: use | rename | delete, id, name?}: what harness agent use, rename and delete do;
    returns the identities after it."""
    action, name = body.get("action"), body.get("id")
    if action == "new":
        return _new(server, body)
    if action == "use":
        state.use(name)
    elif action == "rename":
        Agent(Identity(name, create=False).id).rename(body.get("name"))
    elif action == "delete":
        _close_life(server, name)
        state.delete(name)
        _detach_commons(server, name)
    else:
        raise Problem(f"no action {action!r} for identities", "the actions are new, use, rename and delete", code="no_action")
    return Agent.list()


def _look(target: Identity, *, clear: bool, avatar_preset, avatar_bytes, avatar_source) -> None:
    """What an agent whose world has not begun begins with."""
    if clear:
        target.clear_avatar()
    if avatar_preset:
        target.set_avatar_preset(avatar_preset, clear_custom=avatar_bytes is None, avatar_source=avatar_source if avatar_bytes is None else None)
    if avatar_bytes is not None:
        target.save_avatar_png(avatar_bytes, avatar_source=avatar_source)


def _give_look(server, target: Identity, change: dict, *, wear: bool, clear: bool, avatar_preset, avatar_bytes, avatar_source) -> dict:
    """The same for one that has: it is given that, and with `wear` it is put on it (`_dress`)."""
    from harness_agent.agent.accessories import SHOWN
    from harness_agent.identity import look
    from harness_agent.identity.presets import normalize_avatar_preset

    worn = target.accessories()
    drawn = avatar_bytes is not None and (avatar_source == "generated" or avatar_source is None and bool(look.worn_with(avatar_bytes)))
    take_off, new = [*change["take_off"]], [*change["wear"]]
    if clear:
        take_off += [one["name"] for one in worn if set(one) & set(SHOWN) - {"title"}]
        new += look.born_with(target.id)
    if avatar_preset:
        if (color := normalize_avatar_preset(avatar_preset)) is None:
            raise state.IdentityError(f"unknown avatar preset or hex color {avatar_preset!r}")
        take_off += [one["name"] for one in worn if "color" in one or "picture" in one and avatar_bytes is None]
        new.append(state.color_to_wear(color))
    if avatar_bytes is not None and not drawn:
        take_off += [one["name"] for one in worn if "picture" in one]
        new.append(state.picture_to_wear(avatar_bytes))
    if not wear:
        return _dress(server, target, {"take_off": [], "give": [*change["give"], *new], "wear": []})
    done = _dress(server, target, {"take_off": list(dict.fromkeys(take_off)), "give": change["give"], "wear": new})
    if not done["waits"] and not done["refused"]:  # the picture of its card is of what it wears
        if avatar_bytes is not None:
            target.save_avatar_png(avatar_bytes, avatar_source=avatar_source)
        elif clear or any("picture" in one and one["name"] in take_off for one in worn):
            (target.directory / "avatar.png").unlink(missing_ok=True)
    return done


def _change_quota(identity, body) -> dict:
    """What `body` says of the quota of the identity's model ({limit, fill}, see usage), done; the quota after it."""
    if ("limit" in body or body.get("fill") is True) and not identity.world_is_there():
        with _workspace_refusals():
            raise identity.world_not_there()
    try:
        return open_model(identity, clock=time.time).change(
            fill=body.get("fill") is True, **({"limit": body["limit"]} if "limit" in body else {}))
    except ValueError as error:
        raise Problem(str(error), "give the dollars, or null for no limit", code="quota_limit") from None


def usage(server, body):
    """GET {range: today | week | month} (or {from, to}: days YYYY-MM-DD): what an identity
    spent over that stretch (spending.Account.span), split by conversation (`by_chat`) and by
    what else it was for (`by_task`: tasks, learning), with `today` and `quota`: the quota of
    its model (world.Model.change). POST {limit: dollars or null} sets its 24 hour limit, POST
    {fill: true} fills it up."""
    from harness_agent.places.chats import Chats

    identity = _identity(body)
    account = identity.account()
    budget_ok = identity.budget_available()
    quota = _change_quota(identity, body)
    start, end = _one(body.get("from")), _one(body.get("to"))
    span = account.span(_one(body.get("range")) or "today", start=start, end=end)
    titles = Chats(identity).titles()
    by_chat, by_task = [], []
    for source in span.pop("by_source"):
        if source["kind"] == "chat":
            by_chat.append({"chat": source["id"], "there": source["id"] == MAIN, "title": titles.get(source["id"], source["id"]),
                            **{key: source[key] for key in ("cost_usd", "plan_usd", "calls", "unknown_calls", "seconds", "last")}})
        else:
            by_task.append({"title": source.get("title") or titles.get(source["id"]),
                            **{key: source[key] for key in ("kind", "id", "whose", "cost_usd", "plan_usd", "calls", "unknown_calls", "seconds", "last")}})
    today = {**account.day(), "budget_available": budget_ok}
    return {"identity": identity.id, "budget_available": budget_ok, **span, "by_chat": by_chat, "by_task": by_task,
            "today": today, "quota": quota, **({"week": account.week()} if _one(body.get("week")) else {})}


def life(server, body):
    """How the identity's life is (`Life.status`): `state` is "running", or why its world does not go on or the model does not execute:
    "paused", "no model", "out of quota", "plan limit", "not open". `problem` is why the model failed the last time, if it did; with "plan limit",
    when the account of an external agent has reached a limit, it has `until`, the time from which on the model executes again."""
    return _life(server, body).status()


def _flag(value) -> bool:
    return str(_one(value) or "").strip().lower() in ("1", "true", "yes", "on")


def chats(server, body):
    """GET {q}: the conversations in the agent's world, the main one first, then by the last message; `q`: those whose title or messages
    hold that text. A branch has in `branched` the conversation it is from. POST {action: "model", model, effort, model_options}: the list after it; the agent uses that entry of the model list from
    now on (null: the one of its settings again). {action: "rename", chat, title} gives a branch another title ("": its first message again), {action: "hide", chat, hidden} leaves it out of the
    lists, as `hidden`, until something new is said in it or it is opened."""
    found = _life(server, body)
    if action := _one(body.get("action")):
        if action == "model":
            found.choose_model(body.get("model"), body.get("effort"), body.get("model_options"))
        elif action == "rename":
            found.world_chat.show(str(_one(body.get("chat"))), title=str(_one(body.get("title")) or ""))
        elif action == "hide":
            found.world_chat.show(str(_one(body.get("chat"))), hidden=body.get("hidden") is not False)
        else:
            raise Problem(f"no chat action {action!r}", "the action is model, rename or hide", code="no_action")
    with found.seeing_world():
        return {"identity": found.identity.id, "chats": found.world_chat.listing(_one(body.get("q")), _about(found, body))}


def _about(found, body) -> str | None:
    """The path of the object that only the messages about are asked for, in `about`. A Problem if it is not there."""
    return found.world_chat.object(_one(body.get("about")))


def _going_on(found, chat: str, about: str | None = None) -> dict:
    """What goes on for a conversation, in the answers of `chat` and `stream`. `state` and `problem` are those of `life`; `waiting` are the
    messages that enter when the world goes on, {id, text, queued: the time, files, about?}, in the order they were sent."""
    chats = found.world_chat
    # What it does now is asked last: that waits for the world, and meanwhile the wake can be over.
    return {"busy": chats.busy(chat, about), "stopping": chats.stopping(chat, about), "live": chats.live(chat, about),
            "state": found.state(), "problem": found.problem, "waiting": chats.waiting(chat, about)}


def _meta(found, chat: str, about: str | None = None) -> dict:
    """What `LifeChat.meta` gives, and the `branches` that begin from messages of the conversation (`LifeChat.branches`), if there are any."""
    branches = found.world_chat.branches(chat)
    return found.world_chat.meta(chat, about) | ({"branches": branches} if branches else {})


def chat(server, body):
    """GET {chat, about?, after?, before?, all?, limit?}: the messages of a conversation as it is in the agent's world, and what goes on for it.
    A record is {seq, event: "user" | "reply", time, text, id, message_id, state, reason?, files?, ...}: `seq` is the number of the message, `id`
    its path, and `state` what became of it (received, sending, sent, not sent). `chat` can also be "branch:" and the `id` of a message: what was said
    until there, and what is then said in that conversation begins a branch.
    - `before=<seq>`: up to `limit` messages before that one (scroll-up history).
    - `after=<seq>`: those after it, the last `limit` of them.
    - `all=1` (or `limit=0`): all.
    - `about=<path>`: only those about an object, such as a workspace, which contain a link to it; what goes on is then what these or the object
      itself caused. The paging counts only them, and each keeps its number. Such a record has the path as `about`.
    `has_more`, `oldest_seq` and `newest_seq` are for paging; `complete` is true when no older ones remain."""
    found = _life(server, body)
    name = _one(body.get("chat")) or MAIN
    after = int(_one(body.get("after")) or 0)
    raw_before, raw_limit = _one(body.get("before")), _one(body.get("limit"))
    before = int(raw_before) if raw_before not in (None, "") else None
    limit = 500 if raw_limit in (None, "") else int(raw_limit)
    if limit < 0:
        raise ValueError("limit must be non-negative")
    if limit == 0 or body.get("all") is True or _flag(body.get("all")):
        limit = None
    with found.seeing_world():
        about = _about(found, body)
        page = found.world_chat.page(name, after=after, before=before, limit=limit, about=about)
        return {"chat": name, **({} if about is None else {"about": about}), "meta": _meta(found, name, about), "records": _decorate_chat_records_shared_flag(page["records"]),
                "has_more": page["has_more"], **{key: page[key] for key in ("oldest_seq", "newest_seq") if page[key] is not None},
                **({"complete": True} if after <= 0 and before is None and not page["has_more"] else {}), **_going_on(found, name, about)}


def stream(server, body):
    """GET {identity, chat, about?, after}: Server-Sent Events, each what `chat` gives: with the messages that are new, or with another state than
    before, whenever anything in it is another. A comment keeps the connection open while nothing is."""
    found = _life(server, body)
    name = _one(body.get("chat")) or MAIN
    cursor = int(_one(body.get("after")) or 0)
    found.world_chat.path(name)  # there is one
    about = _about(found, body)

    def _serve(handler):
        nonlocal cursor
        handler.answered = True
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "keep-alive")
        handler.end_headers()
        sent, unsettled, version = None, {}, None
        try:
            while found.alive:
                if version is None:
                    version = found.chats.version
                else:
                    before, version = version, found.chats.wait_change(version)
                    if not found.alive:
                        return
                    if version == before:
                        handler.wfile.write(b": keepalive\n\n")
                        handler.wfile.flush()
                        continue
                earliest = min([cursor, *(number - 1 for number in unsettled)])
                with found.seeing_world():
                    page = found.world_chat.page(name, after=earliest, limit=500 if earliest <= 0 else None, about=about)
                    now = {"chat": name, **({} if about is None else {"about": about}), "meta": _meta(found, name, about),
                           **_going_on(found, name, about)}
                records = [row for row in page["records"] if row["seq"] > cursor or unsettled.get(row["seq"], row["state"]) != row["state"]]
                cursor = max(cursor, page["newest_seq"] or 0)
                unsettled |= {row["seq"]: row["state"] for row in records}
                unsettled = {number: known for number, known in unsettled.items() if known == "sending"}
                if not records and now == sent:
                    continue
                sent = now
                payload = {**now, "records": _decorate_chat_records_shared_flag(records)}
                handler.wfile.write(f"event: chat\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                handler.wfile.flush()
        except (Problem, OSError):  # the conversation or the connection is gone
            return

    return _serve


def steps(server, body):
    """GET {chat, about?, since?, record?, before?, limit?, work?, after?, whole?}: {chat, works, before}: what the agent did for a conversation, the earliest
    first (`runtime.life_steps`). A work is {work: its number, time, ended, state: "in progress" | "done" | "stopped" | "failed" | "not begun" | "interrupted",
    reason?, why?, steps, not_recorded?: how many more there were, used?}, and with `whole` also the `models` that executed meanwhile. A step is {step: its name, state:
    "in progress" | "waiting" | "done" | "failed" | "refused" | "unanswered" | "cancelled", reason?, why?: the name of the reason in `result` of
    `harness.words`, if it is one that the world says in its own words, time?, seconds?, lines?: of what it gave, files?: [{path,
    name, change?: "created" | "changed" | "removed"}]} with {path, program, arguments} of a program that was called, or {own_tool: its kind, title, input?} of
    a tool of the model itself; `command` and exit_code? of a command; `asked`, "<object>#<number>", of one that was requested; `said`, the path of a message,
    if that is what it sent here; `file_changes`, {execution, part?}, if the route `file_changes` has with these what the files held before and after.
    `used` is what the model used for the work, all its wakes together and up to now while it goes on: {input_tokens: all that went in, cached_tokens: of these those read
    from the cache of the provider, cache_write_tokens: those written to it, output_tokens, context_tokens: how many the context of the last wake had at last,
    context_window: how many it can have, context_share: which part of that it is, 0 to 1}. What is not known is not there; an external agent says its tokens only at the end.
    - `since=<time>`: those that began then or later. `record=<number>`: those to which something was added since the record with this number.
      `before=<number>`: those that precede, at most `limit`; `before` in the answer is what to give next, null if there are none.
    - `work=<number>&after=<step>`: of that work only the steps that follow this one; it has `after` then.
    - `whole=1`: all that is known of each step, with the text that it gave as `output` and as the world has it as `record`, in place of the beginning of it.
    GET {step}: {step}: the same for one."""
    found, name = _life(server, body), _one(body.get("chat")) or MAIN
    if (one := _one(body.get("step"))) is not None:
        return {"step": found.steps.step(one)}
    try:
        asked = {key: kind(value) for key, kind in (("since", float), ("record", int), ("before", int), ("limit", int), ("work", int), ("after", str)) if (value := _one(body.get(key))) not in (None, "")}
    except ValueError:
        raise Problem("since, record, before, limit and work are numbers", "refresh the page", code="not_read") from None
    return {"chat": name} | found.steps.works(name, _about(found, body), whole=_flag(body.get("whole")), **asked)


def file_changes(server, body):
    """GET {execution: its number, part?}: {execution, part, files, more?}: what an execution changed in files, in that order (`harness_agent.world.FileChange`). A step has both numbers in
    `file_changes`. A file is {path, name} as in `steps`, with {change: "created" | "changed" | "removed"}, and `before` and `after`: null if there was no file, else
    {size: in bytes, text?, data?: in base64, if it is no text}; only the size if it was too much to keep. `more` is true if there were more files than are kept. With a `part` it is what a tool of the model itself
    did, as it says it: `excerpt` is true in place of `change`, as `before` and `after` can be only the piece that is different, and one file can be there several times. `files` is empty for an execution that
    changed none, and for one of an earlier version."""
    found, (execution, part) = _life(server, body), (_one(body.get(name)) or "0" for name in ("execution", "part"))
    try:
        execution, part = int(execution), int(part)
    except ValueError:
        raise Problem("execution and part are numbers", "refresh the page", code="not_read") from None
    return {"execution": execution, "part": part} | found.steps.file_changes(execution, part)


def stop(server, body):
    """POST {chat, about?}: stop the wakes that go on for the conversation, or for its messages about an object: {stopped, stopping}."""
    found, name = _life(server, body), _one(body.get("chat")) or MAIN
    about = _about(found, body)
    return {"chat": name, "stopped": found.world_chat.stop(name, about), "stopping": found.world_chat.stopping(name, about)}


def _decorate_chat_records_shared_flag(records: list[dict]) -> list[dict]:
    """Ensure every private-chat `user` / `reply` record carries `has_shared_artifact: bool` (#770/#772)."""
    if not records:
        return records
    out: list[dict] = []
    for rec in records:
        if isinstance(rec, dict) and rec.get("event") in ("user", "reply") and "has_shared_artifact" not in rec:
            has_art = any(
                isinstance(u, str) and u.strip().lower().startswith("file://")
                for u in (rec.get("uris") or ())
            )
            if not has_art:
                sref = rec.get("source_ref")
                if isinstance(sref, str) and sref.strip().lower().startswith("file://"):
                    has_art = True
                elif isinstance(sref, dict) and str(sref.get("uri") or "").strip().lower().startswith("file://"):
                    has_art = True
            out.append({**rec, "has_shared_artifact": has_art})
        else:
            out.append(rec)
    return out


def _collect_shared_uris(body: dict) -> tuple[list[str], object, bool]:
    """Collect optional `uris`/`artifact_uris`/`shared_uris`/`source_ref` of a message, and compute
    `has_shared_artifact: bool`."""
    raw_uris: list[str] = []
    for key in ("uris", "artifact_uris", "shared_uris"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            raw_uris.append(val.strip())
        elif isinstance(val, list | tuple):
            for item in val:
                if isinstance(item, str) and item.strip():
                    raw_uris.append(item.strip())

    uris: list[str] = []
    for raw_u in raw_uris:
        if raw_u not in uris:
            uris.append(raw_u)

    source_ref = body.get("source_ref")
    if isinstance(source_ref, str) and source_ref.strip():
        source_ref = source_ref.strip()
        if source_ref not in uris:
            uris.insert(0, source_ref)
    elif isinstance(source_ref, dict) and str(source_ref.get("uri") or "").strip():
        clean = str(source_ref["uri"]).strip()
        source_ref = {**source_ref, "uri": clean}
        if clean not in uris:
            uris.insert(0, clean)

    explicit_flag = body.get("has_shared_artifact")
    has_art = (
        bool(explicit_flag)
        if isinstance(explicit_flag, bool)
        else any(u.lower().startswith("file://") for u in uris)
    )
    return uris, source_ref, has_art


def _said_besides(body: dict) -> dict:
    """What came with the words of a message and says something about them."""
    uris, source_ref, _ = _collect_shared_uris(body)
    besides = {"uris": uris, "source_ref": source_ref}
    for name in ("source_moment_id", "burst_id"):
        besides[name] = str(body.get(name) or "").strip()
        if any(ord(letter) < 32 for letter in besides[name]):
            raise Problem(f"{name} contains control characters", "provide a valid one", code="bad_request")
    index = body.get("burst_index")
    if index is not None and (type(index) is not int or index < 0):
        raise Problem("burst_index must be a non-negative integer", "provide a valid one", code="bad_request")
    return {name: value for name, value in besides.items() if value} | ({} if index is None else {"burst_index": index})


def say(server, body):
    """POST {chat, content or text, client_id?, source_moment_id?, burst_id?, burst_index?, uris?, about?}: a message of the person at the frontend
    in the chat of the agent. `content`: content blocks of the Agent Client Protocol in the order they were said; an attachment is `{"type": "resource_link", "uri", "name"}`
    with the `uri` that `attach` gave. A `text` is the same as one block of text. What has the same `client_id` as before is the same message.
    `about`: the path of the object it is about, such as a workspace, to which the message then contains a link.
    `reply_to`: the `message_id` of the message it is a reply to, and `quote` the passage of that, if it is to one. The message has both, the passage or how that one begins in `reply_preview`.
    `chat` can also be a branch, or "branch:" and the `id` of a message, from which this message then begins one.
    Gives the `chat` in which it is, and its `message_id`, or `queued`, the id by which it waits, if the world of the agent is stopped."""
    from harness_agent.runtime.world_outside import Held

    found, content = _life(server, body), body.get("content", body.get("text"))
    object = found.world_chat.sent_in(_one(body.get("chat")) or MAIN)
    if not content or isinstance(content, str) and not content.strip():
        raise ValueError("say something to the agent")
    besides = _said_besides(body) | found.world_chat.replied(body.get("reply_to"), body.get("quote")) | ({} if (about := _about(found, body)) is None else {"about": about})
    occurred, id = found.world_chat.said(_event(server, found), content, id=str(body.get("client_id") or "").strip() or None, object=object, **besides)
    chat_id = found.world_chat.chat_in(id, object)
    shared = _collect_shared_uris(body)[2]
    if isinstance(occurred, Held):
        return {"chat": chat_id, "queued": id, "has_shared_artifact": shared}
    return {"chat": chat_id, "message_id": found.world_happened(occurred)["object"], "has_shared_artifact": shared}


def attach(server, body):
    """POST {chat, name, type, data}: keep a file (`data`: its content in base64) for a message
    of the chat: {id, uri, name, size, type}. The content that say is given names it by the `uri`."""
    import base64
    import binascii

    found = _life(server, body)
    try:
        content = base64.b64decode(str(body.get("data") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise Problem("the file did not arrive whole", "attach it again", code="attachment_data") from None
    found.world_chat.sent_in(_one(body.get("chat")) or MAIN)
    row = found.chats.attach(body.get("name"), content, body.get("type"))
    return {key: row[key] for key in ("id", "name", "mime", "type", "size", "url")} | {"uri": STORED + row["id"]}


# Bytes a request to a route of this package may send (the default is 1 MB): a file in base64.
api_limits = {"attach": 28 * 1024 * 1024, "take": 64 * 1024 * 1024}


def opened(server, body):
    through = body.get("through")
    _life(server, body).world_chat.opened(_one(body.get("chat")) or MAIN, None if through is None else int(through))
    return {"ok": True}


def pause(server, body):
    """POST: stop the world of the agent. What is sent to it enters when it goes on."""
    found = _life(server, body)
    found.pause()
    return found.status()


def resume(server, body):
    found = _life(server, body)
    found.resume()
    return found.status()


def places(server, body):
    """POST {action: connect, kind, ...} or {action: disconnect, place}; else the places."""
    found = _life(server, body)
    if body.get("action") == "connect":
        fields = {key: value for key, value in body.items() if key not in ("action", "identity", "kind")}
        found.connect(body["kind"], **fields)
    elif body.get("action") == "disconnect":
        found.disconnect(body["place"])
    return {"places": [place.describe() for place in found.places.values()]}


def _one(value):
    return value[0] if isinstance(value, list) else value


PULSE_HOLD_SEC = 20.0
PULSE_STEP_SEC = 0.5


def _stamp(*paths) -> str:
    """The files' last writes as one short text: the same as long as none of them was written."""
    marks = []
    for path in paths:
        try:
            found = path.stat()
        except OSError:
            continue
        marks.append(f"{path.name}:{found.st_mtime_ns}:{found.st_size}")
    return hashlib.sha256("|".join(marks).encode()).hexdigest()[:16]


def _pulse(server, found) -> dict:
    service = server.background["agent"]
    lives = service.active() if hasattr(service, "active") else list(service.lives.values())
    space = _commons_space(server)
    now = {
        "chats": {life.identity.id: life.chats.version for life in lives},
        "life": [found.identity.id, found.alive, found.state(), found.problem, busy := found.busy,
                 [chat for chat in busy if found.world_chat.stopping(chat)], len(found.entering()), sorted(found.places)],
        "commons": _stamp(space.meta_path, space.files_meta_path, *sorted(space.rooms_dir.glob("*.jsonl")))
        + ":" + ",".join(sorted(f"{row['id']}={int(bool(row.get('online')))}" for row in list(space._members.values()))),
        "moments": _stamp(_moments_store(server).store_path),
        "out_of_quota": sorted(life.identity.id for life in lives if not life.world_model.remaining().left),
        "doing": {life.identity.id: [life.state(), life.executing()] for life in lives},
        "consent": {life.identity.id: life.consent.stamp() for life in lives},
        "accessories": _stamp(*(life.identity.directory / state.ACCESSORIES for life in lives)),
    }
    token = hashlib.sha256(json.dumps(now, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return {"token": token, **now}


def pulse(server, body):
    """GET {identity, seen}: what changed, in one request for every open page of a frontend. The
    answer waits until something differs from `seen` (the `token` of the last answer), at most
    PULSE_HOLD_SEC, and names each part with its own stamp, so a frontend reads again only the
    parts whose stamp moved: `chats` per identity, `life` of this identity, `commons`, `moments`, whose model is `out_of_quota`, `doing` per identity: [its state, whether it is awake], which `doing` says in full,
    `consent` per identity: [the stamp of what `consent` gives, how many requests nobody has answered], and `accessories`, what the agents wear,
    which is in `identities`."""
    found = _life(server, body)
    seen = str(_one(body.get("seen")) or "")
    deadline = time.monotonic() + PULSE_HOLD_SEC
    while True:
        version = found.chats.version
        now = _pulse(server, found)
        if now["token"] != seen or not found.alive or time.monotonic() >= deadline:
            return now
        found.chats.wait_change(version, timeout=PULSE_STEP_SEC)


def doing(server, body):
    """GET: how every agent is now, {agents: {id: {state, problem, busy, live}}}: `state` and `problem` as in `life`, `busy` whether its model is awake,
    and `live` where it is with what goes on for a conversation (`LifeChat.live`), None if nothing does."""
    found = {}
    for life in _service(server).active():
        lives = (life.world_chat.live(chat) for chat in life.busy)
        found[life.identity.id] = {"state": life.state(), "problem": life.problem, "busy": life.executing(), "live": next((one for one in lives if one), None)}
    return {"agents": found}


def notifications(server, body):
    """GET {after}: what a desktop shell raises as notifications of the system, of every agent: that its model could not go on ("failed"),
    and that it requests a command and waits for consent ("approval").
    `id` is the time, in milliseconds, and `after` the last one that was raised."""
    after, rows = int(_one(body.get("after")) or 0), []
    for life in _service(server).active():
        if (problem := life.problem) and (id := int(problem["time"] * 1000)) > after:
            rows.append({"id": id, "time": problem["time"], "kind": "failed", "title": life.identity.name, "body": problem.get("error") or ""})
        rows += [{"id": id, "time": one["time"], "kind": "approval", "title": life.identity.name, "body": " ".join(one["arguments"]["command"].split())[:200]}
                 for one in life.consent.unanswered() if (id := int(one["time"] * 1000)) > after]
    return {"notifications": sorted(rows, key=lambda row: row["id"])}


def calendar(server, body):
    """GET {from, to, q}: the planned and the done entries between two times (this week by
    default; any stretch: a day, a month, a year); `q`: only those whose title or note holds
    that text (without from and to: a year back to a year ahead). POST {action: add | update | move | remove |
    restore, ...}: the same stretch after it, and `result`: the entry it made, changed, removed or put back.

        add      {title, at, until, kind, repeat, note}
        update   {id, and any of title, at, until, kind, repeat, note}: what is given
                 changes (until: null takes the end away); dragging and resizing an entry
        move     {id, at, until}: update of its times
        remove   {id}
        restore  {id}: create an entry anew with what was in one that was removed (no id: the last one removed)

    An entry that repeats is there once for each of its times, and `first` is its own time: that is what `at` changes.

    An entry is an object of the agent's world, and its `id` the path of it; the last step of the path will do. What is
    asked for is done there as what the person at the frontend does (`exchange`)."""
    found = _life(server, body)
    action = _one(body.get("action"))
    result = None
    if action in ("add", "update", "move", "remove", "restore"):
        result = found.calendar.do(action, body, _event(server, found, "calendar"))
    elif action:
        raise Problem(f"no calendar action {action!r}", "the actions are add, update, move, remove and restore", code="no_action")
    week = found.calendar.week(_one(body.get("from")), _one(body.get("to")), q=_one(body.get("q")) if not action else None)
    return {**week, **({"result": result} if result is not None else {})}


def setting_name(body) -> tuple:
    """(section, key) of the setting a request names, given whole as `key`, section.key, or as `section` and `key`."""
    key, section = str(_one(body.get("key")) or ""), str(_one(body.get("section")) or "")
    if section:
        key = key.removeprefix(f"{section}.")   # the section given twice is the same setting
    else:
        section, _, key = key.partition(".")
    if not section or not key:
        raise Problem("name the setting as section.key", "for example agent.model", code="no_setting")
    return "agent" if section == "ghost" else section, key


def settings(server, body):
    """GET: what holds for this identity of every setting an identity may have its own value
    of. POST {key: "section.key", value}: its own value (null: the global one again). Both answer:

        values   {"section.key": value}: what holds for it (its own, else the global one)
        own      {"section.key": value}: the ones it has a value of its own for
        schema   {"section.key": the setting as a frontend draws it (settings.describe)}"""
    from harness.sdk import describe_setting, settings_schema

    identity = _identity(body, allow_retired=True)
    if _one(body.get("key")):
        found = _life(server, body)
        identity = found.identity
        section, key = setting_name(body)
        try:
            _set(found, section, key, body.get("value"))
        except ValueError as error:
            spec = (settings_schema.get(section) or {}).get(key)
            raise Problem(str(error), "" if spec is None or spec.scope == "identity" else
                          "it is set for the whole computer (Settings, or the-harness config set without --identity)",
                          zh=getattr(error, "zh", ""), code="no_setting" if spec is None else "global_setting" if spec.scope != "identity"
                          else "setting_value") from None
    schema = {f"{section}.{key}": describe_setting(section, key, spec) for section, keys in settings_schema.items()
              for key, spec in keys.items() if spec.scope == "identity"}
    return {"identity": identity.id, "values": identity.effective(), "own": identity.own(), "schema": schema}


def _set(found, section: str, key: str, value) -> None:
    """Give the identity of a life a value of its own of a setting. A ValueError says why it cannot have it."""
    from harness.sdk import check_setting, data as harness_data, model_list

    identity = found.identity

    def entry():
        return model_list.resolve_entry(harness_data(), identity.model_entry())

    if (section, key) == ("agent", "reasoning_effort") and value not in (None, "", "default"):
        effort, chosen = check_setting(section, key, value), entry()
        if chosen is not None and effort not in (efforts := list(chosen.get("efforts") or ())):
            called = chosen.get("name") or chosen.get("model") or "this model"
            raise ValueError(f"{called} has no effort {effort!r}; its efforts are {', '.join(efforts)}" if efforts else
                             f"{called} does not support reasoning effort levels")
    elif (section, key) == ("agent", "model_options") and value is not None:
        if (checked := check_setting(section, key, value)) and (chosen := entry()) is not None:
            value = model_list.validate_model_options(chosen, checked)
    identity.set_setting(key, value, section)
    if (section, key) == ("agent", "model") and (chosen := entry()) is not None:
        own = identity.own()
        if "agent.reasoning_effort" in own and (effort := identity.model_effort()) \
                and (not (efforts := list(chosen.get("efforts") or ())) or effort != "default" and effort not in efforts):
            identity.set_setting("reasoning_effort", None, "agent")
        if "agent.model_options" in own and (fit := model_list.filter_model_options(chosen, options := identity.model_options())) != options:
            identity.set_setting("model_options", fit or None, "agent")
    if section == "agent" and key in ("model", "reasoning_effort", "model_options"):
        found.model_changed()


def take(server, body):
    """POST {action: share | card | backup | restore | adopt | import | retire | unretire, ...}: taking
    it along, as harness agent share / adopt / import / backup / restore / retire / unretire do (a
    frontend shows share's preview first: preview true). restore takes the backup's file as the
    page read it ({name, data: its content in base64, passphrase, replace}), as harness agent
    restore FILE takes the file."""
    from harness_agent.identity import take as taking

    action = _one(body.get("action"))
    if action in ("adopt", "import"):
        made = taking.adopt(body["source"], id=body.get("id"), log=lambda *a, **k: None) if action == "adopt" else taking.import_from(body["kind"], body.get("folder"), id=body.get("id"))
        _begin_life(server, made["identity"])
        return made
    if action == "restore":
        return _restore(server, body, taking)
    if action == "retire":
        identity = _identity(body, allow_retired=True)
        result = taking.retire(identity, notify_host=False)
        _close_life(server, identity.id)
        _detach_commons(server, identity.id)
        return {**result, "paused_in_host": True}
    if action == "unretire":
        identity = _identity(body, allow_retired=True)
        result = taking.unretire(identity, notify_host=False)
        service = (getattr(server, "background", None) or {}).get("agent")
        resumed = False
        if service is not None:
            try:
                life_obj = service.life(identity.id)
                if getattr(life_obj, "paused", False):
                    life_obj.resume()
                resumed = True
            except Exception:
                resumed = False
        return {**result, "resumed_in_host": resumed}
    found = _life(server, body)
    identity = found.identity
    if action == "share":
        if body.get("preview"):
            return taking.preview_of(identity.id, taking.collect(identity))
        return taking.share(identity, body["to"], confirm=lambda *_: True)
    if action == "card":
        return taking.share_card(identity, body["path"], confirm=lambda *_: True)
    if action == "backup":
        return taking.backup(identity, body["path"], body["passphrase"], with_keys=bool(body.get("with_keys")))
    raise Problem(f"no action {action!r} for taking an identity along", "the actions are share, card, backup, "
                  "restore, adopt, import, retire and unretire", code="no_action")


def _restore(server, body, taking):
    """The identity of a backup the page sent, restored here: {identity, name, fingerprint,
    channels: the ones to log in to again, model_keys}. Refused, with what to do, for a wrong
    passphrase, a file that is no backup, and an identity of that id here without `replace`."""
    import base64
    import binascii
    import tempfile
    from pathlib import Path

    from harness_agent.memory.state import IdentityError

    try:
        blob = base64.b64decode(str(body.get("data") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise Problem("the backup did not arrive whole", "choose the file again", code="backup_data") from None
    try:
        name = state.identifier(taking.header_of(blob).get("identity") or "")
    except (ValueError, AttributeError):
        raise taking.refusal(ValueError("not a backup of the-harness agent backup")) from None
    service = (getattr(server, "background", None) or {}).get("agent")
    with tempfile.TemporaryDirectory(prefix="harness-restore-") as folder:
        path = Path(folder) / (Path(str(body.get("name") or "backup")).name or "backup")
        path.write_bytes(blob)
        try:
            # Checked before anything here is touched: a wrong passphrase leaves the life it would replace.
            taking.decrypt(blob, str(body.get("passphrase") or ""))
            if body.get("replace"):
                _close_life(server, name)   # the one that lives here gives way to the one restored
            result = taking.restore(path, str(body.get("passphrase") or ""), replace=bool(body.get("replace")))
        except (IdentityError, ValueError) as error:
            raise taking.refusal(error) from None
    if service is not None:
        try:
            service.life(result["identity"])   # it lives here from now on
        except Exception:  # noqa: BLE001 - restored; why it does not start is said when it is opened
            pass
    return result


def _commons_space(server):
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is not None and hasattr(service, "get_commons"):
        return service.get_commons()
    from harness_agent.places.commons import CommonsSpace
    return CommonsSpace(state.agents_root().parent / "commons")


def commons(server, body):
    """GET {room?, limit?, after?, identity?, path?}: list rooms, members/presence, shared files,
    and selected room messages (or read one shared file when `path` is set).
    POST {action|op: send | react | create_room | room_info | add_room_member | remove_room_member |
    rename_room | delete_room | delete_message | opened | read_file | write_file |
    delete_file, ...}: what the person at the frontend does in the shared local multi-agent Commons. Who it is follows from this
    route, and nothing in the request says it. Of each room that the person reads it is said what is new to them: `read_seq`, `unread` and
    `mentioned` (`CommonsSpace.unread`), until they `opened` it, {room, through?: a seq}."""
    from harness_agent.identity.presets import read_owner_profile
    from harness_agent.places.commons import CommonsAccessError

    space = _commons_space(server)
    action = str(_one(body.get("action") if body.get("action") is not None else body.get("op")) or "").strip().lower()
    raw_room = str(_one(body.get("room")) or "").strip()
    room = raw_room or "lounge"
    actor_id = "owner"  # what the Commons calls the person at a frontend

    if not action:
        file_path = str(_one(body.get("path")) or "").strip()
        if file_path:
            try:
                return {"file": space.read_file(file_path), "files_dir": str(space.files_dir)}
            except ValueError as err:
                raise Problem(str(err), "pick an existing file in the Commons shared directory", code="no_file") from None
        called = ("主人", *filter(None, [read_owner_profile().get("owner_name")]))
        rooms = [row | space.unread(row["id"], actor_id=actor_id, called=called) if row["can_read"] else row for row in space.list_rooms(actor_id=actor_id)]
        readable_ids = [r["id"] for r in rooms if r.get("can_read", True)]
        if raw_room:
            slug_cand = space._resolve_room_slug(raw_room)
            with space._lock:
                space._sync_rooms_meta_from_disk_unlocked()
                exists_on_space = slug_cand in space._rooms
            target = slug_cand if exists_on_space else (readable_ids[0] if readable_ids else "lounge")
        else:
            target = room if room in readable_ids else (readable_ids[0] if readable_ids else "lounge")
        try:
            detail = space.read_room(
                target,
                limit=int(_one(body.get("limit")) or 60),
                after_seq=int(_one(body.get("after")) or 0),
                actor_id=actor_id,
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "ask its creator for access", code="forbidden") from None
        return {
            "rooms": rooms,
            "room": detail["room"],
            "messages": [
                {
                    "reaction_rev": 0,
                    "has_shared_artifact": bool(msg.get("has_shared_artifact", False)),
                    **msg,
                }
                for msg in detail["messages"]
            ],
            "members": detail["members"],
            "files": space.list_files(),
            "files_dir": str(space.files_dir),
            "capabilities": {"room_membership": True},
        }
    if action == "create_room":
        try:
            info = space.create_room(
                raw_room or str(body.get("title") or "room"),
                str(body.get("title") or ""),
                creator_id=actor_id,
                actor_id=actor_id,
                members=body.get("members"),
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator may reconfigure this room", code="forbidden") from None
        except (ValueError, TypeError) as err:
            raise Problem(str(err), "check room name and members list", code="bad_room") from None
        return {
            "ok": True,
            "room": info,
            "membership_mode": info["membership_mode"],
            "members": info["members"],
            "can_manage": info["can_manage"],
            "can_read": info["can_read"],
            "rooms": space.list_rooms(actor_id=actor_id),
        }
    if action == "room_info":
        if not raw_room:
            raise Problem("room is required", "specify the room id to inspect", code="bad_room")
        try:
            return space.room_info(raw_room, actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "you are not a member of this explicit room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "pick an existing room", code="bad_room") from None
    if action == "add_room_member":
        if not raw_room:
            raise Problem("room is required", "specify the room id", code="bad_room")
        try:
            res = space.add_room_member(raw_room, str(body.get("member_id") or ""), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator may manage room members", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing room and valid member_id", code="bad_room") from None
        return {**res, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "remove_room_member":
        if not raw_room:
            raise Problem("room is required", "specify the room id", code="bad_room")
        try:
            res = space.remove_room_member(raw_room, str(body.get("member_id") or ""), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator may manage room members", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing explicit room and removable member_id", code="bad_room") from None
        return {**res, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "rename_room":
        if not raw_room:
            raise Problem("room is required", "specify the room id to rename", code="bad_room")
        try:
            info = space.rename_room(raw_room, str(body.get("title") or ""), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator may rename this room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing room and a non-empty title", code="bad_room") from None
        return {"ok": True, "room": info, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "delete_room":
        if not raw_room:
            raise Problem("room is required", "specify a non-default room id to delete", code="bad_room")
        try:
            res = space.delete_room(raw_room, actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator may delete this room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "pick an existing non-default room to delete", code="bad_room") from None
        return {"ok": True, **res}
    if action == "opened":
        try:
            space.opened(room, body.get("through"), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "you are not a member of this explicit room", code="forbidden") from None
        except (TypeError, ValueError) as err:
            raise Problem(str(err), "provide an existing room and the seq of a message", code="bad_room") from None
        return {"ok": True}
    if action == "delete_message":
        if not raw_room:
            raise Problem("room is required", "specify the room containing the message", code="bad_room")
        mid = str(body.get("message_id") or "").strip()
        try:
            res = space.delete_message(raw_room, mid, actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "you are not a member of this explicit room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing room and message_id to delete", code="no_message") from None
        return {"ok": True, **res}
    if action == "send":
        from harness_agent.places.commons import CommonsStaleConflict

        text = str(body.get("text") or "").strip()
        if not text:
            raise Problem("message text is required", "type a message to post in Commons", code="empty_message")
        owner_name = str(body.get("owner_name") or "Owner").strip()[:80] or "Owner"
        uris, _source_ref, has_art = _collect_shared_uris(body)
        try:
            msg = space.post_message(
                room,
                text,
                sender_id=actor_id,
                sender_name=owner_name,
                from_owner=True,
                reply_to=body.get("reply_to"),
                quote=body.get("quote"),
                idempotency_key=body.get("idempotency_key"),
                expected_seq=body.get("expected_seq"),
                has_shared_artifact=has_art,
                uris=uris or None,
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "you are not a member of this explicit room", code="forbidden") from None
        except CommonsStaleConflict as conflict:
            return conflict.to_dict()
        except ValueError as err:
            raise Problem(str(err), "pick an existing message to reply to", code="bad_reply") from None
        return {
            "ok": True,
            "has_shared_artifact": bool(msg.get("has_shared_artifact", False)),
            **({"deduplicated": True} if msg.get("deduplicated") else {}),
            "message": msg,
        }
    if action == "react":
        from harness_agent.places.commons import StaleReaction

        owner_name = str(body.get("owner_name") or "Owner").strip()[:80] or "Owner"
        try:
            rec = space.set_reaction(
                room,
                str(body.get("reaction") or ""),
                message_id=body.get("message_id"),
                target_seq=body.get("target_seq"),
                active=body.get("active", True),
                expected_reaction_rev=body.get("expected_reaction_rev"),
                sender_id=actor_id,
                sender_name=owner_name,
                from_owner=True,
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "you are not a member of this explicit room", code="forbidden") from None
        except StaleReaction as err:
            raise Problem(str(err), "refresh the message and check your reaction", code="stale_reaction") from None
        except ValueError as err:
            raise Problem(str(err), "provide a short reaction and valid message", code="bad_reaction") from None
        return {"ok": True, "reaction": rec}
    if action == "read_file":
        try:
            return {"ok": True, "file": space.read_file(str(body.get("path") or ""))}
        except ValueError as err:
            raise Problem(str(err), "pick an existing file in Commons", code="no_file") from None
    if action == "write_file":
        from harness_agent.places.commons import CommonsFileConflict, parse_bool_flag

        owner_name = str(body.get("owner_name") or "Owner").strip()[:80] or "Owner"
        try:
            append_flag = parse_bool_flag(body.get("append"), name="append", default=False)
            row = space.write_file(
                str(body.get("path") or ""),
                str(body.get("content") if body.get("content") is not None else ""),
                sender_id=actor_id,
                sender_name=owner_name,
                append=append_flag,
                expected_sha=body.get("expected_sha"),
                from_owner=True,
            )
        except CommonsFileConflict as conflict:
            return conflict.to_dict()
        except ValueError as err:
            raise Problem(str(err), "provide a valid relative path and text content", code="bad_file") from None
        return {"ok": True, "file": row, "files": space.list_files()}
    if action == "delete_file":
        owner_name = str(body.get("owner_name") or "Owner").strip()[:80] or "Owner"
        try:
            res = space.delete_file(
                str(body.get("path") or ""),
                sender_id=actor_id,
                sender_name=owner_name,
                from_owner=True,
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "only who wrote a shared file may delete it", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "pick an existing file to delete", code="no_file") from None
        return {"ok": True, **res, "files": space.list_files()}
    raise Problem(
        f"unknown commons action {action!r}",
        "use send, react, create_room, rename_room, delete_room, delete_message, opened, read_file, write_file, or delete_file",
        code="no_action",
    )


def showcase(server, body):
    """GET {identity, id?}: the last works in the showcase of the agent's world, or one with what it consists of and the comments on it.
    An `id` is the path of the work; the last step of it will do. Nothing is executed for it.
    POST {identity, action: publish | comment | remove, ...}: the person at the frontend publishes a work {title, content | path, name, summary,
    tags; id: of one they published, which it takes the place of}, comments on one {id, text}, or removes one they published {id}.
    It is in the showcase of every agent here."""
    from harness_agent.places.showcase import work_of
    from harness_agent.runtime.who import USER
    from harness_agent.runtime.world_exchange import ANSWER

    found = _life(server, body)
    action = str(_one(body.get("action")) or "").strip().lower()
    work = _one(body.get("id"))
    mine = found.showcase
    if not action:
        if not work:
            return {"identity": found.identity.id, "items": mine.rows()}
        try:
            return {"item": mine.item(work)}
        except ValueError as err:
            raise Problem(str(err), "pick an existing showcase item", code="no_item") from None
    if action not in ("publish", "comment", "remove"):
        raise Problem(f"unknown showcase action {action!r}", "use publish, comment or remove", code="no_action")
    if found.world is None:
        raise Problem("the world of this agent is not open", "the-harness host restart opens it", code="no_world")
    shared = _service(server).exchange.showcase
    try:
        id = None
        if work or action != "publish":
            path = mine.item(work)["id"]
            if (id := mine.id_of(path)) is None:
                raise ValueError(f"{path} is not published")
        if action == "publish":
            id = shared.publish(USER, work_of(body, found.identity.world_directory), id)
        elif action == "comment":
            shared.comment(USER, id, body.get("text"))
        else:
            shared.remove(USER, id)
    except (ValueError, OSError) as err:
        raise Problem(str(err), "the showcase is as it was", code="bad_showcase") from None
    mine.missed.over(ANSWER)  # it is told like all the others, and shown when it has it
    if action == "remove":
        return {"ok": True, "removed": path}
    if (path := mine.path(id)) is None:
        raise Problem("it is published, and the world of this agent did not take it yet", "look again in a moment", code="showcase_late")
    return {"ok": True, "item": mine.item(path)}


def _read_there(server, body, path: str, program: str, **asked) -> tuple[str, object]:
    """What a program of an object of the agent's world gives that only reads. Nothing is executed for the world."""
    from harness_agent.world import WorldError

    found = _life(server, body)
    try:
        read = found.world_gives(path, program, **asked)
    except (WorldError, ValueError) as err:
        raise Problem(str(err), "refresh the page", code="not_read") from None
    if read is None:
        raise Problem("the world of this agent is not open", "the-harness host restart opens it", code="no_world")
    return found.identity.id, read


TREE = "/Agent/behavior_tree"
MEMORY = "/Agent/memory"


def behavior_tree(server, body):
    """GET {identity}: {identity, nodes, rewrites, allowed}: the nodes of the behavior tree in the order they are walked, the root first. A node is {node: its path, kind:
    "leaf" | "Selector" | "Sequence" | "Parallel", condition: [{item, direction, threshold}], and action or children: names}. The thresholds are as
    they are now. `item` is "cause" for whatever came, or {what, object | in}, or {what, any: [{what, object | in}]}; the threshold for the clock is {at, given}, else
    it is a number. A node that was rewritten has as `rewritten` the number of the last record there was then. `rewrites` is how often the tree was rewritten.
    `allowed` is which of "add", "change" and "remove" the agent lets the person at the frontend do. That is done by `exchange`, component "App", kind "behavior_tree", content {program, arguments}.
    A node also has `learned`, whether the tree did not begin with it as it is, `triggers`, how often it was triggered, and `running` if what its last trigger led to goes on."""
    from harness_agent.agent.behavior_tree import BY_PERMISSION, FIRST_NODES, REWRITES
    from harness_agent.agent.nodes import REWRITTEN, TRIGGER
    from harness_agent.runtime.who import PERSON

    found = _life(server, body)
    with found.seeing_world():  # all of it is of one moment
        identity, nodes = _read_there(server, body, TREE, "read")
        there = found._content_there
        latest = found.world_gives(MEMORY, "find", kind="trigger", limit=20) or {"records": []}
        running = {one["node"] for one in latest["records"] if one.get("result") is None}
        for node in nodes:
            if rewritten := (there(node["node"]) or {}).get(REWRITTEN):
                node[REWRITTEN] = rewritten["records"]
            node["learned"] = bool(rewritten) or node["node"].removeprefix(TREE) not in FIRST_NODES
            node["triggers"] = found.times_executed(node["node"], TRIGGER)
            if node["node"] in running:
                node["running"] = True
        return {"identity": identity, "nodes": nodes, "rewrites": (there(TREE) or {}).get(REWRITES, 0),
                "allowed": found.lets_by_the_app(TREE, BY_PERMISSION, PERSON)}


def behavior_tree_changes(server, body):
    """GET {identity, before?, limit?}: {identity, changes, before}: how the behavior tree changed, the latest first: {number, time, program: "plant" | "grow" | "add" | "change" |
    "remove", nodes: the paths of those it is about, given: the arguments}. Of a long argument only the beginning is there.
    `before` is what to give for those that follow, None if there are none."""
    try:
        before, limit = (int(value) if (value := _one(body.get(name))) not in (None, "") else None for name in ("before", "limit"))
    except ValueError:
        raise Problem("before and limit are numbers", "refresh the page", code="not_read") from None
    from harness_agent.agent.behavior_tree import FIRST_NODES

    found = _life(server, body)
    with found.seeing_world():
        changes, before = found.tree_changes(TREE, before, min(max(limit or 30, 1), 100))
        for one in changes:
            if one["program"] == "plant":
                _, now = _read_there(server, body, TREE, "read")
                one["nodes"] = [node["node"] for node in now if node["node"].removeprefix(TREE) in FIRST_NODES]
    return {"identity": found.identity.id, "changes": changes, "before": before}


def blackboard(server, body):
    """GET {identity}: {identity, items: [{what, object, value}], came: numbers}: what the last tick measured, and which of the items are what came that it was for."""
    from harness_agent.agent.situation import arrives

    identity, read = _read_there(server, body, "/Agent/blackboard", "read")
    return {"identity": identity, **read, "came": [number for number, one in enumerate(read["items"]) if arrives(one["what"])]}


def memory(server, body):
    """GET {identity, text?, node?, kind?, before?, limit?}: {identity, records, before, objects, allowed, persona}: the records of the memory, the latest first. A record is
    {record: its path, time} with the text of one that the model made, or with {node, tick, cause: {what, object, value, each?}, result} of a trigger;
    the value is None if it was the clock event, and the result is None until it is over. The result of a trigger that woke the model has in `used` what that wake used,
    as in `steps`. `text`: only those that hold it. `kind`: "text" for only those that the model made,
    "trigger" for only those of triggers. `before` is what to give for those that follow, None if there are none. An agent that did not begin yet has no records.
    `objects`: what a person knows the objects by that these records name, by their paths (`LifeChat.told`).
    `persona`: {record, text}, the record that the text which the agent was created with became, with what it says now; null if there was none, or it was removed.
    `allowed` is which of "change" and "remove" the agent lets the person at the frontend do. That is done by `exchange`, component "App", kind "memory", content {program, arguments}: the
    arguments are {record, text} to change what a record says, and {record} to remove it.
    GET {identity, record: the path of one that the model made}: {identity, record, made_in, objects}: the record of the trigger that led to it, None if that is not known."""
    from harness_agent.agent.memory import BY_PERMISSION
    from harness_agent.runtime.life_calendar import PERSON

    if path := _one(body.get("record")):
        found = _life(server, body)
        with found.seeing_world():
            made_in = found.memory_made_in(path)
            led = None if made_in is None else {"record": made_in} | _read_there(server, body, made_in, "read", brief=True)[1]
            return {"identity": found.identity.id, "record": path, "made_in": led, "objects": _named_in(found, [led] if led else [])}
    asked = {name: value for name in ("text", "node", "kind") if (value := _one(body.get(name)))}
    try:
        asked |= {name: int(value) for name in ("before", "limit") if (value := _one(body.get(name))) not in (None, "")}
    except ValueError:
        raise Problem("before and limit are numbers", "refresh the page", code="not_read") from None
    found = _life(server, body)
    with found.seeing_world():
        if found.world is not None and found._content_there(MEMORY) is None:
            return {"identity": found.identity.id, "records": [], "before": None, "objects": {}, "allowed": [], "persona": None}
        identity, read = _read_there(server, body, MEMORY, "find", **asked)
        return {"identity": identity, **read, "objects": _named_in(found, read["records"]), "allowed": found.lets_by_the_app(MEMORY, BY_PERMISSION, PERSON),
                "persona": found.memory_began_with(MEMORY)}


def _named_in(found, records) -> dict:
    """What a person knows the objects by that some records of the memory name."""
    causes = [one for record in records if (cause := record.get("cause")) for one in cause.get("each") or [cause]]
    return found.world_chat.told([path for record in records for path in record.get("about") or ()] + [path for one in causes if (path := one.get("object"))])


def workspaces(server, body):
    """GET {identity}: {identity, workspaces}: the workspaces of the Terminal in the order they were connected first, each {workspace: its path, place:
    {folder} | {ssh: {target, port?, folder}}, title, creator, time, state: "connected" | "disconnected", since, system, shell, running: how many
    commands are being executed, last_command: the time of the last one}.
    GET {identity, workspace, before?, limit?}: {identity, workspace: what its program `read` gives}: the same without the last two, with its
    `instructions` if there are any and its last `commands` without their output. With `number`: {identity, command}: one of them with its output;
    `workspace` can then also be /App/terminal, for a command in the work directory.
    POST {identity, action: "connect", place: {folder} | {ssh: {host, user?, port?, folder?}}, title?}: connect a folder or a machine. One that was
    connected before is the same workspace again. POST {identity, action: "disconnect", workspace}: it stays, and is disconnected. Both give
    {identity, workspace: the row, workspaces}; `workspace` is None if the world is stopped, and it is done when that goes on."""
    from harness_agent.runtime.life_terminal import TERMINAL

    found, action = _life(server, body), str(_one(body.get("action")) or "")
    mine, path = found.world_terminal, _one(body.get("workspace"))
    if action:
        does = _event(server, found, "terminal")
        if action == "connect":
            row = mine.connect(does, body.get("place"), body.get("title"))
        elif action == "disconnect":
            row = mine.disconnect(does, path)
        else:
            raise Problem(f"no workspace action {action!r}", "the actions are connect and disconnect", code="no_action")
        return {"identity": found.identity.id, "workspace": row, "workspaces": mine.rows()}
    if not path:
        return {"identity": found.identity.id, "workspaces": mine.rows()}
    try:
        asked = {name: int(value) for name in ("number", "before", "limit") if (value := _one(body.get(name))) not in (None, "")}
    except ValueError:
        raise Problem("number, before and limit are numbers", "refresh the page", code="not_read") from None
    with found.seeing_world():
        if path != TERMINAL or "number" not in asked:
            path = mine.row(path)["workspace"]
        identity, read = _read_there(server, body, path, "read", **asked)
    return {"identity": identity, "command": read} if "number" in asked else {"identity": identity, "workspace": {"workspace": path} | read}


def worktrees(server, body):
    """GET {identity}: {identity, worktrees: [{name, path}]}: the working copies that conversations of earlier versions had. They stay as they are."""
    found = _identity(body, allow_retired=True)
    folder = found.directory / "worktrees"
    return {"identity": found.id, "worktrees": [{"name": one.name, "path": str(one)} for one in sorted(folder.iterdir()) if one.is_dir()]
            if folder.is_dir() else []}


def tasks(server, body):
    """GET {identity}: the tasks in the agent's world, the latest first: the `id`, which is the path, the `text`, the `state`, `by` whom
    it was created, `claimed_by` whom, and whether it is `claimable` by the person at the frontend. Nothing is executed for it.
    A task is created and claimed by `exchange`, component "tasks": kind "create", content {"text"}; kind "claim", object id."""
    from harness_agent.runtime.life_tasks import rows

    found = _life(server, body)
    if (shown := rows(found)) is None:
        raise Problem("the world of this agent is not open", "the-harness host restart opens it", code="no_world")
    return {"identity": found.identity.id, "tasks": shown}


def world(server, body):
    """GET {identity, path?, offset?, limit?}: an object of the agent's world (default: the top level) as it is: its path, the names
    of the objects in it from the `offset`th on (`next`: the offset of what follows), its programs, what they take
    (`parameters`) and its content, long values cut short. Executes nothing."""
    from harness_agent.world import WorldError

    found = _life(server, body)
    try:
        asked = {name: int(_one(body[name])) for name in ("offset", "limit") if _one(body.get(name)) is not None}
        view = found.world_view(str(_one(body.get("path")) or "/"), **asked)
    except (WorldError, ValueError) as err:
        raise Problem(str(err), "give the path of an object, such as /App", code="no_object") from None
    if view is None:
        raise Problem("the world of this agent is not open", "the-harness host restart opens it", code="no_world")
    return {"identity": found.identity.id, **view}


def exchange(server, body):
    """POST {identity, component, kind, content?, object?, id?}: the person at the frontend does something in the App of the
    agent, such as component "chat", kind "message", content {"text"}. `object` is the path of the object it is about; what
    has the same `id` as before is not done again. Gives whether it `entered` the world of the agent, and if not the `reason`."""
    from harness_agent.runtime.who import USER

    agent = _identity(body).id
    occurred = _service(server).exchange.event(USER, agent, body.get("component"), body.get("kind"), content=body.get("content"),
                                               object=body.get("object"), id=body.get("id"))
    return {"identity": agent, "entered": occurred.entered, "reason": occurred.reason}


def consent(server, body):
    """GET {identity}: {identity, requests, answered, objects, held, not_entered}, what participants decide on in the App of the agent. `requests`: those that wait, the earliest first,
    each with `options`, [{optionId, name, kind}], if the model asked itself for a permission for a tool of its own, and
    {object: the path of whom it was asked of, number, program, arguments, where, by: {id, path}, time}; for a command `arguments` is {command, seconds?}
    and `where` {here: whether it is executed on this computer, folder: its path or null for the work directory, machine?, port?}. `objects`: each
    {object, consenting: the participants whose consent counts, programs: {name: "anyone" | "agent" | "nobody"}, where: of the Terminal and the workspaces}.
    `answered`: the requests that were, the last ones, each also with state: "allowed" | "refused" | "unanswered" | "cancelled", answered_by, answered: the time, and command: {number,
    state, exit_code, reason} or null. `not_entered`: what of `held` did not enter then, with its reason and time. `held`: what was decided while the world is stopped and enters when it goes on, {object, kind, content}.
    POST {identity, object, kind, content, id?}: the person at the frontend decides something; `object` is a path such as /App/terminal. The kinds:
    "allow once" and "refuse", content {request: number}; "allow", {program, anyone?: true, request?: number}, from now on for the Agent or for all objects, and that request is allowed too; "withdraw", {program};
    "choose", {request: number, option: optionId}, for one that has `options`, which no other kind answers;
    "consenting", {add?: [participant], remove?: [participant]};
    and who may come in on /App/chat, /App/group_chat and a connection: "admit", {request: its name} or {people: [participant], groups: [group]}, with admitted: false to refuse;
    "admission", {people, groups: "ask first" | "only those listed" | "everyone", hears: {group: "all" | "addressed"}, each: whether every message that is sent is asked about}. Gives {identity, entered, waits: whether it enters when the world goes on, reason} and what GET gives."""
    from harness_agent.runtime.who import USER
    from harness_agent.runtime.world_outside import Held

    found = _life(server, body)
    shown = {"identity": found.identity.id}
    if body.get("kind") is not None:
        occurred = _service(server).exchange.consent(USER, found.identity.id, body.get("object"), body["kind"], body.get("content"), id=body.get("id"))
        shown |= {"entered": occurred.entered, "waits": isinstance(occurred, Held), "reason": occurred.reason}
    return shown | found.consent.shown()


def feeds(server, body):
    """GET {scope?, identity?, id?, limit?}: list subscribed world feeds and recent items.
    Defaults to `scope='shared'` (Commons-wide shared subscriptions; `identity` optional).
    POST {action: subscribe | unsubscribe | poll, scope?, ...}: manage feeds."""
    action = str(_one(body.get("action")) or "").strip().lower()
    scope = str(_one(body.get("scope")) or "shared").strip().lower()
    if scope not in ("shared", "personal", "all"):
        raise Problem(f"unknown feeds scope {scope!r}", "use shared, personal, or all", code="bad_scope")
    feed_id = _one(body.get("id"))
    limit = max(1, int(_one(body.get("limit")) or 30))
    space = _commons_space(server)
    raw_ident = _one(body.get("identity"))
    ident_id = str(raw_ident).strip() if raw_ident else None

    if not action:
        found = None
        if scope == "personal":
            found = _life(server, body)
        elif scope == "all" or ident_id:
            try:
                found = _life(server, body)
            except Exception:
                found = None
        shared_feeds = space.feeds.list()
        personal_feeds = found.feeds.list() if found is not None else []
        if scope == "shared":
            feeds_list = shared_feeds
            items_list = space.feeds.read_items(feed_id, limit=limit)
        elif scope == "personal":
            feeds_list = personal_feeds
            items_list = found.feeds.read_items(feed_id, limit=limit)
        else:
            feeds_list = shared_feeds + personal_feeds
            items_list = space.feeds.read_items(feed_id, limit=limit) + (
                found.feeds.read_items(feed_id, limit=limit) if found is not None else []
            )
            items_list.sort(key=lambda r: -float(r.get("seen_at") or 0.0))
            items_list = items_list[:limit]
        counts = {f["id"]: int(f.get("item_count") or 0) for f in feeds_list}
        return {
            "scope": scope,
            "identity": (found.identity.id if found is not None else ident_id),
            "feeds": feeds_list,
            "items": items_list,
            "counts": counts,
            "scope_counts": {
                "shared": len(shared_feeds),
                "personal": len(personal_feeds),
            },
        }
    if action in ("subscribe", "unsubscribe", "poll"):
        if scope == "shared":
            if action == "subscribe":
                added_by = str(body.get("added_by") or body.get("owner_name") or "Owner").strip()[:80] or "Owner"
                try:
                    res = space.feeds.subscribe(
                        str(body.get("url") or ""),
                        title=str(body.get("title") or ""),
                        interval_seconds=body.get("interval_seconds"),
                        seed_existing=bool(body.get("seed_existing", True)),
                        added_by=added_by,
                    )
                except ValueError as err:
                    raise Problem(str(err), "check the feed URL or ID", code="bad_feed") from None
                return {"ok": True, "scope": "shared", **res}
            if action == "unsubscribe":
                try:
                    res = space.feeds.unsubscribe(str(body.get("id") or body.get("url") or ""))
                except ValueError as err:
                    raise Problem(str(err), "check the feed URL or ID", code="bad_feed") from None
                return {"ok": True, "scope": "shared", **res}
            deltas = space.feeds.poll(feed_id, force=True)
            if deltas and bool(body.get("emit", True)):
                space.emit_feed_deltas(deltas)
            return {"ok": True, "scope": "shared", "new_items": deltas, "count": len(deltas)}
        found = _life(server, body)
        from harness_agent.runtime.who import PERSON
        from harness_agent.world import WorldError

        does = found.feeds.by_events(_event(server, found, "browser"))
        try:
            if action == "subscribe":
                res = found.feeds.subscribe(does, body.get("url"), by=PERSON, title=body.get("title"), interval_seconds=body.get("interval_seconds"),
                                            seed_existing=bool(body.get("seed_existing", True)))
            elif action == "unsubscribe":
                res = found.feeds.unsubscribe(does, body.get("id") or body.get("url"))
            else:
                res = {"new_items": (new := found.feeds.look_now(feed_id)), "count": len(new)}
        except (ValueError, WorldError) as err:
            raise Problem(str(err), "check the feed URL or ID", code="bad_feed") from None
        return {"ok": True, "scope": scope, **res}
    raise Problem(f"unknown feeds action {action!r}", "use subscribe, unsubscribe, or poll", code="no_action")


def _moments_store(server):
    from harness_agent.places.moments import MomentsStore

    given = getattr(server, "_w2a_moments_store", None)
    if isinstance(given, MomentsStore):
        return given
    exchange = getattr((getattr(server, "background", None) or {}).get("agent"), "exchange", None)
    return MomentsStore() if exchange is None else exchange.moments.store()


def moments(server, body):
    """GET {identity?, author_id?, before?, limit?}: shared bidirectional Moments timeline, or what `author_id` posted there, as the person at the
    frontend has it.
    POST {op: publish | like | comment | delete | delete_comment | mark_read, ...}: what the person at the frontend does there. Who it is
    follows from this route, and nothing in the request says it."""
    store = _moments_store(server)
    req = dict(body or {}) | {"actor_id": "owner", "viewer": "owner"}  # what Moments calls the person at a frontend
    req.pop("_write", None)
    try:
        result = store.dispatch(req)
    except KeyError as err:
        raise Problem(str(err), "refresh Moments and pick an existing post", code="no_moment") from None
    except (TypeError, ValueError) as err:
        raise Problem(str(err), "check the Moments operation and parameters", code="bad_moment") from None

    return result


FIND_LIMIT = 20


def find(server, body):
    """GET {q}: what holds that text, newest first, over every identity on this machine: `messages`
    (of its chats, {identity, chat, seq, ...}; of the rooms the owner reads, {room, id, ...}), `chats`
    by their title ({identity, chat, title}; {room, title}), and `events` of the calendars."""
    wanted = " ".join(str(_one(body.get("q")) or "").split())
    if not wanted:
        return {"messages": [], "events": [], "chats": []}
    service = server.background["agent"]
    messages, events, chats = [], [], []
    for life in service.active() if hasattr(service, "active") else list(service.lives.values()):
        name = life.identity.id
        messages += [{"identity": name, **hit} for hit in life.world_chat.find(wanted, FIND_LIMIT)]
        chats += [{"identity": name, "chat": row["chat"], "title": row["title"]} for row in life.world_chat.listing()
                  if row["chat"] != MAIN and wanted.casefold() in row["title"].casefold()]
        events += [{"identity": name, **row} for row in life.calendar.week(None, None, q=wanted)["entries"][:FIND_LIMIT]]
    space, needle = _commons_space(server), wanted.casefold()
    for room in space.list_rooms(actor_id="owner"):
        if not room.get("can_read", True):
            continue
        if needle in room["title"].casefold():
            chats.append({"room": room["id"], "title": room["title"]})
        for row in space.read_room(room["id"], limit=1000, actor_id="owner")["messages"]:
            text = " ".join(str(row.get("text") or "").split())
            at = text.casefold().find(needle)
            if at >= 0:
                start = max(0, at - 24)
                messages.append({"room": room["id"], "title": room.get("title") or room["id"], "id": row["id"],
                                 "time": row.get("time") or row.get("ts"), "mine": bool(row.get("from_owner")),
                                 "name": row.get("name"), "text": ("…" if start else "") + text[start:at + len(needle) + 80]})
    messages.sort(key=lambda row: float(row.get("time") or 0), reverse=True)
    return {"messages": messages[:FIND_LIMIT], "events": events[:FIND_LIMIT], "chats": chats[:FIND_LIMIT]}


def moment_media(server, body):
    """GET {name}: the picture of a post, at an address of its own. A post's picture never changes."""
    found = _moments_store(server).read_media(str(_one(body.get("name")) or ""))
    if found is None:
        raise Problem("no such picture", "refresh Moments", code="no_moment_media")
    return (*found, [("X-Content-Type-Options", "nosniff"),
                     ("Cache-Control", "private, max-age=31536000, immutable")])


def _owner_may_see_message(server, message_id: str, chat_hint: str | None = None) -> bool:
    """False for a message of a room the owner is not a member of."""
    try:
        space = _commons_space(server)
    except (OSError, ValueError, KeyError, RuntimeError, AttributeError):
        return True

    if chat_hint and chat_hint.startswith("room:") and not space.has_member(chat_hint.split(":", 1)[1], "owner"):
        return False
    try:
        with space._lock:
            room_slugs = list(space._rooms.keys())
    except (AttributeError, TypeError, RuntimeError):
        return True
    for slug in room_slugs:
        if space.get_message(message_id, room=slug) is not None:
            return space.has_member(slug, "owner")
    return True


def artifact_preview(server, body):
    """GET {moment_id | message_id, viewer?}: the shared file of one Moment or message, for the owner.
    Refuses bare paths and ambiguous dual sources, and a message of a room the owner is not in. No
    renderer of shared files is installed, so an allowed source answers `browser_object_unavailable`."""
    if not isinstance(body, dict):
        raise Problem("invalid preview request", "pass moment_id or message_id", code="bad_request")
    forbidden_keys = {"uri", "url", "path", "file", "action", "op"} & set(body.keys())
    if forbidden_keys:
        raise Problem(
            "raw URI/path parameters are forbidden on artifact_preview",
            "pass only moment_id or message_id",
            code="bad_request",
        )

    raw_moment_id = _one(body.get("moment_id"))
    raw_message_id = _one(body.get("message_id"))
    moment_id = str(raw_moment_id).strip() if raw_moment_id is not None and str(raw_moment_id).strip() else None
    message_id = str(raw_message_id).strip() if raw_message_id is not None and str(raw_message_id).strip() else None
    if bool(moment_id) == bool(message_id):
        raise Problem(
            "exactly one of moment_id or message_id is required for artifact_preview",
            "open preview from a single shared Moment or chat message",
            code="bad_request",
        )

    source_kind = "moment" if moment_id else "message"
    source_id = moment_id or message_id
    canonical_uri: str | None = None

    if moment_id:
        moment_row = _moments_store(server).get_moment(moment_id, viewer="owner")
        if moment_row is not None:
            src_ref = moment_row.get("source_ref")
            if isinstance(src_ref, str) and src_ref.strip():
                canonical_uri = src_ref.strip()
            elif isinstance(src_ref, dict) and str(src_ref.get("uri") or "").strip():
                canonical_uri = str(src_ref["uri"]).strip()
            else:
                for item in moment_row.get("media") or ():
                    if isinstance(item, dict):
                        u = str(item.get("uri") or "").strip()
                        if u and not u.lower().startswith("data:"):
                            canonical_uri = u
                            break
    elif not _owner_may_see_message(server, message_id, str(_one(body.get("chat")) or "").strip() or None):
        return {
            "ok": False,
            "error": "forbidden: message is not visible to owner",
            "source_kind": source_kind,
            "source_id": source_id,
        }

    return {
        "ok": False,
        "available": False,
        "error": "browser_object_unavailable",
        "source_kind": source_kind,
        "source_id": source_id,
        "canonical_uri": canonical_uri,
    }


api = {"dialogue": dialogue, "take": take, "calendar": calendar, "notifications": notifications, "settings": settings, "life": life, "chats": chats, "chat": chat,
       "stream": stream, "steps": steps, "file_changes": file_changes, "say": say, "stop": stop, "opened": opened, "attach": attach, "commons": commons, "pulse": pulse, "doing": doing, "owner": owner, "find": find,
       "moments": moments, "moment_media": moment_media, "artifact_preview": artifact_preview, "showcase": showcase, "tasks": tasks,
       "feeds": feeds, "world": world, "behavior_tree": behavior_tree, "behavior_tree_changes": behavior_tree_changes, "blackboard": blackboard, "memory": memory, "workspaces": workspaces, "worktrees": worktrees,
       "exchange": exchange, "consent": consent, "pause": pause, "resume": resume, "places": places, "identities": identities, "identity": identity_change,
       "presets": presets, "avatar": avatar, "usage": usage, "recover": recover}


def identity(name=None, ask=None) -> dict:
    """The identity a terminal chat runs as: `name` (--identity), else the current or only
    one, else `ask(ids)` (None: an error). Its life is claimed for the calling process.
    {id, name, runtime, account, release}: runtime is what its conversations carry, account the
    folder of its spending account (harness.sdk.spending), release() lets go of the life when
    the chat closes."""
    chosen = Identity(state.resolve(name, ask=ask), create=False)
    claimed = chosen.live()
    runtime = {"identity": chosen.id, "account": str(chosen.account().directory)}
    return {"id": chosen.id, "name": chosen.name, "runtime": runtime, "account": runtime["account"],
            "release": (lambda: None) if claimed["attached"] else (lambda: state.release(chosen))}


def world_model(identity: str):
    """What lets a model execute in the world of the identity `identity`: every model call of a
    conversation that is its asks it (extensions.py)."""
    return open_model(Identity(identity, create=False), clock=time.time)


# The channels (harness channels, /channels, Settings › Connectors), and what harness library shows of an agent (the core calls library_command).
from harness_agent.places.channels import channels as _channels  # noqa: E402
from harness_agent.frontends import library_main as library_command  # noqa: E402,F401

api["channels"] = _channels
