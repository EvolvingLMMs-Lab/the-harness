"""Verified GGUF model catalog and language helpers for packages/voice."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from typing import Iterable

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = PACKAGE_ROOT / "catalog.json"

_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_DEFAULT_HF_ENDPOINT = "https://huggingface.co"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    role: str
    name: str
    repo: str
    revision: str
    filename: str
    size: int
    sha256: str
    license: str
    sample_rate: int = 16000
    family: str = ""
    title_en: str = ""
    title_zh: str = ""
    languages: tuple[str, ...] = ()
    suggested_for: tuple[str, ...] = ()
    supports_streaming: bool = False
    supports_language_detection: bool = True
    supports_translation: bool = False
    supports_context_prompt: bool = False
    supports_vocabulary: bool = False
    recommended: bool = False
    frame_samples: int = 0

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "role": self.role,
            "family": self.family,
            "name": self.name,
            "title_en": self.title_en or self.name,
            "title_zh": self.title_zh or self.title_en or self.name,
            "repo": self.repo,
            "revision": self.revision,
            "filename": self.filename,
            "size": self.size,
            "sha256": self.sha256,
            "license": self.license,
            "sample_rate": self.sample_rate,
            "languages": list(self.languages),
            "suggested_for": list(self.suggested_for),
            "supports_streaming": self.supports_streaming,
            "supports_language_detection": self.supports_language_detection,
            "supports_translation": self.supports_translation,
            "supports_context_prompt": self.supports_context_prompt,
            "supports_vocabulary": self.supports_vocabulary,
            "recommended": self.recommended,
            **({"frame_samples": self.frame_samples} if self.frame_samples else {}),
        }

    def download_urls(self) -> list[str]:
        """Return ordered candidate download URLs (configured HF_ENDPOINT / mirror -> Hugging Face)."""
        urls: list[str] = []
        hf_endpoint = (os.environ.get("HF_ENDPOINT") or "").strip().rstrip("/")
        if hf_endpoint:
            urls.append(f"{hf_endpoint}/{self.repo}/resolve/{self.revision}/{self.filename}")
        custom_mirror = (os.environ.get("HARNESS_VOICE_MIRROR_URL") or "").strip().rstrip("/")
        if custom_mirror:
            mirror_url = f"{custom_mirror}/{self.repo}/resolve/{self.revision}/{self.filename}"
            if mirror_url not in urls:
                urls.append(mirror_url)
        primary = f"{_DEFAULT_HF_ENDPOINT}/{self.repo}/resolve/{self.revision}/{self.filename}"
        if primary not in urls:
            urls.append(primary)
        return urls


def _spec_from_row(row: dict) -> ModelSpec:
    return ModelSpec(
        id=str(row["id"]),
        role=str(row.get("role") or "asr"),
        family=str(row.get("family") or ""),
        name=str(row["name"]),
        title_en=str(row.get("title_en") or row["name"]),
        title_zh=str(row.get("title_zh") or row.get("title_en") or row["name"]),
        repo=str(row["repo"]),
        revision=str(row["revision"]),
        filename=str(row["filename"]),
        size=int(row["size"]),
        sha256=str(row["sha256"]).lower(),
        license=str(row.get("license") or "other"),
        sample_rate=int(row.get("sample_rate") or 16000),
        languages=tuple(str(lang) for lang in (row.get("languages") or ())),
        suggested_for=tuple(str(lang) for lang in (row.get("suggested_for") or ())),
        supports_streaming=bool(row.get("supports_streaming", False)),
        supports_language_detection=bool(row.get("supports_language_detection", True)),
        supports_translation=bool(row.get("supports_translation", False)),
        supports_context_prompt=bool(row.get("supports_context_prompt", False)),
        supports_vocabulary=bool(row.get("supports_vocabulary", False)),
        recommended=bool(row.get("recommended", False)),
        frame_samples=int(row.get("frame_samples") or 0),
    )


@lru_cache(maxsize=1)
def _raw_catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def engine_version() -> str:
    return str(_raw_catalog().get("engine_version") or "0.6.0")


def list_models() -> tuple[ModelSpec, ...]:
    """Return all curated ASR models in catalog order."""
    return tuple(_spec_from_row(row) for row in _raw_catalog().get("models", ()))


def get_vad_model() -> ModelSpec:
    """Return the companion Silero VAD GGUF model spec."""
    return _spec_from_row(_raw_catalog()["vad"])


def get_model(model_id: str) -> ModelSpec:
    """Lookup an ASR or VAD model spec by ID or filename."""
    wanted = str(model_id or "").strip()
    vad = get_vad_model()
    if wanted in (vad.id, vad.filename):
        return vad
    for spec in list_models():
        if wanted in (spec.id, spec.filename, spec.repo):
            return spec
    known = ", ".join(spec.id for spec in list_models())
    raise ValueError(f"unknown voice model {model_id!r}; expected one of: {known}")


def default_model_for_language(language: str | None) -> str:
    """Pick the recommended default model ID for a UI/spoken language code."""
    code = normalize_language_code(language)
    if code in ("", "auto"):
        return "sensevoice-small"
    base = code.split("-", 1)[0]
    for spec in list_models():
        if base in spec.suggested_for:
            return spec.id
    return "parakeet-tdt-0.6b-v3"


def normalize_language_code(value: str | None) -> str:
    raw = str(value or "").strip()
    if not raw or raw.lower() in ("auto", "system"):
        return "auto"
    parts = raw.replace("_", "-").split("-")
    if len(parts) == 1:
        return parts[0].lower()
    return parts[0].lower() + "-" + "-".join(p.upper() if len(p) == 2 else p for p in parts[1:])


def check_language(value) -> str:
    """Settings validator for voice.language."""
    text = normalize_language_code(value)
    if text == "auto" or _LANGUAGE_RE.fullmatch(text):
        return text
    raise ValueError("auto or an ISO-639-1 / BCP-47 language code such as zh, en, ja, ko")


def resolve_model_language(supported_languages: Iterable[str], requested: str | None) -> str | None:
    """Map an ISO-639-1 setting (e.g. 'zh', 'ko') to a model's exact language/locale tag.

    Nemotron models advertise locale codes (e.g. 'ko-KR', 'zh-CN') and reject bare ISO codes.
    """
    code = normalize_language_code(requested)
    if code in ("", "auto"):
        return None
    supported = [str(item).strip() for item in supported_languages if str(item).strip()]
    if not supported:
        return code
    lower_map = {item.lower(): item for item in supported}
    if code.lower() in lower_map:
        return lower_map[code.lower()]
    base = code.split("-", 1)[0].lower()
    if base in lower_map:
        return lower_map[base]
    prefix = f"{base}-"
    for item in supported:
        if item.lower().startswith(prefix):
            return item
    return None


def model_setting_options() -> list[dict]:
    """Dynamic choice options callback for packages/voice/settings.toml."""
    return [
        {"value": spec.id, "en": spec.title_en, "zh": spec.title_zh}
        for spec in list_models()
    ]
