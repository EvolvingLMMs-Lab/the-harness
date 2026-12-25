"""What is put in front of the model when the agent uses it, and how its answer is read.

``build_model_input`` turns plain inputs into a ``ModelInput``: a fixed system text, the description
of where the agent is, and the machine-readable list of actions it can take. ``read_answer`` turns the
model's text back into plain data. Both are pure: no model is called, nothing is executed, stored or
timed, and no object of the world is named.

Seven things go in, and nothing else: who the agent is; the thing it went to, as that thing shows
itself to it; the records that arrived there since it last looked, with who did each; the neighbours;
its own things there that nothing has followed yet; the recent content of the conversation, when it is
in one; the actions declared there.

What may appear in front of whom (``may_appear``), one rule for a thing, a neighbour with its actions, a
record, an own thing, and any part of a view or a record that carries its own ``vis``:

* the audience at hand is everyone but the agent who can see the conversation it is in; there is none
  when it is in no conversation or in one that everybody can see;
* public content (``"*"``) always may appear, and content the agent itself cannot see never may;
* content nobody but the agent is party to may appear, unless it was put into another place. Who did a
  record is a party to it and to every part of it, listed or not; when that is not known, content that lists
  nobody but the agent stays out;
* content that others are party to is private to them. It may appear only when it belongs to the very
  conversation the agent is in and everyone in the audience at hand is party to it.

Where content belongs: a record says so by the place it declares it wrote in. A record that declares none, a
neighbour, or a part of a view has no such field; it is taken to belong to the conversation only when it names
that conversation's id and exactly the same parties are party to it. What cannot be told stays out.

A record is judged by every visibility written on it as a whole (the event's, its payload's, its arguments',
its result's, its receipt's): each has to allow it, or nothing of the record appears. When only a part of a
record is kept out, the ids, addresses and error text that cannot be told apart from that part go with it, and
the id of a place whose record was kept out, or of a neighbour that was, is not written anywhere else either.
So it is with any reference: one that names a record, a thing or a place of content that may not appear is left
out of whatever names it. Words are their author's: what somebody wrote into public text is public.
With no conversation at hand, a record someone else left for the agent in a private place is one line: who,
and the id of the place.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness_agent.places.world_substrate import (
    LOOKED,
    USED,
    WROTE,
    WROTE_IN,
    WorldEvent,
    WorldWrite,
    declared_place,
    declared_use,
    declared_write,
)

EVERYONE = "*"

# The most characters of each part that grows with time: the conversation, what arrived since the agent last
# looked, and its own things not used yet, each on its own. A resource limit, not a behaviour: it is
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
        "cut": "（前面略去）", "arrived_in": "在 {place} 来了东西", "colon": "：", "comma": "，", "semi": "；", "open": "（", "close": "）",
    },
    "en": {
        "identity": "Who you are", "place": "Where you are", "arrived": "What arrived here since you last looked",
        "nearby": "Nearby", "own": "What you left that has not been used yet",
        "conversation": "Recent content of this conversation",
        "name": "Name", "id": "Id", "you": "you", "unknown": "unknown", "failed": "failed", "left": "Left",
        "left_in": "Left in", "used": "Used", "about": "About", "empty": "empty", "yes": "yes", "no": "no",
        "cut": "(earlier ones left out) ", "arrived_in": "something arrived in {place}",
        "colon": ": ", "comma": ", ", "semi": "; ", "open": " (", "close": ")",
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
    """A record, and the party that did it: an id, ``""`` when the records do not say, ``None`` when it came from
    outside and from no party (``world_substrate.who_did``)."""

    event: WorldEvent
    who: str | None


@dataclass(frozen=True)
class Said:
    """One message of a conversation: who said it, the text, and the id it is referred to by."""

    who: str
    text: str
    id: str = ""


@dataclass(frozen=True)
class Conversation:
    """The conversation the agent is in: its id, who can see it, and its messages, oldest first.

    ``id`` is the one records declare as the place they wrote in (``wrote_in``).
    """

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


def _parties(vis: Iterable[str], agent_id: str, who: str | None) -> frozenset[str]:
    """Who besides the agent is party to content: those who can see it and whoever did it."""
    return (frozenset(vis) | ({who} if who else frozenset())) - {agent_id}


def may_appear(vis: Iterable[str], agent_id: str, audience: frozenset[str], *, who: str | None = None,
               here: bool | None = None) -> bool:
    """Whether content with this visibility may be put in front of the agent for this audience (module docstring).

    ``who`` did it; ``None`` for a thing, which nobody did, and ``""`` when it is not known. ``here`` is whether
    it belongs to the conversation at hand: ``False`` when it belongs to another place, ``None`` when it does
    not say.
    """
    listed = frozenset(vis)
    if EVERYONE in listed:
        return True
    if here is False or (agent_id not in listed and who != agent_id):
        return False
    others = _parties(listed, agent_id, who)
    if not others:
        return who != ""
    return here is True and bool(audience) and audience <= others


def _strings(value: Any) -> Iterable[str]:
    """Every string in a structure, the names of its fields included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, part in value.items():
            yield from _strings(key)
            yield from _strings(part)
    elif isinstance(value, (list, tuple)):
        for part in value:
            yield from _strings(part)


