"""The agent's entries in the command line and in Python, over the session host: what the app,
the terminal chat (/calendar, /channels, /library, /usage) and these show is one life, read
and changed through the host's /api/agent routes, never through the files the life owns.

    harness calendar [list] [--from ISO] [--to ISO]     a week: what it did, who, the outcome
    harness calendar add TITLE --at TIME [--until TIME] [--kind KIND] [--repeat daily|weekly]
    harness calendar update ID [--title T] [--at TIME] [--until TIME | --no-until] [--kind KIND]
    harness calendar move ID --at TIME [--until TIME]
    harness calendar remove ID
    harness calendar restore [ID]                       put back what was removed (default: the last)
    harness channels [list]                             the channel accounts and who asks to come in
    harness channels kinds                              the kinds the installed packages provide
    harness channels add KIND [--FIELD VALUE ...]       or an account that was disconnected
    harness channels set ACCOUNT --FIELD VALUE ...      change an account's settings
    harness channels who ACCOUNT                        who comes in there
    harness channels disconnect|remove ACCOUNT
    harness channels test ACCOUNT                       whether the account works now
    harness library tree | memory                       (the core's harness library)

Each acts on --identity, else the current identity, else the only one; a terminal is asked
when several are left, a script fails. The same calls are harness.sdk.Agent's methods
(sdk.py). A channel is whatever an installed package declares (channels.py): its kinds, the
fields each asks for and the steps of connecting an account are read from the declarations,
and no channel is named here."""
import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from harness.sdk import agent_text, requests, spending, workspaces
from harness.sdk import word as called
from harness_agent.memory import state
from harness_agent.places.channels import channels  # noqa: F401  (the host route /api/agent/channels)
from harness_agent.memory.state import IdentityError


# The mark of an outcome, as the terminal chat draws it.
MARKS = {"done": "✓", "refused": "⊘", "failed": "✗", "unknown": "?", "cancelled": "–", "waiting": "●"}


# -- the client: one identity's routes on the session host ------------------------------------

def connect():
    """The session host of this user, started when none runs (harness.sdk.Host)."""
    from harness.sdk import Host

    return Host.connect()


def make(name: str, body: dict) -> dict:
    """What the route `/api/agent/<name>` gives that makes an agent. The session host does it, so the agent lives at once; if none runs, and none is needed for what is asked, this process
    does it by the same route, and the agent lives when a host starts."""
    from harness.sdk import Host

    if (host := Host.connect(start=bool(body.get("workspace")))) is not None:
        return host.post(f"/api/agent/{name}", body, 120)
    from harness_agent.host import api

    return api[name](None, body)


class Client:
    """The /api/agent routes for one identity."""

    def __init__(self, identity: str, host=None):
        self.identity = identity
        self.host = host or connect()

    def get(self, name, **query) -> dict:
        given = {key: value for key, value in {"identity": self.identity, **query}.items() if value not in (None, "")}
        return self.host.get(f"/api/agent/{name}?{urlencode(given)}")

    def post(self, name, body=None, timeout=None) -> dict:
        return self.host.post(f"/api/agent/{name}", {"identity": self.identity, **(body or {})}, timeout)

    # One to one with the commands (and harness.sdk.Agent).

    def chats(self, q=None) -> list:
        return self.get("chats", q=q)["chats"]

    def choose_model(self, model=None, effort=None, model_options=None) -> list:
        return self.post("chats", {"action": "model", "model": model, "effort": effort, "model_options": model_options})["chats"]

    def chat(self, chat="main", after=0, about=None, limit=None) -> dict:
        return self.get("chat", chat=chat, after=after or None, about=about, limit=limit)

    def attach(self, path, chat="main") -> dict:
        import base64
        import mimetypes

        file = Path(path).expanduser()
        return self.post("attach", {"chat": chat, "name": file.name,
                                    "type": mimetypes.guess_type(file.name)[0] or "application/octet-stream",
                                    "data": base64.b64encode(file.read_bytes()).decode("ascii")}, timeout=120)

    # `about`: the path of an object, such as a workspace, that the message is about, or that only the messages about are asked for.

    def say(self, text, chat="main", wait=False, timeout=None, files=(), about=None) -> dict:
        said = {"chat": chat, "text": text, **({"about": about} if about else {})}
        if files:
            # Files of this computer go with the message: attached first, then named by where they are.
            sent = self.post("say", {**said, "content": agent_text.content_of(text, [self.attach(path, chat) for path in files])})
            if not wait:
                return sent
            raise ValueError("a message with files is sent without waiting (wait=False); its answer is in the chat")
        if not wait:
            return self.post("say", said)
        seconds = float(timeout or 900)
        return self.post("dialogue", {**said, "timeout": seconds}, timeout=seconds + 30)

    def stop(self, chat="main", about=None) -> dict:
        return self.post("stop", {"chat": chat, **({"about": about} if about else {})})

    def workspaces(self) -> list:
        return self.get("workspaces")["workspaces"]

    def workspace(self, path, limit=None) -> dict:
        return self.get("workspaces", workspace=path, limit=limit)["workspace"]

    def connect_workspace(self, place, title=None) -> dict | None:
        """Its row; None while the world is stopped: it is connected when that goes on."""
        return self.post("workspaces", {"action": "connect", "place": place, "title": title}, timeout=90)["workspace"]

    def disconnect_workspace(self, path) -> dict | None:
        return self.post("workspaces", {"action": "disconnect", "workspace": path})["workspace"]

    def behavior_tree(self) -> list:
        return self.get("behavior_tree")["nodes"]

    def blackboard(self) -> dict:
        return self.get("blackboard")

    def memory(self, text=None, node=None, before=None, limit=None) -> dict:
        return self.get("memory", text=text, node=node, before=before, limit=limit)

    def pause(self) -> dict:
        """Stop its world: what is sent to it enters when it goes on."""
        return self.post("pause")

    def resume(self) -> dict:
        return self.post("resume")

    def usage(self, week=False, range=None, start=None, end=None) -> dict:
        return self.get("usage", week=1 if week else None, range=range, **{"from": start, "to": end})

    def quota(self, **change) -> dict:
        return (self.post("usage", change) if change else self.get("usage"))["quota"]

    def calendar(self, start=None, end=None, q=None) -> dict:
        return self.get("calendar", **{"from": _iso(start), "to": _iso(end)}, q=q)

    def calendar_change(self, action, **fields) -> dict:
        return self.post("calendar", {"action": action, **{k: v for k, v in fields.items() if v is not None}})

    def life(self) -> dict:
        return self.get("life")

    def settings(self) -> dict:
        return self.get("settings")

    def set_setting(self, key, value) -> dict:
        return self.post("settings", {"key": key, "value": value})

    def channels(self, account=None) -> list:
        return self.get("channels", account=account)["channels"]

    def channel_kinds(self) -> dict:
        """{kinds: [declaration], mcp: [declaration], problems, from}: what the installed packages provide, and the servers of tools."""
        found = self.get("channels")
        return {key: found.get(key) for key in ("kinds", "mcp", "problems", "from")}

    def channel(self, action, **fields) -> dict:
        return self.post("channels", {"action": action, **{k: v for k, v in fields.items() if v is not None}})

    def people(self) -> tuple:
        """What it is called, and the identities there are: for who did something (agent_text.participant_text)."""
        identities = self.host.get("/api/agent/identities") or []
        return next((one["name"] for one in identities if one["id"] == self.identity and one.get("name")), self.identity), identities


