"""Membership events.

Telegram sends ``chat_member`` updates to every bot that administers a chat, no
matter who approved the join (a person, another auto-accept bot, or a link).
That is how this bot learns about accepted members without any integration.
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatJoinRequest, ChatMemberUpdated

from keyboards import user as kb
from keyboards.admin import cb, markup
from services import access, captcha, channels, messaging, referrals, users, welcome
from services.context import App
from utils.text import esc, parse_ref, render
from utils.timeutil import DAY, now_ts

log = logging.getLogger(__name__)


def _present(member) -> bool:
    if member.status in ("creator", "administrator", "member"):
        return True
    return member.status == "restricted" and bool(member.is_member)


async def _public_prompt(app: App, chat_id: int, first_name: str) -> None:
    dest = app.settings.get("welcome_dest_chat_id")
    target = int(dest) if dest.lstrip("-").isdigit() else chat_id
    text = render(app.settings.get("public_prompt_text"), first_name=esc(first_name))
    sent = await messaging.send(app, target, text, reply_markup=kb.links(
        [("Open my dashboard", f"https://t.me/{app.bot_username}?start=welcome")]))
    if sent is None:
        return

    async def delete_later() -> None:
        await asyncio.sleep(app.settings.number("public_prompt_delete_seconds"))
        try:
            await app.bot.delete_message(target, sent.message_id)
        except TelegramAPIError:
            pass

    app.spawn(delete_later())


def _sharer(app: App, link) -> int | None:
    """Who owns the share link used, if it is one this bot made."""
    if link is None or link.creator.id != app.bot.id:
        return None
    return parse_ref(link.name)


async def _share_used(app: App, referrer_id: int, friend) -> None:
    """A friend asked to join through someone's share link."""
    s = app.settings
    if not s.flag("referral_enabled"):
        return

    def work(conn):
        users.upsert(conn, friend.id, friend.username, friend.first_name)
        referrals.register(conn, referrer_id, friend.id, False, via_chat_link=True)
        if not s.flag("referral_count_on_request"):
            return None
        return referrals.confirm(
            conn, friend.id, s.number("referral_target"), s.number("referral_reward_days"))

    credit = await app.db.run(work)
    if credit:
        await welcome.announce_credit(app, credit)


async def on_member(event: ChatMemberUpdated, app: App) -> None:
    member = event.new_chat_member.user
    role, channel = await access.classify(app, event.chat.id)
    if member.is_bot or role is None:
        return
    was, is_now = _present(event.old_chat_member), _present(event.new_chat_member)
    if was and not is_now:
        # Remember past members so leaving and rejoining never counts as a share.
        await app.db.execute(
            "UPDATE users SET member_since=COALESCE(member_since, ?) WHERE user_id=?",
            now_ts(), member.id)
    if was and not is_now:
        await app.db.execute(
            "DELETE FROM captcha_pending WHERE user_id=? AND chat_id=?", member.id, event.chat.id)
    if was or not is_now:
        return
    s = app.settings
    referrer = _sharer(app, event.invite_link)
    if referrer is not None and role != "advanced":
        await _share_used(app, referrer, member)

    def work(conn):
        row = users.upsert(conn, member.id, member.username, member.first_name)
        credit = None
        if role != "advanced":
            credit = referrals.confirm(
                conn, member.id, s.number("referral_target"), s.number("referral_reward_days")
            ) if s.flag("referral_enabled") else None
            conn.execute(
                "UPDATE users SET member_since=COALESCE(member_since, ?) WHERE user_id=?",
                (now_ts(), member.id),
            )
        users.log(conn, member.id, "joined", role)
        return row, credit

    row, credit = await app.db.run(work)
    if credit:
        await welcome.announce_credit(app, credit)

    if role == "advanced" or row["is_banned"]:
        return
    if (role == "main" and event.chat.type in ("group", "supergroup")
            and s.flag("captcha_enabled")):
        await captcha.challenge(app, event.chat.id, member)
    if role == "channel":
        minutes = await app.db.run(channels.trial_claim, member.id, channel["id"])
        if minutes:
            await welcome.send_channel_trial_notice(app, member.id, channel, minutes)
    if await welcome.give_trial(app, member.id) and row["started_at"]:
        await welcome.send_trial_notice(app, member.id)
    if event.chat.type in ("group", "supergroup") and s.flag("group_private_welcome"):
        await welcome.group_notice(app, event.chat.id, member.id)

    welcomes = role == "main" or (
        role == "channel" and event.chat.type == "channel" and s.flag("welcome_on_channel_join"))
    if not welcomes:
        return
    if row["welcomed_at"] and now_ts() - row["welcomed_at"] < DAY:
        return
    # Telegram only allows a private message to users who started the bot.
    if row["started_at"] and await welcome.send_dashboard(app, member.id, share_chat=event.chat.id):
        return
    if s.flag("public_prompt_enabled"):
        await _public_prompt(app, event.chat.id, member.first_name)


