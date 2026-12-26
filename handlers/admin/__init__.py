"""Admin Panel. Every handler here is restricted to administrators."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import BaseFilter

from handlers.admin import (broadcast, channels, common, milestones, panel, payments, plans,
                            posts, users)
from services import users as user_service
from services.context import App


class IsAdmin(BaseFilter):
    async def __call__(self, event, app: App) -> bool:
        user = event.from_user
        return user is not None and await app.db.run(
            user_service.is_admin, user.id, app.config.admin_id
        )


def build_admin_router() -> Router:
    router = Router(name="admin")
    router.message.filter(F.chat.type == "private", IsAdmin())
    router.callback_query.filter(F.data.startswith("a:"), IsAdmin())
    # common first (commands), then sections; text input handler last.
    for module in (common, panel, users, channels, plans, milestones, payments, posts, broadcast):
        router.include_router(module.build_router())
    router.include_router(common.build_input_router())
    return router