def _iso(value):
    """A time for the host: ISO as given, seconds or a datetime turned into ISO."""
    from datetime import datetime

    if value is None or isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return datetime.fromtimestamp(float(value)).isoformat()


# -- the command line ------------------------------------------------------------------------

def _common():
    given = argparse.ArgumentParser(add_help=False)
    given.add_argument("--identity", help="the identity (default: the current one, the-harness agent use)")
    given.add_argument("--json", action="store_true", help="print JSON")
    return given


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def _client(args) -> Client:
    name = state.resolve(args.identity, ask=state.terminal_choice if _interactive() else None)
    return Client(name)


def _print(args, value, lines):
    if args.json:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    else:
        print("\n".join(lines))


def _guard(command, run):
    from harness.sdk import UsageError

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a console whose code page lacks ✓ or ›
    from harness.sdk import problems

    try:
        return run()
    except (IdentityError, UsageError, ValueError, KeyError) as error:
        # What was asked for cannot be done as given: exit status 2, as a usage error.
        print(problems.said(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # the host's answer (a Problem with its fix) or the connection
        print(problems.said(error), file=sys.stderr)
        return 1


def clock(seconds) -> str:
    return time.strftime("%H:%M", time.localtime(seconds))


def day_name(seconds) -> str:
    return time.strftime("%a %m-%d", time.localtime(seconds))


def calendar_rows(week: dict) -> list:
    """The week as rows the terminal shows: {day, time, mark, title, tail, id, planned}."""
    rows = []
    now = time.time()
    for entry in week.get("entries") or ():
        planned = bool(entry.get("planned"))
        kind = entry.get("kind")
        who = entry.get("who")
        if kind == "reaction" or (who == "tree" and kind not in ("asleep", "paused")):
            continue
        if kind in ("asleep", "paused"):
            mark = "⏸" if kind == "paused" else "☾"
            tail = "now" if entry.get("live") else f"until {clock(entry['end'])}"
        elif planned:
            mark = MARKS["done"] if entry.get("outcome") == "done" else "·"
            # Missed: put at a time that had passed; it never came due, and nothing was done for it.
            tail = " · ".join(part for part in (agent_text.calendar_who(entry), kind if kind not in ("task", None) else "", "missed" if entry.get("missed") else "") if part)
        else:
            outcome = entry.get("outcome")
            mark = MARKS["refused"] if entry.get("refused") else MARKS.get(outcome or "", "·")
            tail = " · ".join(part for part in (agent_text.calendar_who(entry), outcome if outcome not in (None, "done", "refused") else "",
                                                 "safety refused" if entry.get("refused") else "",
                                                 entry.get("note") or "") if part)
        rows.append({"day": day_name(entry["start"]), "time": clock(entry["start"]), "mark": mark,
                     "title": str(entry.get("title") or (called("life", "paused") if kind == "paused" else "")), "tail": str(tail or ""), "id": entry.get("id"),
                     "planned": planned, "upcoming": planned and entry["start"] > now, "start": entry["start"]})
    return rows


def calendar_lines(week, usage=None, name="") -> list:
    start, end = week.get("start"), week.get("end")
    head = f"Calendar · {day_name(start)} – {day_name(end - 1)}" if start and end else "Calendar"
    lines = [head + (f" · {name}" if name else "")]
    if usage:
        today = usage.get("today") or usage
        if usage.get("budget_available") is not False and today.get("budget_available") is not False:
            lines.append(f"on its own ${float(today.get('own_usd') or 0):.2f}")
    lines.append("─" * 76)
    rows = calendar_rows(week)
    done = [row for row in rows if not row["upcoming"]]
    upcoming = [row for row in rows if row["upcoming"]]
    day = None
    for row in done:
        if row["day"] != day:
            day = row["day"]
            lines.append(day)
        lines.append(_calendar_line(row))
    if upcoming:
        lines += ["", "next"]
        lines += [_calendar_line(row, with_day=True) for row in upcoming]
    if not rows:
        lines.append("nothing this week yet")
    return lines


def _number(entry) -> str:
    """The last step of the path of an entry, which is enough for `the-harness calendar`."""
    return str(entry).rpartition("/")[2]


def _calendar_line(row, with_day=False) -> str:
    when = f"{row['day'][:3]} {row['time']}" if with_day else row["time"]
    tail = f"  {row['tail']}" if row["tail"] else ""
    ident = f"  [{_number(row['id'])}]" if row["planned"] and row.get("id") else ""
    return f"  {when:<9} {row['mark']:<2} {row['title'][:48]:<48}{tail}{ident}"


def calendar_main(arguments=None):
    """harness calendar: the identity's calendar (as /calendar and the app's Calendar)."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness calendar", parents=[common],
                                     description="The identity's calendar: what it did and when (the tree's "
                                                 "reactions, what it did on its own, what you asked, refusals, "
                                                 "outcomes, when it was asleep) and what is planned")
    commands = parser.add_subparsers(dest="command")
    listed = commands.add_parser("list", parents=[common], help="a week (default: this one)")
    for command in (parser, listed):
        command.add_argument("--from", dest="start", help="from this time (ISO; default: this Monday)")
        command.add_argument("--to", dest="end", help="to this time (ISO; default: a week after --from)")
        command.add_argument("-q", "--query", help="only the entries whose title or note holds this text (default "
                                                   "stretch: a year back to a year ahead)")
    add = commands.add_parser("add", parents=[common], help="put an entry on it")
    add.add_argument("title")
    add.add_argument("--at", required=True, help="when: ISO time, or HH:MM (the next one)")
    add.add_argument("--until", help="until when")
    add.add_argument("--kind", default="task", choices=["goal", "task", "reminder", "plan"])
    add.add_argument("--repeat", choices=["daily", "weekly"])
    add.add_argument("--note", default="")
    move = commands.add_parser("move", parents=[common], help="move an entry (its id: the-harness calendar list)")
    move.add_argument("id")
    move.add_argument("--at", required=True)
    move.add_argument("--until")
    update = commands.add_parser("update", parents=[common], help="change an entry: its title, times, kind, note")
    update.add_argument("id")
    update.add_argument("--title")
    update.add_argument("--at", help="when it starts")
    update.add_argument("--until", help="when it ends")
    update.add_argument("--no-until", action="store_true", help="it has no end")
    update.add_argument("--kind", choices=["goal", "task", "reminder", "plan"])
    update.add_argument("--repeat", choices=["daily", "weekly", "none"])
    update.add_argument("--note")
    remove = commands.add_parser("remove", parents=[common], help="remove an entry")
    remove.add_argument("id")
    restore = commands.add_parser("restore", parents=[common], help="put back an entry that was removed")
    restore.add_argument("id", nargs="?", help="its id (default: the one removed last)")
    args = parser.parse_args(arguments)

    def run():
        client = _client(args)
        if args.command == "add":
            week = client.calendar_change("add", title=args.title, at=args.at, until=args.until, kind=args.kind,
                                          repeat=args.repeat, note=args.note)
            _print(args, week, [f"✓ on the calendar: {args.title} · {args.at} ({client.identity})"])
            return 0
        if args.command == "move":
            week = client.calendar_change("move", id=args.id, at=args.at, until=args.until)
            _print(args, week, [f"✓ moved {args.id} to {args.at}"])
            return 0
        if args.command == "update":
            changes = {key: value for key, value in (("title", args.title), ("at", args.at), ("until", args.until),
                                                     ("kind", args.kind), ("note", args.note)) if value is not None}
            if args.no_until:
                changes["until"] = None
            if args.repeat:
                changes["repeat"] = None if args.repeat == "none" else args.repeat
            if not changes:
                raise ValueError("the-harness calendar update ID with what changes: --title, --at, --until, --kind, --note")
            week = client.post("calendar", {"action": "update", "id": args.id, **changes})
            entry = week.get("result") or {}
            _print(args, week, [f"✓ {args.id} · {entry.get('title')} · {day_name(entry['at'])} {clock(entry['at'])}"
                                + (f"–{clock(entry['until'])}" if entry.get("until") else "")])
            return 0
        if args.command == "remove":
            week = client.calendar_change("remove", id=args.id)
            _print(args, week, [f"✓ removed {args.id} (the-harness calendar restore puts it back)"])
            return 0
        if args.command == "restore":
            week = client.calendar_change("restore", id=args.id)
            entry = week.get("result") or {}
            _print(args, week, [f"✓ back on the calendar: {entry.get('title')} [{_number(entry.get('id'))}]"])
            return 0
        week = client.calendar(args.start, args.end, args.query)
        usage = client.usage()
        _print(args, week, calendar_lines(week, usage, client.identity))
        return 0

    return _guard("calendar", run)


def said(text, language="en") -> str:
    """A declared text ({en, zh}) in the terminal's language (English: the terminal's fixed words are)."""
    return str((text or {}).get(language) or "") if isinstance(text, dict) else str(text or "")


def channel_lines(rows, kinds=None) -> list:
    """The accounts as the terminal lists them. `kinds`: what harness channels kinds gives
    ({kinds, from}), to say where channels come from when there is nothing to list."""
    if not rows:
        found = (kinds or {}).get("kinds") or []
        if found:
            return ["no channel accounts yet: the-harness channels add KIND (" + ", ".join(k["kind"] for k in found) + ")"]
        return ["no channel accounts, and no channel is installed.", said((kinds or {}).get("from"))
                or "Channels come from packages: the-harness install NAME."]
    lines = [f"  {'account':<14} {'kind':<12} {'state':<14} {'people':<24} groups"]
    for row in rows:
        ways, listed = row.get("admission") or {}, {what: len(row.get(what) or ()) for what in ("people", "groups")}
        who = {what: f"{called('admission', ways.get(what))} · {listed[what]}" if row.get("speaks") else "" for what in listed}
        state = agent_text.channel_state(row)
        lines.append(f"  {row['account']:<14} {str(row.get('kind')):<12} {state:<14} {who['people']:<24} {who['groups']}".rstrip())
        if row.get("values"):
            lines.append("  " + " " * 14 + " " + " · ".join(f"{key} {value}" for key, value in row["values"].items()))
        if row.get("problem") or row.get("reason"):
            lines.append(f"  {'':<14} {row.get('problem') or row['reason']}")
    for row in rows:
        for one in row.get("asking") or ():
            lines.append(f"  {one['request']} · {row['account']} · {one['name']} · {agent_text.messages_text(one['said'])} · {called('channel', 'waiting')}")
            lines += [f"    {said['name']}: {said['text']}" for said in one.get("words") or ()]
    return lines


def kinds_of(found) -> list:
    """What can be connected: the kinds of channel, and the servers of tools, declared in the same way."""
    return [*(found.get("kinds") or ()), *(found.get("mcp") or ())]


def kind_lines(found) -> list:
    """The kinds of channel and what each asks for (harness channels kinds)."""
    kinds = kinds_of(found)
    lines = [] if found.get("kinds") else ["no channel is installed.", said(found.get("from"))]
    for kind in kinds:
        lines.append(f"{kind['kind']}  {said(kind['name'])}" + (f" · package {kind['package']}" if kind.get("package") else ""))
        if said(kind.get("about")):
            lines.append(f"  {said(kind['about'])}")
        for field in kind["fields"]:
            choices = " | ".join(str(choice["value"]) for choice in field.get("choices") or ())
            default = "" if field.get("default") in (None, "") else f" (default {field['default']})"
            lines.append(f"  --{field['id'].replace('_', '-'):<14} {said(field['label'])}"
                         + (f": {choices}" if choices else "") + default)
    for kind, problem in (found.get("problems") or {}).items():
        lines.append(f"{kind}  {problem}")
    return lines


def _ask(question, default="", secret=False):
    """A line typed in answer (a secret is not shown while it is typed)."""
    try:
        if secret:
            import getpass

            answer = getpass.getpass(question + " ").strip()
        else:
            print(question, end=" ", file=sys.stderr, flush=True)
            answer = input().strip()
    except EOFError:
        return default
    return answer or default


def _wait(check, seconds, label):
    print(f"  {label} …", file=sys.stderr, flush=True)
    end = time.time() + seconds
    while time.time() < end:
        found = check()
        if found:
            return found
        time.sleep(1.0)
    return None


def _field_values(words) -> dict:
    """{field: value} from --field value and --field=value words (what follows a command
    whose flags are the fields a channel declares)."""
    values, index = {}, 0
    while index < len(words):
        word = words[index]
        if not word.startswith("--") or len(word) < 3:
            raise ValueError(f"{word!r} is not understood here: a field is given as --FIELD VALUE")
        name, sep, value = word[2:].partition("=")
        if not sep:
            if index + 1 >= len(words):
                raise ValueError(f"--{name} needs a value")
            index += 1
            value = words[index]
        values[name.replace("-", "_")] = value
        index += 1
    return values


def channels_main(arguments=None):
    """harness channels: the identity's chat channels (as /channels and Settings › Connectors)."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness channels", parents=[common],
                                     description="Chat channels: each account belongs to one identity, chosen "
                                                 "first. The kinds come from the installed packages (the-harness "
                                                 "channels kinds), with the fields each asks for")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list", parents=[common], help="the channel accounts and who asks to come in")
    commands.add_parser("kinds", parents=[common], help="the kinds of channel the installed packages provide and "
                                                        "what each asks for")
    add = commands.add_parser("add", parents=[common], help="connect an account: identity first, then the login",
                              epilog="The kind's own fields are given as --FIELD VALUE (the-harness channels kinds "
                                     "lists them); a terminal is asked for the ones left out.")
    add.add_argument("kind", help="the kind of channel (the-harness channels kinds), or an account that was disconnected")
    add.add_argument("--title", help="what the account is called in the list")
    add.add_argument("--address", help=argparse.SUPPRESS)
    add.add_argument("--no-wait", action="store_true", help="do not wait for the login")
    change = commands.add_parser("set", parents=[common], help="change an account's settings: --FIELD VALUE ...")
    change.add_argument("account")
    who = commands.add_parser("who", parents=[common], help="who comes in on an account; that is decided in the app or in /channels")
    who.add_argument("account")
    disconnect = commands.add_parser("disconnect", parents=[common], help="disconnect an account; what was said there stays")
    disconnect.add_argument("account")
    remove = commands.add_parser("remove", parents=[common], help="remove an account with everything in it; this cannot be undone")
    remove.add_argument("account")
    tested = commands.add_parser("test", parents=[common], help="whether an account works now")
    tested.add_argument("account")
    # The fields of a kind are flags of add and set: what the parser does not know is theirs.
    args, rest = parser.parse_known_args(arguments)
    if rest and args.command not in ("add", "set"):
        parser.error(f"unrecognized arguments: {' '.join(rest)}")

    def run():
        values = _field_values(rest)
        if args.command == "kinds":
            from harness_agent.places import channels as channels_module
            from harness_agent.runtime.life_connected import LifeConnected

            found_kinds, problems = channels_module.kinds()
            found = {"kinds": list(found_kinds.values()), "mcp": LifeConnected.server_kinds(), "problems": problems, "from": channels_module.FROM}
            _print(args, found, kind_lines(found))
            return 0
        client = _client(args)
        if args.command == "add":
            return _channel_add(args, client, values)
        if args.command == "set":
            if not values:
                raise ValueError("the-harness channels set ACCOUNT --FIELD VALUE ...")
            answer = client.channel("set", account=args.account, values=values)
            _print(args, answer, [f"✓ {args.account}: " + " · ".join(f"{k} {v}" for k, v in
                                                                     (answer.get("result") or {}).get("values", {}).items())])
            return 0
        if args.command == "who":
            rows = client.channels(args.account)
            if not rows:
                raise ValueError(f"no channel account {args.account!r}: the-harness channels lists them")
            _print(args, rows[0], who_lines(rows[0]))
            return 0
        if args.command in ("disconnect", "remove"):
            answer = client.channel(args.command, account=args.account)
            _print(args, answer, [f"✓ {'disconnected' if args.command == 'disconnect' else 'removed'} {args.account} ({client.identity})"])
            return 0
        if args.command == "test":
            result = client.channel("test", account=args.account).get("result") or {}
            _print(args, result, [f"✓ {args.account} is connected"])
            return 0
        rows = client.channels()
        _print(args, rows, [f"channels of {client.identity}"] + channel_lines(rows, None if rows else client.channel_kinds()))
        return 0

    return _guard("channels", run)


