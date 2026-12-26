"""Telegram Stars API: balance, refunds and reconciliation of missed payments."""
from __future__ import annotations

import logging

from aiogram.exceptions import TelegramAPIError

from keyboards import user as kb
from services import access, channels, messaging, payments, posts, subscriptions
from services.context import App
from utils.text import esc

log = logging.getLogger(__name__)


async def balance(app: App) -> int | None:
    try:
        return (await app.bot.get_my_star_balance()).amount
    except TelegramAPIError as exc:
        log.warning("star balance unavailable: %s", exc)
        return None


async def payment_done(
    app: App, user_id: int, result: str, stars: int, payload: str = ""
) -> None:
    post_order = payments.PostOrder.parse(payload)
    if post_order is not None:
        if result == "applied":
            if await posts.deliver(app, user_id, post_order.post_id):
                await messaging.send(app, user_id, "✅ Payment received. Enjoy!")
            await messaging.notify_admins(
                app, f"⭐ {stars} Stars from <code>{user_id}</code> · paid post #{post_order.post_id}")
        elif result == "unmatched":
            await messaging.send(
                app, user_id, "Your payment was received but needs a manual check. See /paysupport.")
            await messaging.notify_admins(
                app, f"⚠️ Unmatched post payment of {stars} Stars from <code>{user_id}</code>.")
        return
    if result == "applied":
        order = payments.Order.parse(payload)
        cid = order.channel_id if order else 0

        def load(conn):
            if cid:
                return channels.get(conn, cid), channels.sub(conn, user_id, cid)
            return None, subscriptions.get(conn, user_id)

        channel, sub = await app.db.run(load)
        await access.approve_pending(app, user_id)  # the join request they already sent
        links = await access.channel_links(app, [channel]) if channel \
            else await access.premium_links(app)
        name = esc(channel["title"]) if channel else "All access"
        await messaging.send(
            app, user_id,
            f"✅ Payment received.\n{name}: {subscriptions.describe(sub)}",
            reply_markup=kb.links(links),
        )
        await messaging.notify_admins(
            app, f"⭐ {stars} Stars from <code>{user_id}</code> · {name}")
    elif result == "unmatched":
        await messaging.send(
            app, user_id, "Your payment was received but needs a manual check. See /paysupport."
        )
        await messaging.notify_admins(
            app, f"⚠️ Unmatched payment of {stars} Stars from <code>{user_id}</code>. "
                 "Check Payment Management."
        )


async def refund(app: App, payment_id: int) -> str:
    row = await app.db.one("SELECT * FROM payments WHERE id=?", payment_id)
    if row is None or row["status"] == "refunded":
        return "Nothing to refund."
    try:
        await app.bot.refund_star_payment(
            user_id=row["user_id"], telegram_payment_charge_id=row["telegram_charge_id"]
        )
    except TelegramAPIError as exc:
        return f"Telegram refused the refund: {esc(exc)}"
    await app.db.run(payments.mark_refunded, row["telegram_charge_id"])
    await messaging.send(app, row["user_id"], f"↩️ Your payment of {row['stars']} Stars was refunded.")
    return "Refunded."


async def reconcile(app: App) -> int:
    """Apply payments or refunds Telegram knows about but we never processed.

    Covers a crash or database error between payment and grant. Transactions
    older than this database are ignored.
    """
    installed = app.settings.number("installed_at")
    offset = app.settings.number("star_tx_offset")
    applied = 0
    while True:
        page = (await app.bot.get_star_transactions(offset=offset, limit=100)).transactions
        for tx in page:
            if int(tx.date.timestamp()) < installed:
                continue
            source, receiver = tx.source, tx.receiver
            if source is not None and source.type == "user" and source.invoice_payload:
                if not payments.known_payload(source.invoice_payload):
                    continue
                result = await app.db.run(
                    lambda c: payments.apply_payment(
                        c, charge_id=tx.id, provider_charge_id="", user_id=source.user.id,
                        stars=tx.amount, payload=source.invoice_payload,
                    )
                )
                if result != "duplicate":
                    applied += 1
                    await payment_done(app, source.user.id, result, tx.amount, source.invoice_payload)
            elif receiver is not None and receiver.type == "user":
                await app.db.run(payments.mark_refunded, tx.id)
        offset += len(page)
        await app.settings.set("star_tx_offset", str(offset))
        if len(page) < 100:
            return applied
