"""Five attempts with exponential backoff, then a dead-letter log record."""

import asyncio
import functools
from collections.abc import Awaitable, Callable
from typing import Any, cast

import structlog
from arq import Retry
from arq.typing import WorkerCoroutine

MAX_TRIES = 5
JOB_TIMEOUT_SECONDS = 300
# Shorter than ARQ's limit: ARQ cancels the job, and a cancelled job is recorded as failed for good.
BODY_TIMEOUT_SECONDS: float = JOB_TIMEOUT_SECONDS - 30
log = structlog.get_logger()

JobFunction = Callable[..., Awaitable[None]]


def resilient(job: JobFunction) -> WorkerCoroutine:
    @functools.wraps(job)
    async def run(ctx: dict[str, Any], *args: Any) -> None:
        try:
            async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
                await job(ctx, *args)
        except Exception as err:
            attempt = ctx.get("job_try", 1)
            if attempt >= MAX_TRIES:
                log.error(
                    "job_dead_lettered",
                    job=job.__name__,
                    job_id=ctx.get("job_id"),
                    error=type(err).__name__,
                    exc_info=True,
                )
                raise
            raise Retry(defer=2**attempt) from err

    return cast(WorkerCoroutine, run)