def _channel_add(args, client, values):
    """The identity (asked first, _client), the values of the kind's fields, then the login. Every question and line comes from the declaration."""
    talk = _interactive() and not args.json
    found = client.channel_kinds()
    again = next((row for row in client.channels() if row["account"] == args.kind and row["state"] in ("disconnected", "not connected")), None)
    wanted = again["kind"] if again else args.kind
    kind = next((row for row in kinds_of(found) if row["kind"] == wanted), None)
    if kind is None and not args.address:
        # A package that provides this kind is installed first, as the settings allow.
        from harness.sdk import ensure_package

        try:
            ensure_package("spaces", wanted, log=lambda message: print(message, file=sys.stderr))
        except (ValueError, OSError, RuntimeError):
            pass  # nothing provides it, or nothing may be installed: said below, with where channels come from
        found = client.channel_kinds()
        kind = next((row for row in kinds_of(found) if row["kind"] == wanted), None)
    if kind is None:
        raise ValueError(f"no installed package provides a channel called {args.kind!r}. " + said(found.get("from")))
    if talk:
        print(f"{said(kind['name'])}: which identity answers on this account? ✓ {client.identity}", file=sys.stderr)
        for field in kind["fields"]:
            if field["id"] in values or again and field["id"] not in again["asks"]:
                continue
            choices = " / ".join(f"[{c['value']}]" if c["value"] == field.get("default") else str(c["value"])
                                 for c in field.get("choices") or ())
            default = "" if field.get("default") in (None, "") or choices else f" [{field['default']}]"
            answer = _ask(f"{said(field['label'])}?{' ' + choices if choices else default}", "",
                          secret=field["kind"] == "secret")
            if answer:
                values[field["id"]] = answer
    answer = client.channel("add", kind=wanted, account=again and again["account"], values=values, title=args.title, address=args.address)
    account = answer["account"]
    row = (answer.get("channels") or [{}])[0]
    login = said((row.get("login") or {}).get("text"))
    if talk:
        print(f"✓ {account}" + (f" · {login}" if login else ""), file=sys.stderr)
        # What the channel shows for this login now (a link to open, a line), once its space is there.
        shown = _wait(lambda: next(((r.get("login") or {}) for r in client.channels(account)
                                    if r.get("online")), None), 30, "starting it") or {}
        for line in (shown.get("url"), shown.get("now")):
            if line:
                print(f"  {line}", file=sys.stderr)
    if args.no_wait:
        _print(args, answer, [f"✓ {account} added to {client.identity}" + (f" · {login}" if login else ""),
                              "  the-harness channels shows when it is logged in"])
        return 0
    row = _wait(lambda: next((r for r in client.channels(account) if r.get("state") in ("connected", "not connected")), None), 600,
                "waiting for the account to log in")
    if row is None:
        _print(args, answer, [f"{account} is added; it has not logged in yet. the-harness channels shows when it has"])
        return 1
    if row["state"] != "connected":
        _print(args, answer, [f"✗ {account} · {agent_text.channel_state(row)}" + (f": {row['reason']}" if row.get("reason") else "")])
        return 1
    _print(args, answer, [f"✓ {account} · {called('channel', 'connected')}"])
    return 0


