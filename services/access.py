"""Chats: resolution, membership checks, invite links and removal."""
from __future__ import annotations

import logging
import sqlite3

from aiogram.exceptions import TelegramAPIError

from services import channels, milestones, users
from services.context import App
from utils.timeutil import now_ts

log = logging.getLogger(__name__)

# role -> (chat id setting, static link setting, label). Paid channels live in
# the ``channels`` table and are classified as the role "channel".
ROLES = {
    "main": ("main_chat_id", "main_invite_link", "Main group"),
    "advanced": ("advanced_group_id", "advanced_group_link", "Advanced group"),
}
LINK_NAME = "premium-bot"
SHARE_PREFIX = "ref_"


def chat_id(app: App, role: str) -> int | None:
    """Numeric chat ID for a role. @usernames are resolved when saved."""
    raw = app.settings.get(ROLES[role][0])
    return int(raw) if raw.lstrip("-").isdigit() else None


async def classify(app: App, cid: int) -> tuple[str | None, sqlite3.Row | None]:
    for role in ROLES:
        if chat_id(app, role) == cid:
            return role, None
    channel = await app.db.run(channels.by_chat, cid)
    return ("channel", channel) if channel is not None else (None, None)


async def channel_chat_ids(app: App) -> list[int]:
    return await app.db.run(channels.chat_ids)


async def channel_titles(app: App) -> str:
    rows = await app.db.run(channels.listed)
    return ", ".join(r["title"] for r in rows) or "Premium"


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


async def _join_request_link(app: App, cid: int) -> str | None:
    key = f"link_cache:{cid}"
    cached = app.settings.get(key)
    if cached:
        return cached
    try:
        link = await app.bot.create_chat_invite_link(
            cid, name=LINK_NAME, creates_join_request=True)
    except TelegramAPIError as exc:
        log.warning("cannot create invite link for %s: %s", cid, exc)
        return None
    await app.settings.set(key, link.invite_link)
    return link.invite_link


async def invite_link(app: App, role: str) -> str | None:
    """Static link for the main/advanced group. The bot never makes links for the
    advanced group; the admin handles who joins it."""
    return app.settings.get(ROLES[role][1]) or None


async def channel_link(app: App, channel: sqlite3.Row) -> str | None:
    """A join-request link made by the bot, else the channel's static link.

    Requests through the bot's link are approved only for entitled users, so
    sharing the link does not share access.
    """
    link = await _join_request_link(app, channel["chat_id"]) if channel["chat_id"] else None
    return link or channel["link"] or None


async def channel_links(app: App, rows: list[sqlite3.Row] | None = None) -> list[tuple[str, str]]:
    if rows is None:
        rows = await app.db.run(channels.listed)
    links = []
    for channel in rows:
        url = await channel_link(app, channel)
        if url:
            links.append((channel["title"], url))
    return links


async def premium_links(app: App) -> list[tuple[str, str]]:
    return await channel_links(app)


async def user_links(app: App, user_id: int) -> list[tuple[str, str]]:
    """Links to every channel this user can currently enter."""
    def mine(conn):
        return [c for c in channels.listed(conn) if channels.entitled(conn, user_id, c["id"])]

    return await channel_links(app, await app.db.run(mine))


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


async def entitled(app: App, user_id: int, role: str = "advanced") -> bool:
    """Advanced-group entitlement (referral reward)."""
    def check(conn) -> bool:
        if users.is_admin(conn, user_id, app.config.admin_id):
            return True
        user = users.get(conn, user_id)
        if user is None or user["is_banned"]:
            return False
        return milestones.has_grant(conn, user_id, "advanced")

    return await app.db.run(check)


async def entitled_channel(app: App, user_id: int, channel_id: int) -> bool:
    def check(conn) -> bool:
        if users.is_admin(conn, user_id, app.config.admin_id):
            return True
        user = users.get(conn, user_id)
        if user is None or user["is_banned"]:
            return False
        return channels.entitled(conn, user_id, channel_id)

    return await app.db.run(check)


async def approve_pending(app: App, user_id: int) -> None:
    """After a payment or grant: approve any waiting join requests of this user."""
    def chats(conn):
        user = users.get(conn, user_id)
        if user is None or user["is_banned"]:
            return []
        return [c["chat_id"] for c in channels.listed(conn)
                if channels.entitled(conn, user_id, c["id"])]

    for cid in await app.db.run(chats):
        try:
            await app.bot.approve_chat_join_request(cid, user_id)
        except TelegramAPIError:
            pass  # no pending request, or already a member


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
                or await app.db.run(channels.entitled_chat, uid, cid)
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


async def _all_chats(app: App) -> list[int]:
    fixed = [c for c in (chat_id(app, r) for r in ROLES) if c is not None]
    return fixed + await channel_chat_ids(app)


async def ban(app: App, user_id: int) -> None:
    chats = await _all_chats(app)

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
    for cid in await _all_chats(app):
        try:
            await app.bot.unban_chat_member(cid, user_id, only_if_banned=True)
        except TelegramAPIError as exc:
            log.warning("unban in %s failed: %s", cid, exc)
