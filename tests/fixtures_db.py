"""Real PostgreSQL and Redis, wiped before each test that asks for them."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from arq.connections import ArqRedis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

import app.models  # noqa: F401  (the truncate list comes from Base.metadata)
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.engine import create_engine
from app.db.unit_of_work import Database
from tests.support import FakeClock


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = get_settings()
    # The fixtures below truncate every table.
    assert settings.database_url.endswith("_test"), "refusing to wipe a non-test database"
    return settings


@pytest.fixture(scope="session")
async def migrated(settings: Settings) -> None:
    await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "head")


@pytest.fixture(scope="session")
async def owner_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.migration_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime.now(UTC))


@pytest.fixture
async def clean(owner_engine: AsyncEngine) -> None:
    tables = list(Base.metadata.tables)
    async with owner_engine.begin() as connection:
        # audit_log rejects TRUNCATE; only its owner can lift the trigger.
        if "audit_log" in tables:
            await connection.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        await connection.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
        if "audit_log" in tables:
            await connection.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


@pytest.fixture
async def db(settings: Settings, clean: None) -> AsyncIterator[Database]:
    engine = create_engine(settings)
    yield Database(engine)
    await engine.dispose()


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[ArqRedis]:
    client: ArqRedis = ArqRedis.from_url(settings.redis_url)
    await client.flushdb()
    yield client
    await client.aclose()
