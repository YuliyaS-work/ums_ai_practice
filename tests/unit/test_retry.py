from typing import Any

import pytest
from arq import Retry

from app.jobs.retry import MAX_TRIES, resilient


async def test_resilient_retries_with_backoff_then_dead_letters() -> None:
    @resilient
    async def broken(ctx: dict[str, Any]) -> None:
        raise ConnectionError

    with pytest.raises(Retry) as retry:
        await broken({"job_try": 2})
    assert retry.value.defer_score == 4000
    with pytest.raises(ConnectionError):
        await broken({"job_try": MAX_TRIES})
