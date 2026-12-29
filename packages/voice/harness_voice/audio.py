"""Pure-stdlib 16 kHz PCM/WAV utilities, bounded chunking, and Silero VAD pause segmentation."""

from __future__ import annotations

from array import array
import base64
import io
import math
import struct
from typing import Callable, Protocol
import wave

from harness_voice import MAX_RECORDING_SECONDS, SAMPLE_RATE

# Orca-verified Silero VAD pause segmentation defaults.
SPEECH_PROBABILITY = 0.5
SILENCE_PROBABILITY = 0.35
VAD_PAUSE_SECONDS = 0.6
SPEECH_PREROLL_SECONDS = 0.4
MIN_PHRASE_SPEECH_SECONDS = 0.25

# Bounded offline decode chunk length (seconds) and split search window.
OFFLINE_DECODE_CHUNK_SECONDS = 24.0
OFFLINE_SPLIT_WINDOW_SECONDS = 4.0
OFFLINE_RMS_FRAME_SECONDS = 0.05


def _ensure_little_endian_float_array(raw: bytes) -> array:
    if len(raw) % 4 != 0:
        raise ValueError("float32 PCM byte length must be a multiple of 4")
    samples = array("f")
    samples.frombytes(raw)
    if struct.pack("=H", 1) != struct.pack("<H", 1):
        samples.byteswap()
    return samples


def pcm_f32_to_bytes(samples: array) -> bytes:
    if struct.pack("=H", 1) != struct.pack("<H", 1):
        copy = array("f", samples)
        copy.byteswap()
        return copy.tobytes()
    return samples.tobytes()


def resample_linear(samples: array, src_rate: int, dst_rate: int = SAMPLE_RATE) -> array:
    """Linearly resample mono float32 PCM from `src_rate` to `dst_rate`."""
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError("sample rate must be positive")
    if src_rate == dst_rate or len(samples) == 0:
        return array("f", samples)
    ratio = src_rate / dst_rate
    out_len = max(1, int(round(len(samples) / ratio)))
    last = len(samples) - 1
    out = array("f", [0.0]) * out_len
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        if idx >= last:
            out[i] = samples[last]
        else:
            frac = pos - idx
            out[i] = samples[idx] + (samples[idx + 1] - samples[idx]) * frac
    return out


