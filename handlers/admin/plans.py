"""Plans (price and duration) of a paid channel or of All access."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.channels import channel_view
from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb
from services.context import App
from utils.text import esc
from utils.validators import Invalid, integer

MAX_STARS = 100_000


def _length(days: int) -> str:
    return "Lifetime" if days == 0 else f"{days} day(s)"


async def plan_view(app: App, plan_id: int) -> tuple[str, list]:
    p = await app.db.one(
        "SELECT p.*, c.title AS ctitle FROM plans p LEFT JOIN channels c ON c.id=p.channel_id "
        "WHERE p.id=?", plan_id)
    if p is None:
        return "Plan not found.", [akb.back("a:subs")]
    where = esc(p["ctitle"]) if p["channel_id"] else "All access"
    text = (f"<b>{esc(p['title'])}</b> · {where}\nDuration: {_length(p['days'])}\n"
            f"Price: {p['stars']} ⭐\nOffered: {'yes' if p['enabled'] else 'no'}")
    rows = [
        [cb("💰 Price", f"a:p:price:{plan_id}"), cb("⏳ Duration", f"a:p:days:{plan_id}")],
        [cb("🏷 Name", f"a:p:title:{plan_id}"),
         cb("🚫 Disable" if p["enabled"] else "✅ Enable", f"a:p:toggle:{plan_id}")],
        [cb("🗑 Delete", f"a:p:del:{plan_id}")],
        akb.back(f"a:c:view:{p['channel_id']}"),
    ]
    return text, rows


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    ident = int(raw)
    if op == "new":  # ident is the channel id (0 = All access)
        await ask(query, state, "Send: <code>name | days | stars</code>\n"
                  "Use 0 days for lifetime. Example: <code>30 Days | 30 | 300</code>",
                  "plan_new", back=f"a:c:view:{ident}", cid=ident)
        return
    plan = await app.db.one("SELECT * FROM plans WHERE id=?", ident)
    if plan is None:
        await query.answer("Plan not found.", show_alert=True)
        return
    cid = plan["channel_id"]
    if op == "view":
        await show(query, *await plan_view(app, ident))
    elif op == "toggle":
        await app.db.execute("UPDATE plans SET enabled=1-enabled WHERE id=?", ident)
        await show(query, *await plan_view(app, ident))
    elif op == "del":
        await app.db.execute("DELETE FROM plans WHERE id=?", ident)
        await show(query, *await channel_view(app, cid))
    else:
        prompt = {"price": "Send the price in Stars.",
                  "days": "Send the duration in days (0 = lifetime).",
                  "title": "Send the new plan name."}[op]
        await ask(query, state, prompt, "plan_edit", back=f"a:c:view:{cid}",
                  plan_id=ident, field=op)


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
    await app.db.execute("INSERT INTO plans(title, days, stars, channel_id) VALUES(?,?,?,?)",
                         title, days, price, data["cid"])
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
    router.callback_query.register(
        operate, F.data.regexp(r"^a:p:(view|toggle|del|new|price|days|title):\d+$"))
    return router
