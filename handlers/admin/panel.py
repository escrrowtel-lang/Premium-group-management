"""Home, dashboard, statistics, logs, settings sections, chats and admins."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb
from services import access, stats, users
from services.context import App
from services.settings import SPECS, validate
from utils.text import esc
from utils.timeutil import fmt_ts
from utils.validators import Invalid, integer

PAGE = 15

PERMISSIONS = (
    "<b>Make this bot an administrator</b> in every configured chat:\n"
    "• Main group/channel: admin with <i>Invite users via link</i> (needed for "
    "join requests); add <i>Ban users</i> if bans should apply there.\n"
    "• Paid channels and the Advanced group: <i>Invite users via link</i> and "
    "<i>Ban users</i>.\n"
    "• To post onboarding prompts in a channel: <i>Post messages</i>.\n"
    "Your auto-accept bot should not handle paid channels or the advanced group, or it "
    "would approve people who have not paid."
)


async def chat_line(app: App, label: str, cid: int | None, needs_ban: bool) -> str:
    if cid is None:
        return f"▫️ {label}: no chat set"
    try:
        me = await app.bot.get_chat_member(cid, app.bot.id)
    except TelegramAPIError:
        return f"❌ {label}: bot cannot access <code>{cid}</code>"
    if me.status != "administrator":
        return f"❌ {label}: bot is not an admin"
    missing = []
    if not getattr(me, "can_invite_users", False):
        missing.append("Invite users")
    if needs_ban and not getattr(me, "can_restrict_members", False):
        missing.append("Ban users")
    return f"⚠️ {label}: missing {', '.join(missing)}" if missing else f"✅ {label}: ready"


async def chat_report(app: App) -> str:
    lines = [await chat_line(app, label, access.chat_id(app, role), role != "main")
             for role, (_, _, label) in access.ROLES.items()]
    for channel in await app.db.all("SELECT * FROM channels ORDER BY id"):
        lines.append(await chat_line(app, f"📺 {esc(channel['title'])}", channel["chat_id"], True))
    return "\n".join(lines)


async def render_section(app: App, section: str) -> tuple[str, list]:
    text = f"<b>{akb.TITLES[section]}</b>\nTap an item to change it."
    rows = akb.setting_rows(app.settings, section)
    if section == "chats":
        text += f"\n\n{await chat_report(app)}\n\n{PERMISSIONS}"
        rows.append([cb("🔄 Re-check permissions", "a:s:chats")])
    if section == "welcome":
        text += ("\n\nPlaceholders: <code>{first_name} {status} {progress} {target} "
                 "{reward_days} {total_referrals}</code>")
        rows.append([cb("👁 Preview welcome", "a:preview")])
    if section == "bot":
        rows.append([cb("👮 Admins", "a:admins")])
    rows.append(akb.back())
    return text, rows


async def home(query: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await show(query, "🛠 <b>Admin Panel</b>", akb.home().inline_keyboard)


async def section(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show(query, *await render_section(app, query.data.split(":")[2]))


async def toggle(query: CallbackQuery, app: App) -> None:
    _, _, key, sec = query.data.split(":")
    spec = SPECS[key]
    if spec.kind == "bool":
        value = "0" if app.settings.flag(key) else "1"
    else:
        current = app.settings.get(key)
        index = spec.choices.index(current) if current in spec.choices else -1
        value = spec.choices[(index + 1) % len(spec.choices)]
    await app.settings.set(key, value)
    await app.db.run(users.log, query.from_user.id, "admin_setting", f"{key}={value}")
    await show(query, *await render_section(app, sec))


async def edit(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, key, sec = query.data.split(":")
    spec = SPECS[key]
    hint = {
        "chat": "Send the chat ID or @username, or forward a message from the channel. "
                "Send - to clear.",
        "url": "Send the link. Send - to clear.",
        "int": f"Send a number from {spec.lo} to {spec.hi}.",
        "hours": "Send hours separated by commas (e.g. 24,1) or - to disable.",
        "html": "Send the new text. Telegram formatting is kept.",
    }.get(spec.kind, "Send the new text.")
    await query.message.answer(f"Current value:\n{app.settings.get(key) or '—'}", parse_mode=None)
    await ask(query, state, f"✏️ <b>{esc(spec.label)}</b>\n{hint}", "setting",
              back=f"a:s:{sec}", key=key)


async def resolve_chat(app: App, raw: str) -> str:
    """Turn an @username or ID into a verified numeric ID."""
    if not raw:
        return ""
    try:
        chat = await app.bot.get_chat(raw)
    except TelegramAPIError:
        raise Invalid("I can't see that chat. Add me to it as an administrator first.") from None
    return str(chat.id)


@action("setting")
async def save_setting(message: Message, app: App, data: dict) -> str:
    spec = SPECS[data["key"]]
    origin = getattr(message, "forward_origin", None)
    if spec.kind == "chat" and origin is not None and getattr(origin, "chat", None):
        raw = str(origin.chat.id)
    elif not message.text:
        raise Invalid("Please send text.")
    else:
        raw = message.html_text if spec.kind == "html" else message.text
    value = validate(spec, raw)
    if spec.kind == "chat":
        value = await resolve_chat(app, value)
    if spec.kind == "html":
        try:  # Telegram rejects broken markup; never store such text.
            await message.answer(value)
        except TelegramBadRequest:
            raise Invalid("Telegram can't display that formatting.") from None
    await app.settings.set(spec.key, value)
    await app.db.run(users.log, message.from_user.id, "admin_setting", spec.key)
    return "✅ Saved."


async def assign_role(query: CallbackQuery, app: App) -> None:
    _, _, role, cid = query.data.split(":")
    if role == "channel":
        existing = await app.db.one("SELECT id FROM channels WHERE chat_id=?", int(cid))
        if existing is not None:
            await show(query, "That chat is already a paid channel.",
                       [[cb("Open channel", f"a:c:view:{existing['id']}")], akb.back()])
            return
        try:
            title = (await app.bot.get_chat(int(cid))).title or "Paid channel"
        except TelegramAPIError:
            title = "Paid channel"
        new_id = await app.db.run(lambda c: c.execute(
            "INSERT INTO channels(title, chat_id) VALUES(?,?)", (title[:60], int(cid))).lastrowid)
        await show(query, f"✅ Added <b>{esc(title)}</b> as a paid channel.\nOpen it to set the "
                          f"description, free trial and plans.\n\n{await chat_report(app)}",
                   [[cb("Open channel", f"a:c:view:{new_id}")], akb.back()])
        return
    await app.settings.set(access.ROLES[role][0], cid)
    await show(query, f"✅ Saved as {access.ROLES[role][2]}.\n\n{await chat_report(app)}",
               [akb.back()])


async def preview(query: CallbackQuery, app: App) -> None:
    from services import welcome

    await welcome.send_dashboard(app, query.from_user.id)
    await query.answer()


async def dashboard(query: CallbackQuery, app: App) -> None:
    s = await app.db.run(stats.collect)
    warnings = []
    if access.chat_id(app, "main") is None:
        warnings.append("Set the Main group: joins and referrals can't be verified yet.")
    if not await access.channel_chat_ids(app):
        warnings.append("Add a paid channel under Subscriptions.")
    text = (
        "<b>📊 Dashboard</b>\n"
        f"👤 Users: {s['users']} (+{s['new_24h']} today)\n"
        f"✅ Active subscriptions: {s['active']}\n"
        f"⭐ Stars earned: {s['earned']} from {s['payments']} payments\n"
        f"👥 Successful referrals: {s['referrals']}"
    )
    text += "".join(f"\n⚠️ {w}" for w in warnings)
    await show(query, text, [[cb("🔄 Refresh", "a:dash")], akb.back()])


async def statistics(query: CallbackQuery, app: App) -> None:
    s = await app.db.run(stats.collect)
    text = (
        "<b>📈 Statistics</b>\n\n<b>Users</b>\n"
        f"Total: {s['users']}\nStarted the bot: {s['started']}\nNew (24h): {s['new_24h']}\n"
        f"Banned: {s['banned']}\nBlocked the bot: {s['blocked']}\n\n<b>Subscriptions</b>\n"
        f"Active: {s['active']}\nLifetime: {s['lifetime']}\nChannel subscribers: {s['channel_active']}\nPending removals: {s['removal_queue']}"
        "\n\n<b>Referrals</b>\n"
        f"Successful: {s['referrals']}\nPending: {s['pending_referrals']}\n"
        f"Referrers: {s['referrers']}\nDays awarded: {s['referral_days']}\n"
        f"Milestones unlocked: {s['milestones']}\n\n<b>Payments</b>\n"
        f"Successful: {s['payments']} ({s['earned']} ⭐)\n"
        f"Refunds: {s['refunds']} ({s['refunded_stars']} ⭐)"
    )
    await show(query, text, [akb.back()])


async def user_logs(query: CallbackQuery, app: App) -> None:
    page = int(query.data.split(":")[2])
    rows = await app.db.all(
        "SELECT * FROM events ORDER BY id DESC LIMIT ? OFFSET ?", PAGE + 1, page * PAGE)
    lines = [f"{fmt_ts(r['created_at'])} <code>{r['user_id']}</code> {esc(r['kind'])} "
             f"{esc(r['detail'])}" for r in rows[:PAGE]]
    nav = []
    if page:
        nav.append(cb("◀️ Newer", f"a:ulog:{page - 1}"))
    if len(rows) > PAGE:
        nav.append(cb("Older ▶️", f"a:ulog:{page + 1}"))
    await show(query, "<b>🗒 User Logs</b>\n" + ("\n".join(lines) or "Nothing yet."),
               [nav, akb.back()] if nav else [akb.back()])


async def admins(query: CallbackQuery, app: App) -> None:
    owner = query.from_user.id == app.config.admin_id
    ids = await app.db.run(users.admin_ids, app.config.admin_id)
    rows = []
    if owner:
        rows = [[cb(f"🗑 Remove {i}", f"a:adm_del:{i}")] for i in ids[1:]]
        rows.append([cb("➕ Add admin", "a:adm_add")])
    rows.append(akb.back("a:s:bot"))
    text = "<b>👮 Admins</b>\n" + "\n".join(
        f"<code>{i}</code>{' (owner)' if i == app.config.admin_id else ''}" for i in ids)
    if not owner:
        text += "\n\nOnly the owner can change this list."
    await show(query, text, rows)


async def admin_add(query: CallbackQuery, state: FSMContext, app: App) -> None:
    if query.from_user.id != app.config.admin_id:
        await query.answer("Owner only.", show_alert=True)
        return
    await ask(query, state, "Send the numeric user ID of the new admin.", "admin_add",
              back="a:admins")


@action("admin_add")
async def save_admin(message: Message, app: App, data: dict) -> str:
    if message.from_user.id != app.config.admin_id:
        raise Invalid("Owner only.")
    user_id = integer(message.text or "", 1, 10**15)
    await app.db.run(users.add_admin, user_id)
    await app.db.run(users.log, message.from_user.id, "admin_added", str(user_id))
    return "✅ Admin added."


async def admin_del(query: CallbackQuery, app: App) -> None:
    if query.from_user.id != app.config.admin_id:
        await query.answer("Owner only.", show_alert=True)
        return
    await app.db.run(users.remove_admin, int(query.data.split(":")[2]))
    await admins(query, app)


def build_router() -> Router:
    router = Router(name="admin_panel")
    router.callback_query.register(home, F.data == "a:home")
    router.callback_query.register(dashboard, F.data == "a:dash")
    router.callback_query.register(statistics, F.data == "a:stats")
    router.callback_query.register(section, F.data.regexp(r"^a:s:\w+$"))
    router.callback_query.register(toggle, F.data.startswith("a:t:"))
    router.callback_query.register(edit, F.data.startswith("a:e:"))
    router.callback_query.register(assign_role, F.data.startswith("a:role:"))
    router.callback_query.register(preview, F.data == "a:preview")
    router.callback_query.register(user_logs, F.data.startswith("a:ulog:"))
    router.callback_query.register(admins, F.data == "a:admins")
    router.callback_query.register(admin_add, F.data == "a:adm_add")
    router.callback_query.register(admin_del, F.data.startswith("a:adm_del:"))
    return router
