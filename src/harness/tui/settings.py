"""/config (/settings), /permissions and /agent in the terminal.

Consumes the canonical settings catalog from `harness.settings` (SSOT shared with the desktop
app): same Global vs Identity scope split, same page ordering, same labels,
real model picker for model-typed settings, full rules editor, and in-view identity switching."""

import asyncio
import shutil
from types import SimpleNamespace

from .. import model_list, spending
from ..agent_text import conversation_name
from ..core import format as formats
from ..settings import CATALOG_PAGES, page_of as _catalog_page_of, resolve_page as _catalog_resolve_page
from ..texts import t
from ..words import lang_of, speak, spoken, word
from . import views

# Keep ORDER/PAGES/KEYS aliases for backward compatibility with callers and tests,
# derived directly from the backend SSOT catalog.
ORDER = tuple(page["id"] for page in CATALOG_PAGES)
PAGE_BY_ID = {page["id"]: page for page in CATALOG_PAGES}
LEGACY_PAGE_ALIASES = {
    "general": "general",
    "model": "model",
    "models": "model",
    "models & providers": "model",
    "models & agents": "model",
    "permissions and limits": "safety",
    "permissions": "safety",
    "safety": "safety",
    "safety & defaults": "safety",
    "computer": "safety",
    "rules": "rules",
    "instructions": "rules",
    "skills": "skills",
    "mcp": "mcp",
    "mcp & connectors": "mcp",
    "connectors": "mcp",
    "packages": "packages",
    "integrations": "mcp",
    "about": "about",
    "data & about": "about",
    "personalization": "profile",
    "profile": "profile",
    "profile & persona": "profile",
    "data": "profile",
    "budget": "budget",
    "budget & autonomy": "budget",
    "usage": "usage",
    "channels": "channels",
    "channels & sources": "channels",
}
# Browser-only chrome settings irrelevant to the terminal.
LEFT_OUT = ("general.theme", "general.open_browser")


def tr(words, fallback: str = "") -> str:
    """A label declared as {zh, en}, in the language that is spoken."""
    if isinstance(words, dict):
        words = words.get(spoken()) or words.get("en") or words.get("zh")
    return str(words or fallback)


def resolve_page(name: str) -> str:
    raw = str(name or "").strip().lower()
    return _catalog_resolve_page(raw) or LEGACY_PAGE_ALIASES.get(raw, raw)


def sort_identities(rows: list, current_id: str | None = None) -> list:
    """Sort identities identically to the desktop app: current -> recently active -> name."""
    def key(row):
        is_cur = 1 if (row.get("id") == current_id or row.get("current")) else 0
        last = float(row.get("last_active") or 0.0)
        label = str(row.get("name") or row.get("id") or "").lower()
        return (-is_cur, -last, label)

    return sorted(list(rows or ()), key=key)


def identity_model_label(row: dict) -> str:
    """Human-readable model name for an identity row (never a raw SHA-256 entry ID)."""
    name = str(row.get("model_name") or "").strip()
    if name:
        return name
    raw = str(row.get("model") or "").strip()
    if raw and not model_list.is_entry_id(raw):
        return raw
    return t("setting", "global default")


def identity_summary(row: dict) -> str:
    """Whether an identity is paused, and what it spent today when it is paid for in dollars (an ACP agent is not)."""
    paused = word("life", "paused") if row.get("paused") else ""
    if row.get("budget_available") is False or row.get("today_cost_usd") is None:
        return paused
    cost = float(row.get("today_cost_usd") or 0.0)
    cost_str = f"${cost:.4f}" if 0 < cost < 0.01 else f"${cost:.2f}"
    return " · ".join(filter(None, (paused, t("setting", "today", cost_str=cost_str))))


def described() -> dict:
    """{section: {key: description}} from backend SSOT settings.described()."""
    from .. import settings

    return settings.described()


def page_of(name: str, description: dict | None = None) -> str:
    if isinstance(description, dict) and description.get("page"):
        return resolve_page(description["page"])
    section, _, key = str(name or "").partition(".")
    return _catalog_page_of(section, key)


def page_title(page_id: str) -> str:
    page = PAGE_BY_ID.get(page_id)
    if page:
        return tr(page["title"], page_id)
    return page_id


def choice_name(section: str, key: str, value) -> str:
    """What a choice of a setting is called."""
    return tr((described()[section][key].get("labels") or {}).get(value), str(value))


