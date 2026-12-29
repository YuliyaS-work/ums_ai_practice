import asyncio
from collections.abc import Awaitable, Callable, Mapping
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.core.errors import ConflictError
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.system import IdempotencyKey
from app.services.idempotency import IdempotencyGuard, StoredResponse
from tests.support import FakeClock

PRINCIPAL = new_id()


async def count(db: Database) -> int:
    async with db.transaction() as session:
        return await session.scalar(select(func.count()).select_from(IdempotencyKey)) or 0


async def run_once(
    guard: IdempotencyGuard,
    operation: Callable[[], Awaitable[StoredResponse]],
    *,
    key: str = "k1",
    principal_id: UUID = PRINCIPAL,
    request: Mapping[str, object] | None = None,
) -> StoredResponse:
    return await guard.run(
        key=key,
        principal_id=principal_id,
        endpoint="POST /x",
        request=request or {},
        operation=operation,
    )


async def ok() -> StoredResponse:
    return StoredResponse(200, {})


async def test_idempotent_operation_runs_once_and_replays(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    calls: list[int] = []

    async def operation() -> StoredResponse:
        calls.append(1)
        return StoredResponse(201, {"id": "a"})

    first = await run_once(guard, operation, request={"a": 1})
    again = await run_once(guard, operation, request={"a": 1})
    assert first == again
    assert len(calls) == 1
    with pytest.raises(ConflictError) as err:
        await run_once(guard, operation, request={"a": 2})
    assert err.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_idempotency_key_in_progress_is_refused(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    started, release = asyncio.Event(), asyncio.Event()

    async def slow() -> StoredResponse:
        started.set()
        await release.wait()
        return StoredResponse(200, {})

    running = asyncio.create_task(run_once(guard, slow))
    await started.wait()
    with pytest.raises(ConflictError) as err:
        await run_once(guard, slow)
    assert (err.value.code, err.value.headers["Retry-After"]) == ("REQUEST_IN_PROGRESS", "5")
    release.set()
    await running


async def test_idempotency_claim_is_released_on_failure_and_purged_after_48h(
    db: Database, clock: FakeClock
) -> None:
    guard = IdempotencyGuard(db, clock)

    async def failing() -> StoredResponse:
        raise ConflictError()

    with pytest.raises(ConflictError):
        await run_once(guard, failing)
    await run_once(guard, ok)
    clock.advance(hours=49)
    await guard.purge_expired()
    assert await count(db) == 0
