"""Repo-level contract test runner for packages/voice."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
VOICE_PKG = ROOT / "packages" / "voice"
VOICE_TESTS = VOICE_PKG / "tests"
for p in (str(VOICE_PKG), str(VOICE_TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from test_voice import (  # noqa: E402,F401
    AudioAndVadTests,
    CatalogAndSettingsTests,
    CloudAndPolishTests,
    HostApiAndCliTests,
    NormalizeTests,
    StoreAndGpuPolicyTests,
    WorkerSupervisorE2ETests,
)


if __name__ == "__main__":
    unittest.main()
