import asyncio

import pytest
from arq.connections import ArqRedis

from app.core.config import Settings
from app.core.errors import RateLimitedError, ServiceUnavailableError
from app.core.rate_limit import RateLimiter
from tests.support import silent_redis


async def test_refuses_the_call_over_the_limit(settings: Settings, redis: ArqRedis) -> None:
    limiter = RateLimiter(settings.redis_url)
    for _ in range(2):
        await limiter.check("2/minute", "t", "key")
    with pytest.raises(RateLimitedError) as err:
        await limiter.check("2/minute", "t", "key")
    assert 1 <= int(err.value.headers["Retry-After"]) <= 60


async def test_fails_open_or_closed_when_redis_is_down() -> None:
    limiter = RateLimiter("redis://localhost:1/0")
    await limiter.check("1/minute", "t", "key")
    with pytest.raises(ServiceUnavailableError):
        await limiter.check("1/minute", "t", "key", fail_closed=True)


async def test_gives_up_on_a_redis_that_never_answers() -> None:
    async with silent_redis() as url:
        limiter = RateLimiter(url)
        async with asyncio.timeout(5):
            await limiter.check("1/minute", "t", "key")
            with pytest.raises(ServiceUnavailableError):
                await limiter.check("1/minute", "t", "key", fail_closed=True)
