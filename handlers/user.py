"""Private-chat commands and the four welcome buttons."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from keyboards import user as kb
from services import access, milestones, referrals, subscriptions, users, welcome
from services.context import App
from utils.text import esc, parse_ref, referral_link, share_url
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
    text, markup = await welcome.build(app, user_id)
    main = access.chat_id(app, "main")
    link = app.settings.get("main_invite_link")
    if link and main is not None and await access.is_member(app, main, user_id) is False:
        text += f'\n\n👉 <a href="{link.replace(chr(34), "%22")}">Join our main group</a>'
    await message.answer(text, reply_markup=markup)
    if command.args == "buy":
        await show_plans(message, app)


async def show_plans(message: Message, app: App) -> None:
    if not app.settings.flag("payments_enabled"):
        await message.answer("Payments are currently disabled.")
        return
    plans = await app.db.all("SELECT * FROM plans WHERE enabled=1 ORDER BY days=0, days")
    if not plans:
        await message.answer("No plans are available right now.")
        return
    await message.answer("⭐ Choose your plan:", reply_markup=kb.plans(plans))


async def status_text(app: App, user_id: int) -> str:
    def load(conn):
        return (users.get(conn, user_id), subscriptions.get(conn, user_id),
                milestones.progress(conn, user_id))

    user, sub, goals = await app.db.run(load)
    s = app.settings
    lines = [
        f"⭐ Subscription: {subscriptions.describe(sub)}",
        f"👥 Progress: <b>{user['referral_progress']}/{s.number('referral_target')}</b>",
        f"🏅 Total successful referrals: {user['referral_total']}",
        f"🎁 Days earned from referrals: {user['referral_days']}",
    ]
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
    link = referral_link(app.bot_username, user_id)
    buttons = []
    if app.settings.flag("referral_enabled"):
        buttons.append(("📤 Share my link", share_url(link, app.settings.get("share_text"))))
    sub = await app.db.run(subscriptions.get, user_id)
    if subscriptions.is_active(sub):
        buttons += await access.premium_links(app)
    if await access.entitled(app, user_id, "advanced"):
        if await app.db.run(milestones.has_grant, user_id, "advanced"):
            row = await app.db.one(
                "SELECT invite_link FROM milestones WHERE reward_type='advanced_group' "
                "AND invite_link!='' LIMIT 1")
            url = row["invite_link"] if row else await access.invite_link(app, "advanced")
            if url:
                buttons.append(("🏆 Advanced Group", url))
    await message.answer(
        f"{await status_text(app, user_id)}\n\nYour link:\n<code>{link}</code>",
        reply_markup=kb.links(buttons),
    )


async def fast_access(query: CallbackQuery, app: App) -> None:
    s = app.settings
    mode = s.get("fast_mode")
    sub = await app.db.run(subscriptions.get, query.from_user.id)
    if (mode == "premium" or s.flag("fast_require_sub")) and not subscriptions.is_active(sub):
        await query.message.answer("🔒 Fast Access needs an active subscription.",
                                   reply_markup=kb.renew())
    else:
        buttons = []
        if mode == "premium":
            buttons = await access.premium_links(app)
        elif mode == "link" and s.get("fast_url"):
            buttons = [("⚡ Open", s.get("fast_url"))]
        text = s.get("fast_instructions")
        if mode != "text" and not buttons:
            text += "\n\n<i>No destination has been configured yet.</i>"
        await query.message.answer(text, reply_markup=kb.links(buttons))
    await query.answer()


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
        await show_plans(message, app)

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
        await show_plans(query.message, app)
        await query.answer()

    router.callback_query.register(fast_access, F.data == "u:fast")
    router.callback_query.register(custom_unset, F.data == "u:custom")

    @router.callback_query()
    async def unknown(query: CallbackQuery) -> None:
        await query.answer("This button is no longer available.")

    return router
