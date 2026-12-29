"""What the health check does, and holds, while Redis accepts connections and never answers."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest

from app.bootstrap import Container
from app.core.config import Settings
from app.main import create_app
from tests.support import silent_redis

TIMEOUT = 0.3


@pytest.fixture
async def hung(
    settings: Settings, migrated: None
) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
    async with silent_redis() as url:
        app = create_app(
            settings.model_copy(update={"redis_url": url, "redis_timeout_seconds": TIMEOUT})
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, app.state.container
        await app.state.container.aclose()


async def test_health_reports_unavailable_and_logs_why(
    hung: tuple[httpx.AsyncClient, Container], caplog: pytest.LogCaptureFixture
) -> None:
    client, _ = hung
    caplog.set_level(logging.INFO)

    async with asyncio.timeout(5):
        response = await client.get("/api/v1/health", headers={"X-Request-ID": "trace-12345"})

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "SERVICE_UNAVAILABLE",
            "message": "Service temporarily unavailable",
            "details": {},
        }
    }
    assert response.headers["X-Request-ID"] == "trace-12345"
    records = [json.loads(r.getMessage()) for r in caplog.records if r.name.startswith("app.")]
    (failed,) = [r for r in records if r["event"] == "health_check_failed"]
    assert (failed["error"], failed["request_id"]) == ("TimeoutError", "trace-12345")


async def test_health_wait_follows_the_configured_timeout(
    hung: tuple[httpx.AsyncClient, Container],
) -> None:
    client, _ = hung
    loop = asyncio.get_running_loop()
    began = loop.time()

    async with asyncio.timeout(5):
        await client.get("/api/v1/health")

    # The upper bound is below the 1 s default, so a setting that is ignored fails here.
    assert TIMEOUT * 0.9 <= loop.time() - began < 0.9


async def test_health_holds_no_database_connection_while_waiting_on_redis(
    hung: tuple[httpx.AsyncClient, Container],
) -> None:
    client, container = hung

    async with asyncio.timeout(5):
        pending = asyncio.create_task(client.get("/api/v1/health"))
        await asyncio.sleep(TIMEOUT / 2)
        waiting = not pending.done()
        checked_out = container.engine.pool.checkedout()  # type: ignore[attr-defined]
        await pending

    assert waiting
    assert checked_out == 0


async def test_simultaneous_health_checks_give_up_together(
    hung: tuple[httpx.AsyncClient, Container],
) -> None:
    client, _ = hung
    loop = asyncio.get_running_loop()
    began = loop.time()

    async with asyncio.timeout(10):
        responses = await asyncio.gather(*(client.get("/api/v1/health") for _ in range(10)))

    assert {response.status_code for response in responses} == {503}
    assert loop.time() - began < TIMEOUT * 4  # one after another takes TIMEOUT * 10
