"""The connectors in the terminal: one list in three classes, each listed, added, removed and
tested the same way:

    channels          what is connected to this identity: accounts in the kinds of channel the
                      installed packages declare, and servers of tools (/channels), with who
                      asks to come in there. Every question of adding one, and every word
                      shown, comes from the declaration: this file knows no channel.
    MCP servers       /mcp, in the form of Claude Code's /mcp list (a server, its state, how
                      it is reached; Enter for its tools and what can be done): added from
                      the directory (a sign-in opens the browser) or by hand (an address, a
                      command, or the JSON other tools keep them in)
    external agents   /acp: agents that speak ACP, found here, from the public registry, or a
                      command of your own

a adds to the group the cursor is in, t tests, x removes (asked first), Enter opens a row
with what can be done to it. The host's routes do the work (channels of the identity;
/api/app/mcp and /api/app/acp of the computer), as `the-harness channels`, `the-harness mcp`
and `the-harness agents` do."""

import asyncio
from pathlib import Path
from shlex import join, split
import time
from urllib.parse import urlencode

from .. import requests
from ..agent_text import channel_state, messages_text
from ..core import format as formats
from ..texts import TEXTS, t
from ..words import WORDS, word
from . import views
from .settings import tr

WAYS = tuple(WORDS["admission"])  # how it is decided who comes in


def _typed(then: str, **how) -> dict:
    """The keys of a line that is typed: Enter does `then`."""
    return {"hint": views.hint_of(then, move=False, back="cancel"), **how}


def _facts(*rows) -> str:
    """What is known of something, each fact that there is on its line under its name."""
    return "\n".join(f"{formats.fit(t('fact', name) if name in TEXTS['fact'] else name, 10)}{value}" for name, value in rows if value)


def mcp_state(row) -> str:
    """What an MCP server is now, as its row says it: its tools when it answered."""
    if row.get("state") == "ready":
        on, every = row.get("tools_on"), row.get("tools_all")
        return word("server", "tools", count=f"{on}/{every}" if on != every else every)
    return word("server", str(row.get("state") or ""))


def asks(entry) -> str:
    """What adding a server of the directory takes."""
    if entry.get("missing"):
        return t("connect", "needs", runs=entry.get('runs'))
    if entry.get("auth") == "oauth":
        return t("connect", "sign-in")
    if entry.get("inputs"):
        return t("connect", "needs key") if any(item.get("secret") for item in entry["inputs"]) else t("connect", "asks value")
    if entry.get("command"):
        return t("connect", "runs here")
    return t("connect", "no sign-in") if entry.get("auth") == "none" else t("connect", "remote")


def listing(found: dict) -> tuple[list, list, list]:
    """(rows, headers, items) of the whole list from what each route answered (or the error
    it raised, said in its group)."""
    rows, headers, items = [], [], []

    def group(name, note=""):
        headers.append(len(rows))
        rows.append(t("connect", f"{name} title") + (f" · {note}" if note else ""))
        items.append(("group", name))

    def problem(name):
        if isinstance(found.get(name), Exception):
            headers.append(len(rows))
            rows.append(t("connect", "not read", x=found[name]))
            items.append(("group", name))
            return True
        return False

    channels = found.get("channels")
    group("channels", "" if channels is not None else t("conversation", "only an agent"))
    if channels is not None and not problem("channels"):
        kinds = {kind["kind"]: kind for kind in kinds_of(channels)}
        for row in channels.get("channels") or ():
            kind = tr((kinds.get(row.get("kind")) or {}).get("name")) or tr(row.get("name")) or str(row.get("kind"))
            values = ", ".join(f"{key} {value}" for key, value in (row.get("values") or {}).items())
            rows.append(" · ".join(filter(None, (f"{formats.fit(row.get('title') or row['account'], 22)} {formats.fit(kind, 16)} {formats.fit(channel_state(row), 14)}", row.get("reason") if row.get("state") != "connected" else "", values))))
            items.append(("account", row))
            for request in row.get("asking") or ():
                rows.append(f"  {request['name']} · {messages_text(request['said'])} · {word('channel', 'waiting')}")
                items.append(("request", row, request))
        for kind, why in (channels.get("problems") or {}).items():
            headers.append(len(rows))
            rows.append(t("connect", "unread", kind=kind, why=why))
            items.append(("group", "channels"))
        rows.append(t("connect", "add channel row") if kinds else t("connect", "add channel none"))
        items.append(("add", "channels"))
    group("mcp")
    if not problem("mcp"):
        for row in (found.get("mcp") or {}).get("servers") or ():
            rows.append(f"{formats.fit(row.get('title') or row['name'], 22)} {formats.fit(mcp_state(row), 19)} "
                        f"{formats.shorten(row.get('target') or '', 56)}")
            items.append(("server", row))
        rows.append(t("connect", "add listed row"))
        items.append(("directory", "mcp"))
        rows.append(t("connect", "add server row"))
        items.append(("add", "mcp"))
    group("acp")
    if not problem("acp"):
        for row in (found.get("acp") or {}).get("agents") or ():
            signed = "" if row.get("signed_in") is None else t("connect", "signed in" if row["signed_in"] else "not signed in")
            # Where it comes from, and its state when that says more than the source does.
            state = "" if row.get("state") == row.get("source") else t("connect", f"state {row['state']}") if row.get("state") else ""
            source = t("connect", f"source {row['source']}") if row.get("source") else ""
            rows.append(f"{formats.fit(row.get('name') or row['id'], 22)} {formats.fit(source, 9)} {formats.fit(state, 10)} {signed}".rstrip())
            items.append(("agent", row))
        rows.append(t("connect", "add agent row"))
        items.append(("add", "acp"))
    return rows, headers, items