async def on_join_request(event: ChatJoinRequest, app: App) -> None:
    """Message the requester at once, then approve where they are entitled.

    Telegram lets a bot write to ``user_chat_id`` for 5 minutes, only while the
    request is still pending, so the message goes out before any decision.
    Paid-channel requests are decided only for this bot's own links. Someone who
    has not paid is left pending and approved automatically after payment.
    Advanced group requests are never touched: the admin handles them.
    """
    role, channel = await access.classify(app, event.chat.id)
    if role in (None, "advanced"):
        return
    user = event.from_user
    row = await app.db.run(users.upsert, user.id, user.username, user.first_name)
    s = app.settings
    referrer = _sharer(app, event.invite_link)
    if referrer is not None:
        await _share_used(app, referrer, user)
    own_link = event.invite_link is not None and event.invite_link.creator.id == app.bot.id
    banned = bool(row["is_banned"])
    notify = s.flag("dm_on_request") and not banned
    trial = not banned and await welcome.give_trial(app, user.id)
    minutes = None
    if role == "channel" and own_link and not banned:
        minutes = await app.db.run(channels.trial_claim, user.id, channel["id"])
    try:
        if role == "main":
            if notify:
                await welcome.send_dashboard(app, user.id, event.user_chat_id, event.chat.id)
                if trial:
                    await welcome.send_trial_notice(app, event.user_chat_id)
            if s.flag("approve_main_requests") and not banned:
                await app.bot.approve_chat_join_request(event.chat.id, user.id)
        elif banned:
            if own_link:
                await app.bot.decline_chat_join_request(event.chat.id, user.id)
        elif await access.entitled_channel(app, user.id, channel["id"]):
            if minutes:
                await welcome.send_channel_trial_notice(
                    app, event.user_chat_id, channel, minutes)
            elif trial and notify:
                await welcome.send_trial_notice(app, event.user_chat_id)
            if own_link:
                await app.bot.approve_chat_join_request(event.chat.id, user.id)
        elif notify:
            await _request_notice(app, event, channel)
    except TelegramAPIError as exc:
        log.warning("join request in %s failed: %s", event.chat.id, exc)


async def _request_notice(app: App, event: ChatJoinRequest, channel) -> None:
    text = render(app.settings.get("request_pay_text"), chat=esc(channel["title"]))
    await messaging.send(app, event.user_chat_id, text, reply_markup=kb.links(
        [("⭐ Buy access", f"https://t.me/{app.bot_username}?start=ch_{channel['id']}")]))


async def on_bot_status(event: ChatMemberUpdated, app: App) -> None:
    chat = event.chat
    if chat.type == "private":
        blocked = 1 if event.new_chat_member.status == "kicked" else 0
        await app.db.execute("UPDATE users SET is_blocked=? WHERE user_id=?", blocked, chat.id)
        return
    if event.new_chat_member.status != "administrator":
        return
    if not await app.db.run(users.is_admin, event.from_user.id, app.config.admin_id):
        return
    rows = [[cb("Use as new Paid channel", f"a:role:channel:{chat.id}")]]
    rows += [[cb(f"Use as {label}", f"a:role:{role}:{chat.id}")]
             for role, (_, _, label) in access.ROLES.items()]
    await messaging.send(
        app, event.from_user.id,
        f"I am now an admin in <b>{esc(chat.title)}</b> (<code>{chat.id}</code>).\n"
        "What should this chat be?", reply_markup=markup(rows),
    )


def build_router() -> Router:
    router = Router(name="membership")
    router.chat_member.register(on_member)
    router.chat_join_request.register(on_join_request)
    router.my_chat_member.register(on_bot_status)
    return router
