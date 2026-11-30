"""Single source of truth for Ghost Bot creation presets, cute ghost avatars,
owner nickname defaults, and SOUL.md / USER.md synthesis.

Shared across:
- Web / Desktop App 3-page BotWizard (first-run onboarding & "+ New Ghost Bot")
- Settings > Personalization avatar picker
- CLI / TUI (`harness agent new`)
"""
from __future__ import annotations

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


def is_valid_avatar_preset(value: str | None) -> bool:
    return normalize_avatar_preset(value) is not None


# 8 cute pastel/jewel floating ghost/soul presets (rendered as crisp vector SVGs in UI).
AVATAR_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "ghost-cyan", "label": {"zh": "天青", "en": "Cyan"}, "body": "#5eead4", "shade": "#14b8a6", "cheek": "#fb7185", "bg": "#0f2e2c", "bg_light": "#e6fbf7"},
    {"id": "ghost-lavender", "label": {"zh": "丁香紫", "en": "Lavender"}, "body": "#c4b5fd", "shade": "#8b5cf6", "cheek": "#f472b6", "bg": "#21193a", "bg_light": "#f3efff"},
    {"id": "ghost-peach", "label": {"zh": "蜜桃", "en": "Peach"}, "body": "#fdba74", "shade": "#f97316", "cheek": "#fb7185", "bg": "#331f10", "bg_light": "#fff2e6"},
    {"id": "ghost-mint", "label": {"zh": "薄荷", "en": "Mint"}, "body": "#86efac", "shade": "#22c55e", "cheek": "#fb7185", "bg": "#102b1b", "bg_light": "#eafcf0"},
    {"id": "ghost-sky", "label": {"zh": "晴空蓝", "en": "Sky"}, "body": "#7dd3fc", "shade": "#0ea5e9", "cheek": "#f472b6", "bg": "#0f2536", "bg_light": "#e8f6ff"},
    {"id": "ghost-coral", "label": {"zh": "珊瑚粉", "en": "Coral"}, "body": "#fda4af", "shade": "#f43f5e", "cheek": "#fb923c", "bg": "#36131d", "bg_light": "#ffedf0"},
    {"id": "ghost-amber", "label": {"zh": "琥珀", "en": "Amber"}, "body": "#fde047", "shade": "#eab308", "cheek": "#fb7185", "bg": "#30280b", "bg_light": "#fefbe6"},
    {"id": "ghost-moon", "label": {"zh": "月光银", "en": "Moon"}, "body": "#e2e8f0", "shade": "#94a3b8", "cheek": "#f472b6", "bg": "#1e2430", "bg_light": "#f1f5f9"},
)
AVATAR_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in AVATAR_PRESETS)


# Plain-language proactivity modes (default: "active" = 打开 · 主动).
PROACTIVE_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "active",
        "proactive": "on",
        "label": {"zh": "打开 · 主动", "en": "On · Proactive"},
        "hint": {"zh": "主动打招呼、了解你，有发现主动汇报", "en": "Greets first, learns your goals, reports findings"},
    },
    {
        "id": "quiet",
        "proactive": "on",
        "label": {"zh": "打开 · 少打扰", "en": "On · Quiet"},
        "hint": {"zh": "后台运行，只在出问题或需要确认时提醒", "en": "Runs quietly; speaks only on issues or when asked"},
    },
    {
        "id": "learn_only",
        "proactive": "learn_only",
        "label": {"zh": "仅学习", "en": "Learn only"},
        "hint": {"zh": "后台观察并沉淀技能，不主动发消息", "en": "Observes and learns in background without messaging"},
    },
    {
        "id": "off",
        "proactive": "off",
        "label": {"zh": "关闭", "en": "Off"},
        "hint": {"zh": "只在你找它时回复", "en": "Only responds when you message it"},
    },
)
PROACTIVE_MODE_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in PROACTIVE_MODES}


# Aligned with ChatGPT Personalization "Base style and tone" (plain labels).
BASE_STYLES: tuple[dict[str, Any], ...] = (
    {"id": "default", "label": {"zh": "默认", "en": "Default"}},
    {"id": "professional", "label": {"zh": "专业", "en": "Professional"}},
    {"id": "friendly", "label": {"zh": "友好", "en": "Friendly"}},
    {"id": "candid", "label": {"zh": "直率", "en": "Candid"}},
    {"id": "efficient", "label": {"zh": "高效", "en": "Efficient"}},
    {"id": "cynical", "label": {"zh": "毒舌", "en": "Cynical"}},
)
BASE_STYLE_IDS: frozenset[str] = frozenset(s["id"] for s in BASE_STYLES)


