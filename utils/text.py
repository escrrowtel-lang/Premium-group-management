from __future__ import annotations

import html
import re
from urllib.parse import quote, urlencode


def esc(value: object) -> str:
    return html.escape(str(value), quote=False)


def render(template: str, **values: object) -> str:
    """Replace known {placeholders}; unknown braces are left untouched."""
    return re.sub(
        r"\{(\w+)\}",
        lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0),
        template,
    )


def referral_link(bot_username: str, user_id: int) -> str:
    return f"https://t.me/{bot_username}?start=ref_{user_id}"


def share_url(link: str, text: str) -> str:
    return "https://t.me/share/url?" + urlencode({"url": link, "text": text}, quote_via=quote)


def parse_ref(payload: str | None) -> int | None:
    match = re.fullmatch(r"ref_(\d{1,19})", payload or "")
    return int(match.group(1)) if match else None