def _readable(vis: Any) -> bool:
    return isinstance(vis, (list, tuple)) and all(isinstance(v, str) for v in vis)


def _visibilities(ev: WorldEvent) -> list[Any]:
    """Every visibility written on a record as a whole, in whichever of its layers."""
    receipt = ev.payload.get("receipt")
    layers = [ev.payload, ev.payload.get("args"), ev.payload.get("data"), receipt]
    if isinstance(receipt, Mapping):
        layers.append(receipt.get("data"))
    return [ev.vis, *(layer["vis"] for layer in layers if isinstance(layer, Mapping) and "vis" in layer)]


@dataclass(frozen=True)
class _AtHand:
    """Where the agent is, and the rule of ``may_appear`` applied to each kind of content there."""

    agent_id: str
    audience: frozenset[str]
    conversation_id: str  # "" when it is in none
    place_id: str

    def _same_parties(self, vis: Iterable[str], who: str | None) -> bool:
        return bool(self.audience) and _parties(vis, self.agent_id, who) == self.audience

    def _names_it(self, strings: Iterable[str]) -> bool:
        return bool(self.conversation_id) and self.conversation_id in strings

    def shows_thing(self, shown: Shown) -> bool:
        same = self._same_parties(shown.vis, None)
        # The thing it went to is where it is; of another thing, only the conversation itself is.
        here = shown.id == self.conversation_id or (
            same and (shown.id == self.place_id or self._names_it(_strings(shown.view))))
        return may_appear(shown.vis, self.agent_id, self.audience, here=here or None)

    def shows_part(self, part: Mapping[str, Any], who: str | None, inside: bool) -> bool:
        """``part`` carries its own ``vis``; ``inside`` is whether what it is in belongs to the conversation."""
        vis = part["vis"]
        if not _readable(vis):
            return False
        here = self._same_parties(vis, who) and (inside or self._names_it(_strings(part)))
        return may_appear(vis, self.agent_id, self.audience, who=who, here=here or None)

    def belongs(self, ev: WorldEvent, who: str) -> bool | None:
        """Whether a record belongs to the conversation at hand; ``None`` when it does not say where it belongs."""
        wrote, wrote_in = (declared_write(ev) or ((), ""))[0], declared_place(ev)
        if self._names_it((wrote_in, *wrote)) or wrote_in == self.place_id:
            return True
        if wrote_in:
            return False
        return (self._same_parties(ev.vis, who) and self._names_it(ev.target_ids)) or None

    def shows_record(self, ev: WorldEvent, who: str) -> bool:
        here = self.belongs(ev, who)
        return all(_readable(vis) and may_appear(vis, self.agent_id, self.audience, who=who, here=here)
                   for vis in _visibilities(ev))

    def announced_place(self, ev: WorldEvent, who: str) -> str:
        """The private place a kept-out record was left in for the agent, when that is to be said; else ``""``."""
        if self.conversation_id or who in ("", self.agent_id):
            return ""
        addressed = all(_readable(vis) and not {self.agent_id, EVERYONE}.isdisjoint(vis) for vis in _visibilities(ev))
        return declared_place(ev) if addressed else ""


