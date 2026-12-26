"""Registry of every admin-editable setting, plus a cached accessor.

Adding an entry here automatically makes it editable in the Admin Panel.
"""
from __future__ import annotations

from dataclasses import dataclass

from database import Database
from utils import validators


@dataclass(frozen=True)
class Spec:
    key: str
    default: str
    kind: str  # text | html | int | bool | url | chat | choice | hours
    section: str
    label: str
    lo: int = 0
    hi: int = 0
    choices: tuple[str, ...] = ()


WELCOME_DEFAULT = (
    "👋 <b>Welcome, {first_name}!</b>\n\n"
    "⭐ Subscription: {status}\n"
    "👥 Referral progress: <b>{progress}/{target}</b> → {reward_days} free day(s)\n"
    "🏅 Total referrals: {total_referrals}"
)

_SPECS = [
    Spec("welcome_text", WELCOME_DEFAULT, "html", "welcome", "Welcome text"),
    Spec("public_prompt_text",
         "👋 Welcome {first_name}! Tap below to activate your private dashboard.",
         "html", "welcome", "Onboarding prompt text"),
    Spec("public_prompt_enabled", "0", "bool", "welcome", "Post onboarding prompt"),
    Spec("public_prompt_delete_seconds", "120", "int", "welcome", "Prompt auto-delete (sec)", 10, 3600),
    Spec("welcome_dest_chat_id", "", "chat", "welcome", "Prompt destination (empty = joined chat)"),
    Spec("welcome_on_channel_join", "1", "bool", "welcome", "Welcome on channel join"),
    Spec("trial_days", "1", "int", "welcome", "Free trial days (0 = off)", 0, 30),
    Spec("trial_text",
         "🎁 You have <b>{days} day(s) free</b> access. When it ends, pay with Stars to stay.",
         "html", "welcome", "Free trial message"),
    Spec("trial_howto_text",
         "🎁 <b>{minutes}-minute free trial</b> of <b>{channel}</b>.\n\n1. Tap the button below and send a join request.\n"
         "2. I approve it and your {minutes} minutes start.\n3. After that I remove you unless you buy a plan with Stars.",
         "html", "welcome", "Trial instructions"),
    Spec("channel_trial_text",
         "🎁 Your <b>{minutes}-minute free trial</b> of <b>{channel}</b> has started. "
         "I will remove you when it ends unless you buy a plan.",
         "html", "welcome", "Trial started message"),
    Spec("group_private_welcome", "1", "bool", "welcome", "Only-you message in groups"),
    Spec("dm_on_request", "1", "bool", "welcome", "DM instantly on join request"),
    Spec("approve_main_requests", "0", "bool", "welcome", "Approve main requests after DM"),
    Spec("request_pay_text",
         "🔒 <b>{chat}</b> is for subscribers only.\n\n1. Tap the button below and pay with Stars.\n"
         "2. Then send the join request again.", "html", "welcome", "Unpaid request message"),

    Spec("btn_share_text", "🎁 Share & Get Free Day", "text", "buttons", "Share button name"),
    Spec("btn_share_enabled", "1", "bool", "buttons", "Share button"),
    Spec("btn_fast_text", "⚡ Fast Access", "text", "buttons", "Fast Access name"),
    Spec("btn_fast_enabled", "1", "bool", "buttons", "Fast Access button"),
    Spec("btn_pay_text", "⭐ Pay with Stars", "text", "buttons", "Payment button name"),
    Spec("btn_pay_enabled", "1", "bool", "buttons", "Payment button"),
    Spec("btn_custom_text", "🔗 More", "text", "buttons", "Custom button name"),
    Spec("btn_custom_enabled", "1", "bool", "buttons", "Custom button"),

    Spec("referral_enabled", "1", "bool", "referral", "Referral system"),
    Spec("referral_target", "3", "int", "referral", "Referrals per reward", 1, 10000),
    Spec("referral_reward_days", "1", "int", "referral", "Reward days", 1, 3650),
    Spec("share_text", "Join me here and get premium access!", "text", "referral", "Share message"),
    Spec("referral_count_on_request", "1", "bool", "referral", "Count share when request arrives"),
    Spec("referral_require_membership", "1", "bool", "referral", "Count only after joining main group"),

    Spec("fast_url", "", "url", "fast", "Direct link"),

    Spec("custom_url", "", "url", "custom", "Destination link"),

    Spec("captcha_enabled", "0", "bool", "chats", "Captcha for new members (main group)"),
    Spec("captcha_timeout", "120", "int", "chats", "Captcha time limit (sec)", 20, 3600),
    Spec("captcha_text",
         "🛡 {first_name}, tap the button below within {seconds} seconds to prove you are human. "
         "Until then you can't write here.", "html", "chats", "Captcha message"),
    Spec("main_chat_id", "", "chat", "chats", "Main group"),
    Spec("main_invite_link", "", "url", "chats", "Main group invite link"),
    Spec("advanced_group_id", "", "chat", "chats", "Advanced group"),
    Spec("advanced_group_link", "", "url", "chats", "Advanced group static link"),

    Spec("expiry_removal_enabled", "1", "bool", "subs", "Remove expired users"),
    Spec("expired_text",
         "⌛ Your subscription for <b>{chats}</b> has ended.\n\n1. Tap <b>Renew</b> and pay with Stars.\n"
         "2. Then use the button to join again.", "html", "subs", "Expiry message"),
    Spec("trial_end_text",
         "⌛ Your free trial of <b>{channel}</b> has ended.\n\nTo come back, buy a plan with Stars. "
         "I approve you right after payment.", "html", "subs", "Trial ended message"),
    Spec("channel_expired_text",
         "⌛ Your access to <b>{channel}</b> has ended.\n\nRenew with Stars to join again.",
         "html", "subs", "Channel expiry message"),
    Spec("reminder_hours", "24,1", "hours", "subs", "Reminder hours before expiry"),

    Spec("payments_enabled", "1", "bool", "payments", "Stars payments"),
    Spec("invoice_title", "Premium Access", "text", "payments", "Invoice title"),
    Spec("invoice_description", "Premium subscription: {plan}", "text", "payments", "Invoice description"),

    Spec("bot_enabled", "1", "bool", "bot", "Bot open to users"),
    Spec("maintenance_text", "🛠 The bot is under maintenance. Please try again later.",
         "text", "bot", "Maintenance message"),
    Spec("paysupport_text", "For payment problems, contact the group administrator.",
         "html", "bot", "/paysupport reply"),
    Spec("terms_text", "Digital access is granted for the period you purchase.",
         "html", "bot", "/terms reply"),
    Spec("log_retention_days", "90", "int", "bot", "Keep user logs (days)", 1, 3650),
]

