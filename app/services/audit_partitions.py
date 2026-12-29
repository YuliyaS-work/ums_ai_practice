from datetime import date

from sqlalchemy import func, select

from app.core.clock import Clock
from app.db.unit_of_work import Database


def month_after(day: date, months: int) -> date:
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


class AuditPartitions:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db, self._clock = db, clock

    async def ensure_upcoming(self, months_ahead: int = 2) -> list[str]:
        """Current month plus `months_ahead`. Inserts fail once partitions run out."""
        today = self._clock.now().date()
        async with self._db.transaction() as session:
            return [
                str(
                    await session.scalar(
                        select(func.create_audit_partition(month_after(today, offset)))
                    )
                )
                for offset in range(months_ahead + 1)
            ]
