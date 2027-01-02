"""How The Harness starts Python (harness/interpreter.py): never through a directory link on Windows."""

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness import interpreter, paths
from harness.interpreter import python_launch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = str(ROOT / "src")

# Every use of sys.executable in the product that is not an argument of python_launch: (file,
# function), how many there are, and why none starts a process past python_launch. A use that
# is not here fails.
_NAMED = "names the interpreter; it is started through python_launch in "
_COMPARED = "compares interpreters"
ALLOWED = {
    ("src/harness/interpreter.py", "script_python"): (3, "the shared place itself"),
    ("src/harness/interpreter.py", "settle"): (1, "the shared place itself"),
    ("src/harness/core/user_env.py", "_probe_posix_login_env"): (1, "POSIX only: the login shell"),
    ("src/harness/host/login.py", "command"): (1, "the login item's own command: the system starts it, and it has to "
                                                  "outlive a replaced patch version of Python"),
    ("src/harness/host/tasks.py", "TaskHost.start.begin"): (1, _COMPARED),
    ("src/harness/host/tasks.py", "TaskHost.build_conversation.prepare_env"): (1, _COMPARED),
    ("src/harness/host/tasks.py", "PoolPlace.begin"): (1, _COMPARED),
    ("src/harness/host/tasks.py", "TaskServer.workspace"): (1, _COMPARED),
    ("src/harness/host/__init__.py", "_spawn"): (1, _NAMED + "the same function"),
    ("src/harness/host/workspaces.py", "NoWorkspace.python"): (1, _NAMED + "Kernel"),
    ("src/harness/packages/environments.py", "_interpreter"): (1, _NAMED + "_install"),
    ("src/harness/runtime/execution/kernel.py", "kernel_python"): (1, _NAMED + "Kernel"),
    ("src/harness/runtime/execution/kernel.py", "Kernel.__init__"): (1, _NAMED + "the same function"),
    ("src/harness/runtime/safety/isolation.py", "package_dirs"): (1, _COMPARED),
    ("src/harness/runtime/safety/isolation.py", "same_interpreter"): (2, _COMPARED),
    ("src/harness/services/connectors.py", "configured_servers"): (1, _NAMED + "StdioServer"),
    ("src/harness/space/environment.py", "SpaceEnvironment.for_worker"): (1, _NAMED + "the same function"),
    ("src/harness/tui/__init__.py", "load"): (1, "the text of an error"),
    ("src/harness/update.py", "main"): (1, _NAMED + "the same function"),
    ("packages/agent/harness_agent/places/places.py", "SpacePlace._serve"): (1, _NAMED + "the same function"),
    ("packages/app/harness_app/preview.py", "PreviewManager.start_service"): (4, _NAMED + "ManagedPreviewService"),
    ("packages/computer/harness_computer/desktop/display.py", "Display.start"): (1, "Linux only"),
    ("packages/computer/harness_computer/desktop/macos.py", "responsible"): (1, "macOS only, and starts nothing"),
    ("packages/computer/harness_computer/workspaces.py", "environment_python"): (1, _NAMED + "WorkerPool and Chromes"),
    ("packages/eval/harness_eval/bench.py", "Bench.worker_process"): (1, _NAMED + "suite.start_worker"),
    ("packages/external-agents/harness_external_agents/agents.py", "ClaudeCode.hook"): (1, "not on Windows"),
    ("packages/external-agents/harness_external_agents/bt_hook.py", "build_hook_command"): (1, "not on Windows"),
    ("packages/external-agents/harness_external_agents/terminal.py", "PosixTerminal.__init__"): (1, "POSIX only"),
    ("packages/local-models/harness_local_models/deploy.py", "Deploy.variables"): (1, _NAMED + "supervisor._spawn"),
    ("packages/local-models/harness_local_models/provision.py", "python"): (1, _NAMED + "supervisor._spawn"),
    ("packages/local-models/harness_local_models/tools.py", "download"): (3, _NAMED + "the same function"),
    ("packages/workspace/harness_workspace/host.py", "environment_python"): (1, _NAMED + "Kernel and for_worker"),
    ("packages/workspace/harness_workspace/host.py", "NativePool._launch"): (1, _NAMED + "Kernel and for_worker"),
}


