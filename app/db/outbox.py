from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import new_id
from app.models.system import OutboxJob


class QueueName(StrEnum):
    CRITICAL = "critical"
    DEFAULT = "default"


async def add_job(
    session: AsyncSession,
    queue: QueueName,
    job_name: str,
    payload: Mapping[str, str],
    *,
    dedup_key: str | None = None,
    available_at: datetime | None = None,
) -> None:
    """Insert in the caller's transaction. Payloads carry ids only."""
    values: dict[str, object] = {
        "id": new_id(),
        "queue": queue.value,
        "job_name": job_name,
        "payload": dict(payload),
        "dedup_key": dedup_key,
    }
    if available_at is not None:
        values["available_at"] = available_at
    await session.execute(
        insert(OutboxJob).values(values).on_conflict_do_nothing(index_elements=["dedup_key"])
    )
