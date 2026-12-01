"""Regression tests for nvidia-smi GPU probing in harness_local_models.tools.gpus()."""
from __future__ import annotations

import subprocess
import sys
from unittest import TestCase, mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "local-models"))


class LocalModelsGpusTests(TestCase):
    def test_nonzero_exit_returns_none_instead_of_crashing(self):
        from harness_local_models import tools

        failed = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=255,
            stdout="Failed to initialize NVML: Unknown Error\n",
            stderr="",
        )
        with mock.patch("shutil.which", return_value="/usr/bin/nvidia-smi"), \
             mock.patch("subprocess.run", return_value=failed):
            self.assertIsNone(tools.gpus())

    def test_malformed_or_na_lines_are_ignored_safely(self):
        from harness_local_models import tools

        ok_mixed = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout=(
                "0, NVIDIA GeForce RTX 4090, 2048, 24576\n"
                "1, Integrated GPU, [N/A], [N/A]\n"
                "unexpected warning line\n"
            ),
            stderr="",
        )
        with mock.patch("shutil.which", return_value="/usr/bin/nvidia-smi"), \
             mock.patch("subprocess.run", return_value=ok_mixed):
            rows = tools.gpus()
        self.assertEqual(rows, [{"index": 0, "name": "NVIDIA GeForce RTX 4090", "used_gb": 2.0, "total_gb": 24.0}])

    def test_all_unparseable_lines_returns_none(self):
        from harness_local_models import tools

        garbage = subprocess.CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="Failed to initialize NVML: Driver/library version mismatch\n",
            stderr="",
        )
        with mock.patch("shutil.which", return_value="/usr/bin/nvidia-smi"), \
             mock.patch("subprocess.run", return_value=garbage):
            self.assertIsNone(tools.gpus())

    def test_empty_stdout_returns_empty_list(self):
        from harness_local_models import tools

        empty = subprocess.CompletedProcess(args=["nvidia-smi"], returncode=0, stdout="", stderr="")
        with mock.patch("shutil.which", return_value="/usr/bin/nvidia-smi"), \
             mock.patch("subprocess.run", return_value=empty):
            self.assertEqual(tools.gpus(), [])
