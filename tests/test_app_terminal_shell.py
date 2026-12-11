"""Desktop terminal login-shell selection and real POSIX PTY regression."""

import os
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from harness_app import terminal


class DefaultShellTests(unittest.TestCase):
    def shell(self, platform, env, executables=None):
        fake_os = SimpleNamespace(name=platform, environ=env, path=os.path)
        with patch.object(terminal, "os", fake_os), patch.object(
            terminal.shutil, "which", side_effect=(executables or {}).get
        ):
            return terminal._default_shell()

    def test_supported_posix_shells_use_login_mode(self):
        for name in ("bash", "zsh", "fish", "ksh", "tcsh", "csh"):
            with self.subTest(shell=name):
                path = f"/usr/local/bin/{name}"
                self.assertEqual(self.shell("posix", {"SHELL": path}), [path, "-l"])

    def test_discovered_shell_uses_login_mode(self):
        for name in ("bash", "zsh"):
            with self.subTest(shell=name):
                path = f"/usr/bin/{name}"
                self.assertEqual(self.shell("posix", {}, {name: path}), [path, "-l"])

    def test_sh_and_unknown_shell_keep_interactive_fallback(self):
        for path in ("/bin/sh", "/usr/bin/custom-shell"):
            with self.subTest(shell=path):
                self.assertEqual(self.shell("posix", {"SHELL": path}), [path, "-i"])
        self.assertEqual(self.shell("posix", {}), ["/bin/sh", "-i"])

    def test_windows_shell_priority_and_arguments_unchanged(self):
        for name in ("pwsh.exe", "powershell.exe", "cmd.exe"):
            with self.subTest(shell=name):
                path = f"C:/tools/{name}"
                expected = [path] if name == "cmd.exe" else [path, "-NoLogo"]
                self.assertEqual(self.shell("nt", {}, {name: path}), expected)
        self.assertEqual(self.shell("nt", {}), ["cmd.exe"])
        self.assertEqual(self.shell("nt", {}, {"pwsh.exe": "pwsh", "cmd.exe": "cmd"}),
                         ["pwsh", "-NoLogo"])


@unittest.skipUnless(os.name == "posix", "requires a native POSIX PTY")
class NativeLoginShellTests(unittest.TestCase):
    def test_bash_is_interactive_and_login_shell_on_pty(self):
        import pty

        bash = shutil.which("bash")
        if bash is None:
            self.skipTest("Bash is not installed")
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"SHELL": bash}):
                cmd = terminal._default_shell()
            env = {"HOME": directory, "PATH": os.defpath, "TERM": "dumb",
                   "LANG": "C", "HISTFILE": os.devnull, "PS1": "test> "}
            master, slave = pty.openpty()
            proc = None
            try:
                proc = subprocess.Popen(cmd, cwd=directory, env=env,
                                        stdin=slave, stdout=slave, stderr=slave,
                                        close_fds=True, start_new_session=True)
                os.close(slave)
                slave = None
                os.write(master, b'shopt -q login_shell && [[ $- == *i* ]]; exit $?\n')
                self.assertEqual(proc.wait(timeout=10), 0)
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if slave is not None:
                    os.close(slave)
                os.close(master)


if __name__ == "__main__":
    unittest.main()
