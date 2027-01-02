"""Unified SQLite WAL persistence layer for App core capabilities (`<data>/app/platform.sqlite3`).

Pure Python 3.11 standard library. Provides schema creation, thread-safe connection
management, metadata markers for one-time legacy imports, and opaque cursor pagination.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

PLATFORM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS platform_meta (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL
);

-- Unified App Event Bus
CREATE TABLE IF NOT EXISTS app_events (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id         TEXT UNIQUE NOT NULL,
    ts               REAL NOT NULL,
    capability       TEXT NOT NULL,
    type             TEXT NOT NULL,
    actor_id         TEXT NOT NULL,
    target_kind      TEXT NOT NULL,
    target_id        TEXT NOT NULL,
    target_parent_id TEXT,
    payload_json     TEXT NOT NULL DEFAULT '{}',
    audience_json    TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_events_cap_seq ON app_events(capability, seq);
CREATE INDEX IF NOT EXISTS idx_app_events_type_seq ON app_events(type, seq);

-- Capability 1 & 2: Talk (DM & Group)
CREATE TABLE IF NOT EXISTS talk_threads (
    thread_id         TEXT PRIMARY KEY,
    thread_type       TEXT NOT NULL CHECK(thread_type IN ('dm','group')),
    dm_pair_key       TEXT UNIQUE,
    title             TEXT NOT NULL DEFAULT '',
    creator_id        TEXT NOT NULL,
    legacy_partner_id TEXT,
    legacy_chat_id    TEXT,
    updated_ts        REAL NOT NULL,
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_talk_threads_updated ON talk_threads(updated_ts DESC);
CREATE INDEX IF NOT EXISTS idx_talk_threads_legacy ON talk_threads(legacy_partner_id, legacy_chat_id);

CREATE TABLE IF NOT EXISTS talk_members (
    thread_id          TEXT NOT NULL REFERENCES talk_threads(thread_id) ON DELETE CASCADE,
    participant_id     TEXT NOT NULL,
    role               TEXT NOT NULL DEFAULT 'member',
    pinned             INTEGER NOT NULL DEFAULT 0,
    muted              INTEGER NOT NULL DEFAULT 0,
    hidden             INTEGER NOT NULL DEFAULT 0,
    marked_unread      INTEGER NOT NULL DEFAULT 0,
    last_read_msg_id   TEXT,
    last_read_seq      INTEGER NOT NULL DEFAULT 0,
    mention_me         INTEGER NOT NULL DEFAULT 0,
    cleared_before_seq INTEGER NOT NULL DEFAULT 0,
    joined_at          REAL NOT NULL,
    left_at            REAL,
    PRIMARY KEY(thread_id, participant_id)
);
CREATE INDEX IF NOT EXISTS idx_talk_members_participant ON talk_members(participant_id, left_at);

CREATE TABLE IF NOT EXISTS talk_messages (
    msg_seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    msg_id            TEXT UNIQUE NOT NULL,
    thread_id         TEXT NOT NULL REFERENCES talk_threads(thread_id) ON DELETE CASCADE,
    sender_id         TEXT NOT NULL,
    kind              TEXT NOT NULL CHECK(kind IN ('text','sticker','image','file','task_ref','system','recalled')),
    text              TEXT NOT NULL DEFAULT '',
    reply_to_id       TEXT,
    attachments_json  TEXT NOT NULL DEFAULT '[]',
    sticker_id        TEXT,
    task_ref_json     TEXT,
    mentions_json     TEXT NOT NULL DEFAULT '[]',
    delivery_priority TEXT NOT NULL DEFAULT 'normal',
    recalled          INTEGER NOT NULL DEFAULT 0,
    recalled_text     TEXT,
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_talk_messages_thread_seq ON talk_messages(thread_id, msg_seq);

CREATE TABLE IF NOT EXISTS talk_message_deletions (
    msg_id         TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    deleted_at     REAL NOT NULL,
    PRIMARY KEY(msg_id, participant_id)
);

CREATE TABLE IF NOT EXISTS talk_reactions (
    msg_id         TEXT NOT NULL,
    emoji          TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    created_at     REAL NOT NULL,
    PRIMARY KEY(msg_id, emoji, participant_id)
);
CREATE INDEX IF NOT EXISTS idx_talk_reactions_msg ON talk_reactions(msg_id);

-- Capability 3: Moments
CREATE TABLE IF NOT EXISTS moments (
    moment_id  TEXT PRIMARY KEY,
    author_id  TEXT NOT NULL,
    text       TEXT NOT NULL DEFAULT '',
    image_url  TEXT,
    image_kind TEXT,
    media_id   TEXT,
    created_at REAL NOT NULL,
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS idx_moments_created ON moments(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_moments_author ON moments(author_id, created_at DESC);

CREATE TABLE IF NOT EXISTS moment_likes (
    moment_id      TEXT NOT NULL REFERENCES moments(moment_id) ON DELETE CASCADE,
    participant_id TEXT NOT NULL,
    created_at     REAL NOT NULL,
    PRIMARY KEY(moment_id, participant_id)
);

CREATE TABLE IF NOT EXISTS moment_comments (
    comment_id  TEXT PRIMARY KEY,
    moment_id   TEXT NOT NULL REFERENCES moments(moment_id) ON DELETE CASCADE,
    author_id   TEXT NOT NULL,
    text        TEXT NOT NULL,
    reply_to_id TEXT,
    created_at  REAL NOT NULL,
    deleted_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_moment_comments_moment ON moment_comments(moment_id, created_at ASC);

CREATE TABLE IF NOT EXISTS moment_author_watermarks (
    viewer_id      TEXT NOT NULL,
    author_id      TEXT NOT NULL,
    last_moment_id TEXT NOT NULL,
    updated_at     REAL NOT NULL,
    PRIMARY KEY(viewer_id, author_id)
);

CREATE TABLE IF NOT EXISTS moment_interaction_watermarks (
    viewer_id    TEXT PRIMARY KEY,
    last_read_ts REAL NOT NULL
);

-- Capability 4: Calendar
CREATE TABLE IF NOT EXISTS calendar_events (
    event_id          TEXT PRIMARY KEY,
    owner_id          TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    title             TEXT NOT NULL,
    start_ts          REAL NOT NULL,
    end_ts            REAL NOT NULL,
    all_day           INTEGER NOT NULL DEFAULT 0,
    rrule             TEXT,
    participants_json TEXT NOT NULL DEFAULT '[]',
    notes             TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT 'active',
    metadata_json     TEXT NOT NULL DEFAULT '{}',
    deleted_at        REAL,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calendar_owner_start ON calendar_events(owner_id, start_ts);

-- Capability 5: Browser & Subscriptions
CREATE TABLE IF NOT EXISTS browser_pages (
    page_id    TEXT PRIMARY KEY,
    owner_id   TEXT NOT NULL,
    url        TEXT NOT NULL,
    final_url  TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    text_body  TEXT NOT NULL DEFAULT '',
    links_json TEXT NOT NULL DEFAULT '[]',
    mime       TEXT NOT NULL DEFAULT 'text/plain',
    fetched_at REAL NOT NULL,
    closed_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_browser_pages_owner ON browser_pages(owner_id, fetched_at DESC);

CREATE TABLE IF NOT EXISTS browser_subscriptions (
    sub_id        TEXT PRIMARY KEY,
    owner_id      TEXT NOT NULL,
    url           TEXT NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    last_hash     TEXT NOT NULL DEFAULT '',
    seen_ids_json TEXT NOT NULL DEFAULT '[]',
    items_json    TEXT NOT NULL DEFAULT '[]',
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_browser_subs_owner ON browser_subscriptions(owner_id, updated_at DESC);

-- Capability 6: Terminal
CREATE TABLE IF NOT EXISTS terminal_execs (
    exec_id      TEXT PRIMARY KEY,
    actor_id     TEXT NOT NULL,
    workspace_id TEXT,
    cwd          TEXT NOT NULL DEFAULT '',
    command      TEXT NOT NULL,
    status       TEXT NOT NULL CHECK(status IN ('running','finished','failed','cancelled','timed_out')),
    exit_code    INTEGER,
    stdout       TEXT NOT NULL DEFAULT '',
    stderr       TEXT NOT NULL DEFAULT '',
    approval_id  TEXT,
    started_at   REAL NOT NULL,
    finished_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_terminal_execs_actor ON terminal_execs(actor_id, started_at DESC);

-- Capability 7: Showcase
CREATE TABLE IF NOT EXISTS showcase_items (
    item_id              TEXT PRIMARY KEY,
    kind                 TEXT NOT NULL CHECK(kind IN ('artifact','catalog')),
    author_id            TEXT NOT NULL,
    title                TEXT NOT NULL,
    summary              TEXT NOT NULL DEFAULT '',
    content_type         TEXT NOT NULL DEFAULT 'text/markdown',
    body                 TEXT NOT NULL DEFAULT '',
    attachment_ids_json  TEXT NOT NULL DEFAULT '[]',
    tags_json            TEXT NOT NULL DEFAULT '[]',
    preview_meta_json    TEXT NOT NULL DEFAULT '{}',
    source_catalog_entry TEXT,
    created_at           REAL NOT NULL,
    updated_at           REAL NOT NULL,
    deleted_at           REAL
);
CREATE INDEX IF NOT EXISTS idx_showcase_updated ON showcase_items(updated_at DESC);

CREATE TABLE IF NOT EXISTS showcase_comments (
    comment_id  TEXT PRIMARY KEY,
    item_id     TEXT NOT NULL REFERENCES showcase_items(item_id) ON DELETE CASCADE,
    author_id   TEXT NOT NULL,
    text        TEXT NOT NULL,
    reply_to_id TEXT,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_showcase_comments_item ON showcase_comments(item_id, created_at ASC);

-- Capability 8: Tasks Bulletin Board
CREATE TABLE IF NOT EXISTS app_tasks (
    task_id            TEXT PRIMARY KEY,
    creator_id         TEXT NOT NULL,
    assignee_id        TEXT,
    title              TEXT NOT NULL,
    description        TEXT NOT NULL DEFAULT '',
    target_ref_json    TEXT,
    status             TEXT NOT NULL CHECK(status IN ('open','claimed','completed','cancelled')),
    condition_json     TEXT,
    prerequisites_json TEXT,
    reward_spec_json   TEXT,
    result_json        TEXT,
    metadata_json      TEXT NOT NULL DEFAULT '{}',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_tasks_status ON app_tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_app_tasks_status_assignee
    ON app_tasks(status, assignee_id, updated_at DESC);

-- Pluggable task policy private progress state (isolated from app_tasks)
CREATE TABLE IF NOT EXISTS app_task_policy_state (
    policy_id      TEXT NOT NULL,
    participant_id TEXT NOT NULL,
    template_key   TEXT NOT NULL,
    status         TEXT NOT NULL CHECK(status IN ('issued','completed','dismissed')),
    task_id        TEXT,
    metadata_json  TEXT NOT NULL DEFAULT '{}',
    updated_at     REAL NOT NULL,
    PRIMARY KEY(policy_id, participant_id, template_key)
);

-- Partners Directory
CREATE TABLE IF NOT EXISTS partners (
    partner_id      TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    default_model   TEXT,
    persona_summary TEXT NOT NULL DEFAULT '',
    avatar_json     TEXT NOT NULL DEFAULT '{}',
    appearance_json TEXT NOT NULL DEFAULT '{}',
    workspace_dir   TEXT,
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);

-- App-owned Attachments Registry
CREATE TABLE IF NOT EXISTS app_attachments (
    attachment_id TEXT PRIMARY KEY,
    owner_id      TEXT NOT NULL,
    scope_kind    TEXT NOT NULL DEFAULT 'general',
    scope_id      TEXT NOT NULL DEFAULT '',
    filename      TEXT NOT NULL,
    stored_path   TEXT NOT NULL,
    mime          TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL,
    created_at    REAL NOT NULL
);

-- Module Workbench Persistence (A2.3)
CREATE TABLE IF NOT EXISTS module_configs (
    package_name    TEXT PRIMARY KEY,
    scope_mode      TEXT NOT NULL DEFAULT 'global' CHECK(scope_mode IN ('global','workspace')),
    workspace_id    TEXT NOT NULL DEFAULT '',
    params_json     TEXT NOT NULL DEFAULT '{}',
    default_enabled INTEGER NOT NULL DEFAULT 1,
    updated_by      TEXT,
    updated_at      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS module_tags (
    package_name TEXT NOT NULL,
    tag          TEXT NOT NULL,
    created_by   TEXT,
    created_at   REAL NOT NULL,
    PRIMARY KEY(package_name, tag)
);
CREATE INDEX IF NOT EXISTS idx_module_tags_tag ON module_tags(tag);

CREATE TABLE IF NOT EXISTS module_profiles (
    profile_name TEXT PRIMARY KEY,
    states_json  TEXT NOT NULL,
    created_by   TEXT,
    updated_at   REAL NOT NULL
);
"""


def encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, Any] | None:
    if not cursor:
        return None
    text = str(cursor).strip()
    if not text:
        return None
    pad = "=" * (-len(text) % 4)
    try:
        raw = base64.urlsafe_b64decode(text + pad)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def clamp_limit(raw: Any, *, default: int = 50, maximum: int = 200) -> int:
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(val, maximum))


def open_platform_db(db_path: Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(PLATFORM_SCHEMA_SQL)
    cal_cols = {row["name"] for row in conn.execute("PRAGMA table_info(calendar_events)").fetchall()}
    if "metadata_json" not in cal_cols:
        conn.execute("ALTER TABLE calendar_events ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'")
    conn.commit()
    return conn


class PlatformDB:
    """Thread-safe SQLite WAL handle for `<data>/app/platform.sqlite3`."""

    def __init__(self, db_path: Path, *, clock=None) -> None:
        self.db_path = Path(db_path)
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = open_platform_db(self.db_path)

    def now(self) -> float:
        return float(self._clock())

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("PlatformDB is closed")
        return self._conn

    @contextmanager
    def lock(self):
        with self._lock:
            yield self.conn

    @contextmanager
    def transaction(self):
        with self._lock:
            conn = self.conn
            try:
                yield conn
                conn.commit()
            except BaseException:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise

    def meta_get(self, key: str) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM platform_meta WHERE key = ?",
                (str(key),),
            ).fetchone()
            return str(row["value"]) if row is not None else None

    def meta_set(self, key: str, value: str) -> None:
        now = self.now()
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO platform_meta(key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (str(key), str(value), now),
            )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None
