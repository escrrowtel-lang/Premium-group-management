"""Subscription arithmetic. All functions run inside a caller's transaction."""
from __future__ import annotations

import sqlite3

from utils.timeutil import DAY, fmt_left, fmt_ts, now_ts


def get(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()


def is_active(sub: sqlite3.Row | None, now: int | None = None) -> bool:
    if sub is None:
        return False
    return bool(sub["is_lifetime"]) or sub["expires_at"] > (now or now_ts())


def describe(sub: sqlite3.Row | None, now: int | None = None) -> str:
    now = now or now_ts()
    if not is_active(sub, now):
        return "❌ Not active"
    if sub["is_lifetime"]:
        return "♾ Lifetime"
    return f"✅ Active until {fmt_ts(sub['expires_at'])} ({fmt_left(sub['expires_at'] - now)} left)"


def _save(conn: sqlite3.Connection, user_id: int, expires_at: int, lifetime: int, now: int) -> None:
    status = "active" if lifetime or expires_at > now else "expired"
    conn.execute(
        "INSERT INTO subscriptions(user_id, expires_at, is_lifetime, status, updated_at) "
        "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at, "
        "is_lifetime=excluded.is_lifetime, status=excluded.status, updated_at=excluded.updated_at",
        (user_id, expires_at, lifetime, status, now),
    )
    if status == "active":
        conn.execute("DELETE FROM removals WHERE user_id=? AND reason='expired'", (user_id,))


def add_days(conn: sqlite3.Connection, user_id: int, days: int, now: int | None = None) -> None:
    """Extend from the later of now and the current expiry, keeping remaining time."""
    if days <= 0:
        raise ValueError("days must be positive")
    now = now or now_ts()
    sub = get(conn, user_id)
    current = sub["expires_at"] if sub else 0
    lifetime = sub["is_lifetime"] if sub else 0
    _save(conn, user_id, max(current, now) + days * DAY, lifetime, now)


def grant_trial(conn: sqlite3.Connection, user_id: int, days: int, now: int | None = None) -> bool:
    """One free trial per account, only for people who never had a subscription."""
    if days <= 0 or get(conn, user_id) is not None:
        return False
    used = conn.execute(
        "INSERT OR IGNORE INTO grants(user_id, kind) VALUES(?, 'trial')", (user_id,))
    if not used.rowcount:
        return False
    add_days(conn, user_id, days, now)
    return True


def remove_days(conn: sqlite3.Connection, user_id: int, days: int, now: int | None = None) -> None:
    """Shorten timed access. The expiry worker handles anything that lapses."""
    if days <= 0:
        raise ValueError("days must be positive")
    now = now or now_ts()
    sub = get(conn, user_id)
    if sub is None or not sub["expires_at"]:
        return
    expires = max(0, sub["expires_at"] - days * DAY)
    # Leave status 'active' when lapsed so the worker still runs removal.
    conn.execute(
        "UPDATE subscriptions SET expires_at=?, updated_at=? WHERE user_id=?",
        (expires, now, user_id),
    )


def set_lifetime(conn: sqlite3.Connection, user_id: int, now: int | None = None) -> None:
    now = now or now_ts()
    sub = get(conn, user_id)
    _save(conn, user_id, sub["expires_at"] if sub else 0, 1, now)


def clear_lifetime(conn: sqlite3.Connection, user_id: int, now: int | None = None) -> None:
    conn.execute(
        "UPDATE subscriptions SET is_lifetime=0, status='active', updated_at=? WHERE user_id=?",
        (now or now_ts(), user_id),
    )


def revoke(conn: sqlite3.Connection, user_id: int, now: int | None = None) -> None:
    now = now or now_ts()
    conn.execute(
        "UPDATE subscriptions SET expires_at=?, is_lifetime=0, status='active', updated_at=? "
        "WHERE user_id=?",
        (now - 1, now, user_id),
    )


def expire_due(conn: sqlite3.Connection, chat_ids: list[int], now: int | None = None) -> list[int]:
    """Mark lapsed subscriptions expired and queue removals in one transaction."""
    now = now or now_ts()
    rows = conn.execute(
        "SELECT user_id FROM subscriptions WHERE status='active' AND is_lifetime=0 "
        "AND expires_at<=? LIMIT 200",
        (now,),
    ).fetchall()
    for row in rows:
        conn.execute("UPDATE subscriptions SET status='expired' WHERE user_id=?", (row[0],))
        for chat_id in chat_ids:
            conn.execute(
                "INSERT OR IGNORE INTO removals(user_id, chat_id, reason, next_at) "
                "VALUES(?,?,'expired',?)",
                (row[0], chat_id, now),
            )
    return [r[0] for r in rows]


def due_reminders(
    conn: sqlite3.Connection, hours: list[int], now: int | None = None
) -> list[tuple[int, int]]:
    """Return (user_id, expires_at) pairs to remind, recording them as sent.

    A threshold is skipped when the subscription was bought or changed already
    inside that window (e.g. no "24h left" notice right after buying 1 day).
    """
    now = now or now_ts()
    due: dict[int, int] = {}
    for h in hours:
        window = h * 3600
        rows = conn.execute(
            "SELECT user_id, expires_at FROM subscriptions WHERE status='active' "
            "AND is_lifetime=0 AND expires_at>? AND expires_at<=? AND updated_at<expires_at-?",
            (now, now + window, window),
        ).fetchall()
        for row in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO reminders(user_id, expires_at, hours) VALUES(?,?,?)",
                (row["user_id"], row["expires_at"], h),
            )
            if cur.rowcount:
                due[row["user_id"]] = row["expires_at"]
    return list(due.items())
