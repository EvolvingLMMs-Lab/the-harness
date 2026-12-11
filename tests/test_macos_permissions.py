"""macOS permissions of the desktop backend: macOS prompts the user the first time one is
missing, and the refusal names the app macOS holds responsible."""
import ctypes
import os
import unittest
from unittest import mock
import helpers  # noqa: F401
import harness  # noqa: F401  (a checkout's packages import beside it)
from harness import sdk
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
                mock.patch.object(macos, "responsible_process_path", return_value=code) as path:
            self.assertIn("for Visual Studio Code:", macos.refusal(["accessibility"]))
            path.assert_called_once_with(os.getpid())
        # A program outside an app's own executables is allowed by its path.
        python = "/Applications/The Harness.app/Contents/Resources/runtime/python/bin/python3"
        with mock.patch.object(macos, "responsible_process_path", return_value=python):
            self.assertEqual(macos.responsible(), python)


class ResponsibleProcessTests(unittest.TestCase):
    def test_looks_up_the_responsible_executable_for_the_requested_pid(self):
        executable = b"/Applications/The Harness.app/Contents/MacOS/the-harness"

        def proc_pidpath(pid, buffer, size):
            self.assertEqual(pid, 123)
            buffer.value = executable
            return len(executable)

        with mock.patch("sys.platform", "darwin"), mock.patch.object(ctypes, "CDLL") as library:
            system = library.return_value
            system.responsibility_get_pid_responsible_for_pid.return_value = 123
            system.proc_pidpath.side_effect = proc_pidpath
            self.assertEqual(sdk.responsible_process_path(456), os.fsdecode(executable))
            system.responsibility_get_pid_responsible_for_pid.assert_called_once_with(456)

    def test_unknown_responsibility_or_exited_process_has_no_path(self):
        with mock.patch("sys.platform", "darwin"), mock.patch.object(ctypes, "CDLL") as library:
            system = library.return_value
            system.responsibility_get_pid_responsible_for_pid.return_value = -1
            self.assertIsNone(sdk.responsible_process_path(456))
            system.proc_pidpath.assert_not_called()
            system.responsibility_get_pid_responsible_for_pid.return_value = 123
            system.proc_pidpath.return_value = 0
            self.assertIsNone(sdk.responsible_process_path(456))
            del system.responsibility_get_pid_responsible_for_pid
            self.assertIsNone(sdk.responsible_process_path(456))

    def test_off_macos_and_invalid_pids_do_not_query_the_system(self):
        with mock.patch.object(ctypes, "CDLL") as library:
            with mock.patch("sys.platform", "linux"):
                self.assertIsNone(sdk.responsible_process_path(456))
            with mock.patch("sys.platform", "darwin"):
                for invalid in (None, 0, -1, 2**32 + 456):
                    self.assertIsNone(sdk.responsible_process_path(invalid))
            library.assert_not_called()


if __name__ == "__main__":
    unittest.main()
