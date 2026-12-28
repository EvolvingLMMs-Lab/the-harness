"""What packages can connect, as they declare it, and the accounts of an identity. The agent knows no channel
by name: a channel is a space a package serves (spaces/<kind>.toml: `line`, `entry`) whose
declaration has a [channel] table, and everything a frontend shows or asks, and all that the object of a connection in the
world is made of (`harness_agent.app.connected`), comes from that table and from the vocabulary of the space.

    [channel]
    name = { en = "Example chat", zh = "示例聊天" }     # what the kind is called
    about = { en = "One account of ...", zh = "……" }   # one line under it
    serve = ["--config", "{config}"]                    # the entry's arguments for one account:
                                                        # {config} the account's file, {account},
                                                        # {identity}, and {<id>} of a field

    [[channel.fields]]                                  # what the account needs
    id = "dm"
    kind = "choice"                                     # choice, text, bool or secret
    label = { en = "Private messages from strangers", zh = "陌生人私聊" }
    help = { en = "...", zh = "……" }                    # optional
    default = "pairing"
    choices = [{ value = "pairing", en = "Ask first", zh = "先问" }, ...]
    # a secret (a bot token) is kept with the credentials, never in the account's file, and
    # reaches the entry in the environment variable it names: env = "EXAMPLE_TOKEN"

    [channel.admission]                                 # which fields say who comes in from the beginning; later that is decided in
                                                        # the object of the connection, and the package itself holds nobody back
    way = "dm"                                          # a choice: "pairing", others are asked for; "allowlist" or "off", nobody else; "open", everyone
    people = "senders"                                  # accounts, separated by commas; "*" is everyone
    groups = "rooms"                                    # the same for what the innermost thing of a group is called
    people_like = "U.*"                                 # only those of the field that are like this
    group_as = "group:{}"                               # how the thing is called for what is in the field
    hears = "addressed"                                 # of a group only what is `addressed` is heard, until a participant says otherwise

    [channel.login]                                     # how the account logs in
    text = { en = "Scan the code with ...", zh = "……" } # shown while it waits; {<id>} of a field
    verb = "example.login"                              # optional: asked as the owner while it waits; its result's `qr` (a data:image
                                                        # URL), `url` and `text` are what is shown for this login now
    online = "example.online"                           # the event (data: online) when the account logged in or out, with `user`, what the
                                                        # account is called there, and `reason`; `login` = false if it is refused and not only cut off

    [channel.groups]                                    # left out by a channel without groups
    list = "example.groups"                             # -> {groups: [{group, name}]}: for a frontend, to choose from
    member = "example.membership"                       # the event (data: chat, member: true or false) that the
                                                        # account is in the group now, or no longer

    [channel.messages]                                  # left out if nobody says anything there
    event = "example.message"                           # a message came in (data: chat, message, from, name, addressed, and `blocks`, content blocks
                                                        # as in the Agent Client Protocol in the order they were said, or `text`)
    private = "private:"                                # what the name of a private chat begins with; this if it is left out
    reply = "example.reply"                             # object: the message; args {text}
    send = "example.send"                               # object: the chat; args {text}. With `message` in the
                                                        # result of these two, what the message is called, a
                                                        # later change of it finds it
    media = true                                        # these take `blocks` besides, whatever is no text
    any_case = true                                     # accounts and groups are the same however they are written in capitals
    changed = "example.changed"                         # a message became another (data: chat, message, from if
                                                        # it is known who did it, and change: "edited" with the
                                                        # new text, "withdrawn", or "reaction" with reaction, a
                                                        # text, and removed: true if it is taken back)

    [channel.notifications]                             # what is told besides messages; left out if nothing is
    event = "example.notification"                      # the event, which can be that of the messages; its data say in
    said = ["comment"]                                  # `what` which kind it is, and of these kinds are those that a
                                                        # participant said: they are messages, with the same data.
                                                        # Every other is one of the news of what it is about

    [channel.things.room]                               # a kind of thing there is, by the package's own word. Without any there is one, "chat"
    in = "server"                                       # the kind it is in; that of the connection itself if it is left out
    acts = "example.chat"                               # the type of the vocabulary whose verbs are its programs; `message` is that of a message
    programs = ["example.search"]                       # or these verbs, whatever type they are for
    admits = true                                       # who is let in is a thing of this kind; the innermost if none says so

    [channel.programs."example.file"]                   # more of a verb
    gives = "file"                                      # its result is one more thing, of this kind
    to = "address"                                      # this argument names an account that something is said to
    before = { field = "policy", values = ["auto"] }    # an earlier version had a field for whether the agent may do this: with these values of it it may

What comes says where it is by `in` in its data, the things from the outermost to the innermost, `[{"kind", "id", "name"}]`; without, it is the one `chat`, a thing of the kind `chat`, or of the first if there is none.
All verbs of the vocabulary are programs but those that are named above for the login, the groups and the messages.

An account is one place of an identity (places.json, `channel`: its kind). Its file
channels/<account>.json in the identity's folder is made here with `identity` and the values
of its fields, and the space keeps what it needs there. Earlier versions kept there who came in: `owner` (an account), `paired` (accounts), `groups`
({group: mode}), which goes into the object of the connection once (`before`) and stays in the file as it is.

The host route /api/agent/channels is channels(); harness channels, /channels and
harness.sdk.Agent draw the same steps from the same declarations."""
import re

