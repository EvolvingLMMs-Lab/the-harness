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

from . import views
from .requests import ALLOW, RULES, WITHDRAW, reason, rule_name

TITLES = {"channels": "Channels", "mcp": "MCP servers", "acp": "External agents"}
STATES = {"connected": "online", "unavailable": "its package is gone"}  # one that says itself is not here
WAYS = (("ask first", "Ask first"), ("only those listed", "Only those listed"), ("everyone", "Everyone"))
HINT = "↑ ↓ move · Enter open · a add · t test · x remove · esc back"
# A server's state (host/connectors.py mcp_row) in words.
MCP_STATES = {"off": "off", "waiting": "waiting for the browser", "sign_in": "sign-in needed", "untested": "not tested",
              "failed": "failed"}


def mcp_state(row) -> str:
    """What an MCP server is now, as its row says it: its tools when it answered."""
    if row.get("state") == "ready":
        on, every = row.get("tools_on"), row.get("tools_all")
        return f"{on}/{every} tools" if on != every else f"{every} tool{'' if every == 1 else 's'}"
    return MCP_STATES.get(row.get("state"), str(row.get("state") or ""))


def asks(entry) -> str:
    """What adding a server of the directory takes."""
    if entry.get("missing"):
        return f"needs {entry.get('runs')}"
    if entry.get("auth") == "oauth":
        return "sign-in"
    if entry.get("inputs"):
        return "needs a key" if any(item.get("secret") for item in entry["inputs"]) else "asks a value"
    if entry.get("command"):
        return "runs here"
    return "no sign-in" if entry.get("auth") == "none" else "remote"


def state_of(row) -> str:
    if row.get("state") == "connected" and not row.get("online"):
        return "offline"
    return STATES.get(row.get("state"), str(row.get("state")))


def en(words) -> str:
    """What a declaration says, in the terminal's language (its fixed text is English)."""
    if isinstance(words, dict):
        return str(words.get("en") or next(iter(words.values()), "") or "")
    return str(words or "")


def listing(found: dict) -> tuple[list, list, list]:
    """(rows, headers, items) of the whole list from what each route answered (or the error
    it raised, said in its group)."""
    rows, headers, items = [], [], []

    def group(name, note=""):
        headers.append(len(rows))
        rows.append(TITLES[name] + (f" · {note}" if note else ""))
        items.append(("group", name))

    def problem(name):
        if isinstance(found.get(name), Exception):
            headers.append(len(rows))
            rows.append(f"  could not be read: {found[name]}")
            items.append(("group", name))
            return True
        return False

    channels = found.get("channels")
    group("channels", "" if channels is not None else "of an agent identity: the-harness --identity ID")
    if channels is not None and not problem("channels"):
        kinds = {kind["kind"]: kind for kind in channels.get("kinds") or ()}
        for row in channels.get("channels") or ():
            kind = en((kinds.get(row.get("kind")) or {}).get("name")) or en(row.get("name")) or str(row.get("kind"))
            values = ", ".join(f"{key} {value}" for key, value in (row.get("values") or {}).items())
            rows.append(" · ".join(filter(None, (f"{str(row.get('title') or row['account'])[:22]:<22} {kind[:16]:<16} {state_of(row):<14}", row.get("reason") if row.get("state") != "connected" else "", values))))
            items.append(("account", row))
            for request in row.get("asking") or ():
                rows.append(f"  {request['name']} · {request['said']} message{'' if request['said'] == 1 else 's'} · asks to come in")
                items.append(("request", row, request))
        for kind, why in (channels.get("problems") or {}).items():
            headers.append(len(rows))
            rows.append(f"  {kind}: its declaration does not read ({why})")
            items.append(("group", "channels"))
        rows.append("＋ Add a channel" if channels.get("kinds") or channels.get("mcp") else "＋ Add a channel (no channel package is installed yet)")
        items.append(("add", "channels"))
    group("mcp")
    if not problem("mcp"):
        for row in (found.get("mcp") or {}).get("servers") or ():
            rows.append(f"{str(row.get('title') or row['name'])[:22]:<22} {mcp_state(row):<24} "
                        f"{str(row.get('target') or '')[:56]}")
            items.append(("server", row))
        rows.append("＋ Add from the directory")
        items.append(("directory", "mcp"))
        rows.append("＋ Add an MCP server by hand")
        items.append(("add", "mcp"))
    group("acp")
    if not problem("acp"):
        for row in (found.get("acp") or {}).get("agents") or ():
            sign_in_hint = row.get("sign_in") or ""
            signed = {
                True: "signed in",
                False: f"not signed in: {sign_in_hint}" if sign_in_hint else "not signed in",
                None: "",
            }.get(row.get("signed_in"), "")
            # Where it comes from, and its state when that says more than the source does.
            state = "" if row.get("state") == row.get("source") else row.get("state", "")
            rows.append(f"{str(row.get('name') or row['id'])[:22]:<22} {row.get('source', ''):<9} {state:<10} "
                        + " · ".join(part for part in (signed, str(row.get("plan") or "")) if part))
            items.append(("agent", row))
        rows.append("＋ Add an external agent")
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
        picked = await views.browse("Connectors", rows, headers=headers, keys=["a", "t", "x"], current=at, hint=HINT)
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
            await views.failed("That did not work", error)


