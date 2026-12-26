"""End-to-end: real aiogram dispatcher, fake Telegram Bot API."""
import itertools
import logging
from datetime import datetime, timezone

import pytest

pytest.importorskip("aiogram")

from aiogram import Bot  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.types import Update  # noqa: E402

from config import Config  # noqa: E402
from main import build_dispatcher, create_app  # noqa: E402
from services import worker  # noqa: E402

ADMIN, ALICE, BOB, BOT_ID = 1, 1001, 1002, 999
MAIN, PREMIUM = -1000000000001, -1000000000002
ids = itertools.count(1)


def tg_user(uid):
    return {"id": uid, "is_bot": uid == BOT_ID, "first_name": f"U{uid}", "username": f"u{uid}"}


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.members = {}

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        self.calls.append((name, method))
        if name in ("SendMessage", "SendInvoice", "EditMessageText"):
            chat_id = method.chat_id or ADMIN
            result = {"message_id": next(ids), "date": 0,
                      "chat": {"id": chat_id, "type": "private"}, "text": "x"}
        elif name == "GetChatMember":
            status = self.members.get((int(method.chat_id), method.user_id), "left")
            result = {"status": status, "user": tg_user(method.user_id)}
        elif name == "CreateChatInviteLink":
            result = {"invite_link": f"https://t.me/+{abs(int(method.chat_id))}{method.name}",
                      "creator": tg_user(BOT_ID), "creates_join_request": True,
                      "is_primary": False, "is_revoked": False}
        elif name == "GetChat":
            result = {"id": int(method.chat_id), "type": "supergroup", "title": "VIP Club",
                      "accent_color_id": 0, "max_reaction_count": 0,
                      "accepted_gift_types": {"unlimited_gifts": False, "limited_gifts": False,
                                              "unique_gifts": False, "premium_subscription": False,
                                              "gifts_from_channels": False}}
        elif name == "CreateInvoiceLink":
            result = "https://t.me/$invoice"
        elif name == "GetStarTransactions":
            result = {"transactions": []}
        elif name == "GetMyStarBalance":
            result = {"amount": 15}
        elif name == "CopyMessage":
            result = {"message_id": next(ids)}
        else:
            result = True
        response = self.check_response(
            bot=bot, method=method, status_code=200,
            content=self.json_dumps({"ok": True, "result": result}))
        return response.result

    def sent(self, name, chat_id=None):
        return [m for n, m in self.calls
                if n == name and (chat_id is None or m.chat_id == chat_id)]


class Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.records = []

    def emit(self, record):
        self.records.append(record)


class Env:
    def __init__(self, loop, app, session):
        self.loop, self.app, self.session = loop, app, session
        self.dp = build_dispatcher(app, throttle=0)

    def run(self, coro):
        return self.loop.run_until_complete(coro)

    def feed(self, **update):
        self.run(self.dp.feed_update(
            self.app.bot, Update.model_validate({"update_id": next(ids), **update})))

    def message(self, uid, text=None, **extra):
        data = {"message_id": next(ids), "date": 0, "chat": {"id": uid, "type": "private"},
                "from": tg_user(uid), **extra}
        if text is not None:
            data["text"] = text
            if text.startswith("/"):
                data["entities"] = [{"type": "bot_command", "offset": 0,
                                     "length": len(text.split()[0])}]
        self.feed(message=data)

    def tap(self, uid, data):
        self.feed(callback_query={
            "id": str(next(ids)), "from": tg_user(uid), "chat_instance": "c", "data": data,
            "message": {"message_id": next(ids), "date": 1, "text": "m",
                        "chat": {"id": uid, "type": "private"}, "from": tg_user(BOT_ID)}})

    def join(self, uid, chat_id):
        self.session.members[(chat_id, uid)] = "member"
        self.feed(chat_member={
            "chat": {"id": chat_id, "type": "supergroup", "title": "G"},
            "from": tg_user(uid), "date": 0,
            "old_chat_member": {"status": "left", "user": tg_user(uid)},
            "new_chat_member": {"status": "member", "user": tg_user(uid)}})

    def join_request(self, uid, chat_id, creator=BOT_ID, name=None):
        self.feed(chat_join_request={
            "chat": {"id": chat_id, "type": "supergroup", "title": "G"},
            "from": tg_user(uid), "user_chat_id": uid, "date": 0,
            "invite_link": {"invite_link": "https://t.me/+x", "creator": tg_user(creator),
                            "name": name,
                            "creates_join_request": True, "is_primary": False,
                            "is_revoked": False}})

    def one(self, sql, *params):
        return self.run(self.app.db.one(sql, *params))


