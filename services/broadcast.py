from __future__ import annotations

import asyncio
import logging

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter

from services import messaging
from services.context import App

log = logging.getLogger(__name__)

AUDIENCES = {
    "all": "",
    "active": " AND user_id IN (SELECT user_id FROM subscriptions WHERE status='active')",
    "inactive": " AND user_id NOT IN (SELECT user_id FROM subscriptions WHERE status='active')",
}


async def recipients(app: App, audience: str) -> list[int]:
    sql = (
        "SELECT user_id FROM users WHERE started_at IS NOT NULL AND is_banned=0 "
        "AND is_blocked=0" + AUDIENCES[audience]
    )
    return [r[0] for r in await app.db.all(sql)]


async def run(app: App, admin_id: int, from_chat: int, message_id: int, audience: str) -> None:
    sent = failed = 0
    for user_id in await recipients(app, audience):
        for _ in range(3):
            try:
                await app.bot.copy_message(user_id, from_chat, message_id)
                sent += 1
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
                continue
            except TelegramForbiddenError:
                await app.db.execute("UPDATE users SET is_blocked=1 WHERE user_id=?", user_id)
                failed += 1
            except TelegramAPIError as exc:
                log.warning("broadcast to %s failed: %s", user_id, exc)
                failed += 1
            break
        else:
            failed += 1
        await asyncio.sleep(0.05)  # stay under Telegram's rate limit
    await messaging.send(app, admin_id, f"📣 Broadcast finished. Sent: {sent}, failed: {failed}.")