from harness.sdk import Credentials, Problem, data

from harness_agent.app.admission import ALL, ASK_FIRST, EVERYONE, GROUPS, LISTED, PEOPLE
from harness_agent.memory.state import read, save

PRIVATE = "private:"  # what the name of a private chat begins with, if the channel does not say
THING = "chat"  # the kind of thing there is if the channel says of none
MESSAGE = "message"  # what a message is among the things
WAYS = {"pairing": ASK_FIRST, "allowlist": LISTED, "off": LISTED, "open": EVERYONE}
KINDS_OF_FIELD = ("choice", "text", "bool", "secret")
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
# Where channels come from, told wherever none is installed.
FROM = {"en": "Channels come from packages. None is installed: install one that provides a channel "
              "(the-harness list --available lists the registry's packages; the-harness install NAME installs one).",
        "zh": "渠道由扩展包提供。现在一个都没有安装：安装一个提供渠道的扩展包"
              "（the-harness list --available 列出可安装的包，the-harness install 名字 安装）。"}


def words(value, fallback="") -> dict:
    """A text in both languages ({en, zh}) from what a declaration gives: a table with one or
    both, or one string for both."""
    if isinstance(value, dict):
        en = str(value.get("en") or value.get("zh") or fallback)
        return {"en": en, "zh": str(value.get("zh") or en)}
    text = str(value) if value not in (None, "") else str(fallback)
    return {"en": text, "zh": text}


def _verb(table, key, where, problems, required=False):
    value = (table or {}).get(key)
    if value in (None, ""):
        if required:
            problems.append(f"{where}.{key} is missing")
        return None
    if not isinstance(value, str):
        problems.append(f"{where}.{key} is a verb or event name")
        return None
    return value