@pytest.fixture
def env(loop, tmp_path):
    session = FakeSession()
    bot = Bot(f"{BOT_ID}:TEST", session=session,
              default=DefaultBotProperties(parse_mode="HTML"))
    app = loop.run_until_complete(
        create_app(Config(bot.token, ADMIN, tmp_path / "bot.db"), bot))
    app.bot_username = "TestBot"
    errors = Errors()
    logging.getLogger().addHandler(errors)
    env = Env(loop, app, session)
    env.run(app.settings.set("main_chat_id", str(MAIN)))
    env.run(app.db.execute(
        "INSERT INTO channels(title, description, chat_id, trial_minutes) "
        "VALUES('VIP Club', 'Best signals', ?, 5)", PREMIUM))
    env.run(app.settings.set("trial_days", "0"))  # trial tests switch it on
    yield env
    logging.getLogger().removeHandler(errors)
    env.run(app.stop_tasks())
    env.run(app.db.close())
    assert not errors.records, [r.getMessage() + str(r.exc_info) for r in errors.records]


def test_update_types_include_membership(env):
    used = set(env.dp.resolve_used_update_types())
    assert {"message", "callback_query", "pre_checkout_query", "chat_member",
            "chat_join_request", "my_chat_member"} <= used


def test_start_shows_four_buttons(env):
    env.message(ALICE, "/start")
    rows = env.session.sent("SendMessage", ALICE)[0].reply_markup.inline_keyboard
    assert len(rows) == 4
    assert rows[0][0].url.startswith("https://t.me/share/url?")
    assert "ref_1001" in rows[0][0].url


def test_admin_panel_is_restricted(env):
    env.message(ALICE, "/admin")
    env.tap(ALICE, "a:dash")
    env.tap(ALICE, "a:u:life:1001")
    assert not env.session.sent("EditMessageText")
    assert not any("Admin Panel" in m.text for m in env.session.sent("SendMessage", ALICE))
    assert env.one("SELECT * FROM subscriptions") is None


def test_every_admin_section_renders(env):
    env.message(ADMIN, "/start")
    env.message(ADMIN, "/admin")
    home = env.session.sent("SendMessage", ADMIN)[-1].reply_markup.inline_keyboard
    buttons = [b.callback_data for row in home for b in row]
    assert len(buttons) == 17
    for data in buttons + ["a:s:subs", "a:p:view:1", "a:m:view:1", "a:u:view:1",
                           "a:u:buys:1", "a:plist:0", "a:tx:0", "a:admins", "a:c:view:1",
                           "a:c:view:0"]:
        before = len(env.session.calls)
        env.tap(ADMIN, data)
        assert len(env.session.calls) > before, data


def test_admin_edits_setting_and_toggle(env):
    env.tap(ADMIN, "a:e:referral_target:referral")
    env.message(ADMIN, "zero")
    env.message(ADMIN, "5")
    assert env.app.settings.number("referral_target") == 5
    env.tap(ADMIN, "a:t:btn_custom_enabled:buttons")
    assert not env.app.settings.flag("btn_custom_enabled")
    env.tap(ADMIN, "a:p:price:1")
    env.message(ADMIN, "25")
    assert env.one("SELECT stars FROM plans WHERE id=1")[0] == 25


def test_commands_work_while_admin_input_pending(env):
    env.tap(ADMIN, "a:find")
    env.message(ADMIN, "/start")
    assert any("Welcome" in m.text for m in env.session.sent("SendMessage", ADMIN))


