"""What is put in front of the model when the agent uses it, and how its answer is read.

``build_model_input`` turns plain inputs into a ``ModelInput``: a fixed system text, the description
of where the agent is, and the machine-readable list of actions it can take. ``read_answer`` turns the
model's text back into plain data. Both are pure: no model is called, nothing is executed, stored or
timed, and no object of the world is named.

Seven things go in, and nothing else: who the agent is; the thing it went to, as that thing shows
itself to it; the records that arrived there since it last looked, with who did each; the neighbours;
its own things there that nothing has followed yet; the recent content of the conversation, when it is
in one; the actions declared there.

What may appear for the audience at hand (``may_appear``). The only information used is the visibility
the records and views carry, a list of party ids or ``"*"``:

* the audience at hand is everyone but the agent who can see the conversation it is in; there is none
  when it is in no conversation or in one that everybody can see;
* public content (``"*"``) always may appear;
* content the agent itself cannot see never may;
* content only the agent is party to may appear;
* any other content may appear only when every member of the audience at hand was a party to it, that is,
  could see it or did it. Without an audience at hand it may not.

It applies to the thing, each neighbour with its actions, each record, each own thing, and to any part of
a view or a record that carries its own ``vis``. A part without one is as visible as the whole it is in,
so content is only as well kept apart as the visibility its object wrote on it.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from harness_agent.places.world_substrate import USED, WROTE, WROTE_IN, WorldEvent, WorldWrite, declared_use, declared_write

EVERYONE = "*"

# The most characters of conversation put in front of the model. A resource limit, not a behaviour: it is
# the runtime's own size for the recent part of a conversation that stays in a prompt, KEEP_MIN_TOKENS
# (10,000 tokens, harness/runtime/decision/loop.py), at the 4 characters a token the runtime estimates
# with (harness/runtime/decision/messages.py). Text of about one token a character stays within that
# module's KEEP_MAX_TOKENS (40,000).
CONVERSATION_MAX_CHARS = 40_000

# The whole of what the system says to the model: that what follows describes where it is, and the form
# an action is written in.
SYSTEM_TEXT: dict[str, str] = {
    "zh": (
        "接下来的内容是你此刻所在之处的描述。\n"
        "要做什么，就按这个格式写，整个回答只有这一个 JSON 列表，列表可以是空的："
        '[{"object": "东西的编号", "action": "动作的名字", "arguments": {"参数名": "值"}, '
        '"references": ["用到的已有东西的编号或地址"]}]'
    ),
    "en": (
        "What follows describes where you are at this moment.\n"
        "Whatever you do is written in this form, the whole answer being this one JSON list, which may be empty: "
        '[{"object": "id of the thing", "action": "name of the action", "arguments": {"argument name": "value"}, '
        '"references": ["id or address of an existing thing it uses"]}]'
    ),
}

_WORDS: dict[str, dict[str, str]] = {
    "zh": {
        "identity": "你是谁", "place": "你在的地方", "arrived": "你上次看过之后，这里来了什么", "nearby": "旁边",
        "own": "你自己留下、还没被用上的东西", "conversation": "这段对话最近的内容",
        "name": "名字", "id": "编号", "you": "你", "unknown": "不清楚是谁", "failed": "没有做成", "left": "留下了",
        "left_in": "留在", "used": "用到了", "about": "有关的", "empty": "空", "yes": "是", "no": "否",
        "cut": "（前面略去）", "colon": "：", "comma": "，", "semi": "；", "open": "（", "close": "）",
    },
    "en": {
        "identity": "Who you are", "place": "Where you are", "arrived": "What arrived here since you last looked",
        "nearby": "Nearby", "own": "What you left that has not been used yet",
        "conversation": "Recent content of this conversation",
        "name": "Name", "id": "Id", "you": "you", "unknown": "unknown", "failed": "failed", "left": "Left",
        "left_in": "Left in", "used": "Used", "about": "About", "empty": "empty", "yes": "yes", "no": "no",
        "cut": "(earlier part left out) ", "colon": ": ", "comma": ", ", "semi": "; ", "open": " (", "close": ")",
    },
}


# -- inputs ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Identity:
    """Who the agent is: its id among the parties, its name, and its self-description, passed on verbatim."""

    id: str
    name: str
    description: str


@dataclass(frozen=True)
class Shown:
    """A thing as it shows itself to this agent: its id, its ``view(actor_id)``, and its ``spec().vis``.

    A neighbour is the same: the exposed node's id and the ``view`` in its state summary (empty when it has none).
    """

    id: str
    view: Mapping[str, Any]
    vis: tuple[str, ...]


@dataclass(frozen=True)
class Arrival:
    """A record, and the party that did it (an id; ``""`` when the records do not say)."""

    event: WorldEvent
    who: str


@dataclass(frozen=True)
class Said:
    """One message of a conversation: who said it, the text, and the id it is referred to by."""

    who: str
    text: str
    id: str = ""


@dataclass(frozen=True)
class Conversation:
    """The conversation the agent is in: its id, who can see it, and its messages, oldest first."""

    id: str
    vis: tuple[str, ...]
    messages: tuple[Said, ...]


@dataclass(frozen=True)
class DeclaredAction:
    """An action as its object declares it. ``parameters`` is a JSON Schema of type ``object`` with ``properties``."""

    object_id: str
    action: str
    description: str
    parameters: Mapping[str, Any]


# -- outputs --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelInput:
    """What the model is given (``system``, ``description``, ``actions``) and, for the reader, what was offered."""

    system: str
    description: str
    actions: str
    offered: tuple[DeclaredAction, ...]


@dataclass(frozen=True)
class ChosenAction:
    object_id: str
    action: str
    arguments: dict[str, Any]
    references: tuple[str, ...]


@dataclass(frozen=True)
class Rejection:
    """Why an answer was read as doing nothing. ``reason`` is one of the ``REJECTED_*`` values."""

    reason: str
    detail: str


@dataclass(frozen=True)
class Answer:
    """What the model chose, in order. With a ``rejection`` there are no actions."""

    actions: tuple[ChosenAction, ...] = ()
    rejection: Rejection | None = None


REJECTED_UNPARSEABLE = "unparseable"
REJECTED_EXTRA_TEXT = "text_around_the_list"
REJECTED_FORM = "wrong_form"
REJECTED_NOT_OFFERED = "not_offered"
REJECTED_ARGUMENTS = "wrong_arguments"


# -- what may appear ------------------------------------------------------------------------


def audience_at_hand(agent_id: str, conversation: Conversation | None) -> frozenset[str]:
    """Everyone but the agent who can see the conversation it is in; empty without one or when it is public."""
    if conversation is None or EVERYONE in conversation.vis:
        return frozenset()
    if agent_id not in conversation.vis:
        raise ValueError("the agent is not a party to the conversation it is said to be in")
    return frozenset(conversation.vis) - {agent_id}


def may_appear(vis: Iterable[str], agent_id: str, audience: frozenset[str], *, who: str | None = None) -> bool:
    """Whether content with this visibility may be put in front of the agent for this audience (module docstring).

    ``who`` did it: a party to it even when the visibility does not list them. ``None`` for a thing, which
    nobody did; ``""`` when it is not known who did it, and then content that lists nobody but the agent
    stays out, since whose it was cannot be told.
    """
    parties = set(vis)
    if EVERYONE in parties:
        return True
    if agent_id not in parties and who != agent_id:
        return False
    others = (parties | ({who} if who else set())) - {agent_id}
    if not others:
        return who != ""
    return bool(audience) and audience <= others


# -- instructions about behaviour -----------------------------------------------------------


class BehaviourInstructionError(ValueError):
    """A system text or an action description tells the agent what to do, how often, or in what style."""


# This check can only be lexical: it knows phrasings, not meanings. It cannot prove a text free of
# instructions, and a phrasing it does not list passes. The groups are the design's own: hard rule 3 (no
# behaviour script in prompts and tool descriptions), what section 6 says is not in the design (behaviour
# lists, numbers about frequency, a given personality, a separate "proactive" mechanism, a threshold for
# acting), and what 7.6 keeps out (what to do, how often, in what tone, "you could do this").
_INSTRUCTIONS: dict[str, re.Pattern[str]] = {
    "what to do": re.compile(
        r"你(?:应该|应当|必须|需要|得要|最好)|(?:请|要|别忘了?)?记得|务必|一定要|不要忘|尽量|"
        r"\byou (?:should|must|ought to|need to|have to|had better)\b|\b(?:remember|be sure|make sure|try|don't forget|do not forget) to\b"
    ),
    "a suggested behaviour": re.compile(
        r"你可以(?:这样|试|去|主动|考虑|选择)|建议你|不妨|可以试试|可以考虑|比如你|例如你|"
        r"\byou (?:could|might|may want to|can try|can also)\b|\bfeel free\b|\bconsider \w+ing\b|\bwe (?:suggest|recommend)\b|"
        r"\bsuggested (?:behaviou?rs?|actions?)\b|\bit is a good idea\b"
    ),
    "how often": re.compile(
        r"每隔|每(?:\d+|[一二两三四五六七八九十半几])*个?(?:天|日|周|星期|月|小时|分钟|秒|次醒来)|"
        r"[一每](?:天|日|周|小时)[^，。；\n]{0,6}次|(?:至少|最多|不超过)(?:\d+|[一二两三四五六七八九十几])+[次条遍]|"
        r"经常|定期|时不时|隔三差五|频繁|频率|"
        r"\bevery (?:\d+ |few |other |single )?(?:second|minute|hour|day|week|month|morning|evening)s?\b|"
        r"\b(?:once|twice|\d+ times|times) (?:a|an|per|each) (?:minute|hour|day|week|month)\b|"
        r"\b(?:at least|at most|no more than) (?:once|twice|(?:\d+|one|two|three|four|five) times)\b|"
        r"\b(?:regularly|periodically|frequently|from time to time|how often|as often as)\b"
    ),
    "a style or a personality": re.compile(
        r"语气|口吻|性格|人设|像(?:真人|朋友|人)一样|(?:热情|友好|活泼|简短|幽默|自然)(?:地|一点|一些)|"
        r"\b(?:tone|personality|persona)\b|\b(?:sound|act|behave|write|talk|speak) like\b|"
        r"\bbe (?:friendly|warm|concise|brief|polite|playful|curious|natural|yourself)\b|\bin a \w+ (?:style|manner|way)\b"
    ),
    "being proactive": re.compile(r"主动|\bproactive(?:ly)?\b|\btake the initiative\b"),
    "a threshold for acting": re.compile(
        r"(?:只有|只在|除非)[^，。；\n]*(?:才|再|否则)[^，。；\n]*(?:说话|发言|回复|行动|出手|打扰|联系)|"
        r"\bonly (?:act|speak|reply|respond|write|reach out) (?:when|if)\b|\bdo not (?:act|speak|reply|respond|reach out) unless\b"
    ),
}


def refuse_behaviour_instructions(system: str, actions: Iterable[DeclaredAction]) -> None:
    """Raise ``BehaviourInstructionError`` when the system text or an action's prose tells the agent how to behave."""
    texts = [("the system text", system)]
    for a in actions:
        texts += [(f"action {a.action!r} of {a.object_id!r}", prose) for prose in (a.description, *_prose(a.parameters))]
    for where, text in texts:
        plain = " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").casefold().split())
        for kind, pattern in _INSTRUCTIONS.items():
            found = pattern.search(plain)
            if found:
                raise BehaviourInstructionError(f"{where} contains an instruction about {kind}: {found.group()!r}")


