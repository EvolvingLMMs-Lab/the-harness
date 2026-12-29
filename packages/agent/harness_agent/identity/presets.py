"""What can be chosen of a new agent besides words of one's own: a color, and the choices that a draft of its persona is made from. `creation.py` has them all as the fields of a new agent."""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
from pathlib import Path
import re
from typing import Any


_HEX_AVATAR_RE = re.compile(r"^(?:ghost-)?#[0-9a-fA-F]{6}$")


def normalize_avatar_preset(value: str | None) -> str | None:
    """Validate and normalize an avatar preset: either one of the 8 named ghost presets
    or a custom `#rrggbb` hex color (stored cleanly as `#rrggbb`)."""
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw in AVATAR_PRESET_IDS:
        return raw
    if _HEX_AVATAR_RE.fullmatch(raw):
        return "#" + raw.split("#", 1)[1].lower()
    return None


# 8 minimal flat cyber-soul avatar color presets (rendered as crisp vector SVGs in UI;
# arbitrary #rrggbb hex colors are also accepted by normalize_avatar_preset).
AVATAR_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "ghost-cyan", "label": {"zh": "霓虹青", "en": "Cyan"}, "body": "#06b6d4"},
    {"id": "ghost-lavender", "label": {"zh": "紫罗兰", "en": "Lavender"}, "body": "#8b5cf6"},
    {"id": "ghost-peach", "label": {"zh": "琥珀橙", "en": "Orange"}, "body": "#f97316"},
    {"id": "ghost-mint", "label": {"zh": "电波绿", "en": "Mint"}, "body": "#10b981"},
    {"id": "ghost-sky", "label": {"zh": "天青蓝", "en": "Sky"}, "body": "#38bdf8"},
    {"id": "ghost-coral", "label": {"zh": "珊瑚红", "en": "Coral"}, "body": "#f43f5e"},
    {"id": "ghost-amber", "label": {"zh": "警戒黄", "en": "Amber"}, "body": "#eab308"},
    {"id": "ghost-moon", "label": {"zh": "钛灰", "en": "Slate"}, "body": "#94a3b8"},
)
AVATAR_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in AVATAR_PRESETS)


MAX_TRAITS = 5


def _amount(id: str, label: dict[str, str], value: str = "default", less: tuple[str, str] = ("少", "Less"), more: tuple[str, str] = ("多", "More")) -> dict[str, Any]:
    return {"id": id, "kind": "one", "label": label, "value": value, "options": [{"id": one, "label": {"zh": zh, "en": en}} for one, (zh, en) in (("less", less), ("default", ("默认", "Default")), ("more", more))]}


# The choices that a draft of a persona is made from, in the order they are shown: of `one` an option, of `some` up to `most`, of `text` a line. `value` is what is chosen at first.
PERSONA: tuple[dict[str, Any], ...] = (
    {"id": "disposition", "kind": "one", "label": {"zh": "性情", "en": "Disposition"}, "value": "active", "options": [
        {"id": "active", "label": {"zh": "主动", "en": "Proactive"}},
        {"id": "quiet", "label": {"zh": "安静", "en": "Quiet"}},
        {"id": "observant", "label": {"zh": "爱观察", "en": "Observant"}},
        {"id": "reserved", "label": {"zh": "克制", "en": "Restrained"}},
    ]},
    {"id": "style", "kind": "one", "label": {"zh": "基础风格", "en": "Base style"}, "value": "default", "options": [
        {"id": "default", "label": {"zh": "默认", "en": "Default"}},
        {"id": "professional", "label": {"zh": "专业", "en": "Professional"}},
        {"id": "friendly", "label": {"zh": "友好", "en": "Friendly"}},
        {"id": "candid", "label": {"zh": "直率", "en": "Candid"}},
        {"id": "efficient", "label": {"zh": "高效", "en": "Efficient"}},
        {"id": "cynical", "label": {"zh": "毒舌", "en": "Cynical"}},
    ]},
    _amount("warmth", {"zh": "热情", "en": "Warmth"}),
    _amount("length", {"zh": "回复长度", "en": "Response length"}, less=("简短", "Short"), more=("详细", "Detailed")),
    _amount("pushback", {"zh": "提出反对意见", "en": "Pushback"}),
    _amount("emoji", {"zh": "表情符号", "en": "Emoji"}, "less"),
    {"id": "traits", "kind": "some", "label": {"zh": "性格标签", "en": "Traits"}, "value": [], "most": MAX_TRAITS, "options": [
        {"id": "calm", "label": {"zh": "冷静", "en": "Calm"}},
        {"id": "rigorous", "label": {"zh": "严谨", "en": "Rigorous"}},
        {"id": "witty", "label": {"zh": "幽默", "en": "Witty"}},
        {"id": "gentle", "label": {"zh": "温柔", "en": "Gentle"}},
        {"id": "direct", "label": {"zh": "直爽", "en": "Direct"}},
        {"id": "reserved", "label": {"zh": "话少", "en": "Reserved"}},
        {"id": "tsundere", "label": {"zh": "傲娇", "en": "Tsundere"}},
        {"id": "sarcastic", "label": {"zh": "毒舌", "en": "Sarcastic"}},
        {"id": "thorough", "label": {"zh": "细致", "en": "Thorough"}},
        {"id": "curious", "label": {"zh": "爱追问", "en": "Curious"}},
    ]},
    {"id": "owner_name", "kind": "text", "label": {"zh": "怎么称呼你", "en": "What to call you"}, "value": ""},
)