def test_stars_payment_flow(env):
    env.message(ALICE, "/start")
    env.tap(ALICE, "u:plan:1")
    invoice = env.session.sent("SendInvoice")[0]
    assert (invoice.currency, invoice.prices[0].amount, invoice.provider_token) == ("XTR", 15, "")
    env.feed(pre_checkout_query={
        "id": "q", "from": tg_user(ALICE), "currency": "XTR", "total_amount": 15,
        "invoice_payload": invoice.payload})
    assert env.session.sent("AnswerPreCheckoutQuery")[-1].ok
    assert env.one("SELECT * FROM subscriptions") is None, "no access before payment"
    payment = {"currency": "XTR", "total_amount": 15, "invoice_payload": invoice.payload,
               "telegram_payment_charge_id": "charge-1", "provider_payment_charge_id": ""}
    env.message(ALICE, successful_payment=payment)
    expires = env.one("SELECT expires_at FROM subscriptions")[0]
    env.message(ALICE, successful_payment=payment)
    assert env.one("SELECT expires_at FROM subscriptions")[0] == expires
    assert env.one("SELECT COUNT(*) FROM payments")[0] == 1
    env.tap(ADMIN, "a:refund_ok:1")
    assert env.session.sent("RefundStarPayment")
    assert env.one("SELECT status FROM payments")[0] == "refunded"


def test_referral_counts_only_after_join(env):
    env.message(ALICE, "/start")
    env.message(BOB, f"/start ref_{ALICE}")
    assert env.one("SELECT referral_total FROM users WHERE user_id=?", ALICE)[0] == 0
    env.join(BOB, MAIN)
    env.join(BOB, MAIN)
    env.message(BOB, f"/start ref_{ALICE}")
    assert env.one("SELECT referral_total FROM users WHERE user_id=?", ALICE)[0] == 1


def test_join_sends_private_welcome_only_to_started_users(env):
    env.join(BOB, MAIN)
    assert not env.session.sent("SendMessage", BOB), "no private message before /start"
    env.message(ALICE, "/start")
    env.run(env.app.db.execute("UPDATE users SET welcomed_at=NULL"))
    before = len(env.session.sent("SendMessage", ALICE))
    env.join(ALICE, MAIN)
    assert len(env.session.sent("SendMessage", ALICE)) == before + 1


def test_join_requests_are_gated(env):
    env.message(ALICE, "/start")
    env.join_request(ALICE, PREMIUM)
    assert not env.session.sent("ApproveChatJoinRequest")
    assert not env.session.sent("DeclineChatJoinRequest"), "unpaid requests stay pending"
    env.join_request(BOB, PREMIUM, creator=ADMIN)
    assert not env.session.sent("ApproveChatJoinRequest"), "other links are left alone"
    env.tap(ADMIN, f"a:u:life:{ALICE}")
    assert env.session.sent("ApproveChatJoinRequest"), "approved as soon as access is granted"


def test_expired_user_is_removed(env):
    env.message(ALICE, "/start")
    env.tap(ADMIN, f"a:u:add:{ALICE}")
    env.message(ADMIN, "2")
    env.session.members[(PREMIUM, ALICE)] = "member"
    env.run(env.app.db.execute("UPDATE subscriptions SET expires_at=1"))
    env.run(worker.tick(env.app))
    assert env.session.sent("BanChatMember", PREMIUM)
    assert env.session.sent("UnbanChatMember", PREMIUM)
    notice = next(m for m in env.session.sent("SendMessage", ALICE) if "has ended" in m.text)
    assert "VIP Club" in notice.text
    buttons = [b for row in notice.reply_markup.inline_keyboard for b in row]
    assert buttons[0].callback_data == "u:buy" and buttons[1].url
    assert env.one("SELECT COUNT(*) FROM removals")[0] == 0


