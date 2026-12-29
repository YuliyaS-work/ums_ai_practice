"""Five attempts with exponential backoff, then a dead-letter log record."""

import functools
from collections.abc import Awaitable, Callable
from typing import Any, cast

import structlog
from arq import Retry
from arq.typing import WorkerCoroutine

MAX_TRIES = 5
log = structlog.get_logger()

JobFunction = Callable[..., Awaitable[None]]


def resilient(job: JobFunction) -> WorkerCoroutine:
    @functools.wraps(job)
    async def run(ctx: dict[str, Any], *args: Any) -> None:
        try:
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
