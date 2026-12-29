import asyncio

import pytest
from alembic import command
from alembic.config import Config


@pytest.mark.usefixtures("migrated")
async def test_migrations_downgrade_upgrade_and_match_the_models() -> None:
    config = Config("alembic.ini")
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