async def _wait(title, call):
    return await views._load(title, call)


async def _menu(title, about, actions) -> str | None:
    picked = await views.choose(title, [label for _, label in actions], text=about, hint="↑↓ move · Enter do it · Esc back")
    return None if picked is None else actions[picked][0]


# -- channels ------------------------------------------------------------------------------

async def _add_channel(host, client, channels, note):
    kinds = [*(channels.get("kinds") or ()), *({"kind": one["what"], "name": one["title"], "about": one.get("about"), "fields": [
        {"id": row["name"], "label": row.get("label") or row["name"], "kind": "secret" if row.get("secret") else "text", "required": not row.get("optional")} for row in one["inputs"]]}
        for one in channels.get("mcp") or ())]
    if not kinds:
        await views.read("Add a channel", en(channels.get("from")) or "Channels come from channel packages; none is installed.")
        return
    which = 0 if len(kinds) == 1 else await views.choose("Add a channel", [f"{en(kind.get('name'))} — {en(kind.get('about'))}" for kind in kinds], text=f"Identity: {client.identity}")
    if which is None:
        return
    kind, values = kinds[which], {}
    for field in kind.get("fields") or ():
        value = await _field(field, field.get("default"))
        if value is None:
            return  # left: nothing was added
        if value != "":
            values[field["id"]] = value
    answer = await _wait(f"Adding {en(kind.get('name'))}", lambda: client.post(
        "channels", {"action": "add", "kind": kind["kind"], "values": values}))
    account = answer.get("account")
    note(f"added the {en(kind.get('name'))} account {account} to {client.identity}")
    await _login(client, account, kind)


async def _field(field, now):
    """Ask one declared field; "" for an optional one left empty, None when the add is left."""
    label = en(field.get("label")) or field["id"]
    about = en(field.get("help"))
    kind = field.get("kind")
    if kind == "choice":
        choices = field.get("choices") or []
        current = next((index for index, choice in enumerate(choices) if choice.get("value") == now), 0)
        picked = await views.choose(label, [en(choice) or str(choice.get("value")) for choice in choices], text=about,
                                    current=current, hint="↑↓ move · Enter choose · Esc cancel")
        return None if picked is None else choices[picked]["value"]
    if kind == "bool":
        picked = await views.choose(label, ["No", "Yes"], text=about, current=1 if now else 0)
        return None if picked is None else bool(picked)
    while True:
        value = await views.ask(label + (f" ({about})" if about else ""), "" if kind == "secret" else str(now or ""),
                                hint="Enter next · Esc cancel", secret=kind == "secret")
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
            for line in (en(login.get("text") or (kind.get("login") or {}).get("text")), login.get("url"), login.get("now"),
                         "A QR code waits in the app (Settings › Connectors): a terminal cannot draw it."
                         if login.get("qr") else None):
                if line and line not in said:
                    said.append(line)
                    log(line)
            if row.get("state") == "connected":
                return True
            if row.get("state") == "not connected":
                raise ValueError(row.get("reason") or "not connected")
            if row.get("state") == "unavailable":
                raise ValueError(row.get("problem") or "the channel's package is gone")
            time.sleep(1.0)
        return False

    done, error = await views.working(f"Logging in to {account}", follow, cancellable=True)
    if isinstance(error, InterruptedError):
        return False  # left: /channels shows where it stands
    if error:
        raise error
    return bool(done)


