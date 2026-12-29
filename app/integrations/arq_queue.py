"""The only producer-side module that knows ARQ."""

from collections.abc import Mapping

from arq.connections import ArqRedis


def queue_key(queue: str) -> str:
    return f"arq:queue:{queue}"


class ArqJobQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        await self._redis.enqueue_job(
            job_name, dict(payload), _job_id=job_id, _queue_name=queue_key(queue)
        )