def checked(kind: str, package: str, space: dict) -> dict:
    """The declaration of the channel `kind` as every frontend reads it, from its space's
    declaration; a ValueError says what in it does not read."""
    table = space.get("channel")
    if not isinstance(table, dict):
        raise ValueError("no [channel] table")
    problems = []
    fields = []
    for row in table.get("fields") or ():
        if not isinstance(row, dict) or not NAME.fullmatch(str(row.get("id") or "")):
            problems.append("a field needs an id of lowercase letters, digits and _")
            continue
        field_kind = row.get("kind", "text")
        if field_kind not in KINDS_OF_FIELD:
            problems.append(f"field {row['id']}: kind is one of {', '.join(KINDS_OF_FIELD)}")
            continue
        field = {"id": row["id"], "kind": field_kind, "label": words(row.get("label"), row["id"]),
                 "help": words(row.get("help")), "default": row.get("default"),
                 "required": bool(row.get("required", False))}
        if field_kind == "choice":
            choices = [{"value": choice.get("value"), **words(choice, choice.get("value"))}
                       for choice in row.get("choices") or () if isinstance(choice, dict) and "value" in choice]
            if not choices:
                problems.append(f"field {row['id']}: a choice needs choices")
                continue
            field["choices"] = choices
            if field["default"] is None:
                field["default"] = choices[0]["value"]
        if field_kind == "secret":
            if not isinstance(row.get("env"), str) or not row["env"].isidentifier():
                problems.append(f"field {row['id']}: a secret names the environment variable it reaches the "
                                "space in (env)")
                continue
            field["env"] = row["env"]
            field["default"] = None
        fields.append(field)
    names = {field["id"] for field in fields if field["kind"] != "secret"} | {"config", "account", "identity"}
    serve = table.get("serve", ["--config", "{config}"])
    if not isinstance(serve, list) or any(not isinstance(word, str) for word in serve):
        problems.append("serve is the list of the entry's arguments")
        serve = []
    for word in serve:
        for name in PLACEHOLDER.findall(word):
            if name not in names:
                problems.append(f"serve names {{{name}}}, which is no field of it")
    def part(name):
        return table[name] if isinstance(table.get(name), dict) else None

    login, groups, messages, admission = part("login") or {}, part("groups"), part("messages"), part("admission") or {}
    ids = {field["id"]: field for field in fields}
    for name in ("way", "people", "groups"):
        if admission.get(name) is not None and admission[name] not in ids:
            problems.append(f"admission.{name} names {admission[name]!r}, which is no field of it")
    if "way" in admission and set(choice["value"] for choice in (ids.get(admission["way"]) or {}).get("choices", ())) - set(WAYS):
        problems.append(f"the choices of admission.way are among {', '.join(WAYS)}")
    found = {
        "kind": kind, "package": package, "name": words(table.get("name"), kind),
        "about": words(table.get("about"), space.get("line") or ""), "serve": list(serve), "fields": fields,
        "login": {"text": words(login.get("text")), "verb": _verb(login, "verb", "login", problems),
                  "online": _verb(login, "online", "login", problems)},
        "admission": {name: admission[name] for name in ("way", "people", "groups", "people_like", "group_like", "group_as", "hears") if admission.get(name)},
        "groups": None, "messages": None, "notifications": None,
    }
    if messages is not None:
        found["messages"] = {"event": _verb(messages, "event", "messages", problems, required=True)} | {
            name: _verb(messages, name, "messages", problems) for name in ("reply", "send", "changed")} | {
            "private": _verb(messages, "private", "messages", problems) or PRIVATE, "media": bool(messages.get("media")), "any_case": bool(messages.get("any_case"))}
    if (notifications := part("notifications")) is not None:
        said = notifications.get("said", [])
        if not isinstance(said, list) or any(not isinstance(what, str) for what in said):
            problems.append("notifications.said is the list of the kinds that a participant said")
            said = []
        found["notifications"] = {"event": _verb(notifications, "event", "notifications", problems, required=True), "said": list(said)}
    if found["messages"] is None and found["notifications"] is None:
        problems.append("messages.event is missing")
    if groups is not None:
        found["groups"] = {"list": _verb(groups, "list", "groups", problems), "member": _verb(groups, "member", "groups", problems)}
    things = {name: one for name, one in (part("things") or {}).items() if isinstance(one, dict)} or {THING: {}}
    for name, one in things.items():
        if one.get("in") is not None and one["in"] not in things:
            problems.append(f"things.{name} is in {one['in']!r}, which is no thing of it")
    found["things"] = {name: {"in": one.get("in"), "acts": one.get("acts"), "programs": list(one.get("programs") or ()), "admits": bool(one.get("admits"))} for name, one in things.items()}
    found["programs"] = {name: dict(one) for name, one in (part("programs") or {}).items() if isinstance(one, dict)}
    said = {admission[name] for name in ("way", "people", "groups") if admission.get(name)}
    for field in fields:  # what says only how it is at first is nothing to change later, when the object of the connection has it
        field["at_first"] = field["id"] in said and not any(field["id"] in PLACEHOLDER.findall(word) for word in serve)
    if problems:
        raise ValueError("; ".join(problems))
    return found


def spoken_in(declaration) -> str:
    """The kind of thing that something is said in if nothing says which."""
    kinds = [name for name in declaration["things"] if name != MESSAGE]
    return THING if THING in kinds or not kinds else kinds[0]


def current(life, row) -> dict:
    """What places.json has of an account, with the arguments that its package takes now."""
    declaration = declared(row.get("channel")) if row.get("serve") and row.get("channel") else None
    return row if declaration is None else {**row, "serve": _serve(declaration, row["id"], life.identity.id, row["config"], row.get("values") or {})}


