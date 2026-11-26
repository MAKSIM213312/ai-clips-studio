"""SQLite-база: видео, клипы, аккаунты TikTok, публикации, задачи, статистика."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Iterable

from app.paths import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT, source_type TEXT, source_url TEXT, path TEXT,
    duration REAL DEFAULT 0, width INTEGER DEFAULT 0, height INTEGER DEFAULT 0,
    fps REAL DEFAULT 0, size INTEGER DEFAULT 0, has_audio INTEGER DEFAULT 1,
    language TEXT, status TEXT DEFAULT 'new', stage TEXT DEFAULT '',
    progress REAL DEFAULT 0, error TEXT,
    options TEXT DEFAULT '{}',
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS clips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id INTEGER REFERENCES videos(id) ON DELETE CASCADE,
    start REAL, end REAL, score INTEGER DEFAULT 0,
    title TEXT, description TEXT, hashtags TEXT DEFAULT '[]', keywords TEXT DEFAULT '[]',
    reason TEXT, category TEXT, hook TEXT,
    selected INTEGER DEFAULT 1,
    status TEXT DEFAULT 'pending',
    path TEXT, thumb TEXT, preset TEXT, options TEXT DEFAULT '{}',
    words_override TEXT, rendered_duration REAL DEFAULT 0, file_hash TEXT,
    error TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,               -- слоты 1..4
    label TEXT, open_id TEXT, display_name TEXT, username TEXT, avatar_url TEXT,
    scopes TEXT, connected INTEGER DEFAULT 0, status TEXT, last_check TEXT,
    autopost INTEGER DEFAULT 0, mode TEXT DEFAULT 'review',
    per_day INTEGER DEFAULT 2, times TEXT DEFAULT '["12:00","19:00"]',
    min_interval INTEGER DEFAULT 120, days TEXT DEFAULT '[0,1,2,3,4,5,6]',
    timezone TEXT DEFAULT 'Europe/Kyiv', privacy TEXT DEFAULT '',
    post_mode TEXT DEFAULT 'direct', proxy TEXT DEFAULT '',
    disable_comment INTEGER DEFAULT 0, disable_duet INTEGER DEFAULT 0, disable_stitch INTEGER DEFAULT 0,
    is_aigc INTEGER DEFAULT 1,
    followers INTEGER DEFAULT 0, likes INTEGER DEFAULT 0, video_count INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clip_id INTEGER REFERENCES clips(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id),
    status TEXT,                -- awaiting_approval | queued | uploading | processing | published | inbox | failed | cancelled
    scheduled_at TEXT, slot_key TEXT, caption TEXT, privacy TEXT,
    publish_id TEXT, post_id TEXT, error TEXT,
    created_at TEXT, published_at TEXT, attempts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
    views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT, ref_id INTEGER, params TEXT DEFAULT '{}',
    status TEXT DEFAULT 'queued',  -- queued | running | done | failed | cancelled
    progress REAL DEFAULT 0, message TEXT, error TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT, text TEXT, created_at TEXT, read INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_clips_video ON clips(video_id);
CREATE INDEX IF NOT EXISTS idx_posts_account ON posts(account_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_posts_slot ON posts(account_id, slot_key) WHERE slot_key IS NOT NULL;
"""

JSON_FIELDS = {"hashtags", "keywords", "options", "times", "days", "params", "words_override", "scopes"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path=DB_PATH) -> None:
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)
            for slot in range(1, 5):
                c.execute("INSERT OR IGNORE INTO accounts(id, label) VALUES(?, ?)", (slot, f"Аккаунт {slot}"))

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        return c

    # ---- базовые операции ----
    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in JSON_FIELDS & d.keys():
            if isinstance(d[k], str) and d[k]:
                try:
                    d[k] = json.loads(d[k])
                except Exception:
                    pass
        return d

    @staticmethod
    def _encode(values: dict) -> dict:
        out = {}
        for k, v in values.items():
            out[k] = json.dumps(v, ensure_ascii=False) if (k in JSON_FIELDS and not isinstance(v, str) and v is not None) else v
        return out

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return [self._decode(r) for r in self.conn().execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        return self._decode(self.conn().execute(sql, tuple(params)).fetchone())

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        r = self.conn().execute(sql, tuple(params)).fetchone()
        return r[0] if r else None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._write_lock:
            c = self.conn()
            cur = c.execute(sql, tuple(params))
            c.commit()
            return cur.lastrowid

    def insert(self, table: str, values: dict) -> int:
        values = self._encode(values)
        cols = ", ".join(values)
        qs = ", ".join("?" for _ in values)
        return self.execute(f"INSERT INTO {table}({cols}) VALUES({qs})", values.values())

    def update(self, table: str, row_id: int, values: dict) -> None:
        if not values:
            return
        values = self._encode(values)
        sets = ", ".join(f"{k}=?" for k in values)
        self.execute(f"UPDATE {table} SET {sets} WHERE id=?", [*values.values(), row_id])

    def get(self, table: str, row_id: int) -> dict | None:
        return self.one(f"SELECT * FROM {table} WHERE id=?", (row_id,))

    def delete(self, table: str, row_id: int) -> None:
        self.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))

    # ---- удобные методы ----
    def add_video(self, **kw) -> int:
        kw.setdefault("created_at", now_iso())
        kw["updated_at"] = now_iso()
        return self.insert("videos", kw)

    def update_video(self, vid: int, **kw) -> None:
        kw["updated_at"] = now_iso()
        self.update("videos", vid, kw)

    def add_clip(self, **kw) -> int:
        kw.setdefault("created_at", now_iso())
        kw["updated_at"] = now_iso()
        return self.insert("clips", kw)

    def update_clip(self, cid: int, **kw) -> None:
        kw["updated_at"] = now_iso()
        self.update("clips", cid, kw)

    def clips_for_video(self, vid: int) -> list[dict]:
        return self.query("SELECT * FROM clips WHERE video_id=? ORDER BY score DESC, start", (vid,))

    def notify(self, level: str, text: str) -> None:
        self.insert("notifications", {"level": level, "text": text, "created_at": now_iso()})


db = Database()
