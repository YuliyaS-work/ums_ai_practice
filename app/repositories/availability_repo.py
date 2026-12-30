from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import time
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.enums import AvailabilitySubject
from app.models.identity import AvailabilityWindow


@dataclass(frozen=True)
class Window:
    weekday: int  # 0 = Monday
    start_time: time
    end_time: time
    is_available: bool = True


class AvailabilityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def windows(self, kind: AvailabilitySubject, subject_id: UUID) -> list[Window]:
        rows = await self._s.scalars(
            select(AvailabilityWindow)
            .where(
                AvailabilityWindow.subject_type == kind,
                AvailabilityWindow.subject_id == subject_id,
            )
            .order_by(AvailabilityWindow.weekday, AvailabilityWindow.start_time)
        )
        return [Window(r.weekday, r.start_time, r.end_time, r.is_available) for r in rows]

    async def replace(
        self, kind: AvailabilitySubject, subject_id: UUID, windows: Sequence[Window]
    ) -> None:
        # Without the lock two replacements could both insert, and the result would be their union.
        await self._s.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(str(subject_id), 0)))
        )
        await self._s.execute(
            delete(AvailabilityWindow).where(
                AvailabilityWindow.subject_type == kind,
                AvailabilityWindow.subject_id == subject_id,
            )
        )
        self._s.add_all(
            AvailabilityWindow(subject_type=kind, subject_id=subject_id, **asdict(w))
            for w in windows
        )
        await self._s.flush()
