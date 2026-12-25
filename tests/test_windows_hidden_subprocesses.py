"""Regression and AST contract tests for Windows console-window suppression.

On Windows, a GUI host process without a console (such as the desktop shell) spawns a
visible black ``conhost.exe`` console window for every child console process unless
``CREATE_NO_WINDOW`` is set in ``creationflags``.

This module verifies:
1. ``harness.core.procs.hidden_window_kwargs`` (and its ``harness.sdk`` export) and
   ``start_detached`` produce the right Windows flags and stay a clean no-op on POSIX.
2. High-frequency runtime subprocess paths (``tree_git._run_git``,
   ``tree_git._terminate_process_tree``, ``harness_external_agents.registry._quiet``,
   ``harness_app.host.place``) pass ``CREATE_NO_WINDOW`` on Windows.
3. Static AST contract across ``src/harness/`` and ``packages/``: every
   ``subprocess.{run,Popen,call,check_call,check_output}`` call site must suppress
   Windows console windows via ``hidden_window_kwargs`` / ``CREATE_NO_WINDOW`` /
   ``start_detached``, unless explicitly registered in ``EXEMPT_SUBPROCESS_CALLS`` with
   an interactive or strictly POSIX-only justification.
4. Rust Tauri shell (``packages/app/shell/src-tauri/src``) keeps ``CREATE_NO_WINDOW``
   on its Windows Python launcher and introduces no unreviewed Windows ``Command::new``.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re
import subprocess
import unittest
from unittest import mock

from harness.core import procs
import harness.sdk as sdk

ROOT = Path(__file__).resolve().parents[1]
WIN32_CREATE_NO_WINDOW = 0x08000000
WIN32_CREATE_NEW_PROCESS_GROUP = 0x00000200

_SUBPROCESS_FUNCS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
_IGNORED_PARTS = frozenset({".venv", "node_modules", "__pycache__", "target", "build", "dist", ".deps"})

# Explicit exemptions for calls that either:
#   (a) intentionally launch an interactive user-facing CLI/editor/GUI app, or
#   (b) are strictly POSIX-only (Darwin/Linux) and never execute on Windows.
# Keyed by (posix_relative_path, enclosing_qualname). Every entry MUST stay live
# (stale entries fail the contract test).
EXEMPT_SUBPROCESS_CALLS: dict[tuple[str, str], str] = {
    ("src/harness/cli.py", "_config"):
        "Interactive `harness config edit` foreground editor ($VISUAL/$EDITOR/notepad/vi).",
    ("src/harness/update.py", "main"):
        "Interactive CLI `the-harness update` streaming pip/install output to user's terminal.",
    ("packages/app/harness_app/dialogs.py", "pick_folder"):
        "macOS/Linux-only native OS folder dialogs (osascript/zenity/kdialog); Windows uses COM.",
    ("packages/app/harness_app/dialogs.py", "pick_file"):
        "macOS/Linux-only native OS file dialogs (osascript/zenity/kdialog); Windows uses COM.",
    ("packages/app/harness_app/shell.py", "open_window"):
        "Explicitly launches the desktop GUI application detached in its own window.",
    ("packages/app/harness_app/shell.py", "_as_administrator"):
        "macOS-only osascript administrator privilege prompt.",
    ("packages/app/harness_app/terminal.py", "TerminalSession._start"):
        "POSIX PTY slave spawn branch (Windows pipe fallback in same method uses hidden_window_kwargs).",
    ("packages/external-agents/harness_external_agents/terminal.py", "PosixTerminal.__init__"):
        "POSIX-only interactive PTY slave using fcntl/termios.TIOCSCTTY.",
    ("packages/computer/harness_computer/desktop/display.py", "Display.start"):
        "Linux-only virtual display (Xvfb/Wayland) guard process.",
    ("packages/computer/harness_computer/desktop/display.py", "_guard.run"):
        "Linux-only virtual display child server inside X11/Wayland guard.",
    ("packages/computer/harness_computer/desktop/display.py", "_root_property"):
        "Linux-only X11 xprop query.",
    ("packages/computer/harness_computer/desktop/linux.py", "LinuxBackend.launch"):
        "Linux-only desktop GUI application launch for computer automation.",
    ("packages/computer/harness_computer/desktop/macos.py", "MacBackend.launch"):
        "macOS-only desktop GUI application launch for computer automation.",
    ("packages/computer/harness_computer/desktop/macos.py", "_parents"):
        "macOS-only `ps -A -o pid=,ppid=` process table query.",
    ("packages/computer/harness_computer/desktop/windows.py", "WindowsBackend.launch"):
        "Explicitly launches target Windows GUI applications (SW_SHOWNOACTIVATE) for desktop automation.",
    ("packages/computer/harness_computer/desktop/vm.py", "accelerator"):
        "macOS-only `sysctl -n kern.hv_support` probe.",
    ("packages/computer/harness_computer/desktop/vm.py", "build_helper"):
        "macOS-only swiftc/codesign build for Virtualization.framework helper.",
    ("packages/computer/harness_computer/desktop/vm.py", "_clone"):
        "macOS-only APFS `cp -c` clone.",
    ("packages/computer/harness_computer/desktop/vm.py", "_start_vz"):
        "macOS-only Virtualization.framework helper process.",
    ("packages/computer/harness_computer/overlays.py", "_rects_x11"):
        "Linux-only X11 xdotool window geometry query.",
    ("packages/local-models/harness_local_models/tools.py", "download"):
        "Interactive CLI model/dataset downloader streaming progress to terminal.",
    ("packages/local-models/scripts/hf_mirror_download.py", "curl"):
        "Standalone CLI download script streaming curl progress.",
    ("packages/local-models/scripts/modelscope_download.py", "main.fetch"):
        "Standalone CLI download script streaming curl progress.",
}


def _expr_suppresses_window(node: ast.AST | None) -> bool:
    """Return True if an AST expression references hidden_window_kwargs, CREATE_NO_WINDOW, or 0x08000000."""
    if node is None:
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id in ("hidden_window_kwargs", "CREATE_NO_WINDOW", "start_detached"):
            return True
        if isinstance(sub, ast.Attribute) and sub.attr in ("hidden_window_kwargs", "CREATE_NO_WINDOW"):
            return True
        if isinstance(sub, ast.Constant):
            if sub.value == "CREATE_NO_WINDOW" or sub.value == WIN32_CREATE_NO_WINDOW:
                return True
    return False


def _iter_scope_nodes(scope_node: ast.AST):
    """Yield AST nodes belonging directly to `scope_node`, never descending into nested defs/classes."""
    stack = list(ast.iter_child_nodes(scope_node))
    while stack:
        cur = stack.pop()
        yield cur
        if not isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(cur))


def _calls_helper(node: ast.AST | None, module_helpers: set[str]) -> bool:
    if node is None or not module_helpers:
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in module_helpers:
            return True
    return False


def _expr_uses_safe_var(node: ast.AST | None, safe: set[str]) -> bool:
    if node is None or not safe:
        return False
    return any(isinstance(sub, ast.Name) and sub.id in safe for sub in ast.walk(node))


def _collect_safe_vars(scope_node: ast.AST, module_helpers: set[str]) -> set[str]:
    """Collect local variable names in `scope_node` (excluding nested scopes) assigned or updated
    with window-suppressing expressions."""
    safe: set[str] = set()
    scope_nodes = list(_iter_scope_nodes(scope_node))
    changed = True
    while changed:
        changed = False
        for node in scope_nodes:
            # var = <expr>  or  var["creationflags"] = <expr>
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                tgt = node.targets[0]
                if isinstance(tgt, ast.Name):
                    if (
                        _expr_suppresses_window(node.value)
                        or _calls_helper(node.value, module_helpers)
                        or _expr_uses_safe_var(node.value, safe)
                    ):
                        if tgt.id not in safe:
                            safe.add(tgt.id)
                            changed = True
                elif (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.value, ast.Name)
                    and isinstance(tgt.slice, ast.Constant)
                    and tgt.slice.value == "creationflags"
                ):
                    if _expr_suppresses_window(node.value) or _expr_uses_safe_var(node.value, safe):
                        if tgt.value.id not in safe:
                            safe.add(tgt.value.id)
                            changed = True
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if (
                    _expr_suppresses_window(node.value)
                    or _calls_helper(node.value, module_helpers)
                    or _expr_uses_safe_var(node.value, safe)
                ):
                    if node.target.id not in safe:
                        safe.add(node.target.id)
                        changed = True
            # var.update(hidden_window_kwargs(...))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update":
                if isinstance(node.func.value, ast.Name):
                    if any(
                        _expr_suppresses_window(a) or _calls_helper(a, module_helpers) or _expr_uses_safe_var(a, safe)
                        for a in node.args
                    ):
                        if node.func.value.id not in safe:
                            safe.add(node.func.value.id)
                            changed = True
    return safe


def _module_safe_helpers(tree: ast.Module) -> set[str]:
    """Return top-level function names in `tree` that actually RETURN window-suppressing flags."""
    helpers: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or node.name in helpers:
                continue
            local_safe = _collect_safe_vars(node, helpers)
            for sub in _iter_scope_nodes(node):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    if (
                        _expr_suppresses_window(sub.value)
                        or _calls_helper(sub.value, helpers)
                        or _expr_uses_safe_var(sub.value, local_safe)
                    ):
                        helpers.add(node.name)
                        changed = True
                        break
    return helpers


def _collect_subprocess_imports(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Collect module aliases for `subprocess` and directly imported `subprocess.<fn>` names."""
    module_aliases: set[str] = {"subprocess"}
    direct_funcs: set[str] = {"Popen", "check_output", "check_call"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "subprocess":
                    module_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            for alias in node.names:
                if alias.name in _SUBPROCESS_FUNCS:
                    direct_funcs.add(alias.asname or alias.name)
    return module_aliases, direct_funcs


def _call_is_suppressed(call: ast.Call, safe_vars: set[str], module_helpers: set[str]) -> bool:
    for kw in call.keywords:
        if kw.arg is None:
            # **kwargs unpack
            if _expr_suppresses_window(kw.value) or _calls_helper(kw.value, module_helpers):
                return True
            if isinstance(kw.value, ast.Name) and kw.value.id in safe_vars:
                return True
        elif kw.arg == "creationflags":
            if _expr_suppresses_window(kw.value):
                return True
            if isinstance(kw.value, ast.Name) and kw.value.id in safe_vars:
                return True
    return False


def _is_subprocess_call(
    node: ast.Call,
    module_aliases: set[str] | None = None,
    direct_funcs: set[str] | None = None,
) -> str | None:
    aliases = module_aliases if module_aliases is not None else {"subprocess"}
    directs = direct_funcs if direct_funcs is not None else {"Popen", "check_output", "check_call"}
    fn = node.func
    if isinstance(fn, ast.Attribute) and fn.attr in _SUBPROCESS_FUNCS:
        if isinstance(fn.value, ast.Name) and fn.value.id in aliases:
            return f"subprocess.{fn.attr}"
    if isinstance(fn, ast.Name) and fn.id in directs:
        return fn.id
    return None


def _scan_module_for_violations(
    tree: ast.Module,
    rel_path: str,
    *,
    exempt: dict[tuple[str, str], str] | None = None,
) -> tuple[list[str], set[tuple[str, str]]]:
    violations: list[str] = []
    seen_exempt: set[tuple[str, str]] = set()
    exempt_map = EXEMPT_SUBPROCESS_CALLS if exempt is None else exempt
    helpers = _module_safe_helpers(tree)
    module_aliases, direct_funcs = _collect_subprocess_imports(tree)

    def visit(node: ast.AST, stack: tuple[str, ...], scope: ast.AST):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            next_stack = (*stack, node.name)
            next_scope = node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else scope
            for child in ast.iter_child_nodes(node):
                visit(child, next_stack, next_scope)
            return

        if isinstance(node, ast.Call):
            call_name = _is_subprocess_call(node, module_aliases, direct_funcs)
            if call_name is not None:
                qual = ".".join(stack) or "<module>"
                safe_vars = _collect_safe_vars(scope, helpers)
                if not _call_is_suppressed(node, safe_vars, helpers):
                    key = (rel_path, qual)
                    if key in exempt_map:
                        seen_exempt.add(key)
                    else:
                        violations.append(f"{rel_path}:{node.lineno} ({qual}) -> {call_name}")

        for child in ast.iter_child_nodes(node):
            visit(child, stack, scope)

    visit(tree, (), tree)
    return violations, seen_exempt


class HiddenWindowHelperTests(unittest.TestCase):
    def test_sdk_exports_hidden_window_kwargs(self):
        self.assertIs(sdk.hidden_window_kwargs, procs.hidden_window_kwargs)

    def test_hidden_window_kwargs_windows_default(self):
        with mock.patch.object(procs.os, "name", "nt"):
            kw = procs.hidden_window_kwargs()
        self.assertEqual(set(kw), {"creationflags"})
        self.assertTrue(kw["creationflags"] & WIN32_CREATE_NO_WINDOW)
        self.assertFalse(kw["creationflags"] & WIN32_CREATE_NEW_PROCESS_GROUP)

    def test_hidden_window_kwargs_windows_new_process_group(self):
        with mock.patch.object(procs.os, "name", "nt"):
            kw = procs.hidden_window_kwargs(new_process_group=True)
        self.assertEqual(
            kw["creationflags"],
            WIN32_CREATE_NO_WINDOW | WIN32_CREATE_NEW_PROCESS_GROUP,
        )

    def test_hidden_window_kwargs_windows_fallback_without_subprocess_attrs(self):
        # Simulates running tests on POSIX while os.name is patched to "nt".
        fake_sub = mock.MagicMock(spec=[])
        with mock.patch.object(procs.os, "name", "nt"), mock.patch.object(procs, "subprocess", fake_sub):
            self.assertEqual(procs.hidden_window_kwargs(), {"creationflags": WIN32_CREATE_NO_WINDOW})
            self.assertEqual(
                procs.hidden_window_kwargs(new_process_group=True),
                {"creationflags": WIN32_CREATE_NO_WINDOW | WIN32_CREATE_NEW_PROCESS_GROUP},
            )

    def test_hidden_window_kwargs_posix_is_empty(self):
        with mock.patch.object(procs.os, "name", "posix"):
            self.assertEqual(procs.hidden_window_kwargs(), {})
            self.assertEqual(procs.hidden_window_kwargs(new_process_group=True), {})

    def test_start_detached_uses_hidden_window_kwargs_on_windows(self):
        captured: dict = {}

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return mock.MagicMock()

        with mock.patch.object(procs.os, "name", "nt"):
            procs.start_detached(["echo", "hi"], popen=fake_popen)
        self.assertEqual(
            captured["kwargs"]["creationflags"],
            WIN32_CREATE_NO_WINDOW | WIN32_CREATE_NEW_PROCESS_GROUP,
        )
        self.assertNotIn("start_new_session", captured["kwargs"])

    def test_start_detached_uses_start_new_session_on_posix(self):
        captured: dict = {}

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return mock.MagicMock()

        with mock.patch.object(procs.os, "name", "posix"):
            procs.start_detached(["echo", "hi"], popen=fake_popen)
        self.assertTrue(captured["kwargs"]["start_new_session"])
        self.assertNotIn("creationflags", captured["kwargs"])

    def test_hidden_window_kwargs_real_subprocess_execution(self):
        import sys

        for new_group in (False, True):
            res = subprocess.run(
                [sys.executable, "-c", "print('ok')"],
                capture_output=True,
                text=True,
                timeout=15,
                **procs.hidden_window_kwargs(new_process_group=new_group),
            )
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout.strip(), "ok")