def _at_hand(agent_id: str, place_id: str, conversation: Conversation | None) -> _AtHand:
    return _AtHand(agent_id, audience_at_hand(agent_id, conversation), conversation.id if conversation is not None else "",
                   place_id)


def record_appears(ev: WorldEvent, who: str | None, agent_id: str, place_id: str, conversation: Conversation | None) -> bool:
    """Whether ``build_model_input`` writes a record that arrived, for an agent at ``place_id`` in ``conversation``."""
    return _at_hand(agent_id, place_id, conversation).shows_record(ev, who)


def ids_of(ev: WorldEvent) -> set[str]:
    """The ids by which something else can point at a record: its own, those of what it left, and the place it is
    in, which its object also spells without the leading kind (``talk:7`` and ``7``)."""
    wrote, place = (declared_write(ev) or ((), ""))[0], declared_place(ev)
    bare = {text for text in _strings(ev.payload) if text and place == f"{place.split(':')[0]}:{text}"}
    return {ev.event_id, *wrote, *bare, *([place] if place else ())}


# -- instructions about behaviour -----------------------------------------------------------


class BehaviourInstructionError(ValueError):
    """A system text or an action's declaration tells the agent what to do, how often, or in what style."""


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


def _as_words(name: str) -> str:
    """An identifier as the words it is made of: ``youShould_reply`` reads as "you Should reply"."""
    return re.sub(r"[_\-]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name))


def refuse_behaviour_instructions(system: str, actions: Iterable[DeclaredAction]) -> None:
    """Raise ``BehaviourInstructionError`` when the system text or any string of a declaration, the names
    included, tells the agent how to behave."""
    texts = [("the system text", system)]
    for a in actions:
        texts += [(f"action {a.action!r} of {a.object_id!r}", text)
                  for text in (a.object_id, a.action, a.description, *_strings(a.parameters))]
    for where, text in texts:
        for reading in dict.fromkeys((text, _as_words(text))):
            plain = " ".join(unicodedata.normalize("NFKC", reading).replace("’", "'").casefold().split())
            for kind, pattern in _INSTRUCTIONS.items():
                found = pattern.search(plain)
                if found:
                    raise BehaviourInstructionError(f"{where} contains an instruction about {kind}: {found.group()!r}")


# -- declarations: the part of JSON Schema an action's parameters may use ----------------------

_ANNOTATIONS = frozenset({"title", "description", "default", "examples"})
_LIMITS = frozenset({"minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems"})
_CONSTRAINTS = _LIMITS | {
    "type", "properties", "required", "additionalProperties", "items", "enum", "const", "anyOf", "pattern",
}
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


def _check_declaration(schema: Any, where: str) -> None:
    """Refuse a declaration the reader could not hold an answer to: an unknown keyword or type, a bad limit."""
    if not isinstance(schema, Mapping):
        raise TypeError(f"{where}: a parameter schema must be a mapping")
    unknown = sorted(set(schema) - _ANNOTATIONS - _CONSTRAINTS)
    if unknown or not set(_types(schema)) <= set(_TYPES):
        raise ValueError(f"{where}: unsupported schema keywords {unknown} or type {schema.get('type')!r}")
    limits = [schema[key] for key in _LIMITS if key in schema]
    if not all(map(_TYPES["number"], limits)) or not all(isinstance(name, str) for name in schema.get("required", ())):
        raise ValueError(f"{where}: a limit must be a number and a required field a name")
    try:
        re.compile(schema.get("pattern", ""))
    except re.error as exc:
        raise ValueError(f"{where}: pattern {schema['pattern']!r} cannot be used: {exc}") from exc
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

# The bookkeeping names of the generic shapes (event, receipt, spec, view): never written, at any depth.
_BOOKKEEPING = frozenset({
    "schema", "seq", "ts", "event_id", "outcome_key", "prev_state_key", "delta_hash", "action_key", "unprocessed_delta",
    "unprocessed_abs", "vis", "caused_by", "struct_links", "cap",
    "declared_action_count", "spec", "receipt", "object_id", "actor_id", "agent_id", "action_kind", WROTE, WROTE_IN, USED,
})
# What a payload wraps an action's arguments and result in; ``_record`` unwraps it.
_ENVELOPE = frozenset({"ok", "error", "args", "data", "receipt", "artifacts"})


def _language(text: str) -> str:
    """The language of a self-description, of the two the fixed texts exist in: Chinese or English."""
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if han > len(re.findall(r"[A-Za-z]+", text)) else "en"


def _one_line(text: str) -> str:
    """An id or a name with its line breaks and control characters as spaces, so that it stays on its line."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", text)


@dataclass(frozen=True)
class _Writer:
    """Writes structured content as readable lines, leaving out what may not appear and what is internal."""

    at: _AtHand
    words: Mapping[str, str]
    # Names of the arguments the offered actions take: spelled as they are, since acting needs them.
    argument_names: frozenset[str]
    # The ids of what is kept out: other places, and the records and things of content that may not appear.
    kept_out_ids: frozenset[str]

    def section(self, title: str, lines: Sequence[str]) -> str:
        return "\n".join([f"## {title}", *lines])

    def heading(self, title: str, of: str) -> str:
        return f"{title}{self.words['colon']}{_one_line(of)}"

    def who(self, who: str | None) -> str:
        return self.words["you"] if who == self.at.agent_id else _one_line(who or "") or self.words["unknown"]

    def _label(self, key: str) -> str:
        return _one_line(key if key in self.argument_names else key.replace("_", " ").strip())

    def kept(self, value: Any, *, who: str | None = None, inside: bool = False, kept_out: list[Any] | None = None) -> Any:
        """``value`` with its fields in a fixed order, without internal fields, empty parts, and parts whose own
        visibility keeps them out; those are added to ``kept_out``."""
        if isinstance(value, Mapping):
            if "vis" in value and not self.at.shows_part(value, who, inside):
                if kept_out is not None:
                    kept_out.append(value)
                return None
            parts = {str(k): self.kept(v, who=who, inside=inside, kept_out=kept_out)
                     for k, v in sorted(value.items(), key=lambda field: str(field[0]))
                     if k not in _BOOKKEEPING and k not in self.kept_out_ids}
            return {k: v for k, v in parts.items() if v is not None} or None
        if isinstance(value, (list, tuple)):
            parts = [self.kept(v, who=who, inside=inside, kept_out=kept_out) for v in value]
            return [v for v in parts if v is not None] or None
        return None if value == "" or (isinstance(value, str) and value in self.kept_out_ids) else value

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
        """What a thing shows."""
        return self.kept(shown.view, inside=shown.id == self.at.conversation_id)

    def record(self, ev: WorldEvent, head: str, who: str) -> tuple[str, str]:
        """A record under ``head``: what was asked, what came of it, and the ids and addresses it concerns."""
        w, payload = self.words, ev.payload
        args = payload.get("args") if isinstance(payload.get("args"), Mapping) else {}
        data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
        # The record as a whole was judged by every ``vis`` at this level; what is left to judge is its parts.
        content = {k: v for k, v in {**{k: v for k, v in payload.items() if k not in _ENVELOPE}, **data, **args}.items()
                   if k != "vis"}
        if ev.kind == LOOKED:  # what a look keeps with its record is the system's; what it came to is all there is to say
            content = {}
        inside, kept_out = self.at.belongs(ev, who) is True, []
        kept = self.kept(content, who=who, inside=inside, kept_out=kept_out)
        out: list[str] = []
        if payload.get("ok") is False:
            error = self.kept(payload.get("error"), who=who, inside=inside, kept_out=kept_out)
            told = error is not None and not kept_out
            out.append(f"  - {w['failed']}" + (f"{w['colon']}{self.inline(error)}" if told else ""))
        if kept is not None:
            out += self.lines(kept, "  ")
        if not kept_out:
            wrote, wrote_in = (declared_write(ev) or ((), ""))[0], declared_place(ev)
            used = declared_use(ev)
            named = {*wrote, wrote_in, *used}
            about = [t for t in dict.fromkeys((*ev.target_ids, *ev.uris)) if t not in named]
            for label, ids in (("left", wrote), ("left_in", (wrote_in,)), ("used", used), ("about", about)):
                written = [_one_line(i) for i in ids if i and i not in self.kept_out_ids]
                if written:
                    out.append(f"  - {w[label]}{w['colon']}{w['comma'].join(written)}")
        return head, "".join("\n" + line for line in out)

    def message(self, said: Said) -> tuple[str, str]:
        ident = f"{self.words['open']}{_one_line(said.id)}{self.words['close']}" if said.id else ""
        return f"- {self.who(said.who)}{ident}{self.words['colon']}", "\n".join(self.text(said.text, "  ")).strip()

    def recent(self, blocks: Sequence[tuple[str, str]]) -> list[str]:
        """The blocks, each a head and a body, that fit in ``CONVERSATION_MAX_CHARS`` as written; the oldest
        text goes first, and a mark stands where it was."""
        fitting: list[tuple[str, str]] = []  # newest first
        room = CONVERSATION_MAX_CHARS + len("\n")  # each block is counted with one line break, the last has none
        older = list(blocks)
        while older and len(older[-1][0]) + len(older[-1][1]) + len("\n") <= room:
            head, body = older.pop()
            fitting.append((head, body))
            room -= len(head) + len(body) + len("\n")
        written = [head + body for head, body in fitting]
        while older:  # the newest one that does not fit is cut; the mark takes the place of what is cut
            head, body = older.pop()
            head += ("" if head.endswith((" ", "：")) else " ") + self.words["cut"]
            left = room - len("\n") - len(head)
            if left > 0:
                return [head + body[-left:], *written[::-1]]
            if not fitting:
                return [f"- {self.words['cut'].strip()}"]
            older = [fitting.pop()]  # no room for the mark: the one after it is cut instead
            written.pop()
            room += len(older[0][0]) + len(older[0][1]) + len("\n")
        return written[::-1]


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
    known: Sequence[Arrival] = (),
    gone: Iterable[str] = (),
) -> ModelInput:
    """What the model is given, from the seven inputs of the design and nothing else.

    ``known`` is every record there is and ``gone`` the ids of things that are no longer where they were left.
    Nothing of them is written: they say which ids, wherever something that appears names them, are those of
    content that may not appear, and those are left out.

    ``own_writes`` may be any writes: only this agent's own, without a follow-up, that touch the place or a
    neighbour are written. Raises ``BehaviourInstructionError`` when the system text or an action's declaration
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

    me = identity.id
    at = _at_hand(me, place.id, conversation)
    shown_ids = {s.id for s in (place, *neighbours) if at.shows_thing(s)}
    offered = tuple(a for a in actions if a.object_id in shown_ids)
    w = _WORDS[language]
    given = [*((a.event, a.who) for a in arrived), *((own.event, own.writer) for own in own_writes)]
    kept_out = {declared_place(ev) for ev, who in given if at.conversation_id and not at.shows_record(ev, who)}
    kept_out |= {n.id for n in neighbours if n.id not in shown_ids}
    kept_out |= {i for a in known if not at.shows_record(a.event, a.who) for i in ids_of(a.event)}
    # What a record that appears left may be named, whatever else names it.
    kept_out -= {i for a in known if at.shows_record(a.event, a.who) for i in ids_of(a.event)}
    kept_out |= set(gone)
    writer = _Writer(at, w, frozenset(name for a in offered for name in a.parameters["properties"]),
                     frozenset(kept_out - {"", at.conversation_id, at.place_id}))

    sections = [writer.section(w["identity"], [
        writer.heading(w["name"], identity.name), writer.heading(w["id"], me), identity.description,
    ])]
    if place.id in shown_ids:
        state = writer.state(place)
        sections.append(writer.section(writer.heading(w["place"], place.id),
                                       [w["empty"]] if state is None else writer.lines(state)))
    blocks: list[tuple[str, str]] = []
    for a in arrived:
        if at.shows_record(a.event, a.who):
            did = f"{w['colon']}{_one_line(a.event.action)}" if a.event.action else ""
            blocks.append(writer.record(a.event, f"- {writer.who(a.who)}{did}", a.who))
        elif left_in := at.announced_place(a.event, a.who):
            line = (f"- {writer.who(a.who)}{w['colon']}{w['arrived_in'].format(place=_one_line(left_in))}", "")
            blocks = [*(b for b in blocks if b != line), line]  # said once, where the latest stands
    if blocks:
        sections.append(writer.section(w["arrived"], writer.recent(blocks)))
    lines: list[str] = []
    for n in neighbours:
        if n.id in shown_ids and n.id not in writer.kept_out_ids:
            state = writer.state(n)
            lines.append(f"- {_one_line(n.id)}" + ("" if state is None else f"{w['colon']}{writer.inline(state)}"))
    if lines:
        sections.append(writer.section(w["nearby"], lines))
    blocks = []
    for own in own_writes:
        if own.writer == me and own.followed_since is None and _touches(own, nearby) and at.shows_record(own.event, me):
            did = f"{w['colon']}{_one_line(own.event.action)}" if own.event.action else ""
            blocks.append(writer.record(own.event, f"- {_one_line(own.event.source_id)}{did}", me))
    if blocks:
        sections.append(writer.section(w["own"], writer.recent(blocks)))
    if conversation is not None and conversation.messages:
        sections.append(writer.section(writer.heading(w["conversation"], conversation.id),
                                       writer.recent([writer.message(said) for said in conversation.messages])))

    declared = [{"object": a.object_id, "action": a.action, "description": a.description, "parameters": a.parameters}
                for a in offered]
    return ModelInput(system, "\n\n".join(sections),
                      json.dumps(declared, ensure_ascii=False, allow_nan=False, sort_keys=True), offered)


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


def _is_reference(value: Any) -> bool:
    """Whether a value is a clean identifier: not empty, nothing around it, and only characters ids are made of."""
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and not any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in value))