def _uses(tree: ast.Module):
    """(line, enclosing function, whether it is an argument of python_launch) of each use of
    sys.executable, however sys is called there."""
    names = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
             for alias in node.names if alias.name == "sys"}
    found = []

    def visit(node, stack, launched):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # A default is evaluated outside the function but belongs to it all the same.
            stack = (*stack, node.name)
        if isinstance(node, ast.Call):
            called = node.func
            launched = launched or getattr(called, "id", getattr(called, "attr", None)) == "python_launch"
        if (isinstance(node, ast.Attribute) and node.attr == "executable" and isinstance(node.value, ast.Name)
                and node.value.id in names) or (isinstance(node, ast.ImportFrom) and node.module == "sys"
                                                and any(alias.name == "executable" for alias in node.names)):
            found.append((node.lineno, ".".join(stack) or "<module>", launched))
        for child in ast.iter_child_nodes(node):
            visit(child, stack, launched)

    visit(tree, (), False)
    return found


def _product_files():
    for base in (ROOT / "src", ROOT / "packages"):
        for path in sorted(base.rglob("*.py")):
            relative = path.relative_to(ROOT)
            if not {"tests", "node_modules", "__pycache__", ".deps", "target", "build", "dist"} & set(relative.parts):
                yield relative.as_posix(), path


class EveryStartTests(unittest.TestCase):
    def test_the_product_starts_python_only_through_python_launch(self):
        found = {}
        for name, path in _product_files():
            text = path.read_text(encoding="utf-8")
            if "executable" not in text:
                continue
            for line, function, launched in _uses(ast.parse(text)):
                if not launched:
                    found.setdefault((name, function), []).append(line)
        wrong = [f"{name}:{lines} ({function})" for (name, function), lines in found.items()
                 if len(lines) != ALLOWED.get((name, function), (0,))[0]]
        self.assertEqual(wrong, [], "give the command to harness.interpreter.python_launch (harness.sdk.python_launch "
                                    "in a package), or say in ALLOWED why it starts nothing past it")
        self.assertEqual(set(ALLOWED) - set(found), set(), "no longer there")

    def test_a_new_direct_start_is_seen(self):
        for code in ("import subprocess, sys\ndef f():\n    subprocess.run([sys.executable, '-c', 'pass'])\n",
                     "import sys as s\ndef f():\n    command = [s.executable]\n",
                     "def f():\n    from sys import executable\n"):
            self.assertEqual([(function, launched) for _, function, launched in _uses(ast.parse(code))], [("f", False)])
        code = "import sys\ndef f():\n    command, env = python_launch([sys.executable, '-c', 'pass'])\n"
        self.assertEqual(_uses(ast.parse(code)), [(3, "f", True)])

    def test_a_module_started_with_pythons_home_takes_it_out_first(self):
        """python_launch gives PYTHONHOME to `-m harness...` and `-m benches...`: importing the
        harness removes it, so each of these modules does that before anything else can start
        a process."""
        modules = set()
        for _, path in _product_files():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "python_launch" \
                        and isinstance(node.args[0], ast.List):
                    words = [item.value if isinstance(item, ast.Constant) else None for item in node.args[0].elts]
                    modules |= {words[i + 1] for i, word in enumerate(words[:-1]) if word == "-m" and words[i + 1]}
        ours = sorted(name for name in modules if interpreter._imports_the_harness(["-m", name])
                      and name.partition(".")[0] != "harness")
        self.assertIn("harness_feishu.gateway", ours)
        for name in ours:
            files = list((ROOT / "packages").glob(f"*/{name.replace('.', '/')}.py"))
            self.assertEqual(len(files), 1, name)
            imports = [node for node in ast.parse(files[0].read_text(encoding="utf-8")).body
                       if isinstance(node, (ast.Import, ast.ImportFrom))]
            names = [alias.name for node in imports if isinstance(node, ast.Import) for alias in node.names]
            names += [node.module or "" for node in imports if isinstance(node, ast.ImportFrom)]
            self.assertTrue(any(item.partition(".")[0] == "harness" for item in names), f"{files[0]}: import harness")


class ElsewhereTests(unittest.TestCase):
    def test_other_systems_get_the_command_as_it_is(self):
        command, env = [sys.executable, "-m", "harness"], {"A": "1"}
        for platform in ("linux", "darwin"):
            with mock.patch.object(sys, "platform", platform):
                self.assertIs(python_launch(command, env)[0], command)
                self.assertIs(python_launch(command, env)[1], env)
                self.assertEqual(python_launch(command), (command, None))
                self.assertEqual(interpreter.script_python(), sys.executable)
                before = list(sys.path)
                interpreter.settle()
                self.assertEqual(sys.path, before)