async def connectors_view(host, client, note, group=None) -> None:
    """The three classes in one list; `group`: the one the cursor starts in."""
    at = None
    while True:
        found = {}
        for name, read in (("channels", (lambda: client.get("channels")) if client else None),
                           ("mcp", lambda: host.get("/api/app/mcp")), ("acp", lambda: host.get("/api/app/acp"))):
            if read is None:
                found[name] = None
                continue
            try:
                found[name] = await asyncio.to_thread(read)
            except Exception as error:  # noqa: BLE001 - said in its group; the others still show
                found[name] = error
        rows, headers, items = listing(found)
        if at is None:
            start = next((index for index, item in enumerate(items) if item == ("group", group or "channels")), 0)
            at = next((index for index in range(start + 1, len(rows)) if index not in headers), 0)
        picked = await views.browse(t("connect", "title"), rows, headers=headers, current=at,
                                    keys={"a": t("act", "add"), "t": t("act", "test"), "x": t("act", "remove")})
        if picked is None:
            return
        key, index = picked
        at = index or 0
        item = items[index] if index is not None else ("group", "mcp")
        try:
            where = item[1] if item[0] in ("add", "group", "directory") else {
                "account": "channels", "request": "channels", "server": "mcp", "agent": "acp"}[item[0]]
            if (item[0] == "directory" and key == "enter") or (key == "a" and where == "mcp" and item[0] != "add"):
                await _add_from_directory(host, note)
            elif key == "a" or item[0] == "add" and key == "enter":
                await {"channels": _add_channel, "mcp": _add_server, "acp": _add_agent}[where](
                    host, client, found.get(where) or {}, note)
            elif item[0] == "account":
                await _account(client, found["channels"], item[1], key, note)
            elif item[0] == "request" and key == "enter":
                await _asks(client, item[1], item[2])
            elif item[0] == "server":
                await _server(host, item[1], key, note)
            elif item[0] == "agent":
                await _agent(host, item[1], key, note)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - said; the list opens again
            await views.failed(t("setting", "failed"), error)


async def _wait(title, call):
    return await views._load(title, call)


async def _menu(title, about, actions) -> str | None:
    picked = await views.choose(title, [label for _, label in actions], text=about, hint=views.hint_of("pick"))
    return None if picked is None else actions[picked][0]


# -- channels ------------------------------------------------------------------------------

def kinds_of(channels: dict) -> list:
    """What can be connected: the kinds of channel and the servers of tools, declared in the same way."""
    return [*(channels.get("kinds") or ()), *(channels.get("mcp") or ())]


