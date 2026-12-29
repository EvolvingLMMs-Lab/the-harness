"""Working on after a restart is on unless the person chose otherwise."""
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness import settings
from harness.host import login


class AutostartTests(TestCase):
    def test_it_is_on_by_default_and_on_the_general_page(self):
        described = settings.described()
        self.assertIs(described["agent"]["autostart"]["default"], True)
        self.assertEqual(settings.page_of("agent", "autostart"), "general")
        self.assertTrue(described["agent"]["autostart"]["title"]["zh"])
        self.assertTrue(described["agent"]["autostart"]["about"]["zh"])

    def test_explicit_autostart_choice_writes_default_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HARNESS_DATA": tmp}), \
                    mock.patch.object(login, "uninstall"), \
                    mock.patch.object(login, "install"):
                login.autostart(False)
                marker = Path(tmp) / "host" / "shell-autostart-default"
                self.assertTrue(marker.is_file(), "turning autostart off must record shell-autostart-default marker")
