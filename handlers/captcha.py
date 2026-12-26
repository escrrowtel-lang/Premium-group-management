"""The verification button pressed by new group members."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery

from services import captcha
from services.context import App


async def verify(query: CallbackQuery, app: App) -> None:
    _, chat_id, user_id = query.data.split(":")
    if query.from_user.id != int(user_id):
        await query.answer("This button is not for you.", show_alert=True)
        return
    if await captcha.verify(app, int(chat_id), int(user_id)):
        await query.answer("✅ Verified. Welcome!")
    else:
        await query.answer("Already verified.")


def build_router() -> Router:
    router = Router(name="captcha")
    router.callback_query.register(verify, F.data.regexp(r"^cap:-?\d+:\d+$"))
    return router