def shown(description: dict, value) -> str:
    """A value in words: localized choice name, on/off, rule count, map summary, or clipped value."""
    kind = description.get("type") or description.get("kind")
    if description.get("widget") == "switches":
        return t("line", "and").join(tr(label, name) for name, label in description["labels"].items() if (value or {}).get(name, True)) or t("setting", "off")
    if kind == "rules":
        return t("setting", "rules", n=len(value or ()))
    if kind == "map":
        if isinstance(value, dict):
            pairs = [f"{k}={v}" for k, v in value.items() if v not in (None, "", "default")]
            if pairs:
                return formats.clip(", ".join(pairs), 50)
        return t("setting", "default")
    if kind == "bool":
        return t("setting", "on") if value else t("setting", "off")
    if kind == "choice":
        if value is None and description.get("widget") == "effort":
            value = "" if description.get("scope") == "identity" else "default"
        return tr((description.get("labels") or {}).get(value), str(value))
    if description.get("widget") == "model" and value in ("", None):
        return t("setting", "follows")
    return formats.clip(str(value).replace("\n", " "), 50) if value not in ("", None) else t("answer", "empty")


def settings_rows(schema: dict, values: dict, own: dict | None = None, pages=None) -> list:
    """Every shown setting in canonical SSOT catalog order (Global pages, then Identity pages),
    with advanced settings grouped at the end of each page."""
    wanted = {resolve_page(p) for p in pages} if pages is not None else None
    out = []
    for section, keys in schema.items():
        for key, description in keys.items():
            name = f"{section}.{key}"
            page_id = page_of(name, description)
            surfaces = description.get("surfaces")
            if name in LEFT_OUT or description.get("shown") is False or (surfaces and "tui" not in surfaces):
                continue
            if wanted is not None and page_id not in wanted:
                continue
            is_identity = description.get("scope") == "identity" and own is not None
            value = own[name] if is_identity and name in own else (values.get(section) or {}).get(key, description.get("default"))
            row = {
                "name": name,
                "section": section,
                "key": key,
                "page_id": page_id,
                "page": page_title(page_id),
                "title": tr(description.get("title"), key),
                "hint": tr(description.get("hint")),
                "placeholder": tr(description.get("placeholder")),
                "description": description,
                "value": value,
                "scope": "identity" if is_identity else "global",
                "widget": description.get("widget") or description.get("type") or description.get("kind"),
                "advanced": bool(description.get("advanced")),
            }
            if row["widget"] != "switches":
                out.append(row)
                continue
            # A map of switches: a row for each that is named; one that is not in the map is on. Saving one saves the map.
            for switch, label in (description.get("labels") or {}).items():
                out.append(row | {"switch": switch, "map": dict(value or {}), "title": f"{row['title']} › {tr(label, switch)}", "widget": "toggle",
                                  "value": bool((value or {}).get(switch, True)), "description": description | {"type": "bool", "widget": "toggle"}})
    rank = {page_id: index for index, page_id in enumerate(ORDER)}
    return sorted(out, key=lambda row: (rank.get(row["page_id"], len(ORDER)), row["page_id"], row["advanced"], row["name"]))


def _is_unresolved_default(entry: dict) -> bool:
    provider = str(entry.get("provider") or "")
    if not provider.startswith("acp:"):
        return False
    model = str(entry.get("model") or "")
    if model and model != "default":
        return False
    name = str(entry.get("model_name") or entry.get("name") or "").strip()
    source = str(entry.get("source") or "").strip()
    return not name or name in ("its own default", "Default", "default", source)


def _model_label(entry: dict) -> str:
    if _is_unresolved_default(entry):
        source = str(entry.get("source") or entry.get("provider") or "")
        return f"{t('setting', 'default model')} · {source}" if source else t("setting", "default model")
    name = str(entry.get("model_name") or entry.get("name") or entry.get("model") or entry.get("id") or "")
    source = str(entry.get("source") or entry.get("provider") or "")
    return f"{name} · {source}" if source and source.lower() not in name.lower() else name


def _visible_models(models_list: list, current_value: str = "") -> list:
    """Filter out redundant unresolved `default` entries when a provider has named models."""
    by_provider: dict[str, list] = {}
    for entry in models_list:
        by_provider.setdefault(str(entry.get("provider") or ""), []).append(entry)
    out = []
    for entries in by_provider.values():
        has_named = any(not _is_unresolved_default(m) for m in entries)
        for m in entries:
            if has_named and _is_unresolved_default(m) and str(m.get("id") or "") != current_value:
                continue
            out.append(m)
    return out


