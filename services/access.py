"""Chats: resolution, membership checks, invite links and removal."""
from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError

from services import milestones, subscriptions, users
from services.context import App
from utils.timeutil import now_ts

log = logging.getLogger(__name__)

# role -> (chat id setting, static link setting, label)
ROLES = {
    "main": ("main_chat_id", "main_invite_link", "Main group"),
    "premium_group": ("premium_group_id", "premium_group_link", "Premium group"),
    "premium_channel": ("premium_channel_id", "premium_channel_link", "Premium channel"),
    "advanced": ("advanced_group_id", "advanced_group_link", "Advanced group"),
}
PREMIUM_ROLES = ("premium_group", "premium_channel")
LINK_NAME = "premium-bot"
SHARE_PREFIX = "ref_"


def chat_id(app: App, role: str) -> int | None:
    """Numeric chat ID for a role. @usernames are resolved when saved."""
    raw = app.settings.get(ROLES[role][0])
    return int(raw) if raw.lstrip("-").isdigit() else None


def role_of(app: App, cid: int) -> str | None:
    return next((role for role in ROLES if chat_id(app, role) == cid), None)


def premium_chat_ids(app: App) -> list[int]:
    return [c for c in (chat_id(app, r) for r in PREMIUM_ROLES) if c is not None]


async def is_member(app: App, cid: int, user_id: int) -> bool | None:
    """True/False, or None when Telegram would not tell us."""
    try:
        member = await app.bot.get_chat_member(cid, user_id)
    except TelegramAPIError as exc:
        log.warning("membership check failed in %s: %s", cid, exc)
        return None
    if member.status in ("creator", "administrator", "member"):
        return True
    if member.status == "restricted":
        return bool(member.is_member)
    return False


async def invite_link(app: App, role: str) -> str | None:
    """A join-request link made by the bot, else the admin's static link.

    Join requests through the bot's link are approved only for entitled users,
    so sharing the link does not share access.
    """
    cid = chat_id(app, role)
    # The advanced group uses only the admin's own link; the bot never creates one.
    if cid is not None and role != "advanced":
        key = f"link_cache:{cid}"
        cached = app.settings.get(key)
        if cached:
            return cached
        try:
            link = await app.bot.create_chat_invite_link(
                cid, name=LINK_NAME, creates_join_request=True
            )
        except TelegramAPIError as exc:
            log.warning("cannot create invite link for %s: %s", cid, exc)
        else:
            await app.settings.set(key, link.invite_link)
            return link.invite_link
    return app.settings.get(ROLES[role][1]) or None


async def share_link(app: App, user_id: int, cid: int) -> str | None:
    """This member's own join-request link to a chat, or None if not possible."""
    row = await app.db.one(
        "SELECT link FROM share_links WHERE user_id=? AND chat_id=?", user_id, cid)
    if row:
        return row["link"]
    try:
        link = await app.bot.create_chat_invite_link(
            cid, name=f"{SHARE_PREFIX}{user_id}", creates_join_request=True)
    except TelegramAPIError as exc:
        log.warning("cannot create share link for %s: %s", cid, exc)
        return None
    await app.db.execute(
        "INSERT OR REPLACE INTO share_links(user_id, chat_id, link) VALUES(?,?,?)",
        user_id, cid, link.invite_link)
    return link.invite_link


async def premium_links(app: App) -> list[tuple[str, str]]:
    links = []
    for role in PREMIUM_ROLES:
        url = await invite_link(app, role)
        if url:
            links.append((ROLES[role][2], url))
    return links


async def chat_titles(app: App, chat_ids: list[int]) -> str:
    titles = []
    for cid in chat_ids:
        try:
            titles.append((await app.bot.get_chat(cid)).title or str(cid))
        except TelegramAPIError as exc:
            log.warning("cannot read chat %s: %s", cid, exc)
    return ", ".join(titles) or "Premium"


async def entitled(app: App, user_id: int, role: str) -> bool:
    def check(conn) -> bool:
        if users.is_admin(conn, user_id, app.config.admin_id):
            return True
        user = users.get(conn, user_id)
        if user is None or user["is_banned"]:
            return False
        if role == "advanced":
            return milestones.has_grant(conn, user_id, "advanced")
        return subscriptions.is_active(subscriptions.get(conn, user_id))

    return await app.db.run(check)


async def process_removals(app: App) -> None:
    """Work through queued removals; failures are retried with backoff."""
    jobs = await app.db.all(
        "SELECT * FROM removals WHERE next_at<=? ORDER BY next_at LIMIT 50", now_ts()
    )
    for job in jobs:
        uid, cid = job["user_id"], job["chat_id"]
        done = False
        try:
            if await app.db.run(users.is_admin, uid, app.config.admin_id):
                done = True
            elif job["reason"] == "expired" and (
                not app.settings.flag("expiry_removal_enabled")
                or subscriptions.is_active(await app.db.run(subscriptions.get, uid))
            ):
                done = True
            else:
                member = await app.bot.get_chat_member(cid, uid)
                if member.status in ("left", "kicked", "creator", "administrator"):
                    # A ban of someone who left still has to block rejoining.
                    if job["reason"] == "banned" and member.status == "left":
                        await app.bot.ban_chat_member(cid, uid)
                    done = True
                else:
                    await app.bot.ban_chat_member(cid, uid)
                    if job["reason"] == "expired":
                        await app.bot.unban_chat_member(cid, uid, only_if_banned=True)
                    done = True
        except TelegramAPIError as exc:
            log.warning("removal of %s from %s failed: %s", uid, cid, exc)
        if done:
            await app.db.execute("DELETE FROM removals WHERE user_id=? AND chat_id=?", uid, cid)
        elif job["attempts"] >= 9:
            await app.db.execute("DELETE FROM removals WHERE user_id=? AND chat_id=?", uid, cid)
            await app.db.run(users.log, uid, "removal_failed", str(cid))
        else:
            delay = min(3600, 30 * 2 ** job["attempts"])
            await app.db.execute(
                "UPDATE removals SET attempts=attempts+1, next_at=? WHERE user_id=? AND chat_id=?",
                now_ts() + delay, uid, cid,
            )


async def ban(app: App, user_id: int) -> None:
    chats = [c for c in (chat_id(app, r) for r in ROLES) if c is not None]

    def work(conn) -> None:
        conn.execute("UPDATE users SET is_banned=1 WHERE user_id=?", (user_id,))
        for cid in chats:
            conn.execute(
                "INSERT INTO removals(user_id, chat_id, reason, next_at) VALUES(?,?,'banned',?) "
                "ON CONFLICT(user_id, chat_id) DO UPDATE SET reason='banned', attempts=0, "
                "next_at=excluded.next_at",
                (user_id, cid, now_ts()),
            )
        users.log(conn, user_id, "banned")

    await app.db.run(work)


async def unban(app: App, user_id: int) -> None:
    def work(conn) -> None:
        conn.execute("UPDATE users SET is_banned=0 WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM removals WHERE user_id=? AND reason='banned'", (user_id,))
        users.log(conn, user_id, "unbanned")

    await app.db.run(work)
    for role in ROLES:
        cid = chat_id(app, role)
        if cid is not None:
            try:
                await app.bot.unban_chat_member(cid, user_id, only_if_banned=True)
            except TelegramAPIError as exc:
                log.warning("unban in %s failed: %s", cid, exc)
