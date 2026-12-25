"""What the agent package gives the session host and the core's frontends (the core calls
these by name, harness/extensions.py, and imports nothing of this package):

    api        /api/agent/dialogue, /api/agent/memory, /api/agent/identities,
               /api/agent/identity (new, use, rename, delete); the life of each identity:
               /api/agent/life (status), /api/agent/chats (the conversations), /api/agent/chat (the
               messages of one after a number, and what goes on for it), /api/agent/stream,
               /api/agent/say (a message to it), /api/agent/queue (the messages that wait for its
               world to go on), /api/agent/stop, /api/agent/opened, /api/agent/pause,
               /api/agent/resume, /api/agent/places (connect, disconnect),
               /api/agent/world (an object of its world), /api/agent/exchange (do something
               in its App)
    background the resident life of every identity (life.Service): keeps the host up
    identity   the identity a terminal chat runs as (harness --identity)
    Ghost / Agent  harness.sdk.Ghost (alias harness.sdk.Agent)"""
import hashlib
import json
import time
from functools import partial

from harness.sdk import Problem
from harness_agent.memory import state
from harness_agent.sdk import Agent, Ghost  # noqa: F401  (harness.sdk.Ghost / harness.sdk.Agent)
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


def bring_over(kind: str) -> dict:
    """A new identity from one of them: persona, memory and skills, never its tokens or keys."""
    from harness_agent.identity.take import import_from

    return import_from(str(kind))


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
    from harness_agent.runtime.world_exchange import USER

    return partial(_service(server).exchange.event, USER, found.identity.id, *component)


def _the_conversation(chat) -> str:
    """There is one conversation with the person at the frontends."""
    name = str(_one(chat) or MAIN).strip() or MAIN
    if name != MAIN:
        raise Problem("messages are sent in the main conversation only", "open the main conversation", code="no_chat")
    return name


def dialogue(server, body):
    """POST {text, timeout?}: a message to the identity, and what it sent in the conversation until all was over that the message led to:
    {identity, session, answer, messages}."""
    from harness_agent.runtime.world_outside import Held

    chat = _the_conversation(body.get("session") or body.get("chat"))
    found = _life(server, body)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("say something to the agent")
    occurred, _ = found.world_chat.said(_event(server, found), text)
    if isinstance(occurred, Held):
        raise Problem(occurred.reason, "the-harness agent about says why it is stopped", code="stopped")
    return {"identity": found.identity.id, "session": chat, **found.world_chat.answer_to(occurred, float(body.get("timeout") or 900))}


def memory(server, body):
    return _identity(body).memory()


def identities(server, body):
    state.first()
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


def _is_untouched_default(server, ident_id: str) -> bool:
    from harness_agent.places.chats import Chats

    if ident_id != "default":
        return False
    folder = state.agents_root() / "default"
    if not folder.is_dir():
        return False
    places_file = folder / "places.json"
    if places_file.is_file():
        places = state.read(places_file, [])
        if places:
            return False
    mem_dir = folder / "memory"
    if mem_dir.is_dir() and any(mem_dir.glob("*.md")):
        return False
    if (folder / "world" / "app.db").is_file():
        service = (getattr(server, "background", None) or {}).get("agent")
        live = service.running(ident_id) if service is not None else None
        if live is None or live.world_chat.has_any() or live.entering():
            return False
    sessions_dir = folder / "sessions"
    if sessions_dir.is_dir():
        try:
            chats = Chats(Identity("default", create=False))
            try:
                if chats.has_any_activity():
                    return False
            finally:
                chats.close()
        except Exception:
            pass
    return True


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


def avatar(server, body):
    """GET {identity}: serve `agents/<id>/avatar.png` as image/png (404 when none).
    POST {identity, avatar_preset?, avatar_png_b64?, avatar_source?, iris_skin?, iris_mounts?,
    mount_asset?, unmount_asset_id?, clear_mounts?, clear?}: update preset, PNG, or verified M3 iris state."""
    from http import HTTPStatus
    import json as _json

    write_keys = (
        "avatar_preset",
        "avatar_png_b64",
        "clear",
        "avatar_source",
        "iris_skin",
        "iris_mounts",
        "mount_asset",
        "unmount_asset_id",
        "clear_mounts",
    )
    is_write = any(k in body for k in write_keys)
    target = _identity(body, allow_retired=not is_write)
    if is_write:
        raw_src = body.get("avatar_source")
        avatar_src = str(raw_src).strip() if raw_src is not None and str(raw_src).strip() else None
        try:
            if body.get("clear"):
                target.clear_avatar()
            if body.get("avatar_preset"):
                target.set_avatar_preset(
                    str(body["avatar_preset"]),
                    clear_custom=not bool(body.get("avatar_png_b64")),
                    avatar_source=avatar_src if not body.get("avatar_png_b64") else None,
                )
            if body.get("avatar_png_b64"):
                blob = _decode_avatar_png(body.get("avatar_png_b64"))
                if blob is not None:
                    target.save_avatar_png(blob, avatar_source=avatar_src)
            has_iris_mutation = any(
                k in body
                for k in ("iris_skin", "iris_mounts", "mount_asset", "unmount_asset_id", "clear_mounts")
            ) or (
                avatar_src is not None
                and not body.get("avatar_png_b64")
                and not body.get("avatar_preset")
            )
            if has_iris_mutation:
                target.update_iris_avatar(
                    avatar_source=avatar_src,
                    iris_skin=body.get("iris_skin"),
                    iris_mounts=body.get("iris_mounts"),
                    mount_asset_item=body.get("mount_asset"),
                    unmount_asset_id=body.get("unmount_asset_id"),
                    clear_mounts=bool(body.get("clear_mounts")),
                )
        except Problem:
            raise
        except (state.IdentityError, ValueError, TypeError, KeyError, OSError) as err:
            raise Problem(
                str(err),
                "provide a valid avatar_source ('generated'|'uploaded'|'preset') and verified M3 iris skin/mounts",
                code="invalid_avatar",
            ) from None
        return {"identity": target.id, **target.avatar_info()}

    avatar_path = target.directory / "avatar.png"
    if not avatar_path.is_file() or avatar_path.is_symlink():
        payload = _json.dumps({"error": "avatar not found"}).encode("utf-8")

        def _missing(handler):
            handler._send(HTTPStatus.NOT_FOUND, payload, "application/json; charset=utf-8",
                          [("X-Content-Type-Options", "nosniff")])

        return _missing
    data = avatar_path.read_bytes()
    headers = [
        ("X-Content-Type-Options", "nosniff"),
        ("Cache-Control", "private, max-age=3600"),
    ]

    def _serve(handler):
        handler._send(HTTPStatus.OK, data, "image/png", headers)

    return _serve