def test_banned_user_is_blocked(env):
    env.message(ALICE, "/start")
    env.tap(ADMIN, f"a:u:ban:{ALICE}")
    env.tap(ALICE, "u:buy")
    assert env.session.sent("AnswerCallbackQuery")[-1].show_alert


def test_broadcast(env):
    env.message(ALICE, "/start")
    env.tap(ADMIN, "a:bc")
    env.message(ADMIN, "Hello all")

    async def finish():
        for task in list(env.app.tasks):
            await task

    env.tap(ADMIN, "a:bcgo:all:5")
    env.run(finish())
    assert env.session.sent("CopyMessage", ALICE)


def test_main_request_gets_instant_welcome_once(env):
    env.join_request(BOB, MAIN, creator=ADMIN)
    sent = env.session.sent("SendMessage", BOB)
    assert len(sent) == 1
    buttons = [b for row in sent[0].reply_markup.inline_keyboard for b in row]
    assert len(buttons) == 4
    assert any(b.url and b.url.endswith("?start=buy") for b in buttons)
    assert not env.session.sent("ApproveChatJoinRequest")
    env.join(BOB, MAIN)
    assert len(env.session.sent("SendMessage", BOB)) == 1


def test_main_request_approved_after_message_when_enabled(env):
    env.run(env.app.settings.set("approve_main_requests", "1"))
    env.join_request(BOB, MAIN, creator=ADMIN)
    names = [n for n, _ in env.session.calls]
    assert names.index("SendMessage") < names.index("ApproveChatJoinRequest")


def test_unpaid_request_is_told_how_to_pay_and_left_pending(env):
    env.join_request(BOB, PREMIUM)
    assert not env.session.sent("DeclineChatJoinRequest")
    button = env.session.sent("SendMessage", BOB)[0].reply_markup.inline_keyboard[0][0]
    assert button.url.endswith("?start=ch_1")


ADVANCED = -1000000000003


def test_free_trial_is_given_once(env):
    env.run(env.app.settings.set("trial_days", "1"))
    env.join_request(BOB, PREMIUM)
    assert len(env.session.sent("ApproveChatJoinRequest")) == 1
    assert any("day(s) free" in m.text for m in env.session.sent("SendMessage", BOB))
    env.run(env.app.db.execute("UPDATE subscriptions SET expires_at=1"))
    env.run(worker.tick(env.app))
    env.join_request(BOB, PREMIUM)
    assert len(env.session.sent("ApproveChatJoinRequest")) == 1, "no second free day"
    assert env.one("SELECT expires_at FROM subscriptions")[0] == 1


def test_group_join_sends_message_only_the_member_sees(env):
    env.join(BOB, MAIN)
    notice = env.session.sent("SendMessage", MAIN)[0]
    assert notice.ephemeral_message_parameters.receiver_user_id == BOB


def test_advanced_requests_are_never_decided(env):
    env.run(env.app.settings.set("advanced_group_id", str(ADVANCED)))
    env.join_request(BOB, ADVANCED)
    assert not env.session.sent("ApproveChatJoinRequest")
    assert not env.session.sent("DeclineChatJoinRequest")
    assert not env.session.sent("CreateChatInviteLink")


def test_fast_access_opens_the_link_directly_without_payment(env):
    link = "https://t.me/+monthlygroup"
    env.run(env.app.settings.set("fast_url", link))
    env.message(ALICE, "/start")
    rows = env.session.sent("SendMessage", ALICE)[0].reply_markup.inline_keyboard
    assert rows[1][0].url == link
    env.tap(ALICE, "u:fast")  # a button on an older message
    last = env.session.sent("SendMessage", ALICE)[-1]
    assert last.reply_markup.inline_keyboard[0][0].url == link
    assert not env.session.sent("SendInvoice")


def test_group_message_has_full_dashboard_with_in_place_payment(env):
    env.join(BOB, MAIN)
    notice = env.session.sent("SendMessage", MAIN)[0]
    buttons = [b for row in notice.reply_markup.inline_keyboard for b in row]
    assert len(buttons) == 4
    assert "ref_1002" in buttons[0].url, "share sends this group's own link"
    assert buttons[2].url == "https://t.me/$invoice"
    assert env.session.sent("CreateInvoiceLink")[0].payload.startswith(f"sub|{BOB}|")