def for_the_world(declaration, vocabulary=None) -> dict:
    """What the object of a connection is told that there is (`app.connected`). Without the vocabulary of the space, before it was entered, it has no programs of it yet."""
    messages, things = declaration["messages"], declaration["things"]
    own = {(declaration["groups"] or {}).get("list"), declaration["login"]["verb"], *((messages or {}).get(name) for name in ("send", "reply"))}
    programs: dict = {}
    for verb, one in ((vocabulary or {}).get("verbs") or {}).items():
        if verb in own:
            continue
        of = next((name for name, thing in things.items() if verb in thing["programs"]), None) or \
            next((name for name, thing in things.items() if one.get("object") and thing["acts"] == one["object"]), "")
        more = declaration["programs"].get(verb) or {}
        programs.setdefault(of, {})[verb.partition(".")[2] or verb] = {
            "verb": verb, "effect": one.get("effect") or "change", "about": str(one.get("line") or ""), "takes": taken(one.get("params"))} | {
            name: more[name] for name in ("gives", "to") if more.get(name)}
    speaks = {} if messages is None else {"messages": {
        "send": bool(messages["send"]), "reply": bool(messages["reply"]), "private": messages["private"], "any_case": messages["any_case"], "kind": spoken_in(declaration)} | (
            {"hears": declaration["admission"]["hears"]} if declaration["admission"].get("hears") else {})}
    return {"things": {name: {"in": one["in"]} for name, one in things.items() if name != MESSAGE}, "programs": programs} | speaks


def taken(schema) -> dict:
    """What a program takes, as programs say it, from a JSON schema of named values."""
    schema = schema if isinstance(schema, dict) else {}
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    return {name: {"required": name in (schema.get("required") or ()), "about": _about(one if isinstance(one, dict) else {})} for name, one in properties.items()}


def _about(one) -> str:
    said = " ".join(str(one.get("description") or "").split())
    limits = {"enum": "one of {}", "minimum": "at least {}", "maximum": "at most {}", "maxLength": "of at most {} characters"}
    kind = one.get("type") if isinstance(one.get("type"), str) else None
    parts = [{"string": "text", "integer": "a whole number", "number": "a number", "boolean": "true or false", "array": "a list", "object": "named fields"}.get(kind)] + [
        how.format(", ".join(map(str, one[name])) if isinstance(one[name], list) else one[name]) for name, how in limits.items() if name in one]
    if kind in ("array", "object") and (one.get("items") or one.get("properties")):
        import json

        parts.append("as in " + json.dumps(one.get("items") or one["properties"], ensure_ascii=False)[:500])
    return "; ".join(filter(None, (said, ", ".join(filter(None, parts))))) or "any value"


def admitted_by(declaration, values) -> tuple[dict, dict]:
    """How it is decided who comes in, and who does, by the values that a participant gave when an account is connected."""
    rule, ways, lists = declaration["admission"], {PEOPLE: ASK_FIRST, GROUPS: ASK_FIRST}, {PEOPLE: [], GROUPS: []}
    if rule.get("way"):
        ways[PEOPLE] = WAYS.get(values.get(rule["way"]), ASK_FIRST)
    any_case = bool((declaration["messages"] or {}).get("any_case"))
    for what, like in ((PEOPLE, "people_like"), (GROUPS, "group_like")):
        for one in re.split(r"[\s,]+", str(values.get(rule.get(what)) or "")):
            if one == "*":
                ways[what] = EVERYONE
            elif one and re.fullmatch(rule.get(like) or ".*", one):
                one = one.lower() if any_case else one
                lists[what].append(one if what == PEOPLE else {"group": str(rule.get("group_as") or "{}").replace("{}", one)})
    return ways, lists


def before(declaration, values, config, owner=None) -> tuple[dict, dict]:
    """The same of an account that an earlier version had connected, whose package held back whom it did not know: it was asked for people if that was chosen, and for no group."""
    ways, lists = admitted_by(declaration, {**(values or {}), **{name: value for name, value in config.items() if isinstance(value, str)}})
    rule = declaration["admission"]
    if not rule:  # it held nobody back
        return {PEOPLE: EVERYONE, GROUPS: EVERYONE}, lists
    if not rule.get("way") and ways[PEOPLE] != EVERYONE:
        ways[PEOPLE] = LISTED
    if ways[GROUPS] != EVERYONE:
        ways[GROUPS] = LISTED
    people = [str(one) for one in (config.get("owner") or owner, *(config.get("paired") or ())) if one]
    lists[PEOPLE] += [one for one in dict.fromkeys(people) if one not in lists[PEOPLE]]
    groups = config.get("groups") if isinstance(config.get("groups"), dict) else {}
    lists[GROUPS] += [{"group": f"group:{group}", "hears": ALL, "mark": mode} for group, mode in groups.items()]
    return ways, lists


