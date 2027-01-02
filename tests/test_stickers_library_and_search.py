from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness_app import host as app_host
from harness_app import stickers


# Minimal valid 1x1 PNG bytes
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
GIF_1X1 = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"


class TestStickersLibraryAndSearch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="harness-stickers-")
        self.data_dir = Path(self._tmp.name) / "data"
        self.cache_dir = Path(self._tmp.name) / "cache"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        stickers._MEM_INDEX = None
        self._env = patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_HOME": str(self.cache_dir),
                "HARNESS_CACHE": str(self.cache_dir),
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        stickers._MEM_INDEX = None
        self._env.stop()
        self._tmp.cleanup()

    def test_fresh_library_starts_empty_with_zero_bundled_stickers(self) -> None:
        self.assertEqual(stickers.list_saved(data_dir=self.data_dir), [])
        static_dir = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "stickers"
        self.assertFalse(static_dir.exists(), "bundled demo stickers directory must be removed")

    def test_upload_dedup_validation_pin_use_and_soft_delete(self) -> None:
        with self.assertRaises(ValueError):
            stickers.save_bytes(b"<svg onload=alert(1)>", data_dir=self.data_dir)
        with self.assertRaises(ValueError):
            stickers.save_bytes(b"plain text not an image", data_dir=self.data_dir)

        s1 = stickers.save_base64(
            base64.b64encode(PNG_1X1).decode(),
            filename="happy-cat.png",
            tags=["猫猫", "开心"],
            data_dir=self.data_dir,
        )
        s2 = stickers.save_base64(
            "data:image/gif;base64," + base64.b64encode(GIF_1X1).decode(),
            filename="dance.gif",
            tags=["跳舞"],
            data_dir=self.data_dir,
        )
        # Re-uploading identical bytes deduplicates to the same ID and merges tags
        s1_again = stickers.save_bytes(PNG_1X1, tags=["萌宠"], data_dir=self.data_dir)
        self.assertEqual(s1["id"], s1_again["id"])
        self.assertIn("萌宠", s1_again["tags"])
        self.assertIn("猫猫", s1_again["tags"])

        # Pin s2 -> floats to first position even if s1 is used later
        stickers.mark_used(s1["id"], data_dir=self.data_dir)
        stickers.set_pinned(s2["id"], True, data_dir=self.data_dir)
        ordered = stickers.list_saved(data_dir=self.data_dir)
        self.assertEqual([x["id"] for x in ordered], [s2["id"], s1["id"]])

        # Local keyword search matches tags
        hits = stickers.list_saved("猫猫", data_dir=self.data_dir)
        self.assertEqual([x["id"] for x in hits], [s1["id"]])

        # Description for AI partner prompt
        desc = stickers.describe_sticker(s1["id"], data_dir=self.data_dir)
        self.assertIn("happy-cat", desc)
        self.assertIn("猫猫", desc)

        # Removing favorite hides it from picker, while local media bytes remain readable for chat history
        self.assertTrue(stickers.remove_favorite(s1["id"], data_dir=self.data_dir))
        self.assertEqual([x["id"] for x in stickers.list_saved(data_dir=self.data_dir)], [s2["id"]])
        media = stickers.read_local_media(s1["id"], data_dir=self.data_dir)
        self.assertIsNotNone(media)
        self.assertEqual(media[0], PNG_1X1)
        self.assertEqual(media[1], "image/png")

    def test_remote_url_allowlist_blocks_ssrf(self) -> None:
        self.assertTrue(
            stickers.validate_remote_url("https://cdn.jsdelivr.net/gh/getActivity/EmojiPackage@master/a.gif")
        )
        for bad in (
            "http://cdn.jsdelivr.net/gh/a/b@master/x.png",
            "https://127.0.0.1:8781/api/host",
            "https://evil.example.com/sticker.png",
            "https://user:pass@cdn.jsdelivr.net/gh/a/b@master/x.png",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError):
                stickers.validate_remote_url(bad)

    def test_oss_index_search_preview_cache_and_auto_favorite_on_save(self) -> None:
        # Seed local oss_index.json cache (no live network required in unit test)
        tree_ep = {
            "tree": [
                {"type": "blob", "path": "夸奖/你真棒.gif"},
                {"type": "blob", "path": "咸鱼/今天不想上班.png"},
                {"type": "blob", "path": "README.md"},
            ]
        }
        tree_bqb = {
            "tree": [
                {"type": "blob", "path": "010Cat_是喵星人啦🐱BQB/cat001-开心猫猫.gif"},
            ]
        }
        entries = (
            stickers._build_oss_entries_from_tree(stickers.OSS_REPOS[0], tree_ep)
            + stickers._build_oss_entries_from_tree(stickers.OSS_REPOS[1], tree_bqb)
        )
        cache_file = self.cache_dir / "stickers" / "oss_index.json"
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"schema": 1, "fetched_at": 9999999999.0, "entries": entries}), encoding="utf-8")

        res = stickers.search("猫猫", limit=10, online=True, data_dir=self.data_dir, cache_dir=self.cache_dir)
        self.assertEqual(res["local"], [])
        self.assertEqual(len(res["remote"]), 1)
        hit = res["remote"][0]
        self.assertEqual(hit["source"], "chinesebqb")
        self.assertIn("cdn.jsdelivr.net", hit["url"])
        self.assertTrue(hit["preview_url"].startswith("/api/app/sticker_media?preview="))

        # First preview fetch hits remote once and caches on disk; save_remote reuses disk cache (0 extra fetch)
        fetch_calls = []

        def fake_fetch(url, **kwargs):
            fetch_calls.append(url)
            return GIF_1X1

        with patch.object(stickers, "_http_get_bytes", side_effect=fake_fetch):
            raw_prev, mime_prev = stickers.read_remote_preview(
                hit["url"], fallback_url=hit["fallback_url"], cache_dir=self.cache_dir
            )
            self.assertEqual(raw_prev, GIF_1X1)
            self.assertEqual(mime_prev, "image/gif")
            self.assertEqual(len(fetch_calls), 1)

            saved = stickers.save_remote(
                hit["url"],
                fallback_url=hit["fallback_url"],
                title=hit["title"],
                tags=hit["tags"],
                source=hit["source"],
                mark_used=True,
                data_dir=self.data_dir,
                cache_dir=self.cache_dir,
            )
            self.assertEqual(len(fetch_calls), 1, "save_remote must reuse cached preview bytes")
            self.assertEqual(saved["use_count"], 1)
            self.assertGreater(saved["last_used_at"], 0)
            self.assertIn("猫猫", saved["tags"])

        # Host API endpoints work end-to-end
        srv = SimpleNamespace()
        listed = app_host.stickers(srv, {})
        self.assertEqual(len(listed["stickers"]), 1)
        self.assertEqual(listed["stickers"][0]["id"], saved["id"])

        raw_served, mime_served, headers = app_host.sticker_media(srv, {"id": saved["id"]})
        self.assertEqual(raw_served, GIF_1X1)
        self.assertEqual(mime_served, "image/gif")
        self.assertIn(("X-Content-Type-Options", "nosniff"), headers)


if __name__ == "__main__":
    unittest.main()
