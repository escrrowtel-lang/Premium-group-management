from __future__ import annotations

from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup

from services.settings import Settings


def markup(rows: list[list[Button]]) -> InlineKeyboardMarkup | None:
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def cb(text: str, data: str) -> Button:
    return Button(text=text, callback_data=data)


def link(text: str, url: str) -> Button:
    return Button(text=text, url=url)


def links(items: list[tuple[str, str]]) -> InlineKeyboardMarkup | None:
    return markup([[link(text, url)] for text, url in items])


def welcome(s: Settings, share: str) -> InlineKeyboardMarkup | None:
    rows = []
    if s.flag("btn_share_enabled") and s.flag("referral_enabled"):
        rows.append([link(s.get("btn_share_text"), share)])
    if s.flag("btn_fast_enabled"):
        rows.append([cb(s.get("btn_fast_text"), "u:fast")])
    if s.flag("btn_pay_enabled") and s.flag("payments_enabled"):
        rows.append([cb(s.get("btn_pay_text"), "u:buy")])
    if s.flag("btn_custom_enabled"):
        url = s.get("custom_url")
        title = s.get("btn_custom_text")
        rows.append([link(title, url) if url else cb(title, "u:custom")])
    return markup(rows)


def plans(rows) -> InlineKeyboardMarkup | None:
    return markup([[cb(f"{p['title']} — {p['stars']} ⭐", f"u:plan:{p['id']}")] for p in rows])


def renew() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[cb("⭐ Renew", "u:buy")]])
