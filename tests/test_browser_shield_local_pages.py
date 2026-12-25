"""BrowserShield opens web pages only; with a local resolver it also opens the pages the resolver authorizes."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/browser", "packages/computer"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from benches.browser.runtime import BrowserShield
from harness_computer.shield import DesktopShieldProfile


class BrowserShieldLocalPageTests(unittest.TestCase):
    def test_http_only_without_a_resolver_and_authorized_pages_with_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            good = root / "index.html"
            good.write_text("<p>page</p>", encoding="utf-8")

            def resolve(url: str) -> Path:
                if url not in (good.as_uri(), str(good), "index.html"):
                    raise ValueError("outside the authorized roots")
                return good

            profile = DesktopShieldProfile(screen=(1280, 800))
            plain = BrowserShield(profile)
            guarded = BrowserShield(profile, local_resolver=resolve)
            web = {"type": "navigate", "url": "https://example.org/"}
            self.assertEqual(plain.check(web).command, web)
            self.assertEqual(guarded.check(web).command, web)
            self.assertFalse(plain.check({"type": "navigate", "url": good.as_uri()}).command)
            for alias in (good.as_uri(), str(good), "index.html"):
                with self.subTest(alias=alias):
                    self.assertEqual(guarded.check({"type": "navigate", "url": alias}).command,
                                     {"type": "navigate", "url": good.as_uri()})
            for refused in ("file:///etc/passwd", "../index.html", "javascript:alert(1)", ""):
                with self.subTest(refused=refused):
                    self.assertFalse(guarded.check({"type": "navigate", "url": refused}).command)
            self.assertFalse(guarded.check({"type": "navigate", "url": good.as_uri(), "extra": 1}).command)


if __name__ == "__main__":
    unittest.main()
