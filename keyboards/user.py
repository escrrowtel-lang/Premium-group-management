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


def welcome(s: Settings, share: str, start_url: str | None = None) -> InlineKeyboardMarkup | None:
    """``start_url`` is set for people who never pressed Start: buttons then
    open the bot, which Telegram requires before it lets us message them later."""

    def action(text: str, data: str, payload: str) -> Button:
        return link(text, f"{start_url}{payload}") if start_url else cb(text, data)

    rows = []
    if s.flag("btn_share_enabled") and s.flag("referral_enabled"):
        rows.append([link(s.get("btn_share_text"), share)])
    if s.flag("btn_fast_enabled"):
        url, title = s.get("fast_url"), s.get("btn_fast_text")
        rows.append([link(title, url) if url else action(title, "u:fast", "welcome")])
    if s.flag("btn_pay_enabled") and s.flag("payments_enabled"):
        rows.append([action(s.get("btn_pay_text"), "u:buy", "buy")])
    if s.flag("btn_custom_enabled"):
        url = s.get("custom_url")
        title = s.get("btn_custom_text")
        rows.append([link(title, url) if url else action(title, "u:custom", "welcome")])
    return markup(rows)


def plans(rows) -> InlineKeyboardMarkup | None:
    return markup([[cb(f"{p['title']} — {p['stars']} ⭐", f"u:plan:{p['id']}")] for p in rows])


def renew() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[cb("⭐ Renew", "u:buy")]])