async def _add_channel(host, client, channels, note):
    kinds = kinds_of(channels)
    if not kinds:
        await views.read(t("connect", "add channel"), tr(channels.get("from")) or t("connect", "no channel"))
        return
    which = 0 if len(kinds) == 1 else await views.choose(t("connect", "add channel"), [f"{tr(kind.get('name'))} — {tr(kind.get('about'))}" for kind in kinds], text=t("setting", "of agent", name=client.identity))
    if which is None:
        return
    kind, values = kinds[which], {}
    for field in kind.get("fields") or ():
        value = await _field(field, field.get("default"))
        if value is None:
            return  # left: nothing was added
        if value != "":
            values[field["id"]] = value
    answer = await _wait(t("connect", "adding", en=tr(kind.get('name'))), lambda: client.post(
        "channels", {"action": "add", "kind": kind["kind"], "values": values}))
    account = answer.get("account")
    note(t("connect", "channel added", en=tr(kind.get('name')), account=account, identity=client.identity))
    await _login(client, account, kind)


async def _field(field, now):
    """Ask one declared field; "" for an optional one left empty, None when the add is left."""
    label = tr(field.get("label")) or field["id"]
    about = tr(field.get("help"))
    kind = field.get("kind")
    if kind == "choice":
        choices = field.get("choices") or []
        current = next((index for index, choice in enumerate(choices) if choice.get("value") == now), 0)
        picked = await views.choose(label, [tr(choice) or str(choice.get("value")) for choice in choices], text=about,
                                    current=current, hint=views.hint_of("pick", back="cancel"))
        return None if picked is None else choices[picked]["value"]
    if kind == "bool":
        picked = await views.choose(label, [t("answer", "no"), t("answer", "yes")], text=about, current=1 if now else 0)
        return None if picked is None else bool(picked)
    while True:
        value = await views.ask(t("line", "aside", what=label, said=about) if about else label, "" if kind == "secret" else str(now or ""), **_typed("next", secret=kind == "secret"))
        if value is None:
            return None
        if value.strip() or not field.get("required"):
            return value.strip()


async def _login(client, account, kind) -> bool:
    """Wait until the account is logged in, showing what its declaration and the channel say."""
    def follow(log):
        said, end = [], time.monotonic() + 600
        while time.monotonic() < end:
            found = client.get("channels", account=account)["channels"]
            row = found[0] if found else {}
            login = row.get("login") or {}
            for line in (tr(login.get("text") or (kind.get("login") or {}).get("text")), login.get("url"), login.get("now"),
                         t("connect", "qr")
                         if login.get("qr") else None):
                if line and line not in said:
                    said.append(line)
                    log(line)
            if row.get("state") == "connected":
                return True
            if row.get("state") == "not connected":
                raise ValueError(row.get("reason") or t("connect", "not connected"))
            if row.get("state") == "unavailable":
                raise ValueError(row.get("problem") or t("connect", "package gone"))
            time.sleep(1.0)
        return False

    done, error = await views.working(t("connect", "logging in", account=account), follow, cancellable=True)
    if isinstance(error, InterruptedError):
        return False  # left: /channels shows where it stands
    if error:
        raise error
    return bool(done)


async def _decide(client, account, kind, content):
    """The person decides who comes in on a connection."""
    answer = await _wait(t("connect", "saving"), lambda: client.post("consent", {"object": f"/App/{account}", "kind": kind, "content": content}))
    if not (answer.get("entered") or answer.get("waits")):
        raise ValueError(requests.reason(answer.get("reason")))


async def _asks(client, row, request):
    """Somebody asks to come in: what they said, and the answers."""
    said = "\n".join(f"{one['name']}: {one['text']}" for one in request.get("words") or ())
    action = await _menu(f"{request['name']} · {row.get('title') or row['account']}", said, [*((name, word("comes in", name)) for name in ("admit", "refuse")), ("later", t("approval", "later"))])
    if action in ("admit", "refuse"):
        await _decide(client, row["account"], "admit", {"request": request["request"], "admitted": action == "admit"})


