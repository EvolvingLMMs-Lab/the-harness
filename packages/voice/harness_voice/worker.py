"""Isolated speech-to-text worker subprocess running transcribe-cpp + Silero VAD.

Runs inside the dedicated $HARNESS_HOME/envs/voice/<hash> virtual environment so the
session host process never imports native C/C++ extensions.

Wire protocol on stdin/stdout: 4-byte big-endian unsigned integer payload length followed
by a UTF-8 JSON object. stdout is reserved exclusively for framed responses; Python print
and diagnostic logs are routed to stderr.
"""

from __future__ import annotations

from array import array
import base64
from dataclasses import dataclass, field
import json
import os
import struct
import sys
import time
from typing import Any, BinaryIO, Callable, Sequence

from harness_voice import SAMPLE_RATE
from harness_voice.audio import (
    OFFLINE_DECODE_CHUNK_SECONDS,
    OfflineAudioChunker,
    VadPauseSegmenter,
    resample_linear,
)
from harness_voice.catalog import engine_version, resolve_model_language
from harness_voice.normalize import append_transcript, format_context_prompt

MIN_SPLIT_SAMPLES = 4000  # 0.25 s at 16 kHz (recursive binary-split floor)
COMMIT_AFTER_SECONDS = 12.0
SILENCE_COVERAGE_REPORT_SECONDS = 4.0
FRAME_MAX_BYTES = 64 * 1024 * 1024