def read_answer(text: str, offered: Iterable[DeclaredAction]) -> Answer:
    """Read the model's answer against the actions it was offered (``ModelInput.offered``).

    The answer is one JSON list, possibly empty, of objects with exactly the fields ``object``, ``action``,
    ``arguments`` and ``references``. Anything else, in any one item, makes the whole answer do nothing and
    comes back as a rejection with its reason; nothing is guessed at, repaired or partly taken, and nothing
    raises. Text that is not JSON as a whole is unparseable, whatever stands inside it.
    """
    if not isinstance(text, str):
        return _reject(REJECTED_UNPARSEABLE, "the answer is not text")
    try:
        items = _JSON.decode(text)
    except (ValueError, RecursionError) as exc:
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
        if not isinstance(references, list) or not all(map(_is_reference, references)):
            return _reject(REJECTED_FORM, f"{at}: references is a list of ids")
        declaration = declared.get((object_id, action))
        if declaration is None:
            return _reject(REJECTED_NOT_OFFERED, f"{at}: {action!r} of {object_id!r} was not offered")
        try:
            problem = _misfit(arguments, declaration.parameters, "arguments")
        except RecursionError:  # deeper than any reader of it could follow, whether or not its type is restricted
            problem = "arguments are nested too deeply"
        if problem:
            return _reject(REJECTED_ARGUMENTS, f"{at}: {problem}")
        chosen.append(ChosenAction(object_id, action, arguments, tuple(references)))
    return Answer(tuple(chosen))


__all__ = [
    "CONVERSATION_MAX_CHARS",
    "REJECTED_ARGUMENTS",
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
    "ids_of",
    "may_appear",
    "read_answer",
    "record_appears",
    "refuse_behaviour_instructions",
]