async def _decide(client, account, kind, content):
    """The person decides who comes in on a connection."""
    answer = await _wait("Saving", lambda: client.post("consent", {"object": f"/App/{account}", "kind": kind, "content": content}))
    if not (answer.get("entered") or answer.get("waits")):
        raise ValueError(reason(answer.get("reason")))


async def _asks(client, row, request):
    """Somebody asks to come in: what they said, and the answers."""
    said = "\n".join(f"{one['name']}: {one['text']}" for one in request.get("words") or ())
    action = await _menu(f"{request['name']} · {row.get('title') or row['account']}", said, [("admit", "Admit"), ("refuse", "Refuse"), ("later", "Later")])
    if action in ("admit", "refuse"):
        await _decide(client, row["account"], "admit", {"request": request["request"], "admitted": action == "admit"})


async def _who(client, account):
    """Who comes in: how it is decided for people and for groups, and those that are admitted."""
    at = 0
    while True:
        row, = (await _wait("Reading", lambda: client.get("channels", account=account)))["channels"]
        way = row["admission"]
        listed = [("people", one, one["name"]) for one in row["people"]] + [("groups", one, f"{one['name']} · {'mentions only' if one['hears'] == 'addressed' else 'all messages'}") for one in row["groups"]]
        there = {one["group"] for one in row["groups"]}
        others = [one for one in row.get("known_groups") or () if one["id"] not in there]
        lines = [f"People   {dict(WAYS)[way['people']]}", f"Groups   {dict(WAYS)[way['groups']]}", f"Ask before each message   {'on' if way.get('each') else 'off'}",
                 *(f"[x] {label}" for _, _, label in listed), *(f"[ ] {one.get('name') or one['id']}" for one in others)]
        picked = await views.choose("Who comes in", lines, current=at, hint="↑↓ move · Enter change · Esc back")
        if picked is None:
            return
        at = picked
        if picked < 2:
            what = ("people", "groups")[picked]
            which = await views.choose(what.capitalize(), [label for _, label in WAYS], current=[name for name, _ in WAYS].index(way[what]))
            if which is not None:
                await _decide(client, account, "admission", {what: WAYS[which][0]})
        elif picked == 2:
            await _decide(client, account, "admission", {"each": not way.get("each")})
        elif picked - 3 < len(listed):
            what, one, label = listed[picked - 3]
            hears = [] if what == "people" else [("all", "All messages"), ("addressed", "Mentions only")]
            action = await _menu(one["name"], "", [*hears, ("remove", "Admit no more")])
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
        found = await _wait("Reading", lambda: client.get("consent"))
        own = next(one for one in found["objects"] if one["object"] == f"/App/{account}")
        names = list(own["programs"])
        picked = await views.choose("What the agent may do", [f"{rule_name({'program': name}):<34} {RULES[own['programs'][name]]}" for name in names], current=at, hint="↑↓ move · Enter change · Esc back")
        if picked is None:
            return
        at = picked
        await _decide(client, account, WITHDRAW if own["programs"][names[picked]] != "nobody" else ALLOW, {"program": names[picked]})