def kinds() -> tuple:
    """({kind: declaration}, {kind: why its declaration does not read}) of the channels the
    enabled packages provide. Nothing is cached: a package installed a moment ago is there."""
    from harness.sdk import served_spaces

    found, problems = {}, {}
    for name, (package, space) in sorted(served_spaces().items()):
        if "channel" not in space or not space.get("entry"):
            continue
        try:
            found[name] = checked(name, package.name, space)
        except ValueError as error:
            problems[name] = f"the package {package.name} declares the channel {name} in a way that does not read: {error}"
    return found, problems


def declared(kind):
    """The declaration of the channel `kind`, or None when no enabled package provides it."""
    return kinds()[0].get(kind)


def _declaration(kind) -> dict:
    found, problems = kinds()
    if kind in found:
        return found[kind]
    if kind in problems:
        raise Problem(problems[kind], "update the package that provides it (the-harness install --update)",
                      code="channel_declaration")
    have = ", ".join(sorted(found))
    raise Problem(f"no installed package provides a channel called {kind!r}",
                  (f"the installed ones are {have}; " if have else "") + "the-harness install NAME installs a package "
                  "that provides one (the-harness list --available lists them)", code="no_channel_kind")


def render(text: str, values: dict) -> str:
    """`text` with {name} taken from `values` (a name it does not have stays as it is)."""
    return PLACEHOLDER.sub(lambda match: str(values[match[1]]) if match[1] in values else match[0], str(text))


def _values(declaration, given, *, complete=True) -> tuple:
    """(values, secrets) of an account's fields from what was given: each checked against
    its field; with `complete`, the defaults for the rest and an error for a required one
    that is missing."""
    given = dict(given or {})
    fields = {field["id"]: field for field in declaration["fields"]}
    unknown = sorted(set(given) - set(fields))
    if unknown:
        raise Problem(f"{declaration['name']['en']} has no field {unknown[0]!r}",
                      "its fields are " + (", ".join(fields) or "none"), code="no_field")
    values, secrets = {}, {}
    for name, field in fields.items():
        value = given.get(name)
        if value in (None, ""):
            if not complete and name not in given:
                continue
            value = field["default"]
        if value in (None, ""):
            if field["required"] and complete:
                raise Problem(f"{field['label']['en']} is needed", f"give a value for the field {name}", code="field_required")
            continue
        if field["kind"] == "choice":
            allowed = [choice["value"] for choice in field["choices"]]
            if value not in allowed:
                raise Problem(f"{field['label']['en']} is one of {', '.join(map(str, allowed))}", f"not {value!r}",
                              code="field_choice")
        elif field["kind"] == "bool":
            if isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            value = bool(value)
        else:
            value = str(value).strip()
        (secrets if field["kind"] == "secret" else values)[name] = value
    return values, secrets


def _secret_name(account, field) -> str:
    return "HARNESS_CHANNEL_" + re.sub(r"[^A-Z0-9]", "_", f"{account}_{field}".upper())


def _serve(declaration, account, identity, config, values) -> list:
    defaults = {field["id"]: "" for field in declaration["fields"] if field["kind"] != "secret"}
    known = {**defaults, **values, "config": config, "account": account, "identity": identity}
    return [declaration["kind"], *(render(word, known) for word in declaration["serve"])]


def accounts(life) -> list:
    from harness_agent.places import places as places_module

    return [row for row in places_module.load(life.identity) if row.get("channel")]


def _row(life, account) -> dict:
    row = next((row for row in accounts(life) if row["id"] == account), None)
    if row is None:
        raise Problem(f"no channel account {account!r} on identity {life.identity.id}",
                      "the-harness channels lists the accounts", code="no_account")
    return row


def _keep_secrets(declaration, account, secrets, kept=None) -> dict:
    """The credentials of an account by the variable each reaches the space in; the new ones are kept now."""
    kept = dict(kept or {})
    for name, value in secrets.items():
        field = next(field for field in declaration["fields"] if field["id"] == name)
        Credentials(data()).keep(_secret_name(account, name), value)
        kept[field["env"]] = _secret_name(account, name)
    return kept


