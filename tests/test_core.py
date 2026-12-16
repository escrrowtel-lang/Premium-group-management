"""Business rules and database. Needs only the standard library and pytest."""
import pytest

from config import ConfigError, load_config
from database import Database
from services import milestones, payments, referrals, subscriptions, users
from services.settings import SPECS, Settings, validate
from utils import validators
from utils.logger import redact
from utils.text import parse_ref, referral_link, render, share_url
from utils.timeutil import DAY

NOW = 2_000_000_000


@pytest.fixture
def run(loop, db):
    return lambda fn, *a, **kw: loop.run_until_complete(db.run(lambda c: fn(c, *a, **kw)))


def make_user(run, uid, started=True):
    run(users.upsert, uid, f"user{uid}", f"U{uid}")
    if started:
        run(lambda c: c.execute("UPDATE users SET started_at=? WHERE user_id=?", (NOW, uid)))


def sub(run, uid):
    return run(subscriptions.get, uid)


# ---- config and startup -------------------------------------------------
def test_config_needs_only_two_variables():
    cfg = load_config({"BOT_TOKEN": "123456:abc", "ADMIN_ID": "42"})
    assert cfg.admin_id == 42
    assert "abc" not in repr(cfg)


@pytest.mark.parametrize("env", [{}, {"BOT_TOKEN": "123:x"}, {"ADMIN_ID": "1"},
                                 {"BOT_TOKEN": "123:x", "ADMIN_ID": "me"}])
def test_config_rejects_bad_values(env):
    with pytest.raises(ConfigError):
        load_config(env)


def test_database_is_created_and_seeded_once(loop, tmp_path):
    path = tmp_path / "nested" / "bot.db"
    for _ in range(2):
        database = Database(path)
        loop.run_until_complete(database.connect())
        plans = loop.run_until_complete(database.all("SELECT * FROM plans"))
        tables = {r[0] for r in loop.run_until_complete(
            database.all("SELECT name FROM sqlite_master WHERE type='table'"))}
        loop.run_until_complete(database.close())
    assert path.exists() and len(plans) == 4
    day = next(p for p in plans if p["days"] == 1)
    assert (day["stars"], day["enabled"]) == (15, 1)
    assert {"users", "subscriptions", "payments", "referral_claims", "settings"} <= tables


def test_failed_transaction_rolls_back(run):
    def boom(c):
        users.upsert(c, 1, None, "x")
        raise RuntimeError

    with pytest.raises(RuntimeError):
        run(boom)
    assert run(users.get, 1) is None


def test_settings_persist(loop, db):
    s = Settings(db)
    loop.run_until_complete(s.load())
    assert s.number("referral_target") == 3 and s.number("referral_reward_days") == 1
    loop.run_until_complete(s.set("referral_target", "5"))
    again = Settings(db)
    loop.run_until_complete(again.load())
    assert again.number("referral_target") == 5


# ---- admin authorization ------------------------------------------------
def test_admin_authorization(run):
    assert run(users.is_admin, 1, 1)
    assert not run(users.is_admin, 2, 1)
    run(users.add_admin, 2)
    assert run(users.is_admin, 2, 1)
    run(users.remove_admin, 2)
    assert not run(users.is_admin, 2, 1)


# ---- subscriptions ------------------------------------------------------
def test_extension_keeps_remaining_time(run):
    make_user(run, 1)
    run(subscriptions.add_days, 1, 7, NOW)
    run(subscriptions.add_days, 1, 1, NOW + DAY)
    assert sub(run, 1)["expires_at"] == NOW + 8 * DAY


def test_extension_after_expiry_starts_now(run):
    make_user(run, 1)
    run(subscriptions.add_days, 1, 1, NOW)
    run(subscriptions.add_days, 1, 1, NOW + 5 * DAY)
    assert sub(run, 1)["expires_at"] == NOW + 6 * DAY


def test_lifetime_and_removing_days(run):
    make_user(run, 1)
    run(subscriptions.add_days, 1, 10, NOW)
    run(subscriptions.remove_days, 1, 3, NOW)
    assert sub(run, 1)["expires_at"] == NOW + 7 * DAY
    run(subscriptions.set_lifetime, 1, NOW)
    assert subscriptions.is_active(sub(run, 1), NOW + 10_000 * DAY)
    assert run(subscriptions.expire_due, [-100], NOW + 10_000 * DAY) == []
    run(subscriptions.revoke, 1, NOW)
    assert not subscriptions.is_active(sub(run, 1), NOW)


def test_expiry_queues_removal_once_and_renewal_cancels_it(run):
    make_user(run, 1)
    run(subscriptions.add_days, 1, 1, NOW)
    assert run(subscriptions.expire_due, [-100, -200], NOW + DAY - 1) == []
    assert run(subscriptions.expire_due, [-100, -200], NOW + DAY) == [1]
    assert run(subscriptions.expire_due, [-100, -200], NOW + DAY) == []
    count = lambda c: c.execute("SELECT COUNT(*) FROM removals").fetchone()[0]
    assert run(count) == 2
    run(subscriptions.add_days, 1, 1, NOW + DAY)
    assert run(count) == 0


def test_reminders_sent_once_and_not_right_after_purchase(run):
    make_user(run, 1)
    run(subscriptions.add_days, 1, 1, NOW)
    assert run(subscriptions.due_reminders, [24, 1], NOW + 60) == []
    later = NOW + DAY - 1800
    assert run(subscriptions.due_reminders, [24, 1], later) == [(1, NOW + DAY)]
    assert run(subscriptions.due_reminders, [24, 1], later) == []


# ---- payments -----------------------------------------------------------
def order(run, uid):
    plan = run(lambda c: c.execute("SELECT * FROM plans WHERE days=1").fetchone())
    return payments.Order(uid, plan["id"], plan["days"], plan["stars"])