class RuntimeSubprocessRegressionTests(unittest.TestCase):
    def test_tree_git_run_git_passes_create_no_window_and_new_process_group(self):
        from harness_agent.tree import tree_git

        fake_proc = mock.MagicMock()
        fake_proc.communicate.return_value = ("ok", "")
        fake_proc.returncode = 0
        captured: dict = {}

        def fake_popen(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return fake_proc

        with (
            mock.patch.object(tree_git.os, "name", "nt"),
            mock.patch.object(procs.os, "name", "nt"),
            mock.patch.object(tree_git, "_GIT_BIN", "git"),
            mock.patch.object(tree_git.subprocess, "Popen", side_effect=fake_popen),
        ):
            tree_git._run_git(Path("."), "status")

        flags = captured["kwargs"].get("creationflags", 0)
        self.assertTrue(
            flags & WIN32_CREATE_NO_WINDOW,
            f"tree_git._run_git missing CREATE_NO_WINDOW: creationflags={hex(flags)}",
        )
        self.assertTrue(
            flags & WIN32_CREATE_NEW_PROCESS_GROUP,
            f"tree_git._run_git missing CREATE_NEW_PROCESS_GROUP: creationflags={hex(flags)}",
        )

    def test_tree_git_terminate_process_tree_taskkill_passes_create_no_window(self):
        from harness_agent.tree import tree_git

        fake_proc = mock.MagicMock()
        fake_proc.poll.return_value = None
        fake_proc.pid = 42424
        captured: dict = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with (
            mock.patch.object(tree_git.os, "name", "nt"),
            mock.patch.object(procs.os, "name", "nt"),
            mock.patch.object(tree_git.subprocess, "run", side_effect=fake_run),
        ):
            tree_git._terminate_process_tree(fake_proc)

        flags = captured["kwargs"].get("creationflags", 0)
        self.assertTrue(
            flags & WIN32_CREATE_NO_WINDOW,
            f"tree_git._terminate_process_tree taskkill missing CREATE_NO_WINDOW: creationflags={hex(flags)}",
        )

    def test_external_agents_registry_quiet_passes_create_no_window(self):
        from harness_external_agents import registry

        captured: dict = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with (
            mock.patch.object(procs.os, "name", "nt"),
            mock.patch.object(registry.subprocess, "run", side_effect=fake_run),
        ):
            registry._quiet(["echo", "ok"], "test")

        flags = captured["kwargs"].get("creationflags", 0)
        self.assertTrue(
            flags & WIN32_CREATE_NO_WINDOW,
            f"registry._quiet missing CREATE_NO_WINDOW: creationflags={hex(flags)}",
        )

    def test_harness_app_shell_focus_and_version_pass_create_no_window_stdlib_only(self):
        from harness_app import shell

        with mock.patch.object(shell.os, "name", "nt"):
            self.assertEqual(shell._hidden_window_kwargs(), {"creationflags": WIN32_CREATE_NO_WINDOW})
        with mock.patch.object(shell.os, "name", "posix"):
            self.assertEqual(shell._hidden_window_kwargs(), {})

        captured_focus: dict = {}

        def fake_focus_run(cmd, **kwargs):
            captured_focus["cmd"] = cmd
            captured_focus["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with (
            mock.patch.object(shell.os, "name", "nt"),
            mock.patch.object(shell, "find", return_value=Path("the-harness.exe")),
            mock.patch.object(shell.subprocess, "run", side_effect=fake_focus_run),
        ):
            self.assertTrue(shell.focus())
        self.assertTrue(captured_focus["kwargs"].get("creationflags", 0) & WIN32_CREATE_NO_WINDOW)

        captured_ver: dict = {}

        def fake_ver_run(cmd, **kwargs):
            captured_ver["cmd"] = cmd
            captured_ver["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0, "the-harness 0.88.0\n", "")

        shell._versions.clear()
        with (
            mock.patch.object(shell.os, "name", "nt"),
            mock.patch.object(shell.subprocess, "run", side_effect=fake_ver_run),
        ):
            self.assertEqual(shell._version(Path("fake-harness.exe")), "0.88.0")
        self.assertTrue(captured_ver["kwargs"].get("creationflags", 0) & WIN32_CREATE_NO_WINDOW)


class StaticSubprocessContractTests(unittest.TestCase):
    def test_ast_contract_catches_alias_direct_import_scope_bleed_and_decoy_helpers(self):
        cases = {
            "aliased_subprocess": (
                "import subprocess as sp\n"
                "def f():\n"
                "    sp.run(['echo', 'hi'])\n"
            ),
            "direct_from_import_run": (
                "from subprocess import run\n"
                "def f():\n"
                "    run(['echo', 'hi'])\n"
            ),
            "nested_scope_bleed": (
                "import subprocess\n"
                "def outer():\n"
                "    def inner():\n"
                "        flags = {'creationflags': subprocess.CREATE_NO_WINDOW}\n"
                "        return flags\n"
                "    flags = {}\n"
                "    subprocess.run(['echo'], **flags)\n"
            ),
            "non_returning_decoy_helper": (
                "import subprocess\n"
                "def decoy():\n"
                "    _ = subprocess.CREATE_NO_WINDOW\n"
                "    return {}\n"
                "def f():\n"
                "    subprocess.run(['echo'], **decoy())\n"
            ),
            "non_creationflags_subscript": (
                "import subprocess\n"
                "def f():\n"
                "    flags = {}\n"
                "    flags['env'] = 'CREATE_NO_WINDOW'\n"
                "    subprocess.run(['echo'], **flags)\n"
            ),
        }
        for label, src in cases.items():
            tree = ast.parse(src, filename=f"{label}.py")
            violations, _ = _scan_module_for_violations(tree, f"{label}.py", exempt={})
            self.assertEqual(len(violations), 1, f"AST contract missed {label}: {violations}")

    def test_all_python_background_subprocesses_suppress_windows_console(self):
        violations: list[str] = []
        seen_exempt: set[tuple[str, str]] = set()

        for root_dir in (ROOT / "src" / "harness", ROOT / "packages"):
            for py_path in sorted(root_dir.rglob("*.py")):
                if any(part in _IGNORED_PARTS for part in py_path.parts):
                    continue
                rel = py_path.relative_to(ROOT).as_posix()
                tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
                mod_violations, mod_exempt = _scan_module_for_violations(tree, rel)
                violations.extend(mod_violations)
                seen_exempt.update(mod_exempt)

        self.assertEqual(
            violations,
            [],
            "Background subprocess call sites missing CREATE_NO_WINDOW / hidden_window_kwargs:\n  "
            + "\n  ".join(violations),
        )
        stale = sorted(set(EXEMPT_SUBPROCESS_CALLS) - seen_exempt)
        self.assertEqual(
            stale,
            [],
            f"Stale entries in EXEMPT_SUBPROCESS_CALLS (remove them): {stale}",
        )

    def test_rust_tauri_shell_windows_commands_suppress_console(self):
        main_rs = ROOT / "packages" / "app" / "shell" / "src-tauri" / "src" / "main.rs"
        source = main_rs.read_text(encoding="utf-8")
        # fn harness() must set CREATE_NO_WINDOW (0x0800_0000) under #[cfg(windows)].
        harness_match = re.search(r"fn harness\([^\)]*\)\s*->\s*Command\s*\{(.*?)^\}", source, re.M | re.S)
        self.assertIsNotNone(harness_match, "Could not locate fn harness() in main.rs")
        assert harness_match is not None
        body = harness_match.group(1)
        self.assertIn("#[cfg(windows)]", body)
        self.assertIn("creation_flags(0x0800_0000)", body)

        # Audit all Command::new(...) sites across src-tauri/src/*.rs.
        allowed_sites = {
            # fn harness() sets creation_flags(0x0800_0000)
            "Command::new(python())",
            # open_log explicitly launches explorer/open/xdg-open for user-requested log viewing
            "Command::new(program)",
            # open_external_url macOS/Linux branches (Windows uses ShellExecuteW)
            'Command::new("open")',
            'Command::new("xdg-open")',
            # capture.rs builds this only for macOS: the system screenshot picker
            'Command::new("/usr/sbin/screencapture")',
        }
        unexpected: list[str] = []
        for rs_file in sorted((ROOT / "packages" / "app" / "shell" / "src-tauri" / "src").rglob("*.rs")):
            text = rs_file.read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), 1):
                if "Command::new(" in line:
                    if not any(tok in line for tok in allowed_sites):
                        unexpected.append(f"{rs_file.relative_to(ROOT).as_posix()}:{idx}: {line.strip()}")
        self.assertEqual(
            unexpected,
            [],
            "Unreviewed Rust Command::new(...) site(s) — ensure #[cfg(windows)] CREATE_NO_WINDOW or document:\n  "
            + "\n  ".join(unexpected),
        )


