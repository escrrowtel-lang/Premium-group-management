"""Startup configuration. Only BOT_TOKEN and ADMIN_ID are required."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "bot.db"


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_id: int
    db_path: Path = DB_PATH

    def __repr__(self) -> str:  # never leak the token
        return f"Config(admin_id={self.admin_id}, db_path={self.db_path})"


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def load_config(env: dict[str, str] | None = None) -> Config:
    if env is None:
        env = {**_read_env_file(BASE_DIR / ".env"), **os.environ}
    token = env.get("BOT_TOKEN", "").strip()
    admin = env.get("ADMIN_ID", "").strip()
    if not token or ":" not in token:
        raise ConfigError("BOT_TOKEN is missing or malformed (get it from @BotFather).")
    if not admin.isdigit() or int(admin) <= 0:
        raise ConfigError("ADMIN_ID must be your numeric Telegram user ID.")
    return Config(bot_token=token, admin_id=int(admin))
