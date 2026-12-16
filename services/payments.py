"""Telegram Stars payment rules and bookkeeping (no Telegram calls here)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from services import subscriptions, users
from utils.timeutil import now_ts

CURRENCY = "XTR"


@dataclass(frozen=True)
class Order:
    user_id: int
    plan_id: int
    days: int
    stars: int

    def payload(self) -> str:
        return f"sub|{self.user_id}|{self.plan_id}|{self.days}|{self.stars}"

    @staticmethod
    def parse(payload: str) -> "Order | None":
        parts = (payload or "").split("|")
        if len(parts) != 5 or parts[0] != "sub":
            return None
        try:
            return Order(*(int(p) for p in parts[1:]))
        except ValueError:
            return None


def check_pre_checkout(
    conn: sqlite3.Connection, user_id: int, currency: str, amount: int, payload: str
) -> str | None:
    """Return None to approve, otherwise the message shown to the buyer."""
    order = Order.parse(payload)
    if order is None or currency != CURRENCY:
        return "This invoice is not valid."
    if order.user_id != user_id:
        return "This invoice was created for another account. Use /buy."
    user = users.get(conn, user_id)
    if user is None or user["is_banned"]:
        return "You cannot make purchases with this bot."
    plan = conn.execute("SELECT * FROM plans WHERE id=?", (order.plan_id,)).fetchone()
    if (
        plan is None or not plan["enabled"] or plan["stars"] != amount
        or order.stars != amount or plan["days"] != order.days
    ):
        return "This offer has changed. Please use /buy again."
    sub = subscriptions.get(conn, user_id)
    if sub is not None and sub["is_lifetime"]:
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
    users_row = users.get(conn, user_id)
    if users_row is None:
        users.upsert(conn, user_id, None, "")
    order = Order.parse(payload)
    valid = order is not None and order.user_id == user_id and order.stars == stars
    title = "Unknown"
    if valid:
        plan = conn.execute("SELECT title FROM plans WHERE id=?", (order.plan_id,)).fetchone()
        title = plan["title"] if plan else ("Lifetime" if order.days == 0 else f"{order.days} days")
    conn.execute(
        "INSERT INTO payments(telegram_charge_id, provider_charge_id, user_id, plan_title, "
        "days, stars, status, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (charge_id, provider_charge_id, user_id, title, order.days if valid else 0, stars,
         "paid" if valid else "unmatched", now),
    )
    users.log(conn, user_id, "payment", f"{stars} XTR, {title}")
    if not valid:
        return "unmatched"
    if order.days == 0:
        subscriptions.set_lifetime(conn, user_id, now)
    else:
        subscriptions.add_days(conn, user_id, order.days, now)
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
    if row["status"] == "paid":
        if row["days"] == 0:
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