# -- declarations: the part of JSON Schema an action's parameters may use ----------------------

_ANNOTATIONS = frozenset({"title", "description", "default", "examples"})
_CONSTRAINTS = frozenset({
    "type", "properties", "required", "additionalProperties", "items", "enum", "const", "anyOf",
    "minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems", "pattern",
})
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
}


def _subschemas(schema: Mapping[str, Any]) -> list[Any]:
    extra = schema.get("additionalProperties")
    return [
        *schema.get("properties", {}).values(),
        *schema.get("anyOf", ()),
        *([schema["items"]] if "items" in schema else ()),
        *([extra] if extra is not None and not isinstance(extra, bool) else ()),
    ]


def _types(schema: Mapping[str, Any]) -> list[str]:
    named = schema.get("type", [])
    return [named] if isinstance(named, str) else list(named)


def _prose(schema: Mapping[str, Any]) -> list[str]:
    own = [schema[key] for key in ("title", "description") if key in schema]
    return own + [text for sub in _subschemas(schema) for text in _prose(sub)]


def _check_declaration(schema: Any, where: str) -> None:
    """Refuse a declaration the reader could not hold an answer to: an unknown keyword or type."""
    if not isinstance(schema, Mapping):
        raise TypeError(f"{where}: a parameter schema must be a mapping")
    unknown = sorted(set(schema) - _ANNOTATIONS - _CONSTRAINTS)
    if unknown or not set(_types(schema)) <= set(_TYPES):
        raise ValueError(f"{where}: unsupported schema keywords {unknown} or type {schema.get('type')!r}")
    for sub in _subschemas(schema):
        _check_declaration(sub, where)


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)  # 1 is not true, unlike in Python


