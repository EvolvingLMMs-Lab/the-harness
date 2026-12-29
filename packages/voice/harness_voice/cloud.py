"""Pure-stdlib OpenAI-compatible /v1/audio/transcriptions cloud STT fallback client.

Never stores API keys in files; reads strictly from HARNESS_STT_API_KEY or OPENAI_API_KEY.
"""

from __future__ import annotations

import json
import os
import secrets
from typing import Sequence
import urllib.error
import urllib.request

from harness.sdk import Problem
from harness_voice.normalize import DictionaryEntry, format_context_prompt

DEFAULT_CLOUD_BASE_URL = "https://api.openai.com/v1"
DEFAULT_CLOUD_MODEL = "whisper-1"


def cloud_api_key() -> tuple[str | None, str | None]:
    """Return (api_key, env_var_name) from environment variables only."""
    for env_name in ("HARNESS_STT_API_KEY", "OPENAI_API_KEY"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val, env_name
    return None, None


def cloud_base_url(configured: str | None = None) -> str:
    raw = (configured or os.environ.get("HARNESS_STT_BASE_URL") or DEFAULT_CLOUD_BASE_URL).strip()
    return raw.rstrip("/")


def cloud_status(configured_url: str | None = None, configured_model: str | None = None) -> dict:
    key, env_name = cloud_api_key()
    return {
        "configured": bool(key),
        "key_env": env_name or "HARNESS_STT_API_KEY / OPENAI_API_KEY",
        "base_url": cloud_base_url(configured_url),
        "model": (configured_model or DEFAULT_CLOUD_MODEL).strip() or DEFAULT_CLOUD_MODEL,
    }


def _encode_multipart(fields: list[tuple[str, str]], file_field: tuple[str, str, bytes, str]) -> tuple[bytes, str]:
    boundary = f"----HarnessVoice{secrets.token_hex(12)}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    field_name, filename, content, content_type = file_field
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def transcribe_cloud(
    wav_bytes: bytes,
    *,
    base_url: str | None = None,
    model: str | None = None,
    language: str | None = None,
    vocabulary: Sequence[DictionaryEntry | str] = (),
    timeout: float = 60.0,
) -> dict:
    """POST WAV bytes to an OpenAI-compatible /audio/transcriptions endpoint."""
    api_key, _env_name = cloud_api_key()
    if not api_key:
        raise Problem(
            "cloud speech-to-text requires an API key in the environment",
            "export HARNESS_STT_API_KEY or OPENAI_API_KEY, or switch voice.destination to local",
            code="voice_cloud_no_key",
        )
    endpoint = cloud_base_url(base_url)
    if not endpoint.endswith("/audio/transcriptions"):
        endpoint = f"{endpoint}/audio/transcriptions"
    chosen_model = (model or DEFAULT_CLOUD_MODEL).strip() or DEFAULT_CLOUD_MODEL

    fields: list[tuple[str, str]] = [("model", chosen_model), ("response_format", "json")]
    lang = (language or "").strip().lower()
    if lang and lang != "auto":
        fields.append(("language", lang.split("-", 1)[0]))
    prompt = format_context_prompt(vocabulary)
    if prompt:
        fields.append(("prompt", prompt))

    body, content_type = _encode_multipart(fields, ("file", "dictation.wav", wav_bytes, "audio/wav"))
    req = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": content_type,
            "Accept": "application/json",
            "User-Agent": "the-harness-voice/0.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:400]
        raise Problem(
            f"cloud STT request failed (HTTP {error.code}): {detail}",
            "verify voice.cloud_url, voice.cloud_model, and HARNESS_STT_API_KEY / OPENAI_API_KEY",
            code="voice_cloud_http_error",
        ) from None
    except Exception as error:
        raise Problem(
            f"cloud STT request failed: {error}",
            "check network connectivity or switch voice.destination to local",
            code="voice_cloud_network_error",
        ) from None

    try:
        parsed = json.loads(raw)
        text = str(parsed.get("text") or "").strip() if isinstance(parsed, dict) else raw.strip()
    except ValueError:
        text = raw.strip()
    return {
        "text": text,
        "engine": "cloud",
        "backend": "cloud",
        "model": chosen_model,
    }
