"""Subscription Management: plans, prices, durations."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb
from services.context import App
from utils.text import esc
from utils.validators import Invalid, integer

MAX_STARS = 100_000


def _length(days: int) -> str:
    return "Lifetime" if days == 0 else f"{days} day(s)"


async def menu_view(app: App) -> tuple[str, list]:
    plans = await app.db.all("SELECT * FROM plans ORDER BY days=0, days")
    rows = [[cb(f"{'✅' if p['enabled'] else '🚫'} {p['title']} · {p['stars']}⭐",
                f"a:p:view:{p['id']}")] for p in plans]
    rows.append([cb("➕ New plan", "a:p:new:0")])
    rows += akb.setting_rows(app.settings, "subs")
    rows.append(akb.back())
    return "<b>📅 Subscription Management</b>\n✅ plans are offered to users.", rows


async def plan_view(app: App, plan_id: int) -> tuple[str, list]:
    p = await app.db.one("SELECT * FROM plans WHERE id=?", plan_id)
    if p is None:
        return await menu_view(app)
    text = (f"<b>{esc(p['title'])}</b>\nDuration: {_length(p['days'])}\n"
            f"Price: {p['stars']} ⭐\nOffered: {'yes' if p['enabled'] else 'no'}")
    rows = [
        [cb("💰 Price", f"a:p:price:{plan_id}"), cb("⏳ Duration", f"a:p:days:{plan_id}")],
        [cb("🏷 Name", f"a:p:title:{plan_id}"),
         cb("🚫 Disable" if p["enabled"] else "✅ Enable", f"a:p:toggle:{plan_id}")],
        [cb("🗑 Delete", f"a:p:del:{plan_id}")],
        akb.back("a:subs"),
    ]
    return text, rows


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show(query, *await menu_view(app))


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    plan_id = int(raw)
    if op == "view":
        await show(query, *await plan_view(app, plan_id))
    elif op == "toggle":
        await app.db.execute("UPDATE plans SET enabled=1-enabled WHERE id=?", plan_id)
        await show(query, *await plan_view(app, plan_id))
    elif op == "del":
        await app.db.execute("DELETE FROM plans WHERE id=?", plan_id)
        await show(query, *await menu_view(app))
    elif op == "new":
        await ask(query, state, "Send: <code>name | days | stars</code>\n"
                  "Use 0 days for lifetime. Example: <code>14 Days | 14 | 160</code>",
                  "plan_new", back="a:subs")
    else:
        prompt = {"price": "Send the price in Stars.",
                  "days": "Send the duration in days (0 = lifetime).",
                  "title": "Send the new plan name."}[op]
        await ask(query, state, prompt, "plan_edit", back="a:subs", plan_id=plan_id, field=op)


def _title(raw: str) -> str:
    value = raw.strip()
    if not value or len(value) > 40:
        raise Invalid("Name must be 1–40 characters.")
    return value


@action("plan_new")
async def create(message: Message, app: App, data: dict) -> str:
    parts = (message.text or "").split("|")
    if len(parts) != 3:
        raise Invalid("Use the format: name | days | stars")
    title = _title(parts[0])
    days = integer(parts[1], 0, 36500)
    price = integer(parts[2], 1, MAX_STARS)
    await app.db.execute("INSERT INTO plans(title, days, stars) VALUES(?,?,?)", title, days, price)
    return "✅ Plan created."


@action("plan_edit")
async def update(message: Message, app: App, data: dict) -> str:
    field, raw = data["field"], message.text or ""
    sql = {"price": "UPDATE plans SET stars=? WHERE id=?",
           "days": "UPDATE plans SET days=? WHERE id=?",
           "title": "UPDATE plans SET title=? WHERE id=?"}[field]
    if field == "price":
        value: object = integer(raw, 1, MAX_STARS)
    elif field == "days":
        value = integer(raw, 0, 36500)
    else:
        value = _title(raw)
    await app.db.execute(sql, value, data["plan_id"])
    return "✅ Plan updated."


def build_router() -> Router:
    router = Router(name="admin_plans")
    router.callback_query.register(menu, F.data == "a:subs")
    router.callback_query.register(
        operate, F.data.regexp(r"^a:p:(view|toggle|del|new|price|days|title):\d+$"))
    return router
