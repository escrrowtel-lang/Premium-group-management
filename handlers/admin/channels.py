"""Subscription Management: paid channels (name, description, trial) and their plans."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from handlers.admin.panel import chat_line, resolve_chat
from keyboards import admin as akb
from keyboards.user import cb
from services import channels, users
from services.context import App
from utils import validators
from utils.text import esc

PROMPTS = {
    "name": "Send the channel name users will see.",
    "desc": "Send the description (Telegram formatting is kept). Send - to clear.",
    "chat": "Send the chat ID or @username, or forward a post from the channel. "
            "Add me to it as administrator first.",
    "link": "Send a static invite link, used only when I can't create one myself. "
            "Send - to clear.",
    "trial": "Send the free trial length in minutes. 0 = no trial. Use 2 to test it.",
}


def _length(days: int) -> str:
    return "Lifetime" if days == 0 else f"{days} day(s)"


async def menu_view(app: App) -> tuple[str, list]:
    items = await app.db.all("SELECT * FROM channels ORDER BY id")
    rows = [[cb(f"{'✅' if c['enabled'] else '🚫'} {c['title']}", f"a:c:view:{c['id']}")]
            for c in items]
    rows.append([cb("🌟 All-access plans", "a:c:view:0")])
    rows.append([cb("➕ New paid channel", "a:c:new:0")])
    rows += akb.setting_rows(app.settings, "subs")
    rows.append(akb.back())
    text = ("<b>📅 Subscription Management</b>\nEach paid channel has its own name, "
            "description, plans and free trial. An <b>All-access</b> plan opens every "
            "channel. ✅ means users can see it.")
    return text, rows


async def channel_view(app: App, cid: int) -> tuple[str, list]:
    plans = await app.db.all(
        "SELECT * FROM plans WHERE channel_id=? ORDER BY days=0, days", cid)
    plan_rows = [[cb(f"{'✅' if p['enabled'] else '🚫'} {p['title']} · {_length(p['days'])} · "
                     f"{p['stars']}⭐", f"a:p:view:{p['id']}")] for p in plans]
    plan_rows.append([cb("➕ Add plan", f"a:p:new:{cid}")])
    if cid == 0:
        return ("<b>🌟 All-access plans</b>\nOne purchase opens every paid channel. "
                "Disable them if you only sell channels one by one.",
                plan_rows + [akb.back("a:subs")])
    ch = await app.db.one("SELECT * FROM channels WHERE id=?", cid)
    if ch is None:
        return await menu_view(app)
    chat = await chat_line(app, "Chat", ch["chat_id"], True)
    text = (f"<b>{esc(ch['title'])}</b>\n{ch['description'] or '<i>No description</i>'}\n\n"
            f"{chat}\nStatic link: {esc(ch['link']) or '—'}\n"
            f"Free trial: {ch['trial_minutes']} min"
            f"{' (off)' if ch['trial_minutes'] == 0 else ''}\n"
            f"Visible to users: {'yes' if ch['enabled'] else 'no'}")
    rows = [
        [cb("🏷 Name", f"a:c:name:{cid}"), cb("📝 Description", f"a:c:desc:{cid}")],
        [cb("📡 Chat", f"a:c:chat:{cid}"), cb("🔗 Static link", f"a:c:link:{cid}")],
        [cb("🎁 Trial minutes", f"a:c:trial:{cid}"),
         cb("🚫 Hide" if ch["enabled"] else "✅ Show", f"a:c:toggle:{cid}")],
        *plan_rows,
        [cb("🗑 Delete channel", f"a:c:del:{cid}")],
        akb.back("a:subs"),
    ]
    return text, rows


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show(query, *await menu_view(app))


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    cid = int(raw)
    if op == "view":
        await state.clear()
        await show(query, *await channel_view(app, cid))
    elif op == "new":
        await ask(query, state, "Send the name of the new paid channel.", "ch_new", back="a:subs")
    elif op in PROMPTS:
        await ask(query, state, PROMPTS[op], "ch_edit", back=f"a:c:view:{cid}",
                  cid=cid, field=op)
    elif op == "toggle":
        await app.db.execute("UPDATE channels SET enabled=1-enabled WHERE id=?", cid)
        await show(query, *await channel_view(app, cid))
    elif op == "del":
        await show(query, "Delete this channel with its plans and user subscriptions for it? "
                   "Payment history is kept.",
                   [[cb("Yes, delete", f"a:c:delok:{cid}")], akb.back(f"a:c:view:{cid}")])
    elif op == "delok":
        await app.db.run(channels.delete, cid)
        await app.db.run(users.log, query.from_user.id, "admin_channel_deleted", str(cid))
        await show(query, *await menu_view(app))


@action("ch_new")
async def create(message: Message, app: App, data: dict) -> str:
    title = (message.text or "").strip()
    if not title or len(title) > 60:
        raise validators.Invalid("Name must be 1–60 characters.")
    cid = await app.db.run(
        lambda c: c.execute("INSERT INTO channels(title) VALUES(?)", (title,)).lastrowid)
    text, rows = await channel_view(app, cid)
    from keyboards.user import markup

    await message.answer(text, reply_markup=markup(rows))
    return "✅ Created. Now set its chat, description, trial and plans."


@action("ch_edit")
async def update(message: Message, app: App, data: dict) -> str:
    field, cid = data["field"], data["cid"]
    raw = (message.text or "").strip()
    if field == "chat":
        origin = getattr(message, "forward_origin", None)
        if origin is not None and getattr(origin, "chat", None):
            ref = str(origin.chat.id)
        else:
            ref = validators.chat_ref(raw)
        chat_id = int(await resolve_chat(app, ref))
        other = await app.db.one("SELECT id FROM channels WHERE chat_id=? AND id!=?", chat_id, cid)
        if other is not None:
            raise validators.Invalid("Another paid channel already uses that chat.")
        sql, value = "UPDATE channels SET chat_id=? WHERE id=?", chat_id
    elif field == "name":
        if not raw or len(raw) > 60:
            raise validators.Invalid("Name must be 1–60 characters.")
        sql, value = "UPDATE channels SET title=? WHERE id=?", raw
    elif field == "desc":
        if raw == "-":
            value = ""
        else:
            if not raw or len(raw) > 1000:
                raise validators.Invalid("Description must be 1–1000 characters.")
            value = message.html_text
            try:  # Telegram rejects broken markup; never store such text.
                await message.answer(value)
            except TelegramBadRequest:
                raise validators.Invalid("Telegram can't display that formatting.") from None
        sql = "UPDATE channels SET description=? WHERE id=?"
    elif field == "link":
        sql, value = "UPDATE channels SET link=? WHERE id=?", \
            "" if raw == "-" else validators.url(raw)
    else:
        sql, value = "UPDATE channels SET trial_minutes=? WHERE id=?", \
            validators.integer(raw, 0, 1440)
    await app.db.execute(sql, value, cid)
    return "✅ Saved."


def build_router() -> Router:
    router = Router(name="admin_channels")
    router.callback_query.register(menu, F.data == "a:subs")
    router.callback_query.register(
        operate, F.data.regexp(r"^a:c:(view|new|name|desc|chat|link|trial|toggle|del|delok):\d+$"))
    return router
