"""macOS permissions of the desktop backend: macOS prompts the user the first time one is
missing, and the refusal names the app macOS holds responsible."""
import unittest
from unittest import mock
import helpers  # noqa: F401
import harness  # noqa: F401  (a checkout's packages import beside it)
from harness_computer.desktop import macos


class FakeMac:
    """MacSystem's two permission calls, neither permission granted: what each was asked."""

    def __init__(self):
        self.calls = []

    def trusted(self, prompt=False):
        self.calls.append(("accessibility", prompt))
        return False

    def screen_recording(self, prompt=False):
        self.calls.append(("screen_recording", prompt))
        return False


class PermissionTests(unittest.TestCase):
    def test_a_missing_permission_has_macos_prompt_the_user_once(self):
        mac = FakeMac()
        backend = macos.MacBackend(mac=mac)
        for _ in range(2):
            with self.assertRaises(PermissionError):
                backend.require("accessibility", "screen_recording")
        self.assertEqual(mac.calls, [("accessibility", True), ("screen_recording", True),
                                     ("accessibility", False), ("screen_recording", False)])

    def test_reading_the_permissions_prompts_for_nothing(self):
        mac = FakeMac()
        macos.MacBackend(mac=mac).permissions()
        self.assertEqual(mac.calls, [("accessibility", False), ("screen_recording", False)])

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
