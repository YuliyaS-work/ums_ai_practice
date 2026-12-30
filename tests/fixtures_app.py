"""The composed application: a container for service tests, a client for HTTP tests."""

from collections.abc import AsyncIterator

import httpx
import pytest

from app.bootstrap import Container, build_container
from app.core.config import Settings
from app.main import create_app
from tests.fakes import FakeEmailSender, FakeStorage
from tests.support import FakeClock


@pytest.fixture
def mailbox() -> FakeEmailSender:
    return FakeEmailSender()


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
async def app_client(
    settings: Settings,
    clean: None,
    clock: FakeClock,
    mailbox: FakeEmailSender,
    storage: FakeStorage,
) -> AsyncIterator[tuple[httpx.AsyncClient, Container]]:
    app = create_app(settings, clock, mailbox, storage)
    container: Container = app.state.container
    await container.redis.flushdb()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, container
    await container.aclose()


@pytest.fixture
def client(app_client: tuple[httpx.AsyncClient, Container]) -> httpx.AsyncClient:
    return app_client[0]


@pytest.fixture
def container(app_client: tuple[httpx.AsyncClient, Container]) -> Container:
    return app_client[1]


@pytest.fixture
async def bare_container(
    settings: Settings,
    clean: None,
    clock: FakeClock,
    mailbox: FakeEmailSender,
    storage: FakeStorage,
) -> AsyncIterator[Container]:
    container = build_container(settings, clock, mailbox, storage)
    await container.redis.flushdb()
    yield container
    await container.aclose()