# Aligned with ChatGPT Personalization "Characteristics" (3-way toggles).
CHARACTERISTICS: tuple[dict[str, Any], ...] = (
    {
        "id": "warmth",
        "label": {"zh": "热情", "en": "Warmth"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
    {
        "id": "length",
        "label": {"zh": "回复长度", "en": "Response length"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "简短", "en": "Short"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "详细", "en": "Detailed"}},
        ],
    },
    {
        "id": "pushback",
        "label": {"zh": "提出反对意见", "en": "Pushback"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
    {
        "id": "emoji",
        "label": {"zh": "表情符号", "en": "Emoji"},
        "default": "less",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
)


# Aligned with Nomi optional clickable trait chips (up to MAX_TRAIT_TAGS).
MAX_TRAIT_TAGS = 5
TRAIT_TAGS: tuple[dict[str, Any], ...] = (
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
)
TRAIT_TAG_IDS: frozenset[str] = frozenset(t["id"] for t in TRAIT_TAGS)


DEFAULT_SPEC: dict[str, Any] = {
    "proactive_mode": "active",
    "base_style": "default",
    "characteristics": {c["id"]: c["default"] for c in CHARACTERISTICS},
    "traits": [],
}


def default_avatar_for_id(identity_id: str) -> str:
    """Deterministic cute ghost preset for an identity that has no explicit preset saved."""
    digest = hashlib.sha256(str(identity_id or "default").encode("utf-8")).digest()
    return AVATAR_PRESETS[digest[0] % len(AVATAR_PRESETS)]["id"]


def pick_next_avatar_preset(used_presets: list[str] | set[str]) -> str:
    """Pick the first unused ghost color preset so multiple bots look distinct immediately."""
    used = {str(p) for p in used_presets if p in AVATAR_PRESET_IDS}
    for item in AVATAR_PRESETS:
        if item["id"] not in used:
            return item["id"]
    return AVATAR_PRESETS[len(used_presets) % len(AVATAR_PRESETS)]["id"]


def proactive_setting_for(mode: str | None) -> str:
    """Map wizard proactive_mode ('active'|'quiet'|'learn_only'|'off') to agent.proactive."""
    m = str(mode or "active").strip().lower()
    if m in PROACTIVE_MODE_MAP:
        return PROACTIVE_MODE_MAP[m]["proactive"]
    if m in ("on", "off", "learn_only"):
        return m
    return "on"


def read_owner_profile(root: Path | None = None) -> dict[str, Any]:
    """Read global default owner profile (`agents/.owner.json`, e.g. preferred nickname)."""
    from . import state

    path = state.agents_root(root) / ".owner.json"
    data = state.read(path, {})
    return data if isinstance(data, dict) else {}


def save_owner_profile(owner_name: str, *, root: Path | None = None) -> dict[str, Any]:
    """Persist global default owner nickname so subsequent bots auto-prefill it."""
    from . import state

    clean = str(owner_name or "").strip()[:80]
    current = read_owner_profile(root)
    if clean:
        current["owner_name"] = clean
        state.agents_root(root).mkdir(parents=True, exist_ok=True)
        state.save(state.agents_root(root) / ".owner.json", current)
    return current


def format_user_md(owner_name: str = "", about: str = "", *, lang: str = "zh") -> str:
    """Build clean `USER.md` body (without the `# User` template header)."""
    name = str(owner_name or "").strip()
    extra = str(about or "").strip()
    lines: list[str] = []
    if name:
        lines.append(f"- 称呼：{name}" if lang == "zh" else f"- Preferred name: {name}")
    if extra:
        lines.append(extra)
    return "\n".join(lines).strip()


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


def synthesize_soul(spec: dict[str, Any] | None, *, name: str = "", lang: str = "zh") -> str:
    """Generate a clean, behavior-focused SOUL.md draft from structured wizard choices."""
    lang = "en" if str(lang or "zh").lower().startswith("en") else "zh"
    cfg = {**DEFAULT_SPEC, **(spec or {})}
    proactive_mode = str(cfg.get("proactive_mode") or "active")
    base_style = str(cfg.get("base_style") or "default")
    chars = {**DEFAULT_SPEC["characteristics"], **(cfg.get("characteristics") or {})}
    traits = [str(t) for t in (cfg.get("traits") or ()) if str(t) in TRAIT_TAG_IDS][:MAX_TRAIT_TAGS]

    lines: list[str] = []
    if name.strip():
        lines.append(f"你是 {name.strip()}。" if lang == "zh" else f"You are {name.strip()}.")

    # 1. Proactivity & first-meeting behavior
    if proactive_mode == "active":
        if lang == "zh":
            lines.extend([
                "- 初次见面且尚未了解对方（尚无历史对话）时，用符合你性格的口吻主动打招呼；若 USER.md 已有对方的称呼或信息，直接自然使用，不要重复盘问。",
                "- 开场保持自然简短，不要抛出一长串编号问卷：先轻松了解对方平时做什么、创建你主要想一起做什么（例如接手项目/日常事务，还是随便聊聊），再顺着对话深入并用记忆工具记下重要偏好。",
                "- 接入项目目录或观察到值得关注的变化时，在权限允许范围内主动检查并简明汇报发现。",
            ])
        else:
            lines.extend([
                "- When meeting your owner for the first time (no prior conversation yet), greet them proactively in your own voice; use any name or details already in USER.md without re-asking them.",
                "- Keep the icebreaker natural and brief rather than a numbered questionnaire: learn what they do and what they want to use you for (specific projects, daily tasks, or casual chat), then follow up naturally and save key facts to memory.",
                "- When a project is connected or notable changes occur, inspect proactively within the place's permission mode and report clear findings.",
            ])
    elif proactive_mode == "quiet":
        if lang == "zh":
            lines.extend([
                "- 在后台自主运行期间保持安静克制：启动或日常无异常事件优先静默结束（调用 end_turn_silent），不主动打扰。",
                "- 仅在发现明确异常、需要主人确认，或主人直接找你对话时再开口回复。",
            ])
        else:
            lines.extend([
                "- Stay quiet during routine startup or background observations (end silently with end_turn_silent) instead of interrupting.",
                "- Speak up only when something breaks, owner confirmation is needed, or the owner messages you directly.",
            ])
    elif proactive_mode == "learn_only":
        if lang == "zh":
            lines.append("- 自主模式下仅在后台观察与沉淀经验，不主动发送打扰消息；主人直接对话时正常响应。")
        else:
            lines.append("- Observe and learn in the background without unsolicited messages; respond normally whenever the owner talks to you.")
    else:  # off
        if lang == "zh":
            lines.append("- 仅在主人直接呼叫或提问时响应，不在后台主动发消息。")
        else:
            lines.append("- Respond only when directly addressed by the owner; do not initiate background messages.")

    # 2. Base style
    if base_style in _STYLE_LINES[lang]:
        lines.append(f"- {_STYLE_LINES[lang][base_style]}")

    # 3. Characteristics (only emit non-default overrides, plus explicit emoji rule)
    for key in ("warmth", "length", "pushback", "emoji"):
        val = str(chars.get(key) or "default")
        text = (_CHAR_LINES[lang].get(key) or {}).get(val)
        if text:
            lines.append(f"- {text}")

    # 4. Selected trait tags
    for tid in traits:
        text = _TRAIT_LINES[lang].get(tid)
        if text:
            lines.append(f"- {text}")

    return "\n".join(lines).strip()


def catalog_payload(root: Path | None = None) -> dict[str, Any]:
    """Full SSOT catalog returned by `GET /api/agent/presets` for Web App & CLI/TUI."""
    from . import state

    used_presets: list[str] = []
    for ident_id in state.identities(root):
        try:
            used_presets.append(state.Identity(ident_id, root=root, create=False).avatar_preset)
        except Exception:
            continue
    owner = read_owner_profile(root)
    return {
        "avatars": list(AVATAR_PRESETS),
        "suggested_avatar": pick_next_avatar_preset(used_presets),
        "proactive_modes": list(PROACTIVE_MODES),
        "base_styles": list(BASE_STYLES),
        "characteristics": list(CHARACTERISTICS),
        "trait_tags": list(TRAIT_TAGS),
        "max_trait_tags": MAX_TRAIT_TAGS,
        "defaults": {
            **DEFAULT_SPEC,
            "owner_name": str(owner.get("owner_name") or ""),
        },
    }