def who_lines(row) -> list:
    """Who comes in on an account."""
    way = row["admission"]
    lines = ["  " + " · ".join([row["account"], *(f"{called('comes in', what)}: {called('admission', way[what])}" for what in ("people", "groups")),
                                f"{called('comes in', 'each')}: {'on' if way.get('each') else 'off'}"])]
    lines += [f"  person {one['participant']['account']:<24} {one['name']}" for one in row["people"]]
    lines += [f"  group  {one['group']:<24} {one['name']} · {called('hears', one['hears'])}" for one in row["groups"]]
    there = {one["group"] for one in row["groups"]}
    lines += [f"  group  {one['id']:<24} {one.get('name') or ''} · not admitted" for one in row.get("known_groups") or () if one["id"] not in there]
    return lines


def memory_lines(found) -> list:
    """The records of the memory, and what to give for those that follow."""
    return [f"  {agent_text.record_row(one)[:160]}" for one in found["records"]] + ([f"  --before {found['before']}"] if found["before"] else []) or ["  empty"]


def request_lines(found) -> list:
    """What waits for the person's consent, and what is allowed without: it is decided in the app or in the terminal chat.
    Of the objects those are shown by which something is done outside: where commands are executed, the connections, and the App itself."""
    lines = [f"  {requests.line(one, found)}" for one in requests.unanswered(found)]
    rules = [f"  {requests.name_of(one['object'], found)[:24]:<24} {requests.program_text(rule['program']):<34} {requests.rule_text(rule)}"
             for one in found.get("objects") or () if one["object"] == requests.APP or one.get("title") or requests.EXECUTE in (one.get("programs") or {})
             for rule in requests.may(found, one["object"])]
    return [*(lines or ["  empty"]), *([""] if rules else []), *rules]


