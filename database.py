"""Async wrapper around SQLite.

All statements run on one dedicated thread, so the connection is never shared
between threads and every ``run`` call is one atomic transaction.

Business code only uses ``db.run(fn)``, ``db.one`` and ``db.all``. Moving to
PostgreSQL means replacing this class and adapting the schema and placeholders.

All timestamps are UTC epoch seconds.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

T = TypeVar("T")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id           INTEGER PRIMARY KEY,
    username          TEXT,
    first_name        TEXT NOT NULL DEFAULT '',
    created_at        INTEGER NOT NULL,
    started_at        INTEGER,
    member_since      INTEGER,
    welcomed_at       INTEGER,
    is_banned         INTEGER NOT NULL DEFAULT 0,
    is_blocked        INTEGER NOT NULL DEFAULT 0,
    referral_total    INTEGER NOT NULL DEFAULT 0,
    referral_progress INTEGER NOT NULL DEFAULT 0,
    referral_days     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);

CREATE TABLE IF NOT EXISTS subscriptions (
    user_id     INTEGER PRIMARY KEY REFERENCES users(user_id),
    expires_at  INTEGER NOT NULL DEFAULT 0,
    is_lifetime INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'active',
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subs_expiry ON subscriptions(status, expires_at);

CREATE TABLE IF NOT EXISTS reminders (
    user_id    INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    hours      INTEGER NOT NULL,
    PRIMARY KEY (user_id, expires_at, hours)
);

CREATE TABLE IF NOT EXISTS plans (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL DEFAULT 0,   -- 0 = All access
    title    TEXT NOT NULL,
    days     INTEGER NOT NULL,           -- 0 means lifetime
    stars    INTEGER NOT NULL,
    enabled  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS payments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_charge_id TEXT NOT NULL UNIQUE,
    provider_charge_id TEXT,
    user_id            INTEGER NOT NULL,
    channel_id         INTEGER NOT NULL DEFAULT 0,
    post_id            INTEGER NOT NULL DEFAULT 0,  -- >0: a paid-post purchase
    plan_title         TEXT NOT NULL,
    days               INTEGER NOT NULL,
    stars              INTEGER NOT NULL,
    status             TEXT NOT NULL,     -- paid | refunded | unmatched
    created_at         INTEGER NOT NULL,
    refunded_at        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);

-- Minimum needed for unique referrals: one row per invited account.
CREATE TABLE IF NOT EXISTS referral_claims (
    referred_id   INTEGER PRIMARY KEY,
    referrer_id   INTEGER NOT NULL,
    credited      INTEGER NOT NULL DEFAULT 0,
    seen_absent   INTEGER NOT NULL DEFAULT 0
);

-- Each member's own share link per chat; its name identifies the sharer.
CREATE TABLE IF NOT EXISTS share_links (
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    link    TEXT NOT NULL,
    PRIMARY KEY (user_id, chat_id)
);

CREATE TABLE IF NOT EXISTS channels (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    chat_id       INTEGER,
    link          TEXT NOT NULL DEFAULT '',
    trial_minutes INTEGER NOT NULL DEFAULT 5,
    enabled       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS channel_subs (
    user_id     INTEGER NOT NULL,
    channel_id  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL DEFAULT 0,
    is_lifetime INTEGER NOT NULL DEFAULT 0,
    is_trial    INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'active',
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_chsubs_expiry ON channel_subs(status, expires_at);

CREATE TABLE IF NOT EXISTS channel_reminders (
    user_id    INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    hours      INTEGER NOT NULL,
    PRIMARY KEY (user_id, channel_id, expires_at, hours)
);

-- A trial the user asked for; the clock starts when they actually join.
CREATE TABLE IF NOT EXISTS trial_requests (
    user_id    INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, channel_id)
);

CREATE TABLE IF NOT EXISTS milestones (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    required_count INTEGER NOT NULL,
    reward_type    TEXT NOT NULL,         -- advanced_group | days | lifetime | message
    extra_days     INTEGER NOT NULL DEFAULT 0,
    message        TEXT NOT NULL DEFAULT '',
    invite_link    TEXT NOT NULL DEFAULT '',
    enabled        INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS milestone_claims (
    user_id      INTEGER NOT NULL,
    milestone_id INTEGER NOT NULL,
    claimed_at   INTEGER NOT NULL,
    PRIMARY KEY (user_id, milestone_id)
);

CREATE TABLE IF NOT EXISTS paid_posts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    teaser       TEXT NOT NULL DEFAULT '',
    stars        INTEGER NOT NULL,
    from_chat_id INTEGER,                 -- where the locked message lives (admin's chat)
    message_id   INTEGER,
    protect      INTEGER NOT NULL DEFAULT 1,
    subs_free    INTEGER NOT NULL DEFAULT 0,
    enabled      INTEGER NOT NULL DEFAULT 1,
    created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS post_unlocks (
    user_id INTEGER NOT NULL,
    post_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, post_id)
);

CREATE TABLE IF NOT EXISTS captcha_pending (
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,
    message_id INTEGER,
    deadline   INTEGER NOT NULL,
    PRIMARY KEY (user_id, chat_id)
);

CREATE TABLE IF NOT EXISTS grants (
    user_id INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    PRIMARY KEY (user_id, kind)
);

CREATE TABLE IF NOT EXISTS removals (
    user_id  INTEGER NOT NULL,
    chat_id  INTEGER NOT NULL,
    reason   TEXT NOT NULL,               -- expired | banned
    attempts INTEGER NOT NULL DEFAULT 0,
    next_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, chat_id)
);

CREATE TABLE IF NOT EXISTS admins (
    user_id  INTEGER PRIMARY KEY,
    added_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id, id);
"""


