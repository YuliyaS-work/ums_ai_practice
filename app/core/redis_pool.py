"""Connection pool for the Redis clients that serve requests and the outbox relay."""

from redis.asyncio import BlockingConnectionPool


def create_redis_pool(url: str, *, timeout_seconds: float) -> BlockingConnectionPool:
    """A pool whose callers give up together on a Redis that hangs.

    redis-py 5 connects while holding the lock of its default pool, so concurrent callers
    time out one after another. The blocking pool connects outside its lock. It is also
    bounded: a caller waits at most `timeout_seconds` for a free connection.
    """
    pool: BlockingConnectionPool = BlockingConnectionPool.from_url(
        url,
        timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
        socket_connect_timeout=timeout_seconds,
    )
    return pool