async def _pick_model(host, title: str, current_value: str, *, allow_default: bool = True) -> str | None:
    """Interactive model picker using /api/app/models + /api/app/models/catalog (Browse more models),
    falling back to text input offline."""
    models_list = []
    if host is not None:
        try:
            got = await asyncio.to_thread(host.get, "/api/app/models")
            models_list = [m for m in ((got or {}).get("models") or ()) if m.get("enabled") is not False]
        except Exception:
            models_list = []
    if not models_list:
        return await views.ask(title, str(current_value or ""))
    visible = _visible_models(models_list, current_value=str(current_value or ""))
    options: list[tuple[str, str, str]] = []
    labels: list[str] = []
    if allow_default:
        options.append(("id", "", ""))
        labels.append(t("setting", "follows"))
    seen_providers: list[tuple[str, str]] = []
    for entry in visible:
        options.append(("id", str(entry.get("id") or ""), ""))
        labels.append(_model_label(entry))
        prov = str(entry.get("provider") or "")
        src = str(entry.get("source") or prov)
        if prov and all(p != prov for p, _ in seen_providers):
            seen_providers.append((prov, src))
    for prov, src in seen_providers:
        options.append(("more", prov, src))
        labels.append(t("setting", "more models", src=src))
    cur_index = next((i for i, (kind, val, _) in enumerate(options) if kind == "id" and val == current_value), 0)
    while True:
        picked = await views.choose(
            title, labels, current=cur_index, hint=views.hint_of("select", filter=True, back="cancel"),
        )
        if picked is None:
            return None
        kind, val, src = options[picked]
        if kind == "id":
            return val
        if kind == "more" and host is not None:
            try:
                catalog = await asyncio.to_thread(host.get, f"/api/app/models/catalog?provider={val}")
            except Exception as error:  # noqa: BLE001
                await views.failed(t("setting", "no list", src=src), error)
                continue
            rows = (catalog or {}).get("models") or []
            if not rows:
                await views.failed(t("setting", "no models", src=src), "")
                continue
            cat_labels = [str(m.get("name") or m.get("id") or "") + (f" · {m.get('id')}" if m.get("name") and m.get("name") != m.get("id") else "") for m in rows]
            cat_idx = await views.choose(
                t("title", "models", name=src),
                cat_labels,
                hint=views.hint_of("use", filter=True),
            )
            if cat_idx is None:
                continue
            chosen = rows[cat_idx]
            try:
                kept = await asyncio.to_thread(host.post, "/api/app/models", {
                    "action": "use",
                    "provider": val,
                    "model": chosen.get("id"),
                    **({"name": chosen.get("name")} if chosen.get("name") else {}),
                    **({"fast": True} if val.startswith("acp:") else {}),
                })
                entry = (kept or {}).get("entry") or {}
                if entry.get("id"):
                    return str(entry["id"])
            except Exception as error:  # noqa: BLE001
                await views.failed(t("setting", "model not kept"), error)
                continue


async def _resolve_model_entry(host, directory, *, is_identity: bool, own: dict | None) -> dict | None:
    """Resolve the active model entry (with `efforts` and `options`) for either global or identity scope."""
    target_id = str((own or {}).get("agent.model") or "").strip() if is_identity else ""
    if host is not None:
        try:
            got_models = await asyncio.to_thread(host.get, "/api/app/models")
            rows = [m for m in ((got_models or {}).get("models") or ()) if isinstance(m, dict)]
        except Exception:
            rows = []
        if target_id:
            hit = next((m for m in rows if target_id in (m.get("id"), m.get("model"), f"{m.get('provider')}/{m.get('model')}")), None)
            if hit is not None:
                return hit
        try:
            app_info = await asyncio.to_thread(host.get, "/api/app")
            llm = (app_info or {}).get("llm") or {}
        except Exception:
            llm = {}
        if llm.get("id"):
            hit = next((m for m in rows if m.get("id") == llm.get("id")), None)
            if hit is not None:
                return hit
        if llm.get("model"):
            return llm
        if rows:
            return next((m for m in rows if m.get("enabled") is not False), rows[0])
    try:
        return model_list.resolve_entry(directory, target_id or None)
    except Exception:
        return None


