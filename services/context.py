from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Coroutine

from config import Config
from database import Database
from services.settings import Settings

if TYPE_CHECKING:
    from aiogram import Bot


@dataclass
class App:
    config: Config
    db: Database
    settings: Settings
    bot: "Bot"
    bot_username: str = ""
    tasks: set = field(default_factory=set)

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Run a background task and keep a reference until it finishes."""
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def stop_tasks(self) -> None:
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