def presets(server, body):
    """GET: SSOT presets catalog (8 cute ghost avatars, proactivity modes, base styles,
    3-way characteristics, trait tags, defaults, global owner_name).
    POST actions:
    - `synthesize`: synthesize a SOUL.md draft from `{spec, name?, lang?, custom_text?, custom_lines?}`.
    - `inspect`: detect whether an identity's (or raw text's) SOUL.md uses standard generated lines.
    - `apply`: update an existing identity's SOUL.md and `agent.proactive` (enforcing explicit
      `confirm_overwrite=True` whenever custom lines would be replaced)."""
    from harness_agent.identity import presets as presets_mod

    action = _one(body.get("action"))
    if action == "synthesize":
        spec = body.get("spec") if isinstance(body.get("spec"), dict) else {}
        extra_text = str(body.get("custom_text") or "")
        extra_lines = body.get("custom_lines") if isinstance(body.get("custom_lines"), list) else None
        return {
            "soul": presets_mod.synthesize_soul(
                spec,
                name=str(body.get("name") or ""),
                lang=str(body.get("lang") or "zh"),
                extra_text=extra_text,
                extra_lines=extra_lines,
            )
        }
    if action == "inspect":
        lang = str(_one(body.get("lang")) or "zh")
        if body.get("text") is not None and not _one(body.get("identity")):
            raw_text = str(body.get("text") or "")
            proactive = str(_one(body.get("proactive")) or "").strip() or None
            parsed = presets_mod.parse_soul(raw_text, current_proactive=proactive, lang=lang)
            return {**parsed, "raw_text": raw_text, "proactive": proactive or "on"}
        target = _identity(body, allow_retired=True)
        soul_path = target.directory / "SOUL.md"
        raw_text = soul_path.read_text(encoding="utf-8") if soul_path.is_file() else ""
        current_proactive = str(target.settings().get("proactive") or "on")
        parsed = presets_mod.parse_soul(raw_text, current_proactive=current_proactive, lang=lang)
        return {
            **parsed,
            "identity": target.id,
            "name": target.name,
            "raw_text": raw_text,
            "proactive": current_proactive,
        }
    if action == "apply":
        from harness.sdk import atomic_write

        target = _identity(body, allow_retired=True)
        req_lang = _one(body.get("lang"))
        soul_path = target.directory / "SOUL.md"
        raw_before = soul_path.read_text(encoding="utf-8") if soul_path.is_file() else ""
        current_proactive = str(target.settings().get("proactive") or "on")
        before = presets_mod.parse_soul(
            raw_before,
            current_proactive=current_proactive,
            lang=str(req_lang or "zh"),
        )
        normalize = bool(body.get("normalize"))
        keep_custom = bool(body.get("keep_custom", not normalize))
        confirm_overwrite = bool(body.get("confirm_overwrite"))
        if before["status"] == "custom" and not confirm_overwrite:
            raise Problem(
                "Custom SOUL.md requires confirmation before normalizing",
                "Review the replacement and confirm before saving.",
                code="confirm_required",
            )
        if before["status"] == "mixed" and not keep_custom and not confirm_overwrite:
            raise Problem(
                "Replacing custom lines in SOUL.md requires confirmation",
                "Keep custom lines or confirm normalization before saving.",
                code="confirm_required",
            )

        spec = body.get("spec") if isinstance(body.get("spec"), dict) else None
        effective_lang = str(
            req_lang if req_lang else (before["lang"] if before["status"] in ("standard", "mixed") else "zh")
        )
        soul_override = body.get("soul")
        if isinstance(soul_override, str):
            final_soul = soul_override
        else:
            if body.get("name") is not None:
                name_val = str(body.get("name") or "")
            elif before["status"] in ("standard", "mixed"):
                name_val = before["detected_name"]
            else:
                name_val = "" if (target.name == "default" and target.id == "default") else target.name
            extra_text = before["custom_text"] if (keep_custom and before["has_custom_lines"]) else ""
            final_soul = presets_mod.synthesize_soul(
                spec or before["spec"],
                name=name_val,
                lang=effective_lang,
                extra_text=extra_text,
            )

        if final_soul.strip():
            state.write_persona_md(target.directory, "SOUL.md", final_soul)
        else:
            atomic_write(soul_path, state.TEMPLATES["SOUL.md"])

        proactive_mode = (spec or {}).get("proactive_mode") or _one(body.get("proactive_mode"))
        if proactive_mode:
            target.set_setting("proactive", presets_mod.proactive_setting_for(str(proactive_mode)), "agent")
        elif _one(body.get("proactive")) in ("on", "learn_only", "off"):
            target.set_setting("proactive", str(_one(body.get("proactive"))), "agent")

        written = soul_path.read_text(encoding="utf-8") if soul_path.is_file() else ""
        updated_proactive = str(target.settings().get("proactive") or "on")
        return {
            "ok": True,
            "identity": target.id,
            "name": target.name,
            "proactive": updated_proactive,
            "soul": written,
            "parsed": presets_mod.parse_soul(written, current_proactive=updated_proactive, lang=effective_lang),
        }
    return presets_mod.catalog_payload()


def _extract_init_settings(body: dict) -> dict:
    init_settings = dict(body.get("settings") or {}) if isinstance(body.get("settings"), dict) else {}
    for short, full in (("model", "agent.model"),
                        ("reasoning_effort", "agent.reasoning_effort"),
                        ("model_options", "agent.model_options"),
                        ("proactive", "agent.proactive"), ("learning_mode", "learning.mode"),
                        ("workspace_path", "agent.workspace_path"),
                        ("workspace_quota_mb", "agent.workspace_quota_mb"),
                        ("improvement_program", "agent.improvement_program")):
        if body.get(short) not in (None, "", {}):
            init_settings[full] = body[short]
    return init_settings


def _apply_identity_settings(target: Identity, init_settings: dict) -> None:
    from harness.sdk import check_setting, settings_schema

    for full_key, raw_value in init_settings.items():
        if raw_value is None or raw_value == "":
            continue
        section_name, dot, key = str(full_key).partition(".")
        if not dot:
            section_name, key = "agent", section_name
        spec = (settings_schema.get(section_name) or {}).get(key)
        if spec is None or spec.scope != "identity":
            continue
        checked = check_setting(section_name, key, raw_value)
        target.set_setting(key, checked, section_name=section_name)


def _begin_life(server, ident_id: str) -> None:
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is not None:
        try:
            service.life(ident_id).model_changed()
        except Exception:  # why it does not start is said when it is opened
            pass


def identity_change(server, body):
    """POST {action: new | use | rename | delete | setup, id, name?, from?, new_id?,
    soul?, user?, owner_name?, avatar_preset?, avatar_png_b64?, ...}:
    what harness agent new, use, rename, delete and first-run setup do; returns the identities after it."""
    import time as _time
    from harness_agent.identity import presets as presets_mod

    action, name = body.get("action"), body.get("id")
    owner_name = str(body.get("owner_name") or "").strip()
    user_body = str(body.get("user") or "").strip()
    lang = str(body.get("lang") or "zh")
    if owner_name:
        presets_mod.save_owner_profile(owner_name)
    combined_user = (
        user_body if (user_body and (not owner_name or owner_name in user_body))
        else presets_mod.format_user_md(owner_name, user_body, lang=lang)
    )
    avatar_preset = str(body.get("avatar_preset") or "").strip() or None
    avatar_bytes = _decode_avatar_png(body.get("avatar_png_b64"))
    raw_avatar_src = body.get("avatar_source")
    avatar_source = (
        str(raw_avatar_src).strip()
        if raw_avatar_src is not None and str(raw_avatar_src).strip()
        else None
    )
    iris_mounts = body.get("iris_mounts")

    if action == "new":
        init_settings = _extract_init_settings(body)
        try:
            created = state.create(
                name,
                display=body.get("name"),
                source=body.get("from") or None,
                clone=body.get("clone") if isinstance(body.get("clone"), dict) else None,
                settings=init_settings or None,
                soul=body.get("soul"),
                user=combined_user or None,
                avatar_preset=avatar_preset,
                avatar_bytes=avatar_bytes,
                avatar_source=avatar_source,
                iris_mounts=iris_mounts,
                access_mode=body.get("access_mode"),
            )
        except state.IdentityError:
            raise
        except (ValueError, TypeError, KeyError, OSError) as err:
            raise Problem(str(err), "check avatar_source and iris_mounts", code="invalid_avatar") from None
        if body.get("name") or body.get("soul") or combined_user:
            state.save(created.directory / "named.json", {"at": _time.time(), "source": "new"})
        _change_quota(created, body)
        _begin_life(server, created.id)
    elif action == "use":
        state.use(name)
    elif action == "rename":
        target = Identity(name, create=False)
        target.rename(body.get("name"))
        state.save(target.directory / "named.json", {"at": _time.time(), "source": "rename"})
    elif action == "delete":
        _close_life(server, name)
        state.delete(name)
        _detach_commons(server, name)
    elif action == "setup":
        cur_id = str(name or state.resolve()).strip()
        display = str(body.get("name") or "").strip()
        new_id = str(body.get("new_id") or "").strip()
        soul = str(body.get("soul") or "").strip()
        init_settings = _extract_init_settings(body)
        if new_id and new_id != cur_id:
            state.identifier(new_id)
            target = state.create(
                new_id,
                display=display or new_id,
                source=body.get("from") or None,
                clone=body.get("clone") if isinstance(body.get("clone"), dict) else None,
                settings=init_settings or None,
                soul=soul or None,
                user=combined_user or None,
                avatar_preset=avatar_preset,
                avatar_bytes=avatar_bytes,
                avatar_source=avatar_source,
                iris_mounts=iris_mounts,
            )
            state.use(new_id)
            if _is_untouched_default(server, cur_id):
                _close_life(server, cur_id)
                state.delete(cur_id)
                _detach_commons(server, cur_id)
        else:
            target = Identity(cur_id, create=False)
            if display:
                target.rename(display)
            if soul:
                state.write_persona_md(target.directory, "SOUL.md", soul)
            if combined_user:
                state.write_persona_md(target.directory, "USER.md", combined_user)
            if avatar_preset:
                target.set_avatar_preset(
                    avatar_preset,
                    clear_custom=avatar_bytes is None and bool(body.get("clear_avatar")),
                    avatar_source=avatar_source if avatar_bytes is None else None,
                )
            if avatar_bytes is not None:
                target.save_avatar_png(avatar_bytes, avatar_source=avatar_source)
            elif avatar_source is not None or iris_mounts is not None:
                target.update_iris_avatar(avatar_source=avatar_source, iris_mounts=iris_mounts)
            if iris_mounts is not None and avatar_bytes is not None:
                target.update_iris_avatar(iris_mounts=iris_mounts)
            if init_settings:
                _apply_identity_settings(target, init_settings)
        if display or new_id or soul or combined_user or avatar_preset or avatar_bytes is not None:
            state.save(target.directory / "named.json", {"at": _time.time(), "source": "onboarding"})
        _change_quota(target, body)
        if "autostart" in body and body.get("autostart") is not None:
            app_obj = getattr(server, "app", None)
            if app_obj is not None and hasattr(app_obj, "settings"):
                try:
                    app_obj.settings.update({"agent": {"autostart": bool(body.get("autostart"))}})
                except Exception:
                    pass
        _begin_life(server, target.id)
    else:
        raise Problem(f"no action {action!r} for identities",
                      "the actions are new, use, rename, delete and setup", code="no_action")
    return Agent.list()


