"""Paid posts: one locked message sold for Stars."""
from __future__ import annotations

import logging
import sqlite3

from aiogram.exceptions import TelegramAPIError

from services import messaging, subscriptions, users
from services.context import App

log = logging.getLogger(__name__)


def get(conn: sqlite3.Connection, post_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM paid_posts WHERE id=?", (post_id,)).fetchone()


def has_access(conn: sqlite3.Connection, user_id: int, post: sqlite3.Row, owner_id: int) -> bool:
    if users.is_admin(conn, user_id, owner_id):
        return True
    if conn.execute("SELECT 1 FROM post_unlocks WHERE user_id=? AND post_id=?",
                    (user_id, post["id"])).fetchone():
        return True
    return bool(post["subs_free"]) and subscriptions.is_active(subscriptions.get(conn, user_id))


def sales(conn: sqlite3.Connection, post_id: int) -> tuple[int, int]:
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(stars),0) FROM payments "
        "WHERE post_id=? AND status='paid'", (post_id,)).fetchone()
    return row[0], row[1]


async def deliver(app: App, user_id: int, post_id: int) -> bool:
    """Copy the locked message to the buyer, optionally blocking forwarding/saving."""
    post = await app.db.run(get, post_id)
    if post is None or post["message_id"] is None:
        return False
    try:
        await app.bot.copy_message(
            chat_id=user_id, from_chat_id=post["from_chat_id"], message_id=post["message_id"],
            protect_content=bool(post["protect"]))
    except TelegramAPIError as exc:
        log.warning("cannot deliver post %s to %s: %s", post_id, user_id, exc)
        await messaging.send(
            app, user_id, "⚠️ I couldn't send the content right now. The admin has been told. "
                          "Your purchase is saved: open the same link again to get it.")
        await messaging.notify_admins(
            app, f"⚠️ Could not deliver paid post #{post_id} to <code>{user_id}</code>. "
                 "Check that the content message still exists in your chat with the bot.")
        return False
    return True
