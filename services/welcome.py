"""Welcome dashboard and reward notifications."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from keyboards import user as kb
from services import access, messaging, subscriptions
from services.context import App
from services.referrals import Credit
from utils.text import esc, referral_link, render, share_url
from utils.timeutil import now_ts


async def build(app: App, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    def load(conn):
        return (
            conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone(),
            subscriptions.get(conn, user_id),
        )

    user, sub = await app.db.run(load)
    s = app.settings
    text = render(
        s.get("welcome_text"),
        first_name=esc(user["first_name"]),
        status=subscriptions.describe(sub),
        progress=user["referral_progress"],
        target=s.number("referral_target"),
        reward_days=s.number("referral_reward_days"),
        total_referrals=user["referral_total"],
    )
    share = share_url(referral_link(app.bot_username, user_id), s.get("share_text"))
    start_url = None if user["started_at"] else f"https://t.me/{app.bot_username}?start="
    return text, kb.welcome(s, share, start_url)


async def send_dashboard(app: App, user_id: int, chat_id: int | None = None) -> bool:
    text, markup = await build(app, user_id)
    message = await messaging.send(app, chat_id or user_id, text, reply_markup=markup)
    if message is not None:
        await app.db.execute("UPDATE users SET welcomed_at=? WHERE user_id=?", now_ts(), user_id)
    return message is not None


async def announce_milestones(app: App, user_id: int, unlocked: list) -> None:
    for m in unlocked:
        text = m["message"] or "🏆 Referral milestone reached!"
        buttons = []
        if m["reward_type"] == "advanced_group":
            url = m["invite_link"] or await access.invite_link(app, "advanced")
            if url:
                buttons.append(("Join Advanced Group", url))
        elif m["invite_link"]:
            buttons.append(("Open reward", m["invite_link"]))
        if m["extra_days"] or m["reward_type"] == "lifetime":
            buttons.extend(await access.premium_links(app))
        await messaging.send(app, user_id, text, reply_markup=kb.links(buttons))


async def announce_credit(app: App, credit: Credit) -> None:
    text = (
        f"🎉 New successful referral!\nProgress: <b>{credit.progress}/{credit.target}</b>"
        f" · Total: {credit.total}"
    )
    markup = None
    if credit.days_added:
        text += f"\n\n✅ Reward earned: <b>{credit.days_added} day(s)</b> of premium added."
        markup = kb.links(await access.premium_links(app))
    await messaging.send(app, credit.referrer_id, text, reply_markup=markup)
    await announce_milestones(app, credit.referrer_id, credit.unlocked)