def test_share_counts_once_when_friend_requests_through_the_link(env):
    env.message(ALICE, "/start")
    for _ in range(2):
        env.join_request(BOB, MAIN, name=f"ref_{ALICE}")
    env.join(BOB, MAIN)
    assert env.one("SELECT referral_total FROM users WHERE user_id=?", ALICE)[0] == 1


def test_share_can_wait_for_approval_and_forged_links_are_ignored(env):
    env.run(env.app.settings.set("referral_count_on_request", "0"))
    env.message(ALICE, "/start")
    env.join_request(BOB, MAIN, creator=ADMIN, name=f"ref_{ALICE}")
    assert env.one("SELECT COUNT(*) FROM referral_claims")[0] == 0
    env.join_request(BOB, MAIN, name=f"ref_{ALICE}")
    assert env.one("SELECT referral_total FROM users WHERE user_id=?", ALICE)[0] == 0
    env.join(BOB, MAIN)
    assert env.one("SELECT referral_total FROM users WHERE user_id=?", ALICE)[0] == 1


# ---- paid channels ---------------------------------------------------------
def add_channel_plan(env, days=30, stars=300):
    env.run(env.app.db.execute(
        "INSERT INTO plans(title, days, stars, channel_id) VALUES(?,?,?,1)",
        f"{days} Days", days, stars))
    return env.one("SELECT MAX(id) FROM plans")[0]


def test_catalog_lists_channels_with_description_and_plans(env):
    plan_id = add_channel_plan(env)
    env.message(ALICE, "/start")
    env.tap(ALICE, "u:buy")
    rows = env.session.sent("EditMessageText")[-1].reply_markup.inline_keyboard
    assert [r[0].callback_data for r in rows] == ["u:ch:1", "u:ch:0"]
    env.tap(ALICE, "u:ch:1")
    page = env.session.sent("EditMessageText")[-1]
    assert "VIP Club" in page.text and "Best signals" in page.text
    callbacks = [b.callback_data for row in page.reply_markup.inline_keyboard for b in row]
    assert f"u:plan:{plan_id}" in callbacks and "u:trial:1" in callbacks


def test_channel_payment_grants_only_that_channel_and_approves_pending_request(env):
    plan_id = add_channel_plan(env)
    env.message(ALICE, "/start")
    env.join_request(ALICE, PREMIUM)
    assert not env.session.sent("ApproveChatJoinRequest")
    env.tap(ALICE, f"u:plan:{plan_id}")
    invoice = env.session.sent("SendInvoice")[0]
    assert invoice.title == "VIP Club" and invoice.payload.endswith("|1")
    env.feed(pre_checkout_query={
        "id": "q", "from": tg_user(ALICE), "currency": "XTR", "total_amount": 300,
        "invoice_payload": invoice.payload})
    assert env.session.sent("AnswerPreCheckoutQuery")[-1].ok
    env.message(ALICE, successful_payment={
        "currency": "XTR", "total_amount": 300, "invoice_payload": invoice.payload,
        "telegram_payment_charge_id": "ch-1", "provider_payment_charge_id": ""})
    assert env.session.sent("ApproveChatJoinRequest")
    assert env.one("SELECT channel_id FROM channel_subs")[0] == 1
    assert env.one("SELECT * FROM subscriptions") is None, "not an All-access pass"
    assert env.one("SELECT channel_id FROM payments")[0] == 1
    env.tap(ADMIN, "a:refund_ok:1")
    assert env.session.sent("RefundStarPayment")
    env.run(worker.tick(env.app))
    assert env.one("SELECT expires_at FROM channel_subs")[0] <= env.one(
        "SELECT updated_at FROM channel_subs")[0] + 1