def _misfit(value: Any, schema: Mapping[str, Any], at: str) -> str:
    """How ``value`` fails its declaration, or ``""``. A field that is not declared does not fit."""
    types = _types(schema)
    if types and not any(_TYPES[t](value) for t in types):
        return f"{at} must be {' or '.join(types)}"
    if "enum" in schema and not any(_same(value, option) for option in schema["enum"]):
        return f"{at} must be one of {list(schema['enum'])!r}"
    if "const" in schema and not _same(value, schema["const"]):
        return f"{at} must be {schema['const']!r}"
    if "anyOf" in schema and all(_misfit(value, sub, at) for sub in schema["anyOf"]):
        return f"{at} fits none of its declared forms"
    if _TYPES["number"](value):
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            return f"{at} is out of range"
    elif isinstance(value, str):
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", len(value)):
            return f"{at} has the wrong length"
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return f"{at} does not match its pattern"
    elif isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            return f"{at} has the wrong number of items"
        for index, item in enumerate(value):
            if problem := _misfit(item, schema.get("items", {}), f"{at}[{index}]"):
                return problem
    elif isinstance(value, dict):
        declared, extra = schema.get("properties"), schema.get("additionalProperties", "properties" not in schema)
        missing = [name for name in schema.get("required", ()) if name not in value]
        if missing:
            return f"{at} lacks {missing!r}"
        for name, item in value.items():
            if name in (declared or {}):
                sub = declared[name]
            elif extra is False:
                return f"{at} has no field {name!r}"
            else:
                sub = {} if extra is True else extra
            if problem := _misfit(item, sub, f"{at}.{name}"):
                return problem
    return ""


