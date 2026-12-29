"""What an agent consists of and does, in words, as the terminal chat and the command line show it: its behavior tree, its blackboard and
the records of its memory, why it does nothing now, its connections, and what is done in the App. The rows are those that the
/api/agent routes give; nothing here computes a value, a number is only shortened.

The names are those of `words.py`. The desktop app says the same in modules of its own (agent_text.js, chat-state.js, tasks.js), and
`tests/frontend_cases.json` holds what both say.

Standard library only."""
from __future__ import annotations

import json
import math

from .core.format import number, short, when
from .words import KINDS, OWN_TOOLS, PROGRAMS, WORDS, word

EXTERNAL, CLOCK, TIME_OF_DAY = "external event ", "clock", "time of day"


# -- the behavior tree and the blackboard ----------------------------------------------------

def last(path) -> str:
    """The last step of a path."""
    return str(path or "").rstrip("/").rpartition("/")[2]


def what_text(what) -> str:
    """What an item is of: a signal, an event, or a quantity of the world."""
    name = str(what or "")
    if not name.startswith(EXTERNAL):
        return word("item", name)
    event = name[len(EXTERNAL):]
    return word("event", event) if event in WORDS["event"] else f"{word('tree', 'external event')} {event}"


def _hours(hours: float) -> str:
    minutes = math.floor(hours * 60 + 1e-3)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def value_text(what, value) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return number(value)
    return when(value) if what == CLOCK else _hours(value) if what == TIME_OF_DAY else number(value)


def _about(item: dict) -> str:
    return item.get("object") or (f"{item['in'].removesuffix('/')}/*" if item.get("in") else word("tree", "no object") if item.get("no_object") else "")


def items_text(item) -> list[dict]:
    """What a judgment is about: each kind of item with its objects, `<path>/*` for whatever that one contains."""
    if item == "cause":
        return [{"name": word("tree", "cause"), "about": []}]
    kinds: dict[str, list[str]] = {}
    for one in item.get("any") or [item]:
        kinds.setdefault(what_text(one.get("what")), []).extend(filter(None, [_about(one)]))
    return [{"name": name, "about": about} for name, about in kinds.items()]


def threshold_text(judgment: dict) -> str:
    threshold = judgment["threshold"]
    return when(threshold["at"]) if isinstance(threshold, dict) else value_text(judgment["item"].get("what") if isinstance(judgment["item"], dict) else None, threshold)


def judgment_text(judgment: dict) -> str:
    """A judgment in one line."""
    items = f" {word('tree', 'or')} ".join(" ".join(filter(None, (one["name"], ", ".join(one["about"])))) for one in items_text(judgment["item"]))
    return " ".join((items, word("tree", judgment["direction"]), threshold_text(judgment)))


