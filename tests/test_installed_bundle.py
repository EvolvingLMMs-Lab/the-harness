"""The packages the installers bring, installed as the desktop shell installs them: each in a
folder of its own, outside a checkout. A checkout finds every package beside the others, so
only this layout shows a package that is missing from the bundle or looked up by its place."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer_build", ROOT / "tools" / "installers" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

PROBE = """
import json
from harness import extensions
hosts = {package.name: module for package, module in extensions.hosts()}
from harness_agent.memory.state import Identity
assets = [hosts["app"].api[name](None, {})[0] for name in ("iris_projection_runtime.mjs", "embodiment_runtime.mjs")]
portrait = Identity("probe")._ensure_avatar_iris()
print(json.dumps({"hosts": sorted(hosts), "problems": extensions.host_problems(),
                  "assets": [len(a) for a in assets], "portrait": sorted(portrait)}))
"""


class InstalledBundleTests(unittest.TestCase):
    def test_bundle_brings_what_its_packages_depend_on(self):
        import tomllib

        for name in build.PACKAGES:
            with open(ROOT / "packages" / name / "package.toml", "rb") as handle:
                depends = tomllib.load(handle)["package"].get("depends", {})
            for other in depends:
                self.assertIn(other, build.PACKAGES, f"{name} depends on {other}")
                self.assertLess(build.PACKAGES.index(other), build.PACKAGES.index(name))

    def test_installed_packages_start_outside_a_checkout(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            folder = Path(folder)
            skip = shutil.ignore_patterns("tests", "__pycache__", "shell")
            shutil.copytree(ROOT / "src" / "harness", folder / "lib" / "harness", ignore=skip)
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith("HARNESS_") and key != "PYTHONPATH"}
            env.update(PYTHONPATH=str(folder / "lib"), PYTHONUTF8="1", HARNESS_DATA=str(folder / "data"),
                       HARNESS_HOME=str(folder / "home"), HARNESS_REGISTRY=(folder / "none").as_uri())

            def run(*words):
                done = subprocess.run([sys.executable, *words], env=env, cwd=folder, capture_output=True,
                                      text=True, encoding="utf-8", timeout=120)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return done.stdout

            for name in ("avatar", "documents", "agent", "app"):
                shutil.copytree(ROOT / "packages" / name, folder / "bundle" / name, ignore=skip)
                run("-m", "harness", "install", str(folder / "bundle" / name), "--yes")
            shutil.rmtree(folder / "bundle")
            found = json.loads(run("-c", PROBE).strip().splitlines()[-1])
        self.assertEqual(found["hosts"], ["agent", "app"], found)
        self.assertEqual(found["problems"], {})
        self.assertTrue(all(found["assets"]), found)
        self.assertTrue(found["portrait"], found)


if __name__ == "__main__":
    unittest.main()
