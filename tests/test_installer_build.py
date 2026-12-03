"""The installers' build (tools/installers/build.py): the bytecode compiled at build time, so that
an installed app writes nothing into its own folder."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import helpers


def tool(name):
    spec = importlib.util.spec_from_file_location(f"installers_{name}", helpers.ROOT / "tools" / "installers" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Build(unittest.TestCase):
    def setUp(self):
        self.build = tool("build")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, relative: str, data: bytes) -> Path:
        path = self.folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class PrecompileTests(Build):
    def version(self):
        return "python" + ".".join(self.build.PYTHON.split(".")[:2])

    def test_the_library_is_pythons_own_on_each_system(self):
        with mock.patch.object(self.build, "RUNTIME", self.folder):
            self.assertEqual(self.build.library("x86_64-pc-windows-msvc"), self.folder / "python" / "Lib")
            for triple in ("aarch64-apple-darwin", "x86_64-unknown-linux-gnu"):
                self.assertEqual(self.build.library(triple), self.folder / "python" / "lib" / self.version())

    def test_the_runtime_is_compiled_last_once_everything_is_in_it(self):
        archive = self.folder / "python.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            source = self.write("source/python/bin/python3", b"#!/bin/sh\n")
            tar.add(source, arcname="python/bin/python3")
        runtime = self.folder / "runtime"
        runtime.mkdir()
        steps = []
        pins = subprocess.CompletedProcess([], 0, "textual==1.0\n", "")
        with contextlib.ExitStack() as stack:
            for name, value in {"RUNTIME": runtime, "download": lambda triple: archive, "wheel": lambda: "harness.whl",
                                "run": lambda command, **_: steps.append(("run", *map(str, command[1:4]))),
                                "command": lambda *a: steps.append("command"),
                                "precompile": lambda *a: steps.append(("precompile", *a))}.items():
                stack.enter_context(mock.patch.object(self.build, name, value))
            stack.enter_context(mock.patch.object(self.build.subprocess, "run", lambda *a, **k: pins))
            self.build.stage("aarch64-apple-darwin", [])
        self.assertEqual(steps[-1], ("precompile", runtime / "python" / "bin" / "python3",
                                     runtime / "python" / "lib" / self.version()))
        self.assertIn("command", steps)
        self.assertEqual(len([step for step in steps if step[:3] == ("run", "-m", "pip")]), 2)

    def test_an_installed_runtime_writes_no_bytecode_into_its_own_folder(self):
        lib = self.folder / "python" / "lib"
        self.write("python/lib/probe_module.py", b"VALUE = 1\n")
        self.write("python/lib/probe_package/__init__.py", b"from . import inner\n")
        self.write("python/lib/probe_package/inner.py", b"VALUE = 2\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.build.precompile(Path(sys.executable), lib)
        compiled = sorted(lib.rglob("*.pyc"))
        self.assertEqual(len(compiled), 3)
        for pyc in compiled:
            # flags 0b11: validated by the source's hash (checked), not by its modification time
            self.assertEqual(int.from_bytes(pyc.read_bytes()[4:8], "little"), 0b11, pyc.name)

        # the source's time changes, as copying may change it: the bytecode still holds
        for source in lib.rglob("*.py"):
            os.utime(source, (1, 1))
        before = {path: path.stat().st_mtime_ns for path in self.folder.rglob("*")}
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        subprocess.run([sys.executable, "-c", "import probe_module, probe_package; assert probe_package.inner.VALUE == 2"],
                       cwd=lib, env=environment, check=True)
        after = {path: path.stat().st_mtime_ns for path in self.folder.rglob("*")}
        self.assertEqual(after, before, "the import wrote into the runtime's folder")


if __name__ == "__main__":
    unittest.main()
