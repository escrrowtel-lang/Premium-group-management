"""Paid Posts: lock a message behind a Stars price and sell it."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from handlers.admin.common import action, ask, show
from handlers.admin.panel import resolve_chat
from keyboards import admin as akb
from keyboards.user import cb, markup
from services import posts as post_service
from services.context import App
from utils import validators
from utils.text import esc
from utils.timeutil import now_ts

MAX_STARS = 100_000
PROMPTS = {
    "title": "Send the post's title.",
    "price": "Send the price in Stars.",
    "teaser": "Send the teaser text shown before unlocking (formatting kept). Send - to clear.",
    "content": "Send the locked content now: text, photo, video, file, voice… anything.\n\n"
               "⚠️ Do not delete that message from this chat afterwards; I copy it from here.",
    "post": "Send the chat ID or @username (or forward a post from it) where I should "
            "publish the teaser with the Unlock button. I must be able to post there.",
}


def _link(app: App, post_id: int) -> str:
    return f"https://t.me/{app.bot_username}?start=pp_{post_id}"


async def menu_view(app: App) -> tuple[str, list]:
    items = await app.db.all(
        "SELECT p.*, (SELECT COUNT(*) FROM post_unlocks u WHERE u.post_id=p.id) AS sold "
        "FROM paid_posts p ORDER BY p.id DESC LIMIT 30")
    rows = [[cb(f"{'✅' if p['enabled'] else '🚫'} {p['title']} · {p['stars']}⭐ · {p['sold']} sold",
                f"a:pp:view:{p['id']}")] for p in items]
    rows.append([cb("➕ New paid post", "a:pp:new:0")])
    rows.append(akb.back("a:pay"))
    return ("<b>🔒 Paid Posts</b>\nLock any message behind a Stars price. Buyers unlock only "
            "that post, and the content can be protected from forwarding and saving.", rows)


async def post_view(app: App, post_id: int) -> tuple[str, list]:
    post = await app.db.run(post_service.get, post_id)
    if post is None:
        return await menu_view(app)
    count, earned = await app.db.run(post_service.sales, post_id)
    ready = post["message_id"] is not None
    text = (f"<b>{esc(post['title'])}</b> · {post['stars']} ⭐\n"
            f"Content: {'✅ saved' if ready else '❌ not set yet — tap Content'}\n"
            f"Teaser: {post['teaser'] or '—'}\n"
            f"Sold: {count} ({earned} ⭐)\n"
            f"Visible: {'yes' if post['enabled'] else 'no'} · "
            f"Protected from forwarding: {'yes' if post['protect'] else 'no'} · "
            f"Free for All-access holders: {'yes' if post['subs_free'] else 'no'}\n\n"
            f"Link to use anywhere:\n{_link(app, post_id)}")
    rows = [
        [cb("🏷 Title", f"a:pp:title:{post_id}"), cb("💰 Price", f"a:pp:price:{post_id}")],
        [cb("📝 Teaser", f"a:pp:teaser:{post_id}"), cb("📎 Content", f"a:pp:content:{post_id}")],
        [cb("🚫 Hide" if post["enabled"] else "✅ Show", f"a:pp:toggle:{post_id}"),
         cb("🔐 Protection", f"a:pp:protect:{post_id}")],
        [cb("🎟 Free for All-access", f"a:pp:free:{post_id}")],
        [cb("📤 Post teaser to a chat", f"a:pp:post:{post_id}"),
         cb("👁 Preview", f"a:pp:preview:{post_id}")],
        [cb("🗑 Delete", f"a:pp:del:{post_id}")],
        akb.back("a:pp"),
    ]
    return text, rows


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show(query, *await menu_view(app))


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    pid = int(raw)
    back = f"a:pp:view:{pid}"
    if op == "new":
        await ask(query, state, "Send: <code>title | price in Stars</code>\n"
                  "Example: <code>Secret signals | 50</code>", "pp_new", back="a:pp")
    elif op in PROMPTS:
        await ask(query, state, PROMPTS[op], "pp_content" if op == "content" else
                  "pp_post" if op == "post" else "pp_edit", back=back, pid=pid, field=op)
    elif op in ("toggle", "protect", "free"):
        column = {"toggle": "enabled", "protect": "protect", "free": "subs_free"}[op]
        await app.db.execute(f"UPDATE paid_posts SET {column}=1-{column} WHERE id=?", pid)
        await show(query, *await post_view(app, pid))
    elif op == "preview":
        post = await app.db.run(post_service.get, pid)
        if post is None or post["message_id"] is None:
            await query.answer("Set the content first.", show_alert=True)
            return
        try:
            await app.bot.copy_message(query.from_user.id, post["from_chat_id"], post["message_id"])
        except TelegramAPIError as exc:
            await query.answer(f"Cannot copy it: {exc}"[:200], show_alert=True)
            return
        await query.answer("Sent to you.")
    elif op == "del":
        await show(query, "Delete this post? Buyers lose access to the link; payment history "
                   "is kept.", [[cb("Yes, delete", f"a:pp:delok:{pid}")], akb.back(back)])
    elif op == "delok":
        await app.db.execute("DELETE FROM post_unlocks WHERE post_id=?", pid)
        await app.db.execute("DELETE FROM paid_posts WHERE id=?", pid)
        await show(query, *await menu_view(app))
    else:
        await show(query, *await post_view(app, pid))


@action("pp_new")
async def create(message: Message, app: App, data: dict) -> str:
    parts = (message.text or "").split("|")
    if len(parts) != 2:
        raise validators.Invalid("Use the format: title | price")
    title = parts[0].strip()
    if not title or len(title) > 60:
        raise validators.Invalid("Title must be 1–60 characters.")
    stars = validators.integer(parts[1], 1, MAX_STARS)
    pid = await app.db.run(lambda c: c.execute(
        "INSERT INTO paid_posts(title, stars, created_at) VALUES(?,?,?)",
        (title, stars, now_ts())).lastrowid)
    text, rows = await post_view(app, pid)
    await message.answer(text, reply_markup=markup(rows))
    return "✅ Created. Now set its content with the 📎 Content button."


@action("pp_edit")
async def update(message: Message, app: App, data: dict) -> str:
    field, raw = data["field"], (message.text or "").strip()
    if field == "title":
        if not raw or len(raw) > 60:
            raise validators.Invalid("Title must be 1–60 characters.")
        sql, value = "UPDATE paid_posts SET title=? WHERE id=?", raw
    elif field == "price":
        sql, value = "UPDATE paid_posts SET stars=? WHERE id=?", \
            validators.integer(raw, 1, MAX_STARS)
    else:
        if raw == "-":
            value = ""
        else:
            if not raw or len(raw) > 800:
                raise validators.Invalid("Teaser must be 1–800 characters.")
            value = message.html_text
            try:
                await message.answer(value)
            except TelegramBadRequest:
                raise validators.Invalid("Telegram can't display that formatting.") from None
        sql = "UPDATE paid_posts SET teaser=? WHERE id=?"
    await app.db.execute(sql, value, data["pid"])
    return "✅ Saved."


@action("pp_content")
async def set_content(message: Message, app: App, data: dict) -> str:
    await app.db.execute(
        "UPDATE paid_posts SET from_chat_id=?, message_id=? WHERE id=?",
        message.chat.id, message.message_id, data["pid"])
    return "✅ Content saved. Keep that message in this chat: I copy it from here."


@action("pp_post")
async def publish(message: Message, app: App, data: dict) -> str:
    origin = getattr(message, "forward_origin", None)
    if origin is not None and getattr(origin, "chat", None):
        ref = str(origin.chat.id)
    else:
        ref = validators.chat_ref(message.text or "")
    chat_id = int(await resolve_chat(app, ref))
    post = await app.db.run(post_service.get, data["pid"])
    if post is None or post["message_id"] is None:
        raise validators.Invalid("Set the content first.")
    text = f"🔒 <b>{esc(post['title'])}</b>\n"
    if post["teaser"]:
        text += f"{post['teaser']}\n"
    text += f"\nUnlock for {post['stars']} ⭐"
    try:
        await app.bot.send_message(chat_id, text, reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(
                text=f"🔓 Unlock — {post['stars']} ⭐", url=_link(app, post["id"]))]]))
    except TelegramAPIError as exc:
        raise validators.Invalid(f"I can't post there: {exc}") from None
    return "✅ Teaser posted."


def build_router() -> Router:
    router = Router(name="admin_posts")
    router.callback_query.register(menu, F.data == "a:pp")
    router.callback_query.register(
        operate, F.data.regexp(
            r"^a:pp:(view|new|title|price|teaser|content|toggle|protect|free|post|preview|del|delok):\d+$"))
    return router
