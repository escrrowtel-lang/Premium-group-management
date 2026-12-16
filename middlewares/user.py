"""Records private-chat users, enforces bans and maintenance, throttles taps."""
from __future__ import annotations

import time

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

from services import users


class UserMiddleware(BaseMiddleware):
    def __init__(self, min_interval: float = 0.4):
        self.min_interval = min_interval
        self._last: dict[int, float] = {}

    async def __call__(self, handler, event, data):
        user = event.from_user
        message = event if isinstance(event, Message) else event.message
        if user is None or user.is_bot or message is None or message.chat.type != "private":
            return await handler(event, data)

        # Money events must always be recorded, whatever the user's state.
        if isinstance(event, Message) and (event.successful_payment or event.refunded_payment):
            return await handler(event, data)

        app = data["app"]

        def load(conn):
            row = users.upsert(conn, user.id, user.username, user.first_name)
            if row["is_blocked"]:
                conn.execute("UPDATE users SET is_blocked=0 WHERE user_id=?", (user.id,))
            return row, users.is_admin(conn, user.id, app.config.admin_id)

        row, admin = await app.db.run(load)
        data["user_row"], data["is_admin"] = row, admin
        if not admin:
            if isinstance(event, CallbackQuery):
                now = time.monotonic()
                if now - self._last.get(user.id, 0) < self.min_interval:
                    return await event.answer("Slow down a little 🙂")
                if len(self._last) > 10000:
                    self._last.clear()
                self._last[user.id] = now
            blocked = None
            if row["is_banned"]:
                blocked = "🚫 You are banned from using this bot."
            elif not app.settings.flag("bot_enabled"):
                blocked = app.settings.get("maintenance_text")
            if blocked:
                if isinstance(event, CallbackQuery):
                    return await event.answer(blocked[:200], show_alert=True)
                return await event.answer(blocked, parse_mode=None)
        return await handler(event, data)
