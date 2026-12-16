"""User rows, admin list and the user activity log."""
from __future__ import annotations

import sqlite3

from utils.timeutil import now_ts


def upsert(conn: sqlite3.Connection, user_id: int, username: str | None, first_name: str) -> sqlite3.Row:
    conn.execute(
        "INSERT INTO users(user_id, username, first_name, created_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, "
        "first_name=excluded.first_name",
        (user_id, username, first_name or "", now_ts()),
    )
    return get(conn, user_id)


def get(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()


def find(conn: sqlite3.Connection, query: str) -> sqlite3.Row | None:
    query = query.strip()
    if query.isdigit():
        return get(conn, int(query))
    return conn.execute(
        "SELECT * FROM users WHERE lower(username)=lower(?)", (query.lstrip("@"),)
    ).fetchone()


def log(conn: sqlite3.Connection, user_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO events(user_id, kind, detail, created_at) VALUES(?,?,?,?)",
        (user_id, kind, detail[:200], now_ts()),
    )


def is_admin(conn: sqlite3.Connection, user_id: int, owner_id: int) -> bool:
    if user_id == owner_id:
        return True
    return conn.execute("SELECT 1 FROM admins WHERE user_id=?", (user_id,)).fetchone() is not None


def admin_ids(conn: sqlite3.Connection, owner_id: int) -> list[int]:
    extra = [r[0] for r in conn.execute("SELECT user_id FROM admins")]
    return [owner_id, *[i for i in extra if i != owner_id]]


def add_admin(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO admins(user_id, added_at) VALUES(?,?)", (user_id, now_ts()))


def remove_admin(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM admins WHERE user_id=?", (user_id,))