def _forget_secrets(row) -> None:
    for name in (row.get("secrets") or {}).values():
        Credentials(data()).keep(name, None)


def lacking(declaration, values, kept) -> list:
    """The labels of what an account needs and does not have."""
    return [field["label"]["en"] for field in declaration["fields"] if field["required"] and (
        field["env"] not in kept if field["kind"] == "secret" else values.get(field["id"]) in (None, ""))]


def row_of(life, account, declaration, values, kept, *, title=None, address=None) -> dict:
    """What places.json has of an account."""
    config = f"channels/{account}.json"
    return {"id": account, "kind": "space", "title": str(title or declaration["name"]["en"]), "channel": declaration["kind"], "config": config, "values": values,
            **({"secrets": kept} if kept else {}), **({"address": address} if address else {"serve": _serve(declaration, account, life.identity.id, config, values)})}


def write_config(life, row, values) -> None:
    path = life.identity.directory / row["config"]
    save(path, {**read(path, {}), "identity": life.identity.id, **values})


def add(life, event, body) -> dict:
    """Connect an account of the kind `kind`, with the values of its fields: its secrets are kept, its file is made, and the App is told that the person installed it.
    With `account`, that of one which was disconnected or not connected, it is that one again."""
    from harness_agent.app.installing import INSTALL
    from harness_agent.places import places as places_module

    again = body.get("account")
    if again:
        there = next((one for one in life.connected.rows() if one["account"] == again), None)
        if there is None:
            raise Problem(f"no connection {again!r}", "the-harness channels lists them", code="no_account")
        if there["state"] == life.connected.TO_ENTER:
            raise Problem(f"{again} is not connected yet: {there['reason']}", "the-harness channels remove ACCOUNT takes it back", code="stopped")
        kind = there["kind"]
    else:
        kind = str(body.get("kind") or "")
    declaration = _declaration(kind)
    old = next((row for row in accounts(life) if row["id"] == again), {}) if again else {}
    known = {name: value for name, value in (there["values"] if again else {}).items() if name in {field["id"] for field in declaration["fields"]}}  # as its object has them
    values, secrets = _values(declaration, {**known, **(body.get("values") or {})}, complete=False)
    values = {**{field["id"]: field["default"] for field in declaration["fields"] if field["default"] not in (None, "") and field["kind"] != "secret"}, **values}
    missing = [one for one in lacking(declaration, values, old.get("secrets") or {}) if one not in [field["label"]["en"] for field in declaration["fields"] if field["id"] in secrets]]
    if missing:
        raise Problem(f"{missing[0]} is needed", "give a value for it", code="field_required")
    account = again or life.connected.free_name(kind)
    kept = _keep_secrets(declaration, account, secrets, old.get("secrets"))
    row = row_of(life, account, declaration, values, kept, title=body.get("title") or old.get("title"), address=body.get("address") or old.get("address"))
    write_config(life, row, values)
    places_module.put(life.identity, row)
    ways, lists = admitted_by(declaration, values)
    content = {"connection": f"/App/{account}", "settings": values} if again else {
        "what": kind, "name": account, "title": row["title"], "settings": values, "declared": for_the_world(declaration), "admission": ways, "admitted": lists}
    became = event("App", INSTALL, content=content)
    if not life.connected.enters(became):
        if not again:
            places_module.remove(life.identity, account)
            _forget_secrets(row)
        raise Problem(f"it was not connected: {became.reason}", code="not_entered")
    return {"account": account, "kind": kind} | life.connected.waits(became)


