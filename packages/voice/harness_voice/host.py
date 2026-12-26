"""Session Host extension for packages/voice (/api/voice/*).

L4 privacy & safety boundaries:
- Mounted strictly under session-keyed `/api/voice/*` routes for explicit owner actions.
- NEVER exposed as an agent tool or skill (background autonomous Life cannot record audio).
- Audio buffers stay in memory only and are discarded immediately after transcription or cancel.
- `destination = "local"` NEVER silently falls back to cloud endpoints.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Any

from harness.sdk import Problem, Settings, data as default_data_dir
from harness_voice.audio import decode_pcm_payload, encode_wav_bytes
from harness_voice.catalog import (
    default_model_for_language,
    engine_version,
    get_model,
    get_vad_model,
    normalize_language_code,
)
from harness_voice.cloud import cloud_status, transcribe_cloud
from harness_voice.normalize import merge_vocabulary, normalize_transcript
from harness_voice.polish import polish_transcript
from harness_voice.store import (
    GpuFailurePolicy,
    delete_model,
    disk_usage,
    download_model,
    engine_status,
    ensure_engine,
    find_in_external_caches,
    list_model_statuses,
    locate_model,
    register_local_model,
)
from harness_voice.supervisor import SttWorkerSupervisor

_DEFAULT_VOICE_SETTINGS = {
    "destination": "local",
    "model": "sensevoice-small",
    "language": "auto",
    "dictionary": [],
    "cleanup_llm": False,
    "acceleration": "auto",
    "streaming": True,
    "filter_silence": True,
    "strip_fillers": True,
    "idle_unload_sec": 300,
    "shortcut_mode": "auto",
    "cloud_url": "",
    "cloud_model": "whisper-1",
}


class VoiceService:
    """Host background service managing the shared voice supervisor lifecycle.

    `keep_alive()` always returns False so voice never keeps an otherwise idle host alive;
    `close()` SIGKILL-reclaims the isolated voice worker cleanly on host shutdown.
    """

    def __init__(self, server: Any) -> None:
        self.server = server
        self._lock = threading.Lock()
        self.gpu_policy = GpuFailurePolicy(gpu_enabled=lambda: self.voice_settings().get("acceleration", "auto") != "cpu")
        self.supervisor = SttWorkerSupervisor(gpu_policy=self.gpu_policy)
        self._stream_meta: dict[str, dict] = {}

    def start(self) -> None:
        return None

    def keep_alive(self) -> bool:
        return False

    def close(self) -> None:
        with self._lock:
            self._stream_meta.clear()
        self.supervisor.close()

    def _data_dir(self) -> Path:
        # HostServer/TaskServer exposes TaskHost at server.app and defines server.directory(run) as a method.
        app_obj = getattr(self.server, "app", None)
        app_dir = getattr(app_obj, "directory", None) if app_obj is not None else None
        if isinstance(app_dir, (str, Path)):
            return Path(app_dir)
        raw = getattr(self.server, "directory", None)
        if isinstance(raw, (str, Path)):
            return Path(raw)
        host_obj = getattr(self.server, "host", None)
        host_dir = getattr(host_obj, "directory", None) if host_obj is not None else None
        if isinstance(host_dir, (str, Path)):
            return Path(host_dir)
        return Path(default_data_dir())

    def voice_settings(self) -> dict:
        merged = dict(_DEFAULT_VOICE_SETTINGS)
        try:
            all_settings = Settings(self._data_dir()).get()
            saved = all_settings.get("voice") or {}
            if isinstance(saved, dict):
                merged.update(saved)
        except Exception:
            pass
        return merged

    def _effective_vocabulary(self, body: dict, cfg: dict):
        return merge_vocabulary(
            personal=cfg.get("dictionary") or (),
            project=body.get("project_dictionary") or (),
            public_context=body.get("public_context") or body.get("context_terms") or (),
        )

    def _ensure_local_ready(self, cfg: dict, *, model_id: str | None = None, language: str | None = None) -> dict:
        chosen_id = str(model_id or cfg.get("model") or "sensevoice-small")
        spec = get_model(chosen_id)
        model_file = locate_model(spec.id)
        if model_file is None:
            raise Problem(
                f"local voice model {spec.id!r} ({spec.filename}) is not downloaded yet",
                f"run `the-harness voice download {spec.id}` or call POST /api/voice/prepare",
                code="voice_model_missing",
            )
        vad_spec = get_vad_model()
        vad_file = locate_model(vad_spec.id) if cfg.get("filter_silence", True) else None
        self.supervisor.set_idle_unload_sec(int(cfg.get("idle_unload_sec", 300)))
        info = self.supervisor.ensure_ready(
            model_path=model_file,
            vad_model_path=vad_file,
            language=normalize_language_code(language if language is not None else cfg.get("language")),
            acceleration=str(cfg.get("acceleration") or "auto"),
            streaming=bool(cfg.get("streaming", True)),
            filter_silence=bool(cfg.get("filter_silence", True)),
        )
        return {"model": spec.id, **info}

    def status_payload(self) -> dict:
        cfg = self.voice_settings()
        selected_id = str(cfg.get("model") or "sensevoice-small")
        try:
            spec = get_model(selected_id)
            model_downloaded = locate_model(spec.id) is not None
        except ValueError:
            model_downloaded = False
        vad_downloaded = locate_model(get_vad_model().id) is not None
        eng = engine_status()
        c_status = cloud_status(cfg.get("cloud_url"), cfg.get("cloud_model"))
        dest = str(cfg.get("destination") or "local")
        ready = (
            (dest == "local" and eng["installed"] and model_downloaded)
            or (dest == "cloud" and c_status["configured"])
        )
        return {
            "enabled": dest != "off",
            "ready": ready,
            "destination": dest,
            "model": selected_id,
            "model_downloaded": model_downloaded,
            "vad_downloaded": vad_downloaded,
            "language": cfg.get("language", "auto"),
            "engine": eng,
            "gpu": self.gpu_policy.status(),
            "worker": self.supervisor.status(),
            "cloud": c_status,
            "disk": disk_usage(),
            "settings": cfg,
            "recommended_zh": default_model_for_language("zh"),
            "recommended_en": default_model_for_language("en"),
        }


_FALLBACK_LOCK = threading.Lock()
_FALLBACK_SERVICES: dict[int, VoiceService] = {}


def background(server: Any) -> VoiceService:
    return VoiceService(server)


def _service(server: Any) -> VoiceService:
    bg = getattr(server, "background", None)
    if isinstance(bg, dict) and isinstance(bg.get("voice"), VoiceService):
        return bg["voice"]
    key = id(server)
    with _FALLBACK_LOCK:
        svc = _FALLBACK_SERVICES.get(key)
        if svc is None:
            svc = VoiceService(server)
            _FALLBACK_SERVICES[key] = svc
        return svc


def api_status(server: Any, body: dict) -> dict:
    """GET/POST /api/voice/status"""
    return _service(server).status_payload()


def api_models(server: Any, body: dict) -> dict:
    """GET/POST /api/voice/models (list, download, delete, register, scan_cache)."""
    action = str((body or {}).get("action") or "list").strip().lower()
    if action == "download":
        model_id = str(body["model"])
        result = download_model(model_id)
        if body.get("include_vad", True) and model_id != get_vad_model().id:
            result["vad"] = download_model(get_vad_model().id)
        return {"ok": True, "result": result, "models": list_model_statuses(), "disk": disk_usage()}
    if action == "delete":
        model_id = str(body["model"])
        svc = _service(server)
        # Unload worker before deleting in case this file is mmap'd.
        svc.supervisor.unload()
        result = delete_model(model_id)
        return {"ok": True, "result": result, "models": list_model_statuses(), "disk": disk_usage()}
    if action == "register":
        model_id = str(body["model"])
        path = register_local_model(model_id, body["path"], verify_hash=bool(body.get("verify_hash", True)))
        return {"ok": True, "model": model_id, "path": str(path), "models": list_model_statuses()}
    if action == "scan_cache":
        found = {}
        for row in list_model_statuses():
            if row["downloaded"]:
                continue
            spec = get_model(row["id"])
            cached = find_in_external_caches(spec)
            if cached is not None:
                found[spec.id] = str(cached)
        return {"ok": True, "found": found, "models": list_model_statuses()}
    return {
        "engine_version": engine_version(),
        "models": list_model_statuses(),
        "disk": disk_usage(),
    }


def api_prepare(server: Any, body: dict) -> dict:
    """POST /api/voice/prepare: install venv + download selected model & Silero VAD + optional warm start."""
    svc = _service(server)
    cfg = svc.voice_settings()
    model_id = str((body or {}).get("model") or cfg.get("model") or "sensevoice-small")
    warm = bool((body or {}).get("warm", True))
    download_missing = bool((body or {}).get("download", True))
    cuda = bool((body or {}).get("cuda", False))

    engine_py = ensure_engine(cuda=cuda)
    downloads: dict[str, Any] = {}
    if download_missing:
        downloads["model"] = download_model(model_id)
        if cfg.get("filter_silence", True):
            downloads["vad"] = download_model(get_vad_model().id)

    worker_info = None
    if warm and locate_model(model_id) is not None:
        worker_info = svc._ensure_local_ready(cfg, model_id=model_id, language=(body or {}).get("language"))

    return {
        "ok": True,
        "engine_python": str(engine_py),
        "model": model_id,
        "downloads": downloads,
        "worker": worker_info or svc.supervisor.status(),
    }


def api_stream(server: Any, body: dict) -> dict:
    """POST /api/voice/stream: stateful streaming dictation (open | feed | stop | discard)."""
    svc = _service(server)
    cfg = svc.voice_settings()
    dest = str((body or {}).get("destination") or cfg.get("destination") or "local")
    if dest == "off":
        raise Problem("voice input is turned off", "set voice.destination to local or cloud", code="voice_disabled")
    if dest != "local":
        raise Problem(
            "streaming dictation requires local mode",
            "use POST /api/voice/transcribe for cloud STT or switch voice.destination to local",
            code="voice_stream_local_only",
        )

    action = str(body.get("action") or "").strip().lower()
    if action == "open":
        vocab = svc._effective_vocabulary(body, cfg)
        language = body.get("language") or cfg.get("language") or "auto"
        ready = svc._ensure_local_ready(cfg, model_id=body.get("model"), language=language)
        opened = svc.supervisor.open_stream(
            stream_id=body.get("stream_id"),
            vocabulary=[entry.term for entry in vocab],
            language=normalize_language_code(language),
        )
        with svc._lock:
            svc._stream_meta[opened["stream_id"]] = {
                "language": normalize_language_code(language),
                "vocabulary": vocab,
                "raw": bool(body.get("raw", False)),
                "cleanup_llm": bool(body.get("cleanup_llm", cfg.get("cleanup_llm", False))),
                "correction_word": str(body.get("correction_word") or ""),
                "model": ready["model"],
            }
        return {"ok": True, **opened, "model": ready["model"]}

    stream_id = str(body["stream_id"])
    if action == "feed":
        samples, sample_rate = decode_pcm_payload(body)
        res = svc.supervisor.feed_stream(stream_id, samples, sample_rate=sample_rate)
        return {"ok": True, **res}

    if action == "stop":
        res = svc.supervisor.stop_stream(stream_id)
        with svc._lock:
            meta = svc._stream_meta.pop(stream_id, None) or {}
        raw_text = str(res.get("text") or "").strip()
        language = meta.get("language", cfg.get("language", "auto"))
        vocab = meta.get("vocabulary") or svc._effective_vocabulary(body, cfg)
        if meta.get("raw") or body.get("raw"):
            cleaned = raw_text
        else:
            cleaned = normalize_transcript(
                raw_text,
                language=language,
                dictionary=vocab,
                strip_filler_words=bool(cfg.get("strip_fillers", True)),
            )
        polished = False
        if cleaned and not (meta.get("raw") or body.get("raw")) and (meta.get("cleanup_llm") or body.get("cleanup_llm")):
            cleaned, polished = polish_transcript(
                cleaned,
                vocabulary=vocab,
                correction_word=str(meta.get("correction_word") or body.get("correction_word") or ""),
            )
        return {
            "ok": True,
            "stream_id": stream_id,
            "text": cleaned,
            "raw_text": raw_text,
            "polished": polished,
            "engine": "transcribe-cpp",
            "backend": res.get("backend"),
            "model": meta.get("model") or cfg.get("model"),
        }

    if action == "discard":
        with svc._lock:
            svc._stream_meta.pop(stream_id, None)
        res = svc.supervisor.discard_stream(stream_id)
        return {"ok": True, **res}

    raise ValueError(f"unknown stream action {action!r}; expected open, feed, stop, or discard")


def api_transcribe(server: Any, body: dict) -> dict:
    """POST /api/voice/transcribe: one-shot local or cloud STT (never silently switches local->cloud)."""
    svc = _service(server)
    cfg = svc.voice_settings()
    dest = str(body.get("destination") or cfg.get("destination") or "local").strip().lower()
    if dest == "off":
        raise Problem("voice input is turned off", "set voice.destination to local or cloud", code="voice_disabled")

    samples, sample_rate = decode_pcm_payload(body)
    vocab = svc._effective_vocabulary(body, cfg)
    language = normalize_language_code(body.get("language") or cfg.get("language") or "auto")

    if dest == "local":
        ready = svc._ensure_local_ready(cfg, model_id=body.get("model"), language=language)
        result = svc.supervisor.transcribe(
            samples,
            sample_rate=sample_rate,
            vocabulary=[entry.term for entry in vocab],
            language=language,
        )
        raw_text = result["text"]
        engine_name = "transcribe-cpp"
        backend = result.get("backend")
        model_used = ready["model"]
    elif dest == "cloud":
        wav_bytes = encode_wav_bytes(samples, sample_rate=sample_rate)
        result = transcribe_cloud(
            wav_bytes,
            base_url=body.get("cloud_url") or cfg.get("cloud_url"),
            model=body.get("cloud_model") or cfg.get("cloud_model"),
            language=language,
            vocabulary=vocab,
        )
        raw_text = result["text"]
        engine_name = "cloud"
        backend = "cloud"
        model_used = result["model"]
    else:
        raise ValueError(f"unknown voice destination {dest!r}; expected local, cloud, or off")

    use_raw = bool(body.get("raw", False))
    if use_raw:
        cleaned = raw_text
    else:
        cleaned = normalize_transcript(
            raw_text,
            language=language,
            dictionary=vocab,
            strip_filler_words=bool(cfg.get("strip_fillers", True)),
        )

    polished = False
    want_polish = bool(body.get("cleanup_llm", cfg.get("cleanup_llm", False)))
    if cleaned and not use_raw and want_polish:
        cleaned, polished = polish_transcript(
            cleaned,
            vocabulary=vocab,
            correction_word=str(body.get("correction_word") or ""),
        )

    return {
        "ok": True,
        "text": cleaned,
        "raw_text": raw_text,
        "polished": polished,
        "destination": dest,
        "engine": engine_name,
        "backend": backend,
        "model": model_used,
        "language": language,
    }


def api_unload(server: Any, body: dict) -> dict:
    """POST /api/voice/unload: immediately SIGKILL the voice worker to release RAM/VRAM."""
    svc = _service(server)
    with svc._lock:
        svc._stream_meta.clear()
    res = svc.supervisor.unload()
    return {"ok": True, **res}


api = {
    "status": api_status,
    "models": api_models,
    "prepare": api_prepare,
    "stream": api_stream,
    "transcribe": api_transcribe,
    "unload": api_unload,
}

# Bytes a request to a voice route may send (default HttpServer cap is 1 MB):
# up to 5 min of 16 kHz float32 base64 PCM (~26 MB) for one-shot transcribe/cloud upload.
api_limits = {
    "transcribe": 32 * 1024 * 1024,
    "stream": 8 * 1024 * 1024,
}