def test_pre_checkout_rejects_wrong_channel(env):
    plan_id = add_channel_plan(env)
    env.message(ALICE, "/start")
    bad = f"sub|{ALICE}|{plan_id}|30|300|0"
    env.feed(pre_checkout_query={
        "id": "q", "from": tg_user(ALICE), "currency": "XTR", "total_amount": 300,
        "invoice_payload": bad})
    assert not env.session.sent("AnswerPreCheckoutQuery")[-1].ok


def test_free_trial_approves_then_removes_and_asks_for_payment(env):
    env.message(ALICE, "/start")
    env.tap(ALICE, "u:trial:1")
    howto = env.session.sent("SendMessage", ALICE)[-1]
    assert "5-minute free trial" in howto.text and howto.reply_markup.inline_keyboard[0][0].url
    assert env.one("SELECT COUNT(*) FROM trial_requests")[0] == 1
    assert env.one("SELECT * FROM channel_subs") is None, "clock starts only on joining"
    env.join_request(ALICE, PREMIUM)
    assert env.session.sent("ApproveChatJoinRequest")
    sub = env.one("SELECT expires_at, updated_at, is_trial FROM channel_subs")
    assert sub["is_trial"] == 1 and sub["expires_at"] - sub["updated_at"] == 300
    assert any("has started" in m.text for m in env.session.sent("SendMessage", ALICE))
    env.session.members[(PREMIUM, ALICE)] = "member"
    env.run(env.app.db.execute("UPDATE channel_subs SET expires_at=1"))
    env.run(worker.tick(env.app))
    assert env.session.sent("BanChatMember", PREMIUM)
    assert env.session.sent("UnbanChatMember", PREMIUM)
    ended = env.session.sent("SendMessage", ALICE)[-1]
    assert "trial" in ended.text and ended.reply_markup.inline_keyboard[0][0].callback_data == "u:ch:1"
    env.tap(ALICE, "u:trial:1")
    assert "already used" in env.session.sent("AnswerCallbackQuery")[-1].text
    env.join_request(ALICE, PREMIUM)
    assert len(env.session.sent("ApproveChatJoinRequest")) == 1, "no second trial"


def test_trial_minutes_are_editable_and_two_minutes_work(env):
    env.tap(ADMIN, "a:c:trial:1")
    env.message(ADMIN, "2")
    assert env.one("SELECT trial_minutes FROM channels")[0] == 2
    env.message(ALICE, "/start")
    env.tap(ALICE, "u:trial:1")
    env.join_request(ALICE, PREMIUM)
    sub = env.one("SELECT expires_at - updated_at FROM channel_subs")
    assert sub[0] == 120


def test_admin_creates_and_edits_a_paid_channel(env):
    env.tap(ADMIN, "a:c:new:0")
    env.message(ADMIN, "Fast Pro")
    assert env.one("SELECT title FROM channels WHERE id=2")[0] == "Fast Pro"
    env.tap(ADMIN, "a:c:desc:2")
    env.message(ADMIN, "Daily picks")
    env.tap(ADMIN, "a:c:chat:2")
    env.message(ADMIN, "-1000000000009")
    env.tap(ADMIN, "a:p:new:2")
    env.message(ADMIN, "7 Days | 7 | 90")
    row = env.one("SELECT * FROM channels WHERE id=2")
    assert (row["description"], row["chat_id"]) == ("Daily picks", -1000000000009)
    assert env.one("SELECT stars FROM plans WHERE channel_id=2")[0] == 90
    env.tap(ADMIN, "a:c:delok:2")
    assert env.one("SELECT COUNT(*) FROM plans WHERE channel_id=2")[0] == 0


def test_all_access_pass_opens_every_channel(env):
    env.message(ALICE, "/start")
    env.tap(ADMIN, f"a:u:life:{ALICE}")
    env.join_request(ALICE, PREMIUM)
    assert env.session.sent("ApproveChatJoinRequest")


