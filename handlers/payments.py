"""Telegram Stars checkout: invoice, pre-checkout, success, refund."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from services import payments, stars
from services.context import App
from utils.text import render


async def send_invoice(query: CallbackQuery, app: App) -> None:
    plan_id = query.data.rsplit(":", 1)[1]
    plan = await app.db.one(
        "SELECT p.*, c.title AS ctitle, c.enabled AS cenabled, c.chat_id AS cchat FROM plans p "
        "LEFT JOIN channels c ON c.id=p.channel_id WHERE p.id=? AND p.enabled=1", int(plan_id))
    if (plan is None or not app.settings.flag("payments_enabled")
            or (plan["channel_id"] and (not plan["cenabled"] or plan["cchat"] is None))):
        await query.answer("This plan is not available.", show_alert=True)
        return
    user_id = query.from_user.id
    order = payments.Order(user_id, plan["id"], plan["days"], plan["stars"], plan["channel_id"])
    label = f"{plan['ctitle']} · {plan['title']}" if plan["channel_id"] else plan["title"]
    title = plan["ctitle"] if plan["channel_id"] else app.settings.get("invoice_title")
    await app.bot.send_invoice(
        chat_id=user_id,
        title=title[:32],
        description=render(app.settings.get("invoice_description"), plan=label)[:255],
        payload=order.payload(),
        currency=payments.CURRENCY,
        prices=[LabeledPrice(label=plan["title"], amount=plan["stars"])],
        provider_token="",  # empty for Telegram Stars
    )
    await query.answer()


async def pre_checkout(query: PreCheckoutQuery, app: App) -> None:
    error = "Payments are currently disabled."
    if app.settings.flag("payments_enabled") and app.settings.flag("bot_enabled"):
        error = await app.db.run(
            payments.check_pre_checkout, query.from_user.id, query.currency,
            query.total_amount, query.invoice_payload,
        )
    await query.answer(ok=error is None, error_message=error)


async def paid(message: Message, app: App) -> None:
    info = message.successful_payment
    if info.currency != payments.CURRENCY:
        return
    user_id = message.from_user.id
    result = await app.db.run(
        lambda c: payments.apply_payment(
            c, charge_id=info.telegram_payment_charge_id,
            provider_charge_id=info.provider_payment_charge_id or "",
            user_id=user_id, stars=info.total_amount, payload=info.invoice_payload,
        )
    )
    await stars.payment_done(app, user_id, result, info.total_amount, info.invoice_payload)


async def refunded(message: Message, app: App) -> None:
    await app.db.run(payments.mark_refunded, message.refunded_payment.telegram_payment_charge_id)


def build_router() -> Router:
    router = Router(name="payments")
    router.callback_query.register(send_invoice, F.data.regexp(r"^u:plan:\d+$"))
    router.pre_checkout_query.register(pre_checkout)
    router.message.register(paid, F.successful_payment)
    router.message.register(refunded, F.refunded_payment)
    return router
