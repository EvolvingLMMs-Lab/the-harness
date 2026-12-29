"""Offline contract and regression tests for packages/voice."""

from __future__ import annotations

from array import array
import base64
from contextlib import redirect_stdout
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

PKG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PKG_ROOT.parents[1]
for p in (str(REPO_ROOT / "src"), str(PKG_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from harness.sdk import Problem, Settings, load_package_manifest, settings_schema  # noqa: E402
from harness_voice import MAX_DICTIONARY_ENTRIES, SAMPLE_RATE  # noqa: E402
from harness_voice.audio import (  # noqa: E402
    OfflineAudioChunker,
    VadPauseSegmenter,
    decode_pcm_payload,
    decode_wav_bytes,
    encode_wav_bytes,
    pcm_f32_to_bytes,
    resample_linear,
)
from harness_voice.catalog import (  # noqa: E402
    ModelSpec,
    check_language,
    default_model_for_language,
    get_model,
    get_vad_model,
    list_models,
    resolve_model_language,
)
from harness_voice.cli import main as voice_cli_main  # noqa: E402
from harness_voice.cloud import transcribe_cloud  # noqa: E402
from harness_voice.host import VoiceService, api_models, api_status, api_stream, api_transcribe, api_unload  # noqa: E402
from harness_voice.normalize import (  # noqa: E402
    DictionaryEntry,
    append_transcript,
    check_dictionary,
    format_context_prompt,
    merge_vocabulary,
    normalize_transcript,
)
from harness_voice.polish import polish_transcript  # noqa: E402
from harness_voice.store import (  # noqa: E402
    GpuFailurePolicy,
    delete_model,
    download_model,
    find_in_external_caches,
    locate_model,
    register_local_model,
    voice_environment_spec,
)
from harness_voice.supervisor import SttWorkerSupervisor  # noqa: E402
from harness_voice.worker import recommended_threads  # noqa: E402


def _tone(seconds: float, *, amplitude: float = 0.4, freq: float = 440.0, rate: int = SAMPLE_RATE) -> array:
    n = int(round(seconds * rate))
    return array("f", (amplitude * math.sin(2.0 * math.pi * freq * i / rate) for i in range(n)))


def _silence(seconds: float, *, rate: int = SAMPLE_RATE) -> array:
    return array("f", [0.0]) * int(round(seconds * rate))


def _concat(*chunks: array) -> array:
    out = array("f")
    for c in chunks:
        out.extend(c)
    return out


class CatalogAndSettingsTests(unittest.TestCase):
    def test_package_manifest_and_l4_no_agent_tools(self):
        pkg = load_package_manifest(PKG_ROOT)
        self.assertEqual(pkg.name, "voice")
        self.assertEqual(pkg.provides.get("host"), ("harness_voice.host",))
        self.assertEqual(pkg.commands, {"voice": "harness_voice.cli:main"})
        self.assertIn("voice", pkg.provides.get("settings", ()))
        # L4 boundary: voice never exposes agent skills or tools.
        self.assertNotIn("skills", pkg.provides)
        self.assertNotIn("agent_skills", pkg.provides)

    def test_settings_schema_loads_without_secrets(self):
        self.assertIn("voice", settings_schema)
        voice_keys = settings_schema["voice"]
        self.assertIn("destination", voice_keys)
        self.assertIn("model", voice_keys)
        self.assertIn("dictionary", voice_keys)
        self.assertIn("cleanup_llm", voice_keys)
        self.assertFalse(voice_keys["cleanup_llm"].default)
        # Never store API keys in settings.toml.
        for key in voice_keys:
            self.assertNotIn("api_key", key)
            self.assertNotIn("secret", key)
            self.assertNotIn("token", key)

    def test_catalog_integrity_and_language_mapping(self):
        models = list_models()
        self.assertGreaterEqual(len(models), 7)
        qwen = get_model("qwen3-asr-0.6b")
        self.assertTrue(qwen.supports_vocabulary)
        self.assertTrue(qwen.supports_context_prompt)
        vad = get_vad_model()
        self.assertEqual(vad.role, "vad")
        self.assertEqual(vad.frame_samples, 512)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HF_ENDPOINT", None)
            os.environ.pop("HARNESS_VOICE_MIRROR_URL", None)
            for spec in (*models, vad):
                self.assertRegex(spec.sha256, r"^[0-9a-f]{64}$")
                self.assertGreater(spec.size, 0)
                self.assertTrue(spec.filename.endswith(".gguf"))
                urls = spec.download_urls()
                self.assertEqual(len(urls), 1)
                self.assertTrue(urls[0].startswith("https://huggingface.co/"))
                self.assertFalse(any("modelscope.cn" in u for u in urls))

        with mock.patch.dict(os.environ, {"HF_ENDPOINT": "https://hf-mirror.example"}):
            urls = qwen.download_urls()
            self.assertEqual(len(urls), 2)
            self.assertTrue(urls[0].startswith("https://hf-mirror.example/"))
            self.assertTrue(urls[1].startswith("https://huggingface.co/"))

        self.assertEqual(default_model_for_language("zh"), "sensevoice-small")
        self.assertEqual(default_model_for_language("ja"), "sensevoice-small")
        self.assertEqual(default_model_for_language("en"), "parakeet-tdt-0.6b-v3")
        self.assertEqual(resolve_model_language(["zh-CN", "ko-KR", "en-US"], "ko"), "ko-KR")
        self.assertEqual(resolve_model_language(["zh-CN", "ko-KR", "en-US"], "zh"), "zh-CN")
        self.assertIsNone(resolve_model_language(["en", "zh"], "auto"))
        self.assertEqual(check_language("zh-cn"), "zh-CN")
        with self.assertRaises(ValueError):
            check_language("not a valid language tag!!!")
        self.assertEqual(
            voice_environment_spec()["python"],
            f"{sys.version_info[0]}.{sys.version_info[1]}",
        )


class NormalizeTests(unittest.TestCase):
    def test_filler_removal_and_slash_command_preservation(self):
        self.assertEqual(normalize_transcript("Um, uh, run the unit tests", language="en"), "run the unit tests")
        self.assertEqual(normalize_transcript("嗯，呃，把测试跑一下", language="zh"), "把测试跑一下")
        self.assertEqual(normalize_transcript("嗯。。。", language="zh"), "")
        self.assertEqual(normalize_transcript("...", language="en"), "")
        self.assertEqual(normalize_transcript("/compact", language="auto"), "/compact")

    def test_cjk_boundary_dictionary_exact_and_fuzzy(self):
        entries = merge_vocabulary(
            personal=[
                {"term": "DeepSeek", "aliases": "deep seek, 深度求索"},
                {"term": "Kubernetes"},
                {"term": "Harness"},
                {"term": "Transcribe"},
            ],
            project=[{"term": "the-harness", "aliases": "the harness, 哈尼斯"}],
            public_context=["agents", "models", "plugins", "scripts", "server"],
        )
        text = normalize_transcript("把 deep seek 切到 哈尼斯 并部署到 Kuberntes.", language="zh", dictionary=entries)
        self.assertEqual(text, "把 DeepSeek 切到 the-harness 并部署到 Kubernetes.")

        # Auto-collected public_context folder names must NOT fuzzily rewrite ordinary English words.
        safe = normalize_transcript(
            "run agent model plugin script serve on the-harness with transcribe.cpp.",
            language="en",
            dictionary=entries,
        )
        self.assertEqual(safe, "run agent model plugin script serve on the-harness with transcribe.cpp.")

    def test_dictionary_validator_bounds_and_whisper_prompt_order(self):
        too_many = [{"term": f"term{i}"} for i in range(MAX_DICTIONARY_ENTRIES + 1)]
        with self.assertRaises(ValueError):
            check_dictionary(too_many)
        with self.assertRaises(ValueError):
            check_dictionary([{"term": "ok", "bad_key": "x"}])
        prompt = format_context_prompt([DictionaryEntry("the-harness"), DictionaryEntry("DeepSeek")])
        self.assertEqual(prompt, "DeepSeek, the-harness.")
        self.assertEqual(append_transcript("你好", "世界"), "你好世界")
        self.assertEqual(append_transcript("hello", "world"), "hello world")


class AudioAndVadTests(unittest.TestCase):
    def test_wav_roundtrip_resample_and_duration_cap(self):
        src = _tone(0.25, rate=SAMPLE_RATE)
        wav = encode_wav_bytes(src, sample_rate=SAMPLE_RATE)
        decoded, rate = decode_wav_bytes(wav)
        self.assertEqual(rate, SAMPLE_RATE)
        self.assertEqual(len(decoded), len(src))

        down = resample_linear(_tone(0.1, rate=48000), 48000, 16000)
        self.assertAlmostEqual(len(down), 1600, delta=2)

        # Reject oversized audio above MAX_RECORDING_SECONDS.
        oversized = base64.b64encode(pcm_f32_to_bytes(_silence(2.0))).decode("ascii")
        with self.assertRaises(ValueError):
            decode_pcm_payload({"pcm_f32_b64": oversized, "sample_rate": SAMPLE_RATE}, max_seconds=1.0)

    def test_vad_pause_segmenter_cuts_at_pause_and_recovers_on_error(self):
        class _FakeVad:
            def __init__(self, fail_on_call: int = 0) -> None:
                self._buf = array("f")
                self._calls = 0
                self._fail_on = fail_on_call

            def stream_feed(self, samples: array) -> list[float]:
                self._calls += 1
                if self._fail_on and self._calls >= self._fail_on:
                    raise RuntimeError("vad error")
                self._buf.extend(samples)
                probs = []
                while len(self._buf) >= 512:
                    frame = self._buf[:512]
                    del self._buf[:512]
                    probs.append(0.95 if max(abs(x) for x in frame) >= 0.05 else 0.05)
                return probs

            def stream_flush(self) -> list[float]:
                if not len(self._buf):
                    return []
                p = 0.95 if max(abs(x) for x in self._buf) >= 0.05 else 0.05
                self._buf = array("f")
                return [p]

        seg = VadPauseSegmenter(_FakeVad(), sample_rate=SAMPLE_RATE, frame_samples=512)
        clip = _concat(_silence(0.5), _tone(0.5), _silence(0.8), _tone(0.4))
        cut_during = seg.push(clip)
        self.assertEqual(len(cut_during), 1, "first phrase should be emitted after 0.8s pause")
        tail = seg.flush()
        self.assertEqual(len(tail), 1, "second phrase should be emitted on flush")

        # VAD error mid-stream must keep held audio and fall back to OfflineAudioChunker.
        seg_err = VadPauseSegmenter(_FakeVad(fail_on_call=2), sample_rate=SAMPLE_RATE, frame_samples=512)
        seg_err.push(_tone(0.2))
        seg_err.push(_tone(0.3))
        self.assertTrue(seg_err.vad_failed)
        recovered = seg_err.flush()
        self.assertEqual(sum(len(c) for c in recovered), int(round(0.5 * SAMPLE_RATE)))

        chunker = OfflineAudioChunker(sample_rate=SAMPLE_RATE, max_chunk_seconds=1.0, split_window_seconds=0.3)
        chunks = chunker.push(_concat(_tone(0.75), _silence(0.2), _tone(0.3)))
        self.assertEqual(len(chunks), 1)
        self.assertLess(len(chunks[0]), SAMPLE_RATE)


class StoreAndGpuPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env_patch = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": str(self.root / "home"), "HARNESS_DATA": str(self.root / "data")},
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_atomic_download_mirror_fallback_hash_verification_and_cache_reuse(self):
        payload = b"GGUF-fake-model-bytes-for-voice-contract-test"
        digest = hashlib.sha256(payload).hexdigest()
        spec = ModelSpec(
            id="sensevoice-small",
            role="asr",
            name="SenseVoice Small",
            repo="handy-computer/SenseVoiceSmall-gguf",
            revision="testrev",
            filename="SenseVoiceSmall-Q8_0.gguf",
            size=len(payload),
            sha256=digest,
            license="mit",
        )

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/fail":
                    self.send_response(500)
                    self.end_headers()
                    return
                if self.path == "/corrupt":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"corrupted-bytes")
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):  # noqa: A002
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        with mock.patch("harness_voice.store.get_model", return_value=spec):
            # Corrupt download must fail and leave no partial/target files.
            with self.assertRaises(RuntimeError):
                download_model(spec.id, urls=[f"{base}/corrupt"], extra_cache_roots=[])
            self.assertIsNone(locate_model(spec.id))

            # Fallback from failing primary URL to healthy mirror succeeds atomically.
            res = download_model(spec.id, urls=[f"{base}/fail", f"{base}/ok"], extra_cache_roots=[])
            self.assertEqual(res["source"], f"{base}/ok")
            dest = Path(res["path"])
            self.assertEqual(dest.read_bytes(), payload)
            self.assertEqual(list(dest.parent.glob("*.part")), [])

            # Delete and verify Handy/HF external cache reuse skips HTTP completely.
            deleted = delete_model(spec.id)
            self.assertTrue(deleted["deleted"])
            cache_dir = self.root / "handy_cache"
            cache_dir.mkdir()
            (cache_dir / spec.filename).write_bytes(payload)
            found = find_in_external_caches(spec, extra_roots=[cache_dir])
            self.assertEqual(found, (cache_dir / spec.filename).resolve())

            reused = download_model(spec.id, urls=[f"{base}/fail"], extra_cache_roots=[cache_dir])
            self.assertEqual(reused["source"], "reused_cache")
            self.assertTrue(Path(reused["path"]).is_file())

            # Registering a bad hash raises ValueError.
            bad_file = self.root / "wrong.gguf"
            bad_file.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                register_local_model(spec.id, bad_file, verify_hash=True)

    def test_gpu_failure_policy_persists_until_engine_upgrade(self):
        version = ["0.6.0"]
        marker = self.root / "home" / "voice" / "speech-gpu-failed.json"
        policy = GpuFailurePolicy(marker, gpu_enabled=lambda: True, version_getter=lambda: version[0])
        self.assertTrue(policy.allow_gpu())
        policy.mark_gpu_failed()
        self.assertTrue(marker.is_file())
        self.assertFalse(policy.allow_gpu())

        # Fresh instance reads persisted marker on same version.
        policy2 = GpuFailurePolicy(marker, gpu_enabled=lambda: True, version_getter=lambda: version[0])
        self.assertFalse(policy2.allow_gpu())

        # Upgrading transcribe-cpp automatically re-enables GPU probing.
        version[0] = "0.7.0"
        policy3 = GpuFailurePolicy(marker, gpu_enabled=lambda: True, version_getter=lambda: version[0])
        self.assertTrue(policy3.allow_gpu())