async def _who(client, account):
    """Who comes in: how it is decided for people and for groups, and those that are admitted."""
    at = 0
    while True:
        row, = (await _wait(t("connect", "reading"), lambda: client.get("channels", account=account)))["channels"]
        way = row["admission"]
        listed = [("people", one, one["name"]) for one in row["people"]] + [("groups", one, f"{one['name']} · {word('hears', one['hears'])}") for one in row["groups"]]
        there = {one["group"] for one in row["groups"]}
        others = [one for one in row.get("known_groups") or () if one["id"] not in there]
        lines = [*(f"{formats.fit(word('comes in', what), 33)} {word('admission', way[what])}" for what in ("people", "groups")), f"{formats.fit(word('comes in', 'each'), 33)} {t('setting', 'on') if way.get('each') else t('setting', 'off')}",
                 *(f"[x] {label}" for _, _, label in listed), *(f"[ ] {one.get('name') or one['id']}" for one in others)]
        picked = await views.choose(word("comes in", "title"), lines, current=at, hint=views.hint_of("change"))
        if picked is None:
            return
        at = picked
        if picked < 2:
            what = ("people", "groups")[picked]
            which = await views.choose(word("comes in", what), [word("admission", name) for name in WAYS], current=WAYS.index(way[what]))
            if which is not None:
                await _decide(client, account, "admission", {what: WAYS[which]})
        elif picked == 2:
            await _decide(client, account, "admission", {"each": not way.get("each")})
        elif picked - 3 < len(listed):
            what, one, label = listed[picked - 3]
            hears = [] if what == "people" else list(WORDS["hears"])
            action = await _menu(one["name"], "", [*((name, word("hears", name)) for name in hears), ("remove", t("connect", "out"))])
            if action == "remove":
                await _decide(client, account, "admit", {what: [one["participant"] if what == "people" else one["group"]], "admitted": False})
            elif action:
                await _decide(client, account, "admission", {"hears": {one["group"]: action}})
        else:
            await _decide(client, account, "admit", {"groups": [others[picked - 3 - len(listed)]["id"]]})


async def _rules(client, account):
    """Which programs of a connection the agent may call without asking."""
    at = 0
    while True:
        found = await _wait(t("connect", "reading"), lambda: client.get("consent"))
        rules = requests.may(found, f"/App/{account}")
        picked = await views.choose(word("consent", "may"), [f"{formats.fit(requests.program_text(rule['program']), 34)} {requests.rule_text(rule)}" for rule in rules], current=at, hint=views.hint_of("change"))
        if picked is None:
            return
        at = picked
        await _decide(client, account, requests.WITHDRAW if requests.allowed(rules[picked]) else requests.ALLOW, {"program": rules[picked]["program"]})


async def _account(client, channels, row, key, note):
    kind = next((kind for kind in kinds_of(channels) if kind["kind"] == row.get("kind")), {})
    account, off = row["account"], row.get("state") in ("disconnected", "not connected")
    fields = [field for field in kind.get("fields") or () if not field.get("at_first")]
    if key in ("t", "x"):
        action = {"t": "test", "x": "remove"}[key]
    else:
        about = _facts(("state", channel_state(row)), ("reason", row.get("reason")), *(row.get("values") or {}).items())
        action = await _menu(f"{row.get('title') or account}", about, [
            *([("connect", t("connect", "connect"))] if off else [("test", t("connect", "test"))]), *([("who", word("comes in", "title"))] if row.get("speaks") else []), ("rules", word("consent", "may")),
            *([("set", t("connect", "change value"))] if fields and not off else []), *([] if off else [("disconnect", t("connect", "disconnect"))]), ("remove", t("connect", "remove"))])
    if action == "test":
        result = (await _wait(t("connect", "testing", account=account), lambda: client.post("channels", {"action": "test", "account": account})))["result"]
        await views.read(t("connect", "answers", account=account), _facts(*result.items()))
    elif action == "connect":
        values = {}
        for field in [field for field in kind.get("fields") or () if field["id"] in (row.get("asks") or ())]:
            if (value := await _field(field, field.get("default"))) is None:
                return
            if value:
                values[field["id"]] = value
        await _wait(t("connect", "connecting"), lambda: client.post("channels", {"action": "add", "kind": row["kind"], "account": account, "values": values}))
        await _login(client, account, kind)
    elif action == "who":
        await _who(client, account)
    elif action == "rules":
        await _rules(client, account)
    elif action == "set":
        which = await views.choose(t("connect", "which value"), [f"{formats.fit(tr(field.get('label')) or field['id'], 32)} "
                                                          f"{(row.get('values') or {}).get(field['id'], '')}" for field in fields])
        if which is None:
            return
        value = await _field(fields[which], (row.get("values") or {}).get(fields[which]["id"]))
        if value is not None:
            await _wait(t("connect", "saving"), lambda: client.post("channels", {"action": "set", "account": account,
                                                                    "values": {fields[which]["id"]: value}}))
    elif action == "disconnect":
        await _wait(t("connect", "disconnecting"), lambda: client.post("channels", {"action": "disconnect", "account": account}))
        note(t("connect", "disconnected", account=account))
    elif action == "remove" and await views.confirm(t("connect", "remove account", account=account, identity=client.identity, word=word('cost', 'remove')), yes=t("connect", "remove")):
        await _wait(t("connect", "removing"), lambda: client.post("channels", {"action": "remove", "account": account}))
        note(t("connect", "removed", account=account))


