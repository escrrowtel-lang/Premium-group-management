"""Paid channels: per-channel subscriptions, entitlement and free trials.

A user can enter a channel when they are an admin, hold an active *All access*
subscription (``subscriptions`` table), or hold an active subscription for that
channel (``channel_subs`` table). All functions run in the caller's transaction.
"""
from __future__ import annotations

import sqlite3

from services import subscriptions, users
from utils.timeutil import DAY, now_ts

TRIAL_REQUEST_TTL = 3600


def get(conn: sqlite3.Connection, channel_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM channels WHERE id=?", (channel_id,)).fetchone()


def by_chat(conn: sqlite3.Connection, chat_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM channels WHERE chat_id=?", (chat_id,)).fetchone()


def listed(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM channels WHERE enabled=1 AND chat_id IS NOT NULL ORDER BY id"
    ).fetchall()


def chat_ids(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT chat_id FROM channels WHERE chat_id IS NOT NULL")]


def sub(conn: sqlite3.Connection, user_id: int, channel_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM channel_subs WHERE user_id=? AND channel_id=?", (user_id, channel_id)
    ).fetchone()


def entitled(conn: sqlite3.Connection, user_id: int, channel_id: int, now: int | None = None) -> bool:
    now = now or now_ts()
    return subscriptions.is_active(subscriptions.get(conn, user_id), now) or \
        subscriptions.is_active(sub(conn, user_id, channel_id), now)


def entitled_chat(conn: sqlite3.Connection, user_id: int, chat_id: int, now: int | None = None) -> bool:
    channel = by_chat(conn, chat_id)
    return channel is not None and entitled(conn, user_id, channel["id"], now)


def delete(conn: sqlite3.Connection, channel_id: int) -> None:
    for table, column in (("plans", "channel_id"), ("channel_subs", "channel_id"),
                          ("trial_requests", "channel_id"), ("channel_reminders", "channel_id"),
                          ("channels", "id")):
        conn.execute(f"DELETE FROM {table} WHERE {column}=?", (channel_id,))
    conn.execute("DELETE FROM grants WHERE kind=?", (f"trial:{channel_id}",))


# ---- subscriptions -------------------------------------------------------
def _save(conn, user_id, channel_id, expires_at, lifetime, now, trial=0) -> None:
    status = "active" if lifetime or expires_at > now else "expired"
    conn.execute(
        "INSERT INTO channel_subs(user_id, channel_id, expires_at, is_lifetime, is_trial, "
        "status, updated_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id, channel_id) DO UPDATE "
        "SET expires_at=excluded.expires_at, is_lifetime=excluded.is_lifetime, "
        "is_trial=excluded.is_trial, status=excluded.status, updated_at=excluded.updated_at",
        (user_id, channel_id, expires_at, lifetime, trial, status, now),
    )
    if status == "active":
        conn.execute(
            "DELETE FROM removals WHERE user_id=? AND reason='expired' "
            "AND chat_id=(SELECT chat_id FROM channels WHERE id=?)", (user_id, channel_id))


def add_seconds(conn, user_id, channel_id, seconds, now=None, trial=False) -> None:
    if seconds <= 0:
        raise ValueError("duration must be positive")
    now = now or now_ts()
    current = sub(conn, user_id, channel_id)
    expires = current["expires_at"] if current else 0
    lifetime = current["is_lifetime"] if current else 0
    _save(conn, user_id, channel_id, max(expires, now) + seconds, lifetime, now, 1 if trial else 0)


def add_days(conn, user_id, channel_id, days, now=None) -> None:
    add_seconds(conn, user_id, channel_id, days * DAY, now)


def set_lifetime(conn, user_id, channel_id, now=None) -> None:
    now = now or now_ts()
    current = sub(conn, user_id, channel_id)
    _save(conn, user_id, channel_id, current["expires_at"] if current else 0, 1, now)


def clear_lifetime(conn, user_id, channel_id, now=None) -> None:
    conn.execute(
        "UPDATE channel_subs SET is_lifetime=0, status='active', updated_at=? "
        "WHERE user_id=? AND channel_id=?", (now or now_ts(), user_id, channel_id))


def remove_days(conn, user_id, channel_id, days, now=None) -> None:
    current = sub(conn, user_id, channel_id)
    if current is None or not current["expires_at"]:
        return
    conn.execute(
        "UPDATE channel_subs SET expires_at=?, updated_at=? WHERE user_id=? AND channel_id=?",
        (max(0, current["expires_at"] - days * DAY), now or now_ts(), user_id, channel_id))


def expire_due(conn, remove: bool, now: int | None = None) -> list[tuple[int, int, bool, str]]:
    """Expire lapsed channel subscriptions; queue removals.

    Returns (user_id, channel_id, was_trial, title) for people to notify, leaving
    out anyone still covered by an All-access subscription.
    """
    now = now or now_ts()
    rows = conn.execute(
        "SELECT s.user_id, s.channel_id, s.is_trial, c.title, c.chat_id FROM channel_subs s "
        "JOIN channels c ON c.id=s.channel_id WHERE s.status='active' AND s.is_lifetime=0 "
        "AND s.expires_at<=? LIMIT 200", (now,)).fetchall()
    notify = []
    for r in rows:
        conn.execute("UPDATE channel_subs SET status='expired' WHERE user_id=? AND channel_id=?",
                     (r["user_id"], r["channel_id"]))
        if remove and r["chat_id"] is not None:
            conn.execute(
                "INSERT OR IGNORE INTO removals(user_id, chat_id, reason, next_at) "
                "VALUES(?,?,'expired',?)", (r["user_id"], r["chat_id"], now))
        if not subscriptions.is_active(subscriptions.get(conn, r["user_id"]), now):
            notify.append((r["user_id"], r["channel_id"], bool(r["is_trial"]), r["title"]))
    return notify


def due_reminders(conn, hours: list[int], now: int | None = None) -> list[tuple[int, int, int, str]]:
    """(user_id, channel_id, expires_at, title) to remind, recorded as sent."""
    now = now or now_ts()
    due: dict[tuple[int, int], tuple[int, str]] = {}
    for h in hours:
        window = h * 3600
        rows = conn.execute(
            "SELECT s.user_id, s.channel_id, s.expires_at, c.title FROM channel_subs s "
            "JOIN channels c ON c.id=s.channel_id WHERE s.status='active' AND s.is_lifetime=0 "
            "AND s.is_trial=0 AND s.expires_at>? AND s.expires_at<=? "
            "AND s.updated_at<s.expires_at-?", (now, now + window, window)).fetchall()
        for r in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO channel_reminders(user_id, channel_id, expires_at, hours) "
                "VALUES(?,?,?,?)", (r["user_id"], r["channel_id"], r["expires_at"], h))
            if cur.rowcount:
                due[(r["user_id"], r["channel_id"])] = (r["expires_at"], r["title"])
    return [(u, c, e, t) for (u, c), (e, t) in due.items()]


# ---- free trials ---------------------------------------------------------
def trial_used(conn, user_id: int, channel_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM grants WHERE user_id=? AND kind=?", (user_id, f"trial:{channel_id}")
    ).fetchone() is not None


def trial_request(conn, user_id: int, channel_id: int, now: int | None = None) -> str:
    """The user asked for a trial. The clock starts only when they join."""
    now = now or now_ts()
    channel = get(conn, channel_id)
    if channel is None or not channel["enabled"] or channel["chat_id"] is None:
        return "unavailable"
    if channel["trial_minutes"] <= 0:
        return "disabled"
    user = users.get(conn, user_id)
    if user is None or user["is_banned"]:
        return "banned"
    if entitled(conn, user_id, channel_id, now):
        return "has_access"
    if trial_used(conn, user_id, channel_id):
        return "used"
    conn.execute("INSERT OR REPLACE INTO trial_requests(user_id, channel_id, created_at) "
                 "VALUES(?,?,?)", (user_id, channel_id, now))
    return "ok"


def trial_claim(conn, user_id: int, channel_id: int, now: int | None = None) -> int | None:
    """Start a requested trial once. Returns its length in minutes, else None."""
    now = now or now_ts()
    request = conn.execute(
        "SELECT created_at FROM trial_requests WHERE user_id=? AND channel_id=?",
        (user_id, channel_id)).fetchone()
    if request is None:
        return None
    conn.execute("DELETE FROM trial_requests WHERE user_id=? AND channel_id=?",
                 (user_id, channel_id))
    channel = get(conn, channel_id)
    if (channel is None or channel["trial_minutes"] <= 0
            or now - request["created_at"] > TRIAL_REQUEST_TTL
            or entitled(conn, user_id, channel_id, now)):
        return None
    taken = conn.execute("INSERT OR IGNORE INTO grants(user_id, kind) VALUES(?,?)",
                         (user_id, f"trial:{channel_id}"))
    if not taken.rowcount:
        return None
    add_seconds(conn, user_id, channel_id, channel["trial_minutes"] * 60, now, trial=True)
    users.log(conn, user_id, "channel_trial", f"{channel['title']} {channel['trial_minutes']}m")
    return channel["trial_minutes"]


# ---- what users can buy --------------------------------------------------
def catalog(conn) -> list[tuple[int, str]]:
    entries = []
    for channel in listed(conn):
        has_plans = conn.execute(
            "SELECT 1 FROM plans WHERE channel_id=? AND enabled=1", (channel["id"],)).fetchone()
        if has_plans or channel["trial_minutes"] > 0:
            entries.append((channel["id"], channel["title"]))
    if conn.execute("SELECT 1 FROM plans WHERE channel_id=0 AND enabled=1").fetchone():
        entries.append((0, "🌟 All access"))
    return entries


def offers(conn) -> list[sqlite3.Row]:
    """Enabled plans that can really be bought (channel configured and listed)."""
    return conn.execute(
        "SELECT p.*, c.title AS ctitle FROM plans p LEFT JOIN channels c ON c.id=p.channel_id "
        "WHERE p.enabled=1 AND (p.channel_id=0 OR (c.enabled=1 AND c.chat_id IS NOT NULL)) "
        "ORDER BY p.channel_id, p.days=0, p.days").fetchall()
