## 0.1.0

- Add `packages/voice` local/cloud speech-to-text package built on `transcribe.cpp` GGUF models and `silero-vad-v6.2-F32.gguf`.
- Add isolated worker supervisor with 25 s GPU stall/crash detection, audio backlog CPU replay, `speech-gpu-failed.json` persistence, and `SIGKILL` cleanup.
- Add 0-LLM transcript cleanup (`normalize.py`) with filler filtering and CJK-aware personal/project dictionary snapping.
- Add `/api/voice/*` session-keyed HTTP endpoints and `the-harness voice` CLI.
