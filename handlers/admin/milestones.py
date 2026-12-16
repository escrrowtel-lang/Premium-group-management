"""Referral Milestones editor."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb
from services.context import App
from services.milestones import REWARD_TYPES
from utils import validators
from utils.text import esc

PROMPTS = {
    "count": "Send the number of successful referrals required.",
    "days": "Send the extra subscription days (0 for none).",
    "msg": "Send the reward message. Telegram formatting is kept.",
    "link": "Send the Advanced Group (or reward) invite link, or - to clear.",
}


async def menu_view(app: App) -> tuple[str, list]:
    items = await app.db.all("SELECT * FROM milestones ORDER BY required_count")
    rows = [[cb(f"{'✅' if m['enabled'] else '🚫'} {m['required_count']} refs → {m['reward_type']}",
                f"a:m:view:{m['id']}")] for m in items]
    rows.append([cb("➕ New milestone", "a:m:new:0")])
    rows.append(akb.back())
    return "<b>🏆 Referral Milestones</b>\nEach unlocks once per user.", rows


async def item_view(app: App, mid: int) -> tuple[str, list]:
    m = await app.db.one("SELECT * FROM milestones WHERE id=?", mid)
    if m is None:
        return await menu_view(app)
    text = (f"<b>Milestone</b>\nReferrals: {m['required_count']}\nReward: {m['reward_type']}\n"
            f"Extra days: {m['extra_days']}\nLink: {esc(m['invite_link']) or '—'}\n\n"
            f"Message:\n{m['message'] or '—'}")
    rows = [
        [cb("🔢 Count", f"a:m:count:{mid}"), cb("🔁 Reward type", f"a:m:type:{mid}")],
        [cb("➕ Extra days", f"a:m:days:{mid}"), cb("💬 Message", f"a:m:msg:{mid}")],
        [cb("🔗 Invite link", f"a:m:link:{mid}"),
         cb("🚫 Disable" if m["enabled"] else "✅ Enable", f"a:m:toggle:{mid}")],
        [cb("🗑 Delete", f"a:m:del:{mid}")],
        akb.back("a:ms"),
    ]
    return text, rows


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show(query, *await menu_view(app))


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    mid = int(raw)
    if op in PROMPTS:
        await ask(query, state, PROMPTS[op], "ms_edit", back="a:ms", mid=mid, field=op)
        return
    if op == "new":
        await ask(query, state, PROMPTS["count"], "ms_new", back="a:ms")
        return
    if op == "toggle":
        await app.db.execute("UPDATE milestones SET enabled=1-enabled WHERE id=?", mid)
    elif op == "type":
        m = await app.db.one("SELECT reward_type FROM milestones WHERE id=?", mid)
        if m is not None:
            index = (REWARD_TYPES.index(m["reward_type"]) + 1) % len(REWARD_TYPES)
            await app.db.execute("UPDATE milestones SET reward_type=? WHERE id=?",
                                 REWARD_TYPES[index], mid)
    elif op == "del":
        await app.db.execute("DELETE FROM milestones WHERE id=?", mid)
        await show(query, *await menu_view(app))
        return
    await show(query, *await item_view(app, mid))


@action("ms_new")
async def create(message: Message, app: App, data: dict) -> str:
    count = validators.integer(message.text or "", 1, 1_000_000)
    await app.db.execute(
        "INSERT INTO milestones(required_count, reward_type, message) VALUES(?, 'message', ?)",
        count, "🏆 Referral milestone reached!")
    return "✅ Created. Open it to set the reward."


@action("ms_edit")
async def update(message: Message, app: App, data: dict) -> str:
    field, raw = data["field"], (message.text or "").strip()
    if not raw:
        raise validators.Invalid("Please send text.")
    if field == "count":
        sql, value = "UPDATE milestones SET required_count=? WHERE id=?", \
            validators.integer(raw, 1, 1_000_000)
    elif field == "days":
        sql, value = "UPDATE milestones SET extra_days=? WHERE id=?", \
            validators.integer(raw, 0, 36500)
    elif field == "link":
        sql, value = "UPDATE milestones SET invite_link=? WHERE id=?", \
            "" if raw == "-" else validators.url(raw)
    else:
        if len(raw) > 2000:
            raise validators.Invalid("Keep the message under 2000 characters.")
        sql, value = "UPDATE milestones SET message=? WHERE id=?", message.html_text
    await app.db.execute(sql, value, data["mid"])
    return "✅ Saved."


def build_router() -> Router:
    router = Router(name="admin_milestones")
    router.callback_query.register(menu, F.data == "a:ms")
    router.callback_query.register(
        operate, F.data.regexp(r"^a:m:(view|toggle|type|del|new|count|days|msg|link):\d+$"))
    return router