PHOTO = [{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]


def make_post(env, stars=50):
    env.tap(ADMIN, "a:pp:new:0")
    env.message(ADMIN, f"Secret signals | {stars}")
    env.tap(ADMIN, "a:pp:content:1")
    env.message(ADMIN, photo=PHOTO)


def test_paid_post_is_sold_once_and_delivered_protected(env):
    make_post(env)
    row = env.one("SELECT title, stars, message_id FROM paid_posts")
    assert (row[0], row[1]) == ("Secret signals", 50) and row[2]
    env.message(ALICE, "/start pp_1")
    assert not env.session.sent("CopyMessage", ALICE), "locked until paid"
    offer = env.session.sent("SendMessage", ALICE)[-1]
    assert offer.reply_markup.inline_keyboard[0][0].callback_data == "u:pp:1"
    env.tap(ALICE, "u:pp:1")
    invoice = env.session.sent("SendInvoice", ALICE)[0]
    assert invoice.prices[0].amount == 50 and invoice.payload.startswith("post|")
    env.feed(pre_checkout_query={
        "id": "q", "from": tg_user(ALICE), "currency": "XTR", "total_amount": 50,
        "invoice_payload": invoice.payload})
    assert env.session.sent("AnswerPreCheckoutQuery")[-1].ok
    pay = {"currency": "XTR", "total_amount": 50, "invoice_payload": invoice.payload,
           "telegram_charge_id": "x", "telegram_payment_charge_id": "post-1",
           "provider_payment_charge_id": ""}
    env.message(ALICE, successful_payment=pay)
    env.message(ALICE, successful_payment=pay)
    copies = env.session.sent("CopyMessage", ALICE)
    assert len(copies) == 1 and copies[0].protect_content is True
    env.message(ALICE, "/start pp_1")  # already owns it: delivered again, not re-sold
    assert len(env.session.sent("CopyMessage", ALICE)) == 2
    assert len(env.session.sent("SendInvoice", ALICE)) == 1
    assert env.one("SELECT COUNT(*) FROM subscriptions")[0] == 0
    env.message(BOB, "/start pp_1")
    assert not env.session.sent("CopyMessage", BOB)
    env.tap(ADMIN, "a:refund_ok:1")
    assert env.one("SELECT COUNT(*) FROM post_unlocks")[0] == 0


def test_hidden_or_unfinished_post_is_not_sold(env):
    env.tap(ADMIN, "a:pp:new:0")
    env.message(ADMIN, "Draft | 10")
    env.tap(ALICE, "u:pp:1")
    assert not env.session.sent("SendInvoice")
    env.tap(ADMIN, "a:pp:view:1")  # every admin screen renders
    env.tap(ADMIN, "a:pp")


def test_captcha_mutes_until_button_and_removes_on_timeout(env):
    env.run(env.app.settings.set("captcha_enabled", "1"))
    env.join(ALICE, MAIN)
    restrict = env.session.sent("RestrictChatMember")[0]
    assert restrict.user_id == ALICE and restrict.permissions.can_send_messages is False
    assert env.one("SELECT COUNT(*) FROM captcha_pending")[0] == 1
    env.tap(BOB, f"cap:{MAIN}:{ALICE}")  # someone else's button does nothing
    assert env.one("SELECT COUNT(*) FROM captcha_pending")[0] == 1
    env.tap(ALICE, f"cap:{MAIN}:{ALICE}")
    assert env.one("SELECT COUNT(*) FROM captcha_pending")[0] == 0
    assert env.session.sent("RestrictChatMember")[-1].permissions.can_send_messages is True
    env.join(ALICE, MAIN)  # verified people are never asked twice
    assert len(env.session.sent("RestrictChatMember")) == 2

    env.join(BOB, MAIN)
    env.run(env.app.db.execute("UPDATE captcha_pending SET deadline=0"))
    env.run(worker.tick(env.app))
    assert any(m.user_id == BOB for m in env.session.sent("BanChatMember"))
    assert any(m.user_id == BOB for m in env.session.sent("UnbanChatMember"))
    assert env.one("SELECT COUNT(*) FROM captcha_pending")[0] == 0


def test_captcha_is_off_by_default(env):
    env.join(ALICE, MAIN)
    assert not env.session.sent("RestrictChatMember")