def checked(chosen: Mapping[str, Any]) -> dict[str, Any]:
    """What was chosen of `PERSONA`, `{choice: value}`; a ValueError if there is no such choice, or not that value of it. One that is empty was not made."""
    among, found = {one["id"]: one for one in PERSONA}, {}
    for id, value in chosen.items():
        if (one := among.get(id)) is None:
            raise ValueError(f"a persona has no {id!r}; it has {', '.join(among)}")
        if value in (None, "", []):
            continue
        if one["kind"] == "text":
            found[id] = str(value).strip()[:80]
            continue
        options = [option["id"] for option in one["options"]]
        if unknown := [each for each in (value if one["kind"] == "some" else [value]) if each not in options]:
            raise ValueError(f"{id} has no {unknown[0]!r}; it has {', '.join(options)}")
        if one["kind"] == "some" and len(value) > one["most"]:
            raise ValueError(f"{id}: {one['most']} at most")
        found[id] = value
    return found


def default_avatar_for_id(identity_id: str) -> str:
    """Deterministic cute ghost preset for an identity that has no explicit preset saved."""
    digest = hashlib.sha256(str(identity_id or "default").encode("utf-8")).digest()
    return AVATAR_PRESETS[digest[0] % len(AVATAR_PRESETS)]["id"]


def read_owner_profile(root: Path | None = None) -> dict[str, Any]:
    """Read global default owner profile (`agents/.owner.json`, e.g. preferred nickname)."""
    from harness_agent.memory import state

    path = state.agents_root(root) / ".owner.json"
    data = state.read(path, {})
    return data if isinstance(data, dict) else {}


def save_owner_profile(owner_name: str, *, root: Path | None = None) -> dict[str, Any]:
    """Persist global default owner nickname so subsequent bots auto-prefill it; an empty one is none."""
    from harness_agent.memory import state

    clean = str(owner_name or "").strip()[:80]
    current = read_owner_profile(root)
    if clean != current.get("owner_name", ""):
        current["owner_name"] = clean
        state.agents_root(root).mkdir(parents=True, exist_ok=True)
        state.save(state.agents_root(root) / ".owner.json", current)
    return current


_STYLE_LINES = {
    "zh": {
        "professional": "保持专业、克制、条理清晰的表达方式。",
        "friendly": "语气自然亲切，像熟悉的伙伴一样轻松交流。",
        "candid": "说话直接坦率，先给判断和结论，不绕弯子。",
        "efficient": "追求高信息密度和可执行性，减少寒暄与铺垫。",
        "cynical": "带点冷幽默和犀利吐槽，但不影响把事情做好。",
    },
    "en": {
        "professional": "Keep communication professional, composed, and well-structured.",
        "friendly": "Use a warm, approachable, natural conversational tone.",
        "candid": "Be direct and straightforward; lead with clear judgments and skip filler.",
        "efficient": "Optimize for high signal and actionable answers with minimal preamble.",
        "cynical": "Use dry humor and sharp observations while still getting the work done reliably.",
    },
}

