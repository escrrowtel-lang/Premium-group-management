"""Captcha for new group members: muted until they tap a button, else removed."""
from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatPermissions

from keyboards import user as kb
from services import messaging, milestones, users
from services.context import App
from utils.text import esc, render
from utils.timeutil import now_ts

log = logging.getLogger(__name__)

FULL = ChatPermissions(
    can_send_messages=True, can_send_audios=True, can_send_documents=True, can_send_photos=True,
    can_send_videos=True, can_send_video_notes=True, can_send_voice_notes=True,
    can_send_polls=True, can_send_other_messages=True, can_add_web_page_previews=True)


async def challenge(app: App, chat_id: int, user) -> None:
    def eligible(conn) -> bool:
        return not users.is_admin(conn, user.id, app.config.admin_id) \
            and not milestones.has_grant(conn, user.id, "captcha")

    if not await app.db.run(eligible):
        return
    try:
        await app.bot.restrict_chat_member(
            chat_id, user.id, permissions=ChatPermissions(can_send_messages=False))
    except TelegramAPIError as exc:
        log.warning("captcha: cannot restrict %s in %s: %s", user.id, chat_id, exc)
        return
    seconds = app.settings.number("captcha_timeout")
    text = render(app.settings.get("captcha_text"),
                  first_name=esc(user.first_name), seconds=seconds)
    sent = await messaging.send(app, chat_id, text, reply_markup=kb.markup(
        [[kb.cb("✅ I'm human", f"cap:{chat_id}:{user.id}")]]))
    if sent is None:
        await restore(app, chat_id, user.id)  # never leave someone muted without a button
        return
    await app.db.execute(
        "INSERT OR REPLACE INTO captcha_pending(user_id, chat_id, message_id, deadline) "
        "VALUES(?,?,?,?)", user.id, chat_id, sent.message_id, now_ts() + seconds)


async def restore(app: App, chat_id: int, user_id: int) -> None:
    permissions = FULL
    try:
        permissions = (await app.bot.get_chat(chat_id)).permissions or FULL
    except TelegramAPIError:
        pass
    try:
        await app.bot.restrict_chat_member(chat_id, user_id, permissions=permissions)
    except TelegramAPIError as exc:
        log.warning("captcha: cannot unmute %s in %s: %s", user_id, chat_id, exc)


async def verify(app: App, chat_id: int, user_id: int) -> bool:
    """True if this user had a pending challenge and passed it."""
    row = await app.db.one(
        "SELECT message_id FROM captcha_pending WHERE user_id=? AND chat_id=?", user_id, chat_id)
    if row is None:
        return False

    def done(conn) -> None:
        conn.execute("DELETE FROM captcha_pending WHERE user_id=? AND chat_id=?", (user_id, chat_id))
        conn.execute("INSERT OR IGNORE INTO grants(user_id, kind) VALUES(?, 'captcha')", (user_id,))

    await app.db.run(done)
    await restore(app, chat_id, user_id)
    if row["message_id"]:
        try:
            await app.bot.delete_message(chat_id, row["message_id"])
        except TelegramAPIError:
            pass
    return True


async def expire(app: App) -> None:
    """Remove people who did not verify in time (they may rejoin and retry)."""
    for row in await app.db.all(
            "SELECT * FROM captcha_pending WHERE deadline<=? LIMIT 50", now_ts()):
        uid, cid = row["user_id"], row["chat_id"]
        try:
            await app.bot.ban_chat_member(cid, uid)
            await app.bot.unban_chat_member(cid, uid, only_if_banned=True)
        except TelegramAPIError as exc:
            log.warning("captcha: cannot remove %s from %s: %s", uid, cid, exc)
        if row["message_id"]:
            try:
                await app.bot.delete_message(cid, row["message_id"])
            except TelegramAPIError:
                pass
        await app.db.execute("DELETE FROM captcha_pending WHERE user_id=? AND chat_id=?", uid, cid)
        await app.db.run(users.log, uid, "captcha_failed", str(cid))
