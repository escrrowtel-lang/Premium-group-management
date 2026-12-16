"""Referral milestone rewards. Each milestone is claimable once per user."""
from __future__ import annotations

import sqlite3

from services import subscriptions
from utils.timeutil import now_ts

REWARD_TYPES = ("advanced_group", "days", "lifetime", "message")


def unlock(conn: sqlite3.Connection, user_id: int, now: int | None = None) -> list[sqlite3.Row]:
    now = now or now_ts()
    user = conn.execute(
        "SELECT referral_total, is_banned FROM users WHERE user_id=?", (user_id,)
    ).fetchone()
    if user is None or user["is_banned"]:
        return []
    unlocked = []
    rows = conn.execute(
        "SELECT * FROM milestones WHERE enabled=1 AND required_count<=? ORDER BY required_count",
        (user["referral_total"],),
    ).fetchall()
    for m in rows:
        claim = conn.execute(
            "INSERT OR IGNORE INTO milestone_claims(user_id, milestone_id, claimed_at) "
            "VALUES(?,?,?)",
            (user_id, m["id"], now),
        )
        if not claim.rowcount:
            continue
        if m["reward_type"] == "advanced_group":
            conn.execute(
                "INSERT OR IGNORE INTO grants(user_id, kind) VALUES(?, 'advanced')", (user_id,)
            )
        elif m["reward_type"] == "lifetime":
            subscriptions.set_lifetime(conn, user_id, now)
        if m["extra_days"] > 0:
            subscriptions.add_days(conn, user_id, m["extra_days"], now)
        unlocked.append(m)
    return unlocked


def progress(conn: sqlite3.Connection, user_id: int) -> list[tuple[sqlite3.Row, bool]]:
    claimed = {
        r[0] for r in conn.execute(
            "SELECT milestone_id FROM milestone_claims WHERE user_id=?", (user_id,)
        )
    }
    rows = conn.execute("SELECT * FROM milestones WHERE enabled=1 ORDER BY required_count")
    return [(m, m["id"] in claimed) for m in rows.fetchall()]


def has_grant(conn: sqlite3.Connection, user_id: int, kind: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM grants WHERE user_id=? AND kind=?", (user_id, kind)
    ).fetchone() is not None
