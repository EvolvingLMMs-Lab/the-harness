"""What an agent identity requests: what waits for the person's consent, such as a command, something on a platform or that something is installed, and where it may execute commands without (the agent
package's /api/agent/consent). Here is how the terminal chat says it; `AgentChat` reads it, and the chat asks (chat.py `_ask_request`)."""
from __future__ import annotations

import json
import re

from .. import workspaces

TERMINAL, APP = "/App/terminal", "/App"
EXECUTE = "execute"
ONCE, REFUSE, ALLOW, WITHDRAW, CONSENTING, CHOOSE = "allow once", "refuse", "allow", "withdraw", "consenting", "choose"
ME = {"platform": "harness", "account": "@user"}
# What an answer of the box is besides one of these.
ALWAYS, LATER, BACK = "always", "later", "back"
RESUME = "takes effect on resume"
RULES = {"nobody": "ask first", "agent": "always allow", "anyone": "allowed for all objects"}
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


def rule_text(rule: dict) -> str:
    return RULES[rule["who"]] + (f" ({RULES['agent' if rule['held'] == ALLOW else 'nobody']} {RESUME})" if rule["held"] else "")


def name_of(path: str) -> str:
    return "Work directory" if path == TERMINAL else workspaces.name_of(path) if path.startswith(f"{TERMINAL}/") else path.removeprefix(f"{APP}/")


def executes(one: dict) -> bool:
    """Whether what is requested is a command."""
    return "command" in (one.get("arguments") or {})


def rule_name(one: dict) -> str:
    """What is allowed always, if that is answered."""
    return "commands" if one.get("program", EXECUTE) == EXECUTE else one["program"].replace("_", " ").replace("/", " · ")


def where_text(where: dict | None) -> str:
    where = where or {}
    if where.get("machine"):
        return f"SSH {where['machine']}{':' + str(where['port']) if where.get('port') else ''} {where['folder']}"
    return where.get("folder") or "Work directory"


def cost(one: dict, always: bool = False) -> str:
    """The one sentence of what it costs, where it is confirmed; none for what costs nothing that is not said by what it is."""
    where = one.get("where")
    if one.get("program") == "install":
        return "What is installed runs on this computer and can do anything you can do."
    if one.get("program") == "remove":
        return "Everything in it is gone, and that cannot be undone."
    if one.get("program", EXECUTE) != EXECUTE:
        return ""
    if where and not where.get("here"):
        return f"{'Commands run' if always else 'This command runs'} on {where['machine']} and can change anything your account there can change."
    return "The Agent will run commands here without asking you; they can do anything you can do on this computer." if always else \
        "Once allowed, this command can do anything you can do on this computer."


def by_text(one: dict, agent: str) -> str:
    path = (one.get("by") or {}).get("path")
    return agent if path == "/Agent" else path or ""


def command_text(one: dict) -> str:
    """The whole command, its first line after the prompt and the others under it."""
    if "options" in one:  # the model asks for a permission itself
        return "\n  ".join(["Permission  " + exact(one["arguments"]["command"]).replace("\n", "\n  "), *map(exact, one["arguments"]["paths"])])
    if not executes(one):
        given = [f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}" for name, value in one["arguments"].items()]
        return "\n  ".join([rule_name(one).rpartition(" · ")[2], *(exact(line).replace("\n", "\n    ") for line in given)])
    return "$ " + exact(one["arguments"]["command"]).replace("\n", "\n  ")


def there(one: dict) -> str:
    """Where a command is executed, or whose program is requested."""
    return where_text(one.get("where")) if executes(one) else name_of(one.get("of") or one["object"])


def about(one: dict, agent: str) -> str:
    """Who requests it and where it is executed."""
    seconds = one["arguments"].get("seconds")
    return " · ".join(part for part in (by_text(one, agent), there(one), f"{seconds} s" if seconds else "") if part)


def participant_text(one: dict, identities: list) -> str:
    if one["platform"] != ME["platform"]:
        return f"{one['platform']}:{one['account']}"
    return "You" if one == ME else next((row["name"] for row in identities if row["id"] == one["account"] and row.get("name")), one["account"])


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
    return re.sub(r"^.*?\w+Error: ", "", str(text or ""), flags=re.DOTALL) or "it did not succeed"


def lines(record: dict) -> list:
    """One that was answered, as (text, style) lines."""
    refused = record["state"] != "allowed"
    return [(f"{'⊘ ' + record['state'] if refused else '✓ allowed'}  {command_text(record)}  · {there(record)}", "yellow" if refused else "green")]
