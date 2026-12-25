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


def welcome(
    s: Settings,
    share: str,
    start_url: str | None = None,
    pay_links: list[tuple[str, str]] | None = None,
) -> InlineKeyboardMarkup | None:
    """``start_url``: the user never pressed Start, so buttons open the bot.
    ``pay_links``: (label, invoice URL) pairs that open payment in place; used in
    groups, where a button must never post anything publicly."""

    def action(text: str, data: str, payload: str) -> Button:
        return link(text, f"{start_url}{payload}") if start_url else cb(text, data)

    rows = []
    if s.flag("btn_share_enabled") and s.flag("referral_enabled"):
        rows.append([link(s.get("btn_share_text"), share)])
    if s.flag("btn_fast_enabled"):
        url, title = s.get("fast_url"), s.get("btn_fast_text")
        rows.append([link(title, url) if url else action(title, "u:fast", "welcome")])
    if s.flag("btn_pay_enabled") and s.flag("payments_enabled"):
        if pay_links is None:
            rows.append([action(s.get("btn_pay_text"), "u:buy", "buy")])
        else:
            rows += [[link(text, url)] for text, url in pay_links]
    if s.flag("btn_custom_enabled"):
        url, title = s.get("custom_url"), s.get("btn_custom_text")
        rows.append([link(title, url) if url else action(title, "u:custom", "welcome")])
    return markup(rows)


def plans(rows) -> InlineKeyboardMarkup | None:
    return markup([[cb(f"{p['title']} — {p['stars']} ⭐", f"u:plan:{p['id']}")] for p in rows])


def buy(channel_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[cb("⭐ Buy access", f"u:ch:{channel_id}")]])


def renew() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[cb("⭐ Renew", "u:buy")]])
