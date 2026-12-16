"""Shared admin helpers and the single "waiting for text input" state."""
from __future__ import annotations

from typing import Awaitable, Callable

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from keyboards import admin as akb
from keyboards.user import cb, markup
from services.context import App
from utils.validators import Invalid


class Input(StatesGroup):
    waiting = State()


# action name -> coroutine(message, app, data) returning the reply text
ACTIONS: dict[str, Callable[[Message, App, dict], Awaitable[str]]] = {}


def action(name: str):
    def register(fn):
        ACTIONS[name] = fn
        return fn

    return register


async def show(query: CallbackQuery, text: str, rows: list) -> None:
    """Edit the panel message in place."""
    try:
        await query.message.edit_text(text[:4000], reply_markup=markup(rows),
                                      disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            await query.message.answer(text[:4000], reply_markup=markup(rows))
    await query.answer()


async def ask(query: CallbackQuery, state: FSMContext, prompt: str, name: str,
              back: str = "a:home", **data) -> None:
    await state.set_state(Input.waiting)
    await state.set_data({"action": name, "back": back, **data})
    await query.message.answer(f"{prompt}\n\nSend /cancel to abort.",
                               reply_markup=markup([[cb("✖️ Cancel", back)]]))
    await query.answer()


async def open_panel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("🛠 <b>Admin Panel</b>", reply_markup=akb.home())


async def cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Cancelled.", reply_markup=akb.home())


async def received(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    handler = ACTIONS.get(data.get("action", ""))
    if handler is None:
        await state.clear()
        return
    try:
        reply = await handler(message, app, data)
    except Invalid as exc:
        await message.answer(f"⚠️ {exc}\nTry again or send /cancel.", parse_mode=None)
        return
    # A handler may start a follow-up step by changing the state data.
    if (await state.get_data()) == data:
        await state.clear()
    await message.answer(reply, reply_markup=markup([akb.back(data.get("back", "a:home"))]))


def build_router() -> Router:
    router = Router(name="admin_common")
    router.message.register(open_panel, Command("admin", "panel"))
    router.message.register(cancel, Command("cancel"))
    return router


def build_input_router() -> Router:
    router = Router(name="admin_input")
    # Commands such as /start must still reach their own handlers.
    router.message.register(received, StateFilter(Input.waiting), ~F.text.startswith("/"))
    return router
