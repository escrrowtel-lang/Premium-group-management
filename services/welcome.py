"""Welcome dashboard and reward notifications."""
from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import EphemeralMessageParameters, InlineKeyboardMarkup, LabeledPrice

from keyboards import user as kb
from services import access, channels, messaging, payments, subscriptions, users
from services.context import App
from services.referrals import Credit
from utils.text import esc, referral_link, render, share_url
from utils.timeutil import now_ts


log = logging.getLogger(__name__)


async def share_target(app: App, user_id: int, chat_id: int | None = None) -> str:
    """The share-sheet URL: the chat's own link if possible, else the bot link."""
    cid = chat_id if chat_id is not None else access.chat_id(app, "main")
    link = await access.share_link(app, user_id, cid) if cid is not None else None
    link = link or referral_link(app.bot_username, user_id)
    return share_url(link, app.settings.get("share_text"))


async def invoice_links(app: App, user_id: int) -> list[tuple[str, str]] | None:
    """Payment links that open the Stars sheet directly, without pressing Start.

    None when there are too many offers for buttons in a group; the dashboard then
    sends people to the bot's catalog instead.
    """
    offers = await app.db.run(channels.offers)
    if len(offers) > 3:
        return None
    items = []
    for plan in offers:
        label = f"{plan['ctitle']} · {plan['title']}" if plan["channel_id"] else plan["title"]
        title = plan["ctitle"] if plan["channel_id"] else app.settings.get("invoice_title")
        order = payments.Order(user_id, plan["id"], plan["days"], plan["stars"], plan["channel_id"])
        try:
            url = await app.bot.create_invoice_link(
                title=title[:32],
                description=render(app.settings.get("invoice_description"), plan=label)[:255],
                payload=order.payload(),
                currency=payments.CURRENCY,
                prices=[LabeledPrice(label=plan["title"], amount=plan["stars"])],
                provider_token="",
            )
        except TelegramAPIError as exc:
            log.warning("cannot create invoice link: %s", exc)
            continue
        items.append((f"{app.settings.get('btn_pay_text')} · {label} {plan['stars']}⭐", url))
    return items


async def build(
    app: App, user_id: int, chat_id: int | None = None, in_group: bool = False
) -> tuple[str, InlineKeyboardMarkup]:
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
    share = await share_target(app, user_id, chat_id)
    start_url = None
    if in_group or not user["started_at"]:
        start_url = f"https://t.me/{app.bot_username}?start="
    pay_links = await invoice_links(app, user_id) if in_group else None
    return text, kb.welcome(s, share, start_url, pay_links)


async def send_dashboard(
    app: App, user_id: int, chat_id: int | None = None, share_chat: int | None = None
) -> bool:
    text, markup = await build(app, user_id, share_chat)
    message = await messaging.send(app, chat_id or user_id, text, reply_markup=markup)
    if message is not None:
        await app.db.execute("UPDATE users SET welcomed_at=? WHERE user_id=?", now_ts(), user_id)
    return message is not None


async def give_trial(app: App, user_id: int) -> bool:
    days = app.settings.number("trial_days")
    if not await access.channel_chat_ids(app):
        return False
    if await app.db.run(users.is_admin, user_id, app.config.admin_id):
        return False
    granted = await app.db.run(subscriptions.grant_trial, user_id, days)
    if granted:
        await app.db.run(users.log, user_id, "trial", f"{days} day(s)")
    return granted


async def send_trial_notice(app: App, chat_id: int) -> None:
    text = render(app.settings.get("trial_text"), days=app.settings.number("trial_days"))
    buttons = await access.premium_links(app)
    buttons.append(("▶️ Open bot", f"https://t.me/{app.bot_username}?start=welcome"))
    await messaging.send(app, chat_id, text, reply_markup=kb.links(buttons))


async def send_channel_trial_notice(app: App, chat_id: int, channel, minutes: int) -> None:
    text = render(app.settings.get("channel_trial_text"),
                  minutes=minutes, channel=esc(channel["title"]))
    await messaging.send(app, chat_id, text, reply_markup=kb.buy(channel["id"]))


async def group_notice(app: App, chat_id: int, user_id: int) -> None:
    """The full dashboard inside a group, visible only to this member."""
    text, markup = await build(app, user_id, chat_id, in_group=True)
    await messaging.send(
        app, chat_id, text, reply_markup=markup,
        ephemeral_message_parameters=EphemeralMessageParameters(receiver_user_id=user_id),
    )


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
