"""Buying a single locked post with Stars."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, LabeledPrice

from keyboards import user as kb
from services import messaging, payments, posts
from services.context import App
from utils.text import esc


async def offer(app: App, user_id: int, post_id: int) -> None:
    """Deliver the post if the user may see it, otherwise show the unlock button."""
    post = await app.db.run(posts.get, post_id)
    if post is None or (not post["enabled"] and user_id != app.config.admin_id):
        await messaging.send(app, user_id, "This post is not available.")
        return
    if await app.db.run(posts.has_access, user_id, post, app.config.admin_id):
        await posts.deliver(app, user_id, post_id)
        return
    text = f"🔒 <b>{esc(post['title'])}</b>\n"
    if post["teaser"]:
        text += f"\n{post['teaser']}\n"
    if not app.settings.flag("payments_enabled"):
        await messaging.send(app, user_id, text + "\nPayments are currently disabled.")
        return
    await messaging.send(
        app, user_id, text + f"\nUnlock this post once for {post['stars']} ⭐.",
        reply_markup=kb.markup([[kb.cb(f"🔓 Unlock — {post['stars']} ⭐", f"u:pp:{post_id}")]]))


async def invoice(query: CallbackQuery, app: App) -> None:
    post_id = int(query.data.rsplit(":", 1)[1])
    user_id = query.from_user.id
    post = await app.db.run(posts.get, post_id)
    if (post is None or not post["enabled"] or post["message_id"] is None
            or not app.settings.flag("payments_enabled")):
        await query.answer("This post is not available.", show_alert=True)
        return
    if await app.db.run(posts.has_access, user_id, post, app.config.admin_id):
        await query.answer()
        await posts.deliver(app, user_id, post_id)
        return
    order = payments.PostOrder(user_id, post_id, post["stars"])
    await app.bot.send_invoice(
        chat_id=user_id, title=post["title"][:32],
        description=f"Unlock “{post['title']}”"[:255], payload=order.payload(),
        currency=payments.CURRENCY, prices=[LabeledPrice(label="Unlock", amount=post["stars"])],
        provider_token="")
    await query.answer()


def build_router() -> Router:
    router = Router(name="posts")
    router.callback_query.register(invoice, F.data.regexp(r"^u:pp:\d+$"))
    return router