def _change_quota(identity, body) -> dict:
    """What `body` says of the quota of the identity's model ({limit, fill}, see usage), done; the quota after it."""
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
    with Chats(identity) as chats:
        known = set(chats.ids())
        by_chat, by_task = [], []
        for source in span.pop("by_source"):
            if source["kind"] == "chat":
                by_chat.append({"chat": source["id"], "there": source["id"] in known,
                                "title": chats.meta(source["id"]).get("title") if source["id"] in known else source["id"],
                                **{key: source[key] for key in ("cost_usd", "plan_usd", "calls", "seconds", "last")}})
            else:
                if not source.get("title") and source["id"] in known:
                    source["title"] = chats.meta(source["id"]).get("title")  # learning from that chat
                by_task.append({key: source[key] for key in ("kind", "id", "title", "whose", "cost_usd", "plan_usd", "calls",
                                                             "seconds", "last")})
    today = {**account.day(), "budget_available": budget_ok}
    return {"identity": identity.id, "budget_available": budget_ok, **span, "by_chat": by_chat, "by_task": by_task,
            "today": today, "quota": quota, **({"week": account.week()} if _one(body.get("week")) else {})}


def life(server, body):
    """How the identity's life is (`Life.status`): `state` is "running", or why its world does not go on or the model does not execute:
    "paused", "no model", "model unusable", "out of quota", "not open". `problem` is why the model failed the last time, if it did."""
    return _life(server, body).status()


def _flag(value) -> bool:
    return str(_one(value) or "").strip().lower() in ("1", "true", "yes", "on")


def chats(server, body):
    """GET {q}: the conversations in the agent's world, the main one first, then by the last message; `q`: those whose title or messages
    hold that text. POST {action: model | rename | mode, chat: "main", model, effort, model_options, title, mode}: the list after it (model: the
    agent uses that entry of the model list from now on; null: the one of its settings again)."""
    found = _life(server, body)
    action = _one(body.get("action"))
    if action:
        chat = _the_conversation(body.get("chat"))
        if action == "model":
            found.choose_model(body.get("model"), body.get("effort"), body.get("model_options"))
        elif action == "rename":
            found.chats.rename(chat, body.get("title"))
        elif action == "mode":
            if body.get("mode") not in ("plan", "ask", "auto", "full"):
                raise Problem(f"no chat mode {body.get('mode')!r}", "mode is plan, ask, auto or full", code="no_mode")
            found.chats.update(chat, mode=body["mode"])
            found.chats.notify()
        else:
            raise Problem(f"no chat action {action!r}", "the actions are model, rename and mode", code="no_action")
    archived = body.get("archived") is True or _flag(body.get("archived"))
    return {"identity": found.identity.id, "chats": [] if archived else found.world_chat.listing(_one(body.get("q")))}


def _going_on(found, chat: str) -> dict:
    """What goes on for a conversation, in the answers of `chat` and `stream`. `state` and `problem` are those of `life`."""
    return {"live": found.world_chat.live(chat), "busy": chat in found.busy, "stopping": found.world_chat.stopping(chat),
            "state": found.state(), "problem": found.problem, "queue": _queue(found, chat)}


def _queue(found, chat: str) -> dict:
    """The messages that wait for the world to go on, in the order they were sent, and the wake that goes on."""
    live = found.world_chat.live(chat)
    return {"chat": chat, "held": bool(found.why_stopped()), "queued": found.world_chat.waiting(chat),
            "running": None if live is None else {"id": live["job"], "kind": "wake", "text": "", "since": live["since"]}}


