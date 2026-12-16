import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database import Database  # noqa: E402


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
def db(loop, tmp_path):
    database = Database(tmp_path / "test.db")
    loop.run_until_complete(database.connect())
    yield database
    loop.run_until_complete(database.close())
