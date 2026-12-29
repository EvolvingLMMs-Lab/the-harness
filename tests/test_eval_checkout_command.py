"""The eval package registers every command its README and its doctor name."""
from __future__ import annotations

import importlib
import sys
import tomllib
from unittest import TestCase

import helpers

PACKAGE = helpers.ROOT / "packages" / "eval"
for package in ("eval", "local-models"):
    sys.path.insert(0, str(helpers.ROOT / "packages" / package))


class EvalCommandsTests(TestCase):
    def setUp(self):
        self.commands = tomllib.loads((PACKAGE / "package.toml").read_text(encoding="utf-8"))["provides"]["commands"]

    def test_checkout_is_a_command_of_the_package(self):
        # the-harness doctor EXPERIMENT answers a missing benchmark with "the-harness checkout NAME".
        self.assertEqual(self.commands.get("checkout"), "harness_eval.commands:checkout")

    def test_every_command_resolves_and_has_its_help_line(self):
        lines = tomllib.loads((PACKAGE / "commands.toml").read_text(encoding="utf-8"))
        self.assertEqual(sorted(lines), sorted(self.commands))
        for name, target in self.commands.items():
            module, _, function = target.partition(":")
            self.assertTrue(callable(getattr(importlib.import_module(module), function)), name)

    def test_checkout_names_the_benchmarks_when_it_knows_none_by_that_name(self):
        from harness.sdk import UsageError
        from harness_eval.commands import checkout

        with self.assertRaisesRegex(UsageError, "no benchmark called 'nope'; benchmarks: .*none"):
            checkout(["nope"])