def change(life, event, account, given) -> dict:
    """Change the values of an account's fields: its secrets are kept now, and the App is told of the others, which has the space read them."""
    from harness_agent.app.connected import SETTINGS
    from harness_agent.places import places as places_module

    row = _row(life, account)
    declaration = _declaration(row["channel"])
    if decided := [field["label"]["en"] for field in declaration["fields"] if field["at_first"] and field["id"] in (given or {})]:
        raise Problem(f"{decided[0]} says only how it is when the account is connected", "who comes in is decided in Settings › Channels, or /channels in the terminal chat", code="field_at_first")
    values, secrets = _values(declaration, given, complete=False)
    cleared = {name for name, value in (given or {}).items() if value in (None, "") and any(
        field["id"] == name and not field["required"] and field["kind"] != "secret" and field["default"] in (None, "") for field in declaration["fields"])}
    merged = {**{name: value for name, value in (row.get("values") or {}).items() if name not in cleared}, **values}
    kept = _keep_secrets(declaration, account, secrets, row.get("secrets"))
    if secrets:
        places_module.put(life.identity, {**row, "secrets": kept})
    if merged != (row.get("values") or {}):
        became = event(account, SETTINGS, content={"settings": merged})
        if not life.connected.enters(became):
            raise Problem(f"the settings are as they were: {became.reason}", code="not_entered")
    elif secrets and account not in life.connected.waiting():  # one that waits to enter is started then, with these
        life.connected.start_again(account)
    return {"account": account, "values": merged}


def settle(life, account, values) -> None:
    """The space of an account has these values from now on, and starts again to read them."""
    from harness_agent.places import places as places_module

    row = _row(life, account)
    declaration = _declaration(row["channel"])
    path = life.identity.directory / row["config"]
    gone = {field["id"] for field in declaration["fields"]} - set(values)
    save(path, {**{name: value for name, value in read(path, {}).items() if name not in gone}, **values})
    row = {**row, "values": values} | ({"serve": _serve(declaration, account, life.identity.id, row["config"], values)} if row.get("serve") else {})
    places_module.put(life.identity, row)
    life.connected.start_again(account)


def cut(life, account) -> None:
    """Nothing connects an account any more, and its secrets are gone. What was set stays, for when it is connected again."""
    from harness_agent.places import places as places_module

    if (row := next((row for row in accounts(life) if row["id"] == account), None)) is not None:
        _forget_secrets(row)
        places_module.put(life.identity, {name: value for name, value in row.items() if name != "secrets"} | {"disconnected": True})


def forget(life, account) -> None:
    """Nothing of an account is left outside the world."""
    from harness_agent.places import places as places_module

    row = next((row for row in accounts(life) if row["id"] == account), None)
    if row is not None:
        _forget_secrets(row)
        if row.get("config"):
            (life.identity.directory / row["config"]).unlink(missing_ok=True)
        places_module.remove(life.identity, account)


def _key(life):
    try:
        import base64
        from agent_space.identity import KeyPair

        stored = read(life.identity.root / ".keys" / f"{life.identity.id}.json", None)
        return KeyPair(base64.b64decode(stored["seed"])) if stored else None
    except Exception:
        return None


def owner_act(life, account, verb, args):
    """What a frontend asks of a channel for itself, such as which groups there are, or what its login shows: done through
    the host as the account's owner, the identity's own key. The verb's result."""
    _row(life, account)
    place = life.places.get(account)
    environment = getattr(place, "environment", None)
    if environment is None or not getattr(place, "online", False):
        raise Problem(f"channel {account} is not connected yet", "it starts with the session host; the-harness channels "
                      "shows when it is there", code="channel_offline")
    from harness.sdk import SpaceEnvironment

    owner = SpaceEnvironment.connect(environment.address, key=_key(life), role="owner", timeout=30)
    try:
        outcome = owner.participant.act(verb, None, args, id=owner.next_id(), timeout=30)
    finally:
        owner.close()
    end = getattr(outcome.end, "value", outcome.end)
    if end != "done":
        reason = outcome.reason
        why = getattr(reason, "text", None) or getattr(reason, "code", None) or reason
        raise Problem(f"{verb} ended {end}: {why}", code="channel_refused")
    return outcome.result


def test(life, account) -> dict:
    """Whether a connection works now. {account, ok, state}; a Problem says what is missing."""
    row = next((row for row in rows(life, account)), None)
    if row is None:
        raise Problem(f"no channel account {account!r} on identity {life.identity.id}", "the-harness channels lists the accounts", code="no_account")
    if row["state"] == "connected" and row["online"]:
        return {"account": account, "ok": True, "state": row["state"], "groups": len(row["groups"])}
    if row["state"] == "unavailable":
        raise Problem(row.get("problem") or f"{account} cannot run", "install the package that provides its channel", code="no_channel_kind")
    if row["state"] == life.connected.TO_ENTER:
        raise Problem(f"{account} is {row['state']}: {row['reason']}", "the-harness agent about says why it is stopped", code="stopped")
    raise Problem(f"{account} is {row['state'] if row['state'] != 'connected' else 'cut off'}" + (f": {row['reason']}" if row.get("reason") else ""),
                  ((row.get("login") or {}).get("text") or {}).get("en") or f"its log is logs/place-{account}.log in the identity's folder", code="channel_offline")


