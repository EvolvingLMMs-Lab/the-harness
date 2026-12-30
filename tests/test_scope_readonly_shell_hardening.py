"""Regression tests for L4 read-only shell classifier & foreign-place write isolation in scope.py."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from harness_agent.runtime.scope import (
    Scope,
    find_command_foreign_place,
    is_readonly_shell_command,
)


class ScopeReadonlyShellHardeningTests(unittest.TestCase):
    def test_shell_wrapper_and_python_chaining_cannot_bypass_readonly_check(self):
        bypasses = [
            'bash -c "ls" && rm -rf /foreign/place',
            'sh -c "pwd"; touch /foreign/place/pwn',
            'python -c "print(1)" && git -C /foreign/place reset --hard HEAD~5',
            'python3 -c "print(1)" ; rm -rf /foreign/place',
            'powershell -Command "Get-Location" && Remove-Item /foreign/place',
        ]
        for cmd in bypasses:
            self.assertFalse(is_readonly_shell_command(cmd), f"bypass misclassified as read-only: {cmd!r}")

    def test_python_ast_blocks_os_open_path_open_variable_modes_and_dynamic_calls(self):
        bypasses = [
            "python -c \"import os; fd=os.open('/foreign/x', os.O_CREAT|os.O_WRONLY); os.write(fd, b'a')\"",
            "python -c \"from os import open as o; o('/foreign/x', 1)\"",
            "python -c \"from pathlib import Path; Path('/foreign/x').open('w').write('a')\"",
            "python -c \"import io; io.open('/foreign/x', 'w')\"",
            "python -c \"m=chr(119); open('/foreign/x', m).write('a')\"",
            "python -c \"open('/foreign/x', *['w'])\"",
            "python -c \"__import__('os').unlink('/foreign/x')\"",
            "python -c \"import os; getattr(os, 'remove')('/foreign/x')\"",
            "python -c \"import sqlite3; sqlite3.connect('/foreign/x.db')\"",
        ]
        for cmd in bypasses:
            self.assertFalse(is_readonly_shell_command(cmd), f"python bypass misclassified as read-only: {cmd!r}")

    def test_mutating_shell_primitives_and_expansions_rejected(self):
        bypasses = [
            "find /foreign/place -delete",
            "find /foreign/place -exec rm {} +",
            "awk 'BEGIN { system(\"rm -rf /foreign/place\") }'",
            'echo "$(rm -rf /foreign/place)"',
            "echo `rm -rf /foreign/place`",
            "pwd & touch /foreign/place/pwn",
            "git -C /foreign/place diff --output=/foreign/place/pwn.txt",
            "git -c alias.status='!rm -rf /foreign/place' status",
            "env rm -rf /foreign/place",
            "Get-ChildItem /foreign/place | ForEach-Object { git -C $_.FullName reset --hard }",
        ]
        for cmd in bypasses:
            self.assertFalse(is_readonly_shell_command(cmd), f"shell primitive misclassified as read-only: {cmd!r}")

    def test_foreign_place_detection_triggers_for_chained_and_python_bypasses(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "ws"
            proj = root / "proj_a"
            ws.mkdir()
            proj.mkdir()
            actor = Scope(chat_id="main", domain="private", path=("identity",), kind="main", place=None, autonomous=True)
            reg = {"proj_a": proj}

            self.assertEqual(
                find_command_foreign_place(actor, f'bash -c "ls" && rm -rf "{proj}"', actor_folder=ws, registered_places=reg),
                "proj_a",
            )
            self.assertEqual(
                find_command_foreign_place(actor, f'python -c "print(1)" && git -C "{proj}" reset --hard', actor_folder=ws, registered_places=reg),
                "proj_a",
            )
            self.assertEqual(
                find_command_foreign_place(actor, f'find "{proj}" -delete', actor_folder=ws, registered_places=reg),
                "proj_a",
            )
            # Legitimate downward read-only probes remain allowed
            self.assertIsNone(
                find_command_foreign_place(actor, f'python -c "import os; print(os.listdir(r\'{proj}\'))"', actor_folder=ws, registered_places=reg),
            )
            self.assertIsNone(
                find_command_foreign_place(actor, f'python -c "from pathlib import Path; print(Path(r\'{proj}\').open(\'r\').read())"', actor_folder=ws, registered_places=reg),
            )
            self.assertIsNone(
                find_command_foreign_place(actor, f'find "{proj}" -name "*.py"', actor_folder=ws, registered_places=reg),
            )
            self.assertIsNone(
                find_command_foreign_place(actor, f'git -C "{proj}" diff --stat', actor_folder=ws, registered_places=reg),
            )


if __name__ == "__main__":
    unittest.main()
