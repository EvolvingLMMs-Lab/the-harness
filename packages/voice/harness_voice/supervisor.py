"""Worker subprocess supervisor with 25 s GPU stall detection, audio backlog CPU replay, and SIGKILL teardown."""

from __future__ import annotations

from array import array
import base64
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid
from typing import Callable, Sequence

from harness.sdk import hidden_window_kwargs
from harness_voice import SAMPLE_RATE
from harness_voice.audio import OFFLINE_DECODE_CHUNK_SECONDS, pcm_f32_to_bytes
from harness_voice.catalog import PACKAGE_ROOT
from harness_voice.normalize import append_transcript
from harness_voice.store import GpuFailurePolicy, ensure_engine
from harness_voice.worker import read_frame, recommended_threads, write_frame

DEFAULT_GPU_STALL_TIMEOUT_SEC = 25.0
DEFAULT_REQUEST_TIMEOUT_SEC = 60.0


@dataclass
class _AudioFeed:
    req_id: str
    pcm_f32_b64: str
    sample_rate: int
    sample_count: int


@dataclass
class _StreamBacklog:
    stream_id: str
    open_msg: dict
    feeds: list[_AudioFeed] = field(default_factory=list)
    start_sample: int = 0
    seconds: float = 0.0
    pending: str | None = None  # "stop" | "discard" | None
    committed_text: str = ""
    partial_text: str = ""
    speech_pending: bool = False
    done_event: threading.Event = field(default_factory=threading.Event)
    error: str | None = None

    def clear_audio(self) -> None:
        self.feeds.clear()
        self.seconds = 0.0


@dataclass
class _PendingRpc:
    req_id: str
    msg: dict
    event: threading.Event = field(default_factory=threading.Event)
    response: dict | None = None
    error: str | None = None


