"""A claim whose holder never finished can be taken over after 60 seconds, and only then."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import select

from app.core.errors import ConflictError
from app.core.ids import new_id
from app.db.unit_of_work import Database
from app.models.system import IdempotencyKey
from app.services.idempotency import IdempotencyGuard, StoredResponse
from tests.support import FakeClock

PRINCIPAL = new_id()


async def run(
    guard: IdempotencyGuard,
    operation: Callable[[], Awaitable[StoredResponse]],
    *,
    endpoint: str = "POST /x",
    amount: int = 1,
) -> StoredResponse:
    return await guard.run(
        key="k1",
        principal_id=PRINCIPAL,
        endpoint=endpoint,
        request={"amount": amount},
        operation=operation,
    )


async def ok() -> StoredResponse:
    return StoredResponse(201, {"by": "retry"})


async def abandon(guard: IdempotencyGuard) -> None:
    """Leave a claim behind: cancellation is not an `Exception`, so nothing releases it."""

    async def cancelled() -> StoredResponse:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await run(guard, cancelled)


async def refused(guard: IdempotencyGuard) -> str:
    with pytest.raises(ConflictError) as err:
        await run(guard, ok)
    return err.value.code


async def test_abandoned_claim_is_held_until_it_is_60s_old(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    await abandon(guard)

    clock.advance(seconds=59.999)
    assert await refused(guard) == "REQUEST_IN_PROGRESS"

    clock.advance(seconds=0.001)
    assert await run(guard, ok) == StoredResponse(201, {"by": "retry"})


async def test_retaken_claim_stores_its_response_for_replay(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    await abandon(guard)
    clock.advance(seconds=61)
    first = await run(guard, ok)

    async def must_not_run() -> StoredResponse:
        raise AssertionError("replay ran the operation again")

    assert await run(guard, must_not_run) == first


async def test_retaking_restarts_the_60s_window(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)
    await abandon(guard)
    clock.advance(seconds=61)
    await abandon(guard)

    clock.advance(seconds=59)
    assert await refused(guard) == "REQUEST_IN_PROGRESS"


@pytest.mark.parametrize(("endpoint", "amount"), [("POST /y", 1), ("POST /x", 2)])
async def test_stale_claim_is_not_handed_to_a_different_request(
    db: Database, clock: FakeClock, endpoint: str, amount: int
) -> None:
    guard = IdempotencyGuard(db, clock)
    await abandon(guard)
    clock.advance(seconds=61)

    with pytest.raises(ConflictError) as err:
        await run(guard, ok, endpoint=endpoint, amount=amount)
    assert err.value.code == "IDEMPOTENCY_KEY_REUSED"


async def test_only_one_of_two_simultaneous_retries_takes_a_stale_claim(
    db: Database, clock: FakeClock
) -> None:
    guard = IdempotencyGuard(db, clock)
    await abandon(guard)
    clock.advance(seconds=61)
    locked, unlock, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls: list[int] = []

    async def hold_row_lock() -> None:
        async with db.transaction() as session:
            await session.execute(select(IdempotencyKey).with_for_update())
            locked.set()
            await unlock.wait()

    async def slow() -> StoredResponse:
        calls.append(1)
        await release.wait()
        return StoredResponse(200, {})

    async with asyncio.timeout(5):
        blocker = asyncio.create_task(hold_row_lock())
        await locked.wait()
        retries = [asyncio.create_task(run(guard, slow)) for _ in range(2)]
        await asyncio.sleep(0.3)  # both are now queued on the locked row
        unlock.set()
        await blocker
        done, _ = await asyncio.wait(retries, return_when=asyncio.FIRST_COMPLETED)
        release.set()
        results = await asyncio.gather(*retries, return_exceptions=True)

    errors = [result for result in results if isinstance(result, ConflictError)]
    assert len(done) == 1
    assert [error.code for error in errors] == ["REQUEST_IN_PROGRESS"]
    assert calls == [1]


async def test_failing_original_does_not_release_the_new_holders_claim(
    db: Database, clock: FakeClock
) -> None:
    guard = IdempotencyGuard(db, clock)
    started, fail = asyncio.Event(), asyncio.Event()
    retaken, finish = asyncio.Event(), asyncio.Event()

    async def original() -> StoredResponse:
        started.set()
        await fail.wait()
        raise RuntimeError("original failed late")

    async def holder() -> StoredResponse:
        retaken.set()
        await finish.wait()
        return StoredResponse(200, {})

    async with asyncio.timeout(5):
        first = asyncio.create_task(run(guard, original))
        await started.wait()
        clock.advance(seconds=61)
        second = asyncio.create_task(run(guard, holder))
        await retaken.wait()
        fail.set()
        with pytest.raises(RuntimeError):
            await first

        try:
            assert await refused(guard) == "REQUEST_IN_PROGRESS"
        finally:
            finish.set()
            await second


async def test_late_original_does_not_overwrite_the_new_holders_claim(
    db: Database, clock: FakeClock
) -> None:
    guard = IdempotencyGuard(db, clock)
    started, succeed = asyncio.Event(), asyncio.Event()
    retaken, finish = asyncio.Event(), asyncio.Event()

    async def original() -> StoredResponse:
        started.set()
        await succeed.wait()
        return StoredResponse(201, {"by": "original"})

    async def holder() -> StoredResponse:
        retaken.set()
        await finish.wait()
        return StoredResponse(201, {"by": "holder"})

    async with asyncio.timeout(5):
        first = asyncio.create_task(run(guard, original))
        await started.wait()
        clock.advance(seconds=61)
        second = asyncio.create_task(run(guard, holder))
        await retaken.wait()
        succeed.set()
        # The original's caller still gets its own result.
        assert (await first).body == {"by": "original"}

        try:
            assert await refused(guard) == "REQUEST_IN_PROGRESS"
        finally:
            finish.set()
            await second

    assert (await run(guard, ok)).body == {"by": "holder"}


async def test_guard_refuses_to_run_inside_a_transaction(db: Database, clock: FakeClock) -> None:
    guard = IdempotencyGuard(db, clock)

    async with db.transaction():
        with pytest.raises(RuntimeError, match="outermost"):
            await run(guard, ok)