async def _pick_effort(host, directory, row: dict, *, own: dict | None, values: dict) -> str | None:
    """Model-aware reasoning effort picker for both `model.reasoning_effort` and `agent.reasoning_effort`."""
    is_identity = row.get("scope") == "identity"
    description = row.get("description") or {}
    labels_map = description.get("labels") or {}
    entry = await _resolve_model_entry(host, directory, is_identity=is_identity, own=own)
    efforts = list((entry or {}).get("efforts") or ())
    if entry is not None and not efforts:
        await views.failed(
            row["title"],
            t("setting", "no efforts"),
        )
        return None
    if entry is not None:
        choices = (["", "default", *efforts] if is_identity else ["default", *efforts])
    else:
        choices = list(description.get("choices") or description.get("bounds") or (["", "default"] if is_identity else ["default"]))
    global_eff = str(((values or {}).get("model") or {}).get("reasoning_effort") or "default").strip() or "default"
    effort_labels = (entry or {}).get("effort_labels") or {}

    def label_for(choice: str) -> str:
        if choice == "" and is_identity:
            eff_g = global_eff if (not efforts or global_eff in efforts) else "default"
            g_label = tr(labels_map.get(eff_g), effort_labels.get(eff_g, eff_g))
            if not str((own or {}).get("agent.model") or "").strip():
                return t("setting", "follows with", g_label=g_label)
            return tr(labels_map.get(""), t("setting", "follows"))
        if choice in labels_map:
            return tr(labels_map.get(choice), choice)
        return str(effort_labels.get(choice) or choice)

    cur = "" if (row.get("value") is None and is_identity) else str(row.get("value") or ("default" if not is_identity else ""))
    cur_idx = choices.index(cur) if cur in choices else 0
    picked_idx = await views.choose(
        row["title"],
        [label_for(ch) for ch in choices],
        text=row.get("hint") or "",
        current=cur_idx,
        hint=views.hint_of("select", back="cancel"),
    )
    return None if picked_idx is None else choices[picked_idx]


async def _edit_model_options(host, directory, row: dict, *, own: dict | None) -> dict | None:
    """Interactive editor for `model.model_options` and `agent.model_options` scoped to the active model."""
    is_identity = row.get("scope") == "identity"
    entry = await _resolve_model_entry(host, directory, is_identity=is_identity, own=own)
    declared = [o for o in ((entry or {}).get("options") or ()) if isinstance(o, dict) and o.get("id")]
    if not declared:
        await views.failed(
            row["title"],
            t("setting", "no options"),
        )
        return None
    working = dict(row.get("value") or {}) if isinstance(row.get("value"), dict) else {}
    initial = dict(working)
    at = 0
    while True:
        lines = []
        for opt in declared:
            oid = str(opt["id"])
            oname = str(opt.get("name") or oid)
            cur = working.get(oid)
            choices = [c for c in (opt.get("options") or ()) if isinstance(c, dict) and c.get("value")]
            if cur:
                hit = next((c for c in choices if c.get("value") == cur), None)
                shown_val = str((hit or {}).get("name") or cur)
            else:
                def_val = opt.get("default")
                hit = next((c for c in choices if c.get("value") == def_val), None) if def_val else None
                shown_val = (
                    t("setting", "default is", name=hit.get('name') or def_val)
                    if hit else t("setting", "default")
                )
            lines.append(f"{formats.fit(oname, 36)}   {shown_val}")
        lines.append(t("setting", "done"))
        idx = await views.choose(
            row["title"],
            lines,
            current=min(at, len(lines) - 1),
            hint=views.hint_of("change", back="done"),
        )
        if idx is None or idx == len(declared):
            return working if working != initial else None
        at = idx
        opt = declared[idx]
        oid = str(opt["id"])
        choices = [c for c in (opt.get("options") or ()) if isinstance(c, dict) and c.get("value")]
        val_keys = [""] + [str(c["value"]) for c in choices]
        val_labels = [t("setting", "default")] + [str(c.get("name") or c["value"]) for c in choices]
        cur_val = str(working.get(oid) or "")
        cur_v_idx = val_keys.index(cur_val) if cur_val in val_keys else 0
        picked = await views.choose(
            str(opt.get("name") or oid),
            val_labels,
            current=cur_v_idx,
            hint=views.hint_of("select"),
        )
        if picked is None:
            continue
        chosen_val = val_keys[picked]
        if not chosen_val:
            working.pop(oid, None)
        else:
            working[oid] = chosen_val