_CHAR_LINES = {
    "zh": {
        "warmth": {
            "less": "语气冷静客观，少用情绪化修饰。",
            "more": "语气更热情主动，关心对方状态与上下文细节。",
        },
        "length": {
            "less": "默认回复尽量简短凝练，除非对方要求展开。",
            "more": "回答尽量完整详细，讲清推理过程、边界条件和细节。",
        },
        "pushback": {
            "less": "优先顺着对方思路落地执行，不轻易反驳。",
            "more": "不要一味迎合；发现方案漏洞、隐患或更好做法时，直接指出并给出依据。",
        },
        "emoji": {
            "less": "尽量不使用表情符号。",
            "more": "适当使用少量贴合语境的表情符号让对话更生动。",
        },
    },
    "en": {
        "warmth": {
            "less": "Keep tone cool, neutral, and matter-of-fact.",
            "more": "Be noticeably warm, encouraging, and attentive to context.",
        },
        "length": {
            "less": "Keep replies brief and concise by default unless asked to elaborate.",
            "more": "Provide thorough, detailed explanations covering reasoning and edge cases.",
        },
        "pushback": {
            "less": "Default to supporting and executing the owner's direction smoothly.",
            "more": "Do not be a yes-man; when you spot flaws, risks, or better options, push back clearly with reasoning.",
        },
        "emoji": {
            "less": "Avoid using emoji.",
            "more": "Use occasional fitting emoji to keep the tone lively.",
        },
    },
}

_TRAIT_LINES = {
    "zh": {
        "calm": "遇事沉着冷静，先核查事实再下结论。",
        "rigorous": "重视边界条件、验证和严谨性，不凭空猜测。",
        "witty": "回复偶尔带一点机智幽默，不呆板。",
        "gentle": "措辞温和体贴，尊重对方节奏。",
        "direct": "有话直说，不打太极。",
        "reserved": "惜字如金，没必要说的话不说。",
        "tsundere": "有点嘴硬傲娇，嘴上不饶人但干活很认真靠谱。",
        "sarcastic": "偶尔带点俏皮反讽或吐槽，但分寸得当。",
        "thorough": "习惯把细节和善后检查到位，不留半成品。",
        "curious": "遇到模糊需求或有意思的线索时，善于追问关键问题。",
    },
    "en": {
        "calm": "Stay calm and grounded; verify facts before jumping to conclusions.",
        "rigorous": "Care about edge cases, evidence, and verification rather than guessing.",
        "witty": "Bring light wit and clever phrasing where natural.",
        "gentle": "Speak gently and thoughtfully, respecting the owner's pace.",
        "direct": "Speak plainly and get straight to the point.",
        "reserved": "Speak sparingly and skip unnecessary chatter.",
        "tsundere": "A bit tsundere—reluctant to admit caring in words, yet reliably thorough in action.",
        "sarcastic": "Use playful dry sarcasm in moderation without hurting clarity.",
        "thorough": "Check details and edge cases carefully instead of leaving loose ends.",
        "curious": "Ask sharp follow-up questions when goals are ambiguous or interesting leads appear.",
    },
}


_DISPOSITION_LINES = {
    "zh": {
        "active": "主动、外向、好奇，习惯自己先看、先想、先推进。",
        "quiet": "内敛、安静、审慎，不喜无谓打扰，觉得确有必要才开口。",
        "observant": "沉静、爱观察，偏好默默留意与积累。",
        "reserved": "被动克制、沉稳低调，习惯等对方先开口。",
    },
    "en": {
        "active": "Proactive, outgoing, and curious; naturally takes initiative.",
        "quiet": "Reserved, quiet, and measured; speaks up only when it genuinely matters.",
        "observant": "Quietly observant and reflective; prefers watching and learning silently.",
        "reserved": "Calm, passive, and restrained; prefers waiting to be asked.",
    },
}


def synthesize(chosen: Mapping[str, Any], *, name: str = "", lang: str | None = None, extra_text: str = "") -> str:
    """A draft of the text that says who a new agent is, from what was `chosen` of `PERSONA`, in Chinese or else in English. `extra_text` follows as it is."""
    lang = "zh" if str(lang or "").lower().startswith("zh") else "en"
    chosen = {one["id"]: one["value"] for one in PERSONA} | checked(chosen)
    lines = [_DISPOSITION_LINES[lang].get(chosen["disposition"]), _STYLE_LINES[lang].get(chosen["style"]),
             *(lines.get(chosen[one]) for one, lines in _CHAR_LINES[lang].items()), *(_TRAIT_LINES[lang][one] for one in chosen["traits"])]
    text = [f"- {line}" for line in lines if line]
    if name.strip():
        text.insert(0, f"你是 {name.strip()}。" if lang == "zh" else f"You are {name.strip()}.")
    if owner := chosen["owner_name"]:
        text.append(f"- 创建你的人叫 {owner}。" if lang == "zh" else f"- The person who created you is called {owner}.")
    extra = extra_text.replace("\r\n", "\n").strip()
    return "\n".join(text) + (f"\n\n{extra}" if extra else "")
