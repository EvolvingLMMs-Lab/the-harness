# voice

Local and cloud speech-to-text for The Harness using [`handy-computer/transcribe.cpp`](https://github.com/handy-computer/transcribe.cpp) single-file `.gguf` models and companion `silero-vad-v6.2-F32.gguf`, with zero extra LLMs required by default.

## Design highlights

- **Isolated native worker**: `transcribe-cpp` runs in a dedicated on-demand virtual environment (`$HARNESS_HOME/envs/voice/<hash>`) and separate worker subprocess, keeping `src/harness` pure Python 3.11 stdlib and preventing native crashes from affecting the session host or Ghost Bot `Life`.
- **Transparent GPU-to-CPU fallback**: if Metal/Vulkan fails to load, errors, crashes, or stalls for 25 s, the supervisor kills the GPU worker (`SIGKILL`), spawns a CPU-only worker, replays undecoded audio from memory, and persists `speech-gpu-failed.json` keyed by `engine_version|platform|arch|os_release` once CPU succeeds.
- **High-quality 0-LLM pipeline**: Silero VAD silence filtering and pause segmentation, cross-phrase span re-decoding for non-streaming models (`SenseVoiceSmall`, `Parakeet TDT v3`), recursive binary-split recovery on `OutputTruncated`/`InputTooLong`, language-aware filler removal, and CJK-aware dual-layer dictionary matching (exact aliases + Soundex/edit-distance 0.18).
- **L4 privacy boundary**: `/api/voice/*` is session-key protected and never exposed as an agent tool; audio stays in memory only and is cleared on completion or cancellation; `destination = "local"` never silently falls back to cloud endpoints; API keys for cloud STT are read exclusively from environment variables (`HARNESS_STT_API_KEY` or `OPENAI_API_KEY`).

## CLI

```bash
the-harness voice status [--json]
the-harness voice models [--json]
the-harness voice download <model-id> [--vad] [--json]
the-harness voice delete <model-id> [--json]
the-harness voice prepare [--model <id>] [--no-warm] [--json]
the-harness voice transcribe <audio.wav> [--model <id>] [--language auto] [--destination local|cloud] [--raw] [--json]
the-harness voice unload [--json]
```

## Session host API

Mounted automatically at `/api/voice/*` (session key required):

- `GET/POST /api/voice/status`
- `GET/POST /api/voice/models`
- `POST /api/voice/prepare`
- `POST /api/voice/stream`
- `POST /api/voice/transcribe`
- `POST /api/voice/unload`
