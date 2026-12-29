"""A Redis that hangs, rather than refuses, must not stall the health check or the relay."""

import asyncio

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select

from app.bootstrap import build_container
from app.core.config import Settings
from app.core.ids import new_id
from app.core.rate_limit import RateLimiter
from app.db.outbox import QueueName, add_job
from app.main import create_app
from app.models.system import OutboxJob
from tests.support import FakeClock, silent_redis


async def test_health_gives_up_on_a_redis_that_never_answers(settings: Settings) -> None:
    async with silent_redis() as url:
        app = create_app(settings.model_copy(update={"redis_url": url}))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with asyncio.timeout(5):
                response = await client.get("/api/v1/health")
        await app.state.container.aclose()
    assert response.status_code == 503


async def test_relay_releases_its_rows_when_redis_never_answers(
    settings: Settings, clean: None, clock: FakeClock
) -> None:
    async with silent_redis() as url:
        container = build_container(settings.model_copy(update={"redis_url": url}), clock)
        async with container.db.transaction() as session:
            await add_job(session, QueueName.DEFAULT, "job", {}, available_at=clock.now())
        async with asyncio.timeout(5):
            sent = await container.relay.relay()
        async with container.db.transaction() as session:
            attempts = await session.scalar(select(OutboxJob.attempts))
        await container.aclose()
    assert (sent, attempts) == (0, 1)


async def test_simultaneous_limiter_calls_give_up_together() -> None:
    async with silent_redis() as url:
        limiter = RateLimiter(url, timeout_seconds=0.3)
        loop = asyncio.get_running_loop()
        began = loop.time()
        async with asyncio.timeout(10):
            await asyncio.gather(*(limiter.check("5/minute", "t", "key") for _ in range(10)))

    assert loop.time() - began < 1.2  # one after another takes 3 s


@pytest.mark.parametrize("hangs", [True, False], ids=["silent", "refused"])
async def test_relay_stops_at_the_first_connection_failure(
    settings: Settings, clean: None, clock: FakeClock, hangs: bool
) -> None:
    async with silent_redis() as silent_url:
        url = silent_url if hangs else "redis://127.0.0.1:1/0"
        container = build_container(
            settings.model_copy(update={"redis_url": url, "redis_timeout_seconds": 0.3}), clock
        )
        async with container.db.transaction() as session:
            for _ in range(3):
                await add_job(session, QueueName.DEFAULT, "job", {}, available_at=clock.now())
        async with asyncio.timeout(10):
            sent = await container.relay.relay()
        async with container.db.transaction() as session:
            attempts = sorted(await session.scalars(select(OutboxJob.attempts)))
        await container.aclose()

    # Only the row that hit the failure is backed off; the others stay due.
    assert (sent, attempts) == (0, [0, 0, 1])


async def test_closing_the_container_disconnects_redis(settings: Settings) -> None:
    container = build_container(settings)
    await container.redis.ping()
    connection = await container.redis.connection_pool.get_connection()
    await container.redis.connection_pool.release(connection)

    await container.aclose()

    assert not connection.is_connected


async def connections_named(client: Redis, name: str) -> int:
    return sum(entry["name"] == name for entry in await client.client_list())


async def test_closing_the_container_disconnects_the_limiter(settings: Settings) -> None:
    name = f"limiter-{new_id()}"
    container = build_container(
        settings.model_copy(update={"redis_url": f"{settings.redis_url}?client_name={name}"})
    )
    await container.limiter.check("5/minute", "t", str(new_id()))  # only the limiter connects

    async with Redis.from_url(settings.redis_url) as observer:
        assert await connections_named(observer, name) == 1
        await container.aclose()
        async with asyncio.timeout(2):  # the server notices a closed socket a moment later
            while await connections_named(observer, name):  # noqa: ASYNC110  # remote state
                await asyncio.sleep(0.01)


async def test_a_failing_redis_close_still_releases_the_rest(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = build_container(settings)
    database_pool = container.engine.pool
    closed: list[str] = []

    async def fail(**_: object) -> None:
        raise ConnectionError("close failed")

    async def close_limiter() -> None:
        closed.append("limiter")

    monkeypatch.setattr(container.redis, "aclose", fail)
    monkeypatch.setattr(container.limiter, "aclose", close_limiter)

    with pytest.raises(ConnectionError):
        await container.aclose()

    assert closed == ["limiter"]
    assert container.engine.pool is not database_pool  # dispose() replaces the pool
