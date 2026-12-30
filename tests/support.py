import asyncio
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from redis.asyncio.connection import parse_url
from sqlalchemy.engine import make_url

from app.core.config import Settings


def new_password() -> str:
    """Random on every call, so no credential is ever written into the repository."""
    return secrets.token_urlsafe(24)


PASSWORD = new_password()


def new_username() -> str:
    return f"kid_{secrets.token_hex(6)}"


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)


def require_disposable_targets(settings: Settings) -> None:
    """Raise unless every store the fixtures wipe is a test one.

    A PostgreSQL database must be named `*_test`. Redis databases are only numbered, so
    anything but 0, the application default, counts as a test one.
    """
    for name in ("database_url", "migration_database_url"):
        url = make_url(getattr(settings, name))
        # A `database` query parameter overrides the path when connecting.
        database = url.query.get("database", url.database)
        if not (isinstance(database, str) and database.endswith("_test")):
            raise RuntimeError(f"refusing to wipe: UMS_{name.upper()} is not a *_test database")
    if not parse_url(settings.redis_url).get("db"):
        raise RuntimeError("refusing to wipe: UMS_REDIS_URL points at Redis database 0")


@asynccontextmanager
async def silent_redis() -> AsyncIterator[str]:
    """URL of a server that accepts connections and never answers."""
    connections: list[asyncio.StreamWriter] = []

    async def swallow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connections.append(writer)
        await reader.read()

    server = await asyncio.start_server(swallow, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        for writer in connections:
            writer.close()
        server.close()