def chat(server, body):
    """GET {chat, after?, before?, all?, limit?}: the messages of a conversation as it is in the agent's world, and what goes on for it.
    A record is {seq, event: "user" | "reply", time, text, id, message_id, state, reason?, files?, ...}: `seq` is the number of the message, `id`
    its path, and `state` what became of it (received, sending, sent, not sent).
    - `before=<seq>`: up to `limit` messages before that one (scroll-up history).
    - `after=<seq>`: those after it, the last `limit` of them.
    - `all=1` (or `limit=0`): all.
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
    page = found.world_chat.page(name, after=after, before=before, limit=limit)
    return {"chat": name, "meta": found.world_chat.meta(name), "records": _decorate_chat_records_shared_flag(page["records"]),
            "has_more": page["has_more"], **{key: page[key] for key in ("oldest_seq", "newest_seq") if page[key] is not None},
            **({"complete": True} if after <= 0 and before is None and not page["has_more"] else {}), **_going_on(found, name)}


def stream(server, body):
    """GET {identity, chat, after}: Server-Sent Events, each what `chat` gives: with the messages that are new, or with another state than
    before, whenever anything in it is another. A comment keeps the connection open while nothing is."""
    found = _life(server, body)
    name = _one(body.get("chat")) or MAIN
    cursor = int(_one(body.get("after")) or 0)
    found.world_chat.path(name)  # there is one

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
                    version = found.chats.chat_version(name)
                else:
                    changed, version = found.chats.wait_chat_change(name, version, timeout=15.0)
                    if not found.alive:
                        return
                    if not changed:
                        handler.wfile.write(b": keepalive\n\n")
                        handler.wfile.flush()
                        continue
                earliest = min([cursor, *(number - 1 for number in unsettled)])
                page = found.world_chat.page(name, after=earliest, limit=500 if earliest <= 0 else None)
                records = [row for row in page["records"] if row["seq"] > cursor or unsettled.get(row["seq"], row["state"]) != row["state"]]
                cursor = max(cursor, page["newest_seq"] or 0)
                unsettled |= {row["seq"]: row["state"] for row in records}
                unsettled = {number: known for number, known in unsettled.items() if known == "sending"}
                now = {"chat": name, "meta": found.world_chat.meta(name), **_going_on(found, name)}
                if not records and now == sent:
                    continue
                sent = now
                payload = {**now, "records": _decorate_chat_records_shared_flag(records)}
                handler.wfile.write(f"event: chat\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
                handler.wfile.flush()
        except (Problem, OSError):  # the conversation or the connection is gone
            return

    return _serve


def queue(server, body):
    """GET {chat}: the messages that wait for the world of the agent to go on, and what goes on for the conversation."""
    if _one(body.get("action")):
        raise Problem("a message that was sent is not changed", "resume the agent: it is received then", code="no_action")
    return _queue(_life(server, body), _one(body.get("chat")) or MAIN)


def stop(server, body):
    """POST {chat}: stop the wakes that go on for the conversation: {stopped, stopping}."""
    found, name = _life(server, body), _one(body.get("chat")) or MAIN
    return {"chat": name, "stopped": found.world_chat.stop(name), "stopping": found.world_chat.stopping(name)}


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
    besides = {"uris": uris, "source_ref": source_ref, "place": body.get("place")}
    for name in ("source_moment_id", "burst_id"):
        besides[name] = str(body.get(name) or "").strip()
        if any(ord(letter) < 32 for letter in besides[name]):
            raise Problem(f"{name} contains control characters", "provide a valid one", code="bad_request")
    index = body.get("burst_index")
    if index is not None and (type(index) is not int or index < 0):
        raise Problem("burst_index must be a non-negative integer", "provide a valid one", code="bad_request")
    return {name: value for name, value in besides.items() if value} | ({} if index is None else {"burst_index": index})


def say(server, body):
    """POST {chat: "main", text, files, client_id?, source_moment_id?, burst_id?, burst_index?, uris?}: a message of the person at the frontend
    in the chat of the agent. `files`: ids of attachments (attach). What has the same `client_id` as before is the same message.
    Gives its `message_id`, or `queued`, the id by which it waits, if the world of the agent is stopped."""
    from harness_agent.runtime.world_outside import Held

    chat_id = _the_conversation(body.get("chat"))
    found, text, files = _life(server, body), body.get("text"), body.get("files") or ()
    if not isinstance(text, str) or (not text.strip() and not files):
        raise ValueError("say something to the agent")
    besides = _said_besides(body)
    occurred, id = found.world_chat.said(_event(server, found), text, files=files, id=str(body.get("client_id") or "").strip() or None, **besides)
    shared = _collect_shared_uris(body)[2]
    if isinstance(occurred, Held):
        return {"chat": chat_id, "queued": id, "has_shared_artifact": shared}
    return {"chat": chat_id, "message_id": found.world_happened(occurred)["object"], "has_shared_artifact": shared}


def attach(server, body):
    """POST {chat, name, type, data}: keep a file (`data`: its content in base64) for a message
    of the chat: {id, name, size, type}. say's `files` names it."""
    import base64
    import binascii

    found = _life(server, body)
    try:
        content = base64.b64decode(str(body.get("data") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise Problem("the file did not arrive whole", "attach it again", code="attachment_data") from None
    row = found.chats.attach(_the_conversation(body.get("chat")), body.get("name"), content, body.get("type"))
    return {key: row[key] for key in ("id", "name", "mime", "type", "size", "url")}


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
    """POST {action: connect, kind, ...}, {action: disconnect, place} or {action: project,
    folder} (the place of that project folder, connected now when it was not: `place` is its
    id); else the places."""
    found = _life(server, body)
    if body.get("action") == "project":
        row = found.project(body.get("folder"))
        return {"places": [place.describe() for place in found.places.values()], "place": row["id"]}
    if body.get("action") == "ssh":
        row = found.ssh_project(body.get("host"), body.get("folder") or body.get("path") or "~",
                                user=body.get("user"), port=body.get("port"), title=body.get("title"))
        return {"places": [place.describe() for place in found.places.values()], "place": row["id"]}
    if body.get("action") == "connect":
        fields = {key: value for key, value in body.items() if key not in ("action", "identity", "kind")}
        found.connect(body["kind"], **fields)
    elif body.get("action") == "disconnect":
        found.disconnect(body["place"])
    elif body.get("action") == "reorder":
        found.reorder_places(body.get("order"))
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
        "approvals": {life.identity.id: [] for life in lives},
        "life": [found.identity.id, found.alive, found.state(), found.problem, busy := found.busy,
                 [chat for chat in busy if found.world_chat.stopping(chat)], len(found.entering()), sorted(found.places)],
        "commons": _stamp(space.meta_path, space.files_meta_path, *sorted(space.rooms_dir.glob("*.jsonl")))
        + ":" + ",".join(sorted(f"{row['id']}={int(bool(row.get('online')))}" for row in list(space._members.values()))),
        "moments": _stamp(_moments_store(server).store_path),
        "out_of_quota": sorted(life.identity.id for life in lives if not life.world_model.remaining().left),
    }
    token = hashlib.sha256(json.dumps(now, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return {"token": token, **now}


def pulse(server, body):
    """GET {identity, seen}: what changed, in one request for every open page of a frontend. The
    answer waits until something differs from `seen` (the `token` of the last answer), at most
    PULSE_HOLD_SEC, and names each part with its own stamp, so a frontend reads again only the
    parts whose stamp moved: `chats` per identity, `approvals` (the waiting requests themselves),
    `life` of this identity, `commons`, `moments`, and whose model is `out_of_quota`."""
    found = _life(server, body)
    seen = str(_one(body.get("seen")) or "")
    deadline = time.monotonic() + PULSE_HOLD_SEC
    while True:
        version = found.chats.version
        now = _pulse(server, found)
        if now["token"] != seen or not found.alive or time.monotonic() >= deadline:
            return now
        found.chats.wait_change(version, timeout=PULSE_STEP_SEC)


def approvals(server, body):
    """GET: the requests that wait for the owner. Nothing the agent does waits for one."""
    if body.get("id") is not None or body.get("code") is not None:
        raise Problem("nothing waits for approval", "refresh the page", code="no_approval")
    return {"pending": []}


def notifications(server, body):
    """GET: the system notifications; there are none of the agents."""
    return {"notifications": []}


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


def summary(server, body):
    """The summary of the stretch since the last one."""
    return _life(server, body).activity.summary()


def setting_name(body) -> tuple:
    """(section, key) of the setting a request names. A setting has one name everywhere,
    section.key (agent.proactive; spaces.<place>.proactive for a place): given whole as
    `key`, or as `section` and `key`."""
    key, section = str(_one(body.get("key")) or ""), _one(body.get("section"))
    if section:
        key = key.removeprefix(f"{section}.")   # the section given twice is the same setting
    else:
        section, _, key = key.partition(".")
    if not section or not key:
        raise Problem("name the setting as section.key", "for example agent.proactive", code="no_setting")
    section_text = str(section)
    if section_text == "ghost":
        section_text = "agent"
    return section_text, key


def settings(server, body):
    """GET: what holds for this identity of every setting an identity may have its own value
    of. POST {key: "section.key", value}: its own value (null: the global one again);
    spaces.<place>.proactive is a place's. Both answer:

        values   {"section.key": value}: what holds for it (its own, else the global one)
        own      {"section.key": value}: the ones it has a value of its own for
        schema   {"section.key": the setting as a frontend draws it (settings.describe)}
        spaces   {place: off | learn | do}
        agent, learning   the same values by section, as before"""
    from harness.sdk import describe_setting, settings_schema
    from harness_agent.places import places as places_module

    is_write = bool(_one(body.get("key")))
    if not is_write:
        peek = _identity(body, allow_retired=True)
        if (peek.directory / state.RETIRED).exists():
            values = peek.effective()
            learning_sec = peek.settings_section("learning")
            mode = values.get("learning.mode") or learning_sec.get("mode") or "off"
            schema = {f"{section}.{key}": describe_setting(section, key, spec) for section, keys in settings_schema.items()
                      for key, spec in keys.items() if spec.scope == "identity"}
            return {"identity": peek.id, "values": values, "own": peek.own(), "schema": schema,
                    "agent": peek.settings(), "learning": {"mode": mode, **learning_sec},
                    "spaces": {row["id"]: places_module.proactive(peek, row) for row in places_module.load(peek)}}
    found = _life(server, body)
    identity = found.identity
    if is_write:
        section, key = setting_name(body)
        value = body.get("value")
        if section == "spaces":
            place = key.removesuffix(".proactive")
            known_places = {row["id"] for row in places_module.load(identity)} | set(found.places.keys())
            if place not in known_places:
                raise Problem(f"no place {place!r} is connected to {identity.id}", "its places are listed by "
                              "the-harness agent about", code="no_place")
            if value not in (None, *places_module.PROACTIVE):
                raise Problem(f"spaces.{place}.proactive is one of {', '.join(places_module.PROACTIVE)}",
                              f"not {value!r}", code="setting_value")
            if place == "commons" and hasattr(found, "sync_commons_proactive"):
                found.sync_commons_proactive(value)
            else:
                spaces = identity.settings_section("spaces")
                spaces.setdefault(place, {})
                if value is None:
                    spaces[place].pop("proactive", None)
                else:
                    spaces[place]["proactive"] = value
                identity.set_section("spaces", {name: row for name, row in spaces.items() if row})
                live_place = found.places.get(place)
                if live_place is not None and isinstance(getattr(live_place, "row", None), dict):
                    if value is None:
                        live_place.row.pop("proactive", None)
                    else:
                        live_place.row["proactive"] = value
        elif section == "access":
            from harness.sdk import access as access_mod, connectors as connectors_mod, data as harness_data

            data_dir = getattr(getattr(server, "app", None), "directory", None) or harness_data()
            with _access_policy_lock(identity):
                cur = identity.access_policy()
                try:
                    if key == "mode":
                        known_mcp = [r["name"] for r in connectors_mod.mcp_servers(data_dir) if r.get("name")]
                        app_obj = getattr(server, "app", None)
                        known_skills = [
                            r["name"]
                            for r in ((app_obj.skills().get("skills") or ()) if app_obj is not None and hasattr(app_obj, "skills") else ())
                            if r.get("name") and not r.get("locked")
                        ]
                        nxt = access_mod.set_mode(cur, str(value or "all"), known_mcp=known_mcp, known_skills=known_skills)
                    elif key.startswith("capability."):
                        cap = key.removeprefix("capability.")
                        nxt = access_mod.set_capability(cur, cap, _require_access_bool(value, "value"))
                    elif key.startswith("mcp."):
                        sname = key.removeprefix("mcp.")
                        nxt = access_mod.set_item_access(cur, "mcp", sname, _require_access_bool(value, "value"))
                    elif key.startswith("skill."):
                        sname = key.removeprefix("skill.")
                        nxt = access_mod.set_item_access(cur, "skills", sname, _require_access_bool(value, "value"))
                    else:
                        raise ValueError(f"no access setting {section}.{key}")
                except ValueError as error:
                    raise Problem(str(error), "use access.mode, access.capability.<name>, access.mcp.<name>, or access.skill.<name>",
                                  code="setting_value") from None
                identity.set_access_policy(nxt)
        else:
            from harness.sdk import check_setting, data as harness_data, model_list

            move_ws = (section, key) == ("agent", "workspace_path") and (body.get("move") is True or _flag(body.get("move")))
            try:
                if (section, key) == ("agent", "reasoning_effort") and value not in (None, "", "default"):
                    checked_eff = check_setting("agent", "reasoning_effort", value)
                    eff_entry = model_list.resolve_entry(harness_data(), identity.model_entry())
                    if eff_entry is not None:
                        efforts = list(eff_entry.get("efforts") or ())
                        if not efforts:
                            raise ValueError(
                                f"{eff_entry.get('name') or eff_entry.get('model') or 'this model'} "
                                "does not support reasoning effort levels"
                            )
                        if checked_eff not in efforts:
                            raise ValueError(
                                f"{eff_entry.get('name') or eff_entry.get('model') or 'this model'} "
                                f"has no effort {checked_eff!r}; its efforts are {', '.join(efforts)}"
                            )
                elif (section, key) == ("agent", "model_options") and value is not None:
                    checked_opts = check_setting("agent", "model_options", value)
                    if checked_opts:
                        eff_entry = model_list.resolve_entry(harness_data(), identity.model_entry())
                        if eff_entry is not None:
                            value = model_list.validate_model_options(eff_entry, checked_opts)
                if move_ws:
                    if found.executing():
                        raise Problem(
                            "the agent is executing",
                            "stop it, or wait until it is over, before moving the personal space folder",
                            code="workspace_busy",
                        )
                    try:
                        identity.move_workspace(value)
                    except (ValueError, OSError) as error:
                        raise Problem(
                            str(error),
                            "choose an empty or unused target folder",
                            code="workspace_move_failed",
                        ) from None
                else:
                    identity.set_setting(key, value, section)
                    if (section, key) == ("agent", "workspace_path"):
                        identity.workspace_dir(create=True)
                if (section, key) == ("agent", "model"):
                    new_model = identity.model_entry()
                    new_entry = model_list.resolve_entry(harness_data(), new_model)
                    if new_entry is not None:
                        own_map = identity.own()
                        if "agent.reasoning_effort" in own_map:
                            cur_eff = identity.model_effort()
                            new_efforts = list(new_entry.get("efforts") or ())
                            if cur_eff and (not new_efforts or (cur_eff != "default" and cur_eff not in new_efforts)):
                                identity.set_setting("reasoning_effort", None, "agent")
                        if "agent.model_options" in own_map:
                            cur_opts = identity.model_options()
                            pruned_opts = model_list.filter_model_options(new_entry, cur_opts)
                            if pruned_opts != cur_opts:
                                identity.set_setting("model_options", pruned_opts or None, "agent")
                if section == "agent" and key in ("model", "reasoning_effort", "model_options"):
                    found.model_changed()
            except ValueError as error:
                spec = (settings_schema.get(section) or {}).get(key)
                raise Problem(str(error), "" if spec is None else
                              ("it is set for the whole computer (Settings, or the-harness config set without --identity)"
                               if spec.scope != "identity" else "give a value of its kind, or null for the global one"),
                              code="no_setting" if spec is None else "global_setting" if spec.scope != "identity"
                              else "setting_value") from None
    values = identity.effective()
    from harness_agent.memory.learning import library_of

    values["learning.mode"] = mode = library_of(identity).mode()
    schema = {f"{section}.{key}": describe_setting(section, key, spec) for section, keys in settings_schema.items()
              for key, spec in keys.items() if spec.scope == "identity"}
    spaces_map = {row["id"]: places_module.proactive(identity, row) for row in places_module.load(identity)}
    for pid, pobj in found.places.items():
        if pid not in spaces_map and isinstance(getattr(pobj, "row", None), dict):
            spaces_map[pid] = places_module.proactive(identity, pobj.row)
    return {"identity": identity.id, "values": values, "own": identity.own(), "schema": schema,
            "agent": identity.settings(), "learning": {"mode": mode,
                                                        **identity.settings_section("learning")},
            "spaces": spaces_map}


def optimize(server, body):
    """GET {identity?, lang?}: deterministic Ghost Bot optimization recommendations (SSOT
    shared by Desktop GUI and Terminal TUI)."""
    from harness_agent.identity import optimize as optimize_mod

    lang = _one(body.get("lang"))
    data_dir = getattr(getattr(server, "app", None), "directory", None)
    peek = _identity(body, allow_retired=True)
    if (peek.directory / state.RETIRED).exists():
        return optimize_mod.evaluate_retired(peek, lang=lang, data_dir=data_dir)
    found = _life(server, body)
    return optimize_mod.evaluate_life(found, lang=lang, data_dir=data_dir)


def learned(server, body):
    """GET: its skills (evidence, uses, where each came from), its memory and the shared
    libraries; POST {action: undo | approve | restore | install | review, name | path}."""
    from harness_agent.memory.learning import library_of

    found = _life(server, body)
    action, library = _one(body.get("action")), library_of(found.identity)
    result = None
    if action == "undo":
        result = library.undo(body["name"])
    elif action == "approve":
        result = library.approve(body["name"])
    elif action == "restore":
        result = library.restore(body["name"])
    elif action == "install":
        result = library.install(body["path"])
    elif action == "diff":
        result = library.diff(body["name"])
    elif action == "delete":
        result = library.delete(body["name"])
    elif action == "forget":
        identity = found.identity
        identity.remember(body["name"], None, source="owner", expected=identity.memory()["revision"])
    elif action:
        raise Problem(f"no action {action!r} for what it learned", "the actions are undo, approve, restore, install, "
                      "diff, delete and forget", code="no_action")
    from harness.sdk import learning_libraries as libraries

    try:
        shared = [{"name": row.get("name"), "path": str(row.get("directory")), "read_only": True} for row in libraries()]
    except Exception:
        shared = []
    skills = library.skills()
    for row in skills:
        # Where it came from: gone once that chat's record was dropped for its age (or the chat removed).
        source = row.get("source") or {}
        if source.get("chat") and source.get("time"):
            source["expired"] = found.chats.expired(source["chat"], source["time"])
    return {"skills": skills, "memory": found.identity.memory()["entries"],
            "mode": library.mode(), "shared_libraries": shared, **({"result": result} if result else {})}


def take(server, body):
    """POST {action: share | card | backup | restore | adopt | retire | unretire, ...}: taking
    it along, as harness agent share / adopt / backup / restore / retire / unretire do (a
    frontend shows share's preview first: preview true). restore takes the backup's file as the
    page read it ({name, data: its content in base64, passphrase, replace}), as harness agent
    restore FILE takes the file."""
    from harness_agent.identity import take as taking

    action = _one(body.get("action"))
    if action == "adopt":
        return taking.adopt(body["source"], id=body.get("id"), log=lambda *a, **k: None)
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
            return taking.preview_of(identity.id, taking.collect(identity, with_memory=bool(body.get("with_memory"))))
        return taking.share(identity, body["to"], with_memory=bool(body.get("with_memory")), confirm=lambda *_: True)
    if action == "card":
        return taking.share_card(identity, body["path"], confirm=lambda *_: True)
    if action == "backup":
        return taking.backup(identity, body["path"], body["passphrase"], with_keys=bool(body.get("with_keys")))
    raise Problem(f"no action {action!r} for taking an identity along", "the actions are share, card, backup, "
                  "restore, adopt, retire and unretire", code="no_action")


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
    except (ValueError, AttributeError) as error:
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


def commands(server, body):
    """GET {identity, chat}: the slash commands of the conversation. The Agent has none: what is said to it is a message."""
    return {"chat": _one(body.get("chat")) or MAIN, "commands": []}


def _commons_space(server):
    service = (getattr(server, "background", None) or {}).get("agent")
    if service is not None and hasattr(service, "get_commons"):
        return service.get_commons()
    from harness_agent.places.commons import CommonsSpace
    return CommonsSpace(state.agents_root().parent / "commons")


def commons(server, body):
    """GET {room?, limit?, after?, identity?, path?}: list rooms, members/presence, shared files,
    active identity Commons policy, and selected room messages (or read one shared file when `path` is set).
    POST {action|op: send | react | create_room | room_info | add_room_member | remove_room_member |
    set_room_workspace | rename_room | delete_room | delete_message | read_file | write_file |
    delete_file | set_policy, ...}: owner/participant actions in the shared local multi-agent Commons."""
    from harness_agent.places.commons import CommonsAccessError

    space = _commons_space(server)
    action = str(_one(body.get("action") if body.get("action") is not None else body.get("op")) or "").strip().lower()
    raw_room = str(_one(body.get("room")) or "").strip()
    room = raw_room or "lounge"
    actor_id = str(_one(body.get("actor_id")) or "owner").strip() or "owner"
    life_obj = None
    try:
        life_obj = _life(server, body)
    except (Problem, state.IdentityError, ValueError, KeyError, OSError, AttributeError):
        life_obj = None
    policy = life_obj.commons_policy() if life_obj is not None and hasattr(life_obj, "commons_policy") else "do"

    if not action:
        file_path = str(_one(body.get("path")) or "").strip()
        if file_path:
            try:
                return {"file": space.read_file(file_path), "files_dir": str(space.files_dir)}
            except ValueError as err:
                raise Problem(str(err), "pick an existing file in the Commons shared directory", code="no_file") from None
        rooms = space.list_rooms(actor_id=actor_id)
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
            raise Problem(str(err), "join the room or ask its creator/owner for access", code="forbidden") from None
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
            "policy": policy,
            "capabilities": {"room_membership": True, "room_workspace": True},
        }
    if action == "create_room":
        try:
            info = space.create_room(
                raw_room or str(body.get("title") or "room"),
                str(body.get("title") or ""),
                creator_id=actor_id,
                actor_id=actor_id,
                members=body.get("members"),
                workspace=body.get("workspace"),
            )
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator or owner may reconfigure this room", code="forbidden") from None
        except (ValueError, TypeError) as err:
            raise Problem(str(err), "check room name, members list, and workspace identifier", code="bad_room") from None
        return {
            "ok": True,
            "room": info,
            "membership_mode": info["membership_mode"],
            "members": info["members"],
            "workspace": info["workspace"],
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
            raise Problem(str(err), "only the room creator or owner may manage room members", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing room and valid member_id", code="bad_room") from None
        return {**res, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "remove_room_member":
        if not raw_room:
            raise Problem("room is required", "specify the room id", code="bad_room")
        try:
            res = space.remove_room_member(raw_room, str(body.get("member_id") or ""), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator or owner may manage room members", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing explicit room and removable member_id", code="bad_room") from None
        return {**res, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "set_room_workspace":
        if not raw_room:
            raise Problem("room is required", "specify the room id", code="bad_room")
        try:
            res = space.set_room_workspace(raw_room, body.get("workspace"), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator or owner may set the room workspace", code="forbidden") from None
        except (ValueError, TypeError) as err:
            raise Problem(str(err), "provide an existing room and valid workspace identifier", code="bad_room") from None
        return {**res, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "rename_room":
        if not raw_room:
            raise Problem("room is required", "specify the room id to rename", code="bad_room")
        try:
            info = space.rename_room(raw_room, str(body.get("title") or ""), actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator or owner may rename this room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "provide an existing room and a non-empty title", code="bad_room") from None
        return {"ok": True, "room": info, "rooms": space.list_rooms(actor_id=actor_id)}
    if action == "delete_room":
        if not raw_room:
            raise Problem("room is required", "specify a non-default room id to delete", code="bad_room")
        try:
            res = space.delete_room(raw_room, actor_id=actor_id)
        except CommonsAccessError as err:
            raise Problem(str(err), "only the room creator or owner may delete this room", code="forbidden") from None
        except ValueError as err:
            raise Problem(str(err), "pick an existing non-default room to delete", code="bad_room") from None
        return {"ok": True, **res}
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
        owner_name = str(body.get("owner_name") or ("Owner" if actor_id == "owner" else actor_id)).strip()[:80] or "Owner"
        uris, _source_ref, has_art = _collect_shared_uris(body)
        try:
            msg = space.post_message(
                room,
                text,
                sender_id=actor_id,
                sender_name=owner_name,
                from_owner=(actor_id == "owner"),
                reply_to=body.get("reply_to"),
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

        owner_name = str(body.get("owner_name") or ("Owner" if actor_id == "owner" else actor_id)).strip()[:80] or "Owner"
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
                from_owner=(actor_id == "owner"),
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
                sender_id="owner",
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
                sender_id="owner",
                sender_name=owner_name,
                from_owner=True,
            )
        except ValueError as err:
            raise Problem(str(err), "pick an existing file to delete", code="no_file") from None
        return {"ok": True, **res, "files": space.list_files()}
    if action == "set_policy":
        found = _life(server, body)
        try:
            pol = found.set_commons_policy(str(body.get("policy") or ""))
        except ValueError as err:
            raise Problem(str(err), "use one of: do, ask, off", code="bad_policy") from None
        return {"ok": True, "policy": pol, "identity": found.identity.id}
    raise Problem(
        f"unknown commons action {action!r}",
        "use send, react, create_room, rename_room, delete_room, delete_message, read_file, write_file, delete_file, or set_policy",
        code="no_action",
    )


def showcase(server, body):
    """GET {identity, id?}: the last works in the showcase of the agent's world, or one with what it consists of and the comments on it.
    An `id` is the path of the work; the last step of it will do. Nothing is executed for it.
    POST {identity, action: publish | comment | remove, ...}: the person at the frontend publishes a work {title, content | path, name, summary,
    tags; id: of one they published, which it takes the place of}, comments on one {id, text}, or removes one they published {id}.
    It is in the showcase of every agent here."""
    from harness_agent.places.showcase import work_of
    from harness_agent.runtime.world_exchange import USER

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
            if (id := mine.shared_id(path)) is None:
                raise ValueError(f"{path} is not published")
        if action == "publish":
            id = shared.publish(USER, work_of(body, found.identity.workspace_dir()), id)
        elif action == "comment":
            shared.comment(USER, id, body.get("text"))
        else:
            shared.remove(USER, id)
    except (ValueError, OSError) as err:
        raise Problem(str(err), "the showcase is as it was", code="bad_showcase") from None
    shared.deliver(found)  # the others are told meanwhile
    if action == "remove":
        return {"ok": True, "removed": path}
    if (path := mine.path(id)) is None:
        raise Problem("it is published, and the world of this agent did not take it yet", "look again in a moment", code="showcase_late")
    return {"ok": True, "item": mine.item(path)}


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
    from harness_agent.runtime.world_exchange import USER

    agent = _identity(body).id
    occurred = _service(server).exchange.event(USER, agent, body.get("component"), body.get("kind"), content=body.get("content"),
                                               object=body.get("object"), id=body.get("id"))
    return {"identity": agent, "entered": occurred.entered, "reason": occurred.reason}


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
        from harness_agent.world import WorldError

        does = found.feeds.by_events(_event(server, found, "browser"))
        try:
            if action == "subscribe":
                res = found.feeds.subscribe(does, body.get("url"), title=body.get("title"), interval_seconds=body.get("interval_seconds"),
                                            seed_existing=bool(body.get("seed_existing", True)))
            elif action == "unsubscribe":
                res = found.feeds.unsubscribe(does, body.get("id") or body.get("url"))
            else:
                res = {"new_items": (new := found.feeds.look_now(feed_id)), "count": len(new)}
        except (ValueError, WorldError) as err:
            raise Problem(str(err), "check the feed URL or ID", code="bad_feed") from None
        return {"ok": True, "scope": scope, **res}
    raise Problem(f"unknown feeds action {action!r}", "use subscribe, unsubscribe, or poll", code="no_action")


def _all_global_skills(server, data_dir):
    from pathlib import Path

    app_obj = getattr(server, "app", None)
    if app_obj is not None and hasattr(app_obj, "skills"):
        got = app_obj.skills() or {}
        return list(got.get("skills") or ()), list(got.get("shared_libraries") or ())
    from harness.sdk import Settings, learning_libraries
    from harness_agent.memory.learning import parse_skill_md
    from harness_agent.memory.sources import global_skills_root

    off = set((Settings(Path(data_dir)).get().get("skills") or {}).get("off") or ())
    rows = []
    g_root = global_skills_root(Path(data_dir))
    if g_root.is_dir():
        for folder in sorted(g_root.iterdir(), key=lambda p: p.name.lower()):
            if not folder.is_dir() or folder.is_symlink() or folder.name.startswith(".") or not (folder / "SKILL.md").is_file():
                continue
            origin = state.read(folder / "origin.json", {}, recover=True)
            try:
                parsed = parse_skill_md((folder / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
                summary = parsed.get("description") or folder.name
            except Exception:
                summary = folder.name
            rows.append({
                "name": folder.name,
                "format": "agent",
                "source": "global",
                "summary": summary,
                "code": (folder / "program.py").is_file(),
                "waiting": (folder / "program.proposed.py").is_file(),
                "path": str(folder),
                "on": folder.name not in off,
                **({"origin": origin} if isinstance(origin, dict) and origin else {}),
            })
    try:
        shared = [{"name": r.get("name"), "path": str(r.get("directory")), "read_only": True} for r in learning_libraries()]
    except Exception:
        shared = []
    return rows, shared


def _capabilities_status(server, data_dir) -> dict:
    from pathlib import Path
    from harness.sdk import Settings, access as access_mod

    values = Settings(Path(data_dir)).get()
    search_provider = str((values.get("search") or {}).get("provider") or "auto").strip().lower()
    agent_depth = int((values.get("limits") or {}).get("agent_depth") or 0)
    app_obj = getattr(server, "app", None)
    installed_pkgs = set()
    if app_obj is not None and hasattr(app_obj, "packages"):
        try:
            installed_pkgs = {row["name"] for row in app_obj.packages.installed() if row.get("enabled", True)}
        except Exception:
            installed_pkgs = set()
    has_browser = (
        bool(app_obj._has_browser_provider())
        if (app_obj is not None and hasattr(app_obj, "_has_browser_provider"))
        else ("browser" in installed_pkgs or not installed_pkgs)
    )
    has_desktop = (
        any(access_mod.is_desktop_kind(e.get("value")) for e in (app_obj.workspaces.environments() or ()))
        if (app_obj is not None and hasattr(app_obj, "workspaces"))
        else ("computer" in installed_pkgs or not installed_pkgs)
    )
    return {
        "web_search": {"global_on": search_provider != "off", "provider": search_provider},
        "browser": {"global_on": has_browser},
        "desktop": {"global_on": has_desktop},
        "subagents": {"global_on": agent_depth > 0, "depth": agent_depth},
    }


def _require_access_bool(raw, field: str = "allowed") -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"{field} must be a boolean")
    return raw


def _access_policy_lock(ident):
    return state.access_policy_lock(ident)


def access(server, body):
    """GET/POST /api/agent/access: per-bot access policy, global skills catalog & promotion."""
    from pathlib import Path
    from harness.sdk import access as access_mod, connectors as connectors_mod, data as harness_data
    from harness_agent.memory import sources as sources_mod

    app_dir = getattr(getattr(server, "app", None), "directory", None)
    data_dir = Path(app_dir) if app_dir else Path(harness_data())
    ag_root = state.agents_root()

    action = str(_one(body.get("action")) or "").strip().lower()
    raw_id = _one(body.get("identity"))
    all_learned = str(_one(body.get("all_learned")) or "").strip().lower() in ("1", "true", "yes")

    def _load_identity(ident_id: str):
        return Identity(ident_id, root=ag_root, create=False)

    mcp_rows = connectors_mod.mcp_servers(data_dir)
    global_skills, shared_libs = _all_global_skills(server, data_dir)
    known_mcp = [r["name"] for r in mcp_rows if r.get("name")]
    known_skills = [r["name"] for r in global_skills if r.get("name") and not r.get("locked")]

    result = None
    if action:
        try:
            if action == "set_mode":
                if not raw_id:
                    raise ValueError("identity is required")
                ident = _load_identity(raw_id)
                with _access_policy_lock(ident):
                    nxt = access_mod.set_mode(
                        ident.access_policy(),
                        str(body.get("mode") or "all"),
                        known_mcp=known_mcp,
                        known_skills=known_skills,
                    )
                    ident.set_access_policy(nxt)
                result = {"identity": ident.id, "access": nxt}
            elif action == "set_item":
                if not raw_id:
                    raise ValueError("identity is required")
                ident = _load_identity(raw_id)
                domain = str(body.get("domain") or "").strip().lower()
                name = str(body.get("name") or "").strip()
                allowed = _require_access_bool(body.get("allowed"), "allowed")
                with _access_policy_lock(ident):
                    nxt = access_mod.set_item_access(ident.access_policy(), domain, name, allowed)
                    ident.set_access_policy(nxt)
                result = {"identity": ident.id, "access": nxt}
            elif action == "set_item_bots":
                domain = str(body.get("domain") or "").strip().lower()
                name = str(body.get("name") or "").strip()
                bots_raw = body.get("bots")
                if not isinstance(bots_raw, list):
                    raise ValueError("bots must be a list of identity ids")
                wanted = {str(b).strip() for b in bots_raw if str(b).strip()}
                updated_ids = []
                for bid in state.identities(ag_root):
                    ident = _load_identity(bid)
                    if (ident.directory / state.RETIRED).exists():
                        continue
                    with _access_policy_lock(ident):
                        nxt = access_mod.set_item_access(ident.access_policy(), domain, name, bid in wanted)
                        ident.set_access_policy(nxt)
                    updated_ids.append(bid)
                result = {"domain": domain, "name": name, "bots": sorted(wanted), "updated": updated_ids}
            elif action == "set_capability":
                if not raw_id:
                    raise ValueError("identity is required")
                ident = _load_identity(raw_id)
                cap = str(body.get("capability") or "").strip().lower()
                allowed = _require_access_bool(body.get("allowed"), "allowed")
                with _access_policy_lock(ident):
                    nxt = access_mod.set_capability(ident.access_policy(), cap, allowed)
                    ident.set_access_policy(nxt)
                result = {"identity": ident.id, "access": nxt}
            elif action == "promote_skill":
                if not raw_id:
                    raise ValueError("identity is required")
                ident = _load_identity(raw_id)
                result = sources_mod.promote_learned_skill(ident, str(body.get("name") or ""), data_dir=data_dir)
                global_skills, shared_libs = _all_global_skills(server, data_dir)
            else:
                raise Problem(
                    f"no action {action!r} for access",
                    "the actions are set_mode, set_item, set_item_bots, set_capability and promote_skill",
                    code="no_action",
                )
        except Problem:
            raise
        except ValueError as error:
            raise Problem(str(error), "check identity, domain, item name, and mode", code="bad_access") from None

    current_id = None
    try:
        current_id = state.current(ag_root)
    except Exception:
        current_id = None
    all_ids = state.identities(ag_root)
    identities_rows = []
    target_ident = None
    all_learned_skills = []

    def _learned_for(ident_obj):
        from harness_agent.memory.learning import library_of

        return library_of(ident_obj).skills()

    for bid in all_ids:
        ident = _load_identity(bid)
        is_retired = (ident.directory / state.RETIRED).exists()
        pol = ident.access_policy()
        identities_rows.append({
            "id": ident.id,
            "name": ident.name,
            "moved": is_retired,
            "current": ident.id == current_id,
            **ident.avatar_info(),
            "access": pol,
        })
        if all_learned and not is_retired:
            for srow in _learned_for(ident):
                all_learned_skills.append({
                    **srow,
                    "identity": ident.id,
                    "identity_name": ident.name,
                })
        if raw_id and ident.id == raw_id:
            target_ident = ident

    if target_ident is None and raw_id:
        raise Problem(f"no identity {raw_id!r}", "choose an existing Ghost Bot", code="no_identity")
    if target_ident is None and identities_rows:
        chosen_row = next((r for r in identities_rows if r.get("current") and not r.get("moved")), identities_rows[0])
        target_ident = _load_identity(chosen_row["id"])

    target_access = target_ident.access_policy() if target_ident is not None else access_mod.normalize_access(None)
    learned_skills = _learned_for(target_ident) if target_ident is not None else []
    caps = _capabilities_status(server, data_dir)

    return {
        "identity": target_ident.id if target_ident is not None else None,
        "access": target_access,
        "catalog": access_mod.describe_catalog(),
        "identities": identities_rows,
        "mcp_servers": mcp_rows,
        "global_skills": global_skills,
        "shared_libraries": shared_libs,
        "learned_skills": learned_skills,
        **({"all_learned_skills": all_learned_skills} if all_learned else {}),
        "capabilities": caps,
        **({"result": result} if result is not None else {}),
    }


def _moments_store(server):
    from harness_agent.places.moments import MomentsStore

    given = getattr(server, "_w2a_moments_store", None)
    if isinstance(given, MomentsStore):
        return given
    exchange = getattr((getattr(server, "background", None) or {}).get("agent"), "exchange", None)
    return MomentsStore() if exchange is None else exchange.moments.store()


def moments(server, body):
    """GET {viewer?, identity?, before?, limit?}: shared bidirectional Moments timeline.
    POST {op: publish | like | comment | delete | delete_comment | mark_read, actor_id?, ...}: Moments actions."""
    store = _moments_store(server)
    req = dict(body or {})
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
    by their title, and `events` of the calendars."""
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


def _owner_is_member_of_room(space, slug: str) -> bool:
    from harness_agent.places.commons import CommonsAccessError

    try:
        info = space.room_info(slug, actor_id="owner")
    except (CommonsAccessError, ValueError, KeyError):
        return False
    return info.get("membership_mode") != "explicit" or "owner" in (info.get("members") or ())


def _owner_may_see_message(server, message_id: str, chat_hint: str | None = None) -> bool:
    """False for a message of a room the owner is not a member of."""
    try:
        space = _commons_space(server)
    except (OSError, ValueError, KeyError, RuntimeError, AttributeError):
        return True

    if chat_hint and chat_hint.startswith("room:") and not _owner_is_member_of_room(space, chat_hint.split(":", 1)[1]):
        return False
    try:
        with space._lock:
            room_slugs = list(space._rooms.keys())
    except (AttributeError, TypeError, RuntimeError):
        return True
    for slug in room_slugs:
        if space.get_message(message_id, room=slug) is not None:
            return _owner_is_member_of_room(space, slug)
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


api = {"dialogue": dialogue, "learned": learned, "access": access, "take": take, "calendar": calendar, "summary": summary, "settings": settings,
       "optimize": optimize, "approvals": approvals, "notifications": notifications, "life": life, "chats": chats, "chat": chat, "stream": stream,
       "say": say, "steer": say, "queue": queue, "stop": stop, "opened": opened, "attach": attach, "commands": commands, "commons": commons,
       "pulse": pulse, "find": find, "moments": moments, "moment_media": moment_media, "artifact_preview": artifact_preview,
       "showcase": showcase, "tasks": tasks, "feeds": feeds, "world": world, "exchange": exchange, "pause": pause, "resume": resume,
       "places": places, "memory": memory, "identities": identities, "identity": identity_change, "presets": presets, "avatar": avatar,
       "usage": usage, "recover": recover}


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


# The channels (harness channels, /channels, Settings › Connectors) and harness library's
# skills, tree and memory (the core's harness library calls library_command).
from harness_agent.places.channels import channels as _channels  # noqa: E402
from harness_agent.frontends import library_main as library_command  # noqa: E402
from harness_agent.memory.sources import skill_sources as _skill_sources  # noqa: E402

api["channels"] = _channels
api["skill_sources"] = _skill_sources