def pay(run, uid, charge, payload, stars=15):
    return run(payments.apply_payment, charge_id=charge, provider_charge_id="p", user_id=uid,
               stars=stars, payload=payload, now=NOW)


def test_pre_checkout_validation(run):
    make_user(run, 1)
    o = order(run, 1)
    check = lambda uid, cur, amt, payload: run(payments.check_pre_checkout, uid, cur, amt, payload)
    assert check(1, "XTR", 15, o.payload()) is None
    assert check(1, "USD", 15, o.payload())
    assert check(1, "XTR", 14, o.payload())
    assert check(2, "XTR", 15, o.payload())
    assert check(1, "XTR", 15, "garbage")
    run(lambda c: c.execute("UPDATE plans SET stars=20 WHERE days=1"))
    assert check(1, "XTR", 15, o.payload()), "stale price must be rejected"
    run(lambda c: c.execute("UPDATE plans SET stars=15 WHERE days=1"))
    run(lambda c: c.execute("UPDATE users SET is_banned=1 WHERE user_id=1"))
    assert check(1, "XTR", 15, o.payload())


def test_payment_applied_exactly_once(run):
    make_user(run, 1)
    payload = order(run, 1).payload()
    assert pay(run, 1, "ch1", payload) == "applied"
    assert pay(run, 1, "ch1", payload) == "duplicate"
    assert sub(run, 1)["expires_at"] == NOW + DAY
    assert run(payments.totals) == {"earned": 15, "payments": 1, "refunds": 0, "refunded_stars": 0}


def test_invalid_payment_is_recorded_without_access(run):
    make_user(run, 1)
    assert pay(run, 1, "ch1", "junk") == "unmatched"
    assert sub(run, 1) is None


def test_refund_takes_back_access_once(run):
    make_user(run, 1)
    pay(run, 1, "ch1", order(run, 1).payload())
    assert run(payments.mark_refunded, "ch1", NOW)
    assert run(payments.mark_refunded, "ch1", NOW) is None
    assert not subscriptions.is_active(sub(run, 1), NOW)
    assert run(payments.totals)["earned"] == 0


# ---- referrals ----------------------------------------------------------
def invite(run, referrer, friend, member=False):
    make_user(run, friend, started=False)
    return run(referrals.register, referrer, friend, member)


def test_referral_links():
    link = referral_link("MyBot", 77)
    assert link == "https://t.me/MyBot?start=ref_77"
    assert parse_ref("ref_77") == 77
    assert parse_ref("ref_x") is None and parse_ref(None) is None
    assert share_url(link, "Hi there").startswith("https://t.me/share/url?url=https%3A%2F%2Ft.me")
    assert "Hi%20there" in share_url(link, "Hi there")


def test_three_referrals_give_one_day(run):
    make_user(run, 1)
    results = []
    for friend in (11, 12, 13, 14):
        assert invite(run, 1, friend) == "pending"
        results.append(run(referrals.confirm, friend, 3, 1, now=NOW))
    assert [(r.progress, r.days_added) for r in results] == [(1, 0), (2, 0), (0, 1), (1, 0)]
    assert results[-1].total == 4
    assert sub(run, 1)["expires_at"] == NOW + DAY


def test_duplicate_self_and_existing_members_rejected(run):
    make_user(run, 1)
    make_user(run, 2)
    assert run(referrals.register, 1, 1, False) == "self"
    assert run(referrals.register, 999, 50, False) == "invalid_referrer"
    assert run(referrals.register, 1, 2, False) == "not_new"
    assert invite(run, 1, 30, member=True) == "already_member"
    assert invite(run, 1, 31) == "pending"
    assert run(referrals.register, 2, 31, False) == "duplicate"
    assert run(referrals.confirm, 31, 3, 1, now=NOW)
    assert run(referrals.confirm, 31, 3, 1, now=NOW) is None
    assert run(users.get, 1)["referral_total"] == 1


def test_unverified_claim_needs_a_join_event(run):
    make_user(run, 1)
    invite(run, 1, 40, member=None)
    assert run(referrals.confirm, 40, 3, 1, need_seen_absent=True) is None
    assert run(referrals.confirm, 40, 3, 1)


# ---- milestones ---------------------------------------------------------
def test_milestones_unlock_once(run):
    make_user(run, 1)
    credits = []
    for friend in range(100, 115):
        invite(run, 1, friend)
        credits.append(run(referrals.confirm, friend, 1000, 1, now=NOW))
    assert [m["required_count"] for m in credits[9].unlocked] == [10]
    assert [m["required_count"] for m in credits[14].unlocked] == [15]
    assert run(milestones.has_grant, 1, "advanced")
    assert sub(run, 1)["expires_at"] == NOW + 7 * DAY
    assert run(milestones.unlock, 1, NOW) == []


# ---- validation and safety ----------------------------------------------
def test_setting_validation():
    assert validate(SPECS["referral_target"], "5") == "5"
    assert validate(SPECS["custom_url"], "-") == ""
    assert validate(SPECS["main_chat_id"], "-1001234567890") == "-1001234567890"
    assert validate(SPECS["reminder_hours"], "1, 24") == "24,1"
    for key, bad in [("referral_target", "0"), ("custom_url", "javascript:alert(1)"),
                     ("main_chat_id", "hello"), ("btn_share_text", "x" * 61),
                     ("fast_mode", "nope")]:
        with pytest.raises(validators.Invalid):
            validate(SPECS[key], bad)


def test_template_and_log_redaction():
    assert render("{first_name} {unknown} {", first_name="A") == "A {unknown} {"
    token = "123456789:" + "A" * 35
    assert token not in redact(f"https://api.telegram.org/bot{token}/getMe")
