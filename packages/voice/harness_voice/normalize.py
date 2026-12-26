"""0-LLM deterministic transcript normalization, filler removal, and CJK-aware dictionary matching."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable, Sequence

from harness_voice import MAX_DICTIONARY_ENTRIES

# English and European filler words (ported from t3code/fillerWords.ts with strict word boundaries).
_LATIN_FILLERS = (
    "uh", "uhh", "uhhh", "um", "umm", "ummm", "er", "err", "erm", "ah", "ahh", "hm", "hmm", "hmmm",
    "äh", "ähm", "hm", "euh", "eh", "em",
)
_LATIN_FILLER_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(w) for w in _LATIN_FILLERS) + r")(?![A-Za-z0-9_])[\s,，、]*",
    re.IGNORECASE,
)

# Isolated Chinese hesitation fillers only when standalone at start or surrounded by pauses/punctuation,
# so genuine words like "那个文件" or "嗯哼" inside fluent phrases aren't damaged.
_ZH_LEADING_FILLER_RE = re.compile(r"^(?:(?:嗯+|呃+|啊+|哦+|那个)[，,、。.\s]+)+")
_ZH_MID_FILLER_RE = re.compile(r"([，,、。！？!?\s]+)(?:嗯+|呃+|啊+)(?=[，,、。！？!?\s]+|$)")
_ZH_ONLY_FILLER_RE = re.compile(r"^[嗯呃啊哦唉嘿哈\s，,、。！？!?…~.]+$")

# Pure punctuation / whitespace hallucinations produced by ASR on background noise.
_PUNCT_ONLY_RE = re.compile(r"^[\s\.,!?;:\"'`~…·—\-_/\\()\[\]{}<>|，。！？；：、“”‘’（）【】《》]+$")

# Tokenization for fuzzy word snapping: keep ASCII/Latin words and identifiers as units without swallowing trailing punctuation.
_WORD_SPAN_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._+-]*[A-Za-z0-9+])?")
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z0-9]")

# Maximum normalized edit distance for fuzzy dictionary snapping (matches t3code's 0.18 threshold).
FUZZY_DISTANCE_THRESHOLD = 0.18


@dataclass(frozen=True)
class DictionaryEntry:
    term: str
    aliases: tuple[str, ...] = ()
    allow_fuzzy: bool = True

    def as_dict(self) -> dict:
        return {"term": self.term, "aliases": ", ".join(self.aliases)}


def _parse_aliases(raw) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts = re.split(r"[,，;\n]+", raw)
    elif isinstance(raw, (list, tuple)):
        parts = [str(item) for item in raw]
    else:
        raise ValueError("aliases must be a comma-separated string or list of strings")
    cleaned: list[str] = []
    seen: set[str] = set()
    for part in parts:
        alias = str(part).strip()
        if not alias:
            continue
        key = alias.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(alias)
    return tuple(cleaned)


def check_dictionary(value) -> list[dict]:
    """Settings validator for voice.dictionary (up to MAX_DICTIONARY_ENTRIES entries)."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("dictionary must be a list of {term, aliases} entries")
    if len(value) > MAX_DICTIONARY_ENTRIES:
        raise ValueError(f"dictionary has at most {MAX_DICTIONARY_ENTRIES} entries")
    out: list[dict] = []
    seen: set[str] = set()
    for item in value:
        if isinstance(item, str):
            term = item.strip()
            aliases: tuple[str, ...] = ()
        elif isinstance(item, dict):
            unknown = set(item) - {"term", "aliases"}
            if unknown:
                raise ValueError(f"unknown dictionary entry keys: {sorted(unknown)}")
            term = str(item.get("term") or "").strip()
            aliases = _parse_aliases(item.get("aliases"))
        else:
            raise ValueError("each dictionary entry must be {term, aliases?}")
        if not term:
            raise ValueError("each dictionary entry needs a non-empty term")
        if len(term) > 120:
            raise ValueError(f"dictionary term {term[:24]!r} exceeds 120 characters")
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        entry = {"term": term}
        if aliases:
            entry["aliases"] = ", ".join(aliases)
        out.append(entry)
    return out


def coerce_dictionary(raw: Iterable | None) -> tuple[DictionaryEntry, ...]:
    """Convert raw config/request entries into normalized DictionaryEntry objects."""
    if not raw:
        return ()
    entries: list[DictionaryEntry] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, DictionaryEntry):
            term = item.term.strip()
            aliases = item.aliases
            allow_fuzzy = item.allow_fuzzy
        elif isinstance(item, str):
            term = item.strip()
            aliases = ()
            allow_fuzzy = True
        elif isinstance(item, dict):
            term = str(item.get("term") or "").strip()
            aliases = _parse_aliases(item.get("aliases"))
            allow_fuzzy = bool(item.get("allow_fuzzy", True))
        else:
            continue
        if not term:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        entries.append(DictionaryEntry(term=term, aliases=aliases, allow_fuzzy=allow_fuzzy))
    return tuple(entries)


