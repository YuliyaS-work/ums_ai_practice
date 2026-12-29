"""The only module that imports `limits`."""

import math
import time

import structlog
from limits import parse
from limits.aio.storage import RedisStorage
from limits.aio.strategies import FixedWindowRateLimiter

from app.core.errors import RateLimitedError, ServiceUnavailableError

log = structlog.get_logger()


class RateLimiter:
    def __init__(self, redis_url: str) -> None:
        self._storage = RedisStorage(f"async+{redis_url}", implementation="redispy")
        self._strategy = FixedWindowRateLimiter(self._storage)

    async def check(self, rule: str, scope: str, key: str, *, fail_closed: bool = False) -> None:
        """Count one request. `fail_closed` is for login and public writes (architecture §9)."""
        item = parse(rule)
        try:
            if await self._strategy.hit(item, scope, key):
                return
            reset_at = (await self._strategy.get_window_stats(item, scope, key)).reset_time
        except Exception as err:
            log.error("rate_limit_store_unavailable", scope=scope, error=type(err).__name__)
            if fail_closed:
                raise ServiceUnavailableError() from err
            return
        retry_after = max(1, math.ceil(reset_at - time.time()))
        raise RateLimitedError(headers={"Retry-After": str(retry_after)})
