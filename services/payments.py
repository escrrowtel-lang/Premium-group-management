"""Telegram Stars payment rules and bookkeeping (no Telegram calls here)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from services import channels, subscriptions, users
from utils.timeutil import now_ts

CURRENCY = "XTR"


@dataclass(frozen=True)
class Order:
    user_id: int
    plan_id: int
    days: int
    stars: int
    channel_id: int = 0  # 0 = All access

    def payload(self) -> str:
        return f"sub|{self.user_id}|{self.plan_id}|{self.days}|{self.stars}|{self.channel_id}"

    @staticmethod
    def parse(payload: str) -> "Order | None":
        parts = (payload or "").split("|")
        if len(parts) not in (5, 6) or parts[0] != "sub":
            return None
        try:
            return Order(*(int(p) for p in parts[1:]))
        except ValueError:
            return None


@dataclass(frozen=True)
class PostOrder:
    user_id: int
    post_id: int
    stars: int

    def payload(self) -> str:
        return f"post|{self.user_id}|{self.post_id}|{self.stars}"

    @staticmethod
    def parse(payload: str) -> "PostOrder | None":
        parts = (payload or "").split("|")
        if len(parts) != 4 or parts[0] != "post":
            return None
        try:
            return PostOrder(*(int(p) for p in parts[1:]))
        except ValueError:
            return None


def known_payload(payload: str) -> bool:
    return Order.parse(payload) is not None or PostOrder.parse(payload) is not None


def _check_post(conn: sqlite3.Connection, user_id: int, amount: int, order: "PostOrder") -> str | None:
    post = conn.execute("SELECT * FROM paid_posts WHERE id=?", (order.post_id,)).fetchone()
    if (post is None or not post["enabled"] or post["message_id"] is None
            or post["stars"] != amount or order.stars != amount):
        return "This offer has changed. Please open the link again."
    if conn.execute("SELECT 1 FROM post_unlocks WHERE user_id=? AND post_id=?",
                    (user_id, order.post_id)).fetchone():
        return "You have already unlocked this post."
    return None


def check_pre_checkout(
    conn: sqlite3.Connection, user_id: int, currency: str, amount: int, payload: str
) -> str | None:
    """Return None to approve, otherwise the message shown to the buyer."""
    post_order = PostOrder.parse(payload)
    order = Order.parse(payload)
    if (order is None and post_order is None) or currency != CURRENCY:
        return "This invoice is not valid."
    buyer = post_order or order
    if buyer.user_id != user_id:
        return "This invoice was created for another account. Use /buy."
    user = users.get(conn, user_id)
    if user is None or user["is_banned"]:
        return "You cannot make purchases with this bot."
    if post_order is not None:
        return _check_post(conn, user_id, amount, post_order)
    plan = conn.execute("SELECT * FROM plans WHERE id=?", (order.plan_id,)).fetchone()
    if (
        plan is None or not plan["enabled"] or plan["stars"] != amount
        or order.stars != amount or plan["days"] != order.days
        or plan["channel_id"] != order.channel_id
    ):
        return "This offer has changed. Please use /buy again."
    if order.channel_id:
        channel = channels.get(conn, order.channel_id)
        if channel is None or not channel["enabled"] or channel["chat_id"] is None:
            return "This channel is not available right now."
        held = channels.sub(conn, user_id, order.channel_id)
    else:
        held = subscriptions.get(conn, user_id)
    glob = subscriptions.get(conn, user_id)
    if (held is not None and held["is_lifetime"]) or (glob is not None and glob["is_lifetime"]):
        return "You already have lifetime access."
    return None


def apply_payment(
    conn: sqlite3.Connection,
    *,
    charge_id: str,
    provider_charge_id: str,
    user_id: int,
    stars: int,
    payload: str,
    now: int | None = None,
) -> str:
    """Record a successful payment and grant access atomically.

    Returns "applied", "duplicate" or "unmatched". The unique charge ID makes
    this safe to call any number of times for the same payment.
    """
    now = now or now_ts()
    if conn.execute(
        "SELECT 1 FROM payments WHERE telegram_charge_id=?", (charge_id,)
    ).fetchone():
        return "duplicate"
    if users.get(conn, user_id) is None:
        users.upsert(conn, user_id, None, "")
    post_order = PostOrder.parse(payload)
    if post_order is not None:
        return _apply_post(conn, charge_id, provider_charge_id, user_id, stars, post_order, now)
    order = Order.parse(payload)
    channel = channels.get(conn, order.channel_id) if order and order.channel_id else None
    valid = (order is not None and order.user_id == user_id and order.stars == stars
             and (order.channel_id == 0 or channel is not None))
    title = "Unknown"
    if valid:
        plan = conn.execute("SELECT title FROM plans WHERE id=?", (order.plan_id,)).fetchone()
        title = plan["title"] if plan else ("Lifetime" if order.days == 0 else f"{order.days} days")
        title = f"{channel['title']} · {title}" if channel else f"All access · {title}"
    conn.execute(
        "INSERT INTO payments(telegram_charge_id, provider_charge_id, user_id, plan_title, "
        "days, stars, status, created_at, channel_id) VALUES(?,?,?,?,?,?,?,?,?)",
        (charge_id, provider_charge_id, user_id, title, order.days if valid else 0, stars,
         "paid" if valid else "unmatched", now, order.channel_id if valid else 0),
    )
    users.log(conn, user_id, "payment", f"{stars} XTR, {title}")
    if not valid:
        return "unmatched"
    if order.channel_id:
        if order.days == 0:
            channels.set_lifetime(conn, user_id, order.channel_id, now)
        else:
            channels.add_days(conn, user_id, order.channel_id, order.days, now)
    elif order.days == 0:
        subscriptions.set_lifetime(conn, user_id, now)
    else:
        subscriptions.add_days(conn, user_id, order.days, now)
    return "applied"


def _apply_post(conn, charge_id, provider_charge_id, user_id, stars, order, now) -> str:
    post = conn.execute("SELECT * FROM paid_posts WHERE id=?", (order.post_id,)).fetchone()
    valid = post is not None and order.user_id == user_id and order.stars == stars
    title = f"Post: {post['title']}" if valid else "Unknown post"
    conn.execute(
        "INSERT INTO payments(telegram_charge_id, provider_charge_id, user_id, plan_title, "
        "days, stars, status, created_at, post_id) VALUES(?,?,?,?,?,?,?,?,?)",
        (charge_id, provider_charge_id, user_id, title, 0, stars,
         "paid" if valid else "unmatched", now, order.post_id if valid else 0))
    users.log(conn, user_id, "payment", f"{stars} XTR, {title}")
    if not valid:
        return "unmatched"
    conn.execute("INSERT OR IGNORE INTO post_unlocks(user_id, post_id) VALUES(?,?)",
                 (user_id, order.post_id))
    return "applied"


def mark_refunded(conn: sqlite3.Connection, charge_id: str, now: int | None = None) -> sqlite3.Row | None:
    """Mark refunded and take back the purchased access, once."""
    now = now or now_ts()
    row = conn.execute(
        "SELECT * FROM payments WHERE telegram_charge_id=? AND status!='refunded'", (charge_id,)
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE payments SET status='refunded', refunded_at=? WHERE id=?", (now, row["id"])
    )
    if row["status"] == "paid" and row["post_id"]:
        conn.execute("DELETE FROM post_unlocks WHERE user_id=? AND post_id=?",
                     (row["user_id"], row["post_id"]))
    elif row["status"] == "paid":
        if row["channel_id"]:
            if row["days"] == 0:
                channels.clear_lifetime(conn, row["user_id"], row["channel_id"], now)
            else:
                channels.remove_days(conn, row["user_id"], row["channel_id"], row["days"], now)
        elif row["days"] == 0:
            subscriptions.clear_lifetime(conn, row["user_id"], now)
        else:
            subscriptions.remove_days(conn, row["user_id"], row["days"], now)
    users.log(conn, row["user_id"], "refund", f"{row['stars']} XTR")
    return row


def totals(conn: sqlite3.Connection) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status!='refunded' THEN stars END),0), "
        "COUNT(CASE WHEN status!='refunded' THEN 1 END), "
        "COUNT(CASE WHEN status='refunded' THEN 1 END), "
        "COALESCE(SUM(CASE WHEN status='refunded' THEN stars END),0) FROM payments"
    ).fetchone()
    return {"earned": row[0], "payments": row[1], "refunds": row[2], "refunded_stars": row[3]}