# -- MCP servers ---------------------------------------------------------------------------

async def _add_from_directory(host, note):
    """Add a server of the directory: what it asks for, then its sign-in in the browser."""
    found = await _wait(t("connect", "reading directory"), lambda: host.get("/api/app/mcp_directory"))
    entries = found.get("chosen") or []
    rows = [f"{formats.fit(entry['title'], 20)} {formats.fit(asks(entry), 18)} {entry.get('about') or ''}"
            + (t("connect", "added as", installed=entry['installed']) if entry.get("installed") else "") for entry in entries]
    picked = await views.choose(t("connect", "add server"), rows + [t("connect", "search registry")],
                                hint=views.hint_of("add", filter=True))
    if picked is None:
        return
    if picked == len(entries):
        words = await views.ask(t("connect", "search for"), **_typed("search"))
        if not words or not words.strip():
            return
        found = await _wait(t("connect", "searching", strip=words.strip()),
                            lambda: host.get("/api/app/mcp_directory?" + urlencode({"q": words.strip()}), timeout=30))
        entries = found.get("registry") or []
        if not entries:
            await views.read("MCP Registry", found.get("problem") or t("list", "no match"))
            return
        picked = await views.choose(f"MCP Registry · {words.strip()}", [
            f"{formats.fit(entry['title'], 28)} {formats.fit(asks(entry), 18)} {entry.get('about') or ''}" for entry in entries],
            hint=views.hint_of("add", filter=True))
        if picked is None:
            return
    entry = entries[picked]
    if entry.get("installed"):
        note(t("connect", "added already", title=entry['title'], installed=entry['installed']))
        return
    command = " ".join([entry["command"], *(entry.get("args") or ())]) if entry.get("command") else ""
    if entry.get("source") == "registry" and command and not await views.confirm(
            t("connect", "runs command", title=entry['title'], command=command), t("connect", "published", by=entry.get("by") or t("connect", "others")),
            yes=t("connect", "add it")):
        return
    if entry.get("missing") and not await views.confirm(
            t("connect", "runs with", title=entry["title"], runs=entry.get("runs")),
            yes=t("connect", "add it")):
        return
    values = {}
    for item in entry.get("inputs") or ():
        label = str(item.get("label") or item["name"]) + (t("connect", "get one", get=item['get']) if item.get("get") else "")
        value = await views.ask(label, **_typed("add", secret=bool(item.get("secret"))))
        if value is None:
            return
        values[item["name"]] = value
    body = {"action": "install", **({"entry": entry} if entry.get("source") == "registry" else {"name": entry["name"]}),
            "values": values, "open": True}
    added = (await _wait(t("connect", "adding", en=entry['title']), lambda: host.post("/api/app/mcp", body)))["result"]
    if added.get("sign_in") and not await _signed_in(host, added["name"], entry["title"], added["sign_in"]):
        return
    await _connected(host, added["name"], entry["title"], note)