def message_lines(records, name) -> list:
    """The messages of a conversation, each with its number."""
    return [f"  {row['seq']:>5}  {agent_text.when(row.get('time'))}  {name if row['event'] == 'reply' else row.get('name') or called('participant', 'you')}: {' '.join(str(row.get('text') or '').split())}"[:160]
            for row in records] or ["  empty"]


def usage_lines(answer) -> list:
    """What was spent today and over the stretch that is asked for, and the quota."""
    today, tasks = answer["today"], answer["by_task"]
    head = [f"Today ({today['date']}): {today['calls']} calls"] if not answer["budget_available"] else spending.report(today)
    sources = [*({"kind": "chat", "id": one["chat"], **one} for one in answer["by_chat"]), *tasks]
    span = answer | {"by_source": sorted(sources, key=lambda one: (-one["cost_usd"], -one["calls"]))}
    return [*head, *(f"{name}: {value}" for name, value in spending.quota_rows(answer["quota"])), *(spending.span_lines(span) if answer["range"] != "today" else [])]


def workspace_lines(rows) -> list:
    return [f"  {row['title'][:28]:<28} {workspaces.state_of(row):<12} {workspaces.where(row)}" for row in rows]


def window_lines(messages, commands) -> list:
    """What was said about a workspace and what was executed there, by time."""
    rows = [(row["time"], f"{called('participant', 'you') if row['event'] == 'user' and row.get('from_owner', True) else row.get('name') or called('participant', 'agent')}: {row['text']}") for row in messages]
    for one in commands:
        rows.append((one["time"], f"$ {requests.exact(one['command'])}  · {workspaces.became(one)}" + (f": {one['reason']}" if one["state"] == "failed" and one.get("reason") else "")))
    return [f"  {day_name(when)} {clock(when)}  {text}" for when, text in sorted(rows, key=lambda row: row[0])]


