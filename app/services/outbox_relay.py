from datetime import timedelta

import structlog
from sqlalchemy import select

from app.core.clock import Clock
from app.db.unit_of_work import Database
from app.models.system import OutboxJob
from app.services.ports.job_queue import JobQueue, QueueUnavailableError

log = structlog.get_logger()


class OutboxRelay:
    def __init__(self, db: Database, queue: JobQueue, clock: Clock) -> None:
        self._db, self._queue, self._clock = db, queue, clock

    async def relay(self, batch_size: int = 100) -> int:
        """Dispatch due rows. The enqueue happens under the row lock on purpose: if the process
        dies before commit, the row is sent again with the same job id (at-least-once).

        An unreachable queue ends the batch: the row that hit it is backed off, the rest stay
        due, and the row locks are not held through one timeout per remaining row."""
        sent = 0
        async with self._db.transaction() as session:
            now = self._clock.now()
            rows = await session.scalars(
                select(OutboxJob)
                .where(OutboxJob.dispatched_at.is_(None), OutboxJob.available_at <= now)
                .order_by(OutboxJob.available_at, OutboxJob.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            for job in rows:
                try:
                    await self._queue.enqueue(job.queue, job.job_name, job.payload, str(job.id))
                except Exception as err:
                    job.attempts += 1
                    job.available_at = now + timedelta(seconds=min(2**job.attempts, 300))
                    log.exception("outbox_enqueue_failed", job_id=str(job.id))
                    if isinstance(err, QueueUnavailableError):
                        break
                else:
                    job.dispatched_at = now
                    sent += 1
        return sent