async def _signed_in(host, name, title, url) -> bool:
    """Wait while the browser (opened by the host) signs in: whether it did."""
    def follow(log):
        log(t("connect", "finish in browser", title=title, url=url))
        until = time.monotonic() + 600
        while time.monotonic() < until:
            row = next((row for row in host.get("/api/app/mcp").get("servers") or () if row["name"] == name), None)
            if row is None or not row.get("auth"):
                return False
            if row["auth"].get("error"):
                raise RuntimeError(row["auth"]["error"])
            if row["auth"].get("signed_in"):
                return True
            time.sleep(1.5)
        raise TimeoutError(t("connect", "too late"))

    done, error = await views.working(t("connect", "logging in", account=title), follow, cancellable=True)
    if error is not None:
        await views.failed(t("model", "not signed in", name=title), error)
        return False
    return bool(done)


async def _connected(host, name, title, note):
    """Connect to a server just added or signed in to, and say so."""
    try:
        result = (await _wait(t("connect", "connecting to", title=title), lambda: host.post("/api/app/mcp", {"action": "test", "name": name},
                                                                          timeout=180)))["result"]
    except Exception as error:  # noqa: BLE001 - it was added; its row says why it does not answer
        note(t("connect", "added unconnected", title=title, error=error))
        return
    note(t("connect", "connected", title=title, count=len(result.get('tools') or [])))


async def _add_server(host, client, servers, note):
    """Add a server by hand: its address, the command that starts it, or its JSON."""
    target = await views.ask(t("connect", "target"),
                             **_typed("next"))
    if not target or not target.strip():
        return
    target = target.strip()
    if target.startswith(("{", '"')) or (target.endswith(".json") and Path(target).expanduser().is_file()):
        text = target if target.startswith(("{", '"')) else Path(target).expanduser().read_text(encoding="utf-8")
        await _add_json(host, text, note)
        return
    name = await views.ask(t("connect", "name it"), **_typed("next"))
    if name is None:
        return
    secrets = await views.ask(t("connect", "secrets"),
                              **_typed("add"))
    if secrets is None:
        return
    pairs = dict(pair.split("=", 1) for pair in split(secrets) if "=" in pair)
    if target.startswith(("http://", "https://")):
        body = {"action": "add", "name": name.strip(), "url": target, **({"headers": pairs} if pairs else {})}
    else:
        command, *args = split(target, posix=False)
        body = {"action": "add", "name": name.strip(), "command": command, "args": args, **({"env": pairs} if pairs else {})}
    added = (await _wait(t("connect", "adding", en=name.strip() or target), lambda: host.post("/api/app/mcp", body)))["result"]
    if added.get("auth") and not added["auth"].get("signed_in"):
        begun = (await _wait(t("connect", "opening"), lambda: host.post("/api/app/mcp", {
            "action": "signin", "name": added["name"], "open": True})))["result"]
        if not await _signed_in(host, added["name"], added["title"], begun["url"]):
            return
    await _connected(host, added["name"], added["title"], note)


async def _add_json(host, text, note):
    """Add the servers of a JSON configuration, asking for the values it leaves to fill in."""
    found = (await _wait(t("connect", "reading"), lambda: host.post("/api/app/mcp", {"action": "parse", "json": text})))["result"]
    added, skipped = [], []
    for server in found:
        if server.get("exists"):
            skipped.append(t("connect", "there already", name=server['name']))
            continue
        given = {}
        for key in server.get("needs") or ():
            value = await views.ask(f"{server['title']}: {key}", hint=views.hint_of("next", move=False, back="skip"), secret=True)
            if value is None:
                break
            given[key] = value
        if len(given) < len(server.get("needs") or ()):
            skipped.append(server["name"])
            continue
        body = ({"url": server["url"], "headers": {**server.get("headers", {}), **given}} if server.get("url") else
                {"command": server["command"], "args": server.get("args", []), "env": {**server.get("env", {}), **given}})
        await _wait(t("connect", "adding", en=server['title']), lambda: host.post("/api/app/mcp", {
            "action": "add", "name": server["name"], "title": server["title"], **body}))
        added.append(server["name"])
    note(t("connect", "added list", join=t("line", "and").join(added) or t("status", "none")) + (t("connect", "skipped", join=t("line", "and").join(skipped)) if skipped else "")
         + (t("connect", "test it") if added else ""))


