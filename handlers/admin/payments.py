"""Payment Management, Stars Earnings and Payment Logs."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from handlers.admin.common import show
from keyboards import admin as akb
from keyboards.user import cb
from services import payments, stars, users
from services.context import App
from utils.text import esc
from utils.timeutil import fmt_ts

PAGE = 8


def _who(row) -> str:
    name = f" @{esc(row['username'])}" if row["username"] else ""
    return f"<code>{row['user_id']}</code>{name}"


async def _page(app: App, page: int):
    return await app.db.all(
        "SELECT p.*, u.username FROM payments p LEFT JOIN users u USING(user_id) "
        "ORDER BY p.id DESC LIMIT ? OFFSET ?", PAGE + 1, page * PAGE)


def _nav(prefix: str, page: int, more: bool) -> list:
    nav = []
    if page:
        nav.append(cb("◀️ Newer", f"{prefix}:{page - 1}"))
    if more:
        nav.append(cb("Older ▶️", f"{prefix}:{page + 1}"))
    return nav


async def menu(query: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    rows = akb.setting_rows(app.settings, "payments")
    rows += [[cb("🔒 Paid posts", "a:pp")], [cb("🧾 Browse / refund payments", "a:plist:0")],
             [cb("🔄 Recover missed payments", "a:reconcile")], akb.back()]
    await show(query, "<b>💳 Payment Management</b>\nPrices are set under Subscriptions.", rows)


async def listing(query: CallbackQuery, app: App) -> None:
    page = int(query.data.split(":")[2])
    items = await _page(app, page)
    rows = [[cb(f"#{p['id']} {p['stars']}⭐ {p['plan_title']} · {p['status']}",
                f"a:pv:{p['id']}")] for p in items[:PAGE]]
    nav = _nav("a:plist", page, len(items) > PAGE)
    if nav:
        rows.append(nav)
    rows.append(akb.back("a:pay"))
    await show(query, "<b>Payments</b>" if items else "No payments yet.", rows)


async def view(query: CallbackQuery, app: App) -> None:
    pid = int(query.data.split(":")[2])
    p = await app.db.one(
        "SELECT p.*, u.username FROM payments p LEFT JOIN users u USING(user_id) WHERE p.id=?", pid)
    if p is None:
        await query.answer("Not found.", show_alert=True)
        return
    text = (f"<b>Payment #{p['id']}</b>\nUser: {_who(p)}\nPlan: {esc(p['plan_title'])}\n"
            f"Stars: {p['stars']}\nStatus: {p['status']}\nDate: {fmt_ts(p['created_at'])}\n"
            f"Telegram charge ID:\n<code>{esc(p['telegram_charge_id'])}</code>")
    rows = [] if p["status"] == "refunded" else [[cb("↩️ Refund", f"a:refund:{pid}")]]
    rows.append(akb.back("a:plist:0"))
    await show(query, text, rows)


async def refund_ask(query: CallbackQuery) -> None:
    pid = int(query.data.split(":")[2])
    await show(query, f"Refund payment #{pid}? The purchased access will be removed.",
               [[cb("Yes, refund", f"a:refund_ok:{pid}")], akb.back(f"a:pv:{pid}")])


async def refund_ok(query: CallbackQuery, app: App) -> None:
    pid = int(query.data.split(":")[2])
    result = await stars.refund(app, pid)
    await app.db.run(users.log, query.from_user.id, "admin_refund", f"#{pid}: {result}")
    await show(query, result, [akb.back(f"a:pv:{pid}")])


async def recover(query: CallbackQuery, app: App) -> None:
    try:
        count = await stars.reconcile(app)
    except TelegramAPIError as exc:
        await query.answer(f"Telegram error: {exc}"[:200], show_alert=True)
        return
    await show(query, f"Done. Recovered payments: {count}.", [akb.back("a:pay")])


async def earnings(query: CallbackQuery, app: App) -> None:
    totals = await app.db.run(payments.totals)
    balance = await stars.balance(app)
    text = (
        "<b>⭐ Stars Earnings</b>\n\n<b>Recorded sales (this database)</b>\n"
        f"Total Stars earned: {totals['earned']}\nSuccessful payments: {totals['payments']}\n"
        f"Refunds: {totals['refunds']} ({totals['refunded_stars']} ⭐)\n\n"
        "<b>Live bot balance (from Telegram)</b>\n"
        f"{'unavailable' if balance is None else f'{balance} ⭐'}\n"
        "<i>The balance differs from sales after withdrawals or other spending.</i>"
    )
    await show(query, text, [[cb("📒 Telegram transactions", "a:tx:0")],
                             [cb("🔄 Refresh", "a:earn")], akb.back()])


async def transactions(query: CallbackQuery, app: App) -> None:
    offset = int(query.data.split(":")[2])
    try:
        items = (await app.bot.get_star_transactions(offset=offset, limit=15)).transactions
    except TelegramAPIError as exc:
        await query.answer(f"Telegram error: {exc}"[:200], show_alert=True)
        return
    lines = []
    for tx in items:
        partner = tx.source or tx.receiver
        user = getattr(partner, "user", None)
        sign = "+" if tx.source else "−"
        lines.append(f"{fmt_ts(int(tx.date.timestamp()))} {sign}{tx.amount}⭐ "
                     f"{user.id if user else getattr(partner, 'type', '')}")
    rows = []
    nav = []
    if offset:
        nav.append(cb("◀️ Earlier", f"a:tx:{max(0, offset - 15)}"))
    if len(items) == 15:
        nav.append(cb("Later ▶️", f"a:tx:{offset + 15}"))
    if nav:
        rows.append(nav)
    rows.append(akb.back("a:earn"))
    await show(query, "<b>Telegram transactions</b> (oldest first)\n"
               + ("\n".join(lines) or "None."), rows)


async def logs(query: CallbackQuery, app: App) -> None:
    page = int(query.data.split(":")[2])
    items = await _page(app, page)
    lines = [f"{fmt_ts(p['created_at'])}\n{_who(p)} · {esc(p['plan_title'])} · {p['stars']}⭐ · "
             f"{p['status']}\n<code>{esc(p['telegram_charge_id'])[:80]}</code>"
             for p in items[:PAGE]]
    nav = _nav("a:plog", page, len(items) > PAGE)
    rows = [nav, akb.back()] if nav else [akb.back()]
    await show(query, "<b>🧾 Payment Logs</b>\n\n" + ("\n\n".join(lines) or "No payments yet."), rows)


def build_router() -> Router:
    router = Router(name="admin_payments")
    router.callback_query.register(menu, F.data == "a:pay")
    router.callback_query.register(listing, F.data.startswith("a:plist:"))
    router.callback_query.register(view, F.data.startswith("a:pv:"))
    router.callback_query.register(refund_ask, F.data.startswith("a:refund:"))
    router.callback_query.register(refund_ok, F.data.startswith("a:refund_ok:"))
    router.callback_query.register(recover, F.data == "a:reconcile")
    router.callback_query.register(earnings, F.data == "a:earn")
    router.callback_query.register(transactions, F.data.startswith("a:tx:"))
    router.callback_query.register(logs, F.data.startswith("a:plog:"))
    return router