def library_main(words) -> int:
    """harness library tree | memory: the behavior tree of the Agent and the records of its memory (the core's harness library calls this)."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness library", parents=[common], description="The behavior tree and the memory of an agent")
    commands = parser.add_subparsers(dest="what", required=True)
    commands.add_parser("tree", parents=[common], help="its behavior tree")
    records = commands.add_parser("memory", parents=[common], help="the records of its memory, the latest first")
    records.add_argument("-q", "--query", help="those that hold this text")
    records.add_argument("--before", type=int, help="those with a lower number")
    records.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(words)

    def run():
        client = _client(args)
        if args.what == "tree":
            found = client.get("behavior_tree")
            _print(args, found["nodes"], agent_text.tree_rows(found))
        else:
            found = client.memory(args.query, before=args.before, limit=args.limit)
            _print(args, found, memory_lines(found))
        return 0

    return _guard("library", run)


def commons_main(arguments=None) -> int:
    """the-harness commons rooms | read [ROOM] | send ROOM TEXT | react ROOM MSG_ID REACTION | create ROOM."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness commons", parents=[common],
                                     description="Local multi-agent Commons rooms")
    sub = parser.add_subparsers(dest="what")
    sub.add_parser("rooms", parents=[common], help="list rooms and members")
    rd = sub.add_parser("read", parents=[common], help="read room messages")
    rd.add_argument("room", nargs="?", default="lounge")
    sd = sub.add_parser("send", parents=[common], help="post a message as owner")
    sd.add_argument("room")
    sd.add_argument("text", nargs="+")
    rc = sub.add_parser("react", parents=[common], help="react to a message")
    rc.add_argument("room")
    rc.add_argument("message_id")
    rc.add_argument("reaction")
    cr = sub.add_parser("create", parents=[common], help="create a room")
    cr.add_argument("room")
    cr.add_argument("--title", default="")
    sub.add_parser("files", parents=[common], help="list files in the shared Commons directory")
    rf = sub.add_parser("read-file", parents=[common], help="read a shared Commons file")
    rf.add_argument("path")
    wf = sub.add_parser("write-file", parents=[common], help="write a shared Commons file")
    wf.add_argument("path")
    wf.add_argument("content", nargs="+")
    args = parser.parse_args(arguments)

    def run():
        client = _client(args)
        what = args.what or "rooms"
        if what == "rooms":
            data_res = client.get("commons")
            lines = [f"#{r['id']} ({r.get('title', '')}) · {r.get('message_count', 0)} messages" for r in (data_res.get("rooms") or [])]
            _print(args, data_res, lines or ["(no rooms)"])
        elif what == "read":
            data_res = client.get("commons", room=args.room)
            lines = [f"[{m['id']}] {m.get('name') or m.get('sender')}: {m.get('text', '')}" for m in (data_res.get("messages") or [])]
            _print(args, data_res, lines or ["(empty)"])
        elif what == "send":
            res = client.post("commons", {"action": "send", "room": args.room, "text": " ".join(args.text)})
            _print(args, res, [f"sent {res['message']['id']} to #{args.room}"])
        elif what == "react":
            res = client.post("commons", {"action": "react", "room": args.room, "message_id": args.message_id, "reaction": args.reaction})
            _print(args, res, [f"reacted {args.reaction} on {args.message_id}"])
        elif what == "create":
            res = client.post("commons", {"action": "create_room", "room": args.room, "title": args.title or args.room})
            _print(args, res, [f"created #{res['room']['id']}"])
        elif what == "files":
            data_res = client.get("commons")
            files = data_res.get("files") or []
            lines = [f"{f['path']} ({f.get('size', 0)} B · {f.get('author_name') or f.get('author') or '-'})" for f in files]
            _print(args, data_res, lines or ["(no shared files)"])
        elif what == "read-file":
            res = client.get("commons", path=args.path)
            f = res.get("file") or {}
            _print(args, res, str(f.get("content") or "").splitlines() or ["(empty)"])
        elif what == "write-file":
            res = client.post("commons", {"action": "write_file", "path": args.path, "content": " ".join(args.content)})
            _print(args, res, [f"wrote {res['file']['path']} ({res['file']['size']} B)"])
        return 0

    return _guard("commons", run)


