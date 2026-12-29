import asyncio
from typing import Any

import pytest
import structlog
from arq import Retry

from app.jobs import retry as retry_module
from app.jobs.retry import MAX_TRIES, resilient
from app.worker import CriticalWorker, DefaultWorker


async def test_resilient_retries_with_backoff_then_dead_letters() -> None:
    @resilient
    async def broken(ctx: dict[str, Any]) -> None:
        raise ConnectionError

    with pytest.raises(Retry) as retry:
        await broken({"job_try": 2})
    assert retry.value.defer_score == 4000
    with pytest.raises(ConnectionError):
        await broken({"job_try": MAX_TRIES})


async def test_a_job_over_its_time_limit_is_retried_then_dead_lettered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(retry_module, "BODY_TIMEOUT_SECONDS", 0.05)

    @resilient
    async def slow(ctx: dict[str, Any]) -> None:
        await asyncio.sleep(5)

    with pytest.raises(Retry):
        await slow({"job_try": 1})
    with structlog.testing.capture_logs() as logs, pytest.raises(TimeoutError):
        await slow({"job_try": MAX_TRIES})
    assert [entry["event"] for entry in logs] == ["job_dead_lettered"]


async def test_cancelling_a_job_is_not_swallowed() -> None:
    started = asyncio.Event()

    @resilient
    async def slow(ctx: dict[str, Any]) -> None:
        started.set()
        await asyncio.sleep(5)

    task = asyncio.create_task(slow({"job_try": 1}))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("worker", [CriticalWorker, DefaultWorker])
def test_our_time_limit_fires_before_arq_cancels_the_job(worker: type) -> None:
    assert vars(worker)["job_timeout"] > retry_module.BODY_TIMEOUT_SECONDS