def _rules_spec(section: str, key: str, description: dict):
    """Return a Setting-compatible spec for views._rules, or None when an unknown rules key
    declares no schema fields."""
    from ..settings import SCHEMA

    spec = (SCHEMA.get(section) or {}).get(key)
    if spec is not None:
        return spec
    if not description.get("fields"):
        return None
    return SimpleNamespace(
        bounds=description.get("bounds") or (0, 200),
        fields=description.get("fields") or {},
        example=description.get("example"),
        fields_when=description.get("fields_when") or {},
        kind="rules",
    )


async def config_view(directory, client=None, pages=None, title: str = "", host=None) -> list[str]:
    """Unified TUI /settings: SSOT catalog order, bilingual labels, live search, in-view
    identity switcher, real model picker, and full rules editor."""
    from ..settings import Settings

    resolved_host = host if host is not None else getattr(client, "host", None)
    store, changed, at = Settings(directory), [], 0
    active_identity = getattr(client, "identity", None)
    scope_filter = "all"  # all | global | identity

    while True:
        wide = min(shutil.get_terminal_size().columns - 24, 64)  # of what a row is called: its value is after it
        values, schema, own = None, None, None
        via_host = False
        if resolved_host is not None:
            try:
                remote = await asyncio.to_thread(resolved_host.get, "/api/app/settings")
                if isinstance(remote, dict) and isinstance(remote.get("values"), dict):
                    values = remote["values"]
                    raw_schema = remote.get("schema")
                    schema = {sec: dict(keys) for sec, keys in raw_schema.items()} if isinstance(raw_schema, dict) else described()
                    via_host = True
            except Exception:  # noqa: BLE001
                values = None
        if values is None:
            values, schema = store.get(), described()
        speak(lang_of(values))

        identities = []
        if resolved_host is not None and active_identity:
            try:
                raw_ids = await asyncio.to_thread(resolved_host.get, "/api/agent/identities")
                identities = sort_identities(raw_ids if isinstance(raw_ids, list) else (raw_ids or {}).get("identities") or [], active_identity)
            except Exception:
                identities = []

        if active_identity and resolved_host is not None:
            try:
                answer = await asyncio.to_thread(resolved_host.get, f"/api/agent/settings?identity={active_identity}")
                own = dict(answer.get("values") or {})
                for name, description in (answer.get("schema") or {}).items():
                    section, _, key = name.partition(".")
                    schema.setdefault(section, {})[key] = description
            except Exception:
                own = None
        elif client is not None:
            try:
                answer = await asyncio.to_thread(client.get, "settings")
                own = dict(answer.get("values") or {})
                for name, description in (answer.get("schema") or {}).items():
                    section, _, key = name.partition(".")
                    schema.setdefault(section, {})[key] = description
            except Exception:
                own = None

        found = settings_rows(schema, values, own, pages)
        if scope_filter != "all":
            found = [r for r in found if r["scope"] == scope_filter]

        entries = []
        lines = []
        about = []
        if pages is None and active_identity and resolved_host is not None and len(identities) > 1:
            cur_meta = next((i for i in identities if i.get("id") == active_identity), {"id": active_identity, "name": active_identity})
            entries.append({"_action": "switch_identity"})
            lines.append(t("setting", "of agent", name=cur_meta.get("name") or active_identity))
            about.append("")
        if pages is None and own is not None:
            scope_labels = {"all": t("setting", "all"), "global": t("setting", "computer only"), "identity": t("setting", "agent only")}
            entries.append({"_action": "toggle_scope"})
            lines.append(t("setting", "showing", x=scope_labels[scope_filter]))
            about.append("")
        quota = None
        if active_identity and resolved_host is not None and scope_filter != "global" and (
            pages is None or "budget" in {resolve_page(page) for page in pages}
        ):
            try:
                quota = (await asyncio.to_thread(resolved_host.get, f"/api/agent/usage?identity={active_identity}"))["quota"]
            except Exception:  # noqa: BLE001
                quota = None
        if quota:
            (name, value), *states = spending.quota_rows(quota)
            head = f"[{t('setting', 'agent')}] {page_title('budget')} › "
            entries += [{"_action": "quota"}, {"_action": "fill"}]
            lines += [f"{formats.fit(head + name, wide)}  {value}",
                      f"{formats.fit(head + word('quota', 'fill'), wide)}  "
                      + " · ".join(f"{state} {shown_}" for state, shown_ in states)]
            about += ["", ""]

        keywords = [""] * len(entries)
        for row in found:
            entries.append(row)
            scope_badge = t("setting", "agent") if row["scope"] == "identity" else t("setting", "global")
            adv = t("setting", "advanced") if row["advanced"] else " › "
            prefix = f"[{scope_badge}] {row['page']}{adv}{row['title']}"
            lines.append(f"{formats.fit(prefix, wide)}  {shown(row['description'], row['value'])}")
            about.append(row["hint"])
            reference = tr(row["description"].get("about"))
            keywords.append(f"{row['name']} {row['hint']} {row['placeholder']} {reference}")

        at = await views.choose(
            title or t("title", "settings"), lines, current=min(at, max(len(lines) - 1, 0)), about=about, keywords=keywords,
            hint=views.hint_of("change", filter=True, back="close"),
        )
        if at is None:
            return changed
        picked = entries[at]
        if picked.get("_action") in ("quota", "fill"):
            from .usage import change_quota

            await change_quota(resolved_host, active_identity, quota, lambda _said: None, fill=picked["_action"] == "fill")
            continue
        if picked.get("_action") == "switch_identity":
            id_lines = [
                f"{'●' if i.get('id') == active_identity else ' '} {i['id']:<18} {formats.fit(i.get('name') or i['id'], 22)} {identity_summary(i)}".rstrip()
                for i in identities
            ]
            idx = await views.choose(
                t("setting", "choose agent"), id_lines, hint=views.hint_of("select", filter=True, back="cancel"),
            )
            if idx is not None:
                active_identity = identities[idx]["id"]
            continue
        if picked.get("_action") == "toggle_scope":
            order = ("all", "global", "identity")
            scope_filter = order[(order.index(scope_filter) + 1) % len(order)]
            at = 0
            continue
        row = picked
        description, kind = row["description"], row["description"].get("type") or row["description"].get("kind")
        widget = row.get("widget")
        try:
            if kind == "bool":
                value = not row["value"]
            elif widget == "model":
                value = await _pick_model(resolved_host, row["title"], str(row["value"] or ""), allow_default=True)
            elif widget == "effort":
                value = await _pick_effort(resolved_host, directory, row, own=own, values=values)
            elif widget == "model_options":
                value = await _edit_model_options(resolved_host, directory, row, own=own)
            elif kind == "choice":
                choices = list(description.get("choices") or description.get("bounds") or ())
                picked_idx = await views.choose(
                    row["title"],
                    [tr((description.get("labels") or {}).get(choice), str(choice)) for choice in choices],
                    text=row["hint"],
                    current=choices.index(row["value"]) if row["value"] in choices else 0,
                    hint=views.hint_of("select", back="cancel"),
                )
                value = None if picked_idx is None else choices[picked_idx]
            elif kind == "rules":
                spec = _rules_spec(row["section"], row["key"], description)
                if spec is None:
                    await views.read(
                        row["title"],
                        t("setting", "not here", name=row['name']),
                    )
                    continue
                value = await views._rules(row, spec)
            else:
                typed = await views.ask(
                    " · ".join(filter(None, (row["title"], row["hint"]))),
                    "" if row["value"] is None else str(row["value"]),
                    placeholder=row["placeholder"],
                )
                value = None if typed is None else int(typed) if kind == "int" else float(typed) if kind == "float" else typed
            if value is None or value == row["value"]:
                continue
            said, value = shown(description, value), row["map"] | {row["switch"]: value} if "switch" in row else value
            if row["scope"] == "identity":
                if resolved_host is not None and active_identity:
                    await asyncio.to_thread(resolved_host.post, "/api/agent/settings",
                                            {"identity": active_identity, "key": row["name"], "value": value})
                elif client is not None:
                    await asyncio.to_thread(client.post, "settings", {"key": row["name"], "value": value})
            elif via_host and resolved_host is not None:
                await asyncio.to_thread(resolved_host.post, "/api/app/settings", {row["section"]: {row["key"]: value}})
            else:
                store.update({row["section"]: {row["key"]: value}})
            changed.append(f"{row['title']} ({row['name']}) = {said}")
        except Exception as error:  # noqa: BLE001
            await views.failed(t("setting", "not changed"), error)


