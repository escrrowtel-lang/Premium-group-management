"""Entry point: ``python main.py``."""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent

import handlers
from config import Config, ConfigError, load_config
from database import Database
from middlewares.user import UserMiddleware
from services import worker
from services.context import App
from services.settings import Settings
from utils.logger import setup_logging

log = logging.getLogger("bot")

COMMANDS = [
    ("start", "Open your dashboard"), ("status", "Subscription and referrals"),
    ("buy", "Buy premium with Stars"), ("paysupport", "Payment support"),
    ("terms", "Terms"), ("help", "Help"),
]


async def on_error(event: ErrorEvent) -> bool:
    log.error("handler error on update %s", event.update.update_id, exc_info=event.exception)
    try:
        if event.update.callback_query:
            await event.update.callback_query.answer("Something went wrong. Please try again.")
        elif event.update.message and event.update.message.chat.type == "private":
            await event.update.message.answer("Something went wrong. Please try again.")
    except TelegramAPIError:
        pass
    return True


async def create_app(config: Config, bot: Bot) -> App:
    db = Database(config.db_path)
    await db.connect()
    settings = Settings(db)
    await settings.load()
    return App(config=config, db=db, settings=settings, bot=bot)


def build_dispatcher(app: App, throttle: float = 0.4) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp["app"] = app
    middleware = UserMiddleware(throttle)
    dp.message.outer_middleware(middleware)
    dp.callback_query.outer_middleware(middleware)
    dp.errors.register(on_error)
    handlers.register(dp)
    return dp


async def run(config: Config) -> None:
    bot = Bot(config.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    app = None
    try:
        app = await create_app(config, bot)
        app.bot_username = (await bot.get_me()).username
        dp = build_dispatcher(app)
        await bot.delete_webhook(drop_pending_updates=False)
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS])
        app.spawn(worker.run(app))
        log.info("bot @%s started", app.bot_username)
        # Updates are handled one at a time so an update is only acknowledged
        # after it has been processed. Long jobs run as background tasks.
        await dp.start_polling(
            bot, allowed_updates=dp.resolve_used_update_types(), handle_as_tasks=False,
            close_bot_session=False,
        )
    finally:
        log.info("shutting down")
        if app is not None:
            await app.stop_tasks()
            await app.db.close()
        await bot.session.close()


def main() -> None:
    try:
        config = load_config()
    except ConfigError as exc:
        sys.exit(f"Configuration error: {exc}")
    setup_logging(config.bot_token)
    try:
        asyncio.run(run(config))
    except TelegramUnauthorizedError:
        sys.exit("Telegram rejected BOT_TOKEN.")
    except (KeyboardInterrupt, SystemExit):
        pass


if __name__ == "__main__":
    main()