def rows(life, account=None) -> list:
    """The identity's connections, as their objects have them (`LifeConnected.rows`), with what a frontend shows for the login of one that is not connected. One asked for by name also has the groups there
    are, `known_groups`."""
    listed = []
    for item in life.connected.rows():
        if account and item["account"] != account:
            continue
        listed.append(item)
        declaration = item.pop("declaration")
        if declaration is None:
            item.update(state="unavailable", problem=f"no installed package provides the channel {item['kind']}")
            continue
        login = declaration.get("login") or {"text": words(None), "verb": None}
        item["values"] = {name: value for name, value in item["values"].items() if name not in {field["id"] for field in declaration.get("fields") or () if field.get("at_first")}}
        item["login"] = {"text": {key: render(text, item["values"]) for key, text in login["text"].items()}}
        if not account or not item["online"]:
            continue
        if (declaration.get("groups") or {}).get("list"):
            try:
                found = (owner_act(life, item["account"], declaration["groups"]["list"], {}) or {}).get("groups") or []
                item["known_groups"] = [{"id": f"group:{group.get('group')}", "name": group.get("name")} for group in found]
            except (ValueError, OSError, RuntimeError):
                pass
        if item["state"] != "connected" and login["verb"]:
            try:
                shown = owner_act(life, item["account"], login["verb"], {}) or {}
                # What the channel shows for this login now: a code to scan, a link, a line.
                item["login"].update({key: str(shown[key]) for key in ("qr", "url") if shown.get(key)})
                if shown.get("text"):
                    item["login"]["now"] = str(shown["text"])
            except (ValueError, OSError, RuntimeError):
                pass
    return listed


def channels(server, body):
    """GET {account}: the kinds of channel the installed packages declare (`kinds`; `from`: where channels come from, for when there is none), `mcp`, what else can be connected, and
    the identity's connections (`channels`: account, object: its path, kind, title, state, reason, values, admission, people, groups, asking). POST {action: add | set | disconnect | remove | test, ...}: `result` is what it
    gave. Who comes in and who may do what there is decided by the route `consent`."""
    from harness_agent.app.connected import DISCONNECT
    from harness_agent.app.installing import REMOVE
    from harness_agent.host import _life, _one, _service
    from harness_agent.runtime.world_exchange import USER

    life = _life(server, body)
    action, account, result = _one(body.get("action")), _one(body.get("account")), None

    def event(component, kind, **fields):
        return _service(server).exchange.event(USER, life.identity.id, component, kind, **fields)

    if action == "add":
        result = life.connected.add_server(event, body) if str(body.get("kind") or "").startswith(life.connected.SERVER) else add(life, event, body)
        account = result["account"]
    elif action == "set":
        result = change(life, event, account, body.get("values"))
    elif action in (DISCONNECT, REMOVE):
        if account not in [row["account"] for row in life.connected.rows()]:
            raise Problem(f"no channel account {account!r} on identity {life.identity.id}", "the-harness channels lists the accounts", code="no_account")
        if action == REMOVE and life.connected.take_back(account):  # it was connected while the world is stopped, and has not entered
            result = {"removed": account}
        elif account not in life.connected.names():
            raise Problem(f"{account} is not connected yet: {life.why_waiting()}", "the-harness channels remove ACCOUNT takes it back", code="stopped")
        else:
            became = event("App", action, object=f"/App/{account}")
            if not life.connected.enters(became):
                raise Problem(f"{account} is as it was: {became.reason}", code="not_entered")
            result = {f"{action}ed" if action == DISCONNECT else "removed": account} | life.connected.waits(became)
        account = None if action == REMOVE else account
    elif action == "test":
        result = test(life, account)
    elif action:
        raise Problem(f"no channel action {action!r}", "the actions are add, set, disconnect, remove and test", code="no_action")
    found, problems = kinds()
    return {"identity": life.identity.id, "kinds": list(found.values()), "problems": problems, "from": FROM, "mcp": life.connected.servers(),
            "channels": rows(life, account), **({"result": result} if result is not None else {}),
            **({"account": account} if action == "add" else {})}