async def identities_view(host, current: str | None):
    """/agent: list, switch, create, rename, pause and delete identities."""
    at = 0
    while True:
        try:
            raw = await asyncio.to_thread(host.get, "/api/agent/identities")
            found = sort_identities(raw if isinstance(raw, list) else (raw or {}).get("identities") or [], current)
        except Exception as error:  # noqa: BLE001
            await views.failed(t("setting", "not read"), error)
            return None
        columns = [(row["id"], row.get("name") or "", identity_model_label(row)) for row in found]
        wide = [min(max(map(formats.cells, column)), most) for column, most in zip(zip(*columns), (14, 16, 18))]
        rows = [" ".join(["●" if row.get("current") else " ", *map(formats.fit, named, wide), identity_summary(row),
                          t("setting", "open here") if row["id"] == current else ""]).rstrip() for row, named in zip(found, columns)]
        picked = await views.browse(
            t("setting", "agents"), rows, current=min(at, max(len(rows) - 1, 0)), hint=views.hint_of("switch"),
            keys={"n": t("act", "new"), "r": t("act", "rename"), "p": t("act", "pause"), "x": t("act", "delete")},
        )
        if picked is None:
            return None
        key, index = picked
        at = index or 0
        row = found[index] if index is not None and index < len(found) else None

        def change(body):
            return host.post("/api/agent/identity", body)

        try:
            if key == "n":
                from .new_agent import new_agent

                await new_agent(host)
            elif row is None:
                continue
            elif key == "enter":
                await asyncio.to_thread(change, {"action": "use", "id": row["id"]})
                return {"id": row["id"], "name": row.get("name") or row["id"]}
            elif key == "r":
                name = await views.ask(t("title", "rename"), str(row.get("name") or ""))
                if name and name.strip():
                    await asyncio.to_thread(change, {"action": "rename", "id": row["id"], "name": name.strip()})
            elif key == "p":
                paused = row.get("paused")
                if paused or await views.confirm(f"{word('pause', 'ask')} · {row['id']}", word("pause", "cost"), yes=word("pause", "pause")):
                    await asyncio.to_thread(host.post, f"/api/agent/{'resume' if paused else 'pause'}", {"identity": row["id"]})
            elif key == "x":
                if await views.confirm(t("setting", "delete", id=row['id']),
                                       await asyncio.to_thread(_goes_with, host, row["id"]),
                                       yes=t("setting", "delete it")):
                    await asyncio.to_thread(change, {"action": "delete", "id": row["id"]})
        except Exception as error:  # noqa: BLE001
            await views.failed(t("setting", "failed"), error)