async def _account(client, channels, row, key, note):
    kind = next((kind for kind in channels.get("kinds") or () if kind["kind"] == row.get("kind")), {})
    account, off = row["account"], row.get("state") in ("disconnected", "not connected")
    fields = [field for field in kind.get("fields") or () if not field.get("at_first")]
    if key in ("t", "x"):
        action = {"t": "test", "x": "remove"}[key]
    else:
        about = "\n".join([f"state    {state_of(row)}", *([f"reason   {row['reason']}"] if row.get("reason") else []), *[f"{name:<8} {value}" for name, value in (row.get("values") or {}).items()]])
        action = await _menu(f"{row.get('title') or account}", about, [
            *([("connect", "Connect")] if off else [("test", "Test it")]), *([("who", "Who comes in")] if row.get("speaks") else []), ("rules", "What the agent may do"),
            *([("set", "Change a value")] if fields and not off else []), *([] if off else [("disconnect", "Disconnect")]), ("remove", "Remove")])
    if action == "test":
        result = (await _wait(f"Testing {account}", lambda: client.post("channels", {"action": "test", "account": account})))["result"]
        await views.read(f"{account} answers", "\n".join(f"{name:<8} {value}" for name, value in result.items()))
    elif action == "connect":
        values = {}
        for field in [field for field in kind.get("fields") or () if field.get("kind") == "secret"]:
            if (value := await _field(field, None)) is None:
                return
            if value:
                values[field["id"]] = value
        await _wait("Connecting", lambda: client.post("channels", {"action": "add", "kind": row["kind"], "account": account, "values": values}))
        await _login(client, account, kind)
    elif action == "who":
        await _who(client, account)
    elif action == "rules":
        await _rules(client, account)
    elif action == "set":
        which = await views.choose("Change which value", [f"{en(field.get('label')) or field['id']:<32} "
                                                          f"{(row.get('values') or {}).get(field['id'], '')}" for field in fields])
        if which is None:
            return
        value = await _field(fields[which], (row.get("values") or {}).get(fields[which]["id"]))
        if value is not None:
            await _wait("Saving", lambda: client.post("channels", {"action": "set", "account": account,
                                                                    "values": {fields[which]["id"]: value}}))
    elif action == "disconnect":
        await _wait("Disconnecting", lambda: client.post("channels", {"action": "disconnect", "account": account}))
        note(f"disconnected {account}")
    elif action == "remove" and await views.confirm(f"Remove {account} from {client.identity}? Everything in it is gone, and that cannot be undone.", yes="Remove"):
        await _wait("Removing", lambda: client.post("channels", {"action": "remove", "account": account}))
        note(f"removed {account}")


# -- MCP servers ---------------------------------------------------------------------------

async def _add_from_directory(host, note):
    """Add a server of the directory: what it asks for, then its sign-in in the browser."""
    found = await _wait("Reading the directory", lambda: host.get("/api/app/mcp_directory"))
    entries = found.get("chosen") or []
    rows = [f"{entry['title'][:20]:<20} {asks(entry):<14} {entry.get('about') or ''}"
            + (f"  (added as {entry['installed']})" if entry.get("installed") else "") for entry in entries]
    picked = await views.choose("Add an MCP server", rows + ["Search the MCP Registry…"],
                                hint="type to filter · Enter add · Esc back")
    if picked is None:
        return
    if picked == len(entries):
        words = await views.ask("Search the MCP Registry for", hint="Enter search · Esc cancel")
        if not words or not words.strip():
            return
        found = await _wait(f"Searching for {words.strip()}",
                            lambda: host.get("/api/app/mcp_directory?" + urlencode({"q": words.strip()}), timeout=30))
        entries = found.get("registry") or []
        if not entries:
            await views.read("MCP Registry", found.get("problem") or f"Nothing of the MCP Registry matches {words.strip()}.")
            return
        picked = await views.choose(f"MCP Registry · {words.strip()}", [
            f"{entry['title'][:28]:<28} {asks(entry):<14} {entry.get('about') or ''}" for entry in entries],
            hint="type to filter · Enter add · Esc back")
        if picked is None:
            return
    entry = entries[picked]
    if entry.get("installed"):
        note(f"{entry['title']} is added already, as {entry['installed']}")
        return
    command = " ".join([entry["command"], *(entry.get("args") or ())]) if entry.get("command") else ""
    if entry.get("source") == "registry" and command and not await views.confirm(
            f"{entry['title']} runs {command} on this computer", f"Published by {entry.get('by') or 'others'}. Add it?",
            yes="Add it"):
        return
    if entry.get("missing") and not await views.confirm(
            f"{entry['title']} runs here with {entry.get('runs')}, which is not on this computer", "Add it all the same?",
            yes="Add it"):
        return
    values = {}
    for item in entry.get("inputs") or ():
        label = str(item.get("label") or item["name"]) + (f" (get one: {item['get']})" if item.get("get") else "")
        value = await views.ask(label, hint="Enter add · Esc cancel", secret=bool(item.get("secret")))
        if value is None:
            return
        values[item["name"]] = value
    body = {"action": "install", **({"entry": entry} if entry.get("source") == "registry" else {"name": entry["name"]}),
            "values": values, "open": True}
    added = (await _wait(f"Adding {entry['title']}", lambda: host.post("/api/app/mcp", body)))["result"]
    if added.get("sign_in") and not await _signed_in(host, added["name"], entry["title"], added["sign_in"]):
        return
    await _connected(host, added["name"], entry["title"], note)