@unittest.skipUnless(os.name == "nt", "directory links of Windows")
class ThroughALinkTests(unittest.TestCase):
    """An environment made as uv makes them: its `home`, and so its launcher, is a junction."""

    def setUp(self):
        import _winapi

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(interpreter.real_path(folder.name))
        self.real = interpreter.real_path(sys.base_prefix)
        self.link = self.folder / "cpython-link"
        _winapi.CreateJunction(self.real, str(self.link))
        self.addCleanup(os.rmdir, self.link)
        self.env = self.folder / "env"
        (self.env / "Scripts").mkdir(parents=True)
        (self.env / "Lib/site-packages").mkdir(parents=True)
        (self.env / "Lib/site-packages/only_here.py").write_text("VALUE = 7\n", encoding="utf-8")
        # Never run (the launcher that would go through the link), only named.
        self.python = self.env / "Scripts/python.exe"
        self.python.write_bytes(b"")
        self.home(self.link)

    def home(self, folder):
        (self.env / "pyvenv.cfg").write_text(f"home = {folder}\nimplementation = CPython\n", encoding="utf-8")

    def ask(self, *arguments):
        environment = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONHOME"}
        command, env = python_launch([str(self.python), *arguments], {**environment, "PYTHONPATH": SOURCE})
        done = subprocess.run(command, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=self.folder)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def test_the_same_environment_starts_from_the_real_folder(self):
        code = ("import json, os, sys, only_here; print(json.dumps([sys.prefix, sys.executable, sys.base_prefix, "
                "os.__file__, only_here.VALUE, sorted(k for k in os.environ if 'PYVENV' in k or 'PYTHONHOME' in k)]))")
        prefix, executable, base, library, value, left = json.loads(self.ask("-c", code))
        self.assertEqual((prefix, executable, value), (str(self.env), str(self.python), 7))
        self.assertEqual((base, Path(library).parent.parent), (self.real, Path(self.real)))
        self.assertEqual(left, [], "a process it starts would take them for its own")

    def test_a_module_of_the_harness_has_no_link_on_its_path_at_all(self):
        (self.folder / "harness_probe.py").write_text(
            "import harness, json, os, sys\nimport only_here\n"
            "print(json.dumps([sys.path, sys._home, sys._base_executable, "
            "sorted(k for k in os.environ if 'PYVENV' in k or 'PYTHONHOME' in k)]))\n", encoding="utf-8")
        path, home, base, left = json.loads(self.ask("-m", "harness_probe"))
        self.assertEqual([entry for entry in path if entry.lower().startswith(str(self.link).lower())], [])
        self.assertIn(self.real, path)
        self.assertNotIn(str(self.python.parent), path)
        self.assertEqual((home, Path(base).parent, left), (self.real, Path(self.real), []))

    def test_only_what_the_start_adds(self):
        command, added = python_launch([str(self.python), "-u", "-m", "harness.host.server"], {})
        self.assertEqual(command, [os.path.join(self.real, "python.exe"), "-u", "-m", "harness.host.server"])
        self.assertEqual(added["__PYVENV_LAUNCHER__"], str(self.python))
        self.assertEqual(added["PYTHONHOME"], self.real)
        for arguments in (["-m", "pip"], ["-c", "pass"], ["-I", "-m", "harness"], ["script.py", "-m", "harness"]):
            self.assertNotIn("PYTHONHOME", python_launch([str(self.python), *arguments], {})[1], arguments)

    def test_an_environment_without_a_link_starts_as_it_did(self):
        self.home(self.real)
        command, env = [str(self.python), "-c", "pass"], {"A": "1"}
        self.assertEqual(python_launch(command, env), (command, env))
        self.assertFalse(interpreter.reached_by_link(self.python))

    def test_a_base_interpreter_and_an_environment_behind_a_link(self):
        import _winapi

        self.assertEqual(python_launch([str(self.link / "python.exe"), "x.py"], {}),
                         ([os.path.join(self.real, "python.exe"), "x.py"], {}))
        other = self.folder / "env-link"
        _winapi.CreateJunction(str(self.env), str(other))
        self.addCleanup(os.rmdir, other)
        self.home(self.real)
        self.assertEqual(python_launch([str(other / "Scripts/python.exe")], {})[1],
                         {"__PYVENV_LAUNCHER__": str(self.python)})

    def test_what_is_not_python_or_is_gone_is_left_alone(self):
        for command in ([], ["python", "-c", "pass"], [str(self.link / "vcruntime140.dll")],
                        [str(self.env / "Scripts/tool.exe")]):
            self.assertEqual(python_launch(command, {}), (command, {}))
        self.home(self.folder / "removed")
        self.assertEqual(python_launch([str(self.python)], {}), ([str(self.python)], {}))

    def test_a_process_started_through_a_link_goes_on_without_it(self):
        link = str(self.link)
        with mock.patch.multiple(sys, base_prefix=link, base_exec_prefix=link, prefix=str(self.env),
                                 _base_executable=link + r"\python.exe", _home=link, create=True), \
                mock.patch.object(sys, "path", ["", link + r"\Lib", link, str(self.env)]):
            interpreter.settle()
            self.assertEqual(sys.path, ["", self.real + r"\Lib", self.real, str(self.env)])
            self.assertEqual((sys.base_prefix, sys._home, sys._base_executable, sys.prefix),
                             (self.real, self.real, self.real + r"\python.exe", str(self.env)))

    def test_a_python_home_of_the_users_own_stays(self):
        with mock.patch.dict(os.environ, {"PYTHONHOME": self.real}):
            interpreter.settle()
            self.assertEqual(os.environ["PYTHONHOME"], self.real)
            self.assertNotIn("HARNESS_PYTHONHOME", python_launch([str(self.python), "-m", "harness"], {})[1])

    def test_a_package_stands_in_without_a_link(self):
        package = self.folder / "site" / "stood"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("from . import part\n", encoding="utf-8")
        (package / "part.py").write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.folder / "home")}):
            root = paths._stand_in(package)
            self.assertEqual(paths._stand_in(package), root)
        self.assertEqual(os.listdir(root), ["stood"])
        done = subprocess.run([sys.executable, "-c", "import stood, stood.part; print(stood.__file__); "
                               "print(stood.part.__file__); print(stood.__stand_in__)"], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": root}, timeout=60)
        self.assertEqual(done.stdout.splitlines(), [str(package / "__init__.py"), str(package / "part.py"), root],
                         done.stderr)

    def test_script_python_prefers_console_interpreter_over_pythonw(self):
        python_exe = self.folder / "python.exe"
        pythonw_exe = self.folder / "pythonw.exe"
        python_exe.write_bytes(b"")
        pythonw_exe.write_bytes(b"")
        with mock.patch.object(sys, "executable", str(pythonw_exe)):
            self.assertEqual(interpreter.script_python(), str(python_exe))
        python_exe.unlink()
        with mock.patch.object(sys, "executable", str(pythonw_exe)):
            self.assertEqual(interpreter.script_python(), str(pythonw_exe))

    def test_utf8_console_preserves_stdout_when_launched_via_script_python(self):
        pythonw_exe = Path(self.real) / "pythonw.exe"
        if not pythonw_exe.is_file():
            self.skipTest("no sibling pythonw.exe in base interpreter folder")
        utf8_console = ROOT / "packages" / "workspace" / "harness_workspace" / "utf8_console.py"
        with mock.patch.object(sys, "executable", str(pythonw_exe)):
            chosen = interpreter.script_python()
        done = subprocess.run(
            [chosen, "-I", "-S", str(utf8_console), "cmd.exe", "/c", "echo ok"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "ok")

    def test_an_environment_uv_makes_for_the_harness_has_no_link(self):
        from harness.packages import environments

        environment = environments.resolve("probe", {"python": "3.12", "requirements": []})
        asked = []

        def uv(command, **options):
            """uv: a version up to the minor is written as the link, a whole one as the real folder."""
            if command[0] != "uv":
                return real_run(command, **options)
            version, directory = command[-2], Path(command[-1])
            asked.append(version)
            (directory / "Scripts").mkdir(parents=True)
            (directory / "Scripts/python.exe").write_bytes(b"")
            home = self.link if version.count(".") == 1 else self.real
            (directory / "pyvenv.cfg").write_text(f"home = {home}\n", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0)

        real_run = subprocess.run
        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.folder / "home")}), \
                mock.patch.object(environments.user_env, "which", return_value="uv"), \
                mock.patch.object(environments.subprocess, "run", side_effect=uv):
            environments.install(environment, log=lambda line: None)
            self.assertFalse(interpreter.reached_by_link(environment.python))
        self.assertEqual(asked, ["3.12", ".".join(map(str, sys.version_info[:3]))])


if __name__ == "__main__":
    unittest.main()