def showcase_main(arguments=None) -> int:
    """the-harness showcase list | read ID | publish TITLE (--file PATH | --content TEXT) | comment ID TEXT | remove ID."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness showcase", parents=[common],
                                     description="Showcase: the works that you and the Ghost Bots here published")
    sub = parser.add_subparsers(dest="what")
    sub.add_parser("list", parents=[common], help="list showcase works")
    rd = sub.add_parser("read", parents=[common], help="read a work")
    rd.add_argument("id")
    pb = sub.add_parser("publish", parents=[common], help="publish a work")
    pb.add_argument("title")
    pb.add_argument("--file", dest="path", default=None)
    pb.add_argument("--content", default=None)
    pb.add_argument("--name", default=None)
    pb.add_argument("--summary", default="")
    cm = sub.add_parser("comment", parents=[common], help="comment on a work")
    cm.add_argument("id")
    cm.add_argument("text")
    rm = sub.add_parser("remove", parents=[common], help="remove a work you published")
    rm.add_argument("id")
    args = parser.parse_args(arguments)

    def run():
        client = _client(args)
        what = args.what or "list"
        if what == "list":
            res = client.get("showcase")
            _print(args, res, [agent_text.work_row(one, *client.people()) for one in res.get("items") or []] or ["(empty)"])
        elif what == "read":
            res = client.get("showcase", id=args.id)
            it, people = res.get("item") or {}, client.people()
            _print(args, res, [f"{it.get('title', '')} · {agent_text.participant_text(it.get('by'), *people)}", "", str(it.get("content") or it.get("preview") or "")]
                   + ["", *(agent_text.comment_row(one, *people) for one in it["comments"])] * bool(it.get("comments")))
        elif what == "publish":
            res = client.post("showcase", {"action": "publish", "title": args.title, "path": args.path, "content": args.content, "name": args.name, "summary": args.summary})
            _print(args, res, [f"published {_number(res['item']['id'])}: {res['item']['title']}"])
        elif what == "comment":
            res = client.post("showcase", {"action": "comment", "id": args.id, "text": args.text})
            _print(args, res, [f"commented on {args.id}"])
        elif what == "remove":
            res = client.post("showcase", {"action": "remove", "id": args.id})
            _print(args, res, [f"removed {args.id}"])
        return 0

    return _guard("showcase", run)


def tasks_main(arguments=None) -> int:
    """the-harness tasks list | create TEXT | claim ID."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness tasks", parents=[common], description="The tasks of an identity")
    sub = parser.add_subparsers(dest="what")
    sub.add_parser("list", parents=[common], help="list tasks")
    made = sub.add_parser("create", parents=[common], help="create a task")
    made.add_argument("text")
    claimed = sub.add_parser("claim", parents=[common], help="claim a task")
    claimed.add_argument("id")
    args = parser.parse_args(arguments)

    def run():
        client = _client(args)
        if args.what in (None, "list"):
            res = client.get("tasks")
            people = client.people()
            _print(args, res, [agent_text.task_row(one, *people) for one in res["tasks"]] or ["(empty)"])
            return 0
        path = args.id if args.what == "claim" and "/" in args.id else f"/App/tasks/{args.id}" if args.what == "claim" else None
        res = client.post("exchange", {"component": "tasks", "kind": args.what, "object": path,
                                       "content": {"text": args.text} if args.what == "create" else None})
        if not res["entered"]:
            raise ValueError(res["reason"])
        _print(args, res, [f"{args.what}{'d' if args.what == 'create' else 'ed'} {args.text if args.what == 'create' else args.id}"])
        return 0

    return _guard("tasks", run)