async def _signed_in(host, name, title, url) -> bool:
    """Wait while the browser (opened by the host) signs in: whether it did."""
    def follow(log):
        log(f"Sign in to {title} in your browser. Not open? {url}")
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
        raise TimeoutError("the sign-in was not finished in 10 minutes")

    done, error = await views.working(f"Signing in to {title}", follow, cancellable=True)
    if error is not None:
        await views.failed(f"Could not sign in to {title}", error)
        return False
    return bool(done)


async def _connected(host, name, title, note):
    """Connect to a server just added or signed in to, and say so."""
    try:
        result = (await _wait(f"Connecting to {title}", lambda: host.post("/api/app/mcp", {"action": "test", "name": name},
                                                                          timeout=180)))["result"]
    except Exception as error:  # noqa: BLE001 - it was added; its row says why it does not answer
        note(f"added {title}, but it did not connect: {error}")
        return
    note(f"connected {title} · {len(result.get('tools') or [])} tools")


async def _add_server(host, client, servers, note):
    """Add a server by hand: its address, the command that starts it, or its JSON."""
    target = await views.ask("Its address (https://…), the command that starts it, or its JSON (a line, or a .json file)",
                             hint="Enter next · Esc cancel")
    if not target or not target.strip():
        return
    target = target.strip()
    if target.startswith(("{", '"')) or (target.endswith(".json") and Path(target).expanduser().is_file()):
        text = target if target.startswith(("{", '"')) else Path(target).expanduser().read_text(encoding="utf-8")
        await _add_json(host, text, note)
        return
    name = await views.ask("A name for it (Enter: named after what it is)", hint="Enter next · Esc cancel")
    if name is None:
        return
    secrets = await views.ask("Environment variables or headers it needs, as NAME=value separated by spaces (optional)",
                              hint="Enter add · Esc cancel")
    if secrets is None:
        return
    pairs = dict(pair.split("=", 1) for pair in split(secrets) if "=" in pair)
    if target.startswith(("http://", "https://")):
        body = {"action": "add", "name": name.strip(), "url": target, **({"headers": pairs} if pairs else {})}
    else:
        command, *args = split(target, posix=False)
        body = {"action": "add", "name": name.strip(), "command": command, "args": args, **({"env": pairs} if pairs else {})}
    added = (await _wait(f"Adding {name.strip() or target}", lambda: host.post("/api/app/mcp", body)))["result"]
    if added.get("auth") and not added["auth"].get("signed_in"):
        begun = (await _wait("Opening the sign-in", lambda: host.post("/api/app/mcp", {
            "action": "signin", "name": added["name"], "open": True})))["result"]
        if not await _signed_in(host, added["name"], added["title"], begun["url"]):
            return
    await _connected(host, added["name"], added["title"], note)


async def _add_json(host, text, note):
    """Add the servers of a JSON configuration, asking for the values it leaves to fill in."""
    found = (await _wait("Reading it", lambda: host.post("/api/app/mcp", {"action": "parse", "json": text})))["result"]
    added, skipped = [], []
    for server in found:
        if server.get("exists"):
            skipped.append(f"{server['name']} (there is one already)")
            continue
        given = {}
        for key in server.get("needs") or ():
            value = await views.ask(f"{server['title']}: {key}", hint="Enter next · Esc skip this one", secret=True)
            if value is None:
                break
            given[key] = value
        if len(given) < len(server.get("needs") or ()):
            skipped.append(server["name"])
            continue
        body = ({"url": server["url"], "headers": {**server.get("headers", {}), **given}} if server.get("url") else
                {"command": server["command"], "args": server.get("args", []), "env": {**server.get("env", {}), **given}})
        await _wait(f"Adding {server['title']}", lambda: host.post("/api/app/mcp", {
            "action": "add", "name": server["name"], "title": server["title"], **body}))
        added.append(server["name"])
    note(f"added {', '.join(added) or 'none'}" + (f" · skipped {', '.join(skipped)}" if skipped else "")
         + (" · t in /mcp tests one" if added else ""))


