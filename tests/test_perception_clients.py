"""The clients of packages/perception in an interpreter without NumPy: the kernel of a
project task has none, and builds VisionModel for its verifier."""

import importlib
from pathlib import Path
import sys
import unittest
from unittest import mock

import helpers  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "packages" / "perception")]


class ClientsWithoutNumPyTests(unittest.TestCase):
    def test_the_vision_model_is_built_and_asked_without_numpy(self):
        from harness.sdk import control

        asked = []

        def think(role, question, **more):
            asked.append((role, question, more["images"]))
            return mock.Mock(text="yes")

        loaded = {name: module for name, module in sys.modules.items() if name.startswith("harness_perception")}

        def restore():
            for name in [name for name in sys.modules if name.startswith("harness_perception")]:
                del sys.modules[name]
            sys.modules.update(loaded)

        self.addCleanup(restore)
        for name in loaded:
            del sys.modules[name]
        # None in sys.modules makes `import numpy` raise ImportError, as where it is not installed.
        with mock.patch.dict(sys.modules, {"numpy": None}), \
                mock.patch.object(control, "host_thoughts", True), mock.patch.object(control, "think", think):
            from harness_perception import host
            module, _, name = host.vision_model.partition(":")
            model = getattr(importlib.import_module(module), name)({"model": "any"}, role="verifier")
            self.assertEqual(model.ask(["data:image/png;base64,AAAA"], "Is it done?"), "yes")
            self.assertEqual(asked, [("verifier", "Is it done?", ["data:image/png;base64,AAAA"])])
            # What needs NumPy says so when it is used, not when the module is imported.
            with self.assertRaises(ImportError):
                model.point([[0, 0, 0]], "the button")


if __name__ == "__main__":
    unittest.main()