def merge_vocabulary(
    *,
    personal: Iterable | None = None,
    project: Iterable | None = None,
    public_context: Iterable[str] | None = None,
    limit: int = MAX_DICTIONARY_ENTRIES,
) -> tuple[DictionaryEntry, ...]:
    """Merge project dictionary > personal dictionary > public identifiers, capped at `limit`."""
    merged: list[DictionaryEntry] = []
    seen: set[str] = set()

    for source in (coerce_dictionary(project), coerce_dictionary(personal)):
        for entry in source:
            key = entry.term.casefold()
            if key in seen:
                continue
            seen.add(key)
            merged.append(entry)
            if len(merged) >= limit:
                return tuple(merged)

    for raw_term in public_context or ():
        term = str(raw_term or "").strip()
        if not term or len(term) < 2 or len(term) > 80:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        # Auto-collected public context (folder/bot names) participates in ASR hotwords and exact
        # casing, but never fuzzy Soundex rewriting of ordinary words (e.g. agent -> agents).
        merged.append(DictionaryEntry(term=term, allow_fuzzy=False))
        if len(merged) >= limit:
            break
    return tuple(merged)


def format_context_prompt(vocabulary: Sequence[DictionaryEntry | str]) -> str:
    """Format hotwords for Whisper `context_prompt` (Orca-verified reversed comma list + period).

    Whisper preserves the end of long prompts, so highest-priority terms go last,
    and ending with a period prevents Whisper from dropping sentence-final punctuation.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for item in vocabulary:
        term = item.term if isinstance(item, DictionaryEntry) else str(item or "").strip()
        if not term:
            continue
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            terms.append(term)
    if not terms:
        return ""
    return ", ".join(reversed(terms)) + "."


def _is_cjk(ch: str) -> bool:
    return bool(ch and _CJK_CHAR_RE.match(ch))


def _is_latin_word_char(ch: str) -> bool:
    return bool(ch and (ch.isascii() and (ch.isalnum() or ch == "_")))


def _soundex(word: str) -> str:
    """Classic American Soundex for ASCII tokens (length 4), empty for non-ASCII."""
    letters = "".join(ch for ch in word.upper() if "A" <= ch <= "Z")
    if not letters:
        return ""
    mapping = {
        "B": "1", "F": "1", "P": "1", "V": "1",
        "C": "2", "G": "2", "J": "2", "K": "2", "Q": "2", "S": "2", "X": "2", "Z": "2",
        "D": "3", "T": "3",
        "L": "4",
        "M": "5", "N": "5",
        "R": "6",
    }
    first = letters[0]
    digits: list[str] = []
    prev = mapping.get(first, "")
    for ch in letters[1:]:
        code = mapping.get(ch, "")
        if code and code != prev:
            digits.append(code)
        prev = code
    return (first + "".join(digits) + "000")[:4]


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _normalized_distance(a: str, b: str) -> float:
    denom = max(len(a), len(b), 1)
    return _levenshtein(a, b) / denom


def _replace_exact_boundary(text: str, needle: str, replacement: str) -> str:
    """Replace `needle` with `replacement` respecting identifier boundaries while allowing CJK neighbors."""
    if not needle:
        return text
    first_latin = _is_latin_word_char(needle[0])
    last_latin = _is_latin_word_char(needle[-1])
    pattern_parts: list[str] = []
    if first_latin:
        # Guard hyphens and dotted identifiers (e.g. do not match "harness" inside "the-harness"
        # or "cpp" inside "transcribe.cpp"), while still allowing sentence punctuation.
        pattern_parts.append(r"(?<![A-Za-z0-9_-])(?<![A-Za-z0-9_]\.)")
    # Allow flexible whitespace/hyphens inside multi-word ASCII aliases.
    escaped = re.escape(needle)
    escaped = re.sub(r"\\ ", r"[\\s\\-]+", escaped)
    pattern_parts.append(escaped)
    if last_latin:
        pattern_parts.append(r"(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9_])")
    flags = re.IGNORECASE if needle.isascii() else 0
    pattern = re.compile("".join(pattern_parts), flags)
    return pattern.sub(lambda _m: replacement, text)


def apply_dictionary(text: str, entries: Sequence[DictionaryEntry]) -> str:
    """Apply exact alias replacements (CJK-compatible) and fuzzy Soundex/edit-distance snapping."""
    if not text or not entries:
        return text

    result = text
    # Pass 1: exact aliases and case-insensitive exact canonical terms (longest needles first).
    exact_pairs: list[tuple[str, str]] = []
    for entry in entries:
        for alias in entry.aliases:
            exact_pairs.append((alias, entry.term))
        exact_pairs.append((entry.term, entry.term))
    exact_pairs.sort(key=lambda pair: len(pair[0]), reverse=True)

    for needle, replacement in exact_pairs:
        result = _replace_exact_boundary(result, needle, replacement)

    # Pass 2: fuzzy Soundex + edit distance <= 0.18 for explicit user/project Latin terms (len >= 5).
    fuzzy_targets: list[tuple[str, str, str]] = []
    for entry in entries:
        if not entry.allow_fuzzy:
            continue
        term = entry.term
        if term.isascii() and " " not in term and len(term) >= 5 and any(ch.isalpha() for ch in term):
            compact = re.sub(r"[^a-z0-9]", "", term.lower())
            if len(compact) >= 5:
                fuzzy_targets.append((term, compact, _soundex(compact)))
    if not fuzzy_targets:
        return result

    def _snap(match: re.Match) -> str:
        token = match.group(0)
        if len(token) < 5:
            return token
        compact = re.sub(r"[^a-z0-9]", "", token.lower())
        if len(compact) < 5:
            return token
        tok_sx = _soundex(compact)
        best_term: str | None = None
        best_dist = FUZZY_DISTANCE_THRESHOLD + 1e-9
        for term, target_compact, target_sx in fuzzy_targets:
            if compact == target_compact:
                return term
            dist = _normalized_distance(compact, target_compact)
            # Require either direct edit distance <= 0.18, or matching Soundex with distance <= 0.25.
            if dist <= FUZZY_DISTANCE_THRESHOLD and dist < best_dist:
                best_dist = dist
                best_term = term
            elif tok_sx and tok_sx == target_sx and dist <= 0.25 and dist < best_dist:
                best_dist = dist
                best_term = term
        return best_term if best_term is not None else token

    return _WORD_SPAN_RE.sub(_snap, result)


def strip_fillers(text: str, language: str = "auto") -> str:
    """Deterministically remove spoken hesitation fillers without altering real content."""
    if not text:
        return ""
    out = text.strip()
    if not out:
        return ""
    if _ZH_ONLY_FILLER_RE.fullmatch(out):
        return ""
    # Preserve slash commands verbatim (e.g. "/compact").
    if out.startswith("/"):
        return out
    out = _LATIN_FILLER_RE.sub("", out)
    lang = (language or "auto").split("-", 1)[0].lower()
    if lang in ("auto", "zh", "yue", "ja", "ko") or _CJK_CHAR_RE.search(out):
        out = _ZH_LEADING_FILLER_RE.sub("", out)
        out = _ZH_MID_FILLER_RE.sub(r"\1", out)
    # Collapse doubled spaces and clean orphaned leading punctuation.
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"^[，,、;；:\s]+", "", out)
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = out.strip()
    if not out or _PUNCT_ONLY_RE.fullmatch(out):
        return ""
    return out


def append_transcript(left: str, right: str) -> str:
    """Join two transcript chunks with CJK-aware spacing."""
    a = (left or "").strip()
    b = (right or "").strip()
    if not a:
        return b
    if not b:
        return a
    last = a[-1]
    first = b[0]
    if _is_cjk(last) and _is_cjk(first):
        return a + b
    if first in ",.;:!?，。！？；：、)]}）》】":
        return a + b
    if last in "([{（《【":
        return a + b
    return f"{a} {b}"


def _space_cjk_and_ascii(text: str) -> str:
    text = re.sub(r"([\u3400-\u9fff])([A-Za-z0-9])", r"\1 \2", text)
    text = re.sub(r"([A-Za-z0-9])([\u3400-\u9fff])", r"\1 \2", text)
    return text


def normalize_transcript(
    text: str,
    *,
    language: str = "auto",
    dictionary: Sequence[DictionaryEntry] = (),
    strip_filler_words: bool = True,
    space_cjk_ascii: bool = False,
) -> str:
    """Run the complete 0-LLM transcript cleanup pipeline."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    if _PUNCT_ONLY_RE.fullmatch(cleaned):
        return ""
    if strip_filler_words:
        cleaned = strip_fillers(cleaned, language=language)
        if not cleaned:
            return ""
    if dictionary:
        cleaned = apply_dictionary(cleaned, dictionary)
    if space_cjk_ascii:
        cleaned = _space_cjk_and_ascii(cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
    if _PUNCT_ONLY_RE.fullmatch(cleaned):
        return ""
    return cleaned
