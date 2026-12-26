"""Optional post-transcription text polishing (OFF by default).

Reuses the user's already-configured chat model via a zero-context, zero-tool completion
inside an empty temporary directory. Never sends audio and never reads workspace files.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from typing import Callable, Sequence

from harness.sdk import first
from harness_voice.normalize import DictionaryEntry, apply_dictionary

POLISH_SYSTEM_PROMPT = (
    "Clean up the speech-to-text transcript below. Fix punctuation, spacing, and obvious "
    "speech-recognition typos without adding information or changing meaning. "
    "Return only the cleaned transcript text with no preamble or quotes."
)


def build_polish_prompt(
    transcript: str,
    *,
    vocabulary: Sequence[DictionaryEntry] = (),
    correction_word: str = "",
) -> str:
    parts = [f"Transcript:\n{transcript}"]
    if vocabulary:
        terms = ", ".join(entry.term for entry in vocabulary[:50])
        parts.append(f"Preferred spellings: {terms}")
    if correction_word.strip():
        parts.append(
            f"If the speaker says {correction_word.strip()!r} to self-correct a phrase, "
            "keep only the corrected wording."
        )
    return "\n\n".join(parts)


def polish_transcript(
    transcript: str,
    *,
    vocabulary: Sequence[DictionaryEntry] = (),
    correction_word: str = "",
    completer: Callable[..., str] | None = None,
    config: dict | None = None,
    timeout: float = 12.0,
) -> tuple[str, bool]:
    """Optionally polish `transcript` using an existing zero-context text model channel.

    Returns `(text, polished)`. On any unavailability, timeout, or empty reply, safely
    returns the original 0-LLM transcript with `polished=False`.
    """
    cleaned = str(transcript or "").strip()
    if not cleaned:
        return "", False

    fn = completer or first("blank_complete")
    if not callable(fn):
        return cleaned, False

    prompt = build_polish_prompt(cleaned, vocabulary=vocabulary, correction_word=correction_word)
    # Run inside an isolated empty directory without mutating process-global cwd.
    with tempfile.TemporaryDirectory(prefix="harness-voice-polish-") as tmp_dir:
        isolated_cfg = {**(config or {}), "cwd": str(Path(tmp_dir))}
        try:
            raw = fn(
                isolated_cfg,
                system_prompt=POLISH_SYSTEM_PROMPT,
                prompt=prompt,
                timeout=timeout,
            )
        except Exception:
            return cleaned, False

    candidate = str(raw or "").strip()
    if not candidate:
        return cleaned, False
    if vocabulary:
        candidate = apply_dictionary(candidate, vocabulary)
    return candidate, True
