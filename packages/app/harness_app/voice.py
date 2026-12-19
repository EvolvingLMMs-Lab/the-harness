"""Local desktop voice input (ASR) endpoint for Ghost Bot.

Exposed via `host.py` as `/api/app/voice`:
  GET  /api/app/voice
       Returns local ASR engine readiness and triggers background model warmup.
  POST /api/app/voice  {"action": "transcribe", "audio_base64": "...", "mime": "audio/webm"}
       Transcribes recorded microphone audio locally with faster-whisper (int8 CPU, greedy decode).
"""
from __future__ import annotations

import base64
import os
import tempfile
import threading
import time
from pathlib import Path

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODEL = None
_WARMUP_STARTED = False


def _get_whisper_model():
    global _WHISPER_MODEL
    if _WHISPER_MODEL is not None:
        return _WHISPER_MODEL
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise RuntimeError(
                    "faster-whisper is not installed. Run: pip install faster-whisper"
                ) from exc

            model_size = os.environ.get("HARNESS_VOICE_WHISPER_MODEL", "base")
            threads = min(8, max(2, os.cpu_count() or 4))
            _WHISPER_MODEL = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                cpu_threads=threads,
            )
    return _WHISPER_MODEL


def _maybe_warmup() -> None:
    global _WARMUP_STARTED
    if _WARMUP_STARTED or _WHISPER_MODEL is not None:
        return
    _WARMUP_STARTED = True

    def _run():
        try:
            _get_whisper_model()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True, name="harness-voice-warmup").start()


def _ext_from_mime(mime: str) -> str:
    m = (mime or "").split(";")[0].strip().lower()
    return {
        "audio/webm": ".webm",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp3": ".mp3",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/mp4": ".m4a",
        "audio/m4a": ".m4a",
    }.get(m, ".webm")


def _one(body, key, default=None):
    val = body.get(key, default)
    return val[0] if isinstance(val, list) else val


def _engine_status() -> dict:
    has_asr = False
    try:
        import faster_whisper  # noqa: F401
        has_asr = True
    except ImportError:
        pass
    if has_asr:
        _maybe_warmup()
    return {
        "ok": True,
        "ready": has_asr,
        "asr": "faster-whisper" if has_asr else None,
        "asr_warmed": _WHISPER_MODEL is not None,
    }


def voice(server, body):
    """GET/POST /api/app/voice: ASR status and local transcription."""
    action = str(_one(body, "action") or "").strip().lower()
    if not action:
        return _engine_status()

    if action == "transcribe":
        raw_b64 = str(_one(body, "audio_base64") or "").strip()
        if not raw_b64:
            raise ValueError("audio_base64 is required")
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        audio_bytes = base64.b64decode(raw_b64)
        if not audio_bytes:
            return {"ok": True, "text": "", "language": "", "duration_ms": 0}
        mime = str(_one(body, "mime") or "audio/webm")
        suffix = _ext_from_mime(mime)
        t0 = time.monotonic()
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = Path(tmp.name)
        try:
            model = _get_whisper_model()
            prompt = str(_one(body, "prompt") or "简体中文，Ghost Bot，The Harness。")
            segments, info = model.transcribe(
                str(tmp_path),
                initial_prompt=prompt,
                vad_filter=True,
                beam_size=1,
                best_of=1,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            text = "".join(seg.text for seg in segments).strip()
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": True,
                "text": text,
                "language": getattr(info, "language", "") or "",
                "duration_ms": elapsed_ms,
                "engine": "faster-whisper",
            }
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    raise ValueError(f"unknown voice action {action!r}")