def _migrate(conn: sqlite3.Connection) -> None:
    """Upgrade databases created by earlier versions."""
    for table in ("plans", "payments"):
        columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if "channel_id" not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN channel_id INTEGER NOT NULL DEFAULT 0")
    if "post_id" not in {r[1] for r in conn.execute("PRAGMA table_info(payments)")}:
        conn.execute("ALTER TABLE payments ADD COLUMN post_id INTEGER NOT NULL DEFAULT 0")
    if conn.execute("SELECT 1 FROM settings WHERE key='channels_migrated'").fetchone():
        return
    conn.execute("INSERT INTO settings(key, value) VALUES('channels_migrated', '1')")

    def setting(key: str) -> str:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else ""

    # The old single "Premium group" / "Premium channel" become paid channels.
    for id_key, link_key, title in (("premium_group_id", "premium_group_link", "Premium group"),
                                    ("premium_channel_id", "premium_channel_link", "Premium channel")):
        raw = setting(id_key)
        if raw.lstrip("-").isdigit():
            conn.execute("INSERT INTO channels(title, chat_id, link, trial_minutes) VALUES(?,?,?,0)",
                         (title, int(raw), setting(link_key)))


def _seed(conn: sqlite3.Connection) -> None:
    now = int(time.time())
    first = conn.execute("SELECT 1 FROM settings WHERE key='installed_at'").fetchone() is None
    if not first:
        return
    conn.execute("INSERT INTO settings(key, value) VALUES('installed_at', ?)", (str(now),))
    conn.executemany(
        "INSERT INTO plans(title, days, stars, enabled) VALUES(?,?,?,?)",
        [("1 Day", 1, 15, 1), ("7 Days", 7, 90, 0), ("30 Days", 30, 300, 0),
         ("Lifetime", 0, 1500, 0)],
    )
    conn.executemany(
        "INSERT INTO milestones(required_count, reward_type, extra_days, message) VALUES(?,?,?,?)",
        [(10, "advanced_group", 0, "🏆 You unlocked the Advanced Group!"),
         (15, "days", 7, "🎁 15 referrals! 7 extra premium days added.")],
    )


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sqlite")
        self._conn: sqlite3.Connection | None = None

    async def _submit(self, fn: Callable[[], T]) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn)

    async def connect(self) -> None:
        def _open() -> None:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(SCHEMA)
            self._conn = conn

        await self._submit(_open)
        await self.run(_migrate)
        await self.run(_seed)

    async def run(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn(conn, *args)`` inside a single transaction."""

        def _work() -> T:
            conn = self._conn
            if conn is None:
                raise RuntimeError("Database is not connected")
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = fn(conn, *args)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            return result

        return await self._submit(_work)

    async def one(self, sql: str, *params: Any) -> sqlite3.Row | None:
        return await self.run(lambda c: c.execute(sql, params).fetchone())

    async def all(self, sql: str, *params: Any) -> list[sqlite3.Row]:
        return await self.run(lambda c: c.execute(sql, params).fetchall())

    async def execute(self, sql: str, *params: Any) -> int:
        return await self.run(lambda c: c.execute(sql, params).rowcount)

    async def close(self) -> None:
        def _close() -> None:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

        await self._submit(_close)
        self._executor.shutdown(wait=True)
