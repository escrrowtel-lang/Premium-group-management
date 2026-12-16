"""Periodic jobs. State lives in the database, so restarts lose nothing."""
from __future__ import annotations

import asyncio
import logging

from keyboards import user as kb
from services import access, messaging, stars, subscriptions
from services.context import App
from utils.timeutil import DAY, fmt_left, fmt_ts, now_ts

log = logging.getLogger(__name__)

INTERVAL = 30
RECONCILE_EVERY = 600


async def tick(app: App) -> None:
    now = now_ts()
    hours = [int(h) for h in app.settings.get("reminder_hours").split(",") if h]
    for user_id, expires_at in await app.db.run(subscriptions.due_reminders, hours, now):
        await messaging.send(
            app, user_id,
            f"⏰ Your premium access ends in {fmt_left(expires_at - now)} "
            f"({fmt_ts(expires_at)}).",
            reply_markup=kb.renew(),
        )
    chats = access.premium_chat_ids(app) if app.settings.flag("expiry_removal_enabled") else []
    for user_id in await app.db.run(subscriptions.expire_due, chats, now):
        await messaging.send(
            app, user_id, "⌛ Your premium access has expired.", reply_markup=kb.renew()
        )
    await access.process_removals(app)


async def cleanup(app: App) -> None:
    cutoff = now_ts() - app.settings.number("log_retention_days") * DAY
    await app.db.execute("DELETE FROM events WHERE created_at<?", cutoff)
    await app.db.execute("DELETE FROM reminders WHERE expires_at<?", now_ts() - DAY)


async def run(app: App) -> None:
    last_slow = 0
    while True:
        try:
            await tick(app)
            if now_ts() - last_slow >= RECONCILE_EVERY:
                last_slow = now_ts()
                await cleanup(app)
                await stars.reconcile(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("background job failed; retrying")
        await asyncio.sleep(INTERVAL)
