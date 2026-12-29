---
voice: minor
---
Add standalone `packages/voice` providing local and cloud speech-to-text built on `transcribe.cpp` single-file `.gguf` models and `silero-vad-v6.2-F32.gguf`, with an isolated worker supervisor, 25 s GPU-to-CPU replay fallback, `speech-gpu-failed.json` persistence, 0-LLM filler and CJK-aware dictionary cleanup, session-keyed `/api/voice/*` routes, and the `the-harness voice` CLI.
