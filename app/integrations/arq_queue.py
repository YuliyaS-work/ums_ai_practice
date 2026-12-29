"""The only producer-side module that knows ARQ."""

from collections.abc import Mapping

from arq.connections import ArqRedis
from redis.exceptions import ConnectionError, TimeoutError

from app.services.ports.job_queue import QueueUnavailableError


def queue_key(queue: str) -> str:
    return f"arq:queue:{queue}"


class ArqJobQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(
        self, queue: str, job_name: str, payload: Mapping[str, str], job_id: str
    ) -> None:
        try:
            await self._redis.enqueue_job(
                job_name, dict(payload), _job_id=job_id, _queue_name=queue_key(queue)
            )
        except (ConnectionError, TimeoutError, OSError) as err:
            raise QueueUnavailableError(type(err).__name__) from err
