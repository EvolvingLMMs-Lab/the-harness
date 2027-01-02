from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from harness.app_services.db import PlatformDB
from harness.app_services.legacy_chats import LegacyChatsDbAdapter


class TestTalkListStability(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="harness-talk-stab-")
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        self.agents_dir = root / "home" / "agents"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.agents_dir.mkdir(parents=True, exist_ok=True)
        self.db = PlatformDB(self.data_dir / "platform.sqlite3")
        self.adapter = LegacyChatsDbAdapter(
            self.data_dir,
            self.db,
            bootstrap_admin_id="owner",
            agents_root=self.agents_dir,
        )

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def _seed_partner_chats_db(self, partner_id: str, records: list[tuple[int, str, float, dict]]) -> None:
        sess_dir = self.agents_dir / partner_id / "sessions"
        sess_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(sess_dir / "chats.db")
        try:
            conn.execute(
                "CREATE TABLE records (chat TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, time REAL NOT NULL, payload TEXT NOT NULL)"
            )
            for seq, event, ts, payload in records:
                conn.execute(
                    "INSERT INTO records (chat, seq, event, time, payload) VALUES ('main', ?, ?, ?, ?)",
                    (seq, event, ts, json.dumps({"seq": seq, "event": event, "time": ts, **payload})),
                )
            conn.commit()
        finally:
            conn.close()

    def _ordered_threads(self) -> list[dict]:
        with self.db.lock() as conn:
            rows = conn.execute(
                "SELECT thread_id, legacy_partner_id, updated_ts FROM talk_threads ORDER BY updated_ts DESC, thread_id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def test_background_heartbeat_records_do_not_inflate_updated_ts_or_reorder_threads(self) -> None:
        # Neon's last visible message was at t=1000, followed by background reaction/woken noise at t=5000.
        self._seed_partner_chats_db(
            "neon",
            [
                (1, "user", 900.0, {"text": "hi neon", "from_owner": True}),
                (2, "reply", 1000.0, {"text": "hello!"}),
                (3, "woken", 4900.0, {"why": ["periodic idle check"]}),
                (4, "reaction", 5000.0, {"node": "quiet_review"}),
            ],
        )
        # Opus's last visible message was newer (t=2000), with older noise (t=3000).
        self._seed_partner_chats_db(
            "opus",
            [
                (1, "user", 1900.0, {"text": "hi opus", "from_owner": True}),
                (2, "reply", 2000.0, {"text": "hey!"}),
                (3, "reaction", 3000.0, {"node": "quiet_review"}),
            ],
        )

        self.adapter.sync_legacy_threads()
        items = self._ordered_threads()
        self.assertEqual([it["legacy_partner_id"] for it in items], ["opus", "neon"])
        self.assertEqual(items[0]["updated_ts"], 2000.0)
        self.assertEqual(items[1]["updated_ts"], 1000.0)

        # Even if an older DB already had inflated updated_ts=9999.0 from background ticks,
        # sync_legacy_threads self-heals it back to the true last visible message timestamp (1000.0).
        neon_tid = items[1]["thread_id"]
        with self.db.transaction() as conn:
            conn.execute("UPDATE talk_threads SET updated_ts = 9999.0 WHERE thread_id = ?", (neon_tid,))
        self.adapter.sync_legacy_threads()
        healed = self._ordered_threads()
        self.assertEqual([it["legacy_partner_id"] for it in healed], ["opus", "neon"])
        self.assertEqual(healed[1]["updated_ts"], 1000.0)


if __name__ == "__main__":
    unittest.main()