class InstallHiddenWindowPopenTests(unittest.TestCase):
    """Tests for `install_hidden_window_popen` and Windows kernel child-window suppression."""

    def test_posix_is_noop(self):
        original = subprocess.Popen.__init__
        with mock.patch.object(procs.os, "name", "posix"):
            self.assertFalse(procs.install_hidden_window_popen())
        self.assertIs(subprocess.Popen.__init__, original)

    def test_windows_defaults_and_preserves_explicit_console_flags(self):
        captured: list[int] = []

        def fake_init(
            self,
            args,
            bufsize=-1,
            executable=None,
            stdin=None,
            stdout=None,
            stderr=None,
            preexec_fn=None,
            close_fds=True,
            shell=False,
            cwd=None,
            env=None,
            universal_newlines=None,
            startupinfo=None,
            creationflags=0,
        ):
            captured.append(creationflags)

        create_new_console = 0x00000010
        detached_process = 0x00000008

        with (
            mock.patch.object(procs.os, "name", "nt"),
            mock.patch.object(subprocess.Popen, "__init__", fake_init),
        ):
            self.assertTrue(procs.install_hidden_window_popen())
            wrapped = subprocess.Popen.__init__
            # Idempotent: calling twice does not double-wrap.
            self.assertTrue(procs.install_hidden_window_popen())
            self.assertIs(subprocess.Popen.__init__, wrapped)

            # 1. Default omitted creationflags -> CREATE_NO_WINDOW
            subprocess.Popen(["git", "status"])
            # 2. Explicit 0 -> CREATE_NO_WINDOW
            subprocess.Popen(["git", "status"], creationflags=0)
            # 3. Non-console flag (CREATE_NEW_PROCESS_GROUP) -> OR'd with CREATE_NO_WINDOW
            subprocess.Popen(["git", "status"], creationflags=WIN32_CREATE_NEW_PROCESS_GROUP)
            # 4. Explicit CREATE_NEW_CONSOLE -> preserved untouched
            subprocess.Popen(["cmd.exe"], creationflags=create_new_console)
            # 5. Explicit DETACHED_PROCESS -> preserved untouched
            subprocess.Popen(["cmd.exe"], creationflags=detached_process)
            # 6. Positional creationflags (index 13 after self) -> updated without TypeError
            subprocess.Popen(
                ["git", "status"],
                -1, None, None, None, None, None, True, False, None, None, None, None,
                WIN32_CREATE_NEW_PROCESS_GROUP,
            )

        self.assertEqual(
            captured,
            [
                WIN32_CREATE_NO_WINDOW,
                WIN32_CREATE_NO_WINDOW,
                WIN32_CREATE_NEW_PROCESS_GROUP | WIN32_CREATE_NO_WINDOW,
                create_new_console,
                detached_process,
                WIN32_CREATE_NEW_PROCESS_GROUP | WIN32_CREATE_NO_WINDOW,
            ],
        )

    def test_kernel_serve_installs_hidden_window_popen_on_windows(self):
        import os
        import sys
        from harness.runtime.execution.kernel import Kernel

        if os.name != "nt":
            self.skipTest("live Windows kernel test")

        bootstrap = "harness.runtime.execution.kernel:PlainSession"
        holder: dict[str, Kernel] = {}

        def on_span(message: dict) -> None:
            if isinstance(message, dict) and message.get("op") == "note" and message.get("kind") == "program":
                k = holder.get("kernel")
                if k is not None and "id" in message:
                    k.answer(message["id"], {"value": "session"})

        kernel = Kernel(bootstrap, {}, python=sys.executable, start_timeout=30.0, on_span=on_span)
        holder["kernel"] = kernel
        try:
            reply = kernel.run(
                "import subprocess, sys\n"
                "installed = bool(getattr(subprocess.Popen.__init__, '_harness_hidden_window', False))\n"
                "done = subprocess.run(\n"
                "    [sys.executable, '-c', 'import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())'],\n"
                "    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,\n"
                ")\n"
                "print(f'installed={installed} rc={done.returncode} hwnd={done.stdout.strip()}')\n",
                timeout=30,
            )
            self.assertEqual(reply.get("status"), "ok", f"kernel run failed: {reply}")
            self.assertIn("installed=True rc=0 hwnd=0", reply.get("stdout", ""))
        finally:
            kernel.close()


if __name__ == "__main__":
    unittest.main()
