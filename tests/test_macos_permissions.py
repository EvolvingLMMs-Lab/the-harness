"""macOS permissions of the desktop backend: the refusal names the app macOS holds responsible."""
import unittest
from unittest import mock
import helpers  # noqa: F401
import harness  # noqa: F401  (a checkout's packages import beside it)
from harness_computer.desktop import macos


class PermissionTests(unittest.TestCase):
    def test_the_refusal_names_the_app_macos_holds_responsible(self):
        code = "/Applications/Visual Studio Code.app/Contents/MacOS/Code"
        with mock.patch.dict("os.environ", {"TERM_PROGRAM": ""}), \
                mock.patch.object(macos, "_responsible_path", return_value=code):
            self.assertIn("for Visual Studio Code:", macos.refusal(["accessibility"]))
        # A program outside an app's own executables is allowed by its path.
        python = "/Applications/The Harness.app/Contents/Resources/runtime/python/bin/python3"
        with mock.patch.object(macos, "_responsible_path", return_value=python):
            self.assertEqual(macos.responsible(), python)


if __name__ == "__main__":
    unittest.main()
