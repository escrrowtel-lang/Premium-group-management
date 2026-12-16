from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from keyboards.user import cb, markup
from services.settings import SPECS, Settings

# The 17 Admin Panel sections.
SECTIONS = [
    ("📊 Dashboard", "a:dash"), ("👤 User Management", "a:users"),
    ("📅 Subscriptions", "a:subs"), ("💳 Payment Management", "a:pay"),
    ("⭐ Stars Earnings", "a:earn"), ("👥 Referral Settings", "a:s:referral"),
    ("🏆 Milestones", "a:ms"), ("📝 Welcome Editor", "a:s:welcome"),
    ("🔘 Button Editor", "a:s:buttons"), ("⚡ Fast Access", "a:s:fast"),
    ("🔗 Custom Link", "a:s:custom"), ("📡 Groups & Channels", "a:s:chats"),
    ("📣 Broadcast", "a:bc"), ("🗒 User Logs", "a:ulog:0"),
    ("🧾 Payment Logs", "a:plog:0"), ("📈 Statistics", "a:stats"),
    ("⚙️ Bot Settings", "a:s:bot"),
]

TITLES = {
    "referral": "👥 Referral Settings", "welcome": "📝 Welcome Message Editor",
    "buttons": "🔘 Button Editor", "fast": "⚡ Fast Access Settings",
    "custom": "🔗 Custom Link Settings", "chats": "📡 Group and Channel Settings",
    "bot": "⚙️ Bot Settings", "subs": "📅 Subscription options", "payments": "💳 Payment options",
}

# Sections that also show settings owned by another section.
EXTRA_KEYS = {"custom": ("btn_custom_text", "btn_custom_enabled"),
              "fast": ("btn_fast_text", "btn_fast_enabled")}


def back(to: str = "a:home") -> list:
    return [cb("⬅️ Back", to)]


def home() -> InlineKeyboardMarkup:
    rows = [[cb(t, d) for t, d in SECTIONS[i:i + 2]] for i in range(0, len(SECTIONS), 2)]
    return markup(rows)


def section_keys(section: str) -> list[str]:
    return [k for k, s in SPECS.items() if s.section == section] + list(EXTRA_KEYS.get(section, ()))


def setting_rows(settings: Settings, section: str) -> list:
    rows = []
    for key in section_keys(section):
        spec, value = SPECS[key], settings.get(key)
        if spec.kind == "bool":
            label = f"{'✅' if value == '1' else '🚫'} {spec.label}"
            data = f"a:t:{key}"
        elif spec.kind == "choice":
            label, data = f"🔁 {spec.label}: {value}", f"a:t:{key}"
        else:
            short = value.replace("\n", " ")
            short = short if len(short) <= 22 else short[:21] + "…"
            label, data = f"✏️ {spec.label}: {short or '—'}", f"a:e:{key}"
        rows.append([cb(label, f"{data}:{section}")])
    return rows
