"""Private-chat commands and the four welcome buttons."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from keyboards import user as kb
from handlers import posts as posts_handler
from services import access, channels, milestones, referrals, subscriptions, users, welcome
from services.context import App
from utils.text import esc, parse_ref, render
from utils.timeutil import now_ts


async def handle_referral(app: App, user_id: int, referrer_id: int | None) -> None:
    """Runs on /start, before the user is marked as started."""
    s = app.settings
    main = access.chat_id(app, "main")
    member = await access.is_member(app, main, user_id) if main is not None else None
    require = s.flag("referral_require_membership")

    def work(conn):
        outcome = None
        if referrer_id is not None and s.flag("referral_enabled"):
            outcome = referrals.register(conn, referrer_id, user_id, member if require else None)
        conn.execute(
            "UPDATE users SET started_at=COALESCE(started_at, ?) WHERE user_id=?",
            (now_ts(), user_id),
        )
        if require and not member:
            return outcome, None
        credit = referrals.confirm(
            conn, user_id, s.number("referral_target"), s.number("referral_reward_days"),
            need_seen_absent=require,
        )
        return outcome, credit

    _, credit = await app.db.run(work)
    if member:
        await app.db.execute(
            "UPDATE users SET member_since=COALESCE(member_since, ?) WHERE user_id=?",
            now_ts(), user_id,
        )
    if credit:
        await welcome.announce_credit(app, credit)


async def start(message: Message, command: CommandObject, app: App) -> None:
    user_id = message.from_user.id
    await handle_referral(app, user_id, parse_ref(command.args))
    arg = command.args or ""
    if arg.startswith("pp_") and arg[3:].isdigit():
        await posts_handler.offer(app, user_id, int(arg[3:]))
        return
    text, markup = await welcome.build(app, user_id)
    main = access.chat_id(app, "main")
    link = app.settings.get("main_invite_link")
    if link and main is not None and await access.is_member(app, main, user_id) is False:
        text += f'\n\n👉 <a href="{link.replace(chr(34), "%22")}">Join our main group</a>'
    await message.answer(text, reply_markup=markup)
    if arg == "buy":
        await show_catalog(message, app, user_id)
    elif arg.startswith("ch_") and arg[3:].isdigit():
        view = await channel_view(app, user_id, int(arg[3:]), back=True)
        if view is not None:
            await message.answer(view[0], reply_markup=view[1])


async def channel_view(app: App, user_id: int, cid: int, back: bool):
    """Description, plans and trial button of one paid channel (0 = All access)."""
    def load(conn):
        if cid:
            channel = channels.get(conn, cid)
            if channel is None or not channel["enabled"] or channel["chat_id"] is None:
                return None
        else:
            channel = None
        plans = conn.execute(
            "SELECT * FROM plans WHERE channel_id=? AND enabled=1 ORDER BY days=0, days",
            (cid,)).fetchall()
        held = channels.sub(conn, user_id, cid) if cid else subscriptions.get(conn, user_id)
        trial = bool(channel and channel["trial_minutes"] > 0
                     and not channels.trial_used(conn, user_id, cid)
                     and not channels.entitled(conn, user_id, cid))
        return channel, plans, held, subscriptions.get(conn, user_id), trial

    data = await app.db.run(load)
    if data is None:
        return None
    channel, plans, held, glob, trial = data
    if channel:
        text = f"<b>{esc(channel['title'])}</b>"
        if channel["description"]:
            text += f"\n\n{channel['description']}"
    else:
        text = "<b>🌟 All access</b>\nOne pass that opens every paid channel."
    text += f"\n\nYour access: {subscriptions.describe(held)}"
    if channel and subscriptions.is_active(glob):
        text += "\n(Included in your All-access pass.)"
    rows = []
    if app.settings.flag("payments_enabled"):
        rows += [[kb.cb(f"{p['title']} — {p['stars']} ⭐", f"u:plan:{p['id']}")] for p in plans]
    if trial:
        rows.append([kb.cb(f"🎁 Free trial ({channel['trial_minutes']} min)", f"u:trial:{cid}")])
    if back:
        rows.append([kb.cb("⬅️ All channels", "u:buy")])
    return text, kb.markup(rows)


async def show_catalog(target: Message, app: App, user_id: int, edit: bool = False) -> None:
    if not app.settings.flag("payments_enabled"):
        await target.answer("Payments are currently disabled.")
        return
    entries = await app.db.run(channels.catalog)
    if not entries:
        await target.answer("No plans are available right now.")
        return
    if len(entries) == 1:
        view = await channel_view(app, user_id, entries[0][0], back=False)
        text, markup = view if view else ("No plans are available right now.", None)
    else:
        text = "⭐ Choose what you want:"
        markup = kb.markup([[kb.cb(title, f"u:ch:{cid}")] for cid, title in entries])
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest:
            pass
    await target.answer(text, reply_markup=markup)


async def open_channel(query: CallbackQuery, app: App) -> None:
    cid = int(query.data.rsplit(":", 1)[1])
    view = await channel_view(app, query.from_user.id, cid, back=True)
    if view is None:
        await query.answer("This channel is not available.", show_alert=True)
        return
    try:
        await query.message.edit_text(view[0], reply_markup=view[1])
    except TelegramBadRequest:
        await query.message.answer(view[0], reply_markup=view[1])
    await query.answer()


TRIAL_REPLIES = {
    "used": "You already used the free trial of this channel.",
    "has_access": "You already have access to this channel.",
    "banned": "You cannot start a trial.",
    "disabled": "There is no free trial for this channel.",
    "unavailable": "This channel is not available.",
}


async def start_trial(query: CallbackQuery, app: App) -> None:
    cid = int(query.data.rsplit(":", 1)[1])
    user_id = query.from_user.id
    result = await app.db.run(channels.trial_request, user_id, cid)
    if result != "ok":
        await query.answer(TRIAL_REPLIES.get(result, "Not available."), show_alert=True)
        return
    channel = await app.db.run(channels.get, cid)
    url = await access.channel_link(app, channel) if channel else None
    if url is None:
        await query.answer("This channel's link is not set up yet.", show_alert=True)
        return
    text = render(app.settings.get("trial_howto_text"),
                  minutes=channel["trial_minutes"], channel=esc(channel["title"]))
    await query.message.answer(text, reply_markup=kb.links([(f"Join {channel['title']}", url)]))
    await query.answer()


async def status_text(app: App, user_id: int) -> str:
    def load(conn):
        return (users.get(conn, user_id), subscriptions.get(conn, user_id),
                milestones.progress(conn, user_id),
                conn.execute("SELECT s.*, c.title FROM channel_subs s JOIN channels c ON c.id=s.channel_id WHERE s.user_id=?", (user_id,)).fetchall())

    user, sub, goals, held = await app.db.run(load)
    s = app.settings
    lines = [
        f"⭐ Subscription: {subscriptions.describe(sub)}",
        f"👥 Progress: <b>{user['referral_progress']}/{s.number('referral_target')}</b>",
        f"🏅 Total successful referrals: {user['referral_total']}",
        f"🎁 Days earned from referrals: {user['referral_days']}",
    ]
    for h in held:
        if subscriptions.is_active(h):
            lines.append(f"📺 {esc(h['title'])}: {subscriptions.describe(h)}")
    if goals:
        lines.append("\n<b>Milestones</b>")
        for m, done in goals:
            label = m["reward_type"].replace("_", " ")
            if m["extra_days"]:
                label += f" (+{m['extra_days']} days)"
            state = "✅" if done else f"{min(user['referral_total'], m['required_count'])}/{m['required_count']}"
            lines.append(f"{state} — {m['required_count']} referrals: {esc(label)}")
    return "\n".join(lines)


async def status(message: Message, app: App) -> None:
    user_id = message.from_user.id
    await handle_referral(app, user_id, None)
    await welcome.announce_milestones(app, user_id, await app.db.run(milestones.unlock, user_id))
    buttons = []
    if app.settings.flag("referral_enabled"):
        buttons.append(("📤 Share my link", await welcome.share_target(app, user_id)))
    buttons += await access.user_links(app, user_id)
    if await access.entitled(app, user_id, "advanced"):
        if await app.db.run(milestones.has_grant, user_id, "advanced"):
            row = await app.db.one(
                "SELECT invite_link FROM milestones WHERE reward_type='advanced_group' "
                "AND invite_link!='' LIMIT 1")
            url = row["invite_link"] if row else await access.invite_link(app, "advanced")
            if url:
                buttons.append(("🏆 Advanced Group", url))
    await message.answer(
        await status_text(app, user_id),
        reply_markup=kb.links(buttons),
    )


async def fast_access(query: CallbackQuery, app: App) -> None:
    """Only reached from old messages or before a link is set: never charges."""
    url = app.settings.get("fast_url")
    if url:
        await query.message.answer("Here is your link:", reply_markup=kb.links(
            [(app.settings.get("btn_fast_text"), url)]))
        await query.answer()
    else:
        await query.answer("This link isn't set up yet.", show_alert=True)


async def custom_unset(query: CallbackQuery, app: App) -> None:
    url = app.settings.get("custom_url")
    if url and app.settings.flag("btn_custom_enabled"):
        await query.message.answer("Here is your link:", reply_markup=kb.links(
            [(app.settings.get("btn_custom_text"), url)]))
        await query.answer()
    else:
        await query.answer("This link isn't set up yet.", show_alert=True)


def build_router() -> Router:
    router = Router(name="user")
    router.message.filter(F.chat.type == "private")
    router.message.register(start, CommandStart())
    router.message.register(status, Command("status", "referrals"))

    @router.message(Command("buy"))
    async def buy(message: Message, app: App) -> None:
        await show_catalog(message, app, message.from_user.id)

    @router.message(Command("help"))
    async def help_(message: Message) -> None:
        await message.answer(
            "/start – dashboard\n/status – subscription and referrals\n/buy – buy with Stars\n"
            "/paysupport – payment help\n/terms – terms"
        )

    @router.message(Command("paysupport"))
    async def paysupport(message: Message, app: App) -> None:
        await message.answer(app.settings.get("paysupport_text"))

    @router.message(Command("terms"))
    async def terms(message: Message, app: App) -> None:
        await message.answer(app.settings.get("terms_text"))

    @router.callback_query(F.data == "u:buy")
    async def buy_button(query: CallbackQuery, app: App) -> None:
        await show_catalog(query.message, app, query.from_user.id, edit=True)
        await query.answer()

    router.callback_query.register(fast_access, F.data == "u:fast")
    router.callback_query.register(custom_unset, F.data == "u:custom")
    router.callback_query.register(open_channel, F.data.regexp(r"^u:ch:\d+$"))
    router.callback_query.register(start_trial, F.data.regexp(r"^u:trial:\d+$"))

    @router.callback_query()
    async def unknown(query: CallbackQuery) -> None:
        await query.answer("This button is no longer available.")

    return router