def _goes_with(host, identity: str) -> str:
    """What deleting an identity takes with it: its conversations, its channel accounts and
    what it spent (each line said even when its route does not answer)."""
    def read(path):
        try:
            return host.get(f"/api/agent/{path}{'&' if '?' in path else '?'}identity={identity}")
        except Exception:  # noqa: BLE001
            return None

    chats, channels, usage = read("chats"), read("channels"), read("usage?range=month")
    lines = [t("setting", "goes with it")]
    if chats:
        titles = t("line", "and").join(conversation_name(row) for row in chats["chats"][:6])
        lines.append(t("setting", "chats", count=len(chats['chats']), titles=titles))
    else:
        lines.append(t("setting", "chats unread"))
    if channels:
        accts = t("line", "and").join(str(row.get("account")) for row in channels["channels"])
        lines.append(t("setting", "channels", count=len(channels['channels']), accts=accts))
    else:
        lines.append(t("setting", "channels unread"))
    if usage and "calls" in usage:
        spent = float(usage.get("cost_usd") or 0)
        calls = int((usage.get("calls") or {}).get("total") or 0)
        budget_ok = usage.get("budget_available") is not False and (usage.get("today") or {}).get("budget_available") is not False
        if budget_ok or spent > 0:
            lines.append(t("setting", "spent", spent=f"{spent:.2f}", calls=calls))
        elif calls > 0:
            lines.append(t("setting", "calls", calls=calls))
    else:
        lines.append(t("setting", "usage unread"))
    lines.append(t("setting", "backup"))
    return "\n".join(lines)