def _argument(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def call_text(call) -> str:
    """A call in one line: the object, the program and what it is given."""
    if not isinstance(call, dict):
        return str(call or "")
    if call.get("own_tool"):
        title, command = str(call.get("title") or ""), (call.get("input") or {}).get("command")
        more = [" ".join(map(str, command)) if isinstance(command, list) else command, *(call.get("paths") or ())]
        return " · ".join([word("tree", "own tool"), title or call["own_tool"], *(one for one in more if isinstance(one, str) and one and one not in title)])
    given = call.get("arguments")
    given = given if isinstance(given, str) else ", ".join(f"{name}: {_argument(value)}" for name, value in (given or {}).items())
    program = " ".join(filter(None, (call.get("path"), call.get("program"))))
    return f"{program}({given})" if program and given else program or given


def action_text(action) -> dict | None:
    """What a leaf does: {name, calls}. The calls of a wake are those before it."""
    if not action:
        return None
    if action["kind"] == "wake":
        return {"name": word("tree", "wake"), "calls": [call_text(one) for one in action.get("before") or ()]}
    if action["kind"] == "call":
        return {"name": word("tree", "call"), "calls": [call_text(action)]}
    return {"name": word("tree", "nothing"), "calls": []}


def rewrites_text(count: int) -> str:
    """How often the tree was rewritten; "" if it never was."""
    return word("tree", "rewrite" if count == 1 else "rewrites", count=count) if count else ""


def tree_rows(found: dict) -> list[str]:
    """The nodes of `behavior_tree` in the order they are walked, each under the one that contains it: its kind, its judgments and what it does."""
    nodes, rows = found.get("nodes") or [], []
    for node in nodes:
        action = action_text(node.get("action"))
        does = "" if action is None else " ".join((action["name"], *action["calls"])) if node["action"]["kind"] == "call" else action["name"]
        rows.append("  " * (node["node"].count("/") - nodes[0]["node"].count("/")) + "  ·  ".join(filter(None, (
            f"{last(node['node'])}  {word('tree', node['kind'])}", *map(judgment_text, node.get("condition") or ()), does,
            word("tree", "rewritten") if node.get("rewritten") is not None else "", rewrites_text(found.get("rewrites") or 0) if node is nodes[0] else ""))))
    return rows


def node_lines(node: dict) -> list[str]:
    """One node in full."""
    action = action_text(node.get("action"))
    lines = [node["node"], word("tree", node["kind"]) + (f" · {word('tree', 'rewritten')}" if node.get("rewritten") is not None else "")]
    if node.get("condition"):
        lines += ["", *map(judgment_text, node["condition"])]
    if action is not None:
        lines += ["", action["name"], *(f"  {one}" for one in action["calls"])]
    if node.get("children"):
        lines += ["", *(f"  {one}" for one in node["children"])]
    return lines


def blackboard_rows(found: dict) -> list[str]:
    """The items of the blackboard; those that the last tick was for are marked."""
    items, came = found.get("items") or [], found.get("came") or ()
    names = [what_text(one["what"]) for one in items]
    values = [value_text(one["what"], one["value"]) for one in items]
    wide, most = max(map(len, names), default=0), max(map(len, values), default=0)
    return [f"{name:<{wide}}  {value:>{most}}  {one.get('object') or ''}".rstrip() + (f"  · {word('tree', 'this tick')}" if at in came else "")
            for at, (one, name, value) in enumerate(zip(items, names, values))]


# -- the memory ------------------------------------------------------------------------------

def result_text(result) -> dict | None:
    """What a trigger led to: {state, due, reason, calls: [{text, output, failed}]}. None while it goes on."""
    if not result:
        return None
    ended, failure = result.get("ended"), result.get("returned") == "failure" or result.get("ended") == "failed"
    return {
        "state": word("result", ended if ended in WORDS["result"] and ended != "done" else "failed" if failure else "done"),
        "due": word("result", "due" if result["due"] else "not due") if isinstance(result.get("due"), bool) else "",
        "reason": str(result.get("reason") or ""),
        "calls": [{"text": call_text(call), "output": ("" if call.get("result") is None else _argument(call["result"])).strip() if call.get("own_tool") else "",
                   "failed": _argument(call["failed"]) if call.get("failed") else ""} for call in result.get("calls") or ()],
    }


def record_text(record: dict) -> dict:
    """What a record is of: the trigger of a node, with what `came`, or what the model recorded."""
    trigger, cause = "node" in record, record.get("cause")
    return {
        "trigger": trigger, "by": record["node"] if trigger else word("result", "model"), "text": "" if trigger else str(record.get("text") or ""),
        "came": [{"name": what_text(one["what"]), "object": one.get("object") or "", "value": value_text(one["what"], one.get("value"))}
                 for one in (cause.get("each") or [cause])] if trigger and cause else [],
        "result": result_text(record.get("result")) if trigger else None,
    }


def _came(one: dict) -> str:
    return " ".join(filter(None, (one["name"], one["object"], one["value"])))


def record_row(record: dict) -> str:
    """One record in a line: when, and what the model recorded, or the node, what came and what became of it."""
    said = record_text(record)
    names = list(dict.fromkeys(one["name"] for one in said["came"]))
    came = f"{', '.join(names)} · {len(said['came'])}" if len(said["came"]) > 1 else "".join(map(_came, said["came"]))
    text = " ".join(said["text"].split()) if not said["trigger"] else "  ·  ".join(filter(None, (last(said["by"]), came, _state(said["result"]))))
    return f"{when(record.get('time')):<16} {text}"


def _state(result: dict | None) -> str:
    return word("result", "in progress") if result is None else " · ".join(filter(None, (result["state"], result["due"])))


def record_lines(record: dict) -> list[str]:
    """One record in full."""
    said = record_text(record)
    lines = [f"{last(record.get('record'))} · {when(record.get('time'))}", f"{said['by']}" + (f" · {_state(said['result'])}" if said["trigger"] else "")]
    if said["text"]:
        lines += ["", *said["text"].splitlines()]
    if said["came"]:
        lines += ["", *map(_came, said["came"])]
    if said["result"]:
        if said["result"]["reason"]:
            lines += ["", said["result"]["reason"]]
        for call in said["result"]["calls"]:
            lines += ["", call["text"], *(f"  {line}" for part in (call["failed"], call["output"]) for line in part.splitlines())]
    return lines


# -- how it is -------------------------------------------------------------------------------

def life_text(state, problem=None, language: str = "en") -> str:
    """Why an identity takes nothing now or its model does not execute (`state` and `problem` of /api/agent/life), in one name; "" while it runs."""
    problem = problem if isinstance(problem, dict) else None
    if state == "plan limit" and problem and problem.get("until"):
        return f"{word('life', state, language)} · {word('life', 'resets', language, time=when(problem['until']))}"
    if state in WORDS["life"]:
        return word("life", state, language)
    return word("life", "problem", language) if problem else ""


def channel_state(row: dict) -> str:
    """The state of a connection; one that is connected and does not answer now is offline."""
    return word("channel", "offline" if row.get("state") == "connected" and not row.get("online") else row.get("state"))


def messages_text(count: int) -> str:
    """How much somebody who waits to come in has said."""
    return word("channel", "message" if count == 1 else "messages", count=count)


# -- what is done in the App -----------------------------------------------------------------

def participant_text(by, agent: str = "", identities=()) -> str:
    """Who created, claimed, published or said something: `owner`, `agent`, `app`, or somebody by the name of the platform and the account."""
    if by in ("owner", "agent", "app"):
        return {"owner": word("participant", "you"), "agent": agent or word("participant", "agent"), "app": word("participant", "app")}[by]
    platform, _, account = str(by or "").partition(":")
    if platform != "harness" or not account:
        return str(by or "")
    return next((one["name"] for one in identities if one["id"] == account and one.get("name")), account)


def task_row(task: dict, agent: str = "", identities=()) -> str:
    who = participant_text(task["by"], agent, identities) + (f" → {participant_text(task['claimed_by'], agent, identities)}" if task.get("claimed_by") else "")
    return f"{last(task['id'])} · {' '.join(task['text'].split())} [{word('task', task['state'])}] · {who}"


def work_state(work: dict) -> str:
    """What is not as it should end up: "" for a work that is published or a comment that arrived."""
    if work.get("state") not in WORDS["work"]:
        return ""
    return word("work", work["state"]) + (f" · {work['reason']}" if work.get("reason") else "")


def work_row(work: dict, agent: str = "", identities=()) -> str:
    """One work of the Showcase in a line."""
    return " · ".join(filter(None, (last(work["id"]), f"{work['title']} [{work.get('kind', 'file')}]", participant_text(work.get("by"), agent, identities), work_state(work)))) \
        + (f" — {more}" if (more := work.get("summary") or work.get("preview")) else "")


def comment_row(comment: dict, agent: str = "", identities=()) -> str:
    return " · ".join(filter(None, (f"{participant_text(comment.get('by'), agent, identities)}: {comment['text']}", work_state(comment))))


def calendar_who(entry: dict) -> str:
    """Who put an entry on the calendar, or for whom what was done was done."""
    if entry.get("planned"):
        by = entry.get("by")
        return word("calendar", "created by you") if by == "owner" else word("calendar", "created by the agent") if by == "agent" else word("calendar", "created by", name=by) if by else ""
    return word("calendar", "requested" if entry.get("who") == "owner" else "on its own")


# -- what it did, step by step (/api/agent/steps) --------------------------------------------

def took_text(seconds, language: str = "en") -> str:
    """How long something took: whole seconds from ten on."""
    seconds = max(float(seconds or 0), 0.0)
    if seconds < 9.95:
        return word("took", "seconds", language, seconds=number(math.floor(seconds * 10 + 0.5) / 10))
    whole = math.floor(seconds + 0.5)
    if whole < 60:
        return word("took", "seconds", language, seconds=whole)
    if whole < 3600:
        return word("took", "minutes", language, minutes=whole // 60, seconds=whole % 60)
    return word("took", "hours", language, hours=whole // 3600, minutes=whole % 3600 // 60)


def _component(path) -> str:
    """Of which component of the App or the Agent an object is, by the names of `PROGRAMS`."""
    top, component, *_ = [*str(path or "").strip("/").split("/"), "", ""]
    if top == "App" and last(path).startswith("attachment-"):
        return "attachments"
    if top == "App":
        return "app" if not component else component if component in PROGRAMS else "connected"
    if top == "Agent":
        return component if component in PROGRAMS else "agent"
    return "file"


def _said_of(value, language: str) -> str:
    """What an argument names: a participant by the account, an object by the last step of its path."""
    if isinstance(value, dict):
        account = str(value.get("account") or last(value.get("object")))
        return word("participant", "you", language) if account == "@user" else account.lstrip("@")
    text = " ".join(str(value).split())
    return last(text) if text.startswith("/") else text


def why_text(failed: dict, language: str = "en") -> str:
    """Why a step or a work failed: in our words where the world said it, which has words for the model, and else as whoever failed said it."""
    return word("result", failed["why"], language) if failed.get("why") else " ".join(str(failed.get("reason") or "").split())


def step_text(step: dict, language: str = "en") -> dict:
    """One step in words: {kind, verb, object, outcome, failed}."""
    files = step.get("files") or ()
    if "own_tool" in step:
        kind, verb = OWN_TOOLS.get(step["own_tool"], OWN_TOOLS["other"])
        given = step.get("input") if isinstance(step.get("input"), dict) else {}
        named = given.get("command") if kind == "execute" else next((given[name] for name in ("pattern", "query", "url") if given.get(name)), None) if kind in ("search", "web") else None
        named = " ".join(map(str, named)) if isinstance(named, list) else named
        about = " ".join(str(named).split()) if named else ", ".join(one["name"] for one in files) or " ".join(str(step.get("title") or "").split())
    else:
        given, program = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}, str(step.get("program") or "")
        component = "file" if files else _component(step.get("path"))
        kind, verb, names = PROGRAMS[component].get(program, ("other", program or "use", ()))
        name = next((given[one] for one in names if given.get(one) not in (None, "")), None)
        about = " ".join(str(name).split()) if kind == "execute" and name else ", ".join(one["name"] for one in files) or (
            _said_of(name, language) if name is not None else "" if str(step.get("path") or "").count("/") < 3 else last(step["path"]))
    changes = {one.get("change") for one in files}
    if kind == "edit" and verb == "edit" and changes in ({"created"}, {"removed"}):
        verb = "create" if changes == {"created"} else "delete"
    state, code, lines = step.get("state"), step.get("exit_code"), step.get("lines")
    failed, ended, outcome = state == "failed", "" if code is None else word("command", "ended", language, code=code), []
    if failed:
        outcome += [ended, why_text(step, language) or ("" if ended else word("command", "failed", language))]
    elif state == "waiting":
        outcome.append(word("step", "waiting", language))
    elif state == "done":
        outcome.append(word("step", "line" if lines == 1 else "lines", language, count=lines) if lines and kind in ("read", "search", "execute", "web") else ended)
    elif state != "in progress":
        outcome.append(word("answered", state, language))
    return {"kind": kind, "verb": word("step" if about or verb not in WORDS["alone"] else "alone", verb, language), "object": about, "outcome": " · ".join(filter(None, outcome)), "failed": failed}


def step_words(step: dict) -> str:
    """The words that a step sent or wrote down. Not for a file: that is opened."""
    given = step.get("arguments") if isinstance(step.get("arguments"), dict) and not step.get("files") else {}
    said = next((given[name] for name in ("content", "body", "text") if given.get(name)), "")
    if isinstance(said, dict):
        said = said.get("text") or "\n".join(str(one.get("text") or one.get("name") or "") for one in said.get("blocks") or () if isinstance(one, dict))
    return said if isinstance(said, str) else ""


def steps_done(work: dict) -> list[dict]:
    """The steps of a work without what it said in the conversation, which is shown as a message."""
    return [one for one in work.get("steps") or () if "said" not in one]


def is_shown(work: dict) -> bool:
    """Whether there is something to say of a work besides its messages."""
    return bool(steps_done(work) or work.get("not_recorded") or work["state"] not in ("done", "in progress"))


def counts_text(work: dict, language: str = "en") -> str:
    """How many steps of each kind there were, and how many that were asked for and not allowed, or not yet."""
    kinds = ["not done" if one.get("state") in ("waiting", "refused", "unanswered", "cancelled") else step_text(one)["kind"] for one in steps_done(work)] + ["not recorded"] * (work.get("not_recorded") or 0)
    return " · ".join(word("steps", kind, language, count=kinds.count(kind)) if kind in WORDS["steps"] else f"{word('object', kind, language)} {kinds.count(kind)}" for kind in KINDS if kind in kinds)


def _tokens(count: int, language: str) -> str:
    return word("used", "token" if count == 1 else "tokens", language, count=short(count))


def tokens_text(used, language: str = "en") -> str:
    """How many tokens went in and came out, all together; "" as long as one of the two is not known."""
    known = [(used or {}).get(name) for name in ("input_tokens", "output_tokens")]
    return "" if None in known or not sum(known) else _tokens(sum(known), language)


def _share(used: dict) -> str:
    """Which part of the window the context was; "" if nobody said how large that is."""
    share = used.get("context_share")
    return "" if share is None else "<1%" if share < 0.01 else f"{math.floor(share * 100 + 0.5)}%"


def used_text(used, language: str = "en") -> list[dict]:
    """What the model used, as far as it is known, {name, value}: the tokens, which are added up, and the context, which is the last one."""
    used = used or {}
    kinds = [kind for kind in ("input", "cached", "output") if used.get(f"{kind}_tokens") and (kind != "cached" or used.get("input_tokens"))]
    total, context = " · ".join(word("used", kind, language, count=short(used[f"{kind}_tokens"])) for kind in kinds), used.get("context_tokens")
    size = "" if not context else f"{short(context)} / {short(used['context_window'])} · {_share(used)}" if _share(used) else _tokens(context, language)
    return [{"name": word("used", name, language), "value": value} for name, value in (("total", total), ("at the end", size)) if value]


def context_text(works, language: str = "en") -> str:
    """The context that the model had last in a conversation; "" if it is not known. While nothing is known of a work that goes on, that is the one before it."""
    used = next((one.get("used") or {} for one in reversed(works) if one["state"] != "in progress" or (one.get("used") or {}).get("context_tokens")), {})
    return word("used", "last context", language, size=_share(used) or _tokens(used["context_tokens"], language)) if used.get("context_tokens") else ""


def work_text(work: dict, language: str = "en") -> dict:
    """A work in one line, {text, state, reason}: how long it took, the tokens it used, how it ended if not as it should, and what it did."""
    over = work.get("ended") is not None
    state = "" if work["state"] == "done" else word("result", work["state"], language)
    took = word("took", "took", language, time=took_text(work["ended"] - work["time"], language)) if over else ""
    return {"text": " · ".join(filter(None, (took, tokens_text(work.get("used"), language), counts_text(work, language)))), "state": state, "reason": "" if work.get("why") == work["state"] else why_text(work, language)}


# -- what is said to it ----------------------------------------------------------------------

def content_of(text: str, attached=()) -> list[dict]:
    """The content of a message as the host takes it, the content blocks of the Agent Client Protocol: the words, and then what was attached, by the id
    it has there."""
    return [*([{"type": "text", "text": text}] if str(text or "").strip() else []),
            *({"type": "resource_link", "uri": f"attachment:{one['id']}", "name": one.get("name") or one["id"]} for one in attached)]


def conversations(rows: list) -> list[tuple[dict, str]]:
    """The conversations as they are listed, each with its name: the branches under the main one, without those that are not to be shown."""
    branches = [row for row in rows if row.get("kind") == "branch"]
    return [one for row in rows if row not in branches for one in (
        (row, str(row["title"])), *(((branch, f"  {branch['title']}") for branch in branches if not branch.get("hidden")) if row["chat"] == "main" else ()))]
