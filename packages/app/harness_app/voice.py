"""Local desktop voice endpoints for Ghost Bot (ASR + sentence-level streaming TTS).

Exposed via `host.py` as `/api/app/voice`:
  GET  /api/app/voice
       Returns engine readiness, default voices, and triggers background ASR warmup.
  POST /api/app/voice  {"action": "transcribe", "audio_base64": "...", "mime": "audio/webm"}
       Transcribes recorded user audio with local faster-whisper (int8 CPU, greedy fast decode).
  POST /api/app/voice  {"action": "speak", "text": "...", "voice": "..."}
       Cleans Markdown and synthesizes natural speech (MP3 bytes) via edge-tts with LRU cache.
  POST /api/app/voice  {"action": "simulate_speech", "text": "...", "voice": "..."}
       Synthesizes a simulated user utterance (MP3 bytes) for hands-free / mic-less testing.
"""
from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from .attachments import file_response

DEFAULT_VOICE_ZH = "zh-CN-XiaoxiaoNeural"
DEFAULT_VOICE_EN = "en-US-AriaNeural"
DEFAULT_SIM_VOICE_ZH = "zh-CN-YunxiNeural"
DEFAULT_SIM_VOICE_EN = "en-US-GuyNeural"
DEFAULT_TTS_RATE = "+12%"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_MD_SYNTAX_RE = re.compile(r"[*_~#>]+")
_WHITESPACE_RE = re.compile(r"\s+")

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODEL = None
_WARMUP_STARTED = False

_TTS_CACHE_LOCK = threading.Lock()
_TTS_CACHE: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_TTS_CACHE_MAX = 64


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def clean_for_speech(text: str) -> str:
    """Strip Markdown/code artifacts so TTS reads natural prose."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    has_code = bool(_FENCED_CODE_RE.search(raw))
    cleaned = _FENCED_CODE_RE.sub(" ", raw)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _MD_SYNTAX_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned and has_code:
        return "代码已发在对话里。" if _has_cjk(raw) else "I have put the code in the chat."
    return cleaned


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
                    "faster-whisper is not installed. Run: pip install faster-whisper edge-tts"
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


def _maybe_warmup_whisper() -> None:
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


async def _synthesize_edge_tts(text: str, voice: str, rate: str = DEFAULT_TTS_RATE) -> bytes:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError(
            "edge-tts is not installed. Run: pip install faster-whisper edge-tts"
        ) from exc

    comm = edge_tts.Communicate(text, voice=voice, rate=rate)
    chunks: list[bytes] = []
    async for chunk in comm.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


def _run_async(coro):
    try:
        return asyncio.run(coro)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


def _synthesize_cached(text: str, voice: str, rate: str) -> bytes:
    cache_key = (voice, rate, text)
    with _TTS_CACHE_LOCK:
        cached = _TTS_CACHE.get(cache_key)
        if cached is not None:
            _TTS_CACHE.move_to_end(cache_key)
            return cached
    mp3_bytes = _run_async(_synthesize_edge_tts(text, voice=voice, rate=rate))
    if mp3_bytes:
        with _TTS_CACHE_LOCK:
            _TTS_CACHE[cache_key] = mp3_bytes
            _TTS_CACHE.move_to_end(cache_key)
            while len(_TTS_CACHE) > _TTS_CACHE_MAX:
                _TTS_CACHE.popitem(last=False)
    return mp3_bytes


def _one(body, key, default=None):
    val = body.get(key, default)
    return val[0] if isinstance(val, list) else val


def _engine_status() -> dict:
    has_asr = False
    has_tts = False
    try:
        import faster_whisper  # noqa: F401
        has_asr = True
    except ImportError:
        pass
    try:
        import edge_tts  # noqa: F401
        has_tts = True
    except ImportError:
        pass
    if has_asr:
        _maybe_warmup_whisper()
    return {
        "ok": True,
        "ready": has_asr and has_tts,
        "asr": "faster-whisper" if has_asr else None,
        "tts": "edge-tts" if has_tts else None,
        "asr_warmed": _WHISPER_MODEL is not None,
        "default_voice_zh": DEFAULT_VOICE_ZH,
        "default_voice_en": DEFAULT_VOICE_EN,
        "default_rate": DEFAULT_TTS_RATE,
    }


def voice(server, body):
    """GET/POST /api/app/voice: status, transcribe, speak, and simulate_speech."""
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

    if action in ("speak", "simulate_speech"):
        raw_text = str(_one(body, "text") or "").strip()
        spoken = raw_text if action == "simulate_speech" else clean_for_speech(raw_text)
        if not spoken:
            return {"ok": True, "empty": True}
        chosen_voice = str(_one(body, "voice") or "").strip()
        if not chosen_voice:
            if action == "simulate_speech":
                chosen_voice = DEFAULT_SIM_VOICE_ZH if _has_cjk(spoken) else DEFAULT_SIM_VOICE_EN
            else:
                chosen_voice = DEFAULT_VOICE_ZH if _has_cjk(spoken) else DEFAULT_VOICE_EN
        rate = str(_one(body, "rate") or DEFAULT_TTS_RATE).strip() or DEFAULT_TTS_RATE
        mp3_bytes = _synthesize_cached(spoken, voice=chosen_voice, rate=rate)
        return file_response(mp3_bytes, "audio/mpeg", "speech.mp3", download=False)

    raise ValueError(f"unknown voice action {action!r}")