class SttWorkerSupervisor:
    """Supervises one isolated transcribe-cpp worker process with transparent GPU->CPU fallback.

    Key guarantees (synthesizing t3code + Orca production lessons):
    - Native inference never runs inside the Session Host process.
    - Unload / abort always terminates the child with SIGKILL (`proc.kill()`) to avoid
      in-flight native teardown segfaults.
    - Keeps undecoded audio backlog in memory while on GPU; on GPU load error, backend error,
      crash, or 25 s stall, kills the GPU child, spawns a CPU-only child, replays init and
      undecoded audio seamlessly, and persists `speech-gpu-failed.json` only once CPU loads.
    - Clears all buffered audio immediately on stop, discard, or unload (L4 memory-ephemeral).
    """

    def __init__(
        self,
        *,
        gpu_policy: GpuFailurePolicy | None = None,
        python_resolver: Callable[[], Path] | None = None,
        gpu_stall_timeout_sec: float = DEFAULT_GPU_STALL_TIMEOUT_SEC,
        request_timeout_sec: float = DEFAULT_REQUEST_TIMEOUT_SEC,
        idle_unload_sec: int = 300,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self.gpu_policy = gpu_policy or GpuFailurePolicy()
        self._python_resolver = python_resolver or ensure_engine
        self.gpu_stall_timeout_sec = float(gpu_stall_timeout_sec)
        self.request_timeout_sec = float(request_timeout_sec)
        self.idle_unload_sec = max(0, int(idle_unload_sec))
        self._extra_env = dict(extra_env or {})

        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._writer_thread: threading.Thread | None = None
        self._write_queue: queue.Queue[dict | None] | None = None
        self._stderr_tail: deque[str] = deque(maxlen=64)
        self._stall_timer: threading.Timer | None = None
        self._idle_timer: threading.Timer | None = None

        self._generation = 0
        self._cpu_only = False
        self._ready = False
        self._exit_requested = False
        self._mark_on_cpu_ready = False
        self._init_config: dict | None = None
        self._init_key: tuple | None = None
        self._ready_info: dict = {}
        self._ready_event = threading.Event()
        self._init_error: str | None = None
        self._last_activity = 0.0
        self._replay_after_ready: list[dict] = []

        self._streams: dict[str, _StreamBacklog] = {}
        self._pending_rpcs: dict[str, _PendingRpc] = {}

    def status(self) -> dict:
        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            return {
                "loaded": bool(alive and self._ready),
                "alive": alive,
                "pid": self._proc.pid if alive and self._proc is not None else None,
                "cpu_only": self._cpu_only,
                "backend": self._ready_info.get("backend") if alive else None,
                "engine_version": self._ready_info.get("engine_version") if alive else None,
                "model_path": (self._init_config or {}).get("model_path") if alive else None,
                "vad_loaded": bool(self._ready_info.get("vad_loaded")) if alive else False,
                "supports_streaming": bool(self._ready_info.get("supports_streaming")) if alive else False,
                "active_streams": len(self._streams),
                "idle_unload_sec": self.idle_unload_sec,
            }

    def set_idle_unload_sec(self, seconds: int) -> None:
        with self._lock:
            self.idle_unload_sec = max(0, int(seconds))
            self._schedule_idle_unload()

    def ensure_ready(
        self,
        *,
        model_path: str | Path,
        vad_model_path: str | Path | None = None,
        language: str = "auto",
        acceleration: str = "auto",
        streaming: bool = True,
        filter_silence: bool = True,
        n_threads: int | None = None,
    ) -> dict:
        """Start (or reuse) the isolated worker loaded with `model_path`."""
        resolved_model = str(Path(model_path).resolve())
        resolved_vad = str(Path(vad_model_path).resolve()) if vad_model_path else None
        threads = int(n_threads or recommended_threads())
        want_cpu_only = acceleration == "cpu" or not self.gpu_policy.allow_gpu()
        # Per-request language is supplied on open_stream / transcribe, so omit it from config_key
        # to prevent hover warm-up and dictation start from restarting the same loaded model.
        config_key = (resolved_model, resolved_vad, acceleration, streaming, filter_silence, threads)

        with self._lock:
            self._cancel_idle_timer()
            alive = self._proc is not None and self._proc.poll() is None
            if alive and self._init_key == config_key:
                if self._ready:
                    self._last_activity = time.monotonic()
                    return dict(self._ready_info)
                # Single-flight: join an in-flight load (e.g. hover warm-up) instead of killing it.
                ready_ev = self._ready_event
                gen = self._generation
            else:
                # Configuration changed or process dead: restart cleanly.
                self._kill_locked()
                self._generation += 1
                gen = self._generation
                self._exit_requested = False
                self._cpu_only = want_cpu_only
                self._ready = False
                self._init_error = None
                self._mark_on_cpu_ready = False
                self._replay_after_ready = []
                self._ready_event = threading.Event()
                self._init_key = config_key
                self._init_config = {
                    "type": "init",
                    "id": f"init-{uuid.uuid4().hex[:8]}",
                    "model_path": resolved_model,
                    "vad_model_path": resolved_vad,
                    "language": language,
                    "backend": "cpu" if want_cpu_only else "auto",
                    "streaming": streaming,
                    "filter_silence": filter_silence,
                    "n_threads": threads,
                }
                self._spawn_locked(cpu_only=self._cpu_only)
                self._send_locked(self._init_config)
                self._watch_for_stall_locked(progressed=False)
                ready_ev = self._ready_event

        if not ready_ev.wait(timeout=self.request_timeout_sec):
            with self._lock:
                # Only unload if this exact loading generation is still stalled (never kill a newer worker).
                if self._generation == gen and not self._ready:
                    self._exit_requested = True
                    self._kill_locked()
            raise TimeoutError(f"voice worker timed out while loading model ({self.request_timeout_sec:.0f}s)")

        with self._lock:
            if self._generation != gen:
                raise RuntimeError("voice worker was restarted while loading")
            if self._init_error is not None:
                err = self._init_error
                self._kill_locked()
                raise RuntimeError(err)
            self._last_activity = time.monotonic()
            self._schedule_idle_unload()
            return dict(self._ready_info)

    def open_stream(
        self,
        *,
        stream_id: str | None = None,
        vocabulary: Sequence[str] = (),
        language: str | None = None,
    ) -> dict:
        sid = stream_id or f"vs-{uuid.uuid4().hex[:12]}"
        req_id = f"open-{uuid.uuid4().hex[:8]}"
        msg: dict = {
            "type": "open",
            "id": req_id,
            "stream_id": sid,
            "vocabulary": list(vocabulary),
        }
        if language is not None:
            msg["language"] = language

        with self._lock:
            self._require_worker_locked()
            self._cancel_idle_timer()
            self._streams[sid] = _StreamBacklog(stream_id=sid, open_msg=dict(msg))
            rpc = self._send_rpc_locked(msg)
        resp = self._wait_rpc(rpc)
        return {
            "stream_id": sid,
            "native_streaming": bool(resp.get("native_streaming", False)),
            "backend": self._ready_info.get("backend"),
        }

    def feed_stream(self, stream_id: str, samples: array, *, sample_rate: int = SAMPLE_RATE) -> dict:
        pcm_b64 = base64.b64encode(pcm_f32_to_bytes(samples)).decode("ascii")
        req_id = f"feed-{uuid.uuid4().hex[:8]}"
        msg = {
            "type": "feed",
            "id": req_id,
            "stream_id": stream_id,
            "sample_rate": sample_rate,
            "pcm_f32_b64": pcm_b64,
        }
        with self._lock:
            self._require_worker_locked()
            stream = self._streams.get(stream_id)
            if stream is None:
                raise ValueError(f"unknown voice stream {stream_id!r}")
            if self._can_fallback_locked():
                stream.feeds.append(
                    _AudioFeed(
                        req_id=req_id,
                        pcm_f32_b64=pcm_b64,
                        sample_rate=sample_rate,
                        sample_count=len(samples),
                    )
                )
                stream.seconds += len(samples) / max(1, sample_rate)
            rpc = self._send_rpc_locked(msg)
            self._watch_for_stall_locked(progressed=False)

        self._wait_rpc(rpc)
        with self._lock:
            stream = self._streams.get(stream_id)
            committed = stream.committed_text if stream else ""
            partial = stream.partial_text if stream else ""
            pending = stream.speech_pending if stream else False
            self._last_activity = time.monotonic()
            return {
                "stream_id": stream_id,
                "committed": committed,
                "partial": append_transcript(committed, partial) if partial else committed,
                "speech_pending": pending,
                "backend": self._ready_info.get("backend"),
            }

    def stop_stream(self, stream_id: str) -> dict:
        req_id = f"stop-{uuid.uuid4().hex[:8]}"
        msg = {"type": "stop", "id": req_id, "stream_id": stream_id}
        with self._lock:
            self._require_worker_locked()
            stream = self._streams.get(stream_id)
            if stream is None:
                raise ValueError(f"unknown voice stream {stream_id!r}")
            stream.pending = "stop"
            done_ev = stream.done_event
            self._send_locked(msg)
            self._watch_for_stall_locked(progressed=False)

        if not done_ev.wait(timeout=self.request_timeout_sec):
            with self._lock:
                st = self._streams.pop(stream_id, None)
                if st is not None:
                    st.clear_audio()
            raise TimeoutError(f"voice stream stop timed out ({self.request_timeout_sec:.0f}s)")

        with self._lock:
            st = self._streams.pop(stream_id, None)
            if st is not None:
                st.clear_audio()
            backend = self._ready_info.get("backend")
            engine_ver = self._ready_info.get("engine_version")
            self._last_activity = time.monotonic()
            should_unload = self.idle_unload_sec == 0 and not self._streams
            if should_unload:
                self._kill_locked()
            else:
                self._schedule_idle_unload()
            if st is not None and st.error:
                raise RuntimeError(st.error)
            return {
                "stream_id": stream_id,
                "text": st.committed_text if st is not None else "",
                "backend": backend,
                "engine_version": engine_ver,
            }

    def discard_stream(self, stream_id: str) -> dict:
        req_id = f"discard-{uuid.uuid4().hex[:8]}"
        msg = {"type": "discard", "id": req_id, "stream_id": stream_id}
        with self._lock:
            st = self._streams.get(stream_id)
            if st is not None:
                st.pending = "discard"
                st.clear_audio()
            if self._proc is None or self._proc.poll() is not None:
                self._streams.pop(stream_id, None)
                return {"stream_id": stream_id, "discarded": True}
            rpc = self._send_rpc_locked(msg)
        with suppress(Exception):
            self._wait_rpc(rpc, timeout=5.0)
        with self._lock:
            st = self._streams.pop(stream_id, None)
            if st is not None:
                st.clear_audio()
            self._schedule_idle_unload()
        return {"stream_id": stream_id, "discarded": True}

    def transcribe(
        self,
        samples: array,
        *,
        sample_rate: int = SAMPLE_RATE,
        vocabulary: Sequence[str] = (),
        language: str | None = None,
    ) -> dict:
        """One-shot transcription with full GPU->CPU replay safety."""
        pcm_b64 = base64.b64encode(pcm_f32_to_bytes(samples)).decode("ascii")
        req_id = f"tr-{uuid.uuid4().hex[:8]}"
        msg: dict = {
            "type": "transcribe",
            "id": req_id,
            "sample_rate": sample_rate,
            "pcm_f32_b64": pcm_b64,
            "vocabulary": list(vocabulary),
        }
        if language is not None:
            msg["language"] = language

        with self._lock:
            self._require_worker_locked()
            self._cancel_idle_timer()
            rpc = self._send_rpc_locked(msg)
            self._watch_for_stall_locked(progressed=False)

        resp = self._wait_rpc(rpc)
        with self._lock:
            self._last_activity = time.monotonic()
            should_unload = self.idle_unload_sec == 0 and not self._streams
            if should_unload:
                self._kill_locked()
            else:
                self._schedule_idle_unload()
        return {
            "text": str(resp.get("text") or "").strip(),
            "backend": resp.get("backend") or self._ready_info.get("backend"),
            "engine_version": resp.get("engine_version") or self._ready_info.get("engine_version"),
        }

    def unload(self) -> dict:
        """Immediately SIGKILL the worker subprocess and clear all in-memory audio buffers."""
        with self._lock:
            was_loaded = self._proc is not None and self._proc.poll() is None
            self._exit_requested = True
            self._kill_locked()
            return {"unloaded": was_loaded}

    close = unload

    # -- internal process lifecycle ----------------------------------------------------

    def _require_worker_locked(self) -> None:
        if self._proc is None or self._proc.poll() is not None or not self._ready:
            raise RuntimeError("voice worker is not loaded; call prepare first")

    def _can_fallback_locked(self) -> bool:
        return self._init_config is not None and not self._cpu_only and not self._exit_requested

    def _owes_progress_locked(self) -> bool:
        if not self._ready:
            return self._init_config is not None
        if self._pending_rpcs:
            return True
        for st in self._streams.values():
            if st.pending == "stop" or st.seconds > OFFLINE_DECODE_CHUNK_SECONDS:
                return True
        return False

    def _spawn_locked(self, *, cpu_only: bool) -> None:
        python_exe = Path(self._python_resolver())
        env = dict(os.environ)
        env.update(self._extra_env)
        # Ensure the isolated venv can import harness_voice without installing into site-packages.
        existing_py = env.get("PYTHONPATH") or ""
        pkg_str = str(PACKAGE_ROOT)
        parts = [pkg_str] + [p for p in existing_py.split(os.pathsep) if p and p != pkg_str]
        env["PYTHONPATH"] = os.pathsep.join(parts)
        env["PYTHONUNBUFFERED"] = "1"
        if cpu_only:
            env["TRANSCRIBE_BACKEND"] = "cpu"
            env["TRANSCRIBE_BACKENDS"] = "cpu"
        else:
            env.pop("TRANSCRIBE_BACKEND", None)
            env.pop("TRANSCRIBE_BACKENDS", None)

        proc = subprocess.Popen(
            [str(python_exe), "-u", "-m", "harness_voice.worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            **hidden_window_kwargs(),
        )
        write_q: queue.Queue[dict | None] = queue.Queue()
        self._proc = proc
        self._write_queue = write_q
        self._stderr_tail.clear()

        reader = threading.Thread(
            target=self._reader_loop,
            args=(proc,),
            name=f"voice-worker-reader-{proc.pid}",
            daemon=True,
        )
        writer = threading.Thread(
            target=self._writer_loop,
            args=(proc, write_q),
            name=f"voice-worker-writer-{proc.pid}",
            daemon=True,
        )
        stderr_drain = threading.Thread(
            target=self._stderr_loop,
            args=(proc,),
            name=f"voice-worker-stderr-{proc.pid}",
            daemon=True,
        )
        self._reader_thread = reader
        self._writer_thread = writer
        self._stderr_thread = stderr_drain
        reader.start()
        writer.start()
        stderr_drain.start()

    def _writer_loop(self, proc: subprocess.Popen, write_q: queue.Queue[dict | None]) -> None:
        """Drain framed requests to proc.stdin off-lock so large payloads never block self._lock."""
        stdin = proc.stdin
        if stdin is None:
            return
        while True:
            msg = write_q.get()
            if msg is None:
                return
            try:
                write_frame(stdin, msg)
            except (OSError, ValueError):
                # Worker exited or pipe broke; _reader_loop handles cleanup and CPU fallback.
                return

    def _stderr_loop(self, proc: subprocess.Popen) -> None:
        """Continuously drain worker stderr so 64 KB OS pipe buffers never deadlock native logs."""
        stderr = proc.stderr
        if stderr is None:
            return
        try:
            for raw_line in iter(stderr.readline, b""):
                text = raw_line.decode("utf-8", errors="replace").rstrip()
                if text:
                    self._stderr_tail.append(text[:500])
        except (OSError, ValueError):
            pass

    def _send_locked(self, msg: dict) -> None:
        proc = self._proc
        write_q = self._write_queue
        if proc is None or write_q is None or proc.stdin is None or proc.poll() is not None:
            raise RuntimeError("voice worker process is not running")
        write_q.put(msg)

    def _send_rpc_locked(self, msg: dict) -> _PendingRpc:
        req_id = str(msg["id"])
        rpc = _PendingRpc(req_id=req_id, msg=dict(msg))
        self._pending_rpcs[req_id] = rpc
        self._send_locked(msg)
        return rpc

    def _wait_rpc(self, rpc: _PendingRpc, *, timeout: float | None = None) -> dict:
        wait_sec = self.request_timeout_sec if timeout is None else timeout
        if not rpc.event.wait(timeout=wait_sec):
            with self._lock:
                self._pending_rpcs.pop(rpc.req_id, None)
            raise TimeoutError(f"voice worker request {rpc.msg.get('type')} timed out ({wait_sec:.0f}s)")
        if rpc.error is not None:
            raise RuntimeError(rpc.error)
        return rpc.response or {}

    def _reader_loop(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        while True:
            try:
                msg = read_frame(proc.stdout)
            except Exception:
                msg = None
            if msg is None:
                break
            with self._lock:
                if proc is not self._proc:
                    return
                self._receive_locked(msg)

        # Process exited or stdout closed.
        code = proc.wait()
        with self._lock:
            if proc is not self._proc:
                return
            self._handle_exit_locked(code)

    def _receive_locked(self, msg: dict) -> None:
        mtype = str(msg.get("type") or "")
        req_id = msg.get("id")

        if mtype == "loading":
            self._watch_for_stall_locked(progressed=True)
            return

        if mtype == "error":
            is_backend_err = bool(msg.get("backend_error")) or (not self._ready)
            if self._can_fallback_locked() and is_backend_err:
                self._fallback_to_cpu_locked(persist=True)
                return
            err_text = str(msg.get("error") or "voice worker error")
            if not self._ready:
                self._init_error = err_text
                self._ready_event.set()
            if req_id and req_id in self._pending_rpcs:
                rpc = self._pending_rpcs.pop(req_id)
                rpc.error = err_text
                rpc.event.set()
            sid = msg.get("stream_id")
            if sid and sid in self._streams:
                st = self._streams[sid]
                st.error = err_text
                st.done_event.set()
            return

        if mtype == "ready":
            if self._mark_on_cpu_ready:
                self._mark_on_cpu_ready = False
                self.gpu_policy.mark_gpu_failed()
            self._ready_info = {k: v for k, v in msg.items() if k not in ("type", "id")}
            self._ready = True
            self._init_error = None
            self._ready_event.set()
            if self._replay_after_ready:
                replay = self._replay_after_ready
                self._replay_after_ready = []
                for frame in replay:
                    with suppress(RuntimeError):
                        self._send_locked(frame)
            self._watch_for_stall_locked(progressed=True)
            return

        if mtype == "partial":
            sid = str(msg.get("stream_id") or "")
            st = self._streams.get(sid)
            if st is not None:
                st.partial_text = str(msg.get("text") or "").strip()
            self._watch_for_stall_locked(progressed=True)
            return

        if mtype == "speech_pending":
            sid = str(msg.get("stream_id") or "")
            st = self._streams.get(sid)
            if st is not None:
                st.speech_pending = bool(msg.get("pending", False))
            return

        if mtype == "chunk":
            sid = str(msg.get("stream_id") or "")
            text = str(msg.get("text") or "").strip()
            samples = int(msg.get("samples") or 0)
            st = self._streams.get(sid)
            if st is not None:
                self._trim_backlog_locked(st, samples)
                if text:
                    st.committed_text = append_transcript(st.committed_text, text)
                st.partial_text = ""
            self._watch_for_stall_locked(progressed=True)
            return

        if mtype == "stopped":
            sid = str(msg.get("stream_id") or "")
            st = self._streams.get(sid)
            if st is not None:
                st.done_event.set()
            self._watch_for_stall_locked(progressed=True)
            return

        if req_id and req_id in self._pending_rpcs:
            rpc = self._pending_rpcs.pop(req_id)
            rpc.response = msg
            rpc.event.set()
            self._watch_for_stall_locked(progressed=True)

    def _handle_exit_locked(self, code: int) -> None:
        self._cancel_stall_timer_locked()
        active_work = (not self._ready) or bool(self._streams) or bool(self._pending_rpcs)
        if self._can_fallback_locked() and active_work:
            self._fallback_to_cpu_locked(persist=True)
            return

        err = f"voice worker exited unexpectedly (code {code})"
        self._proc = None
        self._write_queue = None
        self._ready = False
        self._replay_after_ready = []
        if not self._ready_event.is_set():
            self._init_error = err
            self._ready_event.set()
        for rpc in list(self._pending_rpcs.values()):
            rpc.error = err
            rpc.event.set()
        self._pending_rpcs.clear()
        for st in list(self._streams.values()):
            st.error = err
            st.clear_audio()
            st.done_event.set()

    def _fallback_to_cpu_locked(self, *, persist: bool) -> None:
        """Kill the failed GPU worker, spawn a CPU-only worker, and queue backlog replay for ready."""
        self._cancel_stall_timer_locked()
        old = self._proc
        old_q = self._write_queue
        self._proc = None
        self._write_queue = None
        if old_q is not None:
            old_q.put(None)
        if old is not None:
            self._terminate_process(old)

        # Persist speech-gpu-failed.json ONLY after CPU succeeds (Orca invariant).
        self._mark_on_cpu_ready = persist
        self._cpu_only = True
        self._ready = False

        # Build replay frames before spawning; they are flushed via the off-lock writer once ready.
        replay: list[dict] = []
        replayed_rpc_ids: set[str] = set()
        for st in list(self._streams.values()):
            if st.pending == "discard":
                replay.append({"type": "discard", "id": f"rdisc-{uuid.uuid4().hex[:6]}", "stream_id": st.stream_id})
                continue
            open_id = str(st.open_msg.get("id") or f"ropen-{uuid.uuid4().hex[:6]}")
            if open_id in self._pending_rpcs:
                replayed_rpc_ids.add(open_id)
            else:
                open_id = f"ropen-{uuid.uuid4().hex[:6]}"
            replay.append({**st.open_msg, "id": open_id})
            for feed in st.feeds:
                fid = feed.req_id if feed.req_id in self._pending_rpcs else f"rfeed-{uuid.uuid4().hex[:6]}"
                if fid in self._pending_rpcs:
                    replayed_rpc_ids.add(fid)
                replay.append({
                    "type": "feed",
                    "id": fid,
                    "stream_id": st.stream_id,
                    "sample_rate": feed.sample_rate,
                    "pcm_f32_b64": feed.pcm_f32_b64,
                })
            if st.pending == "stop":
                replay.append({"type": "stop", "id": f"rstop-{uuid.uuid4().hex[:6]}", "stream_id": st.stream_id})

        for req_id, rpc in list(self._pending_rpcs.items()):
            if req_id in replayed_rpc_ids:
                continue
            if rpc.msg.get("type") in ("transcribe", "open", "feed", "discard"):
                replay.append(rpc.msg)

        self._replay_after_ready = replay
        self._spawn_locked(cpu_only=True)
        if self._init_config is not None:
            cpu_init = {**self._init_config, "backend": "cpu"}
            self._init_config = cpu_init
            with suppress(RuntimeError):
                self._send_locked(cpu_init)

    def _trim_backlog_locked(self, st: _StreamBacklog, decoded_samples: int) -> None:
        while st.feeds and st.start_sample < decoded_samples:
            first = st.feeds[0]
            end = st.start_sample + first.sample_count
            if end <= decoded_samples:
                st.seconds = max(0.0, st.seconds - first.sample_count / max(1, first.sample_rate))
                st.feeds.pop(0)
                st.start_sample = end
                continue
            # Partial trim inside the first feed buffer.
            drop = decoded_samples - st.start_sample
            raw = base64.b64decode(first.pcm_f32_b64)
            rem = raw[drop * 4:]
            st.feeds[0] = _AudioFeed(
                req_id=first.req_id,
                pcm_f32_b64=base64.b64encode(rem).decode("ascii"),
                sample_rate=first.sample_rate,
                sample_count=first.sample_count - drop,
            )
            st.seconds = max(0.0, st.seconds - drop / max(1, first.sample_rate))
            st.start_sample = decoded_samples
            return

    def _watch_for_stall_locked(self, *, progressed: bool) -> None:
        if progressed or not self._can_fallback_locked() or not self._owes_progress_locked():
            self._cancel_stall_timer_locked()
        if self._stall_timer is not None or not self._can_fallback_locked() or not self._owes_progress_locked():
            return

        def _on_stall() -> None:
            with self._lock:
                self._stall_timer = None
                if self._can_fallback_locked() and self._owes_progress_locked():
                    # Do not persist GPU failure on stall alone: cold shader compile may succeed later.
                    self._fallback_to_cpu_locked(persist=False)

        timer = threading.Timer(self.gpu_stall_timeout_sec, _on_stall)
        timer.daemon = True
        self._stall_timer = timer
        timer.start()

    def _cancel_stall_timer_locked(self) -> None:
        if self._stall_timer is not None:
            self._stall_timer.cancel()
            self._stall_timer = None

    def _schedule_idle_unload(self) -> None:
        self._cancel_idle_timer()
        if self.idle_unload_sec <= 0 or self._proc is None or self._streams:
            return

        def _on_idle() -> None:
            with self._lock:
                self._idle_timer = None
                if self._proc is not None and not self._streams and not self._pending_rpcs:
                    self._exit_requested = True
                    self._kill_locked()

        timer = threading.Timer(float(self.idle_unload_sec), _on_idle)
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _kill_locked(self) -> None:
        self._cancel_stall_timer_locked()
        self._cancel_idle_timer()
        proc = self._proc
        write_q = self._write_queue
        self._proc = None
        self._write_queue = None
        self._ready = False
        self._replay_after_ready = []
        if write_q is not None:
            write_q.put(None)
        if proc is not None:
            self._terminate_process(proc)
        if not self._ready_event.is_set():
            self._init_error = self._init_error or "voice worker unloaded"
            self._ready_event.set()
        for st in list(self._streams.values()):
            st.clear_audio()
            st.error = "voice worker unloaded"
            st.done_event.set()
        self._streams.clear()
        for rpc in list(self._pending_rpcs.values()):
            rpc.error = "voice worker unloaded"
            rpc.event.set()
        self._pending_rpcs.clear()

    @staticmethod
    def _terminate_process(proc: subprocess.Popen) -> None:
        """Always SIGKILL native inference workers (avoids in-flight native teardown segfaults)."""
        with suppress(OSError):
            if proc.stdin is not None:
                proc.stdin.close()
        with suppress(OSError):
            proc.kill()
        with suppress(Exception):
            proc.wait(timeout=3.0)
        with suppress(OSError):
            if proc.stdout is not None:
                proc.stdout.close()
        with suppress(OSError):
            if proc.stderr is not None:
                proc.stderr.close()
