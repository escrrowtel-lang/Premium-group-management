"""User Management: lookup, subscription changes, bans, history."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.admin.common import action, ask, show
from keyboards import admin as akb
from keyboards.user import cb, markup
from services import access, subscriptions, users
from services.context import App
from utils.text import esc
from utils.timeutil import fmt_ts
from utils.validators import Invalid, integer


async def card(app: App, user_id: int) -> tuple[str, list]:
    def load(conn):
        user = users.get(conn, user_id)
        sub = subscriptions.get(conn, user_id)
        spent = conn.execute(
            "SELECT COALESCE(SUM(stars),0), COUNT(*) FROM payments "
            "WHERE user_id=? AND status!='refunded'", (user_id,)).fetchone()
        held = conn.execute(
            "SELECT s.*, c.title FROM channel_subs s JOIN channels c ON c.id=s.channel_id "
            "WHERE s.user_id=?", (user_id,)).fetchall()
        return user, sub, spent, held

    user, sub, spent, held = await app.db.run(load)
    extra = "".join(
        f"📺 {esc(h['title'])}: {subscriptions.describe(h)}"
        f"{' (trial)' if h['is_trial'] else ''}\n" for h in held)
    name = f"@{esc(user['username'])}" if user["username"] else "—"
    text = (
        f"<b>{esc(user['first_name']) or 'User'}</b>\nID: <code>{user_id}</code>\n"
        f"Username: {name}\nJoined bot: {fmt_ts(user['started_at'])}\n"
        f"All-access: {subscriptions.describe(sub)}\n{extra}"
        f"Referral balance: {user['referral_total']} total, {user['referral_progress']} toward "
        f"next reward, {user['referral_days']} days earned\n"
        f"Stars spent: {spent[0]} ({spent[1]} purchases)\n"
        f"Banned: {'yes' if user['is_banned'] else 'no'}"
    )
    rows = [
        [cb("➕ Add days", f"a:u:add:{user_id}"), cb("➖ Remove days", f"a:u:sub:{user_id}")],
        [cb("♾ Lifetime", f"a:u:life:{user_id}"), cb("⛔ Revoke access", f"a:u:revoke:{user_id}")],
        [cb("✅ Unban", f"a:u:unban:{user_id}") if user["is_banned"]
         else cb("🚫 Ban", f"a:u:ban:{user_id}")],
        [cb("🧾 Purchases", f"a:u:buys:{user_id}"), cb("🔄 Refresh", f"a:u:view:{user_id}")],
        akb.back("a:users"),
    ]
    return text, rows


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    recent = await app.db.all("SELECT * FROM users ORDER BY created_at DESC LIMIT 8")
    rows = [[cb("🔍 Find by ID or @username", "a:find")]]
    rows += [[cb(f"{r['first_name'] or '—'} · {r['user_id']}", f"a:u:view:{r['user_id']}")]
             for r in recent]
    rows.append(akb.back())
    await show(query, "<b>👤 User Management</b>\nRecent users:", rows)


async def find(query: CallbackQuery, state: FSMContext) -> None:
    await ask(query, state, "Send a user ID or @username.", "find_user", back="a:users")


@action("find_user")
async def found(message: Message, app: App, data: dict) -> str:
    user = await app.db.run(users.find, message.text or "")
    if user is None:
        raise Invalid("No such user. They must have started the bot or joined a configured chat.")
    text, rows = await card(app, user["user_id"])
    await message.answer(text, reply_markup=markup(rows))
    return "Done."


async def operate(query: CallbackQuery, state: FSMContext, app: App) -> None:
    _, _, op, raw = query.data.split(":")
    user_id = int(raw)
    if await app.db.run(users.get, user_id) is None:
        await query.answer("User not found.", show_alert=True)
        return
    if op in ("add", "sub"):
        verb = "add to" if op == "add" else "remove from"
        await ask(query, state, f"How many days should I {verb} <code>{user_id}</code>?",
                  "user_days", back="a:users", user_id=user_id, op=op)
        return
    if op == "buys":
        rows = await app.db.all(
            "SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 20", user_id)
        lines = [f"{fmt_ts(r['created_at'])} · {esc(r['plan_title'])} · {r['stars']}⭐ · "
                 f"{r['status']}" for r in rows]
        await show(query, "<b>Purchase history</b>\n" + ("\n".join(lines) or "No purchases."),
                   [akb.back(f"a:u:view:{user_id}")])
        return
    if op == "ban":
        if await app.db.run(users.is_admin, user_id, app.config.admin_id):
            await query.answer("Admins can't be banned.", show_alert=True)
            return
        await access.ban(app, user_id)
    elif op == "unban":
        await access.unban(app, user_id)
    elif op in ("life", "revoke"):
        change = subscriptions.set_lifetime if op == "life" else subscriptions.revoke

        def work(conn):
            change(conn, user_id)
            users.log(conn, user_id, f"admin_{op}", f"by {query.from_user.id}")

        await app.db.run(work)
        if op == "life":
            await access.approve_pending(app, user_id)
    await show(query, *await card(app, user_id))


@action("user_days")
async def change_days(message: Message, app: App, data: dict) -> str:
    days = integer(message.text or "", 1, 36500)
    user_id, op = data["user_id"], data["op"]

    def work(conn):
        sub = subscriptions.get(conn, user_id)
        if sub is not None and sub["is_lifetime"]:
            raise Invalid("This user has lifetime access. Use Revoke access instead.")
        fn = subscriptions.add_days if op == "add" else subscriptions.remove_days
        fn(conn, user_id, days)
        users.log(conn, user_id, f"admin_{op}_days", f"{days} by {message.from_user.id}")
        return subscriptions.get(conn, user_id)

    sub = await app.db.run(work)
    if op == "add":
        await access.approve_pending(app, user_id)
    return f"✅ Updated.\n{subscriptions.describe(sub)}"


def build_router() -> Router:
    router = Router(name="admin_users")
    router.callback_query.register(menu, F.data == "a:users")
    router.callback_query.register(find, F.data == "a:find")
    router.callback_query.register(
        operate, F.data.regexp(r"^a:u:(view|add|sub|life|revoke|ban|unban|buys):\d+$"))
    return router