def decode_wav_bytes(data: bytes) -> tuple[array, int]:
    """Decode a WAV byte buffer (PCM 8/16/24/32-bit or IEEE float32) to mono float32 samples."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("unsupported audio container: expected RIFF/WAVE")

    # Parse RIFF chunks manually first to handle IEEE float (format tag 3) as well as PCM (tag 1).
    audio_format = 1
    channels = 1
    sample_rate = SAMPLE_RATE
    bits_per_sample = 16
    raw_frames: bytes | None = None

    pos = 12
    total = len(data)
    while pos + 8 <= total:
        chunk_id = data[pos:pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        pos += 8
        chunk_end = min(total, pos + chunk_size)
        if chunk_id == b"fmt " and chunk_size >= 16:
            audio_format, channels, sample_rate, _, _, bits_per_sample = struct.unpack_from("<HHIIHH", data, pos)
        elif chunk_id == b"data":
            raw_frames = data[pos:chunk_end]
            break
        pos = chunk_end + (chunk_size & 1)

    if raw_frames is None:
        # Fallback to stdlib wave reader for unusual header layouts.
        with wave.open(io.BytesIO(data), "rb") as wf:
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            bits_per_sample = wf.getsampwidth() * 8
            raw_frames = wf.readframes(wf.getnframes())
            audio_format = 1

    if channels < 1:
        raise ValueError("WAV file has zero channels")
    if sample_rate <= 0:
        raise ValueError("WAV file has invalid sample rate")

    if audio_format == 3 and bits_per_sample == 32:
        interleaved = _ensure_little_endian_float_array(raw_frames[: len(raw_frames) - (len(raw_frames) % 4)])
    elif audio_format == 1:
        width = bits_per_sample // 8
        frame_bytes = width * channels
        usable = len(raw_frames) - (len(raw_frames) % frame_bytes)
        buf = raw_frames[:usable]
        interleaved = array("f")
        if bits_per_sample == 8:
            interleaved.extend((b - 128) / 128.0 for b in buf)
        elif bits_per_sample == 16:
            s16 = array("h")
            s16.frombytes(buf)
            if struct.pack("=H", 1) != struct.pack("<H", 1):
                s16.byteswap()
            inv = 1.0 / 32768.0
            interleaved.extend(v * inv for v in s16)
        elif bits_per_sample == 24:
            inv = 1.0 / 8388608.0
            for i in range(0, len(buf), 3):
                b0, b1, b2 = buf[i], buf[i + 1], buf[i + 2]
                val = b0 | (b1 << 8) | (b2 << 16)
                if val & 0x800000:
                    val -= 0x1000000
                interleaved.append(val * inv)
        elif bits_per_sample == 32:
            s32 = array("i")
            s32.frombytes(buf)
            if struct.pack("=H", 1) != struct.pack("<H", 1):
                s32.byteswap()
            inv = 1.0 / 2147483648.0
            interleaved.extend(v * inv for v in s32)
        else:
            raise ValueError(f"unsupported PCM bit depth: {bits_per_sample}")
    else:
        raise ValueError(f"unsupported WAV format tag {audio_format} ({bits_per_sample}-bit)")

    if channels == 1:
        return interleaved, sample_rate

    frame_count = len(interleaved) // channels
    mono = array("f", [0.0]) * frame_count
    inv_ch = 1.0 / channels
    for i in range(frame_count):
        base = i * channels
        total_val = 0.0
        for c in range(channels):
            total_val += interleaved[base + c]
        mono[i] = total_val * inv_ch
    return mono, sample_rate


def encode_wav_bytes(samples: array, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Encode mono float32 PCM samples to a 16-bit PCM WAV byte string."""
    s16 = array("h", (max(-32768, min(32767, int(round(s * 32767.0)))) for s in samples))
    if struct.pack("=H", 1) != struct.pack("<H", 1):
        s16.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(s16.tobytes())
    return out.getvalue()


def decode_pcm_payload(
    payload: dict,
    *,
    max_seconds: float = MAX_RECORDING_SECONDS,
    target_rate: int = SAMPLE_RATE,
) -> tuple[array, int]:
    """Decode base64 audio from an HTTP/IPC payload into resampled mono float32 samples.

    Accepts one of:
    - `wav_b64`: base64 RIFF/WAVE container
    - `pcm_f32_b64`: base64 little-endian float32 mono PCM + optional `sample_rate`
    - `pcm_s16_b64`: base64 little-endian int16 mono PCM + optional `sample_rate`
    """
    sample_rate = int(payload.get("sample_rate") or SAMPLE_RATE)
    if sample_rate < 8000 or sample_rate > 192000:
        raise ValueError(f"unsupported sample_rate {sample_rate}")

    if payload.get("wav_b64"):
        raw = _b64decode(str(payload["wav_b64"]), field="wav_b64")
        samples, sample_rate = decode_wav_bytes(raw)
    elif payload.get("pcm_f32_b64"):
        raw = _b64decode(str(payload["pcm_f32_b64"]), field="pcm_f32_b64")
        samples = _ensure_little_endian_float_array(raw)
    elif payload.get("pcm_s16_b64"):
        raw = _b64decode(str(payload["pcm_s16_b64"]), field="pcm_s16_b64")
        if len(raw) % 2 != 0:
            raise ValueError("int16 PCM byte length must be even")
        s16 = array("h")
        s16.frombytes(raw)
        if struct.pack("=H", 1) != struct.pack("<H", 1):
            s16.byteswap()
        inv = 1.0 / 32768.0
        samples = array("f", (v * inv for v in s16))
    else:
        raise ValueError("audio payload requires wav_b64, pcm_f32_b64, or pcm_s16_b64")

    duration = len(samples) / sample_rate
    if duration > max_seconds:
        raise ValueError(f"audio duration {duration:.1f}s exceeds maximum {max_seconds:.0f}s")
    if sample_rate != target_rate:
        samples = resample_linear(samples, sample_rate, target_rate)
        sample_rate = target_rate
    return samples, sample_rate


