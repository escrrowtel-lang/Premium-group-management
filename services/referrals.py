"""Referral validation and crediting.

A referral is credited at most once per invited account (``referred_id`` is the
primary key), only for accounts new to the bot, and, when membership is
required, only after Telegram confirms that the account joined the main group.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from services import milestones, subscriptions
from utils.timeutil import now_ts


@dataclass
class Credit:
    referrer_id: int
    progress: int
    target: int
    days_added: int
    total: int
    unlocked: list = field(default_factory=list)


def register(
    conn: sqlite3.Connection,
    referrer_id: int,
    referred_id: int,
    is_member: bool | None,
    *,
    via_chat_link: bool = False,
) -> str:
    """Record a pending claim. Call BEFORE marking the invited user as started.

    ``is_member`` is None when membership could not be checked.
    """
    if referrer_id == referred_id:
        return "self"
    referrer = conn.execute(
        "SELECT is_banned FROM users WHERE user_id=?", (referrer_id,)
    ).fetchone()
    if referrer is None or referrer["is_banned"]:
        return "invalid_referrer"
    if conn.execute(
        "SELECT 1 FROM referral_claims WHERE referred_id=?", (referred_id,)
    ).fetchone():
        return "duplicate"
    referred = conn.execute(
        "SELECT started_at, member_since FROM users WHERE user_id=?", (referred_id,)
    ).fetchone()
    # For a chat link, "new" means new to the chat; having used the bot is fine.
    if referred is not None and (
        referred["member_since"] or (referred["started_at"] and not via_chat_link)
    ):
        return "not_new"
    if is_member:
        return "already_member"
    conn.execute(
        "INSERT INTO referral_claims(referred_id, referrer_id, seen_absent) VALUES(?,?,?)",
        (referred_id, referrer_id, 1 if is_member is False else 0),
    )
    return "pending"


def confirm(
    conn: sqlite3.Connection,
    referred_id: int,
    target: int,
    reward_days: int,
    *,
    need_seen_absent: bool = False,
    now: int | None = None,
) -> Credit | None:
    """Credit a pending claim exactly once and apply any rewards."""
    now = now or now_ts()
    claim = conn.execute(
        "SELECT * FROM referral_claims WHERE referred_id=? AND credited=0", (referred_id,)
    ).fetchone()
    if claim is None or (need_seen_absent and not claim["seen_absent"]):
        return None
    referrer_id = claim["referrer_id"]
    referrer = conn.execute(
        "SELECT referral_progress, is_banned FROM users WHERE user_id=?", (referrer_id,)
    ).fetchone()
    if referrer is None or referrer["is_banned"]:
        return None
    conn.execute("UPDATE referral_claims SET credited=1 WHERE referred_id=?", (referred_id,))

    target = max(1, target)
    progress = referrer["referral_progress"] + 1
    rewards, progress = divmod(progress, target)
    days = rewards * reward_days
    conn.execute(
        "UPDATE users SET referral_total=referral_total+1, referral_progress=?, "
        "referral_days=referral_days+? WHERE user_id=?",
        (progress, days, referrer_id),
    )
    if days:
        subscriptions.add_days(conn, referrer_id, days, now)
    unlocked = milestones.unlock(conn, referrer_id, now)
    total = conn.execute(
        "SELECT referral_total FROM users WHERE user_id=?", (referrer_id,)
    ).fetchone()[0]
    return Credit(referrer_id, progress, target, days, total, unlocked)