async def _server(host, row, key, note):
    name, title = row["name"], str(row.get("title") or row["name"])
    if key == "t":
        action = "test"
    elif key == "x":
        action = "remove"
    else:
        about = _facts(("state", mcp_state(row)), ("reached", f"{row.get('transport')} · {row.get('target')}"),
                       ("secrets", ", ".join([*(row.get("env") or ()), *(row.get("headers") or ())])),
                       ("reason", row["checked"].get("error") if row.get("state") == "failed" else None))
        signs = row.get("auth")
        action = await _menu(title, about, [
            ("test", t("connect", "test")),
            *([("signin", t("connect", "sign in"))] if signs and not signs.get("signed_in") else []),
            *([("tools", t("connect", "tools"))] if row.get("tools_all") else []),
            ("edit", t("act", "edit")),
            *([("signout", t("connect", "sign out"))] if signs and signs.get("signed_in") else []),
            ("disable" if row.get("enabled") else "enable", t("packages", "turn off") if row.get("enabled") else t("packages", "turn on")),
            ("remove", t("connect", "remove"))])
    if action == "test":
        result = (await views._load(t("connect", "connecting to", title=name), lambda: host.post("/api/app/mcp", {"action": "test", "name": name},
                                                                              timeout=180)))["result"]
        tools = result.get("tools") or []
        await views.read(t("connect", "answers in", name=name, seconds=result.get('seconds'), count=len(tools)),
                         "\n".join(f"{formats.fit(tool['name'], 28)} {tool.get('description') or ''}" for tool in tools) or t("answer", "empty"))
    elif action == "signin":
        begun = (await _wait(t("connect", "opening"), lambda: host.post("/api/app/mcp", {
            "action": "signin", "name": name, "open": True})))["result"]
        if await _signed_in(host, name, title, begun["url"]):
            await _connected(host, name, title, note)
    elif action == "signout":
        await _wait(t("connect", "signing out"), lambda: host.post("/api/app/mcp", {"action": "signout", "name": name}))
        note(t("connect", "signed out", title=title))
    elif action == "tools":
        await _tools(host, row)
    elif action == "edit":
        await _edit(host, row, note)
    elif action in ("enable", "disable"):
        await _wait(t("connect", "saving"), lambda: host.post("/api/app/mcp", {"action": action, "name": name}))
    elif action == "remove" and await views.confirm(t("connect", "remove server", name=name), yes=t("connect", "remove")):
        await _wait(t("connect", "removing"), lambda: host.post("/api/app/mcp", {"action": "remove", "name": name}))
        note(t("connect", "removed", account=name))


async def _tools(host, row):
    """A server's tools as its last test listed them, each turned on or off with Enter."""
    tools = (row.get("checked") or {}).get("tools") or []
    off, at = set(row.get("tools_off") or ()), 0
    while True:
        rows = [f"{'✓' if tool['name'] not in off else ' '}  {formats.fit(tool['name'], 28)} {tool.get('description') or ''}"
                for tool in tools]
        picked = await views.choose(t("connect", "tools of", title=row.get('title') or row['name']), rows, current=at,
                                    hint=views.hint_of("switch it", back="done"))
        if picked is None:
            return
        at = picked
        off ^= {tools[picked]["name"]}
        await _wait(t("connect", "saving"), lambda: host.post("/api/app/mcp", {"action": "tools", "name": row["name"], "off": sorted(off)}))


async def _edit(host, row, note):
    """Change a server: what it is called, its address or command, its variables or headers
    (a NAME alone keeps the value kept for it; one left out is dropped). One of the harness's
    own (Gmail, a mailbox) changes only its name and its secrets."""
    stdio, own = row.get("transport") == "stdio", bool(row.get("builtin"))
    title = await views.ask(t("connect", "shown name"), default=str(row.get("title") or row["name"]))
    if title is None:
        return
    now = "" if own else row.get("url") if not stdio else join([row.get("command") or "", *(row.get("args") or [])])
    target = "" if own else await views.ask(t("connect", "new target"),
                                            default=str(now or ""))
    if target is None:
        return
    remote = target.strip().startswith(("http://", "https://"))
    kept = row.get("headers") if not stdio else row.get("env")
    secrets = "" if own and not kept else await views.ask(
        (t("connect", "headers") if remote else t("connect", "environment")) + t("connect", "keep value"), default=" ".join(kept or []))
    if secrets is None:
        return
    pairs = {}
    for pair in split(secrets):
        key, found, value = pair.partition("=")
        pairs[key] = value if found else None
    body = {"action": "update", "name": row["name"], "title": title.strip()}
    if target.strip() != str(now or ""):
        if remote:
            body["url"] = target.strip()
        else:
            command, *args = split(target, posix=False)
            body.update(command=command, args=args)
    body["headers" if remote else "env"] = pairs
    await _wait(t("connect", "saving"), lambda: host.post("/api/app/mcp", body))
    note(t("connect", "changed", strip=title.strip() or row['name']))