def _b64decode(text: str, *, field: str) -> bytes:
    cleaned = text.strip()
    if "," in cleaned and cleaned.lower().startswith("data:"):
        cleaned = cleaned.split(",", 1)[1]
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as error:
        raise ValueError(f"invalid base64 in {field}: {error}") from None


def rms_energy(samples: array, start: int = 0, end: int | None = None) -> float:
    stop = len(samples) if end is None else min(len(samples), end)
    count = stop - start
    if count <= 0:
        return 0.0
    acc = 0.0
    for i in range(start, stop):
        v = samples[i]
        acc += v * v
    return math.sqrt(acc / count)


class OfflineAudioChunker:
    """Buffers float32 audio and emits bounded chunks split at the quietest point near the limit."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        *,
        max_chunk_seconds: float = OFFLINE_DECODE_CHUNK_SECONDS,
        split_window_seconds: float = OFFLINE_SPLIT_WINDOW_SECONDS,
    ) -> None:
        self.sample_rate = sample_rate
        self.max_samples = max(1, int(round(max_chunk_seconds * sample_rate)))
        self.window_samples = max(1, int(round(split_window_seconds * sample_rate)))
        self.rms_frame = max(1, int(round(OFFLINE_RMS_FRAME_SECONDS * sample_rate)))
        self._buf = array("f")

    @property
    def held_samples(self) -> int:
        return len(self._buf)

    def push(self, samples: array) -> list[array]:
        if len(samples):
            self._buf.extend(samples)
        ready: list[array] = []
        while len(self._buf) >= self.max_samples:
            cut = self._quietest_cut(self.max_samples)
            ready.append(array("f", self._buf[:cut]))
            del self._buf[:cut]
        return ready

    def flush(self) -> array | None:
        if not len(self._buf):
            return None
        out = self._buf
        self._buf = array("f")
        return out

    def _quietest_cut(self, limit: int) -> int:
        start = max(self.rms_frame, limit - self.window_samples)
        best_pos = limit
        best_rms = float("inf")
        pos = start
        while pos + self.rms_frame <= limit:
            energy = rms_energy(self._buf, pos, pos + self.rms_frame)
            if energy < best_rms:
                best_rms = energy
                best_pos = pos + self.rms_frame // 2
            pos += self.rms_frame
        return max(1, min(limit, best_pos))


class VadStreamLike(Protocol):
    def stream_feed(self, samples: array) -> list[float]:
        ...

    def stream_flush(self) -> list[float]:
        ...


class VadPauseSegmenter:
    """Cuts dictation audio at Silero VAD pauses and drops silence between phrases.

    Faithfully ports Orca's VadPauseSegmenter semantics, including preroll preservation
    and automatic fallback to bounded chunking if the VAD session errors mid-dictation.
    """

    def __init__(
        self,
        vad: VadStreamLike,
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = 512,
        *,
        cuts_at_pauses: Callable[[], bool] | None = None,
        pause_seconds: float = VAD_PAUSE_SECONDS,
        preroll_seconds: float = SPEECH_PREROLL_SECONDS,
        min_speech_seconds: float = MIN_PHRASE_SPEECH_SECONDS,
        max_chunk_seconds: float = OFFLINE_DECODE_CHUNK_SECONDS,
    ) -> None:
        self._vad = vad
        self.sample_rate = sample_rate
        self.frame_samples = max(1, int(frame_samples))
        self._cuts_at_pauses = cuts_at_pauses or (lambda: True)
        self._phrase = OfflineAudioChunker(sample_rate, max_chunk_seconds=max_chunk_seconds)
        self._pause_frames = max(1, math.ceil((pause_seconds * sample_rate) / self.frame_samples))
        self._min_speech_frames = max(1, math.ceil((min_speech_seconds * sample_rate) / self.frame_samples))
        self._preroll_samples = max(0, int(round(preroll_seconds * sample_rate)))
        self._unscored = array("f")
        self._preroll: list[array] = []
        self._preroll_len = 0
        self.in_speech = False
        self._speech_frames = 0
        self._silent_frames = 0
        self.vad_failed = False

    @property
    def held_samples(self) -> int:
        return len(self._unscored) + self._preroll_len + self._phrase.held_samples

    @property
    def phrase_open(self) -> bool:
        return self.in_speech and (self.vad_failed or self._speech_frames >= self._min_speech_frames)

    def push(self, samples: array) -> list[array]:
        if not len(samples):
            return []
        if self.vad_failed:
            return self._phrase.push(samples)
        self._unscored.extend(samples)
        try:
            probs = self._vad.stream_feed(samples)
            return self._route(probs, last=False)
        except Exception:
            return self._stop_segmenting()

    def flush(self) -> list[array]:
        ready: list[array] = []
        if not self.vad_failed:
            try:
                probs = self._vad.stream_flush()
                ready = self._route(probs, last=True)
            except Exception:
                ready = self._stop_segmenting()
        rest = self._phrase.flush() if self.in_speech else None
        self.in_speech = False
        self._preroll.clear()
        self._preroll_len = 0
        if rest is not None:
            ready.append(rest)
        return ready

    def _stop_segmenting(self) -> list[array]:
        """Fallback on VAD error: retain all held audio and finish as bounded chunks."""
        self.vad_failed = True
        self.in_speech = True
        ready: list[array] = []
        for held in self._preroll:
            ready.extend(self._phrase.push(held))
        if len(self._unscored):
            ready.extend(self._phrase.push(self._unscored))
        self._preroll.clear()
        self._preroll_len = 0
        self._unscored = array("f")
        return ready

    def _route(self, probs: list[float], *, last: bool) -> list[array]:
        ready: list[array] = []
        offset = 0
        total = len(self._unscored)
        for prob in probs:
            end = min(total, offset + self.frame_samples)
            frame = array("f", self._unscored[offset:end])
            offset = end
            if not self.in_speech and prob >= SPEECH_PROBABILITY:
                self.in_speech = True
                self._speech_frames = 0
                self._silent_frames = 0
                for held in self._preroll:
                    ready.extend(self._phrase.push(held))
                self._preroll.clear()
                self._preroll_len = 0
            if not self.in_speech:
                self._hold_preroll(frame)
                continue
            ready.extend(self._phrase.push(frame))
            if prob >= SPEECH_PROBABILITY:
                self._speech_frames += 1
            if prob < SILENCE_PROBABILITY:
                self._silent_frames += 1
            else:
                self._silent_frames = 0
            if (
                self._silent_frames >= self._pause_frames
                and self._speech_frames >= self._min_speech_frames
                and self._cuts_at_pauses()
            ):
                self.in_speech = False
                rest = self._phrase.flush()
                if rest is not None:
                    ready.append(rest)
        if last:
            self._unscored = array("f")
        elif offset > 0:
            del self._unscored[:offset]
        return ready

    def _hold_preroll(self, frame: array) -> None:
        if not len(frame):
            return
        self._preroll.append(frame)
        self._preroll_len += len(frame)
        while len(self._preroll) > 1 and self._preroll_len - len(self._preroll[0]) >= self._preroll_samples:
            removed = self._preroll.pop(0)
            self._preroll_len -= len(removed)
