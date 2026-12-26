"""Periodic jobs. State lives in the database, so restarts lose nothing."""
from __future__ import annotations

import asyncio
import logging

from keyboards import user as kb
from services import access, captcha, channels, messaging, stars, subscriptions
from services.context import App
from utils.text import esc, render
from utils.timeutil import DAY, fmt_left, fmt_ts, now_ts

log = logging.getLogger(__name__)

INTERVAL = 15  # short, so minute-long trials end close to on time
RECONCILE_EVERY = 600


async def tick(app: App) -> None:
    now = now_ts()
    remove = app.settings.flag("expiry_removal_enabled")
    hours = [int(h) for h in app.settings.get("reminder_hours").split(",") if h]

    for user_id, expires_at in await app.db.run(subscriptions.due_reminders, hours, now):
        await messaging.send(
            app, user_id,
            f"⏰ Your premium access ends in {fmt_left(expires_at - now)} "
            f"({fmt_ts(expires_at)}).",
            reply_markup=kb.renew(),
        )
    for user_id, channel_id, expires_at, title in await app.db.run(
            channels.due_reminders, hours, now):
        await messaging.send(
            app, user_id,
            f"⏰ Your access to <b>{esc(title)}</b> ends in {fmt_left(expires_at - now)} "
            f"({fmt_ts(expires_at)}).",
            reply_markup=kb.buy(channel_id),
        )

    chats = await access.channel_chat_ids(app) if remove else []
    expired = await app.db.run(subscriptions.expire_due, chats, now)
    if expired:
        text = render(app.settings.get("expired_text"), chats=esc(await access.channel_titles(app)))
        markup = kb.renew()
        markup.inline_keyboard += [
            [kb.link(f"↩️ Join {label} again", url)] for label, url in await access.premium_links(app)
        ]
        for user_id in expired:
            await messaging.send(app, user_id, text, reply_markup=markup)

    for user_id, channel_id, was_trial, title in await app.db.run(
            channels.expire_due, remove, now):
        key = "trial_end_text" if was_trial else "channel_expired_text"
        await messaging.send(
            app, user_id, render(app.settings.get(key), channel=esc(title)),
            reply_markup=kb.buy(channel_id),
        )
    await access.process_removals(app)
    await captcha.expire(app)


async def cleanup(app: App) -> None:
    cutoff = now_ts() - app.settings.number("log_retention_days") * DAY
    await app.db.execute("DELETE FROM events WHERE created_at<?", cutoff)
    await app.db.execute("DELETE FROM reminders WHERE expires_at<?", now_ts() - DAY)
    await app.db.execute("DELETE FROM channel_reminders WHERE expires_at<?", now_ts() - DAY)
    await app.db.execute("DELETE FROM trial_requests WHERE created_at<?", now_ts() - DAY)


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