# -- external agents -------------------------------------------------------------------------

async def _add_agent(host, client, agents, note):
    how = await views.choose(t("connect", "add agent"), [t("connect", "from registry"), t("connect", "own command")])
    if how is None:
        return
    if how == 0:
        listed = [row for row in (await views._load(t("wait", "registry"), lambda: host.get("/api/app/acp?registry=1")))["agents"]
                  if row.get("state") == "available"]
        picked = await views.choose(t("connect", "add agent"), [f"{str(row.get('name') or row['id']):<28} {row.get('version') or ''}"
                                                    for row in listed], empty=t("answer", "empty"))
        if picked is None:
            return
        name = listed[picked]["id"]
        await views._load(t("connect", "connecting to", title=name), lambda: host.post(
            "/api/app/acp", {"action": "add", "name": name}, timeout=600))
    else:
        name = await views.ask(t("connect", "shown name"), **_typed("next"))
        command = await views.ask(t("connect", "agent command"), **_typed("add")) if name else None
        if not name or not command:
            return
        await _wait(t("connect", "adding", en=name), lambda: host.post("/api/app/acp", {"action": "add", "name": name.strip(),
                                                                          "argv": split(command, posix=False)}))
    note(t("connect", "agent added", name=name))


async def _agent(host, row, key, note):
    identifier, name = row["id"], str(row.get("name") or row["id"])
    can_update = row.get("state") == "connected" and row.get("source") != "custom" and bool(
        row.get("installed_version") or row.get("version")
    )
    if key == "t":
        action = "test"
    elif key == "u" and can_update:
        action = "update"
    elif key == "x":
        action = "remove"
    else:
        ver = (
            f"{row.get('installed_version')} -> {row.get('version')}"
            if row.get("update_available") and row.get("installed_version") and row.get("version")
            else (row.get("installed_version") or row.get("version") or "—")
        )
        signed = t("connect", "signed in") if row.get("signed_in") else row.get("sign_in")
        about = _facts(("id", identifier), ("from", t("connect", f"source {row['source']}")), ("state", t("connect", f"state {row['state']}")),
                       ("version", ver), ("sign-in", signed), ("paid by", row.get("plan")))
        choices = [("test", t("connect", "test"))] + ([("update", t("packages", "update"))] if can_update else []) + [("remove", t("connect", "remove"))]
        action = await _menu(name, about, choices)
    if action == "test":
        if key == "t" and not await views.confirm(t("connect", "test agent", name=name), t("connect", "own plan"),
                                                  yes=t("connect", "test")):
            return
        result = (await views._load(t("model", "asking", name=name), lambda: host.post("/api/app/acp", {"action": "test", "id": identifier},
                                                                       timeout=300)))["result"]
        await views.read(t("connect", "agent answers", name=name, seconds=result.get('seconds')), str(result.get("reply") or ""))
    elif action == "update":
        result = (await views._load(t("packages", "doing", name=name, action=t("packages", "update")), lambda: host.post("/api/app/acp", {"action": "update", "id": identifier},
                                                                         timeout=600)))["result"]
        if result.get("updated"):
            note(t("connect", "updated", name=name, version=result.get('version')))
        else:
            note(t("connect", "up to date", name=name, version=result.get('version') or ''))
    elif action == "remove" and await views.confirm(t("connect", "remove agent", name=name), yes=t("connect", "remove")):
        await _wait(t("connect", "removing"), lambda: host.post("/api/app/acp", {"action": "remove", "id": identifier}))
        note(t("connect", "removed", account=name))
