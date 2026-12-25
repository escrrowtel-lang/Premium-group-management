from __future__ import annotations

import sqlite3

from services import payments
from utils.timeutil import DAY, now_ts


def collect(conn: sqlite3.Connection) -> dict[str, int]:
    now = now_ts()

    def count(sql: str, *params: object) -> int:
        return conn.execute(sql, params).fetchone()[0] or 0

    return {
        "users": count("SELECT COUNT(*) FROM users"),
        "started": count("SELECT COUNT(*) FROM users WHERE started_at IS NOT NULL"),
        "new_24h": count("SELECT COUNT(*) FROM users WHERE created_at>?", now - DAY),
        "banned": count("SELECT COUNT(*) FROM users WHERE is_banned=1"),
        "blocked": count("SELECT COUNT(*) FROM users WHERE is_blocked=1"),
        "active": count(
            "SELECT COUNT(*) FROM subscriptions WHERE is_lifetime=1 OR expires_at>?", now),
        "channel_active": count(
            "SELECT COUNT(DISTINCT user_id) FROM channel_subs WHERE is_lifetime=1 OR expires_at>?",
            now),
        "lifetime": count("SELECT COUNT(*) FROM subscriptions WHERE is_lifetime=1"),
        "referrals": count("SELECT SUM(referral_total) FROM users"),
        "pending_referrals": count("SELECT COUNT(*) FROM referral_claims WHERE credited=0"),
        "referrers": count("SELECT COUNT(*) FROM users WHERE referral_total>0"),
        "referral_days": count("SELECT SUM(referral_days) FROM users"),
        "milestones": count("SELECT COUNT(*) FROM milestone_claims"),
        "removal_queue": count("SELECT COUNT(*) FROM removals"),
        **payments.totals(conn),
    }
