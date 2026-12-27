"""How a new agent is made: the choices of the wizard and the draft of the text that says who it is (`presets.py`), avatars, uploads and
`GET/POST /api/agent/avatar`, and `harness agent new`."""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zlib


def _make_tiny_png(rgb=(120, 200, 255)) -> bytes:
    """Create a valid 2x2 RGB PNG purely with stdlib zlib/struct."""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * 2
    idat = zlib.compress(row * 2)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


class BotCreatorSsotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_HOME"] = self._tmp.name

    def tearDown(self):
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        self._tmp.cleanup()

    def test_presets_catalog_defaults_custom_hex_and_synthesis(self):
        from harness_agent.identity import presets

        cat = presets.catalog_payload()
        self.assertEqual(cat["defaults"]["disposition"], "active")
        self.assertEqual(cat["defaults"]["base_style"], "default")
        self.assertEqual(cat["defaults"]["characteristics"]["emoji"], "less")
        self.assertEqual(len(cat["avatars"]), 8)
        self.assertEqual([one["id"] for one in cat["dispositions"]], ["active", "quiet", "observant", "reserved"])
        self.assertEqual({lang: set(lines) for lang, lines in presets._DISPOSITION_LINES.items()}, dict.fromkeys(("zh", "en"), {one["id"] for one in cat["dispositions"]}))

        # Custom hex colors accepted alongside the 8 named presets
        self.assertEqual(presets.normalize_avatar_preset("#FF6B9D"), "#ff6b9d")
        self.assertEqual(presets.normalize_avatar_preset("ghost-#12ab34"), "#12ab34")
        self.assertEqual(presets.normalize_avatar_preset("ghost-lavender"), "ghost-lavender")
        self.assertIsNone(presets.normalize_avatar_preset("not-a-color"))

        # Bilingual synthesis emits pure personality/disposition traits ONLY (zero procedural scripts or tool names)
        soul_zh = presets.synthesize(
            {
                "disposition": "active",
                "base_style": "friendly",
                "characteristics": {"warmth": "more", "length": "less", "pushback": "more", "emoji": "less"},
                "traits": ["calm", "rigorous", "witty", "direct", "curious", "sarcastic"],
            },
            name="Nova",
            lang="zh",
        )
        self.assertIn("Nova", soul_zh)
        self.assertIn("主动、外向、好奇", soul_zh)
        self.assertIn("不要一味迎合", soul_zh)
        for forbidden in ("初次见面", "编号问卷", "USER.md", "end_turn_silent", "接入项目目录"):
            self.assertNotIn(forbidden, soul_zh)
        # 6th trait (`sarcastic`) is capped out at MAX_TRAIT_TAGS=5
        self.assertNotIn("俏皮反讽", soul_zh)

        soul_quiet_en = presets.synthesize({"disposition": "quiet", "base_style": "candid"}, name="Flint", lang="en")
        self.assertIn("Reserved, quiet, and measured", soul_quiet_en)
        self.assertIn("direct and straightforward", soul_quiet_en)
        for forbidden in ("end_turn_silent", "USER.md", "questionnaire", "icebreaker"):
            self.assertNotIn(forbidden, soul_quiet_en)

    def test_avatar_presets_custom_hex_png_upload_clone_and_card_v3(self):
        from harness_agent import host
        from harness_agent.identity import cards, presets
        from harness_agent.memory import state

        # Bot 1 with custom hex color
        b1 = state.create("nova", display="Nova", avatar_preset="#ff6b9d")
        self.assertEqual(b1.avatar_preset, "#ff6b9d")
        self.assertFalse(b1.avatar_info()["has_avatar"])

        # Catalog suggests next unused preset color
        cat = presets.catalog_payload()
        self.assertEqual(cat["suggested_avatar"], "ghost-cyan")

        # Upload real PNG avatar via host.avatar POST
        png = _make_tiny_png()
        b64 = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        res = host.avatar(SimpleNamespace(), {"identity": "nova", "avatar_png_b64": b64})
        self.assertTrue(res["has_avatar"])
        self.assertEqual(res["picture"], hashlib.sha256(png).hexdigest())

        # GET /api/agent/avatar serves exact PNG bytes
        captured = {}
        serve_fn = host.avatar(SimpleNamespace(), {"identity": "nova"})
        self.assertTrue(callable(serve_fn))
        serve_fn(SimpleNamespace(_send=lambda st, data, mime, hdrs: captured.update(status=st, data=data, mime=mime)))
        self.assertEqual(captured["mime"], "image/png")
        self.assertEqual(captured["data"], png)

        # Uploaded avatar.png works cleanly with Character Card V3 PNG export!
        card_out = Path(self._tmp.name) / "nova.card.png"
        cards.write(card_out, name="Nova", soul_text="Friendly partner.", avatar=b1.directory / "avatar.png")
        parsed = cards.read(card_out)
        self.assertEqual(parsed["name"], "Nova")
        self.assertIsNotNone(parsed["avatar"])

        # A new agent takes an avatar with it
        b2 = state.create("nova-2", avatar_bytes=png, avatar_source="uploaded")
        self.assertTrue(b2.avatar_info()["has_avatar"])

        # Switching to preset clears custom PNG
        res2 = host.avatar(SimpleNamespace(), {"identity": "nova", "avatar_preset": "#00cc88"})
        self.assertEqual(res2["avatar_preset"], "#00cc88")
        self.assertFalse(res2["has_avatar"])

        # Reject invalid non-PNG bytes
        with self.assertRaises(Exception):
            state.create("bad", avatar_bytes=b"not a png at all")

    def test_cli_agent_new_consumes_presets_owner_nickname_and_custom_avatar(self):
        from harness_agent import cli
        from harness_agent.identity import presets
        from harness_agent.memory import state

        png_path = Path(self._tmp.name) / "custom.png"
        png_path.write_bytes(_make_tiny_png())

        with mock.patch("builtins.print"):
            self.assertEqual(cli.main(["new", "cli-nova", "--name", "Nova", "--style", "friendly", "--owner-name", "Alex", "--avatar", "#aa55ff", "--json"]), 0)
            self.assertEqual(cli.main(["new", "cli-img", "--name", "ImgBot", "--text", "Dry.", "--avatar", str(png_path)]), 0)
            self.assertEqual(cli.main(["new", "cli-plain"]), 0)
        nova, image, plain = (state.Identity(id, create=False) for id in ("cli-nova", "cli-img", "cli-plain"))
        self.assertEqual(nova.avatar_preset, "#aa55ff")
        self.assertTrue(nova.beginning().startswith("You are Nova."))
        self.assertIn("natural conversational tone", nova.beginning())
        self.assertIn("called Alex.", nova.beginning())
        self.assertEqual(presets.read_owner_profile()["owner_name"], "Alex")
        self.assertEqual((image.beginning(), image.avatar_info()["has_avatar"]), ("Dry.", True))
        self.assertIsNone(plain.beginning())


if __name__ == "__main__":
    unittest.main()