async def _server(host, row, key, note):
    name, title = row["name"], str(row.get("title") or row["name"])
    if key == "t":
        action = "test"
    elif key == "x":
        action = "remove"
    else:
        stdio = row.get("transport") == "stdio"
        about = "\n".join([f"state     {mcp_state(row)}", f"reached   {row.get('transport')} · {row.get('target')}",
                           f"secrets   {', '.join([*(row.get('env') or ()), *(row.get('headers') or ())]) or 'none'} "
                           "(kept, never shown)"]
                          + ([f"failed    {row['checked'].get('error')}"] if row.get("state") == "failed" else []))
        signs = row.get("auth")
        action = await _menu(title, about, [
            ("test", "Test it: connect and list its tools"),
            *([("signin", "Sign in, in the browser")] if signs and not signs.get("signed_in") else []),
            *([("tools", "Its tools: turn them on or off")] if row.get("tools_all") else []),
            ("edit", "Change it: its name, " + ("command" if stdio else "address") + ", variables or headers"),
            *([("signout", "Sign out")] if signs and signs.get("signed_in") else []),
            ("disable" if row.get("enabled") else "enable", "Turn it off" if row.get("enabled") else "Turn it on"),
            ("remove", "Remove it")])
    if action == "test":
        result = (await views._load(f"Connecting to {name}", lambda: host.post("/api/app/mcp", {"action": "test", "name": name},
                                                                              timeout=180)))["result"]
        tools = result.get("tools") or []
        await views.read(f"{name} answers in {result.get('seconds')} s · {len(tools)} tools",
                         "\n".join(f"{tool['name']:<28} {tool.get('description') or ''}" for tool in tools) or "It offers no tools.")
    elif action == "signin":
        begun = (await _wait("Opening the sign-in", lambda: host.post("/api/app/mcp", {
            "action": "signin", "name": name, "open": True})))["result"]
        if await _signed_in(host, name, title, begun["url"]):
            await _connected(host, name, title, note)
    elif action == "signout":
        await _wait("Signing out", lambda: host.post("/api/app/mcp", {"action": "signout", "name": name}))
        note(f"signed out of {title}")
    elif action == "tools":
        await _tools(host, row)
    elif action == "edit":
        await _edit(host, row, note)
    elif action in ("enable", "disable"):
        await _wait("Saving", lambda: host.post("/api/app/mcp", {"action": action, "name": name}))
    elif action == "remove" and await views.confirm(f"Remove the MCP server {name}?", yes="Yes, remove it"):
        await _wait("Removing", lambda: host.post("/api/app/mcp", {"action": "remove", "name": name}))
        note(f"removed the MCP server {name}")


async def _tools(host, row):
    """A server's tools as its last test listed them, each turned on or off with Enter."""
    tools = (row.get("checked") or {}).get("tools") or []
    off, at = set(row.get("tools_off") or ()), 0
    while True:
        rows = [f"{'on ' if tool['name'] not in off else 'off'}  {tool['name'][:28]:<28} {tool.get('description') or ''}"
                for tool in tools]
        picked = await views.choose(f"Tools of {row.get('title') or row['name']}", rows, current=at,
                                    hint="↑↓ move · Enter on/off · Esc done")
        if picked is None:
            return
        at = picked
        off ^= {tools[picked]["name"]}
        await _wait("Saving", lambda: host.post("/api/app/mcp", {"action": "tools", "name": row["name"], "off": sorted(off)}))


