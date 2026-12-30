"""Run what the services queued, without a worker process."""

from sqlalchemy import select

from app.bootstrap import Container
from app.jobs import emails
from app.models.system import OutboxJob


async def queued_jobs(container: Container) -> list[tuple[str, dict[str, str]]]:
    async with container.db.transaction() as session:
        rows = await session.scalars(
            select(OutboxJob).where(OutboxJob.dispatched_at.is_(None)).order_by(OutboxJob.id)
        )
        return [(row.job_name, row.payload) for row in rows]


async def run_email_jobs(container: Container) -> None:
    async with container.db.transaction() as session:
        rows = await session.scalars(
            select(OutboxJob).where(OutboxJob.dispatched_at.is_(None)).order_by(OutboxJob.id)
        )
        jobs = []
        for row in rows:
            row.dispatched_at = container.clock.now()
            jobs.append((row.job_name, row.payload))
    for name, payload in jobs:
        await getattr(emails, name)({"container": container, "job_try": 1}, payload)