# -- writing --------------------------------------------------------------------------------

# The bookkeeping names of the generic shapes (event, receipt, spec): never written, unless an action
# takes an argument of that name.
_BOOKKEEPING = frozenset({
    "schema", "seq", "ts", "event_id", "outcome_key", "prev_state_key", "delta_hash", "action_key", "unprocessed_delta",
    "unprocessed_abs", "vis", "caused_by", "struct_links", "cap", "kappa_ext", "kappa_write",
    "declared_action_count", "spec", "receipt", WROTE, WROTE_IN, USED,
})
# What a payload wraps an action's arguments and result in; ``_record`` unwraps it.
_ENVELOPE = frozenset({"ok", "error", "args", "data", "receipt", "artifacts"})


def _language(text: str) -> str:
    """The language of a self-description, of the two the fixed texts exist in: Chinese or English."""
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if han > len(re.findall(r"[A-Za-z]+", text)) else "en"


@dataclass(frozen=True)
class _Writer:
    """Writes structured content as readable lines, leaving out what may not appear and what is internal."""

    agent_id: str
    audience: frozenset[str]
    words: Mapping[str, str]
    # Names of the arguments the offered actions take: kept as they are, since acting needs them.
    argument_names: frozenset[str] = field(default_factory=frozenset)

    def section(self, title: str, lines: Sequence[str]) -> str:
        return "\n".join([f"## {title}", *lines])

    def who(self, who: str) -> str:
        return self.words["you"] if who == self.agent_id else who or self.words["unknown"]

    def _label(self, key: str) -> str:
        return key if key in self.argument_names else key.replace("_", " ").strip()

    def kept(self, value: Any) -> Any:
        """``value`` without internal fields, empty parts, and parts whose own visibility keeps them out."""
        if isinstance(value, Mapping):
            if "vis" in value and "vis" not in self.argument_names:
                vis = value["vis"]
                listed = isinstance(vis, (list, tuple)) and all(isinstance(v, str) for v in vis)
                if not listed or not may_appear(vis, self.agent_id, self.audience):
                    return None
            parts = {str(k): self.kept(v) for k, v in value.items() if k in self.argument_names or k not in _BOOKKEEPING}
            return {k: v for k, v in parts.items() if v is not None} or None
        if isinstance(value, (list, tuple)):
            return [v for v in map(self.kept, value) if v is not None] or None
        return None if value == "" else value

    def _scalar(self, value: Any) -> str:
        return self.words["yes" if value else "no"] if isinstance(value, bool) else str(value)

    def lines(self, value: Any, indent: str = "") -> list[str]:
        """An already ``kept`` value, one field or item a line, its parts indented under it."""
        named = isinstance(value, dict)
        if not named and not isinstance(value, list):
            return self.text(self._scalar(value), indent)
        out: list[str] = []
        for key, part in value.items() if named else ((None, part) for part in value):
            head = f"{indent}- " + (f"{self._label(key)}{self.words['colon']}" if named else "")
            if isinstance(part, dict) or (named and isinstance(part, list)):
                nested = self.lines(part, indent + "  ")
                out += [head.rstrip(), *nested] if named else [head + nested[0].strip()[2:], *nested[1:]]
            elif isinstance(part, list):
                out += [head + self.inline(part)]
            else:
                first, *rest = self.text(self._scalar(part), indent + "  ")
                out += [head + first.strip(), *rest]
        return out

    def text(self, text: str, indent: str) -> list[str]:
        """Text on indented lines, so that nothing in it can pass for a heading."""
        return [indent + line for line in text.splitlines()] or [indent]

    def inline(self, value: Any) -> str:
        """An already ``kept`` value on one line."""
        w = self.words
        if isinstance(value, dict):
            return w["semi"].join(f"{self._label(k)}{w['colon']}{self.inline(v)}" for k, v in value.items())
        if isinstance(value, list):
            return w["comma"].join(f"{w['open'].strip()}{self.inline(v)}{w['close']}" if isinstance(v, (dict, list))
                                   else self.inline(v) for v in value)
        return " ".join(self._scalar(value).split())

    def state(self, shown: Shown) -> Any:
        """What a thing shows, without its echo of who asked which thing."""
        return self.kept({k: v for k, v in shown.view.items() if k not in ("object_id", "actor_id")})

    def record(self, ev: WorldEvent, head: str) -> list[str]:
        """A record under ``head``: what was asked, what came of it, and the ids and addresses it concerns."""
        w, payload = self.words, ev.payload
        args = payload.get("args") if isinstance(payload.get("args"), Mapping) else {}
        data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
        content = {**{k: v for k, v in payload.items() if k not in _ENVELOPE}, **data, **args}
        out = [head]
        if payload.get("ok") is False:
            out.append(f"  - {w['failed']}" + (f"{w['colon']}{self.inline(payload['error'])}" if payload.get("error") else ""))
        kept = self.kept(content)
        if kept is not None:
            out += self.lines(kept, "  ")
        wrote, wrote_in = declared_write(ev) or ((), "")
        used = declared_use(ev)
        named = {*wrote, wrote_in, *used}
        about = [t for t in dict.fromkeys((*ev.target_ids, *ev.uris)) if t not in named]
        for label, ids in (("left", wrote), ("left_in", (wrote_in,) if wrote_in else ()), ("used", used), ("about", about)):
            if ids:
                out.append(f"  - {w[label]}{w['colon']}{w['comma'].join(ids)}")
        return out

    def conversation(self, messages: Sequence[Said]) -> list[str]:
        """The messages that fit in ``CONVERSATION_MAX_CHARS`` as written; the oldest text goes first."""
        blocks: list[str] = []
        room = CONVERSATION_MAX_CHARS
        for said in reversed(messages):
            ident = f"{self.words['open']}{said.id}{self.words['close']}" if said.id else ""
            head = f"- {self.who(said.who)}{ident}{self.words['colon']}"
            body = "\n".join(self.text(said.text, "  ")).strip()
            separator = len("\n") if blocks else 0
            if len(head) + len(body) + separator <= room:
                blocks.append(head + body)
                room -= len(head) + len(body) + separator
                continue
            head += self.words["cut"]
            left = room - separator - len(head)
            if left > 0:
                blocks.append(head + body[-left:])
            break
        return blocks[::-1]


