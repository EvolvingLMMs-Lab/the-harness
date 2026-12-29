"""What an agent identity requests: what waits for the person's consent, such as a command, something on a platform or that something is installed, and what it may do without
(the agent package's /api/agent/consent). Here is how the terminal chat and the command line say it, as the desktop app does in consent.js: the names are those of `words.py`,
and `tests/frontend_cases.json` holds what both say. The person decides in the app or in the terminal chat (tui/chat.py `_ask_request`); no command of the command line decides.

Standard library only."""
from __future__ import annotations

import json
import re

from . import workspaces
from .words import WORDS, word

TERMINAL, APP = "/App/terminal", "/App"
EXECUTE = "execute"
ONCE, REFUSE, ALLOW, WITHDRAW, CONSENTING, CHOOSE = "allow once", "refuse", "allow", "withdraw", "consenting", "choose"
ME = {"platform": "harness", "account": "@user"}
# What an answer of the box is besides one of these.
ALWAYS, LATER, BACK = "always", "later", "back"
UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")


def exact(text) -> str:
    """A command with nothing in it left unseen: a character that a terminal does not draw, or obeys, is written as its number."""
    return UNSEEN.sub(lambda found: f"\\u{ord(found[0]):04x}", str(text))


def key(one: dict) -> tuple:
    return one["object"], one["number"]


def unanswered(found: dict) -> list[dict]:
    """The requests that wait, but for those that were answered while the agent is stopped."""
    held = [(one["object"], one["content"].get("request")) for one in found.get("held") or () if one["kind"] in (ONCE, REFUSE, ALLOW, CHOOSE)]
    return [one for one in found.get("requests") or () if key(one) not in held]


def rules(found: dict) -> list[dict]:
    """Where commands are executed: {object, where, consenting, who: "nobody" | "agent" | "anyone", held: the kind that enters on resume, or None}."""
    out = []
    for one in found.get("objects") or ():
        if (who := (one.get("programs") or {}).get(EXECUTE)) is not None:
            held = [row["kind"] for row in found.get("held") or () if row["object"] == one["object"] and row["kind"] in (ALLOW, WITHDRAW)
                    and row["content"].get("program") == EXECUTE]
            out.append({"object": one["object"], "where": one.get("where"), "consenting": one.get("consenting") or [], "who": who, "held": held[-1] if held else None})
    return out


def rule_of(found: dict, one: dict) -> str | None:
    """Who may call the program that is requested without asking: "nobody" | "agent" | "anyone", or None if that is not decided, or is once the agent goes on."""
    program = one.get("program", EXECUTE)
    if any(row["object"] == one["object"] and row["kind"] in (ALLOW, WITHDRAW) and row["content"].get("program") == program for row in found.get("held") or ()):
        return None
    return next((row.get("programs") or {} for row in found.get("objects") or () if row["object"] == one["object"]), {}).get(program)


def may(found: dict, path: str) -> list[dict]:
    """What the agent may do by an object, a row for each program: {program, who, held}. `held` is the kind that is decided and enters on resume."""
    own = next((one for one in found.get("objects") or () if one["object"] == path), {})
    held = {row["content"].get("program"): row["kind"] for row in found.get("held") or () if row["object"] == path and row["kind"] in (ALLOW, WITHDRAW)}
    return [{"program": program, "who": who, "held": held.get(program)} for program, who in (own.get("programs") or {}).items()]


def allowed(rule: dict) -> bool:
    """Whether a program is allowed without asking, once what is decided has entered."""
    return rule["held"] == ALLOW if rule["held"] else rule["who"] != "nobody"


def plain(one: dict, allow: bool):
    """What it is to allow what is requested this once, or to refuse it, as an answer of the box. Of a permission that a model asks for itself it is the
    option of that kind, (CHOOSE, its id), and None if it has none."""
    if "options" not in one:
        return ONCE if allow else REFUSE
    wanted = "allow_once" if allow else "reject_once"
    return next(((CHOOSE, option["optionId"]) for option in one["options"] if option.get("kind") == wanted), None)


def rule_text(rule: dict) -> str:
    """Who may do it without asking, as it is once what is decided has entered."""
    who = "nobody" if not allowed(rule) else "agent" if rule["who"] == "nobody" else rule["who"]
    return word("rule", who) + (f" · {word('consent', 'held')}" if rule["held"] else "")