async def _edit(host, row, note):
    """Change a server: what it is called, its address or command, its variables or headers
    (a NAME alone keeps the value kept for it; one left out is dropped). One of the harness's
    own (Gmail, a mailbox) changes only its name and its secrets."""
    stdio, own = row.get("transport") == "stdio", bool(row.get("builtin"))
    title = await views.ask("Its name as shown", default=str(row.get("title") or row["name"]))
    if title is None:
        return
    now = "" if own else row.get("url") if not stdio else join([row.get("command") or "", *(row.get("args") or [])])
    target = "" if own else await views.ask("Its address (https://…), or the command that starts it",
                                            default=str(now or ""))
    if target is None:
        return
    remote = target.strip().startswith(("http://", "https://"))
    kept = row.get("headers") if not stdio else row.get("env")
    secrets = "" if own and not kept else await views.ask(
        ("Headers" if remote else "Environment variables") + " as NAME=value; a NAME alone keeps its value; one left "
        "out is dropped", default=" ".join(kept or []))
    if secrets is None:
        return
    pairs = {}
    for word in split(secrets):
        key, found, value = word.partition("=")
        pairs[key] = value if found else None
    body = {"action": "update", "name": row["name"], "title": title.strip()}
    if target.strip() != str(now or ""):
        if remote:
            body["url"] = target.strip()
        else:
            command, *args = split(target, posix=False)
            body.update(command=command, args=args)
    body["headers" if remote else "env"] = pairs
    await _wait("Saving", lambda: host.post("/api/app/mcp", body))
    note(f"changed {title.strip() or row['name']} · t in /mcp tests it")


# -- external agents -------------------------------------------------------------------------

async def _add_agent(host, client, agents, note):
    how = await views.choose("Add an external agent", ["From the public registry of ACP agents", "A command of your own"])
    if how is None:
        return
    if how == 0:
        listed = [row for row in (await views._load("Reading the registry", lambda: host.get("/api/app/acp?registry=1")))["agents"]
                  if row.get("state") == "available"]
        picked = await views.choose("Which agent", [f"{str(row.get('name') or row['id']):<28} {row.get('version') or ''}"
                                                    for row in listed], empty="Every agent of the registry is connected already.")
        if picked is None:
            return
        name = listed[picked]["id"]
        await views._load(f"Connecting {listed[picked].get('name') or name}", lambda: host.post(
            "/api/app/acp", {"action": "add", "name": name}, timeout=600))
    else:
        name = await views.ask("A name for it", hint="Enter next · Esc cancel")
        command = await views.ask("The command that starts it speaking ACP", hint="Enter add · Esc cancel") if name else None
        if not name or not command:
            return
        await _wait(f"Adding {name}", lambda: host.post("/api/app/acp", {"action": "add", "name": name.strip(),
                                                                          "argv": split(command, posix=False)}))
    note(f"added the external agent {name} · t in /acp tests it; /model makes it the model")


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
        about = "\n".join([f"id        {identifier}", f"from      {row.get('source')}", f"state     {row.get('state')}",
                           f"version   {ver}",
                           f"sign-in   {'signed in' if row.get('signed_in') else row.get('sign_in') or 'unknown'}",
                           f"paid by   {row.get('plan') or '—'}"])
        choices = [("test", "Test")] + ([("update", "Update")] if can_update else []) + [("remove", "Remove")]
        action = await _menu(name, about, choices)
    if action == "test":
        if key == "t" and not await views.confirm(f"Have {name} answer one word?", "The call is made under its own sign-in and plan.",
                                                  yes="Yes, test it"):
            return
        result = (await views._load(f"Asking {name}", lambda: host.post("/api/app/acp", {"action": "test", "id": identifier},
                                                                       timeout=300)))["result"]
        await views.read(f"{name} connected in {result.get('seconds')} s", str(result.get("reply") or ""))
    elif action == "update":
        result = (await views._load(f"Updating {name}", lambda: host.post("/api/app/acp", {"action": "update", "id": identifier},
                                                                         timeout=600)))["result"]
        if result.get("updated"):
            note(f"updated {name} to {result.get('version')}")
        else:
            note(f"{name} is already up to date ({result.get('version') or ''})")
    elif action == "remove" and await views.confirm(f"Remove the external agent {name}?", yes="Yes, remove it"):
        await _wait("Removing", lambda: host.post("/api/app/acp", {"action": "remove", "id": identifier}))
        note(f"removed the external agent {name}")
