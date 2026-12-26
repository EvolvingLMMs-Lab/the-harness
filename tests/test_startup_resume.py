"""Regression and contract tests for default-ON autostart and startup auto-resume."""
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness import settings
from harness.host import login


class StartupResumeTests(TestCase):
    def test_defaults_and_cross_frontend_page_placement(self):
        described = settings.described()
        self.assertIs(described["agent"]["autostart"]["default"], True)
        self.assertIs(described["agent"]["auto_resume"]["default"], True)
        self.assertEqual(settings.page_of("agent", "autostart"), "general")
        self.assertEqual(settings.page_of("agent", "auto_resume"), "general")
        self.assertTrue(described["agent"]["auto_resume"]["title"]["zh"])
        self.assertTrue(described["agent"]["auto_resume"]["about"]["zh"])

    def test_explicit_autostart_choice_writes_default_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HARNESS_DATA": tmp}), \
                    mock.patch.object(login, "uninstall"), \
                    mock.patch.object(login, "install"):
                login.autostart(False)
                marker = Path(tmp) / "host" / "shell-autostart-default"
                self.assertTrue(marker.is_file(), "turning autostart off must record shell-autostart-default marker")