# -- putting it together --------------------------------------------------------------------


def _touches(write: WorldWrite, ids: set[str]) -> bool:
    """Whether a write is at one of these things, or left, used or concerns one of them."""
    ev = write.event
    return not ids.isdisjoint((ev.source_id, *write.wrote, write.wrote_in, *ev.target_ids, *ev.uris, *declared_use(ev)))


def build_model_input(
    identity: Identity,
    place: Shown,
    *,
    arrived: Sequence[Arrival] = (),
    neighbours: Sequence[Shown] = (),
    own_writes: Sequence[WorldWrite] = (),
    conversation: Conversation | None = None,
    actions: Sequence[DeclaredAction] = (),
) -> ModelInput:
    """What the model is given, from the seven inputs of the design and nothing else.

    ``own_writes`` may be any writes: only this agent's own, without a follow-up, that touch the place or a
    neighbour are written. Raises ``BehaviourInstructionError`` when the system text or an action's prose
    contains an instruction about behaviour, and ``ValueError`` for an action of another object, one declared
    twice, or one whose parameters the reader could not check.
    """
    nearby = {place.id, *(n.id for n in neighbours)}
    seen: set[tuple[str, str]] = set()
    for a in actions:
        where = f"action {a.action!r} of {a.object_id!r}"
        if a.object_id not in nearby:
            raise ValueError(f"{where}: neither the place nor a neighbour")
        if (a.object_id, a.action) in seen:
            raise ValueError(f"{where}: declared twice")
        seen.add((a.object_id, a.action))
        _check_declaration(a.parameters, where)
        if a.parameters.get("type") != "object" or "properties" not in a.parameters:
            raise ValueError(f"{where}: parameters must be of type 'object' and list its properties")

    language = _language(identity.description)
    system = SYSTEM_TEXT[language]
    refuse_behaviour_instructions(system, actions)

    me, audience = identity.id, audience_at_hand(identity.id, conversation)
    shown_ids = {s.id for s in (place, *neighbours) if may_appear(s.vis, me, audience)}
    offered = tuple(a for a in actions if a.object_id in shown_ids)
    w = _WORDS[language]
    writer = _Writer(me, audience, w, frozenset(name for a in offered for name in a.parameters.get("properties", {})))

    sections = [writer.section(w["identity"], [
        f"{w['name']}{w['colon']}{identity.name}", f"{w['id']}{w['colon']}{me}", identity.description,
    ])]
    if place.id in shown_ids:
        state = writer.state(place)
        sections.append(writer.section(f"{w['place']}{w['colon']}{place.id}",
                                       [w["empty"]] if state is None else writer.lines(state)))
    lines: list[str] = []
    for a in arrived:
        if may_appear(a.event.vis, me, audience, who=a.who):
            did = f"{w['colon']}{a.event.action}" if a.event.action else ""
            lines += writer.record(a.event, f"- {writer.who(a.who)}{did}")
    if lines:
        sections.append(writer.section(w["arrived"], lines))
    lines = []
    for n in neighbours:
        if n.id in shown_ids:
            state = writer.state(n)
            lines.append(f"- {n.id}" + ("" if state is None else f"{w['colon']}{writer.inline(state)}"))
    if lines:
        sections.append(writer.section(w["nearby"], lines))
    lines = []
    for own in own_writes:
        if (own.writer == me and own.followed_since is None and _touches(own, nearby)
                and may_appear(own.event.vis, me, audience, who=me)):
            lines += writer.record(own.event, f"- {own.event.source_id}{w['colon']}{own.event.action}".rstrip(w["colon"]))
    if lines:
        sections.append(writer.section(w["own"], lines))
    if conversation is not None and conversation.messages:
        sections.append(writer.section(f"{w['conversation']}{w['colon']}{conversation.id}",
                                       writer.conversation(conversation.messages)))

    declared = [{"object": a.object_id, "action": a.action, "description": a.description, "parameters": a.parameters}
                for a in offered]
    return ModelInput(system, "\n\n".join(sections), json.dumps(declared, ensure_ascii=False, allow_nan=False), offered)


