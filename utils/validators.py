from __future__ import annotations

import re
from urllib.parse import urlsplit


class Invalid(ValueError):
    pass


def integer(raw: str, lo: int, hi: int) -> int:
    try:
        value = int(raw.strip())
    except ValueError:
        raise Invalid("Please send a whole number.") from None
    if not lo <= value <= hi:
        raise Invalid(f"Number must be between {lo} and {hi}.")
    return value


def url(raw: str) -> str:
    value = raw.strip()
    parts = urlsplit(value)
    ok = (parts.scheme in ("http", "https") and "." in parts.netloc) or (
        parts.scheme == "tg" and parts.netloc != ""
    )
    if not ok or any(ch.isspace() for ch in value) or len(value) > 2000:
        raise Invalid("Send a full link such as https://t.me/yourchannel")
    return value


def chat_ref(raw: str) -> str:
    value = raw.strip()
    if re.fullmatch(r"-\d{5,20}", value) or re.fullmatch(r"@[A-Za-z]\w{3,31}", value):
        return value
    raise Invalid("Send a chat ID (like -1001234567890) or a public @username.")


def hours_list(raw: str) -> str:
    try:
        hours = sorted({int(p) for p in raw.split(",") if p.strip()}, reverse=True)
    except ValueError:
        raise Invalid("Send hours separated by commas, e.g. 24,1") from None
    if any(h < 1 or h > 720 for h in hours) or len(hours) > 5:
        raise Invalid("Use up to 5 values between 1 and 720.")
    return ",".join(map(str, hours))
