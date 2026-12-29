"""The Harness voice package: local transcribe.cpp GGUF and cloud speech-to-text."""

from __future__ import annotations

SAMPLE_RATE = 16000
MAX_RECORDING_SECONDS = 300
MAX_DICTIONARY_ENTRIES = 100
DEFAULT_ENGINE_VERSION = "0.6.0"

__all__ = [
    "DEFAULT_ENGINE_VERSION",
    "MAX_DICTIONARY_ENTRIES",
    "MAX_RECORDING_SECONDS",
    "SAMPLE_RATE",
]
