"""Broadcast: send any message, choose the audience, confirm."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb, markup
from services import broadcast, users
from services.context import App

LABELS = {"all": "Everyone", "active": "Subscribers", "inactive": "Non-subscribers"}


async def start(query: CallbackQuery, state: FSMContext) -> None:
    await ask(query, state, "📣 Send the message to broadcast (text, photo, video…).", "broadcast")


@action("broadcast")
async def draft(message: Message, app: App, data: dict) -> str:
    rows = []
    for key, label in LABELS.items():
        count = len(await broadcast.recipients(app, key))
        rows.append([cb(f"Send to {label} ({count})", f"a:bcgo:{key}:{message.message_id}")])
    rows.append([cb("✖️ Cancel", "a:home")])
    await message.reply("Who should receive this message?", reply_markup=markup(rows))
    return "Nothing is sent until you choose an audience."


async def confirm(query: CallbackQuery, app: App) -> None:
    _, _, audience, message_id = query.data.split(":")
    admin_id = query.from_user.id
    await show(query, "📤 Broadcast started. You'll get a report when it finishes.", [akb.back()])
    await app.db.run(users.log, admin_id, "broadcast", audience)
    app.spawn(broadcast.run(app, admin_id, admin_id, int(message_id), audience))


def build_router() -> Router:
    router = Router(name="admin_broadcast")
    router.callback_query.register(start, F.data == "a:bc")
    router.callback_query.register(
        confirm, F.data.regexp(r"^a:bcgo:(all|active|inactive):\d+$"))
    return router