class WorkerSupervisorE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.model_file = self.root / "SenseVoiceSmall-Q8_0.gguf"
        self.vad_file = self.root / "silero-vad-v6.2-F32.gguf"
        self.model_file.write_bytes(b"GGUF-mock")
        self.vad_file.write_bytes(b"GGUF-vad")
        self.addCleanup(self.tmp.cleanup)

    def _supervisor(self, scenario: str, *, stall_sec: float = 5.0, idle_sec: int = 300):
        marker = self.root / f"gpu-{scenario}.json"
        policy = GpuFailurePolicy(marker)
        sup = SttWorkerSupervisor(
            gpu_policy=policy,
            python_resolver=lambda: Path(sys.executable),
            gpu_stall_timeout_sec=stall_sec,
            request_timeout_sec=15.0,
            idle_unload_sec=idle_sec,
            extra_env={
                "HARNESS_VOICE_TEST_ENGINE": "mock",
                "HARNESS_VOICE_MOCK_SCENARIO": scenario,
            },
        )
        self.addCleanup(sup.close)
        return sup, policy, marker

    def test_recommended_threads_clamps_to_half_cores(self):
        self.assertEqual(recommended_threads(16), 8)
        self.assertEqual(recommended_threads(8), 4)
        self.assertEqual(recommended_threads(4), 2)
        self.assertEqual(recommended_threads(2), 2)

    def test_span_redecode_on_multi_phrase_stream_and_unload(self):
        sup, _, _ = self._supervisor("normal")
        info = sup.ensure_ready(model_path=self.model_file, vad_model_path=self.vad_file, language="ko")
        self.assertEqual(info["backend"], "vulkan")
        self.assertTrue(info["vad_loaded"])

        opened = sup.open_stream(vocabulary=["the-harness", "DeepSeek"], language="ko")
        sid = opened["stream_id"]
        # Feed phrase 1 + pause (triggers live partial) + phrase 2.
        feed1 = sup.feed_stream(sid, _concat(_tone(0.5), _silence(0.8)))
        self.assertIn("span:", feed1["partial"])
        self.assertIn("[ko-KR]", feed1["partial"])
        self.assertIn("<DeepSeek, the-harness.>", feed1["partial"])

        sup.feed_stream(sid, _tone(0.5))
        stopped = sup.stop_stream(sid)
        # Span Re-decode joins phrase 1 + phrase 2 into one larger span decode (> single 0.5s phrase).
        m = re.search(r"span:(\d+)", stopped["text"])
        self.assertIsNotNone(m)
        self.assertGreater(int(m.group(1)), int(0.8 * SAMPLE_RATE))

        # Explicit unload SIGKILLs worker cleanly.
        self.assertTrue(sup.unload()["unloaded"])
        self.assertFalse(sup.status()["alive"])

    def test_native_streaming_and_output_truncated_binary_split(self):
        sup_stream, _, _ = self._supervisor("streaming_native")
        info = sup_stream.ensure_ready(model_path=self.model_file, vad_model_path=None)
        self.assertTrue(info["supports_streaming"])
        sid = sup_stream.open_stream()["stream_id"]
        f = sup_stream.feed_stream(sid, _tone(0.6))
        self.assertIn("stream", f["partial"])
        done = sup_stream.stop_stream(sid)
        self.assertIn("stream final", done["text"])

        sup_split, _, _ = self._supervisor("output_truncated_once", idle_sec=0)
        sup_split.ensure_ready(model_path=self.model_file, vad_model_path=None)
        res = sup_split.transcribe(_tone(1.0))
        # Binary split produces two span:8000 segments joined together.
        self.assertEqual(res["text"].count("span:"), 2)
        # idle_unload_sec=0 unloads worker immediately after completion.
        self.assertFalse(sup_split.status()["alive"])

    def test_gpu_crash_on_load_falls_back_to_cpu_and_persists_marker(self):
        sup, policy, marker = self._supervisor("gpu_crash_on_load")
        info = sup.ensure_ready(model_path=self.model_file, vad_model_path=self.vad_file)
        self.assertEqual(info["backend"], "cpu")
        self.assertTrue(marker.is_file())
        self.assertFalse(policy.allow_gpu())

    def test_gpu_crash_on_decode_replays_backlog_on_cpu_without_data_loss(self):
        sup, policy, marker = self._supervisor("gpu_crash_on_decode")
        info = sup.ensure_ready(model_path=self.model_file, vad_model_path=self.vad_file)
        self.assertEqual(info["backend"], "vulkan")

        sid = sup.open_stream()["stream_id"]
        # Phrase without pause stays in backlog until stop triggers decode -> GPU crashes -> CPU replays!
        sup.feed_stream(sid, _tone(0.5))
        stopped = sup.stop_stream(sid)
        self.assertEqual(stopped["backend"], "cpu")
        self.assertIn("span:", stopped["text"])
        self.assertTrue(marker.is_file())
        self.assertFalse(policy.allow_gpu())

    def test_gpu_stall_replays_on_cpu_without_permanently_disabling_gpu(self):
        sup, policy, marker = self._supervisor("gpu_stall_on_decode", stall_sec=0.35)
        sup.ensure_ready(model_path=self.model_file, vad_model_path=None)
        res = sup.transcribe(_tone(0.4))
        self.assertEqual(res["backend"], "cpu")
        self.assertIn("span:", res["text"])
        # Stall alone must NOT persist speech-gpu-failed.json (cold shader compile may succeed later).
        self.assertFalse(marker.exists())
        self.assertTrue(policy.allow_gpu())

    def test_stderr_flood_native_streaming_fallback_vocabulary_and_single_flight(self):
        # 1. >160 KB stderr output must not deadlock on OS 64 KB pipe buffers.
        sup_err, _, _ = self._supervisor("stderr_flood")
        sup_err.ensure_ready(model_path=self.model_file, vad_model_path=None)
        res_err = sup_err.transcribe(_tone(0.3))
        self.assertIn("span:", res_err["text"])

        # 2. Native streaming backend error triggers GPU -> CPU fallback.
        sup_stream_fb, policy_fb, marker_fb = self._supervisor("streaming_backend_error")
        sup_stream_fb.ensure_ready(model_path=self.model_file, vad_model_path=None)
        sid = sup_stream_fb.open_stream()["stream_id"]
        sup_stream_fb.feed_stream(sid, _tone(0.6))
        done = sup_stream_fb.stop_stream(sid)
        self.assertEqual(done["backend"], "cpu")
        self.assertIn("stream final", done["text"])
        self.assertTrue(marker_fb.is_file())
        self.assertFalse(policy_fb.allow_gpu())

        # 3. Models advertising supports("vocabulary") receive vocabulary list directly.
        sup_vocab, _, _ = self._supervisor("vocabulary_native")
        info_v = sup_vocab.ensure_ready(model_path=self.model_file, vad_model_path=None)
        self.assertTrue(info_v["supports_vocabulary"])
        res_v = sup_vocab.transcribe(_tone(0.3), vocabulary=["DeepSeek", "the-harness"])
        self.assertIn("{vocab:DeepSeek,the-harness}", res_v["text"])

        # 4. Single-flight ensure_ready: concurrent hover pre-warm + record join the same worker PID.
        sup_sf, _, _ = self._supervisor("slow_load")
        results: list[dict] = []
        errors: list[Exception] = []

        def _call(lang: str) -> None:
            try:
                results.append(sup_sf.ensure_ready(model_path=self.model_file, vad_model_path=None, language=lang))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=_call, args=("auto",))
        t2 = threading.Thread(target=_call, args=("zh",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertTrue(sup_sf.status()["loaded"])

        # 5. Large (>256 KB) GPU crash backlog replays off-lock without deadlocking status().
        sup_big, _, _ = self._supervisor("gpu_crash_on_decode")
        sup_big.ensure_ready(model_path=self.model_file, vad_model_path=self.vad_file)
        sid_big = sup_big.open_stream()["stream_id"]
        for _ in range(4):
            sup_big.feed_stream(sid_big, _tone(0.5))
        stopped_big = sup_big.stop_stream(sid_big)
        self.assertEqual(stopped_big["backend"], "cpu")
        self.assertIn("span:", stopped_big["text"])


class CloudAndPolishTests(unittest.TestCase):
    def test_cloud_stt_requires_env_key_and_posts_multipart_wav(self):
        wav = encode_wav_bytes(_tone(0.2))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HARNESS_STT_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
            with self.assertRaises(Problem) as ctx:
                transcribe_cloud(wav)
            self.assertEqual(ctx.exception.code, "voice_cloud_no_key")

        captured = {}

        class _CloudHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                captured["path"] = self.path
                captured["auth"] = self.headers.get("Authorization")
                captured["content_type"] = self.headers.get("Content-Type")
                captured["body"] = self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"text": "hello from cloud"}).encode("utf-8"))

            def log_message(self, format, *args):  # noqa: A002
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _CloudHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        with mock.patch.dict(os.environ, {"HARNESS_STT_API_KEY": "sk-test-123"}):
            res = transcribe_cloud(
                wav,
                base_url=f"http://127.0.0.1:{srv.server_address[1]}/v1",
                model="whisper-1",
                language="zh",
                vocabulary=[DictionaryEntry("the-harness"), DictionaryEntry("DeepSeek")],
            )
        self.assertEqual(res["text"], "hello from cloud")
        self.assertEqual(captured["path"], "/v1/audio/transcriptions")
        self.assertEqual(captured["auth"], "Bearer sk-test-123")
        self.assertIn(b"DeepSeek, the-harness.", captured["body"])
        self.assertIn(b"RIFF", captured["body"])

    def test_optional_polish_uses_empty_cwd_and_falls_back_on_error(self):
        seen = {}

        def _ok_completer(cfg, *, system_prompt, prompt, timeout):
            seen["cwd"] = cfg.get("cwd")
            seen["empty"] = list(Path(cfg["cwd"]).iterdir())
            return "polished deep seek text."

        text, polished = polish_transcript(
            "raw text",
            vocabulary=[DictionaryEntry("DeepSeek", ("deep seek",))],
            completer=_ok_completer,
        )
        self.assertTrue(polished)
        self.assertEqual(seen["empty"], [])
        self.assertEqual(text, "polished DeepSeek text.")

        def _failing_completer(*_args, **_kwargs):
            raise TimeoutError("timed out")

        fallback, was_polished = polish_transcript("keep original", completer=_failing_completer)
        self.assertFalse(was_polished)
        self.assertEqual(fallback, "keep original")


class HostApiAndCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.home_dir),
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_VOICE_PYTHON": sys.executable,
                "HARNESS_VOICE_TEST_ENGINE": "mock",
                "HARNESS_VOICE_MOCK_SCENARIO": "normal",
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_l4_local_mode_never_silently_falls_back_to_cloud(self):
        server = type("FakeServer", (), {"directory": self.data_dir, "background": {}})()
        svc = VoiceService(server)
        server.background["voice"] = svc
        self.addCleanup(svc.close)

        wav_b64 = base64.b64encode(encode_wav_bytes(_tone(0.2))).decode("ascii")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-should-never-be-called"}):
            with mock.patch("harness_voice.host.transcribe_cloud") as cloud_mock:
                with self.assertRaises(Problem) as ctx:
                    api_transcribe(server, {"wav_b64": wav_b64, "destination": "local"})
                self.assertEqual(ctx.exception.code, "voice_model_missing")
                cloud_mock.assert_not_called()

    def test_host_api_stream_transcribe_and_http_auth_boundary(self):
        # Put a mock GGUF model in the managed store.
        spec = get_model("sensevoice-small")
        models_dir = self.home_dir / "voice" / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        (models_dir / spec.filename).write_bytes(b"GGUF-mock")

        from harness.sdk import HttpServer

        http_srv = HttpServer(("127.0.0.1", 0), self.root / "runs", token="secret-session-key")
        http_srv.directory = self.data_dir
        svc = VoiceService(http_srv)
        http_srv.background = {"voice": svc}
        thread = threading.Thread(target=http_srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(svc.close)
        self.addCleanup(http_srv.shutdown)
        self.addCleanup(http_srv.server_close)

        base = f"http://127.0.0.1:{http_srv.server_address[1]}"

        # Without session key: HTTP 401 Unauthorized (L4 owner-only gate).
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"{base}/api/voice/status", timeout=5)
        self.assertEqual(err.exception.code, 401)

        # With session key: status succeeds.
        req = urllib.request.Request(f"{base}/api/voice/status", headers={"X-Session-API-Key": "secret-session-key"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            status_data = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(status_data["model_downloaded"])
        self.assertEqual(status_data["destination"], "local")

        # >1 MB audio payload (~15 s 16 kHz float32 PCM base64 ~= 1.28 MB) succeeds via api_limits.
        big_pcm_b64 = base64.b64encode(pcm_f32_to_bytes(_tone(15.0))).decode("ascii")
        big_body = json.dumps({
            "destination": "local",
            "sample_rate": SAMPLE_RATE,
            "pcm_f32_b64": big_pcm_b64,
        }).encode("utf-8")
        self.assertGreater(len(big_body), 1024 * 1024)
        big_req = urllib.request.Request(
            f"{base}/api/voice/transcribe",
            data=big_body,
            headers={
                "X-Session-API-Key": "secret-session-key",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(big_req, timeout=15) as resp:
            big_res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(big_res["ok"])
        self.assertIn("span:", big_res["text"])

        # CLI unload reaches the running Session Host via host.json and unloads its active worker.
        host_json = self.data_dir / "host" / "host.json"
        host_json.parent.mkdir(parents=True, exist_ok=True)
        host_json.write_text(json.dumps({"url": base, "token": "secret-session-key"}), encoding="utf-8")
        self.assertTrue(svc.supervisor.status()["alive"])
        unload_buf = io.StringIO()
        with redirect_stdout(unload_buf):
            self.assertEqual(voice_cli_main(["unload", "--json"]), 0)
        unload_out = json.loads(unload_buf.getvalue())
        self.assertTrue(unload_out["unloaded"])
        self.assertTrue(unload_out.get("host_running"))
        self.assertFalse(svc.supervisor.status()["alive"])

        # Full stream open -> feed -> stop -> unload via API helpers.
        opened = api_stream(http_srv, {"action": "open", "public_context": ["the-harness"]})
        sid = opened["stream_id"]
        pcm_b64 = base64.b64encode(pcm_f32_to_bytes(_tone(0.4))).decode("ascii")
        api_stream(http_srv, {"action": "feed", "stream_id": sid, "pcm_f32_b64": pcm_b64, "sample_rate": SAMPLE_RATE})
        stopped = api_stream(http_srv, {"action": "stop", "stream_id": sid})
        self.assertTrue(stopped["ok"])
        self.assertIn("span:", stopped["text"])
        self.assertFalse(stopped["polished"])
        self.assertTrue(api_unload(http_srv, {})["ok"])

        # Background keep_alive must stay False so voice never blocks host exit.
        self.assertFalse(svc.keep_alive())

    def test_host_server_app_directory_resolution_reads_saved_voice_dictionary(self):
        # Regression: HttpServer/HostServer defines `server.directory(run)` as a method
        # and keeps the data directory on `server.app.directory`.
        Settings(self.data_dir).update({
            "voice": {
                "language": "zh",
                "dictionary": [
                    {"term": "DeepSeek", "aliases": "deep seek"},
                    {"term": "the-harness", "aliases": "哈尼斯"},
                ],
            }
        })

        class _HostLikeServer:
            def __init__(self, data_path: Path) -> None:
                self.app = type("TaskHostLike", (), {"directory": data_path})()
                self.background = {}

            def directory(self, run: str) -> Path:
                return Path(run)

        srv = _HostLikeServer(self.data_dir)
        svc = VoiceService(srv)
        self.addCleanup(svc.close)
        cfg = svc.voice_settings()
        self.assertEqual(cfg["language"], "zh")
        self.assertEqual(len(cfg["dictionary"]), 2)
        self.assertEqual(cfg["dictionary"][0]["term"], "DeepSeek")

    def test_cli_status_models_and_unload_json(self):
        for args in (["status", "--json"], ["models", "--json"], ["unload", "--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = voice_cli_main(args)
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertIsInstance(parsed, dict)


if __name__ == "__main__":
    unittest.main()