def recommended_threads(cpu_count: int | None = None) -> int:
    """Clamp ggml compute threads to [2, cores//2] so background agents are not starved."""
    cores = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 2)))
    if cores <= 2:
        return cores
    return min(cores, max(2, cores // 2))


def write_frame(stream: BinaryIO, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack(">I", len(data)))
    stream.write(data)
    stream.flush()


def read_frame(stream: BinaryIO) -> dict | None:
    header = stream.read(4)
    if not header:
        return None
    if len(header) < 4:
        raise EOFError("truncated IPC frame header")
    size = struct.unpack(">I", header)[0]
    if size > FRAME_MAX_BYTES:
        raise ValueError(f"IPC frame exceeds limit ({size} bytes)")
    buf = bytearray()
    while len(buf) < size:
        chunk = stream.read(size - len(buf))
        if not chunk:
            raise EOFError("truncated IPC frame body")
        buf.extend(chunk)
    return json.loads(buf.decode("utf-8"))


def _decode_f32_b64(encoded: str) -> array:
    raw = base64.b64decode(encoded)
    if len(raw) % 4 != 0:
        raise ValueError("invalid float32 PCM byte length")
    samples = array("f")
    samples.frombytes(raw)
    if struct.pack("=H", 1) != struct.pack("<H", 1):
        samples.byteswap()
    return samples


class SplitRetryableError(RuntimeError):
    """Raised when ASR hits output truncation or input length limits and can binary-split."""

    def __init__(self, message: str, partial_text: str = "") -> None:
        super().__init__(message)
        self.partial_text = partial_text


class BackendFailureError(RuntimeError):
    """Raised when the native compute backend (Metal/Vulkan/CUDA) fails."""


def _join_arrays(chunks: Sequence[array]) -> array:
    out = array("f")
    for chunk in chunks:
        out.extend(chunk)
    return out


class _TranscribeVadAdapter:
    """Wraps a transcribe_cpp VadSession into the VadStreamLike protocol."""

    def __init__(self, vad_session: Any) -> None:
        self._session = vad_session

    def stream_feed(self, samples: array) -> list[float]:
        result = self._session.stream_feed(samples)
        return [float(p) for p in result.probs]

    def stream_flush(self) -> list[float]:
        result = self._session.stream_flush()
        return [float(p) for p in result.probs]

    def close(self) -> None:
        close_fn = getattr(self._session, "close", None)
        if callable(close_fn):
            close_fn()


class _NativeStreamAdapter:
    """Wraps a transcribe_cpp native stream to translate backend/OOM errors into BackendFailureError."""

    def __init__(self, stream: Any, tc_mod: Any) -> None:
        self._stream = stream
        self._tc = tc_mod

    def _call(self, fn: Callable, *args, **kwargs):
        tc = self._tc
        try:
            return fn(*args, **kwargs)
        except Exception as error:
            if tc is not None:
                if isinstance(error, (tc.BackendError, tc.OutOfMemory)):
                    raise BackendFailureError(str(error)) from error
                if isinstance(error, tc.Aborted):
                    return None
            raise

    def feed(self, samples: array) -> None:
        self._call(self._stream.feed, samples)

    def text(self):
        view = self._call(self._stream.text)
        if view is None:
            return type("StreamText", (), {"committed": "", "tentative": ""})()
        return view

    def finalize(self) -> None:
        self._call(self._stream.finalize)

    def snapshot(self):
        snap = self._call(self._stream.snapshot)
        if snap is None:
            return type("Result", (), {"text": ""})()
        return snap

    def close(self) -> None:
        close_fn = getattr(self._stream, "close", None)
        if callable(close_fn):
            close_fn()


class TranscribeCppEngine:
    """Real transcribe-cpp engine adapter wrapping Model, Session, Stream, and VadSession."""

    def __init__(self) -> None:
        self._tc = None
        self._model = None
        self._session = None
        self._vad_model = None
        self.backend = "cpu"
        self.version = engine_version()
        self.sample_rate = SAMPLE_RATE
        self.supports_streaming = False
        self.supports_context_prompt = False
        self.supports_vocabulary = False
        self.languages: tuple[str, ...] = ()
        self.vad_frame_samples = 512

    def load(
        self,
        *,
        model_path: str,
        vad_model_path: str | None,
        backend: str,
        n_threads: int,
        notify_loading: Callable[[], None],
    ) -> dict:
        import transcribe_cpp as tc

        self._tc = tc
        self.version = str(getattr(tc, "__version__", engine_version()))
        notify_loading()

        try:
            self._model = tc.Model(model_path, backend=backend)
        except Exception as error:
            if isinstance(error, (tc.BackendError, tc.OutOfMemory)):
                raise BackendFailureError(str(error)) from error
            raise
        notify_loading()

        caps = self._model.capabilities
        self.sample_rate = int(getattr(caps, "native_sample_rate", SAMPLE_RATE) or SAMPLE_RATE)
        self.supports_streaming = bool(getattr(caps, "supports_streaming", False))
        self.languages = tuple(str(x) for x in (getattr(caps, "languages", ()) or ()))
        supports_fn = getattr(self._model, "supports", None)
        self.supports_context_prompt = bool(callable(supports_fn) and supports_fn("context_prompt"))
        self.supports_vocabulary = bool(callable(supports_fn) and supports_fn("vocabulary"))

        device = getattr(self._model, "device", None)
        self.backend = str(getattr(device, "device_type", None) or backend or "cpu")
        self._session = self._model.session(n_threads=n_threads)

        # Silero VAD stays on CPU (1 thread) to keep GPU free and preserve reference fidelity.
        self._vad_model = None
        if vad_model_path and os.path.isfile(vad_model_path):
            try:
                vad = tc.Model(vad_model_path, backend="cpu")
                vad_info = vad.vad_info
                if int(vad_info.sample_rate) == self.sample_rate:
                    self._vad_model = vad
                    self.vad_frame_samples = int(vad_info.frame_samples)
                else:
                    vad.close()
            except Exception as error:
                print(f"[voice-worker] Silero VAD unavailable: {error}", file=sys.stderr, flush=True)

        # Warm up compute pipelines (Metal/Vulkan shaders) during init rather than on first stop.
        warmup = array("f", [0.0]) * max(1, self.sample_rate // 2)
        if not self.supports_streaming:
            try:
                self.run(warmup, language=None, prompt=None)
            except SplitRetryableError:
                pass

        return {
            "backend": self.backend,
            "engine_version": self.version,
            "sample_rate": self.sample_rate,
            "supports_streaming": self.supports_streaming,
            "supports_context_prompt": self.supports_context_prompt,
            "supports_vocabulary": self.supports_vocabulary,
            "vad_loaded": self._vad_model is not None,
            "n_threads": n_threads,
        }

    def create_vad(self) -> _TranscribeVadAdapter | None:
        if self._vad_model is None:
            return None
        try:
            return _TranscribeVadAdapter(self._vad_model.vad_session(n_threads=1))
        except Exception:
            return None

    def _build_decode_kwargs(
        self,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"timestamps": "none"}
        if language:
            kwargs["language"] = language
        if vocabulary and self.supports_vocabulary:
            kwargs["vocabulary"] = list(vocabulary)
        elif prompt and self.supports_context_prompt:
            kwargs["prompt"] = prompt
        return kwargs

    def open_native_stream(
        self,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ) -> Any:
        tc = self._tc
        kwargs = self._build_decode_kwargs(language=language, prompt=prompt, vocabulary=vocabulary)
        try:
            stream = self._session.stream(**kwargs)
        except Exception as error:
            if tc is not None and isinstance(error, (tc.BackendError, tc.OutOfMemory)):
                raise BackendFailureError(str(error)) from error
            raise
        return _NativeStreamAdapter(stream, tc)

    def run(
        self,
        samples: array,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ) -> str:
        tc = self._tc
        kwargs = self._build_decode_kwargs(language=language, prompt=prompt, vocabulary=vocabulary)
        try:
            result = self._session.run(samples, **kwargs)
            return str(getattr(result, "text", "") or "").strip()
        except Exception as error:
            if tc is not None:
                if isinstance(error, (tc.OutputTruncated, tc.InputTooLong)):
                    partial = getattr(error, "partial_result", None)
                    partial_text = str(getattr(partial, "text", "") or "").strip() if partial is not None else ""
                    raise SplitRetryableError(str(error), partial_text=partial_text) from error
                if isinstance(error, (tc.BackendError, tc.OutOfMemory)):
                    raise BackendFailureError(str(error)) from error
                if isinstance(error, tc.Aborted):
                    return ""
            raise


class MockVoiceEngine:
    """Deterministic test engine driven by HARNESS_VOICE_MOCK_SCENARIO for offline CI tests."""

    def __init__(self, scenario: str = "normal") -> None:
        self.scenario = scenario
        self.backend = "cpu"
        self.version = engine_version()
        self.sample_rate = SAMPLE_RATE
        self.supports_streaming = scenario in ("streaming_native", "streaming_backend_error")
        self.supports_context_prompt = scenario != "vocabulary_native"
        self.supports_vocabulary = scenario == "vocabulary_native"
        self.languages: tuple[str, ...] = ("zh-CN", "en-US", "ko-KR", "ja-JP")
        self.vad_frame_samples = 512
        self._truncated_once = False
        self._decode_calls = 0

    def load(
        self,
        *,
        model_path: str,
        vad_model_path: str | None,
        backend: str,
        n_threads: int,
        notify_loading: Callable[[], None],
    ) -> dict:
        notify_loading()
        cpu_only = backend == "cpu" or os.environ.get("TRANSCRIBE_BACKEND") == "cpu"
        if not cpu_only and self.scenario == "gpu_crash_on_load":
            os._exit(139)
        if not cpu_only and self.scenario == "gpu_error_on_load":
            raise BackendFailureError("mock Vulkan device lost during load")
        if not cpu_only and self.scenario == "gpu_stall_on_load":
            time.sleep(60.0)
        if self.scenario == "slow_load":
            time.sleep(0.35)
        if self.scenario == "stderr_flood":
            # Exceed the 64 KB macOS/Linux pipe buffer to verify supervisor drains stderr.
            sys.stderr.write(("x" * 1023 + "\n") * 160)
            sys.stderr.flush()
        self.backend = "cpu" if cpu_only else "vulkan"
        notify_loading()
        return {
            "backend": self.backend,
            "engine_version": self.version,
            "sample_rate": self.sample_rate,
            "supports_streaming": self.supports_streaming,
            "supports_context_prompt": self.supports_context_prompt,
            "supports_vocabulary": self.supports_vocabulary,
            "vad_loaded": bool(vad_model_path),
            "n_threads": n_threads,
        }

    def create_vad(self):
        fail_mid = self.scenario == "vad_fail_midstream"

        class _MockVad:
            def __init__(self) -> None:
                self._buf = array("f")
                self._calls = 0

            def stream_feed(self, samples: array) -> list[float]:
                self._calls += 1
                if fail_mid and self._calls >= 2:
                    raise RuntimeError("mock Silero VAD mid-stream failure")
                self._buf.extend(samples)
                probs: list[float] = []
                while len(self._buf) >= 512:
                    frame = self._buf[:512]
                    del self._buf[:512]
                    peak = max((abs(v) for v in frame), default=0.0)
                    probs.append(0.95 if peak >= 0.05 else 0.05)
                return probs

            def stream_flush(self) -> list[float]:
                if not len(self._buf):
                    return []
                peak = max((abs(v) for v in self._buf), default=0.0)
                self._buf = array("f")
                return [0.95 if peak >= 0.05 else 0.05]

            def close(self) -> None:
                pass

        return _MockVad()

    def open_native_stream(
        self,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ):
        scenario = self.scenario
        cpu_only = self.backend == "cpu"

        class _MockStream:
            def __init__(self) -> None:
                self._samples = 0
                self._finalized = False

            def feed(self, samples: array) -> None:
                if not cpu_only and scenario == "streaming_backend_error":
                    raise BackendFailureError("mock Metal streaming backend failure")
                self._samples += len(samples)

            def text(self):
                secs = self._samples / SAMPLE_RATE
                committed = f"stream {secs:.1f}s" if secs >= 0.5 else ""
                tentative = "live" if not self._finalized else ""
                return type("StreamText", (), {"committed": committed, "tentative": tentative})()

            def finalize(self) -> None:
                self._finalized = True

            def snapshot(self):
                return type("Result", (), {"text": f"stream final {self._samples}"})()

            def close(self) -> None:
                pass

        return _MockStream()

    def run(
        self,
        samples: array,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ) -> str:
        self._decode_calls += 1
        cpu_only = self.backend == "cpu"
        if self.scenario == "stderr_flood":
            sys.stderr.write(("y" * 1023 + "\n") * 160)
            sys.stderr.flush()
        if not cpu_only and self.scenario == "gpu_crash_on_decode":
            os._exit(139)
        if not cpu_only and self.scenario == "gpu_stall_on_decode":
            time.sleep(60.0)
        if not cpu_only and self.scenario == "gpu_error_on_decode":
            raise BackendFailureError("mock Metal command buffer timeout")
        if self.scenario == "output_truncated_once" and not self._truncated_once and len(samples) > MIN_SPLIT_SAMPLES:
            self._truncated_once = True
            raise SplitRetryableError("mock output truncated", partial_text="partial")

        # Encode audible amplitude & sample count so contract tests verify span re-decode and splits.
        peak = max((abs(v) for v in samples), default=0.0)
        if peak < 0.01:
            return ""
        # Distinct marker when re-decoded as a combined multi-phrase span vs single phrase.
        tag = f"span:{len(samples)}"
        if language:
            tag += f"[{language}]"
        if vocabulary and self.supports_vocabulary:
            tag += "{vocab:" + ",".join(vocabulary) + "}"
        elif prompt and self.supports_context_prompt:
            tag += f"<{prompt}>"
        return tag


@dataclass
class _StreamState:
    stream_id: str
    language: str | None
    prompt: str | None
    vocabulary: tuple[str, ...]
    model_rate: int
    live_stream: Any = None
    segmenter: Any = None
    input_samples: int = 0
    resampled_samples: int = 0
    reported_samples: int = 0
    span_audio: list[array] = field(default_factory=list)
    span_samples: int = 0
    span_texts: list[str] = field(default_factory=list)
    speech_pending: bool = False
    vad_adapter: Any = None


class VoiceWorkerServer:
    """Processes framed supervisor requests on one loaded ASR + optional Silero VAD engine."""

    def __init__(self, engine: Any, post: Callable[[dict], None]) -> None:
        self.engine = engine
        self.post = post
        self._initialized = False
        self._default_language: str | None = None
        self._filter_silence = True
        self._streaming_enabled = True
        self._streams: dict[str, _StreamState] = {}

    def handle(self, msg: dict) -> bool:
        """Handle one command message; return False when the worker should exit."""
        msg_type = str(msg.get("type") or "")
        req_id = msg.get("id")
        try:
            if msg_type == "init":
                self._handle_init(msg, req_id)
            elif msg_type == "open":
                self._handle_open(msg, req_id)
            elif msg_type == "feed":
                self._handle_feed(msg, req_id)
            elif msg_type == "stop":
                self._handle_stop(msg, req_id)
            elif msg_type == "discard":
                self._handle_discard(msg, req_id)
            elif msg_type == "transcribe":
                self._handle_transcribe(msg, req_id)
            elif msg_type == "shutdown":
                self.post({"type": "shutdown_ok", "id": req_id})
                return False
            else:
                self.post({"type": "error", "id": req_id, "error": f"unknown message type: {msg_type}"})
        except BackendFailureError as error:
            self.post({
                "type": "error",
                "id": req_id,
                "stream_id": msg.get("stream_id"),
                "backend_error": True,
                "error": str(error),
            })
        except Exception as error:
            self.post({
                "type": "error",
                "id": req_id,
                "stream_id": msg.get("stream_id"),
                "backend_error": False,
                "error": str(error),
            })
        return True

    def _transcribe_with_split(
        self,
        chunk: array,
        *,
        language: str | None,
        prompt: str | None,
        vocabulary: Sequence[str] = (),
    ) -> str:
        """Run ASR on `chunk`, recursively binary-splitting on OutputTruncated / InputTooLong."""
        if not len(chunk):
            return ""
        try:
            return self.engine.run(chunk, language=language, prompt=prompt, vocabulary=vocabulary)
        except SplitRetryableError as error:
            if len(chunk) <= MIN_SPLIT_SAMPLES:
                return error.partial_text
            mid = len(chunk) // 2
            left = self._transcribe_with_split(
                array("f", chunk[:mid]),
                language=language,
                prompt=prompt,
                vocabulary=vocabulary,
            )
            right = self._transcribe_with_split(
                array("f", chunk[mid:]),
                language=language,
                prompt=prompt,
                vocabulary=vocabulary,
            )
            return append_transcript(left, right)

    def _handle_init(self, msg: dict, req_id: Any) -> None:
        model_path = str(msg["model_path"])
        vad_path = msg.get("vad_model_path")
        backend = str(msg.get("backend") or "auto")
        n_threads = int(msg.get("n_threads") or recommended_threads())
        self._filter_silence = bool(msg.get("filter_silence", True))
        self._streaming_enabled = bool(msg.get("streaming", True))
        info = self.engine.load(
            model_path=model_path,
            vad_model_path=str(vad_path) if vad_path else None,
            backend=backend,
            n_threads=n_threads,
            notify_loading=lambda: self.post({"type": "loading", "id": req_id}),
        )
        self._default_language = resolve_model_language(
            getattr(self.engine, "languages", ()),
            msg.get("language"),
        )
        self._initialized = True
        self.post({"type": "ready", "id": req_id, **info})

    def _handle_open(self, msg: dict, req_id: Any) -> None:
        if not self._initialized:
            raise RuntimeError("worker not initialized")
        stream_id = str(msg["stream_id"])
        vocabulary = list(msg.get("vocabulary") or ())
        prompt = format_context_prompt(vocabulary) if vocabulary else None
        req_lang = msg.get("language")
        language = (
            resolve_model_language(getattr(self.engine, "languages", ()), req_lang)
            if req_lang is not None
            else self._default_language
        )

        # Clean up any prior stream with the same ID.
        self._close_stream(stream_id)

        model_rate = int(getattr(self.engine, "sample_rate", SAMPLE_RATE))
        other_live = any(st.live_stream is not None for st in self._streams.values())
        use_native_live = (
            self._streaming_enabled
            and bool(getattr(self.engine, "supports_streaming", False))
            and not other_live
        )

        live_stream = None
        vad_adapter = None
        segmenter = None
        if use_native_live:
            live_stream = self.engine.open_native_stream(
                language=language,
                prompt=prompt,
                vocabulary=vocabulary,
            )
        else:
            if self._filter_silence:
                vad_adapter = self.engine.create_vad()
            if vad_adapter is not None:
                segmenter = VadPauseSegmenter(
                    vad_adapter,
                    sample_rate=model_rate,
                    frame_samples=int(getattr(self.engine, "vad_frame_samples", 512)),
                    cuts_at_pauses=lambda: self._streaming_enabled,
                )
            else:
                segmenter = OfflineAudioChunker(sample_rate=model_rate)

        self._streams[stream_id] = _StreamState(
            stream_id=stream_id,
            language=language,
            prompt=prompt,
            vocabulary=tuple(vocabulary),
            model_rate=model_rate,
            live_stream=live_stream,
            segmenter=segmenter,
            vad_adapter=vad_adapter,
        )
        self.post({"type": "opened", "id": req_id, "stream_id": stream_id, "native_streaming": use_native_live})

    def _stream_position(self, st: _StreamState, undecoded: int) -> int:
        held = st.segmenter.held_samples if st.segmenter is not None else 0
        return max(0, st.resampled_samples - held - undecoded)

    def _report_chunk(self, st: _StreamState, text: str, covered: int) -> None:
        st.reported_samples = covered
        if st.resampled_samples > 0:
            input_covered = int(round((covered * st.input_samples) / st.resampled_samples))
        else:
            input_covered = 0
        self.post({
            "type": "chunk",
            "stream_id": st.stream_id,
            "text": text,
            "samples": input_covered,
        })

    def _commit_span(self, st: _StreamState, undecoded: int) -> None:
        if not st.span_audio:
            return
        audio_list = st.span_audio
        texts = st.span_texts
        st.span_audio = []
        st.span_samples = 0
        st.span_texts = []

        # Span Re-decode (Orca): if multiple pause-cut phrases accumulated, decode them together
        # as one continuous span so mid-sentence pauses don't break capitalization/punctuation.
        if len(audio_list) == 1 and len(texts) == 1:
            text = texts[0]
        else:
            joined = _join_arrays(audio_list)
            text = self._transcribe_with_split(
                joined,
                language=st.language,
                prompt=st.prompt,
                vocabulary=st.vocabulary,
            ).strip()
        self._report_chunk(st, text, self._stream_position(st, undecoded))

    def _decode_chunks(self, st: _StreamState, chunks: list[array], *, live: bool) -> None:
        span_limit = int(round(OFFLINE_DECODE_CHUNK_SECONDS * st.model_rate))
        undecoded = sum(len(c) for c in chunks)
        for chunk in chunks:
            if st.span_samples + len(chunk) > span_limit:
                self._commit_span(st, undecoded)
            undecoded -= len(chunk)
            st.span_audio.append(chunk)
            st.span_samples += len(chunk)
            if not live:
                continue
            phrase_text = self._transcribe_with_split(
                chunk,
                language=st.language,
                prompt=st.prompt,
                vocabulary=st.vocabulary,
            ).strip()
            st.span_texts.append(phrase_text)
            partial = ""
            for piece in st.span_texts:
                partial = append_transcript(partial, piece)
            self.post({"type": "partial", "stream_id": st.stream_id, "text": partial})

        if st.resampled_samples - st.reported_samples >= int(COMMIT_AFTER_SECONDS * st.model_rate):
            self._commit_span(st, 0)

        dropped = self._stream_position(st, 0) - st.reported_samples
        if st.span_samples == 0 and dropped >= int(SILENCE_COVERAGE_REPORT_SECONDS * st.model_rate):
            self._report_chunk(st, "", self._stream_position(st, 0))

    def _handle_feed(self, msg: dict, req_id: Any) -> None:
        stream_id = str(msg["stream_id"])
        st = self._streams.get(stream_id)
        if st is None:
            raise ValueError(f"unknown stream {stream_id!r}")
        sample_rate = int(msg.get("sample_rate") or SAMPLE_RATE)
        samples = _decode_f32_b64(str(msg["pcm_f32_b64"]))
        st.input_samples += len(samples)
        resampled = resample_linear(samples, sample_rate, st.model_rate) if sample_rate != st.model_rate else samples
        st.resampled_samples += len(resampled)

        if st.live_stream is not None:
            st.live_stream.feed(resampled)
            view = st.live_stream.text()
            committed = str(getattr(view, "committed", "") or "").strip()
            tentative = str(getattr(view, "tentative", "") or "").strip()
            partial = append_transcript(committed, tentative)
            self.post({
                "type": "partial",
                "stream_id": stream_id,
                "text": partial,
                "committed": committed,
                "tentative": tentative,
            })
        elif isinstance(st.segmenter, VadPauseSegmenter):
            chunks = st.segmenter.push(resampled)
            pending = st.segmenter.phrase_open
            if pending != st.speech_pending:
                st.speech_pending = pending
                self.post({"type": "speech_pending", "stream_id": stream_id, "pending": pending})
            if chunks:
                self._decode_chunks(st, chunks, live=self._streaming_enabled)
        elif isinstance(st.segmenter, OfflineAudioChunker):
            chunks = st.segmenter.push(resampled)
            if chunks:
                self._decode_chunks(st, chunks, live=self._streaming_enabled)

        self.post({"type": "fed", "id": req_id, "stream_id": stream_id})

    def _handle_stop(self, msg: dict, req_id: Any) -> None:
        stream_id = str(msg["stream_id"])
        st = self._streams.get(stream_id)
        if st is None:
            self.post({"type": "stopped", "id": req_id, "stream_id": stream_id})
            return
        try:
            if st.live_stream is not None:
                st.live_stream.finalize()
                snap = st.live_stream.snapshot()
                final_text = str(getattr(snap, "text", "") or "").strip()
                self._report_chunk(st, final_text, st.resampled_samples)
            elif isinstance(st.segmenter, VadPauseSegmenter):
                chunks = st.segmenter.flush()
                if chunks:
                    self._decode_chunks(st, chunks, live=False)
                self._commit_span(st, 0)
            elif isinstance(st.segmenter, OfflineAudioChunker):
                rest = st.segmenter.flush()
                if rest is not None:
                    self._decode_chunks(st, [rest], live=False)
                self._commit_span(st, 0)
        finally:
            self._close_stream(stream_id)
        self.post({"type": "stopped", "id": req_id, "stream_id": stream_id})

    def _handle_discard(self, msg: dict, req_id: Any) -> None:
        stream_id = str(msg["stream_id"])
        self._close_stream(stream_id)
        self.post({"type": "discarded", "id": req_id, "stream_id": stream_id})

    def _handle_transcribe(self, msg: dict, req_id: Any) -> None:
        if not self._initialized:
            raise RuntimeError("worker not initialized")
        sample_rate = int(msg.get("sample_rate") or SAMPLE_RATE)
        samples = _decode_f32_b64(str(msg["pcm_f32_b64"]))
        model_rate = int(getattr(self.engine, "sample_rate", SAMPLE_RATE))
        if sample_rate != model_rate:
            samples = resample_linear(samples, sample_rate, model_rate)

        vocabulary = list(msg.get("vocabulary") or ())
        prompt = format_context_prompt(vocabulary) if vocabulary else None
        req_lang = msg.get("language")
        language = (
            resolve_model_language(getattr(self.engine, "languages", ()), req_lang)
            if req_lang is not None
            else self._default_language
        )

        # Optionally filter silence via Silero VAD before batch ASR.
        chunks: list[array]
        vad_adapter = self.engine.create_vad() if self._filter_silence else None
        if vad_adapter is not None:
            try:
                seg = VadPauseSegmenter(
                    vad_adapter,
                    sample_rate=model_rate,
                    frame_samples=int(getattr(self.engine, "vad_frame_samples", 512)),
                    cuts_at_pauses=lambda: False,
                )
                chunks = seg.push(samples)
                chunks.extend(seg.flush())
            finally:
                vad_adapter.close()
        else:
            chunker = OfflineAudioChunker(sample_rate=model_rate)
            chunks = chunker.push(samples)
            rest = chunker.flush()
            if rest is not None:
                chunks.append(rest)

        text = ""
        for chunk in chunks:
            piece = self._transcribe_with_split(
                chunk,
                language=language,
                prompt=prompt,
                vocabulary=vocabulary,
            ).strip()
            text = append_transcript(text, piece)

        self.post({
            "type": "transcribed",
            "id": req_id,
            "text": text,
            "backend": getattr(self.engine, "backend", "cpu"),
            "engine_version": getattr(self.engine, "version", engine_version()),
        })

    def _close_stream(self, stream_id: str) -> None:
        st = self._streams.pop(stream_id, None)
        if st is None:
            return
        if st.live_stream is not None:
            close_fn = getattr(st.live_stream, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
        if st.vad_adapter is not None:
            try:
                st.vad_adapter.close()
            except Exception:
                pass
        # Drop audio buffers promptly.
        st.span_audio.clear()
        st.span_texts.clear()


def _select_engine() -> Any:
    if os.environ.get("HARNESS_VOICE_TEST_ENGINE") == "mock":
        return MockVoiceEngine(os.environ.get("HARNESS_VOICE_MOCK_SCENARIO") or "normal")
    return TranscribeCppEngine()


def main() -> int:
    # Reserve raw binary stdout exclusively for framed IPC; send all prints to stderr.
    proto_in = sys.stdin.buffer
    proto_out = sys.stdout.buffer
    sys.stdout = sys.stderr

    server = VoiceWorkerServer(_select_engine(), lambda msg: write_frame(proto_out, msg))
    while True:
        try:
            msg = read_frame(proto_in)
        except EOFError:
            return 0
        except Exception as error:
            write_frame(proto_out, {"type": "error", "error": f"malformed IPC frame: {error}"})
            return 1
        if msg is None:
            return 0
        if not server.handle(msg):
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
