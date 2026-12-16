"""Safe Telegram sending."""
from __future__ import annotations

import asyncio
import logging

from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter

from services import users
from services.context import App

log = logging.getLogger(__name__)


async def send(app: App, chat_id: int, text: str, **kwargs):
    """Send a message; return it, or None if Telegram refused."""
    for _ in range(3):
        try:
            return await app.bot.send_message(chat_id, text, **kwargs)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(exc.retry_after, 60))
        except TelegramForbiddenError:
            await app.db.execute("UPDATE users SET is_blocked=1 WHERE user_id=?", chat_id)
            return None
        except TelegramAPIError as exc:
            log.warning("send to %s failed: %s", chat_id, exc)
            return None
    return None


async def notify_admins(app: App, text: str, **kwargs) -> None:
    for admin_id in await app.db.run(users.admin_ids, app.config.admin_id):
        await send(app, admin_id, text, **kwargs)