def name_of(path: str, found: dict | None = None) -> str:
    """What an object is called: as the host calls it, or else by its path in the App."""
    if path == TERMINAL:
        return word("workspace", "work directory")
    if path.startswith(f"{TERMINAL}/"):
        return workspaces.name_of(path)
    title = next((one.get("title") for one in (found or {}).get("objects") or () if one["object"] == path), None)
    return word("participant", "app") if path == APP else title or path.removeprefix(f"{APP}/")


def executes(one: dict) -> bool:
    """Whether what is requested is a command."""
    return "command" in (one.get("arguments") or {})


def program_text(program: str) -> str:
    """What a program is called for the person: of the things of a kind it is `<kind>/<name>`."""
    return word("program", program) if program in WORDS["program"] else str(program or "").replace("_", " ").replace("/", " · ")


def always_text(one: dict) -> str:
    """What is asked before something is always allowed."""
    program = one.get("program", EXECUTE)
    return word("answer", "always commands") if program == EXECUTE else word("answer", "always", program=program_text(program))


def where_text(where: dict | None) -> str:
    if not where:
        return ""
    if where.get("machine"):
        return workspaces.there(where["machine"], where.get("port"), where["folder"])
    return where.get("folder") or word("workspace", "work directory")


def cost(one: dict, always: bool = False) -> str:
    """The one sentence of what it costs, where it is confirmed: of a command that is `always` allowed, and of what is installed or removed. None for all else,
    which the request itself shows."""
    where = one.get("where")
    program = EXECUTE if executes(one) else one.get("program", EXECUTE)
    if program != EXECUTE:
        return word("cost", program) if program in ("install", "remove") else ""
    if not always:
        return ""
    return word("cost", "there", machine=where["machine"]) if where and not where.get("here") else word("cost", "here")


def by_text(one: dict, agent: str) -> str:
    path = (one.get("by") or {}).get("path")
    return agent if path == "/Agent" else path or ""


def command_text(one: dict) -> str:
    """The whole command, its first line after the prompt and the others under it."""
    if "options" in one:  # the model asks for a permission itself
        return "\n  ".join(["Permission  " + exact(one["arguments"]["command"]).replace("\n", "\n  "), *map(exact, one["arguments"]["paths"])])
    if not executes(one):
        given = [f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))}" for name, value in one["arguments"].items()]
        return "\n  ".join([program_text(one["program"]), *(exact(line).replace("\n", "\n    ") for line in given)])
    return "$ " + exact(one["arguments"]["command"]).replace("\n", "\n  ")


def place_text(one: dict, found: dict | None = None) -> str:
    """Where a command is executed, or whose program is requested. `found`: what the host gave, which has what the objects are called."""
    if executes(one):
        return where_text(one.get("where"))
    return " · ".join(filter(None, (name_of(one["object"], found), str(one.get("of") or "").removeprefix(f"{one['object']}/"))))


def about(one: dict, agent: str, found: dict | None = None) -> str:
    """Who requests it and where it is executed."""
    seconds = one["arguments"].get("seconds")
    return " · ".join(part for part in (by_text(one, agent), place_text(one, found), f"{seconds} s" if seconds else "") if part)


def participant_text(one: dict, identities: list) -> str:
    if one["platform"] != ME["platform"]:
        return f"{one['platform']}:{one['account']}"
    return word("participant", "you") if one == ME else next((row["name"] for row in identities if row["id"] == one["account"] and row.get("name")), one["account"])


def participant_of(text: str, identities: list) -> dict | None:
    """Who is typed: an identity here by its id or its name, or somebody on a platform as platform:account. None if it is neither."""
    typed = text.strip()
    named = [row["id"] for row in identities if row["id"] == typed] or [row["id"] for row in identities if row.get("name") == typed]
    if len(named) == 1:
        return {"platform": ME["platform"], "account": named[0]}
    found = re.fullmatch(r"([^:\s]+):(\S.*)", typed)
    return {"platform": found[1], "account": found[2]} if found else None


def reason(text) -> str:
    """Why something did not enter, without the names of the programs that said so."""
    return re.sub(r"^.*?\w+Error: ", "", str(text or ""), flags=re.DOTALL) or word("consent", "failed")


def line(one: dict, found: dict | None = None) -> str:
    """One that waits, in a line."""
    return f"{name_of(one['object'], found)[:24]:<24} {' '.join(command_text(one).split())}"


def lines(record: dict) -> list:
    """One that was answered, as (text, style) lines."""
    refused = record["state"] != "allowed"
    return [(f"{'⊘' if refused else '✓'} {word('answered', record['state'])}  {command_text(record)}  · {record.get('place') or place_text(record)}", "yellow" if refused else "green")]