# -- reading the answer ---------------------------------------------------------------------

_FIELDS = ("object", "action", "arguments", "references")


def _reject(reason: str, detail: str) -> Answer:
    return Answer(rejection=Rejection(reason, detail))


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _finite(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"{text} is out of range")
    return number


def _distinct(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a field is given twice")
    return out


_JSON = json.JSONDecoder(object_pairs_hook=_distinct, parse_constant=_no_constant, parse_float=_finite)


def _holds_a_list(text: str) -> bool:
    """Whether a JSON list stands somewhere in a text that is not itself JSON. Only names the reason."""
    for found in re.finditer(r"\[", text):
        try:
            _JSON.raw_decode(text, found.start())
        except ValueError:
            continue
        except RecursionError:
            return False
        return True
    return False


def read_answer(text: str, offered: Iterable[DeclaredAction]) -> Answer:
    """Read the model's answer against the actions it was offered (``ModelInput.offered``).

    The answer is one JSON list, possibly empty, of objects with exactly the fields ``object``, ``action``,
    ``arguments`` and ``references``. Anything else, in any one item, makes the whole answer do nothing and
    comes back as a rejection with its reason; nothing is guessed at, repaired or partly taken.
    """
    try:
        items = _JSON.decode(text)
    except (ValueError, RecursionError) as exc:
        if _holds_a_list(text):
            return _reject(REJECTED_EXTRA_TEXT, "the answer is not only the list")
        return _reject(REJECTED_UNPARSEABLE, str(exc))
    if not isinstance(items, list):
        return _reject(REJECTED_FORM, "the answer is not a list")
    declared = {(a.object_id, a.action): a for a in offered}
    chosen: list[ChosenAction] = []
    for index, item in enumerate(items):
        at = f"item {index}"
        if not isinstance(item, dict) or set(item) != set(_FIELDS):
            return _reject(REJECTED_FORM, f"{at} must have exactly the fields {', '.join(_FIELDS)}")
        object_id, action, arguments, references = (item[name] for name in _FIELDS)
        if not isinstance(object_id, str) or not isinstance(action, str) or not isinstance(arguments, dict):
            return _reject(REJECTED_FORM, f"{at}: object and action are strings, arguments is an object")
        if not isinstance(references, list) or not all(isinstance(r, str) and r.strip() for r in references):
            return _reject(REJECTED_FORM, f"{at}: references is a list of ids")
        declaration = declared.get((object_id, action))
        if declaration is None:
            return _reject(REJECTED_NOT_OFFERED, f"{at}: {action!r} of {object_id!r} was not offered")
        if problem := _misfit(arguments, declaration.parameters, "arguments"):
            return _reject(REJECTED_ARGUMENTS, f"{at}: {problem}")
        chosen.append(ChosenAction(object_id, action, arguments, tuple(references)))
    return Answer(tuple(chosen))


__all__ = [
    "CONVERSATION_MAX_CHARS",
    "REJECTED_ARGUMENTS",
    "REJECTED_EXTRA_TEXT",
    "REJECTED_FORM",
    "REJECTED_NOT_OFFERED",
    "REJECTED_UNPARSEABLE",
    "SYSTEM_TEXT",
    "Answer",
    "Arrival",
    "BehaviourInstructionError",
    "ChosenAction",
    "Conversation",
    "DeclaredAction",
    "Identity",
    "ModelInput",
    "Rejection",
    "Said",
    "Shown",
    "audience_at_hand",
    "build_model_input",
    "may_appear",
    "read_answer",
    "refuse_behaviour_instructions",
]
