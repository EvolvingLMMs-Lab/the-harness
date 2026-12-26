"""What a command writes is kept as the text it is, whatever encoding its programs write, here and on another machine; and which variables a
command does not get."""
import ctypes
import os
from pathlib import Path
import random
import sys
import tempfile
import time
import unittest
from unittest import mock

from harness.core import procs, ssh
from harness.core.output_text import Utf8Output, other_encoding
from harness_workspace.worker import WorkspaceEnvironment, names_a_secret, target_environment
from test_ssh_transport_and_workspace import _local_bridge_spawn

SAID = "中文 é ü 日本 한국 😀 Ω"


def bytes_of(*parts):
    """A command that writes these bytes."""
    return [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({b''.join(parts)!r})"]


class CommandTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        (self.base / "project").mkdir()
        self.here = WorkspaceEnvironment(self.base / "project", self.base / "outputs")
        self.addCleanup(self.here.close)
        self.episode = self.here.reset("free", 0).episode_id

    def executed(self, command, env=None):
        started = self.here._call_tick(self.episode, self.here._cursor.step, {"type": "run", "command": command, "env": env})["result"]
        self.assertIn("process_id", started, started)
        process = self.here.processes[started["process_id"]]
        self.assertTrue(process.done.wait(30))
        return process.result()["exit_code"], process.output.read_bytes().decode("utf-8").replace("\r\n", "\n")

    @unittest.skipUnless(os.name == "nt", "PowerShell")
    def test_powershell(self):
        code, text = self.executed("echo a && echo b")  # what the Windows PowerShell cannot read at all
        self.assertEqual(code, 1)
        self.assertIn("+ echo a && echo b", text)
        self.assertNotIn("\ufffd", text)
        self.assertEqual(self.executed(f"echo '{SAID}'"), (0, SAID + "\n"))
        self.assertEqual(self.executed(f"cmd /c echo {SAID}"), (0, SAID + "\n"))
        self.assertIn(SAID, self.executed(f"Write-Error '{SAID}'")[1])
        self.assertEqual(self.executed(f"$x = & '{sys.executable}' -c \"print('{SAID}')\"; $x"), (0, SAID + "\n"))
        self.assertEqual(self.executed("exit 5")[0], 5)

    @unittest.skipUnless(os.name == "nt", "the console of Windows")
    def test_a_program_without_a_shell(self):
        self.assertEqual(self.executed(["cmd", "/c", f"echo {SAID}& exit 3"]), (3, SAID + "\n"))
        failed = self.here._call_tick(self.episode, self.here._cursor.step, {"type": "run", "command": ["there-is-no-such-program"]})["result"]
        self.assertEqual(failed["error"], "FileNotFoundError")

    @unittest.skipUnless(os.name == "nt", "the job of Windows")
    def test_what_a_command_started_is_over_with_it(self):
        """A command starts processes at once, with an output of their own, and ends by itself, is stopped, or takes too long: when it is
        over, all of them are, not only told to end; also when the system takes its time to put it into its job."""
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.OpenProcess.restype = ctypes.c_void_p
        child = "import time; memory = bytearray(50_000_000); time.sleep(60)"
        code = ("import subprocess, sys, time; none = subprocess.DEVNULL\n"
                f"all = [subprocess.Popen([sys.executable, '-S', '-c', {child!r}], stdin=none, stdout=none, stderr=none) for _ in range(6)]\n"
                "print(*[one.pid for one in all], flush=True); time.sleep(float(sys.argv[1]))")
        attach = procs._attach_windows_job
        for how, seconds, timeout, late in (("exited", 1, 60, 0), ("cancelled", 60, 60, 0), ("timeout", 60, 3, 0), ("cancelled", 60, 60, 1)):
            with mock.patch.object(procs, "_attach_windows_job", lambda process, late=late: (time.sleep(late), attach(process))[1]):
                started = self.here._call_tick(self.episode, self.here._cursor.step, {
                    "type": "run", "command": [sys.executable, "-c", code, str(seconds)], "timeout": timeout})["result"]
            process, end = self.here.processes[started["process_id"]], time.monotonic() + 30
            while not (told := process.output.read_text().split()) and time.monotonic() < end:
                time.sleep(0.01)
            handles = [ctypes.c_void_p(kernel32.OpenProcess(0x00100000, False, int(pid))) for pid in told]
            if how == "cancelled":
                process.stop()
            self.assertTrue(process.done.wait(30))
            over = [kernel32.WaitForSingleObject(handle, 0) == 0 for handle in handles]
            for handle in handles:
                kernel32.CloseHandle(handle)
            self.assertEqual((process.result()["status"], over), (how, [True] * 6))

    @unittest.skipIf(os.name == "nt", "a POSIX shell")
    def test_sh(self):
        self.assertEqual(self.executed(f"echo '{SAID}'; echo '{SAID}' >&2"), (0, f"{SAID}\n{SAID}\n"))
        self.assertEqual(self.executed(bytes_of("中文\n".encode("gbk")), env={"LC_ALL": "zh_CN.GBK"}), (0, "中文\n"))

    def test_python(self):
        self.assertEqual(self.executed([sys.executable, "-c", f"print({SAID!r})"]), (0, SAID + "\n"))

    def test_a_program_that_writes_another_encoding(self):
        with mock.patch("harness_workspace.worker.other_encoding", lambda _environment: "gb18030"):
            self.assertEqual(self.executed(bytes_of("找不到文件\n".encode("gbk"), f"{SAID}\n".encode(), "没有换行".encode("gbk"))),
                             (0, f"找不到文件\n{SAID}\n没有换行"))

    def test_on_another_machine(self):
        client = ssh.SshClient("machine", spawn_fn=_local_bridge_spawn)
        self.addCleanup(client.close)

        def executed(command, **env):
            result = client.call("proc_start", {"root": str(self.base / "project"), "command": command, "timeout": 30, "env": env})
            end = time.monotonic() + 30
            while not result["ready"] and time.monotonic() < end:
                time.sleep(0.05)
                result = client.call("proc_poll", {"process_id": result["process_id"]})
            return result["output"]["text"]

        self.assertEqual(executed(bytes_of(f"{SAID}\n".encode())), SAID + "\n")
        if os.name != "nt":
            self.assertEqual(executed(f"echo '{SAID}'"), SAID + "\n")
            self.assertEqual(executed(bytes_of("找不到\n".encode("gbk")), LC_ALL="zh_CN.GBK"), "找不到\n")
        elif other_encoding({}) != "utf-8":  # the bridge is for POSIX: here it shows that it decodes what is not UTF-8
            own = "café" if other_encoding({}) == "cp1252" else "找不到"
            self.assertEqual(executed(bytes_of(own.encode(other_encoding({})))), own)


class Utf8OutputTests(unittest.TestCase):
    def test_wherever_the_output_is_cut(self):
        whole = "找不到 €\r\n50%\r".encode("gb18030") + f"{SAID}\n".encode() + "末尾没有换行".encode("gb18030")
        for seed in range(200):
            cut, output, given, at = random.Random(seed), Utf8Output("gb18030"), b"", 0
            while at < len(whole):
                size = cut.randint(1, 9)
                given, at = given + output.write(whole[at:at + size]), at + size
            self.assertEqual((given + output.write(b"", last=True)).decode("utf-8"), f"找不到 €\r\n50%\r{SAID}\n末尾没有换行")

    def test_ascii_is_given_at_once_and_a_line_without_end_is_not_kept_for_ever(self):
        output = Utf8Output("gb18030")
        self.assertEqual(output.write(b"Name: "), b"Name: ")
        for encoding in ("utf-8", "gb18030"):
            output, line = Utf8Output("gb18030"), "中é" * 30000
            given = output.write(line.encode(encoding)[:-1])
            self.assertTrue(line.startswith(given.decode("utf-8")) and len(given) > 100000)

    def test_what_is_text_in_no_encoding(self):
        self.assertEqual(Utf8Output("utf-8").write(b"a\xff\n"), "a\ufffd\n".encode())

    @unittest.skipIf(os.name == "nt", "the variables of POSIX")
    def test_the_encoding_of_the_environment(self):
        for environment, encoding in (({"LANG": "zh_CN.GBK"}, "gb18030"), ({"LANG": "en_US.UTF-8", "LC_ALL": "ja_JP.eucJP"}, "euc_jp"),
                                      ({"LANG": "C"}, "utf-8"), ({}, "utf-8")):
            self.assertEqual(other_encoding(environment), encoding)


class SecretNamesTests(unittest.TestCase):
    def test_names(self):
        for name in ("OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "DB_PASSWORD", "MYSQL_PASSWD", "DB_PASS", "KEY_PASSPHRASE", "MYSQL_PWD",
                     "GH_PAT", "GOOGLE_APPLICATION_CREDENTIALS", "SIGNING_PRIVATE", "NPM_AUTH", "BASIC_AUTH", "SITE_COOKIE", "AWS_SESSION", "my_session_id"):
            self.assertTrue(names_a_secret(name), name)
        for name in ("PATH", "PWD", "OLDPWD", "TEMP", "HTTPS_PROXY", "SSH_AUTH_SOCK", "GIT_AUTHOR_NAME", "XDG_SESSION_TYPE", "SessionName", "XAUTHORITY",
                     "DBUS_SESSION_BUS_ADDRESS"):
            self.assertFalse(names_a_secret(name), name)

    def test_the_environment_of_a_command(self):
        given = {"PATH": "/bin", "SITE_COOKIE": "1", "NPM_AUTH": "1", "SSH_AUTH_SOCK": "/s"}
        clean = target_environment(given, overrides={"MY_TOKEN": "given on purpose"})
        self.assertEqual({name for name in clean if name in given or name == "MY_TOKEN"}, {"PATH", "SSH_AUTH_SOCK", "MY_TOKEN"})


if __name__ == "__main__":
    unittest.main()
