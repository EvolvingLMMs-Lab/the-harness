"""Regression tests for kernel audit-hook bypasses in permissions.py and isolation.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness.runtime.safety import permissions

_SRC = str(Path(__file__).resolve().parents[1] / "src")


def _run_isolated_python(code: str) -> dict:
    env = {**os.environ, "PYTHONPATH": _SRC + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    if proc.returncode != 0:
        raise AssertionError(f"subprocess failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


class KernelAuditHookHardeningTests(unittest.TestCase):
    def test_permissions_credentials_handles_folder_and_windows_extended_prefix(self):
        self.assertTrue(permissions.credentials(os.path.join("home", ".aws")))
        self.assertTrue(permissions.credentials(os.path.join("home", ".ssh")))
        self.assertTrue(permissions.credentials(r"$HOME\.ssh\config"))  # as PowerShell has it, on every system
        self.assertTrue(permissions.credentials("$HOME/.ssh/config"))
        self.assertFalse(permissions.credentials(r"src\ssh\config"))
        with tempfile.TemporaryDirectory() as folder:
            cfg = os.path.join(folder, "config.toml")
            old = os.environ.get("HARNESS_DATA")
            os.environ["HARNESS_DATA"] = folder
            try:
                self.assertTrue(permissions.credentials(cfg))
                if os.name == "nt":
                    self.assertTrue(permissions.credentials("\\\\?\\" + os.path.realpath(cfg)))
            finally:
                if old is None:
                    os.environ.pop("HARNESS_DATA", None)
                else:
                    os.environ["HARNESS_DATA"] = old

    def test_permissions_hook_blocks_chdir_credentials_symlink_dst_and_exec_argv(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            ws.mkdir()
            (ws / "local.txt").write_text("ok", encoding="utf-8")
            aws_dir = root / ".aws"
            aws_dir.mkdir()
            (aws_dir / "credentials").write_text("secret", encoding="utf-8")
            outside_link = root / "escaped_link"
            outside_target = root / "victim.txt"

            script = f"""
import json, os, sys, threading
from harness.runtime.safety import permissions

events = []
def ask(**kw):
    events.append(kw)
    raise ValueError("denied:" + str(kw.get("sensitive") or kw.get("action")))

permissions.install(set(), [{str(ws)!r}], ask)

out = {{}}
def run_as_program():
    # 1. chdir into .aws and open relative 'credentials' must trigger credentials guard
    os.chdir({str(aws_dir)!r})
    try:
        open("credentials").read()
        out["chdir_cred"] = "ALLOWED"
    except PermissionError as err:
        out["chdir_cred"] = str(err)

    # 2. os.symlink(inside, outside) must inspect destination args[1]
    try:
        sys.audit("os.symlink", {str(ws / "local.txt")!r}, {str(outside_link)!r})
        out["symlink_dst"] = "ALLOWED"
    except PermissionError as err:
        out["symlink_dst"] = str(err)

    # 3. os.posix_spawn / os.exec must preserve full argv for deleting & credentials checks
    try:
        sys.audit("os.posix_spawn", "/bin/rm", ["rm", "-rf", {str(outside_target)!r}], {{}})
        out["spawn_rm"] = "ALLOWED"
    except PermissionError as err:
        out["spawn_rm"] = str(err)

    try:
        sys.audit("os.exec", "/bin/cat", ["cat", "/home/u/.ssh/id_rsa"], {{}})
        out["exec_cred"] = "ALLOWED"
    except PermissionError as err:
        out["exec_cred"] = str(err)

t = threading.Thread(target=run_as_program)
t.start()
t.join()
print(json.dumps(out))
"""
            res = _run_isolated_python(script)
            self.assertEqual(res["chdir_cred"], "denied:credentials")
            self.assertEqual(res["symlink_dst"], "denied:write")
            self.assertEqual(res["spawn_rm"], "denied:deleting")
            self.assertEqual(res["exec_cred"], "denied:credentials")

    def test_isolation_private_guard_blocks_extended_path_and_network_guard_blocks_udp_and_dns(self):
        with tempfile.TemporaryDirectory() as td:
            priv_dir = Path(td) / "private"
            priv_dir.mkdir()
            secret = priv_dir / "secret.txt"
            secret.write_text("top-secret", encoding="utf-8")
            target_path = ("\\\\?\\" + os.path.realpath(secret)) if os.name == "nt" else str(secret)

            script = f"""
import json, socket
from harness.runtime.safety import isolation

reported = []
isolation.install_private_guard([{str(priv_dir)!r}], lambda ev, p: reported.append((ev, p)))
isolation.install_network_guard(set())

out = {{}}
try:
    open({target_path!r}).read()
    out["private_open"] = "ALLOWED"
except PermissionError:
    out["private_open"] = "BLOCKED"
out["reported"] = len(reported)

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.sendto(b"ping", ("1.2.3.4", 53))
    out["udp_sendto"] = "ALLOWED"
except PermissionError:
    out["udp_sendto"] = "BLOCKED"
finally:
    s.close()

try:
    socket.gethostbyname("example.com")
    out["gethostbyname"] = "ALLOWED"
except PermissionError:
    out["gethostbyname"] = "BLOCKED"

print(json.dumps(out))
"""
            res = _run_isolated_python(script)
            self.assertEqual(res["private_open"], "BLOCKED")
            self.assertGreaterEqual(res["reported"], 1)
            self.assertEqual(res["udp_sendto"], "BLOCKED")
            self.assertEqual(res["gethostbyname"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
