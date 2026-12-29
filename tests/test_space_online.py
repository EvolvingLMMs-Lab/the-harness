"""Whether an account on a platform is online (harness.space.online): told the same way by all the packages that are such accounts."""

from __future__ import annotations

import ast
import tomllib
import unittest
from pathlib import Path

from harness.sdk import space_online

PACKAGES = Path(__file__).resolve().parents[1] / "packages"


class Space:
    def __init__(self):
        self.told = []

    def emit(self, type, data, *, things, source):
        self.told.append((type, data, things, source))


class OnlineTests(unittest.TestCase):
    def setUp(self):
        self.space, self.account = Space(), {}
        self.online = space_online.Online(self.space, "x.online", lambda: self.account)

    def told(self):
        """What was told since this was asked last."""
        found, self.space.told = self.space.told, []
        self.assertTrue(all((type, things, source) == ("x.online", ["account"], "outside") for type, _, things, source in found))
        return [data for _, data, *_ in found]

    def test_it_is_told_when_it_is_another(self):
        self.online.is_now(False)  # it never was
        self.assertEqual((bool(self.online), self.told(), self.online.shown()), (False, [], {"online": False}))
        self.online.is_now(False, "no route")
        self.online.is_now(False, "no route")
        self.assertEqual(self.told(), [{"online": False, "reason": "no route"}])
        self.account = {"user": "7"}
        self.online.is_now(True)
        self.online.is_now(True)
        self.assertEqual((bool(self.online), self.told(), self.online.reason), (True, [{"online": True, "user": "7"}], None))
        self.online.is_now(False)
        self.online.is_now(False)
        self.assertEqual(self.told(), [{"online": False, "user": "7"}])

    def test_an_account_that_is_not_let_in_stays_so_until_it_is(self):
        self.online.is_now(False, "401", refused=True)
        self.assertEqual((self.told(), self.online.refused), ([{"online": False, "login": False, "reason": "401"}], True))
        self.online.is_now(False)  # the space closes: that is no news of the login
        self.assertEqual((self.told(), self.online.shown()), ([], {"online": False, "login": False, "reason": "401"}))
        self.online.is_now(True)
        self.assertEqual((self.told(), self.online.refused, self.online.shown()), ([{"online": True}], False, {"online": True}))


class PackageTests(unittest.TestCase):
    def test_every_account_is_told_of_this_way_and_none_by_itself(self):
        accounts = {}
        for file in PACKAGES.glob("*/spaces/*.toml"):
            login = (tomllib.loads(file.read_text(encoding="utf-8")).get("channel") or {}).get("login") or {}
            if "online" in login:
                accounts[file.parents[1].name] = login["online"]
        self.assertGreaterEqual(set(accounts), {"discord", "telegram", "feishu", "slack", "matrix", "dingtalk", "github", "email"})
        for package in accounts:
            made = 0
            for file in (PACKAGES / package).glob("harness_*/**/*.py"):
                for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                        made += node.func.attr == "Online"
                        told = node.args[0].value if node.func.attr == "emit" and node.args and isinstance(node.args[0], ast.Constant) else ""
                        self.assertFalse(str(told).endswith(".online"), f"{file.name}:{node.lineno}")
                    if isinstance(node, ast.Dict):
                        self.assertNotIn("login", [key.value for key in node.keys if isinstance(key, ast.Constant)], f"{file.name}:{node.lineno}")
            self.assertEqual(made, 1, package)


if __name__ == "__main__":
    unittest.main()