def feeds_main(arguments=None) -> int:
    """the-harness feeds list | subscribe URL | unsubscribe ID | poll [ID] | read [ID]."""
    common = _common()
    parser = argparse.ArgumentParser(prog="the-harness feeds", parents=[common],
                                     description="Zero-domain-prior world subscriptions")
    sub = parser.add_subparsers(dest="what")
    sub.add_parser("list", parents=[common], help="list subscribed feeds")
    sb = sub.add_parser("subscribe", parents=[common], help="subscribe to a URL")
    sb.add_argument("url")
    sb.add_argument("--title", default="")
    un = sub.add_parser("unsubscribe", parents=[common], help="unsubscribe a feed")
    un.add_argument("id")
    pl = sub.add_parser("poll", parents=[common], help="poll feeds now")
    pl.add_argument("id", nargs="?", default=None)
    rd = sub.add_parser("read", parents=[common], help="read recent items")
    rd.add_argument("id", nargs="?", default=None)
    args = parser.parse_args(arguments)

    def run():
        client = _client(args)
        what = args.what or "list"
        if what == "list":
            res = client.get("feeds")
            lines = [f"{f['id']} · {f.get('title') or f['url']} ({f.get('item_count', 0)} items)" for f in (res.get("feeds") or [])]
            _print(args, res, lines or ["(empty)"])
        elif what == "subscribe":
            res = client.post("feeds", {"action": "subscribe", "url": args.url, "title": args.title})
            _print(args, res, [f"subscribed {res['subscribed']['id']}: {res['subscribed']['title']}"])
        elif what == "unsubscribe":
            res = client.post("feeds", {"action": "unsubscribe", "id": args.id})
            _print(args, res, [f"unsubscribed {args.id}"])
        elif what == "poll":
            res = client.post("feeds", {"action": "poll", **({"id": args.id} if args.id else {})})
            _print(args, res, [f"{int(res.get('count') or 0)} new item(s)"])
        elif what == "read":
            res = client.get("feeds", **({"id": args.id} if args.id else {}))
            lines = [f"[{it.get('feed_title', '')}] {it.get('title', '')} — {it.get('link', '')}" for it in (res.get("items") or [])]
            _print(args, res, lines or ["(empty)"])
        return 0

    return _guard("feeds", run)
