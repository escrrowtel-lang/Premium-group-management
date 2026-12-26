from __future__ import annotations

from aiogram import Dispatcher

from handlers import captcha, membership, payments, posts, user
from handlers.admin import build_admin_router


def register(dp: Dispatcher) -> None:
    dp.include_router(payments.build_router())
    dp.include_router(captcha.build_router())
    dp.include_router(posts.build_router())
    dp.include_router(build_admin_router())
    dp.include_router(user.build_router())
    dp.include_router(membership.build_router())