SPECS: dict[str, Spec] = {s.key: s for s in _SPECS}


def validate(spec: Spec, raw: str) -> str:
    """Return the value to store. An input of "-" clears optional values."""
    value = raw.strip()
    if value == "-" and spec.kind in ("url", "chat", "hours"):
        return ""
    if spec.kind == "int":
        return str(validators.integer(value, spec.lo, spec.hi))
    if spec.kind == "url":
        return validators.url(value)
    if spec.kind == "chat":
        return validators.chat_ref(value)
    if spec.kind == "hours":
        return validators.hours_list(value)
    if spec.kind == "choice":
        if value not in spec.choices:
            raise validators.Invalid("Choose one of: " + ", ".join(spec.choices))
        return value
    if spec.kind == "bool":
        if value not in ("0", "1"):
            raise validators.Invalid("Use 0 or 1.")
        return value
    limit = 3000 if spec.kind == "html" else 200
    if spec.key.startswith("btn_"):
        limit = 60
    if not value or len(value) > limit:
        raise validators.Invalid(f"Text must be 1–{limit} characters.")
    return value


class Settings:
    """Read-through cache. Reads are synchronous, writes go to the database."""

    def __init__(self, db: Database):
        self.db = db
        self._cache: dict[str, str] = {}

    async def load(self) -> None:
        rows = await self.db.all("SELECT key, value FROM settings")
        self._cache = {r["key"]: r["value"] for r in rows}

    def get(self, key: str) -> str:
        if key in self._cache:
            return self._cache[key]
        spec = SPECS.get(key)
        return spec.default if spec else ""

    def flag(self, key: str) -> bool:
        return self.get(key) == "1"

    def number(self, key: str) -> int:
        return int(self.get(key) or 0)

    async def set(self, key: str, value: str) -> None:
        await self.db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            key, value,
        )
        self._cache[key] = value
